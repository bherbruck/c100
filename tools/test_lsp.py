"""Drive the compiler's stdio LSP with no Python or other executables on PATH."""
import json
import os
from pathlib import Path
import random
import select
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
STANDALONE = "--standalone" in sys.argv[1:]
ARGS = [arg for arg in sys.argv[1:] if arg != "--standalone"]
CC = Path(ARGS[0] if ARGS else ROOT / "build/c100").resolve()


def install_cli(folder):
    # Like test_seed_editor, use an isolated installation containing
    # just the catalogue inputs needed here. No global package mutation.
    for name in ("bin", "std", "examples"):
        (folder / name).mkdir(parents=True)
    for name in ("c100", "c100-ir", "c100-lsp", "c100-plan"):
        shutil.copy2(CC.parent / name, folder / "bin")
    for name in ("math", "slice"):
        shutil.copy2(CC.parent.parent / "std" / (name + ".c100"), folder / "std")
    shutil.copy2(CC.parent.parent / "examples/quarter.c100", folder / "examples")
    return folder / "bin/c100"


class Client:
    def __init__(self, proc):
        self.proc = proc
        self.pending = b""
        self.sequence = 0

    def send(self, body):
        if not isinstance(body, bytes):
            body = json.dumps({"jsonrpc": "2.0", **body}, ensure_ascii=False).encode()
        self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.proc.stdin.flush()

    def receive(self):
        # Editor clients wait for the reply with stdin open. Check flushing and
        # byte framing, allowing both fragmented and back-to-back messages.
        deadline = time.monotonic() + (120 if STANDALONE else 15)
        while True:
            header, sep, body = self.pending.partition(b"\r\n\r\n")
            if sep:
                fields = dict(line.split(b":", 1) for line in header.lower().split(b"\r\n"))
                size = int(fields[b"content-length"])
                assert 0 < size <= 32 * 1024 * 1024, size
                if len(body) >= size:
                    reply = json.loads(body[:size].decode("utf-8"))
                    self.pending = body[size:]
                    assert reply["jsonrpc"] == "2.0", reply
                    return reply
            ready, _, _ = select.select([self.proc.stdout], [], [], max(0, deadline - time.monotonic()))
            assert ready, ("timed out waiting for LSP response", self.pending[:500])
            data = os.read(self.proc.stdout.fileno(), 65536)
            assert data, ("unexpected EOF", self.proc.poll(), self.pending[:500])
            self.pending += data

    def notify(self, method, **params):
        self.send({"method": method, "params": params})

    def request(self, method, **params):
        self.sequence += 1
        self.send({"id": self.sequence, "method": method, "params": params})
        reply = self.receive()
        assert reply.get("id") == self.sequence and "error" not in reply, reply
        return reply["result"]

    def diagnostics(self, uri, version):
        item = self.receive()
        assert item.get("method") == "textDocument/publishDiagnostics" and "id" not in item, item
        params = item["params"]
        assert params["uri"] == uri and params.get("version") == version, params
        self.stats = params.get("c100")
        return params["diagnostics"]

    def work(self, checked=None, semantic=None, ir=None, diagnostic=False):
        if STANDALONE:
            # The installed editor reports diagnostic reuse. The
            # hosted server additionally tracks work by function.
            assert self.stats == {"diagnostic_reused": diagnostic}, self.stats
        else:
            if checked is not None:
                assert self.stats["semantic_checked"] == checked, self.stats
            if semantic is not None:
                assert self.stats["semantic_reused"] == semantic, self.stats
            if ir is not None:
                assert self.stats["reused"] == ir, self.stats

    def open(self, uri, text):
        self.notify("textDocument/didOpen", textDocument={
            "uri": uri, "languageId": "c100", "text": text, "version": 1})
        errors = self.diagnostics(uri, 1)
        assert not errors, errors

    def change(self, uri, version, *replacements):
        self.notify("textDocument/didChange", textDocument={"uri": uri, "version": version},
                    contentChanges=[{"text": text} for text in replacements])


