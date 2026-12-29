"""Exercise the standalone C100 editor over stdio without a host runtime."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile

from test_lsp import Client, document_limits, position, span, unicode_batches
from test_seed_stream import ROOT, command, compile_module, tool_env

SOURCE = ROOT / "tools/editor.c100"


def diagnostics(client, uri, version):
    data = client.diagnostics(uri, version)
    return [(d["code"], d["range"], d["severity"], d["source"]) for d in data]


def session(args, folder, direct):
    result = []
    with subprocess.Popen(args, cwd=folder, env={"PATH": ""}, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            c = Client(proc)
            if direct:
                reject_open_imports(c)
            caps = c.request("initialize", processId=None, capabilities={})["capabilities"]
            assert caps["textDocumentSync"] == 2 and caps["positionEncoding"] == "utf-16"
            if direct:
                assert not caps["diagnosticProvider"]["interFileDependencies"]
                assert "experimental" not in caps
                c.send(dict(id=800, method="c100/capabilities", params={}))
                assert c.receive()["error"]["code"] == -32601
            c.notify("initialized")
            uri = (folder / "test.c100").as_uri()
            other = (folder / "second.c100").as_uri()
            doc = {"uri": uri}
            original = "module test;\r\n/*🌙α*/ i32 main(){return 42;}"
            c.open(uri, original)
            c.open(other, "module second; i32 name(){return 1;}")

            def update(version, changes):
                c.notify("textDocument/didChange", contentChanges=changes,
                         textDocument=dict(doc, version=version))

            def ranged(source, old, new):
                return {"range": span(source, old), "text": new,
                        "rangeLength": len(old.encode("utf-16-le")) // 2}

            # Both ranges refer to the text produced by the preceding edit.
            renamed = original.replace("🌙α", "é🐳🦆")
            bad = renamed.replace("42", "unknown")
            update(2, [ranged(original, "🌙α", "é🐳🦆"), ranged(renamed, "42", "unknown")])
            issue = diagnostics(c, uri, 2)
            assert issue == [("E0301", span(bad, "unknown"), 1, "c100")], issue
            result.append(issue)
            if direct:
                assert not c.stats["diagnostic_reused"]
                item = c.request("textDocument/diagnostic", textDocument=doc)
                assert item["kind"] == "full" and item["items"][0]["range"] == issue[0][1]
            # Roll back the entire batch if a later replacement splits a
            # surrogate, exceeds the edit cap, or has an incorrect length.
            split = {"line": 1, "character": 3}
            for changes in ([], [{"text": original}, {"range": {"start": split, "end": split}, "text": "x"}],
                            [{"text": original}, dict(ranged(original, "42", "0"), rangeLength=1)],
                            [{"text": original}] * 1025):
                update(3, changes)
                response = c.receive()
                assert response.get("method") == "window/logMessage", response
            update(3, [ranged(bad, "unknown", "42"), ranged(renamed, "é🐳🦆", "🌙α")])
            result.append(diagnostics(c, uri, 3))
            assert not result[-1]
            if direct:
                assert c.stats["diagnostic_reused"]
            update(2, [{"text": "broken"}])
            update(4, [{"text": original}])
            result.append(diagnostics(c, uri, 4))
            if direct:
                assert c.stats["diagnostic_reused"]
                # A structured capacity rejection must remain a source
                # diagnostic across a pull and an identical edit.
                retained = "".join(f"bool v{i}=true;" for i in range(1024))
                large = original.replace("return 42;", retained + "return 42;")
                update(5, [{"text": large}])
                item, = c.diagnostics(uri, 5)
                assert item["code"] == "E0200" and "temporary slots per function (limit 1024" in item["message"]
                assert c.request("textDocument/diagnostic", textDocument=doc)["items"] == [item]
                update(6, [{"text": large}])
                assert c.diagnostics(uri, 6) == [item] and c.stats["diagnostic_reused"]
            # Move the second document during compaction, then edit it.
            c.notify("textDocument/didClose", textDocument=doc)
            assert not c.diagnostics(uri, None)
            second = "module second; i32 name(){return 1;}"
            c.notify("textDocument/didChange", textDocument={"uri": other, "version": 2},
                     contentChanges=[ranged(second, "1", "oops")])
            result.append(diagnostics(c, other, 2))
            assert result[-1][0][:2] == ("E0301", span(second.replace("1", "oops"), "oops"))
            c.notify("textDocument/didClose", textDocument={"uri": other})
            assert not c.diagnostics(other, None)
            c.send(b'{"jsonrpc":"2.0","id":1,"method":')
            assert c.receive()["error"]["code"] == -32700
            c.send({"method": "unknown/document", "id": '🌙"\\'})
            reply = c.receive()
            assert reply["id"] == '🌙"\\' and reply["error"]["code"] == -32601
            assert c.request("shutdown") is None
            c.notify("exit")
            assert proc.wait(timeout=10) == 0
            assert not c.pending and not proc.stdout.read() and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()
    return result


def batch(args, data, folder, status=0):
    p = subprocess.run(args, input=data, capture_output=True, timeout=25, env={"PATH": ""}, cwd=folder)
    assert p.returncode == status, (p.returncode, p.stdout[:240], p.stderr[:240])
    return p.stdout


def frame(data):
    if not isinstance(data, bytes):
        data = json.dumps({"jsonrpc": "2.0", **data}).encode()
    return b"content-LENGTH:\t%d \r\nContent-Type: application/vscode-jsonrpc\r\n\r\n" % len(data) + data


def trivia_edits(args, folder):
    """Compare each changed snapshot with a newly opened, uncached document."""
    uri, cold = [(folder / name).as_uri() for name in ("edit.c100", "cold.c100")]
    source = "module demo; i32 f(){return 12 / 4;}"
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          env={"PATH": ""}, cwd=folder) as p:
        try:
            c = Client(p)
            c.request("initialize")
            c.open(uri, source)
            version = 1

            def compare(candidate, reuse=None, changes=None):
                nonlocal version
                version += 1
                if changes is None:
                    c.change(uri, version, candidate)
                else:
                    c.notify("textDocument/didChange", contentChanges=changes,
                             textDocument=dict(uri=uri, version=version))
                actual = c.diagnostics(uri, version)
                hit = c.stats["diagnostic_reused"]
                if reuse is not None:
                    assert hit == reuse, (candidate, hit, actual)
                c.notify("textDocument/didOpen", textDocument=dict(uri=cold, version=1, text=candidate))
                fresh = c.diagnostics(cold, 1)
                assert not c.stats["diagnostic_reused"]
                assert fresh == actual, (candidate, fresh, actual)
                c.notify("textDocument/didClose", textDocument=dict(uri=cold))
                assert not c.diagnostics(cold, None)
                return hit

            # Include leading and trailing positions, the middle of tokens,
            # the two sides of a division sign and slash/comment ambiguity.
            hits = 0
            for index in range(len(source) + 1):
                for insert in ["\t", "/*🙂*/", "// */\r\n", "/*/"]:
                    hits += compare(source[:index] + insert + source[index:])
                    version += 1
                    c.change(uri, version, source)
                    assert not c.diagnostics(uri, version)
            assert hits > 30, hits

            def edit(first, end, value):
                # All ranges here are in the original ASCII line.
                return dict(range=dict(start=dict(line=0, character=first),
                                       end=dict(line=0, character=end)),
                            rangeLength=end-first, text=value)

            # Scan to the actual rejoin point. A slash or newline in
            # the unchanged suffix can be consumed by a new comment.
            for index in range(len(source) + 1):
                for insert in ("/*α*/", "/", "//", "/*", "\r", "\0"):
                    compare(source[:index]+insert+source[index:], changes=[edit(index, index, insert)])
                    version += 1
                    c.change(uri, version, source)
                    assert not c.diagnostics(uri, version)
            # The second edit leaves a longer suffix than the first.
            # Keep the intersection, even for a net zero byte change.
            last = source.index("4")
            for text in (" ", "/* comment */"):
                first = source.index(" ")
                result = source[:first]+text+source[first+1:last]+"x"+source[last+1:]
                compare(result, False, [edit(last, last+1, "x"), edit(first, first+1, text)])
                compare(source, True)
            compare(source.replace("return ", "return/*🚀*/"), True)
            compare(source.replace(" / ", " /* * / */ /\n"), True)
            for bad in ["//\0", "/*\r*/", "/*", "//\r", "/*/"]:
                compare(source + bad, False)
                compare(source + "\n// reset " + str(version), False)
            compare(source.replace("return ", "return"), False)
            compare("// shifted\n" + source.replace("return ", "return"), False)
            compare(source.replace("12", "19"), False)
            # Contract and numeric lexemes must remain unsplit. Rejection
            # followed by another edit cannot reuse a diagnostic at old spans.
            check = "module test; #pure bool f(){return 1.25e-2 <= 3.0;}"
            compare(check, False)
            for a, b in [("#pure", "# pure"), ("1.25", "1. 25"),
                         ("e-2", "e- 2"), ("<=", "< =")]:
                compare(check.replace(a, b), False)
                compare(check, True)
            c.request("shutdown")
            c.notify("exit")
            assert p.wait(timeout=10) == 0
        finally:
            if p.poll() is None:
                p.kill()


def recovery(args, folder):
    for data in (b"Content-Length: 2\r\n\r\n{", b"Content-Length: -1\n\n",
                 b"Content-Length: 5242881\n\n", b"x"*4096,
                 b"Content-Length: 0\r\nContent-Length: 0\r\n\r\n"):
        assert not batch(args, data, folder, 2)
    for data in (b'"\xf4\x90\x80\x80"', b'"\\udfff"', b'"\\ud800x"', b"1.", b"[2,]", b"["*70 + b"]"*70):
        assert b'"code":-32700' in batch(args, frame(data), folder)
    assert b'"code":-32600' in batch(args, frame(b'{"jsonrpc":"2.0","id":1,"id":2,"method":"bad"}'), folder)
    assert not batch(args, frame({"method": "exit"}), folder, 1)
    text = "module editor; // 🌙\r\ni32 main(){ return missing; }"
    uri = (folder / "no file.c100").as_uri()
    event = frame({"method": "textDocument/didOpen", "params": {
        "textDocument": {"uri": uri, "version": 1, "text": text}}})
    response = batch(args, event, folder)
    assert b'"code":"E0301"' in response
    # A failed exec of the checker cannot silently accept the document.
    broken = folder / "broken checker"
    broken.write_text("invalid executable")
    broken.chmod(0o700)
    assert b"Compiler unavailable" in batch([args[0], "--stdio", broken], event, folder)
    link = folder / "checker symlink"
    link.symlink_to(args[2])
    assert not batch([args[0], "--stdio", link], b"", folder, 2)
    link.unlink()
    assert not batch([args[0], "--stdio", folder], b"", folder, 2)


def specialized_types(exe, stream, folder, level, tools):
    # One table entry per concrete tuple, including nonadjacent calls
    # with a type alias. A declaration alone has no type arguments.
    src = (b"module test; type A=i32; void accept<T>(){} i32 main(){"
           b"accept::<i32>(); accept::<u32>(); accept::<A>();return 0;}")
    nav = command([stream, "--navigation"], src)
    template = src.index(b"accept").to_bytes(3, "little")
    assert nav.startswith(b"NAV\6\2\0\0"+template+b"i32\0"+template+b"u32\0"), nav[:24]
    # A test checker with the same host ABI returns a different malformed
    # response for each version. Only a complete, bounded table may be cached.
    def offset(n):
        return n.to_bytes(3, "little")

    header = b"NAV\3" + offset(1) + offset(0)
    name = b"\x0c" + b"".join(map(offset, (0, 1, 0, 1, 1)))
    use = b"\0" + b"".join(map(offset, (2, 3, 0, 1)))
    valid = header + b"i32\0" + name + use
    typed = b"NAV\4"+offset(0)
    local = b"\x1b"+b"".join(map(offset, (2, 3, 0, 3)))
    samples = [typed+local+b"u32", typed+local+b"\0", typed+local+b"i32\"\0",
               b"NAV\2"+local+b"i32\0", typed+name, header + b'i32"\0' + name + use, header + b"i32",
               header + b"\0" + name + use, b"NAV\3"+offset(1025),
               valid[:-3]+offset(2), valid[:-6]+offset(1)+offset(1), valid]
    scalar = b"\x1d"+local[1:]
    nav5 = b"NAV\5"+offset(0)
    nav6 = b"NAV\6"+offset(0)
    nav7 = b"NAV\7"+offset(0)
    intrinsic = bytes([30])+b"".join(map(offset, (0, 1, 0, 1)))
    alias_row = bytes([128+26])+local[1:]
    bad_scalars = [nav5, nav5+name, nav5+local+b"i32\0", nav5+scalar+b"i32",
                   nav5+scalar+b"i128\0", nav5+scalar+b"i32 x\0", nav5+scalar+b"bool\0!",
                   nav5+scalar+b"Task<i32>\0", typed+scalar+b"i32\0",
                   b"NAV\2"+scalar+b"i32\0", nav6+scalar+b"i32\0",
                   nav5+alias_row+b"i32\0", nav6+alias_row+b"u32", nav6+alias_row+b"Nope\0",
                   nav6+alias_row+b"i32\0"+bytes([128+13])+local[1:]+b"i32\0",
                   nav7+alias_row+b"i32\0", nav7+intrinsic,
                   nav6+alias_row+b"i32\0"+bytes([31])+local[1:],
                   b"NAV\10"+offset(0)+alias_row+b"i32\0"]

    # Return a sound navigable edit, a changed dependency byte, a
    # changed module path, or a redirected use. Only the first case
    # may publish a completion item. The dependency shifts by two.
    def puts(data):
        return "".join(f"put({b});" for b in data)

    def graph(start):
        return b"GRF\1"+offset(1)+offset(start)+offset(start+1)+b"\3"

    repaired = b"NAV\2\x0c"+b"".join(map(offset, (0, 4, 0, 4, 4)))+b"\0"+offset(5)+offset(9)
    probes = ("if(io_read(0)>=112 && io_read(0)<=115){"
              "if(io_mode()==81 && io_lock(28,5,0)==1){" + puts(graph(8)+b"leaf\0A") +
              "return io_finish();}if(io_read(7)<0){return io_error(301,5,7);}" +
              puts(graph(10)) + "if(io_read(0)==114){"+puts(b"leef\0")+"}else{"+puts(b"leaf\0")+"}"
              "if(io_read(0)==113){put(66);}else{put(65);}" + puts(repaired) +
              "if(io_read(0)==115){put(1);}else{put(0);}"+puts(bytes(5))+"return io_finish();}")
    source = ("module fake; i32 io_mode(){return 0;}i32 io_read(i32 i){return -1;}"
              "i32 io_write(i32 c){return 0;}i32 io_finish(){return 0;}void put(i32 c){i32 n=io_write(c);}"
              "i32 io_set(i32 b,i32 i,i32 v){return 0;}i32 io_error(i32 c,i32 a,i32 b){return 1;}"
              "void note(i32 i,i32 v){i32 n=io_set(0,4096+i,v);}"
              "i32 io_lock(i32 op,i32 a,i32 b){return 0;}i32 main(){" + probes +
              # Forge a private E0400 note in the same bounded SPILLS buffer
              # as the real checker. The second source byte selects R13 or reserved R27.
              "if(io_mode()==149 && io_read(0)==95){"
              "note(0,4);note(1,82);if(io_read(1)==51){note(2,49);}else{note(2,50);}"
              "note(3,io_read(1));note(4,10);"
              "i32 end=2;while(io_read(end)>=0){end=end+1;}return io_error(400,2,end);}"
              # Mirror a synthetic graph diagnostic for protocol tests.
              "if(io_mode()==81 && io_read(0)==95){"
              "i32 pos=1;while(io_read(pos)>=0){put(io_read(pos));pos=pos+1;}"
              "i32 flushed=io_finish();return 1;}"
              "if(io_mode()==85){")
    # Old checkers can still supply written prefixes under NAV2 and
    # NAV4. The existing generic case above exercises NAV3.
    explicit = b"\x0d"+local[1:]
    old_auto = b"\x1b"+b"".join(map(offset, (9, 10, 4, 10)))+b"i32\0"
    versions = [b"NAV\2"+explicit, typed+explicit+old_auto, nav5+scalar+b"i32\0"+old_auto]
    legacy = "void navReplies(){"
    for k, table in enumerate(versions, 65):
        legacy += f"if(io_read(0)=={k}){{" + puts(table) + "}"
    source += "navReplies();"
    # A well-formed successful response can still redirect a use. For
    # the same-width q -> r proposal only, point the final use at p.
    program = "module test; i32 f(i32 p){i32 q=p;return q;}"
    records = command([stream, "--navigation"], program.encode())
    q = program.index("q")
    assert records[-6:-3] == offset(q)
    source += "if(io_read(0)==109){" + "".join(f"put({b});" for b in records[:-6])
    source += f"if(io_read({q})==114){{put({program.index('p')});}}else{{put({q});}}"
    source += "".join(f"put({b});" for b in records[-5:]) + "}"
    samples[:0] = [typed+local, *bad_scalars]
    for n, data in enumerate(samples):
        if 1 <= n <= len(bad_scalars):
            legacy += f"if(io_read(1)=={48+n}){{" + puts(data) + "}"
            continue
        source += f"if(io_read(1)=={48+n}){{" + puts(data)
        if n == 0:
            source += "i32 i=0; while(i<65537){put(65);i=i+1;}put(0);"
        source += "}"
    module = command([stream, "--compiler"], (source + "}return io_finish();}" + legacy + "}").encode())
    _, fake = compile_module(folder, "fake", module, level, tools)
    with subprocess.Popen([exe, "--stdio", fake], env={"PATH": ""}, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            c = Client(proc)
            c.request("initialize", capabilities=RENAME_CAPS)
            uri = (folder / "test types.c100").as_uri()
            c.open(uri, "f0f")
            for n in range(len(samples)):
                if n:
                    c.change(uri, n+1, f"f{chr(48+n)}f")
                    assert not c.diagnostics(uri, n+1)
                c.send(dict(id=99, method="textDocument/hover", params=dict(
                    textDocument=dict(uri=uri), position=dict(line=0, character=2))))
                response = c.receive()
                if n+1 == len(samples):
                    assert "result" in response and response["result"]["contents"]["value"] == "f\n\nType arguments i32", response
                else:
                    assert response["error"]["code"] == -32603 and "result" not in response, response
                    c.send(dict(id=100, method="textDocument/inlayHint", params=dict(
                        textDocument=dict(uri=uri), range=span("f0f", "f0f"))))
                    response = c.receive()
                    assert response["error"]["code"] == -32603 and "result" not in response, response
            for k, alias in enumerate("ABC", 65):
                text = f"{alias} x auto n"
                c.change(uri, k, text)
                assert not c.diagnostics(uri, k)
                reply = c.request("textDocument/hover", textDocument=dict(uri=uri),
                                  position=span(text, "x")["start"])
                assert reply["contents"]["value"] == ("i32 x" if alias == "C" else f"{alias} x"), reply
            c.change(uri, 100, program)
            assert not c.diagnostics(uri, 100)
            selection = dict(textDocument=dict(uri=uri), position=span(program, "q", 1)["start"])
            c.send(dict(id=101, method="textDocument/rename", params=dict(selection, newName="r")))
            response = c.receive()
            assert response["error"]["code"] == -32803 and "result" not in response, response
            assert c.request("textDocument/definition", **selection) == [
                dict(uri=uri, range=span(program, "i32 q=p;"))]
            assert c.request("textDocument/rename", **selection, newName="s") == dict(documentChanges=[
                dict(textDocument=dict(uri=uri, version=100),
                     edits=[dict(range=span(program, "q", n), newText="s") for n in range(2)])])
            # Never quote arbitrary document bytes or interpret a new rule
            # number from an unrecognized worker.
            for version, token in enumerate(('x."wrong"', 'x.0bad', 'x /* bad', 'x.y.z', 'x.' + 'a'*4097), 101):
                c.change(uri, version, "_3" + token)
                issue, = c.diagnostics(uri, version)
                assert issue["code"] == "E0400" and issue["message"] == "Type or signature mismatch", issue
            boundary = "id_" + "a"*4093
            c.change(uri, 109, "_3x." + boundary)
            issue, = c.diagnostics(uri, 109)
            assert issue["message"] == f"Generic function '{boundary}' requires explicit type arguments", issue
            c.change(uri, 110, "_7name")
            issue, = c.diagnostics(uri, 110)
            assert issue["message"] == "Compiler unavailable", issue
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()

    # Only a one-module GRF2 with an original error code, an in-bounds
    # dependency range and a matching note can receive a detailed message.
    header = b"GRF\2" + offset(1) + offset(120) + offset(124) + b"\3leaf\0name"
    issue = b"E0400 at [120,124)\n"
    valid = header + issue + b"R13\n"
    invalid = [header + issue, valid.replace(b"GRF\2", b"GRF\1"), valid.replace(b"GRF\2", b"GRF\3"),
               valid.replace(b"E0400", b"E5400"), valid.replace(b"E0400", b"E0401"),
               valid.replace(b"120,", b"119,"), valid.replace(b"124)", b"125)"),
               valid.replace(b"R13", b"R27"), valid.replace(b"R13", b"R32"), valid + b"trailing", valid.replace(b"leaf", b"../x")]
    duplicate = header + b"E0302 at [120,124)\nD0 4\n"
    invalid += [duplicate.replace(b"E0302", b"E0301"), duplicate.replace(b"D0 4", b"D0 5"),
                duplicate.replace(b"D0 4", b"D1 4"), duplicate.replace(b"D0 4", b"D0 04")]
    # No arbitrary type label, enum name bytes, unused graph files or
    # offsets into a gap, the wrong file, or a previous response.
    enum = b"enum Color{Red};"
    item = offset(100) + offset(100+len(enum)) + b"\3leaf\0" + enum
    graph = b"GRF\3" + offset(1) + item
    typed = graph + b"E0400 at [0,1)\nTi32 @100\n"
    invalid += [
        typed.replace(b"@100", replacement) for replacement in
        (b"@0", b"@99", b"@101", b"@116", b"@0100", b"@-1", b"@999999999999999", b"@", b"Color",
         b'Color"', b"function", b"@100 ", b"@100\nextra")
    ] + [
        typed.replace(enum, text) for text in
        (b"enux Color{Red};", b"enum 0olor{Red};", b'enum C"lor{Red};', b"enum Color;Red};")
    ] + [
        typed.replace(b"Ti32", b"Ti33"), typed.replace(b"Ti32", b"Si32"),
        typed.replace(b"E0400", b"E0301"), typed.replace(b"E0400", b"E5400"),
        typed.replace(b"[0,1)", b"[0,0)"), typed.replace(b"[0,1)", b"[99,100)"),
        typed.replace(b"[0,1)", b"[0,101)"), typed.replace(b"GRF\3", b"GRF\2"),
        typed.replace(graph, b"GRF\3" + offset(2) + item + offset(120) + offset(121) + b"\3extra\0a"),
        typed.replace(graph, b"GRF\3" + offset(4) + item*4),
        graph + b"E0301 at [0,1)\nM@100 2\n", graph + b"E0301 at [0,1)\nM@100 01\n",
        graph + b"E0301 at [0,1)\nM@100 1", graph + b"E0400 at [0,1)\nV1\n",
        header + issue + b"V3\n", header + issue + b"V04\n", header + issue + b"V5\n",
        header + issue + b"Ti32 @1\n", header + issue + b"Ti32 @120\n",
        header + issue + b"Ti32 cold task!\n",
        header + issue + b"Ti32 join hand\n",
        header + issue + b"Tjoin handle i32\n",
        header + issue + b"Tcold task i32\n",
        header + issue + b"Ti32 join  handle\n",
        header + issue + b"TOption i32\n",
        header + issue + b"Ti32 bool\n",
        header + issue + b"Expected OptionX, got bool\n",
        header + issue + b"Expected Result, got Option\n",
        header + issue + b"Expected array, got i32\n",
        header + issue + b"Expected Result, got bool\ntrailing",
        header + issue + b"TResult task\n",
        header + issue + b"Tarray cold task!\n",
        header + issue + b"TOptionX join handle\n",
        header + issue + b"Ti32 Option\n",
        header + issue + b"T!cold task! i32\n",
        header + issue + b"T!i32 bool\n",
        header + issue + b"T!join handle task\n",
        header + issue + b"T!cold task %01\n",
        header + issue + b"T%0 i32\n",
        header + issue + b"T%00 cold task\n",
        header + issue + b"T%0 join handle!\n",
        header + issue + b"Ti32 %0\n",
        header + issue + b"Tpointer i32\n", header + issue + b"Ti32 pointer!\n",
        header + issue + b"Tvoid slice\n", header + issue + b"Tslice u8\n",
        header + issue + b"Ti32 array\n", header + issue + b"Tusize array!\n",
        header + issue + b"Tvoid void\n", header + issue + b"Tvoidx bool\n",
        header + issue + b"Ti32 void!\n", header + issue + b"R999\n", header + issue + b"R034\n",
        header + b"E0401 at [120,124)\nR2\n", header + b"E0401 at [120,124)\nR01\n",
        b"E0301 at [0,0)\nR1\n", b"E0301 at [0,1)\nR1\n",
        header + b"E0301 at [100,100)\nR1\n",
        header + b"E0100 at [120,124)\nR24\n", header + b"E0100 at [120,124)\nR01\n",
        header + b"E0100 at [120,124)\nR0\n", header + b"E0100 at [120,124)\nR1\ntrailing",
    ]
    # A struct offset must refer to a whole, named declaration in the
    # supplied snapshot. Even a valid offset requires a task as peer.
    record = b"struct Box{i32 n;};"
    record_item = offset(100) + offset(100+len(record)) + b"\3leaf\0" + record
    task = b"GRF\3" + offset(1) + record_item + b"E0400 at [0,1)\nT%100 cold task\n"
    void_record = task.replace(b"T%100 cold task", b"Tvoid %100")
    invalid += [void_record.replace(b"%100", word) for word in (b"%101", b"%0100", b"%", b"%100!")]
    invalid += [task.replace(b"%100", word) for word in
                (b"%101", b"%0100", b"%117", b"@100", b"%0", b"%99", b"%", b"%99999999999")]
    invalid += [task.replace(record, text) for text in
                (b"strucx Box{i32 n;};", b"struct 0ox{i32 n;};", b'struct B"x{i32 n;};', b"struct Box;i32 n;};")]
    invalid += [task.replace(b"cold task", b"i32"), task.replace(b"T%100 cold task", b"Ti32 %100"),
                typed.replace(b"Ti32 @100", b"T!cold task %100")]
    with subprocess.Popen([exe, "--stdio", fake, folder, ROOT, "--graph"], env={"PATH": ""},
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            c = Client(proc)
            c.request("initialize")
            c.open(uri, "ok")
            for version, data in enumerate([typed, task, void_record, *invalid, valid], 2):
                c.change(uri, version, "_" + data.decode("ascii"))
                row, = c.diagnostics(uri, version)
                if data == typed:
                    assert row["code"] == "E0400" and row["message"] == "Expected i32, got Color", row
                    assert "relatedInformation" not in row
                elif data == task:
                    assert row["code"] == "E0400" and row["message"] == "Expected Box, got cold task", row
                elif data == void_record:
                    assert row["code"] == "E0400" and row["message"] == "Expected void, got Box", row
                elif data == valid:
                    related, = row["relatedInformation"]
                    assert row["message"] == related["message"] == "Generic function 'name' requires explicit type arguments"
                    assert related["location"] == dict(uri=(folder/"leaf.c100").as_uri(), range=span("name", "name"))
                else:
                    assert row["message"] == "Project inputs unavailable or changed" and "code" not in row, (data, row)
            for name in ["pair", "qair", "rair", "sair"]:
                version += 1
                text = f"{name} {name[:2]}"
                c.change(uri, version, text)
                row, = c.diagnostics(uri, version)
                assert row["code"] == "E0301", row
                c.send(dict(id=95, method="textDocument/completion", params=dict(
                    textDocument=dict(uri=uri, version=version), position=position(text))))
                reply = c.receive()
                if name == "pair":
                    assert [m["label"] for m in reply["result"]["items"]] == ["pair"], reply
                elif name == "sair":
                    assert reply["result"] == [], reply
                else:
                    assert reply["error"]["code"] == -32801 and "result" not in reply, reply
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


def audit(exe, stream, folder):
    checker = folder / "pinned checker"
    shutil.copyfile(stream, checker)
    checker.chmod(0o700)
    trace = folder / "trace"
    args = [shutil.which("strace"), "-qq", "-f", "-s", "256", "-e", "trace=execve,execveat,open,openat,close_range",
            "-o", trace, exe, "--stdio", checker]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env={"PATH": ""}, cwd=folder) as p:
        try:
            c = Client(p)
            c.request("initialize")
            checker.unlink()
            checker.write_text("replacement")
            uri = "file:///never-open-me%20%24%28echo%29.c100"
            source = "module disk; i32 f(){auto n=5;return n;}"
            c.open(uri, source)
            assert c.request("textDocument/documentSymbol", textDocument={"uri": uri})[0]["name"] == "f"
            at = span(source, "f()")["start"]
            assert c.request("textDocument/hover", textDocument={"uri": uri}, position=at)
            assert c.request("textDocument/documentHighlight", textDocument={"uri": uri}, position=at)
            assert c.request("textDocument/inlayHint", textDocument={"uri": uri}, range=span(source, source))
            c.change(uri, 2, source)
            assert not c.diagnostics(uri, 2) and c.stats["diagnostic_reused"]
            assert c.request("textDocument/hover", textDocument={"uri": uri, "version": 2}, position=at)
            # Two different sources, no additional check. Navigation
            # must re-anchor the declaration after the inserted CRLF.
            for version, prefix in [(3, "// edit\n"), (4, "/*🍁*/\r\n  ")]:
                shifted = prefix + source
                c.change(uri, version, shifted)
                assert not c.diagnostics(uri, version) and c.stats["diagnostic_reused"]
            symbol, = c.request("textDocument/documentSymbol", textDocument={"uri": uri})
            assert symbol["selectionRange"] == span(shifted, "f")
            c.change(uri, 5, shifted.replace("5", "wrong"))
            assert c.diagnostics(uri, 5)[0]["code"] == "E0301"
            c.change(uri, 6, shifted)
            assert not c.diagnostics(uri, 6) and c.stats["diagnostic_reused"]
            c.request("shutdown")
            c.notify("exit")
            assert p.wait(timeout=10) == 0
        finally:
            if p.poll() is None:
                p.kill()
    calls = trace.read_text()
    assert calls.count("execve(") == 1 and calls.count("execveat(") == 4, calls
    assert calls.count('["c100-ir", "--editor-buffer"]') == 2
    assert calls.count('["c100-ir", "--navigation"]') == 2
    assert calls.count("close_range(") == 4 and "never-open-me" not in calls


RENAME_CAPS = dict(workspace=dict(workspaceEdit=dict(documentChanges=True)),
                   textDocument=dict(rename=dict(prepareSupport=True)))


def rename_session(args, folder):
    path = folder / "rename 🌙.c100"
    uri = path.as_uri()
    doc = dict(uri=uri, version=1)
    first = "i32 adjust(i32 input){auto count=input+1;return count+count;}"
    second = "i32 main(){i32 count=3;return adjust(count);}"
    source = "module editing;\r\n/*" + " " * 236 + "🌙α*/ " + first + "\r\n" + second + " // count"
    names = [span(source, "count", n) for n in range(3)]
    pos = names[2]["start"]
    with subprocess.Popen(args, env={"PATH": ""}, cwd=folder, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as proc:
        try:
            c = Client(proc)
            caps = c.request("initialize", capabilities=RENAME_CAPS)["capabilities"]
            assert caps["renameProvider"] == {"prepareProvider": True}
            c.notify("initialized")
            c.open(uri, source)

            def prepare(point):
                return c.request("textDocument/prepareRename", textDocument=doc, position=point)

            def propose(point, name):
                return c.request("textDocument/rename", textDocument=doc, position=point, newName=name)

            def denied(name, code, version=1):
                c.send(dict(id=100, method="textDocument/rename",
                            params=dict(textDocument=dict(doc, version=version), position=pos, newName=name)))
                msg = c.receive()
                assert msg["id"] == 100 and msg["error"]["code"] == code and "result" not in msg, msg

            assert prepare(pos) == names[2]
            assert prepare(names[0]["start"]) == names[0]
            for token in ("adjust", "main", "auto", "// count"):
                point = span(source, token)["start"]
                assert prepare(point) is None and propose(point, "newName") is None
            denied("next", -32602, version=2)
            for name in ("", "3bad", "abc;", "abc ", "🐳", "x"*4097, None, 10):
                denied(name, -32602)
            for name in ("input", "return"):
                denied(name, -32803)
                assert prepare(pos) == names[2]
            # NAV4 parameter (shorter) and inferred local (longer). A
            # proposal is not a mutation, even on the first successful check.
            param = [span(source, "input", i) for i in range(2)]
            assert propose(param[0]["start"], "x") == dict(documentChanges=[
                dict(textDocument=doc, edits=[dict(range=r, newText="x") for r in param])])
            edits = [dict(range=r, newText="itemCount") for r in names]
            assert propose(pos, "itemCount") == dict(documentChanges=[dict(textDocument=doc, edits=edits)])
            assert prepare(pos) == names[2]
            changes = [dict(range=e["range"], text=e["newText"]) for e in reversed(edits)]
            # Roll back a malformed batch, then apply the same proposal from
            # the end of the document so all original ranges remain valid.
            updated = dict(doc, version=2)
            c.notify("textDocument/didChange", textDocument=updated,
                     contentChanges=changes+[dict(text="", range={}, rangeLength=1)])
            assert c.receive()["method"] == "window/logMessage"
            assert prepare(pos) == names[2]
            c.notify("textDocument/didChange", textDocument=updated, contentChanges=changes)
            assert not c.diagnostics(uri, 2)
            denied("old", -32602)
            doc = updated
            expected = source.replace("count", "itemCount", 3)
            assert prepare(span(expected, "itemCount", 2)["start"]) == span(expected, "itemCount", 2)
            main = span(expected, "count")["start"]
            assert prepare(main) == span(expected, "count")
            c.change(uri, 3, source.replace("input+1", "unknown+1"))
            assert c.diagnostics(uri, 3)
            doc = dict(doc, version=3)
            assert prepare(pos) is None and propose(pos, "bad") is None
            # Never emit a partial edit when the batch would exceed the
            # 1,024-change limit. Original navigation must remain usable.
            large = "module test;i32 f(){i32 n=0;" + "n=n;"*512 + "return n;}"
            c.change(uri, 4, large)
            assert not c.diagnostics(uri, 4)
            doc = dict(doc, version=4)
            pos = span(large, "n")["start"]
            denied("next", -32803, version=4)
            assert prepare(pos) == span(large, "n")
            assert not path.exists()
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


def navigation_session(args, folder, direct):
    uri = (folder / "unsaved navigation.c100").as_uri()
    doc = {"uri": uri}
    with subprocess.Popen(args, env={"PATH": ""}, cwd=folder,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            c = Client(proc)
            caps = c.request("initialize")["capabilities"]
            for name in ("documentSymbolProvider", "definitionProvider", "hoverProvider", "referencesProvider"):
                assert caps[name], caps
            c.notify("initialized")

            def ask(method, **params):
                return c.request("textDocument/" + method, textDocument=doc, **params)

            def refs(at, include):
                return ask("references", position=at, context={"includeDeclaration": include})

            first = "i32 adjust(i32 input) { i32 count = input + 1; return count + count; }"
            second = "i32 main(){i32 count = 3; return adjust(count);}"
            # The astral character crosses a sparse coordinate checkpoint.
            source = "module editing;\r\n/*" + " " * 236 + "🌙α*/ " + first + "\r\n" + second
            c.open(uri, source)
            items = ask("documentSymbol")
            symbols = [(s["name"], s["kind"], s["range"]) for s in items]
            assert symbols == [("adjust", 12, span(source, first)), ("main", 12, span(source, second))]
            at = span(source, "count", 1)["start"]
            decl = span(source, "i32 count = input + 1;")
            uses = [span(source, "count", i) for i in (1, 2)]
            # A local with the same spelling in main has a different binding.
            assert ask("definition", position=at) == [{"uri": uri, "range": decl}]
            for include in (False, True):
                found = refs(at, include)
                expected = uses + ([decl] if include else [])
                assert len(found) == len(expected)
                assert all({"uri": uri, "range": r} in found for r in expected)
            hover = ask("hover", position=at)
            assert "i32 count" in hover["contents"]["value"] and hover["range"] == uses[0]
            assert ask("hover", position={"line": 1, "character": 1}) is None
            assert ask("definition", position=span(source, "adjust", 1)["start"]) == [
                {"uri": uri, "range": span(source, first)}]
            if direct:
                assert caps["inlayHintProvider"] and caps["documentHighlightProvider"]
                assert "renameProvider" not in caps  # No support for versioned documentChanges.
                c.send(dict(id=90, method="textDocument/rename",
                            params=dict(textDocument=doc, position=at, newName="rejected")))
                assert c.receive()["error"]["code"] == -32601
                assert items[0]["selectionRange"] == span(source, "adjust")
                assert ask("hover", position={"line": 1, "character": 9999}) is None
                highlighted = [{"range": span(source, "count", i)} for i in range(3)]
                assert ask("documentHighlight", position=at) == highlighted
                assert ask("documentHighlight", position=highlighted[0]["range"]["start"]) == highlighted
                assert not ask("documentHighlight", position={"line": 1, "character": 1})
                assert not ask("inlayHint", range=span(source, source))
                # The final packed method word must also match.
                c.send({"id": 99, "method": "textDocument/documentHighligxx",
                        "params": {"textDocument": doc, "position": at}})
                assert c.receive()["error"]["code"] == -32601
                for method, params in (
                    ("hover", {"position": {"line": 1, "character": 239}}),
                    ("documentHighlight", {"position": {"line": 1, "character": 239}}),
                    ("inlayHint", {}),
                    ("inlayHint", {"range": {"start": at}}),
                    ("inlayHint", {"range": {"start": at, "end": {"line": 1, "character": 239}}}),
                    ("inlayHint", {"range": {"start": {"line": 1, "character": 239}, "end": at}}),
                    ("inlayHint", {"range": {"start": {"line": 8, "character": 1},
                                             "end": {"line": 8, "character": 0}}}),
                    ("references", {"position": at, "context": {"includeDeclaration": 1}}),
                    ("definition", {"position": {"line": -1, "character": 0}}),
                ):
                    c.send({"id": 100, "method": "textDocument/" + method,
                            "params": {"textDocument": doc, **params}})
                    assert c.receive()["error"]["code"] == -32602
                typed = ("module typed;\nstruct Pair { i32 left; i32 right; };\n"
                         "type Entry = Pair;\nenum Color { Red, Blue };\nconst i32 ZERO = 0;\n"
                         "pub i32 adjust(Entry p) { return p.left + p.right + ZERO; }\n"
                         "i32 main() { auto block = Pair{left:20,right:22}; "
                         "auto choice = Color.Red; return adjust(block); }")
                c.change(uri, 2, typed)
                assert not c.diagnostics(uri, 2)
                assert [(s["name"], s["kind"]) for s in ask("documentSymbol")] == [
                    ("Pair", 23), ("Entry", 26), ("Color", 10), ("ZERO", 14), ("adjust", 12), ("main", 12)]
                for name, definition in (
                    ("left", "i32 left;"), ("Entry", "type Entry = Pair;"),
                    ("Pair", "struct Pair { i32 left; i32 right; };"),
                    ("ZERO", "const i32 ZERO = 0;"), ("Red", "Red"),
                ):
                    assert ask("definition", position=span(typed, name, 1)["start"]) == [
                        {"uri": uri, "range": span(typed, definition)}]
                assert refs(span(typed, "left")["start"], False) == [
                    {"uri": uri, "range": span(typed, "left", i)} for i in (1, 2)]
                c.change(uri, 3, typed.replace("return adjust", "return missing"))
                assert c.diagnostics(uri, 3)[0]["code"] == "E0301"
                assert not ask("documentSymbol") and ask("hover", position=at) is None
                c.notify("textDocument/didClose", textDocument=doc)
                assert not c.diagnostics(uri, None)
                c.open(uri, "module again; i32 different(){return 1;}")
                assert [x["name"] for x in ask("documentSymbol")] == ["different"]
                unicode_batches(c, folder)
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0
            return symbols
        finally:
            if proc.poll() is None:
                proc.kill()


def completion_session(args, folder, graph=False, zero=None):
    """Complete checked references without guessing at private or local scope."""
    uri = (folder / "completions 🌙.c100").as_uri()
    doc = dict(uri=uri)
    imported = folder / "prefix.c100"
    lib = ("module prefix; import nested; type publicCount=i32; "
           "publicCount privateName(){return 0;} /* pub */ i32 protectedName(){return 2;} "
           "pub i32 provided(){return nested.project();} pub/* api */ i32 probe(){return 3;} "
           "pub const i32 PRICE=41; pub const i32 PRIOR=40; pub#pure i32 extra(){return 4;} "
           "pub type Label=i32; type Lane=i32; pub type Layer=i32;")
    original = ("module demo; " + ("import prefix;" if graph else "") +
                "\r\ntype Count=i32; const i32 PRICE=1;\r\n"
                "pub Count plus(Count n){return n+PRICE;} i32 plane(i32 n){return n;}\r\n"
                "i32 main(){/* 🌙 */ " + ("prefix.Label" if graph else "Count") +
                " local=40; return plus(local)" +
                ("+prefix /* 🌙 */ . /* fake. */ provided()+prefix.PRICE" if graph else "") + ";}")
    if graph:
        (folder/"nested.c100").write_text("module nested; pub i32 project(){return 1;}")
        imported.write_text(lib)
    with subprocess.Popen(args, env={"PATH": ""}, cwd=folder, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            c = Client(proc)
            assert c.request("initialize")["capabilities"]["completionProvider"] == {}
            c.notify("initialized")
            c.open(uri, original)
            method = "textDocument/completion"

            def ask(point):
                return c.request(method, textDocument=doc, position=point, context={"triggerKind": 1})

            def denied(point, version, code):
                c.send(dict(id=1000, method=method,
                            params=dict(textDocument=dict(doc, version=version), position=point)))
                reply = c.receive()
                assert reply["id"] == 1000 and reply["error"]["code"] == code, reply

            use = span(original, "plus", 1)
            cursor = position(original[:original.rindex("plus")+2])
            result = ask(cursor)
            items = result["items"]
            assert not result["isIncomplete"]
            assert [(item["label"],item["kind"],item["detail"]) for item in items] == [
                ("plus",3,"pub Count plus(Count n)"), ("plane",3,"i32 plane(i32 n)")]
            assert all(item["textEdit"] == dict(range=use, newText=item["label"]) for item in items)
            assert ask(use["end"])["items"] == items[:1]
            assert ask(span(original, "PRICE", 1)["end"])["items"][0]["kind"] == 21
            assert ask(span(original, "Count", 1)["end"])["items"][0]["kind"] == 18
            assert ask(span(original, "local", 1)["end"]) == []
            assert ask(span(original, "plus")["start"]) == []
            assert ask(span(original, "🌙")["start"]) == []
            denied(cursor, 0, -32801 if graph else -32602)
            emoji = span(original, "🌙")["start"]
            denied(dict(emoji, character=emoji["character"]+1), 1, -32602)
            # Completion itself is read-only and never applies its candidate.
            assert c.request("textDocument/hover", textDocument=doc, position=cursor) == dict(
                range=use, contents=dict(kind="plaintext", value="pub Count plus(Count n)"))
            if graph:
                member = span(original, "provided")
                prefix = position(original[:original.index("provided")+3])
                selected = ask(prefix)
                assert not selected["isIncomplete"]
                assert [(x["label"],x["kind"],x["detail"]) for x in selected["items"]] == [
                    ("provided",3,"pub i32 provided()"), ("probe",3,"pub/* api */ i32 probe()")]
                for item in selected["items"]:
                    assert item["textEdit"] == dict(range=member, newText=item["label"])
                assert [x["label"] for x in ask(member["start"])["items"]] == [
                    "provided","probe","extra"]
                assert ask(member["end"])["items"] == selected["items"][:1]
                assert ask(span(original, "prefix", 1)["start"]) == []
                assert ask(span(original, ". /* fake.")["start"]) == []
                denied(prefix,0,-32801)
                aliases = ask(position(original[:original.index("Label")+2]))["items"]
                assert [(x["label"],x["kind"]) for x in aliases] == [("Label",18),("Layer",18)]
                assert aliases[1]["textEdit"] == dict(range=span(original,"Label"),newText="Layer")
                constants = ask(position(original[:original.rindex("PRICE")+2]))["items"]
                assert [(x["label"],x["kind"]) for x in constants] == [("PRICE",21),("PRIOR",21)]
                assert constants[1]["textEdit"] == dict(range=span(original,"PRICE",2),newText="PRIOR")
                # A public sibling that turns private must disappear even
                # if the root and dependency length and mtime stay fixed.
                stat = imported.stat()
                imported.write_text(lib.replace("pub/* api */","   /* api */"))
                os.utime(imported,ns=(stat.st_atime_ns,stat.st_mtime_ns))
                assert ask(prefix)["items"] == selected["items"][:1]
                imported.write_text(lib.replace("provided", "replaced"))
                assert ask(prefix) == []
                assert ask(cursor) == []
                imported.write_text(lib)
                assert ask(cursor) == result
            c.notify("textDocument/didChange", textDocument=dict(doc,version=2),
                     contentChanges=[dict(range=use,text=items[1]["textEdit"]["newText"])])
            assert c.diagnostics(uri, 2) == []
            edited = original.replace("plus(local)", "plane(local)")
            assert ask(cursor)["items"][0]["textEdit"]["range"] == span(edited, "plane",1)
            c.change(uri, 3, edited.replace("plane(local)", "broken(local)"))
            assert c.diagnostics(uri,3)
            assert ask(cursor) == []
            many = ("module many;" + "".join(f"i32 fn{i}(){{return {i};}}" for i in range(130))
                    + "i32 main(){return fn0();}")
            c.change(uri, 4, many)
            assert not c.diagnostics(uri,4)
            page = ask(position(many[:many.rindex("fn0")+2]))
            assert page["isIncomplete"] and [x["label"] for x in page["items"]] == [
                f"fn{i}" for i in range(128)]
            if graph:
                c.change(uri,5,original)
                assert not c.diagnostics(uri,5) and ask(prefix) == selected
                edit = selected["items"][1]["textEdit"]
                c.notify("textDocument/didChange",textDocument=dict(doc,version=6),
                         contentChanges=[dict(range=edit["range"],text=edit["newText"])])
                assert not c.diagnostics(uri,6)
                assert c.request("textDocument/definition",textDocument=doc,position=prefix) == [
                    dict(uri=imported.as_uri(), range=span(lib,"pub/* api */ i32 probe(){return 3;}"))]
                if zero:
                    sample = folder/"replacement.c100"
                    sample.write_bytes(original.replace("provided",edit["newText"]).encode())
                    command([zero.resolve(),"check",sample,"--root",folder])
                    sample.unlink()
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()


def repair_session(exe, stream, folder, mode):
    """Only a successful speculative binding of the current unsaved name qualifies."""
    folder.mkdir()
    entry = folder / "main.c100"
    dep = folder / "helper.c100"
    doc = dict(uri=entry.as_uri())
    launch = [exe, "--stdio", stream]
    if mode == "legacy":
        launch += [folder, ROOT]
    elif mode:
        launch += [folder, ROOT, "--graph" if mode == "graph" else "--entry"]
    lib = "module helper; pub i32 value(){return 1;}"
    dep.write_text(lib)
    source = ("module demo;" + ("import helper;" if mode else "") +
              "\r\ni32 plus(i32 x){return x+1;} i32 plane(i32 x){return x+2;} "
              "i32 plenty(){return 9;} i32 elsewhere(i32 play){return play;}\r\n"
              "i32 main(){/* 🌙 */return plus(40)" + ("+helper.value()" if mode else "") + ";}")
    old = source.replace("plus", "planted")
    entry.write_text(old)
    if mode=="locked":
        pins = folder / "pins"
        pins.mkdir()
        lock = pins / "main.c100.lock"
        pin = command(["/bin/sh", "-c", 'exec "$1" --lock-project < "$2/main.c100" 3< "$2" 4< "$3"',
                       "lock", stream, folder, ROOT])
        lock.write_bytes(pin)
        launch += [pins]
    with subprocess.Popen(launch, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env={"PATH": ""}) as proc:
        try:
            c = Client(proc)
            c.request("initialize")
            c.open(doc["uri"], old)
            typed = source.replace("plus(40)", "pl(40)")
            method = "textDocument/completion"

            def partial(version, text, prefix):
                c.change(doc["uri"], version, text)
                issue, = c.diagnostics(doc["uri"], version)
                at = text.rindex(prefix+"(")
                target = dict(start=position(text[:at]), end=position(text[:at+len(prefix)]))
                assert issue["code"] == "E0301" and issue["range"] == target, issue
                return target

            selected = partial(2, typed, "pl")
            def ask(version, point):
                return c.request(method, textDocument=dict(doc,version=version), position=point)

            point = selected["end"]
            result = ask(2, point)
            if mode == "legacy":
                assert result == []
                c.request("shutdown")
                c.notify("exit")
                assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
                return
            assert not result["isIncomplete"] and [x["label"] for x in result["items"]] == [
                "plus","plane"], result
            for item in result["items"]:
                assert item["textEdit"] == dict(range=selected, newText=item["label"])
            # The old disk buffer, wrong argument count and a local in
            # another function cannot contribute a candidate.
            assert ask(2, selected["start"]) == []
            assert c.request("textDocument/hover", textDocument=doc, position=selected["start"]) is None
            assert not c.request("textDocument/documentSymbol", textDocument=doc)
            assert c.request("textDocument/diagnostic", textDocument=doc)["items"][0]["code"] == "E0301"
            c.send(dict(id=999, method=method, params=dict(textDocument=dict(doc, version=1), position=point)))
            assert c.receive()["error"]["code"] == (-32801 if mode else -32602)
            if mode:
                stamp = dep.stat()
                dep.write_text(lib.replace("value", "other"))
                os.utime(dep, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                assert not ask(2, point)
                dep.write_text(lib)
                if mode=="locked":
                    lock.write_bytes(pin[:-1])
                    assert not ask(2, point)
                    lock.write_bytes(pin)
            assert ask(2, point) == result
            c.notify("textDocument/didChange", textDocument=dict(doc,version=3),
                     contentChanges=[dict(range=selected, text=result["items"][1]["label"])])
            assert not c.diagnostics(doc["uri"],3)
            assert c.request("textDocument/hover", textDocument=doc,
                             position=point)["contents"]["value"] == "i32 plane(i32 x)"
            invalid = typed.replace("pl(40)", "pl(40)+unresolved")
            assert not ask(4, partial(4, invalid, "pl")["end"])
            many = "".join(f"i32 zz{i}(){{return {i};}}" for i in range(10))
            crowded = typed.replace("i32 main()", many+"i32 main()").replace("pl(40)", "zz()")
            page = ask(5, partial(5, crowded, "zz")["end"])
            assert page["isIncomplete"] and [x["label"] for x in page["items"]] == [
                f"zz{i}" for i in range(8)], page
            # A short replacement crosses a position checkpoint in
            # the old name. Check the original UTF-16 span, even with CRLF
            # immediately after the use in the speculative document.
            long_name = "ca" + "n" * 320
            caller = ("module demo;" + ("import helper;" if mode else "") +
                      "\r\nconst i32 capital=1; i32 f(i32 castle){return castle;}"
                      "i32 g(i32 cargo){auto camp=1; bool cancelled=false;"
                      "i32 " + long_name + "=0; /* 🌙 */return " + long_name +
                      "\r\n+1;} i32 main(){return g(40)" + ("+helper.value()" if mode else "") + ";}")
            c.change(doc["uri"], 6, caller)
            assert not c.diagnostics(doc["uri"], 6)
            at = caller.rindex(long_name)
            point = position(caller[:at+2])
            values = ask(6, point)
            assert [(x["label"],x["kind"],x["detail"]) for x in values["items"]] == [
                ("cargo",6,"i32"),("camp",6,"i32")], values
            for item in values["items"]:
                assert item["textEdit"] == dict(range=span(caller,long_name,1), newText=item["label"])
            # No unrelated function's parameter, incompatible bool or
            # module constant may replace an already-bound local.
            assert c.request("textDocument/hover", textDocument=doc, position=point)[
                "contents"]["value"] == "i32 " + long_name
            damaged = caller[:at+2] + caller[at+len(long_name):]
            c.change(doc["uri"], 7, damaged)
            issue, = c.diagnostics(doc["uri"], 7)
            assert issue["code"] == "E0301" and issue["range"]["end"] == point
            values = ask(7, point)
            assert [x["label"] for x in values["items"]] == ["capital","cargo","camp",long_name], values
            for item in values["items"]:
                assert item["textEdit"] == dict(range=issue["range"], newText=item["label"])
            assert entry.read_bytes() == old.encode()
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()


def scalar_hovers(args, folder, direct):
    """Match stage-zero scalar display without turning explicit types into inlay hints."""
    uri = (folder / "scalar aliases.c100").as_uri()
    kinds = ["bool", "i8", "i16", "i32", "i64", "u8", "u16", "u32", "u64", "isize", "usize", "f32", "f64"]
    with subprocess.Popen(args, env={"PATH": ""}, cwd=folder, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as proc:
        try:
            c = Client(proc)
            c.request("initialize", capabilities=RENAME_CAPS)
            c.open(uri, "module demo; i32 seed(){return 0;}")
            for version, kind in enumerate(kinds, 2):
                text = (f"module demo; type Count={kind}; type Amount=Count; T id<T>(T z){{return z;}}\r\n"
                        "Amount bump(Count input){/* 🌙 */ const Amount typed=input;"
                        "auto inferred=id::<Count>(typed);return inferred;}")
                c.change(uri, version, text)
                assert not c.diagnostics(uri, version)
                doc = dict(uri=uri, version=version)
                for word in ("input", "typed", "inferred"):
                    for n in range(2):
                        where = span(text, word, n)
                        hover = c.request("textDocument/hover", textDocument=doc, position=where["start"])
                        assert hover["contents"]["value"] == f"{kind} {word}", hover
                        if n or direct:  # Hosted declarations select the written type prefix too.
                            assert hover["range"] == where, hover
                if direct:
                    hints = c.request("textDocument/inlayHint", textDocument=doc, range=span(text, text))
                    assert hints == [dict(kind=1, position=span(text, "inferred")["end"], label=f": {kind}")], hints
                    if kind == "i32":
                        target = span(text, "typed", 1)["start"]
                        assert c.request("textDocument/definition", textDocument=doc, position=target) == [
                            dict(uri=uri, range=span(text, "const Amount typed=input;"))]
                        changes = c.request("textDocument/rename", textDocument=doc,
                                            position=target, newName="itemCount")
                        assert changes == dict(documentChanges=[dict(textDocument=doc, edits=[
                            dict(range=span(text, "typed", i), newText="itemCount") for i in range(2)])]), changes
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


def qualifier_navigation(args, folder, direct):
    """Only checked module members can lend their binding to a qualifier."""
    uri = (folder / "qualifiers.c100").as_uri()
    dep = folder / "pkg/helper.c100"
    dep.parent.mkdir(exist_ok=True)
    step = "pub i32 step(i32 x){return x+1;}"
    alias = "pub type Count=i32;"
    library = ("module pkg.helper; " + alias + " pub struct Data{i32 step;}; " +
               step + " pub T id<T>(T x){return x;}")
    dep.write_text(library)
    dep.with_name("wrapper.c100").write_text("module pkg.wrapper; import pkg.helper; pub type Row=helper.Data;")
    first = "helper /* 🌙 .notAName */ . // line\r\n step"
    second = "helper. /* 🌙 */ step"
    text = ("module app; import pkg.helper; helper.Count pass(helper.Count x){"
            "/* helper.fake */ return " + first + "(x)+" + second + "(x)+helper.id::<i32>(x);}")
    with subprocess.Popen(args, env={"PATH": ""}, cwd=folder, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as proc:
        try:
            c = Client(proc)
            c.request("initialize")
            c.open(uri, text)

            def query(method, pos, **params):
                return c.request("textDocument/"+method, textDocument=dict(uri=uri), position=pos, **params)

            target = dict(uri=dep.as_uri(), range=span(library, step))
            uses = [dict(uri=uri, range=span(text, token)) for token in (first, second)]
            dot = span(text, ". // line")["start"]
            # Both servers include the qualifier when the cursor lands on
            # the member itself, at either end of its identifier.
            positions = [(span(text, first)["start"], 0), (dot, 0), (span(text, second)["start"], 1)]
            for n in (0, 1):
                member = span(text, "step", n)
                last = dict(member["end"], character=member["end"]["character"]-1)
                positions.extend([(member["start"], n), (last, n)])
                # The C99 index also exposes the enclosing function at
                # unbound positions. Neither server may select step here.
                after = query("hover", member["end"])
                if direct:
                    assert after is None
                else:
                    assert after["contents"]["value"] == "helper.Count pass(helper.Count x)"
                assert not query("references", member["end"], context=dict(includeDeclaration=False))
            for pos, site in positions:
                assert query("definition", pos) == [target]
                hover = query("hover", pos)
                assert hover["contents"]["value"] == "pub i32 step(i32 x)", hover
                assert hover["range"] == uses[site]["range"]
                assert query("references", pos, context=dict(includeDeclaration=False)) == uses
                if direct:
                    assert query("documentHighlight", pos) == [dict(range=u["range"]) for u in uses]
            assert query("definition", span(text, "helper.Count")["start"]) == [
                dict(uri=dep.as_uri(), range=span(library, alias))]
            generic = query("hover", span(text, "helper.id")["start"])
            assert generic["contents"]["value"] == "pub T id<T>(T x)\n\nType arguments i32"
            assert generic["range"] == span(text, "helper.id")
            assert query("hover", span(text, "id::")["start"]) == generic
            assert query("definition", span(text, "pkg.helper")["start"]) == []
            if direct:
                assert query("definition", span(text, "helper.fake")["start"]) == []
            # No cached qualifier survives a dependency or overlay change.
            stamp = dep.stat()
            dep.write_text(library.replace("step(", "skip("))
            os.utime(dep, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            assert query("hover", dot) is None and not query("definition", dot)
            dep.write_text(library)
            assert query("definition", dot) == [target]
            # A local named like a transitive module owns a field named
            # like a function in that module, declared in the same file.
            local = "module app; import pkg.wrapper; i32 pass(wrapper.Row helper){return helper.step;}"
            c.change(uri, 2, local)
            assert not c.diagnostics(uri, 2)
            assert query("definition", span(local, "helper.step")["start"]) == [
                dict(uri=uri, range=span(local, "wrapper.Row helper"))]
            assert query("definition", span(local, "step")["start"]) == [
                dict(uri=dep.as_uri(), range=span(library, "i32 step;"))]
            if direct:
                assert not query("definition", span(local, ".step")["start"])
                assert query("hover", span(local, ".step")["start"]) is None
                field = span(local, "step")
                assert query("hover", field["start"])["range"] == field
                assert query("references", field["start"], context=dict(includeDeclaration=False)) == [
                    dict(uri=uri, range=field)]
                assert query("documentHighlight", field["start"]) == [dict(range=field)]
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


def scalar_dependency(args, folder, direct):
    uri = (folder / "scalar user.c100").as_uri()
    dep = folder / "scalar_alias.c100"
    text = ("module client; import scalar_alias; type Scale=scalar_alias.Count; const Scale START=1;"
            "Scale pass(scalar_alias.Count count, scalar_alias.Data row){"
            "const scalar_alias.Count value=count; return value+row.amount+scalar_alias.VALUE+START;}")
    template = ("module scalar_alias; pub type Count=%s; pub struct Data{Count amount;};"
                "pub const Count VALUE=1;")
    dep.write_text(template % "i32")
    stamp = dep.stat()
    with subprocess.Popen(args, env={"PATH": ""}, cwd=folder, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as proc:
        try:
            c = Client(proc)
            c.request("initialize", capabilities=RENAME_CAPS)
            c.open(uri, text)
            doc = dict(uri=uri)
            # No root edit. Keep the dependency size and timestamp too.
            for ty in ("i32", "u32", "bad", "i32"):
                dep.write_text(template % ty)
                os.utime(dep, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                for word in ("count", "value", "Scale", "START", "Count", "amount", "VALUE"):
                    where = span(text, word, int(word not in ("amount", "VALUE")))
                    result = c.request("textDocument/hover", textDocument=doc, position=where["start"])
                    if ty == "bad":
                        assert result is None, result
                    else:
                        assert result["contents"]["value"] == f"{ty} {word}", result
                        if word in ("Count", "VALUE"):
                            where = span(text, "scalar_alias."+word, int(word=="Count"))
                        if direct or word != "amount":
                            assert result["range"] == where, result
            if direct:
                symbols = c.request("textDocument/documentSymbol", textDocument=doc)
                assert [(x["kind"], x["name"]) for x in symbols] == [(26,"Scale"),(14,"START"),(12,"pass")]
                assert c.request("textDocument/inlayHint", textDocument=doc, range=span(text, text)) == []
                for word in ("Scale", "START", "Count", "amount", "VALUE"):
                    point = span(text, word)["start"]
                    assert c.request("textDocument/prepareRename", textDocument=doc, position=point) is None
                for token, decl in (("scalar_alias.Count", "pub type Count=i32;"),
                                    ("scalar_alias.VALUE", "pub const Count VALUE=1;"),
                                    ("amount", "Count amount;")):
                    point = span(text, token)["start"]
                    target = c.request("textDocument/definition", textDocument=doc, position=point)
                    assert target == [dict(uri=dep.as_uri(), range=span(template % "i32", decl))], target
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


def batch_hovers(args, folder):
    """Resolve intrinsics from checked calls and never from spelling alone."""
    uri = (folder / "batch.c100").as_uri()
    doc = {"uri": uri}
    batch = (ROOT / "examples/parallel/batch.c100").read_text()
    source = batch.replace("parallel_map(", "/*🌙 parallel_map */ (parallel_map)(")
    other = (ROOT / "examples/parallel/try_map.c100").read_text()
    with subprocess.Popen(args, env={"PATH": ""}, cwd=folder,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            client = Client(proc)
            client.request("initialize", capabilities=RENAME_CAPS)
            client.open(uri, source)

            def ask(method, where, **extra):
                return client.request("textDocument/" + method, textDocument=doc,
                                      position=where["start"], **extra)

            def check(name, result, where):
                data = ask("hover", where)
                assert data["range"] == where
                assert data["contents"]["kind"] == "plaintext"
                signature = name+"(input, output, worker[, workers]) -> "+result
                assert data["contents"]["value"].startswith(signature)
                assert "Default 1 worker" in data["contents"]["value"]
                if name=="parallel_map":
                    assert "auto output = parallel_map(input, worker)" in data["contents"]["value"]
                assert ask("definition", where) == []
                assert ask("references", where, context={"includeDeclaration": True}) == []
                assert ask("documentHighlight", where) == []
                assert ask("prepareRename", where) is None

            assert ask("hover", span(source, "parallel_map")) is None
            check("parallel_map", "void", span(source, "parallel_map", 1))
            assert [s["name"] for s in client.request("textDocument/documentSymbol",
                                                       textDocument=doc)] == ["add_five", "main"]
            client.change(uri, 2, other)
            assert not client.diagnostics(uri, 2)
            for index in (0, 1):
                check("parallel_try_map", "Result<usize, usize>", span(other, "parallel_try_map", index))
            shadow = "module s;i32 parallel_map(i32 n){return n;}i32 f(){return parallel_map(1);}"
            client.change(uri, 3, shadow)
            assert not client.diagnostics(uri, 3)
            use = span(shadow, "parallel_map", 1)
            assert ask("hover", use)["contents"]["value"].startswith("i32 parallel_map(i32 n)")
            assert len(ask("definition", use)) == 1
            if "--graph" in args:
                # A navigation row for a dependency must use that file's
                # bytes. It cannot become a declaration in this buffer.
                (folder / "jobs.c100").write_text(
                    batch.replace("module batch;", "module jobs;").replace("i32 main()", "pub i32 start()"))
                app = "module app;import jobs;i32 main(){return jobs.start();}"
                client.change(uri, 4, app)
                assert not client.diagnostics(uri, 4)
                imported = ask("hover", span(app, "start"))
                assert "i32 start()" in imported["contents"]["value"], imported
            client.change(uri, 5, source.replace("add_five, 3", "missing"))
            assert client.diagnostics(uri, 5)
            assert ask("hover", span(source, "parallel_map", 1)) is None
            # A partial spelling need not occur in full anywhere in
            # the document. The compiler must check the replacement.
            def complete(version, text, prefix, name, detail=None):
                client.change(uri, version, text)
                assert client.diagnostics(uri, version)
                where = span(text, prefix)
                reply = ask("completion", {"start": where["end"]})
                if not name:
                    assert reply == [], reply
                    return
                item, = reply["items"]
                assert not reply["isIncomplete"]
                assert item["label"] == name and item["kind"] == 3
                assert item["textEdit"] == {"range": where, "newText": name}
                assert item["detail"].startswith(detail), item
                assert ask("hover", where) is None

            partial = batch.replace("parallel_map", "/*🌙*/parallel_").replace(
                "view(input, 0, 5), view_mut(output, 0, 5), add_five, 3", "input, output, add_five")
            complete(6, partial, "parallel_", "parallel_map", "parallel_map(input, output, worker[, workers]) -> void")
            trial = other.replace("parallel_try_map", "parallel_tr", 1)
            complete(7, trial, "parallel_tr", "parallel_try_map",
                     "parallel_try_map(input, output, worker[, workers]) -> Result<usize, usize>")
            complete(8, partial.replace("input, output,", "input, input,"), "parallel_", None)
            complete(9, partial.replace("add_five);", "missing);"), "parallel_", None)
            complete(10, "module s;i32 f(){return parallel_m(1);}i32 parallel_map(i32 n){return n;}",
                "parallel_m", "parallel_map", "i32 parallel_map(i32 n)")
            complete(11, "module s;#pure #terminates i32 keep(i32 x){return x;}"
                         "void f(i32[2] input){auto output=parallel_(input,keep);}",
                     "parallel_", "parallel_map", "parallel_map(input, output, worker[, workers]) -> void")
            from test_seed_parallel_map import INDEXED
            client.change(uri, 12, INDEXED)
            assert not client.diagnostics(uri, 12)
            head = span(INDEXED, "parallel")
            assert ask("hover", head)["contents"]["value"].startswith("parallel for (i in input")
            assert ask("definition", head) == []
            index_hover = ask("hover", span(INDEXED, "position", 2))
            assert index_hover["contents"]["value"] == "usize position"
            for name, index in (("input", 2), ("position", 1), ("position", 2)):
                target = ask("definition", span(INDEXED, name, index))
                declaration = ("parallel for (position" if name=="position"
                               else "u32[5] input = [5, 4, 1, 2, 3];")
                assert target == [{"uri": uri, "range": span(INDEXED, declaration)}], target
            for version, expr, msg in (
                (13, INDEXED.replace("input[position]", "input[x]"), "Expected the parallel for index"),
                (14, INDEXED.replace("input[position]", "output[position]"), "Expected the parallel for input"),
                (15, INDEXED.replace("input, 3", "input, output"), "Expected usize, got array"),
                (16, INDEXED.replace("position in", "position of"), "Expected 'in'"),
            ):
                client.change(uri, version, expr)
                assert msg in client.diagnostics(uri, version)[0]["message"]
            from test_seed_parallel_map import IN_PLACE
            client.change(uri, 17, IN_PLACE)
            assert not client.diagnostics(uri, 17)
            hint = ask("hover", span(IN_PLACE, "parallel"))
            assert "in-place array" in hint["contents"]["value"]
            refs = ask("references", span(IN_PLACE, "input"), context={"includeDeclaration": True})
            assert {r["range"]["start"]["character"] for r in refs
                    if r["range"]["start"]["line"] == span(IN_PLACE, "parallel")["start"]["line"]} == {
                    span(IN_PLACE, "input", i)["start"]["character"] for i in range(1, 4)}
            from test_seed_parallel_map import PAIR
            client.change(uri, 18, PAIR)
            assert not client.diagnostics(uri, 18)
            assert "Two workers, one join" in ask("hover", span(PAIR, "parallel"))["contents"]["value"]
            assert ask("definition", span(PAIR, "job", 1)) == ask("definition", span(PAIR, "job", 2))
            refs = ask("references", span(PAIR, "job"), context={"includeDeclaration": True})
            assert len(refs) == 3, refs
            client.change(uri, 19, PAIR.replace("job(b)", "job(left)"))
            assert "Expected independent parallel outputs" in client.diagnostics(uri, 19)[0]["message"]
            from test_seed_parallel_map import PAIR_DISTINCT
            client.change(uri, 20, PAIR_DISTINCT)
            assert not client.diagnostics(uri, 20)
            for worker in ("job", "other"):
                refs = ask("references", span(PAIR_DISTINCT, worker), context={"includeDeclaration": True})
                use = span(PAIR_DISTINCT, worker, 1)
                assert len(refs) == 2 and use in [r["range"] for r in refs], refs
                definition, = ask("definition", use)
                assert definition["range"]["start"]["line"] == span(PAIR_DISTINCT, worker)["start"]["line"]
            client.request("shutdown")
            client.notify("exit")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


def nav_versions(stream):
    # Always emit the oldest sufficient table, including a NAV5 local
    # without an inferred binding or a specialization argument table.
    cases = [(2, "i32 f(i32 n){return n;}"),
             (3, "T id<T>(T n){return n;} i32 f(){return id::<i32>(1);}"),
             (4, "i32 f(i32 n){auto x=n;return x;}"),
             (5, "i32 f(){const i32 x=42;return x;}"),
             (6, "type A=i32; A f(A n){return n;}"),
             (6, "pub const i32 START=1;")]
    cases.append((7, "#pure #terminates i32 keep(i32 n){return n;}"
                     "void go(){i32[1] a=[1];i32[1] b=[0];parallel_map(a,b,keep);} type A=i32;"))
    for version, body in cases:
        table = command([stream, "--navigation"], ("module test; "+body).encode())
        assert table.startswith(b"NAV"+bytes([version])), table
        if version >= 5:
            assert table[4:7] == bytes(3) and b"i32\0" in table


def inferred_locals(args, folder, direct):
    # Same spelling in two functions, an astral prefix and alias
    # expansion. Compare scalar results and spans with the hosted server.
    source = ("module demo; type Count=i32; struct Pair{i32 left;i32 right;}; enum Mark{Up,Down};\r\n"
              "Count number(){return 9;} T id<T>(T x){return x;}\n"
              "i32 change(){auto found=false; #check(!found); return 0;}\n"
              "i32 main(){/*🌙*/ const auto found=number(); auto other=id::<u16>(43); "
              "auto floating=1.25; auto pair=Pair{left:3,right:4}; auto mark=Mark.Up; "
              "auto list=[found,2]; auto part=view(list,0,2); auto callback=number;"
              "return part[0]+callback()+pair.left;}")
    uri = (folder / "local types.c100").as_uri()
    doc = {"uri": uri}
    with subprocess.Popen(args, env={"PATH": ""}, cwd=folder,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            client = Client(proc)
            client.request("initialize")
            client.open(uri, source)

            def ask(method, pos, **kw):
                return client.request("textDocument/"+method, textDocument=doc, position=pos, **kw)

            def check(text, name, value, occurrence=0):
                where = span(text, name, occurrence)
                info = ask("hover", where["start"])
                assert info["contents"]["value"] == value+" "+name, info
                if direct:
                    assert info["range"] == where
                return info

            for n in (0, 1):
                check(source, "found", "bool", n)
            for n in (2, 3):
                check(source, "found", "i32", n)
            check(source, "other", "u16")
            check(source, "floating", "f64")
            use = span(source, "found", 3)
            decl = span(source, "const auto found=number();")
            assert ask("definition", use["start"]) == [dict(uri=uri, range=decl)]
            refs = ask("references", use["start"], context={"includeDeclaration": True})
            assert len(refs)==2 and all(dict(uri=uri, range=r) in refs for r in (decl, use)), refs
            if direct:
                check(source, "list", "i32[2]")
                check(source, "part", "slice<i32>", 1)
                check(source, "pair", "demo.Pair", 1)
                check(source, "mark", "demo.Mark")
                check(source, "callback", "fn()->i32", 1)

                def hints(area):
                    return client.request("textDocument/inlayHint", textDocument=doc, range=area)

                expected = [{"kind": 1, "position": span(source, name, n)["end"], "label": ": "+ty}
                            for name, n, ty in (
                                ("found", 0, "bool"), ("found", 2, "i32"), ("other", 0, "u16"),
                                ("floating", 0, "f64"), ("pair", 0, "demo.Pair"), ("mark", 0, "demo.Mark"),
                                ("list", 0, "i32[2]"), ("part", 0, "slice<i32>"), ("callback", 0, "fn()->i32"))]
                assert hints(span(source, source)) == expected
                # The anchor is after the identifier. Both range boundaries
                # use the UTF-16 coordinates of the unsaved document.
                start, stop = [x["position"] for x in expected[1:3]]
                assert hints(dict(start=start, end=stop)) == expected[1:2]
                assert not hints(dict(start=start, end=start))
                assert not hints(span(source, "other"))
                assert "Type arguments u16" in ask("hover", span(source,"id",1)["start"])["contents"]["value"]
            updated = source.replace("u16", "u32")
            client.change(uri, 2, updated)
            assert not client.diagnostics(uri, 2)
            check(updated, "other", "u32")
            if direct:
                assert hints(span(updated, updated))[2]["label"] == ": u32"
                client.change(uri, 3, updated.replace("number();", "absent();"))
                assert client.diagnostics(uri, 3)[0]["code"] == "E0301"
                assert ask("hover", use["start"]) is None
                assert not hints(span(updated, updated))
                assert not ask("documentHighlight", use["start"])
                for version, (file, expectations) in enumerate([
                    ("ownership", [("answer", "own i32*"), ("shared", "i32*"),
                                   ("scale", "closure fn(i32)->i32")]),
                    ("async", [("left", "Join<u32>")]),
                    ("cancel", [("child", "Join<Result<u8,cancellation.Failure>>")]),
                ], 4):
                    text = (ROOT / "examples" / (file+".c100")).read_text()
                    client.change(uri, version, text)
                    assert not client.diagnostics(uri, version)
                    labels = hints(span(text, text))
                    for name, value in expectations:
                        check(text, name, value)
                        assert dict(position=span(text, name)["end"], kind=1, label=": "+value) in labels
            client.request("shutdown")
            client.notify("exit")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


def compiler_edit(args, folder):
    # A real compiler translation unit exercises large escaped frames, the
    # child diagnostics channel and a byte-exact repair of the last success.
    source = (ROOT / "compiler/seed.c100").read_text()
    uri = (folder / "seed.c100").as_uri()
    with subprocess.Popen(args, cwd=folder, env={"PATH": ""}, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as proc:
        try:
            c = Client(proc)
            c.request("initialize")
            c.open(uri, source)
            doc = {"uri": uri}
            outline = c.request("textDocument/documentSymbol", textDocument=doc)
            assert len(outline) > 1000
            selected, = [s for s in outline if s["name"] == "lookupIn"]
            assert selected["selectionRange"] == span(source, "lookupIn")
            target = dict(textDocument=doc, position=span(source, "lookupIn", 1)["start"])
            assert c.request("textDocument/definition", **target) == [
                {"uri": uri, "range": selected["range"]}]
            assert "i32 lookupIn" in c.request("textDocument/hover", **target)["contents"]["value"]
            refs = c.request("textDocument/references", **target, context={"includeDeclaration": False})
            assert len(refs) >= 5 and {"uri": uri, "range": span(source, "lookupIn", 1)} in refs
            for version, text in ((2, "xx <= c"), (3, "48 <= c")):
                c.notify("textDocument/didChange", textDocument={"uri": uri, "version": version},
                         contentChanges=[{"text": text, "range": span(source, "48 <= c")}])
                issues = diagnostics(c, uri, version)
                if version == 2:
                    where = span(source, "48 <= c")
                    where["end"]["character"] = where["start"]["character"] + 2
                    assert issues == [("E0301", where, 1, "c100")]
                else:
                    assert not issues and c.stats["diagnostic_reused"]
            # Exercise comments throughout the compiler before returning to
            # a changed token. These are successive ranged edits, not undo.
            for version, suffix in [(4, " /* first */"), (5, " /* second */")]:
                c.notify("textDocument/didChange", textDocument=dict(doc, version=version),
                         contentChanges=[{"text": "48 <= c" + suffix, "range": span(source, "48 <= c")}])
                assert not c.diagnostics(uri, version) and c.stats["diagnostic_reused"]
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


def diagnostic_details(launch, folder, reference=False):
    """Use only checked source spans and reject stale diagnostic reasons."""
    shared = [
        ("Result<u8,u32> get (){return Err(1);}Result<u8,i32> f(){return get();}",
         "E0400", "get()", "Incompatible Result payload types"),
        ("Option<fn(u32)->u32> get (){return None;}Option<fn(i32)->i32> f(){return get();}",
         "E0400", "get()", "Incompatible Option payload types"),
        ("Option<u8> get (){return None;}Result<u8,i32> f(){return get();}",
         "E0400", "get()", "Expected Result, got Option"),
        ("Result<u8,i32> get (){return Err(1);}Option<u8> f(){return get();}",
         "E0400", "get()", "Expected Option, got Result"),
        ("#pure #terminates i32 keep(i32 x){return x;}void f(slice<i32> a){auto b=parallel_map(a,keep);}",
         "E0400", "parallel_map(a,keep)", "Returning parallel_map requires a named fixed array"),
        ("void f(i32[2] a){auto b=parallel_map(a,keep);}#pure #terminates Option<i32> keep(i32 x){return Some(x);}",
         "E0400", "keep", "Returning parallel_map requires a scalar worker result"),
        ("void f(){parallel_map();}", "E0400", "parallel_map()",
         "Expected parallel_map(input, output, worker[, workers])"),
        ("void f(){parallel_try_map(0,1);}", "E0400", "parallel_try_map(0,1)",
         "Expected parallel_try_map(input, output, worker[, workers])"),
        ("void f(){parallel_try_map(1,2,3,1);}", "E0500", "parallel_try_map(1,2,3,1)",
         "parallel_try_map requires a shared input and exclusive output view"),
        ("void f(){u32[1] a=[1];u32[1] b=[2];parallel_map(view(a,0,1),view_mut(b,0,1),false,1);}",
         "E0400", "false", "Expected a named #pure #terminates scalar worker matching the input"),
        ("i32 f(){return fn()->Option<i32>{return false;};}",
         "E0400", "false", "Expected Option, got bool"),
        ("void f(){i32 x=1;auto a=alloc(fn[x]()->Result<i32,u8>{return true;});}",
         "E0400", "true", "Expected Result, got bool"),
        ("i32 f(){return fn()->i32{return true;};}",
         "E0400", "true", "Expected i32, got bool"),
        ("Option<i32> f(){i32 a=1;return (Some)(&a);}", "E0400", "&a", "Expected i32, got pointer"),
        ("Option<u8> f(){u8[1] a=[1];return (Some)(view(a,0,1));}",
         "E0400", "view(a,0,1)", "Expected u8, got slice"),
        ("type F=fn(i32 view)->i32 #requires(true);", "E0302", "i32 view",
         "Name 'view' is reserved or already visible"),
        ("type F=fn(i32 view,u32 /* λ */ view)->i32;", "E0302", "u32 /* λ */ view", "Duplicate name 'view'"),
        ("struct Row{i32 free;u8 free;};", "E0302", "u8 free;", "Duplicate name 'free'"),
        ("const i32 input=1; void f(i32 /* λ */ input){}", "E0302", "i32 /* λ */ input",
         "Name 'input' is reserved or already visible"),
        ("type F=fn(void /* λ */ x)->void;", "E0400", "void /* λ */ x", "Parameter cannot be void"),
        ("type F=fn(void n,fn(i32)->void n)->void;", "E0302", "fn(i32)->void n", "Duplicate name 'n'"),
        ("const bool K=false && cast<bool>(1);", "E0400", "cast<bool>(1)",
         "cast requires numeric source and destination"),
        ("const i32[2] V=[1,2];", "E0400", "const i32[2] V=[1,2];", "Expected a scalar constant"),
        ("const i32 V=cast<i32>(1.0);", "E0400", "cast<i32>(1.0)",
         "Floating constants require a literal or a constant reference"),
        ("const bool K=true || (1.0%2.0==0.0);", "E0400", "1.0%2.0", "Remainder requires integers"),
        ("void f(){auto a=abs(false);}", "E0400", "abs(false)", "abs requires floating operands"),
        ("void f(i32 n){auto a=fma(0,n,1);}", "E0400", "fma(0,n,1)", "fma requires floating operands"),
        ("bool f(){return finite(true);}", "E0400", "finite(true)", "finite requires floating operands"),
        ("f64 loss(f64 x,f64 y)#ensures(abs(real(result)-real(x)*real(y))<=rational(1,0)){return x*y;}",
         "E0400", "rational(1,0)", "Expected rational(u64 literal, positive u64 literal)"),
        ("type Empty=void*;", "E0400", "void*", "Expected a value"),
        ("type Empty=Result<void,i32*>;", "E0400", "Result<void,i32*>", "Expected a value"),
        ("type Big=u8[18446744073709551616];", "E0401", "u8[18446744073709551616]", "Integer is out of range"),
        ("i64 f(){return -18446744073709551616;}", "E0401", "-18446744073709551616", "Integer is out of range"),
        ("type Empty=u8[0];", "E0400", "u8[0]", "Array length must be positive"),
        ("type Big=u8[1152921504606846976];", "E0400", "u8[1152921504606846976]",
         "Array size overflows target address space"),
        ("pub struct Big{u8[1152921504606846975] a;u8 b;};", "E0400",
         "pub struct Big{u8[1152921504606846975] a;u8 b;};", "Record size overflows target address space"),
        ("type Big=Option<u8[1152921504606846975]>;", "E0400", "Option<u8[1152921504606846975]>",
         "Tagged value overflows target address space"),
        ("type main=i32;", "E0400", "type main=i32;", "Expected i32 main() with no arguments"),
        ("i32 f(){return;}", "E0400", "return;", "Return value required"),
        ("void f(){return Some(missing);}", "E0400", "Some(missing)", "Expected an Option or Result type for 'Some'"),
        ("void f(){return ((Some))(missing);}", "E0400", "Some))(missing)",
         "Expected an Option or Result type for 'Some'"),
        ("Option<i32> f(){return (None)();}", "E0400", "None", "Expected an Option or Result type for 'None'"),
        ("Option<i32> f(){return (Some)(true);}", "E0400", "true", "Expected i32, got bool"),
        ("Option<i32> f(){return Ok(1);}", "E0400", "Ok", "Invalid alternative 'Ok' for Option"),
        ("Result<i32,bool> f(){return Err();}", "E0400", "Err()", "'Err' requires one payload"),
        ("void f(){return [1,true];}", "E0400", "1", "Expected bool, got i32"),
        ("void f(){return 1+true;}", "E0400", "1", "Expected bool, got i32"),
        ("void f(){return f()+1;}", "E0400", "1", "Expected void, got i32"),
        ("void f(){return f()!=f();}", "E0400", "f()!=f()", "Incompatible operands for '!='"),
        ("void f(){(free)();}", "E0400", "free)()", "Missing argument to free"),
        ("void f(){auto x=((alloc))();}", "E0400", "alloc))()", "Missing argument to alloc"),
        ("void f(){auto x=(alloc)(1,2);}", "E0400", "alloc)(1,2)", "Expected alloc(arena, value)"),
        ("void f(){return view(missing);}", "E0400", "view(missing)", "View requires a source, lower and upper bounds"),
        ("void f(){return view_mut();}", "E0400", "view_mut()", "Missing argument to view_mut"),
        ("async T id<T>(T x){return x;}i32 f(){return await id::<i32>(42);}", "E0400",
         "await id::<i32>(42)", "This operation requires an async function body"),
        ("i32 f(){scope {return 42;}}", "E0400", "scope {return 42;}",
         "This operation requires an async function body"),
        ("async i32 f(){return spawn missing();}", "E0400", "spawn missing()",
         "spawn requires an enclosing scope"),
        ("async i32 f(){return await value();} i32 value(){return 42;}", "E0400", "value()",
         "Expected a task or join handle"),
        ("i32 f(){return await x.foo::<i32>(1);}", "E0400", "await x.foo::<i32>(1)",
         "This operation requires an async function body"),
        ("async i32 f(){return spawn missing::<i32>(1);}", "E0400", "spawn missing::<i32>(1)",
         "spawn requires an enclosing scope"),
        ("async i32 run(i32 f){return await f::<i32>(5);}", "E0400", "f::<i32>(5)",
         "Expected a named generic function"),
        ("async i32 f(){return (fn()->i32{return await(missing::<i32>(5));})();}", "E0301",
         "await", "Unknown name 'await'"),
        ("async i32 f(){scope{return spawn f();}}", "E0400", "spawn f()", "Expected i32, got join handle"),
        ("async i32 f (){return f();}", "E0400", "f()", "Expected i32, got cold task"),
        ("async i32 f (){return f()+1;}", "E0400", "f()", "Expected i32, got cold task"),
        ("async Option<i32> f (){return f();}", "E0400", "f()", "Expected Option, got cold task"),
        ("async Result<i32,bool> f(){scope{return spawn f();}}", "E0400", "spawn f()",
         "Expected Result, got join handle"),
        ("async i32[2] f (){return f();}", "E0400", "f()", "Expected array, got cold task"),
        ("i32 f(){return alloc::<i32>(42);}", "E0301", "alloc", "Unknown name 'alloc'"),
        ("void f() #requires(missing::<i32>(true)){}", "E0400", "missing::<i32>(true)",
         "Calls are forbidden in specifications and constants"),
        ("async i32 f (){return f()+1+2;}", "E0400", "f()", "Expected i32, got cold task"),
        ("async bool f(){return 7==f();}", "E0400", "7", "Expected cold task, got i32"),
        ("async bool f(){scope{auto h=spawn f();return h==false;}}", "E0400", "false",
         "Expected join handle, got bool"),
        ("async bool f(){scope{auto h=spawn f();return h==h;}}", "E0400", "h==h",
         "Incompatible operands for '=='"),
        ("struct /* 🌙 */ Item{i32 n;};type Box=Item;async Box f (){return f();}",
         "E0400", "f()", "Expected Item, got cold task"),
        ("struct Item{i32 n;};async bool f(){return f()==Item{n:1};}", "E0400", "Item{n:1}",
         "Expected cold task, got Item"),
        ("u64 g(u64 x){return x;}async u64 f (){return g((f()+1));}", "E0400", "f()",
         "Expected u64, got cold task"),
        ("async Result<i32,u64> f (){return Ok(Err(f()+1)?);}", "E0400", "f()",
         "Expected u64, got cold task"),
        ("void f(){u64 x=1+true;}", "E0400", "true", "Expected u64, got bool"),
        ("async i32 f(){return await (missing()?);}", "E0400", "missing()?",
         "To propagate after suspension, write (await task)?"),
        ("async i32 f(){return await 42;}", "E0400", "42", "Expected a named handle or a cold call"),
        ("void f(){continue;}", "E0400", "continue;", "Expected an enclosing loop"),
        ("void f(){while(true){break;missing();}}", "E0400", "missing();", "Unreachable statement"),
        ("void f(){i32 a=1;auto p=&a;*p=2;}", "E0400", "*p", "Expected a writable place"),
        ("void f(){missing;}", "E0400", "missing;", "Expression statement must be a void call or void await"),
        ("void f(){return (1+2);}", "E0400", "1+2", "Expected void, got i32"),
        ("void f(){void x=(1+2);}", "E0400", "1+2", "Expected void, got i32"),
        ("void f(){void x=-2147483649;}", "E0401", "-2147483649", "Literal is outside i32 range"),
        ("struct Row{i32 n;};void f(){void x=Row{n:1};}", "E0400", "Row{n:1}", "Expected void, got Row"),
        ("type V=void;void f (){const V x=f();}", "E0400", "f()", "Expected a value"),
        ("void f(){return [1,2];}", "E0400", "[1,2]", "Expected void, got array"),
        ("void f(){i32 a=1;return &a;}", "E0400", "&a", "Expected void, got pointer"),
        ("void f(){i32[2] a=[1,2];return view(a,0,1);}", "E0400", "view(a,0,1)", "Expected void, got slice"),
        ("i32 f(){return g();} void g(){}", "E0400", "g()", "Expected i32, got void"),
        ("void f(){return g();} void g(){}", "E0400", "g()", "Expected a value"),
        ("T main<T>(T x){return x;}", "E0400", "T main<T>(T x){return x;}",
         "Only ordinary named functions may be generic"),
        ("i32 f(i32 x){return x;} i32 g(){return f();}", "E0400", "f()", "Too few arguments"),
        ("i32 f(){return 0;} i32 g(){return f(123);}", "E0400", "123", "Too many arguments"),
        ("i32 f(i32 x){return x;} i32 g(){return f(1,456);}", "E0400", "456", "Too many arguments"),
        ("const i32 f=0; i32 call(){return f();}", "E0400", "f()", "Expected a callable value"),
        ("bool f(i32[2] x) #requires(x[unknown]==1){return true;}", "E0400", "x[unknown]",
         "Forbidden expression in specification or constant"),
        ("const i32 K=missing();", "E0400", "missing()",
         "Calls are forbidden in specifications and constants"),
        ("struct R{i32 n;};void f(R x) #requires(x.n>0){}", "E0400", "x.n",
         "Only .len or enum members are permitted in specifications"),
        ("void f() #requires(missing()?){}", "E0400", "missing()?",
         "Propagation is forbidden in specifications and constants"),
        ("void f() #ensures(result){}", "E0400", "result", "result requires a non-void postcondition"),
        ("const bool K=finite(0.5);", "E0400", "finite(0.5)", "Floating intrinsic in constant"),
        ("const i32 K=*ptr;", "E0400", "*ptr", "Forbidden operation in a specification or constant"),
        ("const i32 K=Some(1);", "E0400", "Some(1)", "Expected an Option or Result type for 'Some'"),
        ("i32 Some(i32 x){return x;}const i32 K=Some(1);", "E0400", "Some(1)",
         "Calls are forbidden in specifications and constants"),
        ("const i32 K=None;", "E0400", "None", "Expected an Option or Result type for 'None'"),
        ("const i32 K=Ok(1);", "E0400", "Ok(1)", "Expected an Option or Result type for 'Ok'"),
        ("const i32 K=Err(1);", "E0400", "Err(1)", "Expected an Option or Result type for 'Err'"),
        ("i32 f(){i32 n=2;return n();}", "E0400", "n()", "Expected a callable value"),
        ("i32 f(){return g::<i32>();} i32 g(){return 1;}", "E0400", "g::<i32>()",
         "Expected a named generic function"),
        ("void f(){match(42){Some(x)=>{} None=>{}}}", "E0400", "42", "match requires Option or Result"),
        ("#extern_c i32 main();", "E0400", "#extern_c i32 main();",
         "C imports must be private root declarations other than main"),
        ("void f(){fn(i32)->i32 g=step;} bool step(i32 x){return true;}", "E0400", "step",
         "Incompatible callable representation, signature, contracts or effects"),
        ("void f(){auto g=fn(fn_ref(i32)->i32 op)->void{};g(step);}i32 step(i32 x){return x;}",
         "E0400", "step", "Incompatible callable representation, signature, contracts or effects"),
        ("void f(){auto g=fn(fn_ref(i32)->i32 op)->void{};g(42);}",
         "E0400", "42", "Expected function, got i32"),
        ("void f(){i32 n=1;g(&n);} void g(u32* p){}", "E0400", "&n", "Incompatible borrow argument"),
        ("void f(){i32[2] n=[1,2];g(view(n,0,1));} void g(slice<u32> p){}", "E0400", "view(n,0,1)",
         "Incompatible borrow argument"),
        ("i32 f(){return generic(1);} T generic<T>(T x){return x;}", "E0400", "generic",
         "Generic function 'generic' requires explicit type arguments"),
    ]
    cases = shared if reference else shared + [
        ("type A0=fn(i32)->i32;" + "".join(f"type A{i+1}=A{i}[1];" for i in range(256)),
         "E0400", "A255[1]", "Resolved type nesting limit exceeded"),
        ("i32 f(){}", "E0400", "i32 f(){}", "Missing return on a reachable path"),
        ("i32 f(){return true;}", "E0400", "true", "Expected i32, got bool"),
        ("enum /* α */ Hue{Red}; type Shade=Hue; i32 f(){return Shade.Red;}",
         "E0400", "Shade.Red", "Expected i32, got Hue"),
        ("enum Hue{Red}; type Shade=Hue; i32 f(){return Shade.Blue;}",
         "E0301", "Shade.Blue", "Unknown member 'Blue' of Hue"),
        ("void f(){auto x=alloc(1);}", "E0500", "auto x=alloc(1);", "Live owner at scope exit"),
        ("#pure void f(){free(alloc(1));}", "E0600", "#pure void f(){free(alloc(1));}",
         "Function violates its #pure promise"),
        ("#effects(bad) void f(){}", "E0600", "bad", "Unknown effect 'bad'"),
        ("void f(){#prove(false);}", "E0701", "#prove(false);", "prove refuted"),
        ("void f(bool b){#prove(b);}", "E0700", "#prove(b);", "prove unknown"),
        ("void f(u32 n){#prove(n/0>0);}", "E0701", "n/0", "nonzero divisor refuted"),
        ("void f(u32 n){while(n>0)#decreases(n){}}", "E0701", "#decreases(n)", "decreases refuted"),
        ("void f(u32 n,u32 x){#prove(n+x>0);}", "E0700", "n+x", "Required proof not established"),
    ]
    uri = (folder / "no file.c100").as_uri()
    with subprocess.Popen(launch, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          env={"PATH": ""}, cwd=folder) as proc:
        try:
            c = Client(proc)
            c.request("initialize")
            source = "module demo;\r\n/*🌙α*/ "
            c.open(uri, source + "i32 f(){return 1;}")
            for version, (body, code, token, message) in enumerate(cases, 2):
                text = source + body
                c.change(uri, version, text)
                issue, = c.diagnostics(uri, version)
                assert issue["code"] == code and issue["range"] == span(text, token), issue
                assert issue["message"] == message, issue
                if reference:
                    continue
                doc = dict(uri=uri, version=version)
                assert c.request("textDocument/diagnostic", textDocument=doc)["items"] == [issue]
                assert c.request("textDocument/documentSymbol", textDocument=doc) == []
                # The public stream still has the original one-line error.
                start = text.encode().index(token.encode())
                expected = f"{code} at [{start},{start+len(token.encode())})\n".encode()
                raw = subprocess.run([launch[-1], "--check"], input=text.encode(), capture_output=True, timeout=10)
                assert raw.returncode == 1 and not raw.stdout and raw.stderr == expected, raw
            c.change(uri, version + 1, source + "i32 f(){return 1;}")
            assert not c.diagnostics(uri, version + 1)
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


def syntax_reports(launch, folder, reference=False):
    """Use explicit UTF-16 ranges including empty EOF tokens and repeated delimiters."""
    cases = [
        ("Option<i32> f(){return " + "("*127 + "|Some|" + ")"*127 + "(42);}", "Parser nesting limit exceeded"),
        ("i32 f(){return 1+|;|}", "Expected expression"),
        ("i32 f(){return (1+2|;|}", "Expected ')'"),
        ("i32 f(){return 1|}|", "Expected ';'"),
        ("i32 f(){return 1;||", "Unclosed block"),
        ("i32 f(){||", "Unclosed block"),
        ("i32 f(){if |true| {return 1;}return 2;}", "Expected '('"),
        ("i32 f(){if(true)|return| 1;return 2;}", "Expected '{'"),
        ("i32 f(i32|)|{return 1;}", "Expected identifier"),
        ("i32 f(i32 a |i32| b){return 1;}", "Expected ')'"),
        ("i32 f( |{|", "Expected identifier"),
        ("i32 f(){i32 x |42|;return x;}", "Expected '='"),
        ("i32 f(){i32 x=[1,2|;|return x;}", "Expected ']'"),
        ("i32 f(){i32[2] x=[1,2];return x[1|;|}", "Expected ']'"),
        ("i32 f(){i32[|abc|] x=[1];return 1;}", "Expected positive array length"),
        ("i32 f(){return 1.2.|3|;}", "Expected identifier"),
        ("i32 f(){match(1){Some(x) |->|{return x;}None=>{return 0;}}}", "Expected '=>'"),
        ("void f(){auto g=fn(i32 x)|=>|i32{return x;};}", "Expected '->'"),
        ("struct S{i32 x;}; i32 f(){return S{x |=|1}.x;}", "Expected ':'"),
        ("#pure |#pure| i32 f(){return 1;}", "Duplicate function flag"),
        ("pub #extern_c i32 c()|;|", "Expected a private synchronous C import prototype"),
        ("void f(fn(i32)->fn_ref|(|i32)->i32 x){}", "Expected identifier"),
        ("void f(fn(fn(i32)->async |fn|(i32)->i32)->i32 x){}", "Expected ')'"),
        ("struct R{fn(i32)->|fn|(i32)->i32 field;};", "Expected identifier"),
        ("type A=fn(i32)->async |fn|(i32)->i32;", "Expected ';'"),
        ("void f<T>(){}void g(){f::<fn(i32)->i32|[|2]>();}", "Expected '>'"),
        ("type X=fn(i32)|=>|i32;", "Expected '->'"),
        ("type X=Option<i32|;|", "Expected '>'"),
        ("enum X{Red,|}|;", "Expected identifier"),
        ("const i32 K=|;|", "Expected expression"),
        ("i32 f(){i32 x|;|return 1;}", "Expected '='"),
        ("const i32 X=1+|;|", "Expected expression"),
        ("i32 f(){return 1||", "Expected ';'"),
        ("i32 f(){return (||", "Expected expression"),
        ("i32 f(){i32[2 |a|=[1,2];return a[0];}", "Expected ']'"),
        ("i32 f(){i32[|abc|] a=[1,2];return a[0];}", "Expected positive array length"),
    ]
    uri = (folder / "incomplete.c100").as_uri()
    with subprocess.Popen(launch, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          env={"PATH": ""}, cwd=folder) as proc:
        try:
            c = Client(proc)
            c.request("initialize")
            prefix = "module demo;\r\n/*🌙α*/ "
            c.open(uri, prefix + "i32 f(){return 1;}")
            for version, (marked, message) in enumerate(cases, 2):
                before, token, after = marked.split("|")
                first = prefix + before
                text = first + token + after
                c.change(uri, version, text)
                issue, = c.diagnostics(uri, version)
                assert issue["code"] == "E0100" and issue["message"] == message, (marked, issue)
                assert issue["range"] == dict(start=position(first), end=position(first + token)), (marked, issue)
                if not reference:
                    doc = dict(uri=uri, version=version)
                    assert c.request("textDocument/diagnostic", textDocument=doc)["items"] == [issue]
                    start = len(first.encode())
                    public = f"E0100 at [{start},{start+len(token.encode())})\n".encode()
                    assert command([launch[-1], "--check"], text.encode(), status=1) == public
            c.change(uri, 100, prefix + "i32 f(){return 2;}")
            assert not c.diagnostics(uri, 100)
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


def qualified_reports(launch, folder):
    """Keep imported labels canonical across aliases, groups and document versions."""
    lib = folder / "palette.c100"
    definitions = ("module palette; pub type Num=i32; pub enum /* 🌙 */ Color {Red,Green};"
                   "pub struct /* α */ Packet{i32 id;};pub type Box=Packet;"
                   "pub type Shade=Color; pub const Color GOOD=Color.Green;"
                   "pub const Num K=40; pub Num add(Num x){return x+K;}")
    lib.write_text(definitions)
    prefix = "module entry; import palette; /* α */\r\n"
    main = "i32 main(){return 1;}"
    entry = folder / "main.c100"
    entry.write_text(prefix + main)
    cases = []

    def uses(expr, msg, compared=None, returned=None, code="E0400"):
        cases.extend([(f"const i32 V={expr};" + main, code, msg),
                      (f"void f() #requires({expr}==palette.K){{}}" + main, code, compared or msg),
                      (f"i32 main(){{return {expr};}}", code, returned or msg)])

    uses("palette.add", "Expected a constant", "Expected function, got i32", "Expected i32, got function")
    for expr in ("palette", "palette.Num", "palette.Color"):
        uses(expr, f"Expected a value for '{expr.split('.')[-1]}'")
    for expr in ("palette.Color.Blue", "palette.Shade.Blue"):
        uses(expr, "Unknown member 'Blue' of Color", code="E0301")
    for expr in ("palette.Color.Green", "palette.Shade.Green", "palette.GOOD", "(palette).Color.Green",
                 "(palette.Color).Green", "((palette).Shade).Green"):
        uses(expr, "Expected i32, got Color", "Expected Color, got i32")
    for expr in ("palette.K?", "palette.GOOD?", "(palette.GOOD)?"):
        cases.append((f"i32 main(){{return {expr};}}", "E0400",
                      "Propagation requires an Option or Result return type"))
    cases.append(("async palette.Box f(){scope{return spawn f();}}" + main,
                  "E0400", "Expected Packet, got join handle"))
    cases.append(("async bool f(palette.Box x){return f(x)==x;}" + main,
                  "E0400", "Expected cold task, got Packet"))
    cases.append(("i32 main(){return palette.K[bad];}", "E0400", "Expected array or slice"))

    reports = []
    with subprocess.Popen(launch, cwd=folder, env={"PATH": ""}, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as proc:
        try:
            c = Client(proc)
            c.request("initialize")
            uri = entry.as_uri()
            c.open(uri, prefix + main)
            for version, (body, code, message) in enumerate(cases, 2):
                c.change(uri, version, prefix + body)
                issue, = c.diagnostics(uri, version)
                assert (issue["code"], issue["message"]) == (code, message), (body, issue)
                assert "relatedInformation" not in issue
                reports.append((code, issue["range"], message))

            # Entry servers require main before checking initializers
            # and predicates. A general graph may be a library.
            if "--entry" in launch or "--project" in launch:
                for version, (body, _, _) in enumerate(cases, 50):
                    if not body.endswith(main):
                        continue
                    c.change(uri, version, prefix + body[:-len(main)])
                    issue, = c.diagnostics(uri, version)
                    assert (issue["code"], issue["message"], issue["range"]) == (
                        "E0301", "Missing i32 main()", span(prefix, "")), issue
                    assert c.request("textDocument/diagnostic", textDocument=dict(uri=uri))["items"] == [issue]

            # Same root, same offsets and same alias. Re-read the new
            # declaration name from the fresh checker's snapshot on pull.
            c.change(uri, 100, prefix + "i32 main(){return palette.Shade.Blue;}")
            issue, = c.diagnostics(uri, 100)
            assert issue["message"] == "Unknown member 'Blue' of Color", issue
            lib.write_text(definitions.replace("Color", "Paint"))
            issue, = c.request("textDocument/diagnostic", textDocument=dict(uri=uri))["items"]
            assert issue["message"] == "Unknown member 'Blue' of Paint", issue
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
    return reports


def dependency_details(launch, folder, reference=False):
    """Compare transitive push and pull reports with a fixed root buffer."""
    cases = [
        ("type A=Result<T,u8[65537]>[2];struct T{u8[1152921504606846974] a;};pub i32 get(){return 1;}",
         "E0400", "Result<T,u8[65537]>[2]", "Array size overflows target address space"),
        ("struct R{fn(i32 n)->i32 #requires(n>missing) run;};pub i32 get(){return 1;}",
         "E0301", "missing", "Unknown name 'missing'"),
        ("type F=fn(i32 free,u32 /* λ */ free)->i32;pub i32 get(){return 1;}",
         "E0302", "u32 /* λ */ free", "Duplicate name 'free'"),
        ("pub i32 get() #ensures(result[bad]>0){return 1;}", "E0400", "result[bad]",
         "Forbidden expression in specification or constant"),
        ("pub i32 get(){return 1;} const bool K=true && (1.0<2.0);", "E0400", "1.0<2.0",
         "Floating constants require a literal or a constant reference"),
        ("pub i32 get(){return 1;} bool f(){return finite(false);}", "E0400", "finite(false)",
         "finite requires floating operands"),
        ("pub i32 get(){return 1;} "
         "f64 loss(f64 x,f64 y)#ensures(abs(real(result)-real(x)*real(y))<=rational(1,0)){return x*y;}",
         "E0400", "rational(1,0)", "Expected rational(u64 literal, positive u64 literal)"),
        ("pub i32 get(){return 1;} const i32 K=Err(2);", "E0400", "Err(2)",
         "Expected an Option or Result type for 'Err'"),
        ("pub i32 get(){return 1;} struct Box{i32 x;};async Box run(){scope{return spawn run();}}",
         "E0400", "spawn run()", "Expected Box, got join handle"),
        ("pub i32 get(){return 1;} async bool run(){return run()==false;}",
         "E0400", "false", "Expected cold task, got bool"),
        ("struct Row{i32 n;};pub i32 get(){void x=Row{n:1};return 42;}",
         "E0400", "Row{n:1}", "Expected void, got Row"),
        ("pub i32 get(){return true;}", "E0400", "true", "Expected i32, got bool"),
        ("pub i32 get(){return;}", "E0400", "return;", "Return value required"),
        ("pub i32 get(){return Some(missing);}", "E0400", "Some(missing)",
         "Expected an Option or Result type for 'Some'"),
        ("pub i32 get(){return 1+true;}", "E0400", "true", "Expected i32, got bool"),
        ("pub i32 get(){return 1;} Result<i32,u8> f(){return (Err)(256);}",
         "E0401", "256", "Literal is outside u8 range"),
        ("pub i32 get(){return view(1);}", "E0400", "view(1)", "View requires a source, lower and upper bounds"),
        ("pub i32 get(){break;}", "E0400", "break;", "Expected an enclosing loop"),
        ("pub i32 get(){return 1;missing();}", "E0400", "missing();", "Unreachable statement"),
        ("pub i32 get(){return 1;} void f(){return 1+2;}", "E0400", "1+2", "Expected void, got i32"),
        ("import tones; pub i32 get(){return 1;} void f(){return tones.GOOD;}",
         "E0400", "tones.GOOD", "Expected void, got Hue"),
        ("pub i32 get(){return 2147483648;}", "E0401", "2147483648", "Literal is outside i32 range"),
        ("pub i32 get(){return 18446744073709551616;}", "E0401", "18446744073709551616", "Integer is out of range"),
        ("pub i32 get(){return id_2(42);} T id_2<T>(T x){return x;}", "E0400", "id_2",
         "Generic function 'id_2' requires explicit type arguments"),
        ("pub i32 get(){auto x=alloc(1);return 2;}", "E0500", "return 2;", "Live owner at function exit"),
        ("pub #pure i32 get(){free(alloc(1));return 2;}", "E0600",
         "pub #pure i32 get(){free(alloc(1));return 2;}", "Function violates its #pure promise"),
        ("pub i32 get(){#prove(false);return 3;}", "E0701", "#prove(false);", "prove refuted"),
        ("pub i32 get(){return 3;} void f(bool b){#prove(b);}", "E0700", "#prove(b);", "prove unknown"),
        ("pub i32 get(){return missing;}", "E0301", "missing", "Unknown name 'missing'"),
        ("pub i32 get(){return 1}", "E0100", "}", "Expected ';'"),
        ("pub i32 get(){return 1 + ];}", "E0100", "]", "Expected expression"),
        ("import tones; pub i32 get(){return tones.GOOD;}", "E0400", "tones.GOOD", "Expected i32, got Hue"),
        ("import tones; pub i32 get(){return tones.Shade.Blue;}",
         "E0301", "tones.Shade.Blue", "Unknown member 'Blue' of Hue"),
        ("import tones; import sizes; pub i32 get(){tones.Hue h=sizes.Size.Big;return 0;}",
         "E0400", "sizes.Size.Big", "Expected Hue, got Size"),
    ]
    if not reference:
        cases.append(("pub i32 get(){return 42;} void f(u8[65537] a){}", "E0200", "u8",
                      "Exceeded cells per array (limit 65536, requested 65537)"))
    entry = folder / "main.c100"
    source = "module app; import helper; i32 main(){return helper.get();}"
    entry.write_text(source)
    (folder / "helper.c100").write_text("module helper; import leaf; pub i32 get(){return leaf.get();}")
    (folder / "tones.c100").write_text(
        "module tones; pub enum Hue{Green}; pub type Shade=Hue; pub const Hue GOOD=Hue.Green;")
    (folder / "sizes.c100").write_text("module sizes; pub enum Size{Big};")
    leaf = folder / "leaf.c100"
    prefix = "module leaf;\r\n/*🌙α*/ "
    clean = prefix + "pub i32 get(){return 42;}"
    leaf.write_text(clean)
    with subprocess.Popen(launch, cwd=folder, env={"PATH": ""}, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            c = Client(proc)
            c.request("initialize")
            uri = entry.as_uri()
            doc = dict(uri=uri)
            c.open(uri, source)
            for version, (body, code, token, message) in enumerate(cases, 2):
                text = prefix + body
                leaf.write_text(text)
                c.change(uri, version, source)
                issue, = c.diagnostics(uri, version)
                related, = issue["relatedInformation"]
                assert issue["code"] == code and issue["range"] == span(source, ""), issue
                assert related["location"] == dict(uri=leaf.as_uri(), range=span(text, token)), issue
                assert issue["message"] == related["message"] == message, issue
                assert c.request("textDocument/diagnostic", textDocument=doc)["items"] == [issue]
                assert not c.request("textDocument/documentSymbol", textDocument=doc)
            leaf.write_text(clean)
            assert not c.request("textDocument/diagnostic", textDocument=doc)["items"]
            assert [f["name"] for f in c.request("textDocument/documentSymbol", textDocument=doc)] == ["main"]
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


def project_session(exe, stream, folder, trace):
    project = folder / "project"
    project.mkdir()
    entry = folder / "unsaved.c100"
    entry.write_text("This disk content must never be opened.")
    (project / "pkg").mkdir()
    (project / "pkg/util.c100").write_text(
        "module pkg.util; import values; pub i32 value(){return values.answer();}")
    values = project / "values.c100"
    clean = "module values; pub i32 answer(){return 42;}"
    values.write_text(clean)
    (folder / "outside.c100").write_text("module outside;")
    (project / "escape.c100").symlink_to(folder / "outside.c100")
    cmd = [exe, "--stdio", stream, project, ROOT]
    if trace:
        log = folder / "project.log"
        cmd = [shutil.which("strace"), "-qq", "-f", "-s", "256", "-o", log, "-e",
               "trace=execve,execveat,open,openat,openat2", *cmd]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          env={"PATH": ""}, cwd=folder) as proc:
        try:
            c = Client(proc)
            caps = c.request("initialize", rootUri=folder.as_uri())["capabilities"]
            assert caps["diagnosticProvider"]["interFileDependencies"]
            c.notify("initialized")
            # Renaming a root must not redirect imports to a replacement tree.
            moved = folder / "moved"
            project.rename(moved)
            project.mkdir()
            values = moved / "values.c100"
            uri = entry.as_uri()
            doc = {"uri": uri}
            source = ("module app; import std.math;\r\n/*🍎*/ import pkg . util;"
                      "\r\ni32 main(){return util.value();}")
            c.open(uri, source)
            assert not c.stats["diagnostic_reused"]

            def symbols():
                return c.request("textDocument/documentSymbol", textDocument=doc)

            assert [item["name"] for item in symbols()] == ["main"]
            assert c.request("textDocument/definition", textDocument=doc,
                             position=span(source, "value")["start"]) == []

            def pull():
                result = c.request("textDocument/diagnostic", textDocument=doc)
                assert result["kind"] == "full"
                return result["items"]

            values.write_text(clean.replace("42", "missing"))
            assert symbols() == []
            first, = pull()
            assert first["code"] == "E0301" and first["message"].startswith("Imported module")
            assert first["range"] == span(source, "import pkg . util;")
            c.change(uri, 2, source)
            assert c.diagnostics(uri, 2) == [first] and not c.stats["diagnostic_reused"]
            values.write_text(clean)
            assert not pull() and [item["name"] for item in symbols()] == ["main"]
            # Restore the original entry after changing a dependency. A clean
            # undo baseline alone is insufficient evidence of a clean project.
            renamed = source.replace("value()", "unknown()")
            c.change(uri, 3, renamed)
            broken, = c.diagnostics(uri, 3)
            assert broken["code"] == "E0301" and not broken["message"].startswith("Imported")
            values.write_text("module values; i32 invalid(")
            c.change(uri, 4, source)
            syntax, = c.diagnostics(uri, 4)
            assert syntax["message"].startswith("Imported") and syntax["range"] == first["range"]
            values.write_text(clean)
            c.change(uri, 5, source)
            assert not c.diagnostics(uri, 5) and not c.stats["diagnostic_reused"]
            # A trivia-only entry change cannot hide a changed import.
            values.write_text(clean.replace("42", "missing"))
            c.change(uri, 6, source + "// trivia")
            assert c.diagnostics(uri, 6) == [first] and not c.stats["diagnostic_reused"]
            values.write_text(clean)
            # Ignore the client rootUri. Only the explicitly pinned project is visible.
            for version, module in enumerate(("outside", "escape"), 7):
                c.change(uri, version, f"module app; import {module};")
                denied, = c.diagnostics(uri, version)
                assert denied["code"] == "E0301", denied
            mismatch = source.replace("util.value()", "true")
            c.change(uri, 9, mismatch)
            issue, = c.diagnostics(uri, 9)
            assert issue["code"] == "E0400" and issue["range"] == span(mismatch, "true")
            assert issue["message"] == "Expected i32, got bool"
            assert symbols() == [] and pull() == [issue]
            # Quoted names must come from the last identifier in a checked
            # qualified use. Comments can include arbitrary JSON punctuation.
            (moved / "pkg/util.c100").write_text("module pkg.util; pub T id_2<T>(T x){return x;}")
            target = 'util /* "🌙.other" */ . // comment\r\n id_2'
            generic = source.replace("util.value()", target + "(1)")
            c.change(uri, 10, generic)
            issue, = c.diagnostics(uri, 10)
            assert issue["code"] == "E0400" and issue["range"] == span(generic, target), issue
            assert issue["message"] == "Generic function 'id_2' requires explicit type arguments", issue
            assert pull() == [issue]
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
    if trace:
        actions = log.read_text()
        assert "unsaved.c100" not in actions and actions.count("execve(") == 1
        assert 'openat2(3, "pkg/util.c100"' in actions
        assert 'openat2(4, "std/math.c100"' in actions
        assert actions.count('["c100-ir", "--editor-check"]') == 14
        assert actions.count('["c100-ir", "--project-navigation"]') == 5


def reject_open_imports(c, value=True):
    c.send(dict(id="unsupported", method="initialize",
                params=dict(initializationOptions=dict(c100=dict(openImports=value)))))
    reply = c.receive()
    assert reply["id"] == "unsupported" and reply["error"]["code"] == -32602 and "result" not in reply, reply


def open_imports(args, folder, workspace):
    """One client can opt into unsaved local imports without gaining file access."""
    workspace.mkdir()
    dep = workspace / "pkg/lib.c100"
    dep.parent.mkdir()
    leaf = workspace / "leaf.c100"
    uri = (workspace/"main.c100").as_uri()
    source = "module app; import pkg.lib; i32 main(){auto answer=lib.step();return answer;}"
    saved = "module pkg.lib; pub i32 step(){return 1;}"
    declaration = "pub i32 step(){return leaf.get();}"
    dirty = "module pkg.lib; import leaf;\r\n/* 🌙 */ " + declaration + " pub i32 stepMore(){return 3;}"
    value = "module leaf; /* 🌙 */ pub i32 get(){return 2;}"
    dep.write_text(saved)
    leaf.write_text(value)
    point = span(source, "step")["start"]
    with subprocess.Popen(args, cwd=folder, env={"PATH": ""}, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            c = Client(proc)
            reject_open_imports(c, "true")
            config = dict(c100=dict(openImports=True))
            caps = c.request("initialize", initializationOptions=config, capabilities=RENAME_CAPS)
            extra = caps["capabilities"]["experimental"]["c100"]
            assert extra["openImports"] is True and "methods" in extra
            reject_open_imports(c, False)
            c.notify("initialized")

            def ask(method, **params):
                return c.request("textDocument/"+method, textDocument=dict(uri=uri, version=1), **params)

            def definition():
                return ask("definition", position=point)

            def close(path):
                c.notify("textDocument/didClose", textDocument=dict(uri=path.as_uri()))
                assert not c.diagnostics(path.as_uri(), None)

            for bad in ("../lib", "pkg//lib", "%6ceaf", "std/math", "9app", "pkg/lib/"):
                c.notify("textDocument/didOpen", textDocument=dict(
                    uri=workspace.as_uri()+"/"+bad+".c100", text=value, version=1))
                assert c.receive()["method"] == "window/logMessage"
            c.open(uri, source)
            disk = definition()
            assert disk == [dict(uri=dep.as_uri(), range=span(saved, "pub i32 step(){return 1;}"))]
            disk_items = ask("completion",position=point)
            assert [item["label"] for item in disk_items["items"]] == ["step"]
            c.open(dep.as_uri(), dirty)
            target = dict(uri=dep.as_uri(), range=span(dirty, declaration))
            assert definition() == [target]
            qualified = span(source, "lib.step")
            dirty_items = ask("completion",position=point)
            assert [item["label"] for item in dirty_items["items"]] == ["step","stepMore"]
            assert ask("hover", position=point)["range"] == qualified
            assert ask("references", position=point, context=dict(includeDeclaration=True)) == [
                dict(uri=uri, range=qualified), target]
            assert ask("documentHighlight", position=point) == [dict(range=qualified)]
            assert ask("prepareRename", position=point) is None
            c.send(dict(id=76, method="textDocument/hover",
                        params=dict(textDocument=dict(uri=uri, version=2), position=point)))
            assert c.receive()["error"]["code"] == -32801
            c.open(leaf.as_uri(), value)
            assert not ask("diagnostic")["items"]
            assert definition() == [target]
            # An error in a dirty transitive import invalidates navigation
            # without changing the caller's version. Preserve UTF-16 offsets.
            broken = value.replace("2;", "true;")
            c.change(leaf.as_uri(), 2, broken)
            assert c.diagnostics(leaf.as_uri(), 2)[0]["code"] == "E0400"
            issue, = ask("diagnostic")["items"]
            assert issue["code"] == "E0400" and issue["relatedInformation"][0]["location"] == dict(
                uri=leaf.as_uri(), range=span(broken, "true")), issue
            assert not definition() and ask("hover", position=point) is None
            assert not ask("completion",position=point)
            assert not ask("references", position=point, context=dict(includeDeclaration=True))
            assert not ask("documentHighlight", position=qualified["start"])
            c.change(leaf.as_uri(), 2, value)  # duplicate revision is ignored
            c.notify("textDocument/didChange", textDocument=dict(uri=leaf.as_uri(), version=3),
                     contentChanges=[dict(text=value), dict(range=span(value, "get"), text="new", rangeLength=1)])
            assert c.receive()["method"] == "window/logMessage"
            assert ask("diagnostic")["items"] == [issue]
            c.change(leaf.as_uri(), 3, value)
            assert not c.diagnostics(leaf.as_uri(), 3)
            assert definition() == [target]
            # Keep both overlays open. Import authority still comes from
            # the pinned directory, and a check must reject a moving probe.
            mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGIO})
            try:
                with leaf.open("r+b") as gate:
                    fcntl.fcntl(gate, fcntl.F_SETLEASE, fcntl.F_WRLCK)
                    c.send(dict(id=88, method="textDocument/definition",
                                params=dict(textDocument=dict(uri=uri), position=point)))
                    assert signal.sigtimedwait({signal.SIGIO}, 10) is not None
                    dep.write_text("invalid disk contents")
                    fcntl.fcntl(gate, fcntl.F_SETLEASE, fcntl.F_UNLCK)
                    reply = c.receive()
                    assert reply["id"] == 88 and reply["error"]["code"] == -32801, reply
            finally:
                signal.pthread_sigmask(signal.SIG_SETMASK, mask)
            assert definition() == [target]
            # The checked rename must also validate against the dirty graph.
            edit = ask("rename", position=span(source, "answer")["start"], newName="answer2")
            assert edit["documentChanges"][0]["textDocument"] == dict(uri=uri, version=1)
            moved = workspace/"moved.c100"
            leaf.rename(moved)
            assert ask("diagnostic")["items"][0]["code"] == "E0301"
            leaf.symlink_to(moved)
            assert not definition()
            leaf.unlink()
            moved.rename(leaf)
            assert definition() == [target]
            dep.write_text(saved)
            close(leaf)
            assert ask("completion",position=point) == dirty_items
            close(dep)
            assert definition() == disk
            assert ask("completion",position=point) == disk_items
            assert ask("hover", position=point)["range"] == qualified
            assert not (workspace/"main.c100").exists() and leaf.read_text() == value
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


def open_frames(stream, folder):
    """The private checker transport rejects malformed or ambiguous rows."""
    root = folder / "frames"
    root.mkdir()
    frame_path = root / "frame"
    prefix = b"\0OVL1"
    source = b"module app; i32 main(){return 1;}"

    def row(key, text=None):
        size = 0xffffff if text is None else len(text)
        return len(key).to_bytes(2, "little") + key + size.to_bytes(3, "little") + (text or b"")

    run = ["/bin/sh", "-c", 'exec "$1" --editor-snapshot --graph < "$2/frame" 3< "$2" 4< "$3"',
           "check", stream, root, ROOT]
    for body in (b"", b"\x41", b"\1"+row(b"main")[:-1], b"\1"+row(b"lib", b""), b"\2"+row(b"main")*2,
                 b"\2"+row(b"main")+row(b"main", source), b"\2"+row(b"main")+row(b"lib", source)[:-1],
                 *(b"\1"+row(key) for key in (b"", b"pkg/", b"pkg//x", b"../x", b"std/math", b"p/1"))):
        frame_path.write_bytes(prefix+body)
        assert not command(run, status=2)
    for header in (b"", prefix+b"\0", prefix+b"\1"+row(b"main")):
        frame_path.write_bytes(header+source)
        assert command(run) == b"GRF\1\0\0\0"
    # A differently named unsaved module cannot import its own disk identity.
    (root / "self.c100").write_text("module self; pub i32 value(){return 0;}")
    frame_path.write_bytes(prefix+b"\1"+row(b"self")+b"module demo;import self;i32 main(){return self.value();}")
    assert command(run, status=1) == b"E0303 at [12,24)\n"


def graph_session(driver, folder, zero, trace):
    """Independent roots use saved dependencies without trusting client paths."""
    workspace = folder / "independent 月 %"
    workspace.mkdir()
    dep = workspace / "helper.c100"
    leaf = workspace / "leaf.c100"
    uri = (workspace / "only in editor.c100").as_uri()
    source = ("module client; import helper; import std.math;\r\n"
              "// Unsaved API\r\ni32 compute(){return helper.step(math.clamp(4,1,5));}")
    signature = "pub i32 step(i32 x) /* { */ #requires(x<=5)"
    declaration = signature + " {return leaf.get(x);}"
    lines = '🍁 Café "quoted" \\ path\nSecond line'
    library = ('module helper; import leaf;\r\n// Detached\r\n\r\n'
               '  // 🍁 Café "quoted" \\ path\t\r\n\t// Second line\r\n' + declaration)
    value = "module leaf; /* 🌙 */ " + "pub i32 get(i32 x){return x;}"
    dep.write_bytes(library.encode())
    leaf.write_text(value)
    point = span(source, "step")["start"]
    doc = dict(uri=uri)
    log = folder/"graph.log"
    editor, stream, install = driver.with_name("c100-lsp"), driver.with_name("c100-ir"), driver.parent.parent
    command([editor, "--mcp", stream, workspace, install, "--graph"], status=2)
    command([editor, "--stdio", stream, workspace, install, "--graph", workspace], status=2)

    def exercise(command, direct):
        if direct and trace:
            command = [shutil.which("strace"), "-qq", "-f", "-s", "256", "-o", log, "-e",
                       "trace=execve,execveat,open,openat,openat2", *command]
        with subprocess.Popen(command, cwd=folder, env={"PATH": ""}, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                c = Client(proc)
                c.request("initialize", rootUri=folder.as_uri())
                c.notify("initialized")
                c.open(uri, source)
                if direct:
                    assert c.request("c100/describe", id="std.slice.is_empty")["ok"]

                def ask(method, **kw):
                    return c.request("textDocument/"+method, textDocument=doc, **kw)

                def denied(method, code=-32801, **params):
                    c.send(dict(id=1000, method="textDocument/"+method, params={"textDocument":doc, **params}))
                    reply = c.receive()
                    assert reply["id"] == 1000 and reply["error"]["code"] == code and "result" not in reply, reply

                assert [f["name"] for f in ask("documentSymbol")] == ["compute"]
                target = dict(uri=dep.as_uri(), range=span(library, declaration))
                assert ask("definition", position=point) == [target]
                hover = ask("hover", position=point)
                assert hover["contents"]["value"] == signature+"\n\n"+lines, hover
                local = span(source, "compute")["start"]
                assert ask("hover", position=local)["contents"]["value"] == "i32 compute()\n\nUnsaved API"
                clamp = span(source, "clamp")["start"]
                info = ask("hover", position=clamp)["contents"]["value"]
                assert "#requires(lo <= hi)" in info and "inclusive range" in info, info
                if direct:
                    libmath = driver.parent.parent / "std/math.c100"
                    assert ask("definition", position=clamp)[0]["uri"] == libmath.as_uri()
                    assert ask("references", position=point, context={"includeDeclaration":True}) == [
                        dict(uri=uri, range=span(source,"helper.step")), target]
                    # Byte-for-byte comparisons are required even when the
                    # dependency path, length and mtime all look unchanged.
                    old = dep.stat()
                    dep.write_bytes(library.replace("Café", "Cofé").encode())
                    os.utime(dep, ns=(old.st_atime_ns, old.st_mtime_ns))
                    assert ask("hover", position=point)["contents"]["value"] == (
                        signature+"\n\n"+lines.replace("Café", "Cofé"))
                    dep.write_bytes(library.encode())
                    assert ask("hover", position=point) == hover
                    # A new project-local shadow of an installed name is a
                    # change even when the installed bytes are unchanged.
                    shadow = workspace/"std/math.c100"
                    shadow.parent.mkdir()
                    shadow.write_bytes(libmath.read_bytes())
                    assert ask("diagnostic")["items"][0]["code"] == "E0302"
                    assert not ask("definition", position=clamp)
                    shadow.unlink()
                    assert ask("hover", position=point) == hover
                    # User text containing an envelope cannot opt itself in.
                    spoof = (workspace / "spoof.c100").as_uri()
                    c.notify("textDocument/didOpen", textDocument=dict(
                        uri=spoof, version=1, text="\0OVL1\0module spoof; i32 f(){return 1;}"))
                    assert c.diagnostics(spoof, 1)[0]["code"] == "E0001"
                    c.notify("textDocument/didClose", textDocument=dict(uri=spoof))
                    assert not c.diagnostics(spoof, None)
                    # A second unsaved buffer retains a distinct, independent
                    # module. Its text cannot override the first one's imports.
                    c.open(dep.as_uri(), library.replace("step(", "other("))
                    assert ask("hover", position=point) == hover
                    c.notify("textDocument/didClose", textDocument={"uri":dep.as_uri()})
                    assert not c.diagnostics(dep.as_uri(), None)
                # Exercise the original 257-cell regression in both editors,
                # then cross the standalone bound and recover in the same buffer.
                other = {"uri": (workspace / "limit.c100").as_uri()}
                regression = "module demo; void f(u8[257] a){}"
                c.open(other["uri"], regression)
                for version, count in enumerate((512, 513, 768, 769, 1024, 1025, 2048, 2049, 4096, 4097, 8192, 8193, 16383, 16384, 16385, 32767, 32768, 32769, 65535, 65536, 65537, 257), 2):
                    text = regression.replace("257", str(count))
                    c.change(other["uri"], version, text)
                    issues = c.diagnostics(other["uri"], version)
                    if direct:
                        assert c.request("textDocument/diagnostic", textDocument=other)["items"] == issues
                    symbols = c.request("textDocument/documentSymbol", textDocument=other)
                    if direct and count > 65536:
                        assert issues == [dict(code="E0200", severity=1, source="c100", range=span(text, "u8"),
                                              message=f"Exceeded cells per array (limit 65536, requested {count})")]
                        assert not symbols
                    else:
                        # Known gap: stage zero accepts the larger arrays too.
                        assert not issues and [item["name"] for item in symbols] == ["f"], (issues, symbols)
                c.notify("textDocument/didClose", textDocument=other)
                assert not c.diagnostics(other["uri"], None)
                shifted = "\n\n" + library
                dep.write_bytes(shifted.encode())
                assert ask("definition", position=point) == [dict(uri=dep.as_uri(), range=span(shifted, declaration))]
                dep.write_bytes(library.encode())
                if direct:
                    broken = value.replace("return x", "return unknown")
                    leaf.write_text(broken)
                    error, = ask("diagnostic")["items"]
                    assert error["code"] == "E0301" and error["relatedInformation"][0]["location"] == dict(
                        uri=leaf.as_uri(), range=span(broken, "unknown")), error
                    assert not ask("definition", position=point)
                    leaf.write_text(value)
                    assert not ask("diagnostic")["items"]
                    assert ask("definition", position=point) == [target]
                    # Freeze a transitive probe and replace an already read input.
                    mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGIO})
                    try:
                        with leaf.open("r+b") as gate:
                            fcntl.fcntl(gate, fcntl.F_SETLEASE, fcntl.F_WRLCK)
                            c.send(dict(id=88, method="textDocument/definition",
                                        params=dict(textDocument=doc, position=point)))
                            assert signal.sigtimedwait({signal.SIGIO}, 10) is not None
                            dep.write_bytes(shifted.encode())
                            fcntl.fcntl(gate, fcntl.F_SETLEASE, fcntl.F_UNLCK)
                            reply = c.receive()
                            assert reply["id"] == 88 and reply["error"]["code"] == -32801, reply
                    finally:
                        signal.pthread_sigmask(signal.SIG_SETMASK, mask)
                        dep.write_bytes(library.encode())
                    moved = folder / "moved root"
                    workspace.rename(moved)
                    workspace.mkdir()
                    try:
                        denied("definition", position=point)
                        denied("diagnostic")
                    finally:
                        workspace.rmdir()
                        moved.rename(workspace)
                    assert ask("definition", position=point) == [target]
                    large = source.replace("Unsaved API", "A"*65537)
                    c.change(uri, 2, large)
                    assert not c.diagnostics(uri, 2)
                    denied("hover", -32603, position=span(large,"compute")["start"])
                    assert [item["name"] for item in ask("documentSymbol")] == ["compute"]
                    api = "module client;\n// Generic.\n" + "T identity<T>(T x){return x;}"
                    c.change(uri, 3, api)
                    assert not c.diagnostics(uri, 3)
                    generic = ask("hover", position=span(api, "identity")["start"])
                    assert generic["contents"]["value"] == "T identity<T>(T x)\n\nGeneric."
                # Both servers must use the caller's checked type arguments
                # even though the declaration and documentation are imported.
                typed_signature = "pub T sample<T,U>(T x)"
                decl = typed_signature+"{return x;}"
                old = dep.read_bytes()
                try:
                    imported = "module helper;\n// Typed 🌙.\n"+decl
                    dep.write_text(imported)
                    src = ("module client; import helper; struct Item{i32 n;}; type A=Item; "
                           "enum Flag{Down,Up}; type Box=Result<Option<A>,Flag>; type Bytes=u8[2];\n"
                           "type Hook=fn(Item x,slice_mut<u8> y)->u32 #effects(io,alloc);\n"
                           "i32 main(){/*🌙*/ auto a=helper.sample::<A,Box>(A{n:42});"
                           "auto b=helper.sample::<u32,Bytes>(40);"
                           "auto z=helper.sample::<Item,Box>(a);"
                           "auto same=helper.sample::<Item,Hook[2]>(z);return helper.sample::<i32,Box>(same.n);}")
                    c.change(uri, 4, src)
                    assert not c.diagnostics(uri, 4)
                    box = "Result<Option<client.Item>,client.Flag>"
                    hook = "client.Item, fn(client.Item,slice_mut<u8>)->u32 #effects(alloc,io)[2]"
                    for i, types in enumerate(("client.Item, "+box, "u32, u8[2]", "client.Item, "+box, hook, "i32, "+box)):
                        selected = span(src, "sample", i)
                        info = ask("hover", position=selected["start"])
                        assert info["contents"]["value"] == typed_signature+"\n\nType arguments "+types+"\n\nTyped 🌙.", info
                        assert info["range"] == span(src, "helper.sample", i)
                    key = span(src, "sample")["start"]
                    assert ask("definition", position=key) == [dict(uri=dep.as_uri(), range=span(imported, decl))]
                    assert ask("references", position=key, context={"includeDeclaration":False}) == [
                        dict(uri=uri, range=span(src, "helper.sample", i)) for i in range(5)]
                    if direct:
                        assert ask("documentHighlight", position=key) == [
                            dict(range=span(src, "helper.sample", i)) for i in range(5)]
                    if direct:
                        # Build more than 10,000 position checkpoints.
                        # The generic tuple in the same banks must survive.
                        dep.write_text(" " * (3 * 1024 * 1024) + imported)
                        info = ask("hover", position=key)
                        assert "Type arguments client.Item, "+box in info["contents"]["value"], info
                    # A changed imported template cannot retain the old tuple.
                    dep.write_text(imported.replace("<T,U>", "<T>"))
                    assert ask("hover", position=key) is None
                    dep.write_text(imported.replace("Typed", "Fresh"))
                    assert ask("hover", position=key)["contents"]["value"].endswith("Fresh 🌙.")
                    c.change(uri, 5, src.replace("Bytes=u8[2]", "Bytes=u16[2]"))
                    assert not c.diagnostics(uri, 5)
                    info = ask("hover", position=span(src, "sample", 1)["start"])
                    assert "Type arguments u32, u16[2]" in info["contents"]["value"], info
                    # A saved dependency can change an inferred type
                    # without any edit to the open caller.
                    caller = "module client; import helper; i32 main(){auto resultValue=helper.give();return 0;}"
                    saved = "module helper; pub i32 give(){return 7;}"
                    dep.write_text(saved)
                    c.change(uri, 6, caller)
                    assert not c.diagnostics(uri, 6)
                    at = span(caller,"resultValue")["start"]
                    assert ask("hover", position=at)["contents"]["value"] == "i32 resultValue"
                    if direct:
                        typed = dict(kind=1, position=span(caller, "resultValue")["end"], label=": i32")
                        assert ask("inlayHint", range=span(caller, caller)) == [typed]
                    dep.write_text(saved.replace("i32", "u64"))
                    assert ask("hover", position=at)["contents"]["value"] == "u64 resultValue"
                    if direct:
                        dep.write_text(saved.replace("i32", "u64").replace("return 7;", "auto x=1;return 7;"))
                        assert ask("inlayHint", range=span(caller, caller)) == [dict(typed, label=": u64")]
                    dep.write_text(saved.replace("7", "true"))
                    if direct:
                        assert ask("inlayHint", range=span(caller, caller)) == []
                    assert ask("hover", position=at) is None
                finally:
                    dep.write_bytes(old)
                c.request("shutdown")
                c.notify("exit")
                assert proc.wait(timeout=10) == 0
            finally:
                if proc.poll() is None:
                    proc.kill()
    exercise([driver.relative_to(folder), "lsp", workspace.name], True)
    if trace:
        calls = log.read_text()
        assert "only in editor.c100" not in calls and "main.c100" not in calls
        assert '["c100-ir", "--project-navigation", "--graph"]' in calls
        assert '["c100-ir", "--editor-check", "--graph"]' in calls
        assert '["c100-ir", "--editor-snapshot", "--graph"]' in calls
    if zero:
        exercise([zero.resolve(), "lsp"], False)


def catalogue_session(driver, folder):
    """All test_service discovery cases against the same installed CLI."""
    home = driver.parent.parent
    example = home / "examples/quarter.c100"
    saved = example.read_bytes()
    arm = "aarch64-linux-gnu"
    cases = [
        ("search", {"query": "empty slice borrowed"}),
        ("describe", {"id": "std.slice.is_empty"}),
        ("examples", {"id": "std.math"}),
        ("capabilities", {}),
        ("capabilities", {"target": "wasm32"}),
        ("describe", {"id": "std.fs.read"}),
        ("describe", {"id": "std.real.sqrt"}),
        ("examples", {"id": "std.real"}),
        ("search", {"query": "read file"}),
        ("capabilities", {"target": arm}),
        ("describe", {"id": "std.real.sqrt", "target": arm}),
        ("describe", {"id": "std.slice.is_empty", "target": arm}),
        ("examples", {"id": "std.math", "target": arm}),
        ("examples", {"id": '../outside-"🌙"\\\n.c100'}),
        ("search", {"query": "--check", "target": '--flag=é"\\\t'}),
    ]
    expected = []
    for method, params in cases:
        args = [driver, method, "--json"]
        if "target" in params:
            args += ["--target="+params["target"]]
        if method != "capabilities":
            args += ["--", params.get("id") or params["query"]]
        result = subprocess.run(args, env={"PATH": ""}, capture_output=True, timeout=30)
        obj = json.loads(result.stdout)
        assert result.returncode == int(not obj["ok"]) and not result.stderr
        expected.append(obj)
    assert [row["id"] for row in expected[0]["matches"]] == ["std.slice.is_empty"]
    assert expected[2]["examples"][0]["id"] == "examples/quarter.c100"
    assert expected[6]["result"] == "f64" and expected[7]["examples"][0]["id"] == "examples/radical.c100"
    assert not expected[8]["matches"] and not expected[10]["ok"] and expected[11]["ok"]

    args = [driver, "lsp"]
    with subprocess.Popen(args, cwd=folder, env={"PATH": ""}, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            c = Client(proc)
            caps = c.request("initialize")["capabilities"]
            assert caps["experimental"]["c100"] == {"schema": 1, "methods": [
                "c100/search", "c100/describe", "c100/examples", "c100/capabilities"]}
            # A request cannot open a file, rerun the scanner, change the
            # profile of the next request or displace a live document.
            example.write_text("invalid replacement")
            doc = dict(uri=(folder / "untitled.c100").as_uri())
            c.open(doc["uri"], "module demo; i32 main(){return 2;}")
            c.notify("c100/search", query="ignored")
            for (method, params), want in zip(cases, expected):
                assert c.request("c100/"+method, **params) == want, (method, params)
            for method, params in [
                ("examples", {}), ("describe", {"id": 0}),
                ("describe", {"id": "x", "file": "../secret.c100"}),
                ("search", {"query": "x", "scope": "server"}),
                ("search", {"query": "x"*4097}), ("search", {"query": "\t "}),
                ("search", {"query": "x\0y"}), ("search", ["math"]),
                ("capabilities", {"target": {}}), ("capabilities", {"query": "x"}),
                ("capabilities", {"target": "\0"}), ("capabilities", {"target": "🌙"*1025}),
            ]:
                c.send(dict(id="bad", method="c100/"+method, params=params))
                reply = c.receive()
                assert reply["id"] == "bad" and reply["error"]["code"] == -32602, reply
            c.send(b'{"jsonrpc":"2.0","id":99,"method":"c100/search",'
                   b'"params":{"query":"x","qu\\u0065ry":"y"}}')
            assert c.receive()["error"]["code"] == -32602
            assert not c.request("c100/search", query="x"*4096)["matches"]
            assert c.request("c100/capabilities") == expected[3]
            assert c.request("textDocument/documentSymbol", textDocument=doc)[0]["name"] == "main"
            c.request("shutdown")
            c.notify("exit")
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()
            example.write_bytes(saved)
    # A fresh launch must validate the complete catalogue before it
    # answers initialize. A missing startup frame cannot mean raw mode.
    start = frame(dict(id=1, method="initialize"))
    try:
        example.write_text("invalid replacement")
        command(args, start, status=2)
        example.unlink()
        example.symlink_to(ROOT / "examples/quarter.c100")
        command(args, start, status=2)
    finally:
        example.unlink(missing_ok=True)
        example.write_bytes(saved)
    for data in (b"", b"[]\n", b"[[],[]]\n", b"[]\n[]\n", b"x"*400001):
        command(["/bin/sh", "-c", 'exec "$1" --lsp-library "$2" 9<&0 </dev/null',
                 "bad-snapshot", driver.with_name("c100-lsp"), driver.with_name("c100-ir")],
                data, status=2)


def entry_session(exe, stream, folder, level, tools, zero, trace):
    """Exercise the installed command with launcher-selected grants."""
    package = folder / "entry tools"
    binary = package / "bin"
    binary.mkdir(parents=True)
    (package / "std").mkdir()
    (package / "examples").mkdir()
    for name in ("math", "slice", "real"):
        shutil.copy2(ROOT / f"std/{name}.c100", package / "std")
    for name in ("quarter", "radical"):
        shutil.copy2(ROOT / f"examples/{name}.c100", package / "examples")
    driver = Path(shutil.copy2(ROOT / "tools/direct.sh", binary / "c100"))
    driver.chmod(0o700)
    shutil.copy2(exe, binary / "c100-lsp")
    shutil.copy2(stream, binary / "c100-ir")
    plan = command([stream, "--compiler"], (ROOT / "tools/direct.c100").read_bytes())
    compile_module(binary, "c100-plan", plan, level, tools)

    catalogue_session(driver, folder)
    graph_session(driver, folder, zero, trace)
    workspace = folder / "dirty 月 %"
    open_imports([driver.relative_to(folder), "lsp", workspace.name], folder, workspace)
    project = folder / "entry 🌙 $ # %"
    project.mkdir()
    pins = folder / "entry locks"
    pins.mkdir()
    entry = project / "main.c100"
    lock = pins / "main.c100.lock"
    dep = project / "support/lib.c100"
    dep.parent.mkdir()
    leaf = project / "leaf.c100"
    original = "module app; import support . lib; import std.math;\ni32 saved(){return lib.answer();}\n" \
               "i32 main(){#check(false);return saved();}"
    overlay = original.replace("saved", "buffer").replace(
        "return lib.answer();", "auto got=lib.identity::<i32>(lib.answer());return got;")
    entry.write_text(original)
    declaration = "pub i32 answer(){return leaf.get();}"
    library = ("module support.lib; import leaf;\r\n/* 🌙 */ " + declaration +
               "\npub T identity<T>(T x){return x;}")
    dep.write_bytes(library.encode())
    value = "module leaf;\r\n/* 🐬 */ pub i32 get(){return 42;}"
    leaf.write_text(value)
    # Use the normal lock writer with the same two directory grants.
    pin = command(["/bin/sh", "-c", 'exec "$1" --lock-project < "$2/main.c100" 3< "$2" 4< "$3"',
                   "lock", stream, project, package])
    lock.write_bytes(pin)
    flags = ["lsp", "--project", project]
    locked = ["--locked", pins]
    for bad in [["lsp", "--project"], ["lsp", "--locked", pins], flags+locked+locked,
                flags+["--entry"], flags+["--locked", lock], flags+["--locked", ""]]:
        command([driver, *bad], status=2)
    for item in (project, pins, lock, entry):
        moved = item.with_name("unsafe")
        item.rename(moved)
        item.symlink_to(moved)
        command([driver, *flags, *locked], status=2)
        item.unlink()
        moved.rename(item)
    for broken in (b"\xff", b"\xef\xbb\xbfmodule app;", b"module\x00", b"\rX"):
        entry.write_bytes(broken)
        command([driver, *flags, *locked], status=2)
    entry.write_bytes(original.encode().rjust(4194304))
    command([driver, *flags])
    entry.write_bytes(b" " * 4194305)
    command([driver, *flags, *locked], status=2)
    entry.write_text("broken but editable")
    doc = {"uri": entry.as_uri()}

    def query(kind, **args):
        return c.request("textDocument/"+kind, textDocument=doc, **args)

    def denied(kind, code=-32801, **extra):
        c.send(dict(id="denied", method="textDocument/"+kind,
                    params=dict(textDocument=dict(doc, **extra))))
        msg = c.receive()
        assert msg["id"] == "denied" and msg["error"]["code"] == code and "result" not in msg, msg

    def pull():
        response = query("diagnostic")
        assert response["kind"] == "full"
        return response["items"]

    def edit(rev, source):
        c.change(doc["uri"], rev, source)
        errors = c.diagnostics(doc["uri"], rev)
        assert errors == pull()
        return errors

    def interrupt(target):
        # Hold the final import behind a write lease while replacing a
        # captured input. A nonblocking reader may instead see EAGAIN.
        saved = target.read_bytes()
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGIO})
        try:
            with leaf.open("r+b") as gate:
                fcntl.fcntl(gate, fcntl.F_SETLEASE, fcntl.F_WRLCK)
                c.send(dict(id=99, method="textDocument/documentSymbol", params=dict(textDocument=doc)))
                assert signal.sigtimedwait({signal.SIGIO}, 10) is not None
                target.write_bytes(saved+b" ")
                fcntl.fcntl(gate, fcntl.F_SETLEASE, fcntl.F_UNLCK)
                reply = c.receive()
                assert reply["id"] == 99 and reply["error"]["code"] == -32801, reply
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)
            target.write_bytes(saved)
        assert not pull()

    def reuse():
        args = [driver.relative_to(folder), *flags, *locked]
        log = folder/"reuse.log"
        if trace:
            args = [shutil.which("strace"), "-qq", "-f", "-s", "256", "-o", log,
                    "-e", "trace=execveat,openat2", *args]
        nonlocal c
        with subprocess.Popen(args, env={"PATH": ""}, cwd=folder,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            try:
                c = Client(proc)
                c.request("initialize")
                c.open(doc["uri"], overlay)
                point = span(overlay, "answer")["start"]
                def hover():
                    return query("hover", position=point)
                first = hover()
                assert first["contents"]["value"] == "pub i32 answer()"
                assert c.request("c100/describe", id="std.math.midpoint")["ok"]
                assert query("definition", position=point)[0]["uri"] == dep.as_uri()
                assert not pull()
                c.change(doc["uri"], 2, overlay)
                assert not c.diagnostics(doc["uri"], 2) and c.stats["diagnostic_reused"]
                assert hover() == first
                # A rejected batch cannot advance the cache to a new root.
                c.notify("textDocument/didChange", textDocument=dict(doc, version=3),
                         contentChanges=[dict(text=""), dict(range=span(overlay, "answer"), text="bad", rangeLength=6)])
                assert c.receive()["method"] == "window/logMessage"
                denied("documentSymbol", version=3)
                assert hover() == first
                c.request("shutdown")
                c.notify("exit")
                assert proc.wait(timeout=10) == 0
            finally:
                if proc.poll() is None:
                    proc.kill()
        if trace:
            calls = log.read_text()
            # Seven independent reads of the root, transitive imports and
            # lock. Only the open and first hover perform semantic analysis.
            assert calls.count('["c100-ir", "--editor-check", "--locked"]') == 1, calls
            assert calls.count('["c100-ir", "--project-navigation", "--locked"]') == 1, calls
            assert calls.count('["c100-ir", "--editor-snapshot", "--locked"]') == 5, calls
            for source in ("main.c100", "main.c100.lock", "leaf.c100"):
                assert calls.count('"'+source+'"') >= 14, calls

    def exercise(compiler, options):
        nonlocal c
        launch = driver.relative_to(folder) if compiler == driver else compiler
        with subprocess.Popen([launch, *flags, *options], env={"PATH": ""}, cwd=folder,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                c = Client(proc)
                if compiler == driver:
                    reject_open_imports(c)
                caps = c.request("initialize", rootUri=folder.as_uri(), capabilities=RENAME_CAPS)["capabilities"]
                assert caps["diagnosticProvider"]["interFileDependencies"]
                c.open(doc["uri"], overlay)
                assert not pull()
                assert [x["name"] for x in query("documentSymbol")] == ["buffer", "main"]
                assert query("definition", position=span(overlay, "buffer", 1)["start"])
                point = span(overlay, "answer")["start"]
                definition = dict(uri=dep.as_uri(), range=span(library, declaration))
                assert query("definition", position=point) == [definition]
                assert query("hover", position=point)["contents"]["value"] == "pub i32 answer()"
                qualifier = span(overlay, "lib.answer")["start"]
                assert query("definition", position=qualifier) == [definition]
                assert query("hover", position=qualifier)["range"] == span(overlay, "lib.answer")
                assert query("hover", position=point) == query("hover", position=qualifier)
                assert query("references", position=point, context=dict(includeDeclaration=False)) == [
                    dict(uri=entry.as_uri(), range=span(overlay, "lib.answer"))]
                identity = span(overlay, "identity")["start"]
                assert query("hover", position=identity)["contents"]["value"] == (
                    "pub T identity<T>(T x)\n\nType arguments i32")
                denied("documentSymbol", version=0)
                denied("diagnostic", version=2)
                if compiler == driver:
                    assert caps["renameProvider"]["prepareProvider"]
                    denied("prepareRename", version=2)
                    denied("rename", version=0)
                    assert query("prepareRename", position=point) is None  # Imported declaration.
                    exports = query("completion",position=point)
                    assert [x["label"] for x in exports["items"]] == ["answer","identity"]
                    assert query("completion",position=identity)["items"][1]["textEdit"] == dict(
                        range=span(overlay,"identity"),newText="identity")
                    selected = span(overlay, "got", 1)
                    proposal = dict(position=selected["start"], newName="received")

                    def rename(version):
                        assert query("prepareRename", position=proposal["position"]) == selected
                        edits = [dict(range=span(overlay, "got", n), newText="received") for n in range(2)]
                        assert query("rename", **proposal) == dict(documentChanges=[
                            dict(textDocument=dict(doc, version=version), edits=edits)])
                        assert query("definition", position=point) == [definition]

                    rename(1)
                    denied("inlayHint", version=0)
                    denied("documentHighlight", version=2)
                    assert query("documentHighlight", position=point) == [dict(range=span(overlay, "lib.answer"))]
                    hints = [dict(position=span(overlay, "got")["end"], kind=1, label=": i32")]
                    assert query("inlayHint", range=span(overlay, overlay)) == hints
                for other in (dep.as_uri(), doc["uri"].replace("main", "%6dain")):
                    c.notify("textDocument/didOpen", textDocument=dict(uri=other, version=2, text=overlay))
                    assert c.receive()["method"] == "window/logMessage"
                    denied("diagnostic", -32602, uri=other)
                for rev, broken in enumerate((overlay.replace("main()", "other()"),
                                              overlay.replace("main()", "main(i32 x)"),
                                              overlay.replace("#check(false)", "#prove(false)")), 2):
                    assert edit(rev, broken) and query("documentSymbol") == []
                assert not edit(5, overlay)
                if options:
                    assert edit(6, overlay.replace("import std.math;", ""))[0]["code"] == "E0304"
                    assert not edit(7, overlay)
                    for target in (lock, leaf):
                        content = target.read_bytes()
                        changed = content.replace(b"return 42;", b"return 24;")
                        assert changed != content and len(changed) == len(content)
                        for modified in (changed, content+b" "):
                            assert query("definition", position=point) == [definition]
                            target.write_bytes(modified)
                            if compiler == driver:
                                assert query("rename", **proposal) is None
                                assert query("prepareRename", position=proposal["position"]) is None
                            assert query("documentSymbol") == []
                            mismatch, = pull()
                            assert mismatch["code"] == "E0304" and "relatedInformation" not in mismatch
                            assert query("definition", position=point) == []
                            assert query("definition", position=qualifier) == []
                            if compiler == driver:
                                assert query("documentHighlight", position=point) == []
                                assert query("completion",position=point) == []
                                assert query("inlayHint", range=span(overlay, overlay)) == []
                            assert query("hover", position=identity) is None
                            assert not query("definition", position=span(overlay, "buffer", 1)["start"])
                            target.write_bytes(content)
                            assert not pull()
                            if compiler == driver:
                                assert query("inlayHint", range=span(overlay, overlay)) == hints
                                assert query("completion",position=point) == exports
                                rename(7)
                    for target in (entry, lock, dep):
                        assert query("definition", position=point) == [definition]
                        interrupt(target)
                    lock.unlink()
                    denied("diagnostic")
                    denied("documentSymbol")
                    newer = overlay.replace("buffer", "after")
                    c.change(doc["uri"], 8, newer)
                    issue, = c.diagnostics(doc["uri"], 8)
                    assert issue["message"] == "Project inputs unavailable or changed" and c.stats is None
                    lock.write_bytes(pin)
                    assert not pull()
                    c.notify("textDocument/didChange", textDocument=dict(doc, version=9),
                             contentChanges=[dict(range=span(newer, "after", i), text="fresh")
                                             for i in (1, 0)])
                    assert not c.diagnostics(doc["uri"], 9)
                    assert [x["name"] for x in query("documentSymbol")] == ["fresh", "main"]
                    entry.rename(project / "saved")
                    entry.symlink_to(project / "saved")
                    denied("documentSymbol")
                    entry.unlink()
                    (project / "saved").rename(entry)
                    assert not pull()
                    if compiler == driver:
                        # A replacement directory cannot acquire the original grant.
                        for selected in (pins, project):
                            moved = folder / "renamed"
                            selected.rename(moved)
                            shutil.copytree(moved, selected)
                            denied("diagnostic")
                            denied("documentSymbol")
                            shutil.rmtree(selected)
                            moved.rename(selected)
                            assert not pull()
                else:
                    broken = value.replace("42", "missing")
                    leaf.write_bytes(broken.encode())
                    issue, = pull()
                    assert issue["code"] == "E0301" and query("documentSymbol") == []
                    assert issue["range"] == span(overlay, "") and query("definition", position=point) == []
                    related, = issue["relatedInformation"]
                    assert related["location"] == dict(uri=leaf.as_uri(), range=span(broken, "missing")), issue
                    assert related["message"] == issue["message"] == "Unknown name 'missing'"
                    assert edit(6, overlay) == [issue]
                    for body, code in ((b"module leaf; pub i32 get( {", "E0100"),
                                       (b"module leaf;\xff", "E0001")):
                        leaf.write_bytes(body)
                        issue, = pull()
                        assert issue["code"] == code, issue
                        assert issue["relatedInformation"][0]["location"]["uri"] == leaf.as_uri()
                    leaf.write_bytes(value.encode())
                    assert not pull()
                    moved = "\n" + library
                    dep.write_bytes(moved.encode())
                    assert query("definition", position=point) == [dict(uri=dep.as_uri(), range=span(moved, declaration))]
                    dep.write_bytes(library.encode())
                    assert query("definition", position=point) == [definition]
                    saved = project / "saved.c100"
                    entry.write_text("module saved; pub i32 old(){return 0;}")
                    saved.hardlink_to(entry)
                    alias = "module app; import saved; i32 main(){return saved.old();}"
                    assert edit(7, alias)[0]["code"] == "E0303"
                    saved.unlink()
                    saved.symlink_to(entry)
                    assert edit(8, alias) and query("documentSymbol") == []
                    saved.unlink()
                    entry.write_text("broken but editable")
                    if compiler == driver:
                        # The declaration and both uses come from the checked
                        # graph. A homonymous function in another module is
                        # unrelated. A long comment crosses sparse checkpoints.
                        other = project / "other.c100"
                        other.write_text("module other; pub i32 get(){return 33;}")
                        graph = ("module app; import support.lib; import other; import std.math; import leaf;\n"
                                 "i32 main(){return math.clamp(leaf.get(),other.get(),lib.answer());}")
                        assert not edit(9, graph)
                        assert [x["name"] for x in query("documentSymbol")] == ["main"]
                        at = span(graph, "get")["start"]
                        uses = [dict(uri=entry.as_uri(), range=span(graph, "leaf.get")),
                                dict(uri=dep.as_uri(), range=span(library, "get"))]
                        target = dict(uri=leaf.as_uri(), range=span(value, "pub i32 get(){return 42;}"))
                        assert query("definition", position=at) == [target]
                        assert query("documentHighlight", position=at) == [dict(range=span(graph, "leaf.get"))]
                        for include in (False, True):
                            found = query("references", position=at, context={"includeDeclaration": include})
                            assert found == uses + ([target] if include else []), found
                        libmath = package / "std/math.c100"
                        math_call = span(graph, "clamp")["start"]
                        loc, = query("definition", position=math_call)
                        assert loc["uri"] == libmath.as_uri(), loc
                        assert query("definition", position=span(graph, "math.clamp")["start"]) == [loc]
                        clean = libmath.read_bytes()
                        faulty = "module std.math;\n/*" + "x" * 512 + "🌙*/ pub i32 clamp(){return absent;}"
                        libmath.write_bytes(faulty.encode())
                        issue, = pull()
                        assert issue["relatedInformation"][0]["location"] == dict(
                            uri=libmath.as_uri(), range=span(faulty, "absent")), issue
                        libmath.write_bytes(clean)
                        assert not pull()
                        other.unlink()
                c.notify("textDocument/didClose", textDocument=doc)
                assert not c.diagnostics(doc["uri"], None)
                denied("diagnostic", -32602)
                c.request("shutdown")
                c.notify("exit")
                assert proc.wait(timeout=10) == 0
            finally:
                if proc.poll() is None:
                    proc.kill()
    c = None
    reuse()
    for compiler in [driver] + ([zero.resolve()] if zero else []):
        exercise(compiler, locked)
        exercise(compiler, [])
        assert entry.read_text() == "broken but editable" and lock.read_bytes() == pin


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stream", type=Path, required=True)
    parser.add_argument("--zero", type=Path)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--large", action="store_true")
    args = parser.parse_args()
    stream = args.stream.resolve()
    tools = tool_env()
    module = command([stream, "--compiler"], SOURCE.read_bytes())
    with tempfile.TemporaryDirectory(prefix="C100 editor $ ") as name:
        folder = Path(name)
        reference = None
        nav_versions(stream)
        open_frames(stream, folder)
        imports = folder / "import reports 🌙"
        imports.mkdir()
        qualified = None
        if args.zero:
            command([args.zero, "check", SOURCE, "--json"])
            reference = session([args.zero.resolve(), "lsp"], folder, False)
            outline = navigation_session([args.zero.resolve(), "lsp"], folder, False)
            inferred_locals([args.zero.resolve(), "lsp"], folder, False)
            scalar_hovers([args.zero.resolve(), "lsp"], folder, False)
            scalar_dependency([args.zero.resolve(), "lsp"], imports, False)
            qualifier_navigation([args.zero.resolve(), "lsp"], imports, False)
            diagnostic_details([args.zero.resolve(), "lsp"], folder, reference=True)
            syntax_reports([args.zero.resolve(), "lsp"], folder, reference=True)
            dependency_details([args.zero.resolve(), "lsp", "--project", imports], imports, reference=True)
            qualified = qualified_reports([args.zero.resolve(), "lsp", "--project", imports], imports)
        for level in (0, 2):
            _, exe = compile_module(folder, "editor", module, level, tools)
            launch = [exe, "--stdio", stream]
            actual = session(launch, folder, True)
            symbols = navigation_session(launch, folder, True)
            completion_session(launch, folder)
            completion_session([*launch, imports, ROOT, "--graph"], imports, graph=True, zero=args.zero)
            for mode in ("", "legacy", "graph", "locked"):
                repair_session(exe, stream, folder / f"repair-{mode}-{level}", mode)
            rename_session(launch, folder)
            diagnostic_details(launch, folder)
            syntax_reports(launch, folder)
            dependency_details([*launch, imports, ROOT, "--graph"], imports)
            dependency_details([*launch, imports, ROOT, "--entry"], imports)
            for mode in ("--graph", "--entry"):
                observed = qualified_reports([*launch, imports, ROOT, mode], imports)
                if qualified is not None:
                    assert observed == qualified
            batch_hovers(launch, folder)
            batch_hovers([*launch, imports, ROOT, "--graph"], imports)
            inferred_locals(launch, folder, True)
            scalar_hovers(launch, folder, True)
            scalar_dependency([*launch, imports, ROOT, "--graph"], imports, True)
            qualifier_navigation([*launch, imports, ROOT, "--graph"], imports, True)
            if reference is not None:
                assert actual == reference and symbols == outline
            trivia_edits(launch, folder)
            recovery(launch, folder)
            specialized_types(exe, stream, folder, level, tools)
            sub = folder / str(level)
            sub.mkdir()
            project_session(exe, stream, sub, args.trace)
            entry_session(exe, stream, sub, level, tools, args.zero, args.trace)
            if args.large:
                document_limits(launch, folder)
                if level == 2:
                    compiler_edit(launch, folder)
            if args.trace:
                audit(exe, stream, folder)
    print("C100 editor passed framing, transactional edits, checked renames, navigation, UTF-16 diagnostics, reuse and recovery at O0 and O2")


if __name__ == "__main__":
    main()
