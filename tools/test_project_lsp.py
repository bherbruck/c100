"""Offline project overlays, dependency diagnostics, lock refresh and stale replies."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile

from test_lsp import CC, ROOT, STANDALONE, Client, install_cli, position, span

ENTRY = """module app;
import support.lib;
import std.math;
i32 saved(){return lib.get();}
i32 main(){#check(false);return saved();}
"""
if STANDALONE:
    # Capture the library before the lease on the transitive import.
    ENTRY = ENTRY.replace("import support.lib;\nimport std.math;", "import std.math;\nimport support.lib;")
BUFFER = ENTRY.replace("saved", "unsaved")
LIB = "module support.lib; import leaf;\n/* 🌙 */ pub i32 get(){return leaf.value();}"
LEAF = "module leaf;\r\n/* 🧪 */ pub i32 value(){return 41;}"
STALE = "Project inputs unavailable or changed"


def run(*args, status=0):
    p = subprocess.run([driver, *args], cwd=work, capture_output=True, text=True,
                       env=env, timeout=30)
    assert p.returncode == status, (args, p.returncode, p.stdout[:300], p.stderr[:500])
    return p


@contextmanager
def server(*args):
    with subprocess.Popen([driver, "lsp", *args], cwd=work, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        client = Client(proc)
        try:
            yield client
            assert client.request("shutdown") is None
            client.notify("exit")
            assert proc.wait(timeout=15) == 0
            err = proc.stderr.read()
            assert b"Sanitizer" not in err and b"runtime error:" not in err, err
        finally:
            if proc.poll() is None:
                proc.kill()


def query(name, document=None, **args):
    return c.request("textDocument/" + name, textDocument=doc if document is None else document, **args)


def pull(document=None):
    reply = query("diagnostic", document)
    assert reply["kind"] == "full"
    return reply["items"]


def bad_query(name, document, code):
    c.send(dict(method="textDocument/" + name, id="bad", params=dict(textDocument=document)))
    failed(c.receive(), code)


def failed(reply, code):
    assert reply["id"] == "bad" and reply["error"]["code"] == code and "result" not in reply, reply


def edit(version, text):
    c.change(uri, version, text)
    errors = c.diagnostics(uri, version)
    assert bool(errors) == (c.stats is None), (errors, c.stats)
    assert pull() == errors
    return errors


def parity(version, text):
    # The same in-memory entry backed by a separate disk tree must match a
    # fresh project check, including byte-to-UTF-16 translation.
    (oracle / "main.c100").write_text(text)
    result = run("check", "--project", oracle, "--entry", *locked, "--json", status=1)
    expected = json.loads(result.stdout)["diagnostics"]
    actual = edit(version, text)
    assert len(actual) == len(expected) > 0, actual
    for item, source in zip(actual, expected):
        assert source["file"] == str(oracle / "main.c100")
        coords = {key: position(text.encode()[:source[key]].decode()) for key in ("start", "end")}
        assert item == dict(code=source["code"], message=source["message"], range=coords,
                            severity=1, source="c100"), (actual, expected)
    assert query("documentSymbol") == []


def interrupt(target, update=False):
    # The kernel stops the driver's first read of the transitive dependency.
    # Replace a previously captured input, then let the compiler finish.
    saved = target.read_bytes()
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGIO})
    try:
        with leaf.open("r+b") as gate:
            fcntl.fcntl(gate, fcntl.F_SETLEASE, fcntl.F_WRLCK)
            if update:
                c.change(uri, 10, BUFFER.replace("unsaved", "fresh"))
            else:
                c.send(dict(method="textDocument/documentSymbol", id="bad", params=dict(textDocument=doc)))
            assert signal.sigtimedwait({signal.SIGIO}, 15) is not None
            target.write_bytes(saved+b" ")
            fcntl.fcntl(gate, fcntl.F_SETLEASE, fcntl.F_UNLCK)
            if update:
                error, = c.diagnostics(uri, 10)
                assert error["message"] == STALE and c.stats is None, error
            else:
                failed(c.receive(), -32801)
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        target.write_bytes(saved)


with tempfile.TemporaryDirectory(prefix='lsp "$ offline" ') as tmp:
    work = Path(tmp)
    install = work / "compiler"
    if STANDALONE:
        driver = install_cli(install)
    else:
        for name in ("build", "tools", "std"):
            (install / name).mkdir(parents=True)
        driver = Path(shutil.copy2(CC, install / "build/c100"))
        for name in ("accept", "lsp", "lock"):
            shutil.copy2(ROOT / "tools" / (name+".c100"), install / "tools")
        for name in ("math", "position", "utf8", "json"):
            shutil.copy2(ROOT / "std" / (name+".c100"), install / "std")
    root = work / "🚀 $(touch invoked) #1"
    (root / "support").mkdir(parents=True)
    entry = root / "main.c100"
    uri = entry.as_uri()
    doc = dict(uri=uri)
    lib = root / "support/lib.c100"
    leaf = root / "leaf.c100"
    entry.write_text(ENTRY)
    lib.write_text(LIB)
    leaf.write_bytes(LEAF.encode())
    (root / "tests").mkdir()
    (root / "tests/unrelated.c100").write_text("invalid")
    hook = root / "build.sh"
    hook.write_text("#!/bin/sh\n: > invoked\nexit 2\n")
    hook.chmod(0o755)
    env = dict(os.environ, PATH="", C100_CLANG=str(hook))
    project = ("--project", root.name)
    pins = work / "entry pins"
    lock = pins / "main.c100.lock"
    locked = ("--locked", pins)
    if STANDALONE:
        assert "lsp --project DIR" in run("--help").stdout
        # Lock directory construction needs the launcher's file utilities.
        # The language server and all checks still run with an empty PATH.
        subprocess.run([driver, "lock", *project, "--entry", "-o", pins], cwd=work, check=True)
    else:
        assert "lsp [--project DIR" in run("--help").stdout
        run("lock", *project, "--entry", "-o", pins)
    initial = lock.read_bytes()
    oracle = work / "oracle"
    shutil.copytree(root, oracle)
    for bad in [("--project",), ("--project", ""), (*locked,), (*project, *locked, *locked),
                (*project, "--locked", ""), (*project, "--entry"), (*project, "--root", root),
                (*project, "--locked", lock), ("--project", root / "missing")]:
        assert not run("lsp", *bad, status=2).stdout
    for target in (root, pins, lock, entry):
        backup = target.with_suffix(".backup")
        target.rename(backup)
        target.symlink_to(backup)
        assert not run("lsp", *project, *locked, status=2).stdout
        target.unlink()
        backup.rename(target)

    with server() as c:
        caps = c.request("initialize")["capabilities"]
        if STANDALONE:
            assert caps["diagnosticProvider"] == dict(interFileDependencies=False, workspaceDiagnostics=False)
            bad_query("diagnostic", doc, -32602)
        else:
            assert "diagnosticProvider" not in caps
            bad_query("diagnostic", doc, -32601)

    with server(*project, *locked) as c:
        c.request("initialize")
        c.notify("textDocument/didOpen", textDocument=dict(doc, version=-(2**31), text=BUFFER))
        assert not c.diagnostics(uri, -(2**31))
        assert not pull(dict(doc, version=-(2**31)))
        assert not edit(-1, BUFFER)
        point = span(BUFFER, "get")["start"]
        assert query("definition", dict(doc, version=-1), position=point)[0]["uri"] == lib.as_uri()
        for method in ("diagnostic", "documentSymbol"):
            bad_query(method, dict(doc, version=-2), -32801)
            # Invalid syntax must not match the valid negative version.
            bad_query(method, dict(doc, version=-(2**31)-1), -32602)
            bad_query(method, dict(doc, version="-1"), -32602)
        assert not pull(dict(doc, version=-1))
        assert not edit(0, BUFFER)
        bad_query("diagnostic", dict(doc, version=-1), -32801)

    # A saved source cannot reappear under a different module name while
    # editing its declaration. Guard both spelling and filesystem aliases.
    saved = root / "saved.c100"
    saved.write_text("module saved; pub i32 earlier(){return 42;}")
    overlay = "module app; import saved; i32 main(){return saved.earlier();}"
    with server() as c:
        c.request("initialize")
        c.notify("textDocument/didOpen", textDocument=dict(uri=saved.as_uri(), version=1, text=overlay))
        # Without a grant the standalone server must not read saved.c100.
        assert c.diagnostics(saved.as_uri(), 1)[0]["code"] == ("E0301" if STANDALONE else "E0303")
    saved.unlink()
    entry.write_text("module saved; pub i32 earlier(){return 42;}")
    for link in (saved.symlink_to, saved.hardlink_to):
        link(entry)
        with server(*project) as c:
            c.request("initialize")
            c.notify("textDocument/didOpen", textDocument=dict(doc, version=1, text=overlay))
            code = "E0301" if STANDALONE and saved.is_symlink() else "E0303"
            assert c.diagnostics(uri, 1)[0]["code"] == code
            assert query("documentSymbol") == []
        saved.unlink()
    entry.write_text(ENTRY)

    with server(*project, *locked) as c:
        caps = c.request("initialize")["capabilities"]
        assert caps["diagnosticProvider"] == dict(interFileDependencies=True, workspaceDiagnostics=False)
        bad_query("diagnostic", doc, -32602)
        c.open(uri, BUFFER)
        assert not pull()
        assert [s["name"] for s in query("documentSymbol")] == ["unsaved", "main"]
        point = span(BUFFER, "get")["start"]
        definition = query("definition", position=point)
        assert len(definition) == 1 and definition[0]["uri"] == lib.as_uri(), definition
        assert "get" in query("hover", position=point)["contents"]["value"]
        assert query("references", position=span(BUFFER, "unsaved")["start"],
                     context={"includeDeclaration": True})
        bad_query("documentSymbol", dict(doc, version=0), -32801)
        bad_query("diagnostic", dict(doc, version=2), -32801)
        assert not pull(dict(doc, version=1))
        for foreign in (lib.as_uri(), (oracle / "main.c100").as_uri(), uri.replace("main", "%6dain")):
            c.notify("textDocument/didOpen", textDocument=dict(uri=foreign, version=2, text=ENTRY))
            assert c.receive()["method"] == "window/logMessage"
            bad_query("documentSymbol", dict(uri=foreign), -32602)
        c.change(uri, 1, "invalid")
        assert not pull()
        parity(2, BUFFER.replace("main()", "other()"))
        parity(3, BUFFER.replace("main()", "main(i32 x)"))
        parity(4, BUFFER.replace("return unsaved()", "/*🌙*/return absent()"))
        parity(5, BUFFER.replace("return unsaved()", "#prove(false);return unsaved()"))
        parity(6, BUFFER.replace("import std.math;", ""))
        assert not edit(7, BUFFER)
        if STANDALONE:
            c.work()
        else:
            assert c.stats["semantic_reused"] > 0

        # Pull fresh diagnostics without editing the entry. An invalid
        # import, new std shadow or stale lock cannot serve old symbols.
        leaf.write_text(LEAF.replace("41", "42"))
        assert pull()[0]["code"] == "E0304"
        assert query("documentSymbol") == [] and query("hover", position=point) is None
        leaf.write_bytes(LEAF.encode())
        assert not pull()
        lock.write_bytes(initial+b"x")
        assert pull()[0]["code"] == "E0304"
        assert query("definition", position=point) == []
        lock.unlink()
        bad_query("diagnostic", doc, -32801)
        bad_query("documentSymbol", doc, -32801)
        c.change(uri, 8, BUFFER)
        assert c.diagnostics(uri, 8)[0]["message"] == STALE
        lock.write_bytes(initial)
        assert not pull()
        entry.rename(root / "saved")
        entry.symlink_to(root / "saved")
        bad_query("documentSymbol", doc, -32801)
        entry.unlink()
        (root / "saved").rename(entry)
        assert not pull()
        (root / "std").mkdir()
        shadow = root / "std/math.c100"
        shadow.write_text("module std.math;")
        assert pull()[0]["code"] == "E0302"
        shadow.unlink()
        # The installed compiler reads library sources directly and uses
        # no hosted acceptance or lock scripts.
        inputs = ([install / "std/math.c100"] if STANDALONE else
                  [install / "tools/accept.c100", install / "tools/lock.c100"])
        for file in (entry, lib, lock, *inputs):
            interrupt(file)
            assert not pull()
        interrupt(entry, update=True)
        assert not pull(dict(doc, version=10))
        fresh = BUFFER.replace("unsaved", "fresh")
        c.notify("textDocument/didChange", textDocument=dict(doc, version=11),
                 contentChanges=[dict(range=span(fresh, "fresh", i), text="after") for i in (0, 1)])
        assert not c.diagnostics(uri, 11)
        assert [s["name"] for s in query("documentSymbol")] == ["after", "main"]
        if STANDALONE:
            # A fresh graph probe can now reuse the checked outline.
            assert not edit(12, fresh.replace("fresh", "after"))
            c.work(diagnostic=True)
        c.notify("textDocument/didClose", textDocument=doc)
        assert not c.diagnostics(uri, None)
        bad_query("diagnostic", doc, -32602)

    with server(*project) as c:
        c.request("initialize")
        c.open(uri, BUFFER)
        broken = LEAF.replace("41", "absent")
        leaf.write_bytes(broken.encode())
        issue, = pull()
        assert issue["code"] == "E0301", issue
        loc = issue["relatedInformation"][0]["location"]
        assert loc == dict(uri=leaf.as_uri(), range=span(broken, "absent")), loc
        assert edit(2, BUFFER) == [issue]
        leaf.write_text("module leaf; pub i32 value( {")
        assert pull()[0]["code"] == "E0100"
        leaf.write_bytes(b"module leaf;\xff")
        assert pull()[0]["code"] == "E0001"
        leaf.write_bytes(LEAF.encode())
        assert not pull()
        lib.write_text("\n" + LIB)
        new = query("definition", position=point)
        assert new[0]["range"]["start"]["line"] == definition[0]["range"]["start"]["line"] + 1
        outside = work / "external.c100"
        outside.write_bytes(LEAF.encode())
        leaf.unlink()
        leaf.symlink_to(outside)
        assert pull()[0]["code"] == "E0301"
        leaf.unlink()
        leaf.write_bytes(LEAF.encode())
        assert not pull()
        if STANDALONE:
            # Never clip ranges to the diagnostic message limit, quote
            # arbitrary source spans, or re-read one document as another.
            for version, length in enumerate((4096, 4097), 3):
                name = "_" + "A" * (length - 2) + "5"
                text = BUFFER.replace("return unsaved()", "/* 🐳 */return " + name)
                (oracle / "main.c100").write_text(text)
                check = run("check", "--project", oracle, "--entry", "--json", status=1)
                expected, = json.loads(check.stdout)["diagnostics"]
                item, = edit(version, text)
                message = f"Unknown name '{name}'" if length == 4096 else "Unresolved name or module"
                assert item["code"] == expected["code"] == "E0301"
                assert item["message"] == expected["message"] == message
                assert item["range"] == span(text, name)
                assert expected["file"] == str(oracle / "main.c100")
                assert text.encode()[expected["start"]:expected["end"]] == name.encode()
            text = BUFFER.replace("import support.lib;", "import absent;")
            item, = edit(5, text)
            assert item["code"] == "E0301" and item["message"] == "Unresolved name or module", item
            assert item["range"] == span(text, "import absent;")
    assert not (work / "invoked").exists() and entry.read_text() == ENTRY and lock.read_bytes() == initial
print("Project LSP entry overlays, lock refresh, imported diagnostics, stale input rejection and recovery passed")