def position(prefix):
    lines = prefix.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return {"line": len(lines) - 1, "character": len(lines[-1].encode("utf-16-le")) // 2}


def span(source, token, occurrence=0):
    # Model positions independently in UTF-16 code units, including CRLF.
    start = -1
    for _ in range(occurrence + 1):
        start = source.index(token, start + 1)

    return {"start": position(source[:start]), "end": position(source[:start + len(token)])}


def documents(client, folder):
    # The first document has no file. The second overrides a different saved revision.
    path = folder / "editing.c100"
    other = folder / "installed.c100"
    other.write_text("module installed; i32 incomplete(", encoding="utf-8")
    uri = path.as_uri()
    doc = {"uri": uri}
    first = "i32 adjust(i32 input) { i32 count = input + 1; return count + count; }"
    second = "i32 main(){i32 count = 3; return adjust(count);}"
    source = "module editing;\r\n/*🌙α*/ " + first + "\r\n" + second
    client.open(uri, source)
    lib = ("module installed; import std.slice;\n"
           "bool empty(slice<u8> b) { return slice.is_empty(b); }")
    client.open(other.as_uri(), lib)

    def query(method, **params):
        return client.request("textDocument/" + method, textDocument=doc, **params)

    symbols = query("documentSymbol")
    assert [(s["name"], s["kind"], s["range"]) for s in symbols] == [
        ("adjust", 12, span(source, first)), ("main", 12, span(source, second))], symbols
    uses = [span(source, "count", i) for i in (1, 2)]
    declaration = span(source, "i32 count = input + 1;")
    at = uses[1]["start"]
    hover = query("hover", position=at)
    assert hover["range"] == uses[1] and "i32 count" in hover["contents"]["value"], hover
    assert query("definition", position=at) == [{"uri": uri, "range": declaration}]
    # Same-spelling bindings in main must never be included.
    for include in (False, True):
        refs = query("references", position=at, context={"includeDeclaration": include})
        expected = uses + ([declaration] if include else [])
        assert len(refs) == len(expected) and all(
            {"uri": uri, "range": r} in refs for r in expected), refs
    at = span(source, "adjust", 1)["start"]
    assert query("definition", position=at) == [{"uri": uri, "range": span(source, first)}]
    assert query("hover", position={"line": 1, "character": 1}) is None

    # Splitting the moon's surrogate pair is invalid. An overlong column at
    # the same line must clamp to its end, outside the function.
    client.send({"id": "split", "method": "textDocument/hover", "params": {
        "textDocument": doc, "position": {"line": 1, "character": 3}}})
    reply = client.receive()
    assert reply["id"] == "split" and reply["error"]["code"] == -32602, reply
    assert query("hover", position={"line": 1, "character": 1000}) is None

    # A lone CR is a lexer error, but its range must still cross an LSP line.
    lone = "module editing;\ri32 main(){return 42;}"
    client.change(uri, 2, lone)
    errors = client.diagnostics(uri, 2)
    assert len(errors) == 1 and errors[0]["code"] == "E0001", errors
    assert errors[0]["range"] == span(lone, "\r"), errors
    bad = "module editing;\r\n/*é🧭*/ i32 broken(){return missing;}"
    client.notify("textDocument/didChange", textDocument=dict(doc, version=3),
                  contentChanges=[{"range": span(lone, "\r"), "text": "\r\n"}])
    assert not client.diagnostics(uri, 3)
    client.change(uri, 4, bad)
    errors = client.diagnostics(uri, 4)
    assert len(errors) == 1, errors
    error = errors[0]
    assert error["code"] == "E0301" and error["severity"] == 1 and "missing" in error["message"], error
    assert error["range"] == span(bad, "missing"), error
    client.change(uri, 5, source, "module editing; i32 repaired(){return 42;}")
    assert not client.diagnostics(uri, 5)
    client.change(uri, 4, bad)
    client.change(uri, 5, source)
    assert [s["name"] for s in query("documentSymbol")] == ["repaired"]
    client.notify("textDocument/didClose", textDocument=doc)
    assert not client.diagnostics(uri, None)

    # The other buffer and installed library still resolve after closing the first.
    target = {"textDocument": {"uri": other.as_uri()}, "position": span(lib, "is_empty")["start"]}
    hover = client.request("textDocument/hover", **target)["contents"]["value"]
    assert "bool is_empty" in hover and "without reading its contents" in hover, hover
    locations = client.request("textDocument/definition", **target)
    installed = CC.parent.parent / "std/slice.c100"
    assert len(locations) == 1 and locations[0]["uri"] == installed.as_uri(), locations
    assert locations[0]["range"]["start"] == span(installed.read_text(), "pub")["start"]
    assert not path.exists() and other.read_text().endswith("incomplete(")


def incremental(client, folder):
    uri = (folder / "batch.c100").as_uri()
    doc = {"uri": uri}
    base = "module batch;\r\n/*🌙α*/ i32 first(){return 3;}\r\ni32 call(){return first();}"
    client.open(uri, base)

    def submit(version, events):
        # contentChanges may precede the target document in the JSON object.
        client.notify("textDocument/didChange", contentChanges=events,
                      textDocument=dict(doc, version=version))

    def check(source, *names):
        actual = client.request("textDocument/documentSymbol", textDocument=doc)
        expected = []
        for name in names:
            start = source.index("i32 " + name)
            expected.append((name, span(source, source[start:source.index("}", start) + 1])))
        assert [(s["name"], s["range"]) for s in actual] == expected, actual

    def point(line, column):
        return {"line": line, "character": column}

    def ranged(a, b, text):
        return {"range": {"end": b, "start": a}, "text": text}

    def insert(at, text):
        return ranged(at, at, text)

    def change(source, token, text, occurrence=0):
        return {"rangeLength": len(token.encode("utf-16-le")) // 2,
                "text": text, "range": span(source, token, occurrence)}

    # A full replacement in the middle resets all coordinates. Every subsequent
    # edit uses the buffer from the previous one. Intermediate errors stay private.
    events = [change(base, "first", "broken"), {"text": base}]
    source = base
    for old, new in [("🌙α", "🐳ß☃🐳"), ("first", "longer_name"),
                     ("return 3", "return 55"), ("\r\n", ""), ("first", "longer_name")]:
        events.append(change(source, old, new))
        source = source.replace(old, new, 1)
    # Clamp one position before the CRLF and another at EOF.
    events += [insert(point(0, 2147483647), " /*é*/"),
               insert(point(999, 12), "\ni32 after(){return 2;}")]
    source = source.replace("\r\n", " /*é*/\r\n") + "\ni32 after(){return 2;}"
    submit(2, events)
    assert not client.diagnostics(uri, 2)
    check(source, "longer_name", "call", "after")
    at = span(source, "longer_name", 1)["start"]
    assert client.request("textDocument/definition", textDocument=doc, position=at) == [
        {"uri": uri, "range": span(source, "i32 longer_name(){return 55;}")}]

    # Remove a multiline region containing a CRLF, LF and a non-ASCII scalar.
    removed = " /*é*/\r\ni32 call(){return longer_name();}\n"
    submit(3, [change(source, removed, "\r\n")])
    source = source.replace(removed, "\r\n")
    assert not client.diagnostics(uri, 3)
    check(source, "longer_name", "after")
    valid = change(source, "55", "missing")
    submit(4, [valid])
    errors = client.diagnostics(uri, 4)
    source = source.replace("55", "missing")
    assert len(errors) == 1 and errors[0]["code"] == "E0301", errors
    assert errors[0]["range"] == span(source, "missing")
    submit(5, [change(source, "missing", "42")])
    source = source.replace("missing", "42")
    assert not client.diagnostics(uri, 5)

    a = point(1, 2)
    b = point(1, 4)
    split = point(1, 3)
    bad = [
        {}, {"text": None}, {"text": "", "range": None}, {"text": "", "range": {}},
        {"text": "", "range": {"start": a}}, {"text": "", "rangeLength": 0},
        ranged(b, a, ""), ranged(point(1, 1000), point(1, 999), ""),
        ranged(a, point(0, 3), ""), ranged(split, b, ""), ranged(a, split, ""),
        ranged(point(999, 1), point(998, 4), ""),
        insert(point(-1, 0), ""), insert(point(1, 2.5), ""), insert(point(1, True), ""),
        insert(point(2147483648, 0), ""), insert({"line": 1}, ""), insert(None, ""),
        dict(ranged(a, b, ""), rangeLength=1), dict(ranged(a, b, ""), rangeLength=-1),
        dict(ranged(a, b, ""), rangeLength="2"),
    ]

    def rejected(events):
        submit(6, events)
        warning = client.receive()
        assert warning.get("method") == "window/logMessage", warning

    # Every malformed event is preceded by a valid mutation and followed by
    # a full replacement. Neither mutation may leak, even after a budget error.
    rejected([])
    for invalid in bad:
        rejected([{"text": base}, invalid, {"text": "module wrong;"}])
    rejected([{"text": "module wrong;"}] * 1025)
    # Count the source before every edit, including the first. 512 snapshots
    # of 128 KiB plus the original source exceed the 64 MiB work allowance.
    rejected([{"text": "a" * 131072}] + [insert(point(0, 0), "")] * 512)
    check(source, "longer_name", "after")
    # Stale edits cannot apply, even if the coordinates would now be invalid.
    submit(4, [insert(point(0, 0), "broken")])
    submit(5, [ranged(b, a, "")])
    submit(6, [change(source, "after", "recovered")])
    assert not client.diagnostics(uri, 6)
    check(source.replace("after", "recovered"), "longer_name", "recovered")
    client.notify("textDocument/didClose", textDocument=doc)
    assert not client.diagnostics(uri, None)


def signed_versions(client, folder):
    """Document versions are signed. Positions and range lengths are unsigned."""
    uri = (folder / "versions.c100").as_uri()
    doc = dict(uri=uri)
    source = "module signed_versions; i32 f(){return 42;}"
    first, last = -(2**31), 2**31 - 1
    client.notify("textDocument/didOpen", textDocument=dict(doc, version=first, text=source))
    assert not client.diagnostics(uri, first)

    def symbols(rev):
        rows = client.request("textDocument/documentSymbol", textDocument=dict(doc, version=rev))
        assert [row["name"] for row in rows] == ["f"], rows

    symbols(first)
    client.change(uri, -10, source)
    assert not client.diagnostics(uri, -10)
    symbols(-10)
    client.change(uri, -1, source.replace("42", "missing"))
    error, = client.diagnostics(uri, -1)
    assert error["code"] == "E0301", error
    for bad in (first-1, last+1, -(10**40), -1.5, "-1"):
        client.change(uri, bad, source)
        warning = client.receive()
        assert warning.get("method") == "window/logMessage", warning
    # Neither a stale version nor an invalid edit may replace the buffer.
    client.change(uri, first, source)
    client.change(uri, -1, source)
    client.notify("textDocument/didChange", textDocument=dict(doc, version=0),
                  contentChanges=[dict(range=span(source, "42"), rangeLength=-1, text="42")])
    assert client.receive()["method"] == "window/logMessage"
    client.notify("textDocument/didChange", textDocument=dict(doc, version=0),
                  contentChanges=[dict(range=error["range"], rangeLength=7, text="42")])
    assert not client.diagnostics(uri, 0)
    client.change(uri, last, source)
    assert not client.diagnostics(uri, last)
    client.change(uri, last, "broken")
    symbols(last)
    client.notify("textDocument/didClose", textDocument=doc)
    assert not client.diagnostics(uri, None)


def unicode_batches(client, folder):
    """Generate valid successive ranges from independent Python text snapshots."""
    rng = random.Random(1024)
    alphabet = ["λ", "🦉", "🌊", "e", "\u0301", "中", "\t", " ", "\r\n", "\n"]
    uri = (folder / "unicode.c100").as_uri()
    doc = {"uri": uri}
    prefix = "module unicode;\r\n/*"
    declaration = "i32 stable(){return 0;}"
    body = list(alphabet)
    client.open(uri, prefix + "".join(body) + "*/ " + declaration)
    for version in range(2, 26):
        edits = []
        for _ in range(6):
            a, b = sorted(rng.choices(range(len(body) + 1), k=2))
            replacement = rng.choices(alphabet, k=rng.randrange(9))
            left = prefix + "".join(body[:a])
            removed = "".join(body[a:b])
            edits.append({"text": "".join(replacement),
                          "range": {"start": position(left), "end": position(left + removed)},
                          "rangeLength": len(removed.encode("utf-16-le")) // 2})
            body[a:b] = replacement
        client.notify("textDocument/didChange", textDocument=dict(doc, version=version),
                      contentChanges=edits)
        assert not client.diagnostics(uri, version)
        source = prefix + "".join(body) + "*/ " + declaration
        symbols = client.request("textDocument/documentSymbol", textDocument=doc)
        assert len(symbols) == 1 and symbols[0]["range"] == span(source, declaration), (version, symbols)
    client.notify("textDocument/didClose", textDocument=doc)
    assert not client.diagnostics(uri, None)


def spelling_collisions(client, folder):
    # Aa and BB collide under the lexer's multiplier. Exercise both
    # sides of the chunk boundary and repeated clones after a rejected edit.
    uri = (folder / "spellings.c100").as_uri()
    names = ["Aa", "BB", "x"*4095, "y"*4096]
    declarations = [f"i32 {name}(){{return {i};}}" for i, name in enumerate(names)]
    source = ("module spellings;\n" + "\n".join(declarations) +
              "\ni32 sum(){return " + "+".join(name+"()" for name in names) +
              ";}\ni32 main(){return sum()+7;}")
    client.open(uri, source)
    where = span(source, "7;")
    for version, edit in enumerate(["8;", "Z;", "9;", "7;"], 2):
        client.notify("textDocument/didChange", textDocument=dict(uri=uri, version=version),
                      contentChanges=[{"range": where, "text": edit}])
        errors = client.diagnostics(uri, version)
        if edit == "Z;":
            assert len(errors) == 1 and errors[0]["code"] == "E0301", errors
            assert errors[0]["range"] == span(source, "7")
            continue
        assert not errors, errors
        client.work(1, 5, 5)
        for name, decl in zip(names, declarations):
            target = client.request("textDocument/definition", textDocument=dict(uri=uri),
                                    position=span(source, name, 1)["start"])
            assert target == [{"uri": uri, "range": span(source, decl)}], target
    client.notify("textDocument/didClose", textDocument=dict(uri=uri))
    assert not client.diagnostics(uri, None)


def retention(client, folder):
    # Freeze the syntax workload independently of ongoing compiler changes.
    # 48,000 calls used to evict this snapshot on 64-bit hosts, turning a
    # single-constant edit into a full semantic check and IR rebuild.
    uri = (folder / "pressure.c100").as_uri()
    source = "module pressure; bool lower(i32 c){return 48 <= c;}\nvoid sink(i32 x){}\n"
    body = "sink(1);" * 300
    source += "".join(f"void f{i}(){{{body}}}\n" for i in range(160))
    client.open(uri, source)
    client.work(162)
    client.notify("textDocument/didChange", textDocument=dict(uri=uri, version=2),
                  contentChanges=[{"range": span(source, "48"), "text": "49"}])
    assert not client.diagnostics(uri, 2)
    client.work(1, 161, 161)
    client.notify("textDocument/didClose", textDocument=dict(uri=uri))
    assert not client.diagnostics(uri, None)


def compiler_edits(client, folder):
    uri = (folder / "work.c100").as_uri()
    doc = {"uri": uri}
    source = (ROOT/"compiler/seed.c100").read_text()
    client.open(uri, source)
    n = None
    if not STANDALONE:
        n = client.stats["semantic_checked"]
        assert n > 100
    client.work(semantic=0)
    # Use the same span for all edits, including a failed name lookup and repair.
    where = span(source, "48 <= c")
    for version, edit in enumerate(["49 <= c", "xx <= c", "48 <= c"], 2):
        client.notify("textDocument/didChange", textDocument=dict(doc, version=version),
                      contentChanges=[{"range": where, "text": edit}])
        errors = client.diagnostics(uri, version)
        if version == 3:
            assert errors and errors[0]["code"] == "E0301"
            if STANDALONE:
                client.work()
                assert errors[0]["message"] == "Unknown name 'xx'", errors
            else:
                assert client.stats is None
        else:
            assert not errors, errors
            others = n-1 if n is not None else None
            client.work(1, others, others)
    # Insert and remove an ordinary helper in the actual compiler. All
    # unchanged bodies survive both edits, even with shifted source spans.
    header = "i32 digit(i32 c) {"
    added = "i32 new_digit_helper(i32 c) {return digit(c);}\n" + header
    extended = source.replace(header, added)
    for version, before, old, new, checked in [
        (5, source, header, added, 1), (6, extended, added, header, 0)
    ]:
        client.notify("textDocument/didChange", textDocument=dict(doc, version=version),
                      contentChanges=[{"range": span(before, old), "text": new}])
        assert not client.diagnostics(uri, version)
        client.work(checked, n, n, diagnostic=version == 6)
    client.notify("textDocument/didClose", textDocument=doc)
    assert not client.diagnostics(uri, None)


def dependencies(client, folder):
    uri = (folder / "work.c100").as_uri()
    doc = {"uri": uri}
    # Reopen the same URI, then change the dependency on disk between queries.
    dep = folder / "util.c100"
    decl = "pub i32 answer(){return 42;}"
    dep.write_text("module util;" + decl)
    source = "module work; import util; i32 main(){return util.answer();}"
    client.open(uri, source)
    client.work(semantic=0)
    def definition():
        return client.request("textDocument/definition", textDocument=doc,
                              position=span(source, "answer")["start"])
    before = definition()
    assert before and before[0]["range"]["start"]["line"] == 0, before
    dep.write_text("module util;\n\n" + decl)
    after = definition()
    assert after and after[0]["range"]["start"]["line"] == 2, after
    dep.write_text("module util;pub bool answer(){return true;}")
    assert not definition()
    client.change(uri, 2, source)
    errors = client.diagnostics(uri, 2)
    assert errors and errors[0]["code"] == "E0400", errors
    dep.write_text("module util;" + decl)
    client.change(uri, 3, source)
    assert not client.diagnostics(uri, 3) and definition() == before
    client.notify("textDocument/didClose", textDocument=doc)
    assert not client.diagnostics(uri, None)


def declarations(client, folder):
    path = folder / "declarations.c100"
    uri = path.as_uri()
    dependency = folder / "helper.c100"
    library = """module helper;
pub const i32 delta=1;
pub #effects(alloc,external) i32 inc(i32 arg){return arg+delta;}
"""
    dependency.write_text(library)
    start = """module declarations;
import helper;
const i32 offset=40;
const i32 bias=offset+1;
type Transform=fn(i32 arg)->i32 #pure;
#pure i32 apply(Transform cb, i32 input){return cb(input);}
i32 value(){auto local=bias;return local;}
"""
    direct = "i32 direct(){return value()+helper.delta;}\n"
    callback = "i32 callback(){return apply(helper.inc,value());}\n"
    entry = "i32 main(){return direct()+callback();}\n"
    original = start + direct + callback + entry
    client.open(uri, original)
    client.work(6)
    version = 1

    def update(text, reused=None, checked=None, code=None):
        nonlocal version
        version += 1
        # Compare every updated snapshot with independently checked source,
        # including the UTF-16 coordinates of diagnostics after a moved site.
        path.write_text(text)
        clean = subprocess.run([CC, "check", path, "--json"], capture_output=True, timeout=10)
        data = json.loads(clean.stdout)
        client.change(uri, version, text)
        got = client.diagnostics(uri, version)
        if code:
            assert clean.returncode == 1 and data["diagnostics"][0]["code"] == code, data
            assert client.stats is None
            for error in data["diagnostics"]:
                assert error["file"] == str(path)
            source = text.encode()
            expected = [{"range": {key: position(source[:d[key]].decode()) for key in ("start", "end")},
                         "severity": 1, "source": "c100", "code": d["code"], "message": d["message"]}
                        for d in data["diagnostics"]]
            assert got == expected, (got, expected)
        else:
            assert clean.returncode == 0 and data["ok"] and not got, (data, got)
            client.work(checked, reused)

    # Reordering by itself reuses every body. The live interface comparison
    # remains independent and still prevents reuse of incompatible IR.
    reordered = "/* 🧪 */ " + start + entry + callback + direct
    update(reordered, 6, 0)
    client.work(ir=0)
    edited = reordered + "i32 extra(){return direct();}"
    update(edited, 6, 1)
    update(edited, 7, 0)
    # No prior use-site points at a new name. Check the previous absence
    # of a visible declaration for both parameters and locals.
    for name in ("input", "local"):
        update(edited + f"const i32 {name}=1;", code="E0302")
        update(edited + f"i32 {name}(){{return 1;}}", code="E0302")
    update(edited.replace(direct, ""), code="E0301")
    update(edited.replace(direct, "const i32 direct=0;"), code="E0400")
    update(edited.replace("const i32 bias=offset+1;", "i32 bias(){return 41;}"), code="E0400")
    update(edited.replace("direct(){", "renamed(){"), code="E0301")
    update(reordered, 6, 0)
    # The dependent constant has identical syntax and a new evaluated value.
    changed = reordered.replace("offset=40", "offset=41")
    update(changed, 5, 1)
    client.work(ir=5)
    update(changed.replace("const i32 bias=offset+1;", "const bool bias=true;"), code="E0400")
    proof = changed.replace("return local;", "#prove(bias==42);return local;")
    update(proof, 5, 1)
    update(proof.replace("offset=41", "offset=42"), code="E0701")
    dependency.write_text(library.replace("delta=1", "delta=2"))
    update(proof, 4, 2)
    # Qualified direct references, passed functions and their effects.
    for replacement, code in [
        (library.replace("pub const", "const"), "E0301"),
        (library.replace("pub #", "#"), "E0301"),
        (library.replace("return arg", "free(alloc(2));return arg"), "E0600"),
    ]:
        dependency.write_text(replacement)
        update(proof, code=code)
    dependency.write_text(library)
    update(original, 3, 3)
    client.notify("textDocument/didClose", textDocument={"uri": uri})
    assert not client.diagnostics(uri, None)


def large_text(client, folder):
    uri = (folder / "large.c100").as_uri()
    doc = {"uri": uri}
    # Repeated text includes quotes, backslashes and mixed line endings.
    filler = '/* " \\ /\t */\r\n' * 340
    source = "module large;\n" + filler + "i32 initial(){return 7;}"
    client.open(uri, source)

    def symbols(text, name):
        entries = client.request("textDocument/documentSymbol", textDocument=doc)
        assert [(s["name"], s["range"]) for s in entries] == [
            (name, span(text, text[text.index("i32 "):]))], entries

    def event(text, version=2):
        # Put the numeric version and URI *after* the large string.
        return json.dumps({"jsonrpc": "2.0", "method": "textDocument/didChange",
                           "params": {"contentChanges": [{"text": text}],
                                      "textDocument": dict(doc, version=version)}},
                          ensure_ascii=False).encode()

    symbols(source, "initial")
    changed = source.replace("initial", "updated")
    good = event(changed)
    # Ill-formed strings or structural errors anywhere are parse errors,
    # including malformed Unicode escapes late in a long text value.
    for bad in [good[:-1], good + b" false", good + b"\x00",
                *(good.replace(b"updated", c) for c in (
                    b"\\q", b"\\uD800", b"\\uDC00", b"\\uD800\\uDBFF", b"\xff", b"\n"))]:
        client.send(bad)
        reply = client.receive()
        assert reply["id"] is None and reply["error"]["code"] == -32700, reply
    for bad in [good.replace(b'"}]', b'", "text": ""}]'),
                good.replace(b'"}]', b'", "te\\u0078t": ""}]'),
                good.replace(b'"}]', b'", "rangeLength": 1}]'),
                good.replace(b'"}]', b'"}, {"text": 1}]')]:
        assert bad != good
        client.send(bad)
        assert client.receive()["method"] == "window/logMessage"
    symbols(source, "initial")
    client.send(good.replace(b" /", b" \\/"))
    assert not client.diagnostics(uri, 2)
    symbols(changed, "updated")

    # An unrelated nested text field must never supply another field's
    # value. String IDs beyond it should be returned unchanged.
    client.send({"method": "unknown/request", "extra": {"text": changed}, "id": "🌙"})
    reply = client.receive()
    assert reply["id"] == "🌙" and reply["error"]["code"] == -32601, reply
    short = "module large; i32 brief(){return 8;}"
    client.notify("textDocument/didChange", extra={"text": changed},
                  contentChanges=[{"text": short}], textDocument=dict(doc, version=3))
    assert not client.diagnostics(uri, 3)
    symbols(short, "brief")
    # Both raw multibyte text and a surrogate pair should decode identically.
    wide = source.replace("initial", "wide").replace("i32 wide", "/*🌙*/ i32 wide")
    for version, scalar in enumerate(("🌙".encode(), b"\\ud83c\\udf19"), 4):
        client.send(event(wide, version).replace("🌙".encode(), scalar))
        assert not client.diagnostics(uri, version)
        symbols(wide, "wide")
    client.notify("textDocument/didClose", textDocument=doc)
    assert not client.diagnostics(uri, None)


def session(folder, shutdown):
    # Explicit import grants are independent of initialize.rootUri.
    command = [CC, "lsp"] + ([folder] if STANDALONE else [])
    with subprocess.Popen(command, cwd=folder, env=dict(os.environ, PATH=""),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            client = Client(proc)
            caps = client.request("initialize", processId=None, rootUri=folder.as_uri(),
                                  capabilities={})["capabilities"]
            assert caps["textDocumentSync"] == 2 and caps["positionEncoding"] == "utf-16", caps
            assert all(caps[name + "Provider"] for name in ("documentSymbol", "hover", "references", "definition"))
            client.notify("initialized")
            if shutdown:
                client.send(b'{"jsonrpc":"2.0","id":9,"method":')
                reply = client.receive()
                assert reply["id"] is None and reply["error"]["code"] == -32700, reply
                client.notify("unknown/notification")
                client.send({"method": "unknown/request", "id": "unsupported", "params": {}})
                reply = client.receive()
                assert reply["id"] == "unsupported" and reply["error"]["code"] == -32601, reply
                documents(client, folder)
                incremental(client, folder)
                signed_versions(client, folder)
                unicode_batches(client, folder)
                if STANDALONE:
                    # The full compiler is an import-free source. Exercise
                    # the standalone undo cache without any filesystem grant.
                    with subprocess.Popen([CC, "lsp"], cwd=folder, env=dict(os.environ, PATH=""),
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as single:
                        try:
                            local = Client(single)
                            local.request("initialize")
                            signed_versions(local, folder)
                            compiler_edits(local, folder)
                            assert local.request("shutdown") is None
                            local.notify("exit")
                            assert single.wait(timeout=10) == 0
                        finally:
                            if single.poll() is None:
                                single.kill()
                else:
                    compiler_edits(client, folder)
                dependencies(client, folder)
                spelling_collisions(client, folder)
                retention(client, folder)
                declarations(client, folder)
                large_text(client, folder)
                assert client.request("shutdown") is None
            client.notify("exit")
            assert proc.wait(timeout=10) == (0 if shutdown else 1), proc.returncode
            assert not client.pending and not proc.stdout.read(), "unexpected trailing LSP output"
        finally:
            if proc.poll() is None:
                proc.kill()


def text_differential(folder):
    """Compare a literal text key with an equivalent escaped key.

    The latter takes the normal std.json path. Passing a second compiler
    on the command line also checks the original wire bytes on that build.
    """
    filler = b"a" * 4100
    cases = []
    for tail in (
        b"\\u0000", b"\\uD800", b"\\ud801\\udc01", b"\\u007f", b"\\u00bb", b"\x7f",
        b"\\\\", b"\x80", b"\\q", b"\\r\\t\\n", b"\\b", b"\\f", b"\\/", b'\\"',
        b'"', b" ", b"\\x12", b"", b"\x00", b"\x1f", "á茶🌙".encode(),
        b"\xc0\x80", b"\xe0\x80\x80", b"\xed\xa0\x80", b"\xf4\x90\x80\x80",
    ):
        cases.append(b'{"params":{"text":"' + filler + tail +
                     b'"},"jsonrpc":"2.0","id":42,"method":"unknown"}')
    for n in range(2039, 2049):
        cases.append(b"{" + b" " * (n - 1) + b'"text":"' + filler +
                     b'","jsonrpc":"2.0","id":42,"method":"unknown"}')
    for n in (62, 63, 64, 65):
        cases.append(b'{"jsonrpc":"2.0","params":' + b"[" * n + b'{"text":"' +
                     filler + b'"}' + b"]" * n + b',"id":111,"method":"unknown"}')
    rng = random.Random(17)
    base = b'{"text":"' + filler + b'","jsonrpc":"2.0","id":"abc","method":"unknown"}'
    for _ in range(80):
        x = rng.choice([b"\\", b":", b"{}", b"\\r", b"\x00", b'"', b"\\udc01", b"\xff", b" "])
        i = rng.choice([rng.randrange(15), len(base) - rng.randrange(56)])
        cases.append(base[:i] + x + base[i + rng.randrange(2):])

    def responses(binary, escaped):
        def frame(body):
            if escaped:
                body = body.replace(b'"text":', b'"te\\u0078t":')
            return b"Content-Length: %d\r\n\r\n" % len(body) + body
        payload = (frame(b'{"jsonrpc":"2.0","method":"initialize","id":0}') +
                   b"".join(map(frame, cases)) +
                   frame(b'{"jsonrpc":"2.0","method":"shutdown","id":1}') +
                   frame(b'{"jsonrpc":"2.0","method":"exit"}'))
        run = subprocess.run([binary, "lsp"], cwd=folder, env=dict(os.environ, PATH=""),
                             input=payload, capture_output=True, timeout=90)
        assert run.returncode == 0 and not run.stderr, (binary, run.stderr[:500])
        return run.stdout

    actual = responses(CC, False)
    assert actual == responses(CC, True), "Different replies for equivalent lexical keys"
    if len(ARGS) > 1:
        assert actual == responses(Path(ARGS[1]).resolve(), False), "Baseline replies changed"


def document_limits(args, folder):
    # Use a valid frame at the exact byte limit and a decoded source
    # exactly one MiB smaller. Later invalid edits must not advance
    # the version or lose a previously checked high-offset declaration.
    frame_limit = 5 * 1024 * 1024
    document_limit = 4 * 1024 * 1024
    uri = (folder / "boundary.c100").as_uri()
    text = "module large; i32 value(){return 1;}".rjust(document_limit)
    with subprocess.Popen(args, cwd=folder, env={"PATH": ""}, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            client = Client(proc)
            client.request("initialize")
            doc = {"uri": uri, "version": 1, "languageId": "c100"}
            body = json.dumps({"jsonrpc": "2.0", "method": "textDocument/didOpen",
                               "params": {"textDocument": dict(doc, text=text)}}).encode()
            client.send(body.ljust(frame_limit))
            assert not client.diagnostics(uri, 1)
            client.notify("textDocument/didOpen", textDocument=dict(doc, version=2, text=text+" "))
            assert client.receive()["method"] == "window/logMessage"
            point = {"line": 0, "character": 0}
            client.notify("textDocument/didChange", textDocument=dict(uri=uri, version=2),
                          contentChanges=[{"range": {"start": point, "end": point}, "text": " "},
                                          {"text": "module lost;"}])
            assert client.receive()["method"] == "window/logMessage"
            outline = client.request("textDocument/documentSymbol", textDocument={"uri": uri})
            assert [item["name"] for item in outline] == ["value"], outline
            assert outline[0]["range"] == span(text, "i32 value(){return 1;}"), outline
            client.notify("textDocument/didChange", textDocument=dict(uri=uri, version=2),
                          contentChanges=[{"range": span(text, "1"), "text": "x"}])
            issue, = client.diagnostics(uri, 2)
            assert issue["code"] == "E0301" and issue["range"] == span(text, "1"), issue
            client.change(uri, 3, text)
            assert not client.diagnostics(uri, 3)
            # Leave stdin open. A rejected length cannot wait for a body.
            proc.stdin.write(b"Content-Length: %d\r\n\r\n" % (frame_limit+1))
            proc.stdin.flush()
            assert proc.wait(timeout=10) == 2 and not proc.stdout.read() and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()


def broken_frames(folder):
    # A malformed frame cannot be resynchronized like a bad JSON body.
    for frame in (b"Content-Length: 8\r\n\r\n{}",
                  b"Content-Length: 2\r\nContent-Length: 2\r\n\r\n{}",
                  b"Content-Length: -1\r\n\r\n"):
        bad = subprocess.run([CC, "lsp"], cwd=folder, env=dict(os.environ, PATH=""),
                             input=frame, capture_output=True, timeout=10)
        assert bad.returncode == 2 and not bad.stdout, (frame, bad)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="c100 editor é ") as tmp:
        if STANDALONE:
            CC = install_cli(Path(tmp) / "install")
        session(Path(tmp), True)
        session(Path(tmp), False)
        text_differential(Path(tmp))
        broken_frames(Path(tmp))
        document_limits([CC, "lsp"], Path(tmp))
    print("LSP framing, recovery, unsaved documents, incremental sync, UTF-16 and installed std passed")
