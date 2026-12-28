"""Exercise the standalone C100 editor over stdio without a host runtime."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from test_lsp import Client, span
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
            caps = c.request("initialize", processId=None, capabilities={})["capabilities"]
            assert caps["textDocumentSync"] == 2 and caps["positionEncoding"] == "utf-16"
            if direct:
                assert not caps["diagnosticProvider"]["interFileDependencies"]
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


def recovery(args, folder):
    for data in (b"Content-Length: 2\r\n\r\n{", b"Content-Length: -1\n\n",
                 b"Content-Length: 2000001\n\n", b"x"*4096,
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
            source = "module disk; i32 f(){return 5;}"
            c.open(uri, source)
            c.change(uri, 2, source)
            assert not c.diagnostics(uri, 2) and c.stats["diagnostic_reused"]
            c.change(uri, 3, source.replace("5", "wrong"))
            assert c.diagnostics(uri, 3)[0]["code"] == "E0301"
            c.change(uri, 4, source)
            assert not c.diagnostics(uri, 4) and c.stats["diagnostic_reused"]
            c.request("shutdown")
            c.notify("exit")
            assert p.wait(timeout=10) == 0
        finally:
            if p.poll() is None:
                p.kill()
    calls = trace.read_text()
    assert calls.count("execve(") == 1 and calls.count("execveat(") == 2, calls
    assert calls.count('["c100-ir", "--check"]') == 2
    assert calls.count("close_range(") == 2 and "never-open-me" not in calls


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

            def pull():
                result = c.request("textDocument/diagnostic", textDocument=doc)
                assert result["kind"] == "full"
                return result["items"]

            values.write_text(clean.replace("42", "missing"))
            first, = pull()
            assert first["code"] == "E0301" and first["message"].startswith("Imported module")
            assert first["range"] == span(source, "import pkg . util;")
            c.change(uri, 2, source)
            assert c.diagnostics(uri, 2) == [first] and not c.stats["diagnostic_reused"]
            values.write_text(clean)
            assert not pull()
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
            # Ignore the client rootUri. Only the explicitly pinned project is visible.
            for version, module in enumerate(("outside", "escape"), 6):
                c.change(uri, version, f"module app; import {module};")
                denied, = c.diagnostics(uri, version)
                assert denied["code"] == "E0301", denied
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
        assert actions.count('["c100-ir", "--editor-check"]') == 9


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
        if args.zero:
            command([args.zero, "check", SOURCE, "--json"])
            reference = session([args.zero.resolve(), "lsp"], folder, False)
        for level in (0, 2):
            _, exe = compile_module(folder, "editor", module, level, tools)
            launch = [exe, "--stdio", stream]
            actual = session(launch, folder, True)
            if reference is not None:
                assert actual == reference
            recovery(launch, folder)
            sub = folder / str(level)
            sub.mkdir()
            project_session(exe, stream, sub, args.trace)
            if args.large and level == 2:
                compiler_edit(launch, folder)
            if args.trace:
                audit(exe, stream, folder)
    print("C100 editor passed framing, transactional edits, UTF-16 diagnostics, reuse and recovery at O0 and O2")


if __name__ == "__main__":
    main()
