"""Read-only standalone MCP parity and authority tests."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from test_seed_stream import ROOT, command, compile_module, tool_env

SOURCE = ROOT / "tools/editor.c100"
MIDPOINT = ROOT / "examples/midpoint.c100"
FILE = 'src/café 🌕 "thing".c100'
NAMES = ["check", "prove", "index", "search", "describe", "examples", "capabilities"]
ENV = {"PATH": "", "C100_CLANG": "/missing/clang"}


def request(method, ident, **params):
    return dict(method=method, id=ident, jsonrpc="2.0", params=params)


def call(tool, ident, **args):
    return request("tools/call", ident, name="c100_" + tool, arguments=args)


def encode(req):
    return req if isinstance(req, bytes) else json.dumps(req).encode()


def query(args, messages):
    result = subprocess.run(args, env=ENV, input=b"\r\n".join(map(encode, messages)),
                            capture_output=True, timeout=60)
    assert result.returncode == 0 and not result.stderr, (result.returncode, result.stderr)
    items = [json.loads(line) for line in result.stdout.splitlines()]
    assert all(item["jsonrpc"] == "2.0" for item in items)
    return items


def report(item):
    result = item["result"]
    data = result["structuredContent"]
    text, = result["content"]
    assert text["type"] == "text" and json.loads(text["text"]) == data
    assert result["isError"] is (not data["ok"])
    return data


def parity(args, direct):
    proof = {"function": "midpoint"} if direct else {}
    messages = [
        request("initialize", 0), {"jsonrpc": "2.0", "method": "notifications/initialized"},
        request("ping", 1234567890123456789012345), request("tools/list", "🌒"),
        call("check", 3, file=FILE), call("index", 4, file=FILE),
        call("prove", -1, file=FILE, **proof), call("check", 5, file="bad.c100"),
        b'{"id":"escape","jsonrpc":"2.0","metho\\u0064":"p\\u0069ng"}',
    ]
    items = query(args, messages)
    assert [i["id"] for i in items] == [0, 1234567890123456789012345, "🌒", 3, 4, -1, 5, "escape"]
    assert items[0]["result"]["protocolVersion"] == "2025-06-18"
    assert items[1]["result"] == items[-1]["result"] == {}
    tools = items[2]["result"]["tools"]
    assert [t["name"] for t in tools] == ["c100_" + n for n in NAMES]
    assert all(t["annotations"]["readOnlyHint"] for t in tools)
    if direct:
        for tool, key in zip(tools, (["file"], ["file", "function"], ["file"], ["query"], ["id"], ["id"], [])):
            schema = tool["inputSchema"]
            assert schema["required"] == key and not schema["additionalProperties"]
            assert schema["properties"] == {k: {"type": "string"} for k in key}
    check, index, proved, invalid = map(report, items[3:7])
    assert check["ok"] and index["module"] == "demo" and proved["ok"]
    assert invalid["diagnostics"][0]["code"] == "E0301"
    declarations = [(sym["name"], sym["start"], sym["end"]) for sym in index["symbols"]
                    if sym["kind"] == "function" and sym.get("declaration", True)]
    assert declarations == [("midpoint", 14, 141), ("main", 143, 207)], declarations
    if direct:
        assert proved["certificate"] == "checked" and proved["function"] == "midpoint"
        assert proved["rule"] == "ordered-quotient-v1" and not proved["whole_program"]
        assert not proved["native_code"] and proved["scope"] == "typed-ast"
    return declarations


def reports(args):
    items = query(args, [
        call("index", 1, file="bad.c100"),
        call("prove", 2, file=FILE, function="main"),
        call("prove", 3, file=FILE, function="missing"),
        call("index", 4, file="empty.c100"),
        call("search", 5, query="CERTIFICATE"),
        call("describe", 6, id="c100_check"),
        call("examples", 7, id="c100_prove"),
        call("describe", 8, id="std.json"),
        request("tools/call", 9, name="c100_capabilities"),
        call("check", 10, file="nul.c100"),
        call("index", 11, file="compiler.c100"),
        call("check", 12, file="imports.c100"),
        call("check", 13, file=FILE),
    ])
    data = list(map(report, items))
    assert data[0]["diagnostics"][0]["code"] == "E0301" and "symbols" not in data[0]
    assert all(r["diagnostics"][0]["code"] == "E0700" for r in data[1:3])
    assert data[3]["symbols"] == [] and data[3]["module"] == "empty"
    assert data[4]["matches"] == ["c100_prove"]
    assert data[5]["tool"]["name"] == "c100_check"
    assert data[6]["examples"][0]["arguments"]["function"] == "midpoint"
    assert not data[7]["ok"]
    assert data[8]["tools"] == ["c100_" + n for n in NAMES]
    assert not data[9]["ok"]
    assert data[10]["module"] == "seed" and len(data[10]["symbols"]) > 500
    assert data[11]["ok"] and data[12]["ok"]


def denied(args, outside):
    names = ("../outside.c100", str(outside), "out.c100", "link/outside.c100",
             "local.c100\0suffix", "fifo.c100", "missing.c100", "folder.c100",
             "big.c100", "local.txt", "src/../bad.c100", "./bad.c100", " ", 1)
    messages = [call("check", i, file=name) for i, name in enumerate(names)]
    messages.extend([
        call("build", 101, file=FILE), call("check", 102, file=FILE, root="/"),
        call("prove", 103, file=FILE), call("prove", 104, file=FILE, function="--check"),
        call("prove", 105, file=FILE, function="bad\0suffix"),
        call("prove", 106, file=FILE, function="a" * 128),
        call("search", 107, query="x" * 4097), call("search", 108, query=" "),
        call("describe", 109, query="name"), call("capabilities", 110, target="x"),
        call("index", 111), request("tools/call", 112, name="c100_search", arguments=[]),
        b'{"jsonrpc":"2.0","id":113,"method":"tools/call","params":{"name":"c100_check",'
        b'"arguments":{"file":"bad.c100","f\\u0069le":"bad.c100"}}}',
    ])
    replies = query(args, messages)
    assert len(replies) == len(messages) and all(i["error"]["code"] == -32602 for i in replies)
    bad = [b"{", b"\xff", b"[]", request("ping", False), request("ping", 2.0),
           b'{"id":1,"jsonrpc":"2.0","method":"ping","method":"tools/list"}',
           b" " * 65537, request("other", 123), request("ping", "recovered")]
    items = query(args, bad)
    assert [i["error"]["code"] for i in items[:-1]] == [
        -32700, -32700, -32600, -32600, -32600, -32600, -32600, -32601]
    assert items[-1]["id"] == "recovered" and items[-1]["result"] == {}


def pinning(exe, stream, folder, trace):
    checker = folder / "trusted checker"
    shutil.copyfile(stream, checker)
    checker.chmod(0o700)
    project = folder / "pinned project"
    project.mkdir()
    shutil.copyfile(MIDPOINT, project / "test.c100")
    args = [exe, "--mcp", checker, project]
    if trace:
        log = folder / "syscalls"
        args = [shutil.which("strace"), "-qq", "-f", "-s", "256", "-o", log, "-e",
                "trace=execve,execveat,open,openat,openat2,close_range,alarm", *args]
    with subprocess.Popen(args, env=ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            proc.stdin.write(encode(request("ping", "ready")) + b"\n")
            proc.stdin.flush()
            assert json.loads(proc.stdout.readline())["id"] == "ready"
            checker.unlink()
            checker.write_text("replacement")
            project.rename(folder / "old")
            project.mkdir()
            (project / "test.c100").write_text("invalid replacement")
            requests = [call("check", 1, file="test.c100"), call("index", 2, file="test.c100"),
                        call("prove", 3, file="test.c100", function="midpoint")]
            output, _ = proc.communicate(b"\n".join(map(encode, requests)), timeout=30)
            assert proc.returncode == 0
            rows = [report(json.loads(line)) for line in output.splitlines()]
            assert len(rows) == 3 and all(row["ok"] for row in rows)
        finally:
            if proc.poll() is None:
                proc.kill()
    if trace:
        calls = log.read_text()
        assert calls.count("execve(") == 1 and calls.count("execveat(") == 4, calls
        assert calls.count("openat2(") == 3 and calls.count("open(") == 2
        assert calls.count("alarm(20)") == 4 and calls.count("close_range(") == 4
        for op in ("--editor-check", "--editor-symbols",
                   '--editor-certify", "midpoint', '--editor-replay", "midpoint'):
            assert calls.count(f'["c100-ir", "{op}"]') == 1, calls


def projects(exe, stream, folder, trace):
    root = folder / "imports"
    root.mkdir()
    plain = [exe, "--mcp", stream, root]
    project = [*plain, ROOT]
    entry = root / "app.c100"
    extra = root / "extra.c100"

    def interval(name, expr):
        return (f"#pure u32 {name}(u32 x,u32 y)#requires(x<=y)"
                f"#ensures(x<=result&&result<=y){{return {expr};}}")

    extra.write_text("module extra; import std.math; pub " +
                     interval("lower", "math.midpoint(x,math.midpoint(x,y))"))
    text = ("module app; /*🌙*/ import extra; import std.math;" +
            interval("range", "math.midpoint(extra.lower(x,y),y)"))
    entry.write_text(text)
    check = call("check", 1, file=entry.name)
    index = call("index", 2, file=entry.name)
    prove = call("prove", 3, file=entry.name, function="range")
    # The project directory cannot grant itself standard library authority.
    assert not report(query(plain, [check])[0])["ok"]
    cmd = project
    if trace:
        log = folder / "imports.log"
        cmd = [shutil.which("strace"), "-qq", "-f", "-s", "256", "-o", log, "-e",
               "trace=execve,execveat,openat2,dup2", *cmd]
    checked, symbols, proof = map(report, query(cmd, [check, index, prove]))
    assert checked["ok"] and symbols["ok"] and proof["ok"]
    assert [s["name"] for s in symbols["symbols"]] == ["range"]
    assert [d["module"] for d in proof["dependencies"]] == ["std.math", "extra"]
    assert proof["rule"] == "ordered-calls-v1" and proof["certificate"] == "checked"
    if trace:
        actions = log.read_text()
        assert actions.count("execveat(") == 4
        assert 'openat2(3, "extra.c100"' in actions and 'openat2(4, "std/math.c100"' in actions
        for line in actions.splitlines():
            if "openat2(" in line:
                assert "RESOLVE_BENEATH" in line and "RESOLVE_NO_XDEV" in line
                assert "RESOLVE_NO_SYMLINKS" in line
    # Imported failures point to the direct import, even through another file.
    extra.write_text("module extra; import nested;")
    nested = root / "nested.c100"
    nested.write_text("module nested; i32 f(){return missing;}")
    start = text.encode().index(b"import extra;")
    expected = {"code": "E0301", "start": start, "end": start + len("import extra;"), "dependency": True}
    for item in query(project, [check, index, prove]):
        assert report(item)["diagnostics"] == [expected], item

    entry.write_text("module app; import extra;")
    extra.write_text("module extra; import app;")
    assert report(query(plain, [check])[0])["diagnostics"][0]["code"] == "E0303"
    extra.write_text("module wrong;")
    assert not report(query(plain, [check])[0])["ok"]
    extra.write_text("module extra;" + " " * 2097152)
    assert not report(query(plain, [check])[0])["ok"]
    (folder / "outside.c100").write_text("module extra;")
    extra.unlink()
    extra.symlink_to(folder / "outside.c100")
    assert not report(query(plain, [check])[0])["ok"]
    extra.unlink()
    os.mkfifo(extra)
    assert not report(query(plain, [check])[0])["ok"]
    entry.write_text("module app; import std.math;")
    (root / "std").mkdir()
    (root / "std/math.c100").write_text("module std.math;")
    assert not report(query(plain, [check])[0])["ok"]
    assert report(query(project, [check])[0])["diagnostics"][0]["code"] == "E0302"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stream", type=Path, required=True)
    parser.add_argument("--zero", type=Path)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    stream = args.stream.resolve()
    module = command([stream, "--compiler"], SOURCE.read_bytes())
    tools = tool_env()
    with tempfile.TemporaryDirectory(prefix="C100 MCP $ ") as name:
        folder = Path(name)
        root = folder / "project"
        (root / "src").mkdir(parents=True)
        shutil.copyfile(MIDPOINT, root / FILE)
        shutil.copyfile(ROOT / "compiler/seed.c100", root / "compiler.c100")
        (root / "bad.c100").write_text("module bad; i32 main(){return missing;}")
        (root / "empty.c100").write_text("module empty;")
        (root / "imports.c100").write_text("module app; import empty; i32 main(){return 0;}")
        (root / "nul.c100").write_bytes(MIDPOINT.read_bytes() + b"\0bad")
        (root / "big.c100").write_bytes(b" " * 2000001)
        (root / "folder.c100").mkdir()
        os.mkfifo(root / "fifo.c100")
        outside = folder / "outside.c100"
        shutil.copyfile(MIDPOINT, outside)
        (root / "out.c100").symlink_to(outside)
        (root / "link").symlink_to(folder)
        reference = None
        if args.zero:
            command([args.zero, "check", SOURCE, "--json"])
            reference = parity([args.zero.resolve(), "mcp", root], False)
        for level in (0, 2):
            _, exe = compile_module(folder, "mcp", module, level, tools)
            launch = [exe, "--mcp", stream, root]
            actual = parity(launch, True)
            if reference:
                assert actual == reference
            reports(launch)
            denied(launch, outside)
            for invalid in ([stream, outside], [outside, root], [stream, root / "link"], [stream]):
                proc = subprocess.run([exe, "--mcp", *invalid], stdin=subprocess.DEVNULL,
                                      capture_output=True, timeout=5)
                assert proc.returncode == 2, (invalid, proc)
            sub = folder / str(level)
            sub.mkdir()
            pinning(exe, stream, sub, args.trace)
            projects(exe, stream, sub, args.trace)
    print("Standalone MCP passed seven tools, proof replay, checked index and confinement at O0 and O2")


if __name__ == "__main__":
    main()
