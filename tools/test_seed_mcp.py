"""Read-only standalone MCP parity and authority tests."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile

from test_seed_stream import ROOT, command, compile_module, tool_env

SOURCE = ROOT / "tools/editor.c100"
MIDPOINT = ROOT / "examples/midpoint.c100"
FILE = 'src/café 🌕 "thing".c100'
NAMES = ["check", "prove", "index", "search", "describe", "examples", "capabilities"]
DIRECT_NAMES = [*NAMES, "certificate_coverage"]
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
    messages = [
        request("initialize", 0), {"jsonrpc": "2.0", "method": "notifications/initialized"},
        request("ping", 1234567890123456789012345), request("tools/list", "🌒"),
        call("check", 3, file=FILE), call("index", 4, file=FILE),
        call("prove", -1, file=FILE), call("check", 5, file="bad.c100"),
        b'{"id":"escape","jsonrpc":"2.0","metho\\u0064":"p\\u0069ng"}',
    ]
    items = query(args, messages)
    assert [i["id"] for i in items] == [0, 1234567890123456789012345, "🌒", 3, 4, -1, 5, "escape"]
    assert items[0]["result"]["protocolVersion"] == "2025-06-18"
    compiler = args[2] if direct else args[0]
    expected_version = command([compiler, "--version"]).decode().split()[1]
    assert items[0]["result"]["serverInfo"]["version"] == expected_version
    assert items[1]["result"] == items[-1]["result"] == {}
    tools = items[2]["result"]["tools"]
    assert [t["name"] for t in tools] == ["c100_" + n for n in (DIRECT_NAMES if direct else NAMES)]
    assert all(t["annotations"]["readOnlyHint"] for t in tools)
    if direct:
        for tool, key in zip(tools, (["file"], ["file"], ["file"], ["query"], ["id"], ["id"], [], ["file"])):
            schema = tool["inputSchema"]
            assert schema["required"] == key and not schema["additionalProperties"]
            props = {k: {"type": "string"} for k in key}
            if tool["name"] == "c100_prove":
                props["function"] = {"type": "string"}
                props["strict"] = {"type": "boolean"}
                assert schema["not"] == {"required": ["strict", "function"]}
            if tool["name"] == "c100_index":
                props["scope"] = {"type": "string", "enum": ["functions", "bindings"]}
            assert schema["properties"] == props
    check, index, proved, invalid = map(report, items[3:7])
    assert check["ok"] and index["module"] == "demo" and proved["ok"]
    assert invalid["diagnostics"][0]["code"] == "E0301"
    declarations = [(sym["name"], sym["start"], sym["end"]) for sym in index["symbols"]
                    if sym["kind"] == "function" and sym.get("declaration", True)]
    assert declarations == [("midpoint", 14, 141), ("main", 143, 207)], declarations
    goals = [(g["kind"], g["status"], g["function"]) for g in proved["obligations"]]
    assert len(goals) == proved["proved"] == 9 and proved["refuted"] == proved["unknown"] == 0
    assert proved["inventory"]["replay"]["checked"] == 0
    if direct:
        proved, summary = map(report, query(args, [call("prove", "proof", file=FILE, function="midpoint"),
                                                   call("certificate_coverage", -2, file=FILE)]))
        assert summary["summary"]["checked"] == 1 and summary["summary"]["unsupported"] == 1
        assert not summary["whole_program"] and not summary["native_code"]
        assert proved["certificate"] == "checked" and proved["function"] == "midpoint"
        assert proved["rule"] == "ordered-quotient-v1" and not proved["whole_program"]
        assert not proved["native_code"] and proved["scope"] == "typed-ast"
    # Both the installed and hosted MCP must accept the 257-cell
    # regression, including when the source has no main function.
    ok = report(query(args, [call("check", "array", file="array.c100")])[0])
    assert ok["ok"] and not ok["diagnostics"]
    # The installed editor and MCP share the E0400 rule table.
    rejected = report(query(args, [call("check", "call", file="call.c100")])[0])
    bad_call, = rejected["diagnostics"]
    assert bad_call["code"] == "E0400" and bad_call["message"] == "Expected a callable value", bad_call
    issue, = invalid["diagnostics"]
    assert issue["file"] == ("bad.c100" if direct else str(args[2] / "bad.c100"))
    return declarations, goals, {**issue, "file": "bad.c100"}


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
    assert data[4]["matches"] == ["c100_prove", "c100_certificate_coverage"]
    assert data[5]["tool"]["name"] == "c100_check"
    assert data[6]["examples"][0]["arguments"]["function"] == "midpoint"
    assert not data[7]["ok"]
    assert data[8]["tools"] == ["c100_" + n for n in DIRECT_NAMES]
    assert not data[9]["ok"]
    assert data[10]["module"] == "seed" and len(data[10]["symbols"]) > 500
    assert data[11]["ok"] and data[12]["ok"]


def check_sites(actual, reference):
    # Function bodies and specializations can be checked in a different
    # order. Retain multiplicity, including repeated calls in instances.
    def sorted_rows(rows):
        return sorted(json.dumps(row, sort_keys=True) for row in rows)

    assert sorted_rows(actual["calls"]) == sorted_rows(reference["calls"])
    assert sorted_rows(actual["taskEvents"]) == sorted_rows(reference["taskEvents"])
    assert sorted_rows(actual["parallelMaps"]) == sorted_rows(reference["parallelMaps"])


def dispatch_sites(args, root, zero):
    source = """module dispatch;
type Op = fn(i32)->i32;
type Worker = async fn(i32)->i32;
i32 inc(i32 x){return x+1;}
Op select(){return inc;}
i32 apply(Op f,i32 x){return f(x);}
i32 step<T>(T x){return inc(1);}
i32 main(){
    i32 i=0;
    auto a=fn[i](i32 x)->i32{return inc(x+i);};
    auto values=[inc];
    return values[0](3) + apply(inc,step::<i32>(a(1))) + step::<u8>(1) + select /* 🌕 " */ ()(2);
}
async i32 run(i32 x){u64 n=now_ticks();await yield_now();return x;}
async i32 invoke(Worker f){
    auto a=(f(1));
    i32 n=(await a);
    auto t=run(n);
    scope {
        auto x=spawn t;
        request_cancel(x);
        return await x;
    }
}
"""
    (root / "dispatch.c100").write_text(source)
    files = ("dispatch.c100", "cancel.c100", "borrowed.c100")
    for path in files[1:]:
        shutil.copyfile(ROOT / "examples" / path, root / path)
    tables = list(map(report, query(args, [
        call("index", i, file=f, scope="bindings") for i, f in enumerate(files)])))
    table = tables[0]
    assert all(t["ok"] for t in tables), [t for t in tables if not t["ok"]]
    assert sorted(c["callerTypeArguments"] for c in table["calls"]
                  if c["caller"] == "dispatch.step") == [["i32"], ["u8"]]
    closure, = [c for c in table["calls"] if c["representation"] == "closure"]
    assert closure["dispatch"] == "direct" and closure["target"] is None
    slot, = [c for c in table["calls"] if c["callee"] == "values[0]"]
    assert slot["effectSummary"]["inferred"] == slot["effects"] == "unknown"
    captured = [r for r in table["symbols"] if r["kind"] == "capture"]
    assert len(captured) == 2 and all(r["name"] == "i" for r in captured)
    named = [r for r in table["symbols"] if r["name"] == "a" and r["declaration"]]
    assert len(named) == 2 and sum("callable" in r for r in named) == 1
    assert next(r["callable"]["captures"] for r in named if "callable" in r) == closure["captures"]
    events = {e["operation"]: e for e in table["taskEvents"]}
    assert events["await"]["pollEffects"] == "unknown"
    assert events["spawn"]["pollEffects"] == ["suspend", "clock"]
    assert events["spawn"]["creation"] == events["request_cancel"]["creation"] == events["join"]["creation"]
    assert "pollEffects" not in events["join"]
    if zero:
        reference = query([zero.resolve(), "mcp", root], [
            call("index", i, file=f) for i, f in enumerate(files)])
        for current, hosted in zip(tables, reference, strict=True):
            check_sites(current, report(hosted))


def parallel_sites(args, root, zero):
    """Checked maps stay distinct from task events, including generic bodies."""
    batch = (ROOT / "examples/parallel/batch.c100").read_text()
    whole = batch.replace("view(input, 0, 5), view_mut(output, 0, 5), add_five, 3",
                          "input, output, add_five").replace("parallel_map(", "/*🌙*/(parallel_map)(")
    attempts = (ROOT / "examples/parallel/try_map.c100").read_text()
    generic = """module jobs;
#pure #terminates u32 identity(u32 x){return x;}
void apply<T>(T x){u32[1] v=[1]; u32[1] out=[0]; parallel_map(v,out,identity);}
i32 main(){apply::<u32>(2); apply::<i32>(2); return 0;}"""
    shadow = "module s;i32 parallel_map(i32 x){return x;}i32 f(){return parallel_map(1);}"
    dynamic = batch.replace("i32 main()", "usize width(){return 2;} i32 main()").replace(
        "add_five, 3", "add_five, width()")
    returned = "module fixed;#pure #terminates u32 widen(u8 x){return cast<u32>(x);}" \
               "void apply(u8[5] input){auto output=parallel_map(input,widen);}"
    from test_seed_parallel_map import INDEXED, INDEXED_CALL, IN_PLACE, IN_PLACE_CALL, PAIR, PAIR_CALL, PAIR_DISTINCT
    indexed_template = generic.replace("parallel_map(v,out,identity);", "parallel for (i in v) { out[i]=identity(v[i]); }")
    sources = [whole, attempts, generic, shadow, dynamic, returned,
               INDEXED, indexed_template, IN_PLACE, PAIR, PAIR_DISTINCT, whole.replace("input, output,", "input, input,")]
    files = [f"job{i}.c100" for i in range(len(sources))]
    for file, source in zip(files, sources, strict=True):
        (root / file).write_text(source)
    tables = list(map(report, query(args, [
        call("index", i, file=f, scope="bindings") for i, f in enumerate(files)])))
    assert all(t["ok"] and not t["taskEvents"] for t in tables[:-1])
    assert not tables[-1]["ok"] and "parallelMaps" not in tables[-1]
    row, = tables[0]["parallelMaps"]
    assert whole.encode()[row["start"]:row["end"]] == b"parallel_map)(input, output, add_five)"
    assert row["worker"] == "batch.add_five" and row["workerTypeArguments"] == []
    assert row["input"] == row["output"] == "u32[5]" and row["defaultWorkers"] == 1
    assert row["result"] == "void" and row["operation"] == "parallel_map"
    assert row["operationEffects"] == ["alloc", "external", "block", "spawn"]
    assert len(tables[1]["parallelMaps"]) == 2
    for site in tables[1]["parallelMaps"]:
        assert site["operation"] == "parallel_try_map" and site["defaultWorkers"] is None
        assert site["result"] == "Result<usize,usize>" and site["worker"] == "try_map.normalize"
        assert (site["input"], site["output"]) == ("slice<i32>", "slice_mut<i32>")
    assert sorted(s["callerTypeArguments"] for s in tables[2]["parallelMaps"]) == [["i32"], ["u32"]]
    assert not tables[3]["parallelMaps"] and tables[3]["calls"][0]["target"] == "s.parallel_map"
    assert tables[4]["parallelMaps"][0]["defaultWorkers"] is None
    assert tables[4]["calls"][0]["target"] == "batch.width"
    fresh, = tables[5]["parallelMaps"]
    assert fresh["input"] == "u8[5]" and fresh["result"] == fresh["output"] == "u32[5]", fresh
    assert fresh["operation"] == "parallel_map" and fresh["defaultWorkers"] == 1
    assert fresh["worker"] == "fixed.widen" and fresh["operationEffects"] == row["operationEffects"]
    site, = tables[6]["parallelMaps"]
    assert INDEXED[site["start"]:site["end"]] == INDEXED_CALL
    assert site["operation"] == "parallel_map" and site["worker"] == "batch.add_five"
    assert site["operationEffects"] == row["operationEffects"] and site["defaultWorkers"] is None
    assert sorted(s["callerTypeArguments"] for s in tables[7]["parallelMaps"]) == [["i32"], ["u32"]]
    inplace, = tables[8]["parallelMaps"]
    assert IN_PLACE[inplace["start"]:inplace["end"]] == IN_PLACE_CALL
    assert inplace["input"] == inplace["output"] == "u32[5]" and inplace["worker"] == "batch.add_five"
    pair, = tables[9]["parallelMaps"]
    assert PAIR[pair["start"]:pair["end"]] == PAIR_CALL
    assert pair["operation"] == "parallel_map" and pair["worker"] == "pair.job"
    assert pair["input"] == pair["output"] == "i32[2]" and pair["defaultWorkers"] == 2
    assert "secondWorker" not in pair
    mixed, = tables[10]["parallelMaps"]
    assert mixed["worker"] == "pair.job" and mixed["secondWorker"] == "pair.other"
    assert mixed["secondWorkerTypeArguments"] == [] and mixed["defaultWorkers"] == 2
    if zero:
        reference = query([zero.resolve(), "mcp", root], [
            call("index", i, file=f) for i, f in enumerate(files[:-1])])
        for current, hosted in zip(tables[:-1], reference, strict=True):
            check_sites(current, report(hosted))


def specialized_bindings(args, root, zero):
    # Instance tokens follow imported sources in memory. Their original
    # source ranges must still refer to the root file.
    (root / "support.c100").write_text("module support; pub T take<T>(T value){return value;}")
    source = """module nested; import support;
        T forward<T>(T arg){auto here=support.take::<T>(arg);return here;}
        T wrap<T>(T x){return forward::<T>(x);}
        i32 main(){u8 y=wrap::<u8>(1);return wrap::<i32>(42);}
    """
    path = "nested.c100"
    (root / path).write_text(source)
    actual, = query(args, [call("index", 1, file=path, scope="bindings")])
    records = report(actual)["symbols"]
    locals_ = [r for r in records if r["name"] == "here"]
    assert sorted(r["type"] for r in locals_) == ["i32", "i32", "u8", "u8"]
    assert all(r["file"] == path for r in locals_)
    imported = [r for r in records if r["name"] == "take"]
    assert all(r["file"] == "support.c100" and not r["declaration"] for r in imported)
    assert sorted(r["typeArguments"] for r in imported) == [["i32"], ["u8"]]
    if zero:
        hosted, = query([zero.resolve(), "mcp", root], [call("index", 1, file=path)])
        compare_symbols(records, report(hosted)["symbols"], root)


def compare_symbols(records, hosted, root):
    expected = [dict(r, file=str(Path(r["file"]).relative_to(root))) for r in hosted]
    actual = [r for r in records if r["kind"] != "template"]
    def canonical(rows):
        return sorted(json.dumps(r, sort_keys=True) for r in rows)
    assert canonical(actual) == canonical(expected), (actual, expected)


def bindings(args, root, zero):
    """Compare original names and definitions against an independent frontend."""
    def index(file=FILE, **kw):
        return call("index", 'query "🌒"', file=file, scope="bindings", **kw)

    for name in ("async.c100", "generics.c100"):
        shutil.copyfile(ROOT / "examples" / name, root / name)
    paths = (FILE, "async.c100", "generics.c100")
    compact, legacy = map(report, query(args, [call("index", 1, file=FILE, scope="functions"),
                                              call("index", 2, file=FILE)]))
    assert compact == legacy and compact["scope"] == "functions"
    tables = list(map(report, query(args, [index(f) for f in paths])))
    for file, table in zip(paths, tables):
        assert table["scope"] == "bindings" and table["ok"]
        text = (root/file).read_bytes()
        for row in table["symbols"]:
            assert row["file"] == file
            for first, last in (("start", "end"), ("definition", "definitionEnd")):
                assert 0 <= row[first] < row[last] <= len(text)
                assert row["name"] in text[row[first]:row[last]].decode()
    assert len(tables[0]["symbols"]) == 12
    handles = {s["name"]: s["type"] for s in tables[1]["symbols"] if s.get("linear")}
    assert handles == {"left": "Join<u32>", "right": "Join<u32>"}
    calls = [r for r in tables[2]["symbols"] if r["kind"] == "function" and not r["declaration"]]
    assert [r["typeArguments"] for r in calls if r["name"] == "identity"] == [["u8"], ["u8"], ["u64"]]
    assert all(r["effects"] is None for r in tables[2]["symbols"] if r["kind"] == "template")
    if zero:
        reference = query([zero.resolve(), "mcp", root], [
            call("index", i, file=f) for i, f in enumerate(paths)])
        for i, reply in enumerate(reference):
            hosted = report(reply)
            for field in ("revision", "executor", "target", "runtimeABI", "templates"):
                assert tables[i][field] == hosted[field], (paths[i], field)
            check_sites(tables[i], hosted)
            compare_symbols(tables[i]["symbols"], hosted["symbols"], root)
    specialized_bindings(args, root, zero)

    signature = 'pub T take<T>(T x) /* 🌙 } ,"file":null, \\ */\r\n'
    library = "module imports;\r\n" + signature + "{return x;}"
    (root/"imports.c100").write_text(library)
    text = ("module links; /* 🌙 */ import imports; type Num=i32; struct Box{Num a;}; "
            "enum State{First,Last}; const i32 answer=42; "
            "i32 one(i32 n){auto b=Box{a:n}; return b.a;} "
            "i32 two(i32 n){auto b=imports.take::<Num>(n);return b;} "
            "i32 main(){return two(answer);}")
    (root/"links.c100").write_text(text)
    result = report(query(args, [index("links.c100")])[0])
    if zero:
        hosted, = query([zero.resolve(), "mcp", root], [call("index", 1, file="links.c100")])
        check_sites(result, report(hosted))
    rows = result["symbols"]
    assert {r["kind"] for r in rows} == {
        "alias", "struct", "field", "enum", "member", "constant", "function", "parameter", "local"}
    for row in rows:
        start, end = row["definition"], row["definitionEnd"]
        source = library if row["name"] == "take" else text
        assert row["file"] == ("imports.c100" if row["name"] == "take" else "links.c100")
        assert row["name"] in source.encode()[start:end].decode()
    imported, = [r for r in rows if r["name"] == "take"]
    assert imported["id"] == "imports.take" and imported["signature"] == signature
    assert imported["typeArguments"] == ["i32"] and not imported["declaration"]
    assert text.encode()[imported["start"]:imported["end"]] == b"imports.take"
    locals_ = [(r["type"], r["definition"]) for r in rows if r["name"] == "b"]
    first = ("links.Box", text.encode().index(b"auto b="))
    second = ("i32", text.encode().index(b"auto b=imports"))
    assert locals_ == [first, first, second, second], locals_
    (root/"imports.c100").write_text("module app; import empty; i32 main(){return 0;}")
    # The expanded report may be too large even though compact indexing
    # and the program itself are valid. Never expose a truncated table.
    (root/"long.c100").write_text("module huge; i32 f() /*"+"x"*400000+"*/ {return 0;}")
    bad, too_large, restored = query(args, [index("bad.c100"), index("long.c100"), index()])
    failed = report(bad)
    assert not failed["ok"] and "symbols" not in failed and failed["diagnostics"][0]["code"] == "E0301"
    assert {"api", "calls", "taskEvents"}.isdisjoint(failed)
    assert too_large["error"]["code"] == -32603 and "result" not in too_large
    assert report(restored) == tables[0]


def denied(args, outside):
    names = ("../outside.c100", str(outside), "out.c100", "link/outside.c100",
             "local.c100\0suffix", "fifo.c100", "missing.c100", "folder.c100",
             "big.c100", "local.txt", "src/../bad.c100", "./bad.c100", " ", 1)
    messages = [call(tool, i, file=name) for i, name in enumerate(names)
                for tool in ("check", "prove", "certificate_coverage")]
    messages.extend(call("index", i, file=name, scope="bindings") for i, name in enumerate(names))
    messages.extend(call("prove", i, file=name, strict=True) for i, name in enumerate(names))
    messages.extend(call("prove", 126, file=FILE, strict=value)
                    for value in (None, "true", "false", 0, 1, [], {}))
    messages.extend(call(tool, 127, file=FILE, strict=True)
                    for tool in ("check", "index", "certificate_coverage"))
    messages.extend([
        call("prove", 128, strict=True),
        call("prove", 129, file=FILE, function="midpoint", strict=False),
        call("prove", 130, strict=True, function="midpoint", file=FILE),
        call("prove", 131, file=FILE, strict=True, locked="bad"),
        b'{"id":132,"jsonrpc":"2.0","method":"tools/call","params":{"name":"c100_prove",'
        b'"arguments":{"file":"bad.c100","strict":false,"str\\u0069ct":true}}}',
    ])
    messages.extend([
        call("index", 118, file=FILE, scope="all"),
        call("index", 119, file=FILE, scope="bindings", function="midpoint"),
        call("check", 120, file=FILE, scope="bindings"),
        call("index", 121, file=FILE, scope=1),
        b'{"id":122,"jsonrpc":"2.0","method":"tools/call","params":{"name":"c100_index",'
        b'"arguments":{"file":"bad.c100","scope":"functions","s\\u0063ope":"bindings"}}}',
        call("build", 101, file=FILE), call("check", 102, file=FILE, root="/"),
        call("prove", 103, function="midpoint"), call("prove", 104, file=FILE, function="--check"),
        call("prove", 105, file=FILE, function="bad\0suffix"),
        call("prove", 106, file=FILE, function="a" * 128),
        call("search", 123, query="std", scope="library"),
        call("capabilities", 124, scope="library"),
        call("capabilities", 125, scope="library", target="aarch64-linux-gnu"),
        call("search", 107, query="x" * 4097), call("search", 108, query=" "),
        call("describe", 109, query="name"), call("capabilities", 110, target="x"),
        call("certificate_coverage", 114, file=FILE, function="main"),
        call("prove", 115, file=FILE, locked="bad"), call("prove", 116, file=FILE, function=0),
        call("certificate_coverage", 117, file=FILE, target="--check"),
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
        # Read and revalidate each entry beneath the same pinned directory.
        assert calls.count("openat2(") == 6 and calls.count("open(") == 2, calls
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
    strict = call("prove", 7, file=entry.name, strict=True)
    assert all(not report(r)["ok"] for r in query(plain, [check, strict]))
    cmd = project
    if trace:
        log = folder / "imports.log"
        cmd = [shutil.which("strace"), "-qq", "-f", "-s", "256", "-o", log, "-e",
               "trace=execve,execveat,openat2,dup2", *cmd]
    inventory = call("prove", 4, file=entry.name)
    coverage = call("certificate_coverage", 5, file=entry.name)
    detail = call("index", 6, file=entry.name, scope="bindings")
    checked, symbols, proof, goals, counts, linked, audited = map(report, query(
        cmd, [check, index, prove, inventory, coverage, detail, strict]))
    assert audited["strict"] and audited["revision"] == goals["revision"]
    assert {s["file"] for s in linked["symbols"]} == {entry.name, "extra.c100", "std/math.c100"}
    assert goals["ok"] and {g["module"] for g in goals["obligations"]} >= {"app", "extra", "std.math"}
    assert counts["summary"]["total"] == counts["summary"]["checked"] == 1
    assert checked["ok"] and symbols["ok"] and proof["ok"]
    assert [s["name"] for s in symbols["symbols"]] == ["range"]
    assert [d["module"] for d in proof["dependencies"]] == ["std.math", "extra"]
    assert proof["rule"] == "ordered-calls-v1" and proof["certificate"] == "checked"
    if trace:
        actions = log.read_text()
        assert actions.count("execveat(") == 8
        for option in ("--editor-inventory", "--editor-inventory-strict", "--editor-coverage", "--editor-bindings"):
            assert f'["c100-ir", "--mcp-file", "{option}"]' in actions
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
    expected = {"code": "E0301", "start": start, "end": start + len("import extra;"), "dependency": True,
                "severity": "error", "file": entry.name, "message": "Unresolved name or module"}
    for item in query(project, [check, index, prove, inventory, coverage, detail, strict]):
        assert report(item)["diagnostics"] == [expected], item

    entry.write_text("module app; import extra;")
    extra.write_text("module extra; import app;")
    assert report(query(plain, [check])[0])["diagnostics"][0]["code"] == "E0303"
    extra.write_text("module wrong;")
    assert not report(query(plain, [check])[0])["ok"]
    caps = report(query(plain, [call("capabilities", 1)])[0])
    assert (caps["source_bytes"], caps["graph_bytes"]) == (4194304, 4194304)
    large = root / "full.c100"
    large.write_bytes(b"module full; i32 answer(){return 42;}".rjust(caps["source_bytes"]))
    assert report(query(plain, [call("check", 2, file=large.name)])[0])["ok"]
    full = "module extra;".rjust(caps["graph_bytes"] - entry.stat().st_size - 1)
    extra.write_text(full)
    assert report(query(plain, [check])[0])["ok"]
    extra.write_text(full + " ")
    assert not report(query(plain, [check])[0])["ok"]
    (folder / "outside.c100").write_text("module extra;")
    extra.unlink()
    extra.symlink_to(folder / "outside.c100")
    assert all(not report(reply)["ok"] for reply in query(plain, [check, inventory, coverage]))
    extra.unlink()
    os.mkfifo(extra)
    assert not report(query(plain, [check])[0])["ok"]
    entry.write_text("module app; import std.math;")
    (root / "std").mkdir()
    (root / "std/math.c100").write_text("module std.math;")
    assert not report(query(plain, [check])[0])["ok"]
    assert report(query(project, [check])[0])["diagnostics"][0]["code"] == "E0302"


def installed_diagnostics(driver, project):
    """Every analysis uses the same root rejection as check --json."""
    requests = []
    expected = []
    counts = (2**60-1, 513, 768, 1024, 1025, 1280, 1536, 2048, 2049, 4096, 4097, 8192, 8193, 16383, 16384, 16385, 32767, 32768, 32769, 65535, 65536, 65537)
    arrays = [f"void huge(u8[{count}] a){{}} i32 main(){{return 0;}}" for count in counts]
    for i, source in enumerate((
            *arrays,
            "enum E{view,view};i32 main(){return 1;}",
            "type F=fn(i32 p,u32 p)->i32;i32 main(){return 1;}",
            "async T id<T>(T x){return x;}i32 main(){return await id::<i32>(42);}",
            "async i32 f(){return spawn missing();}i32 main(){return 0;}",
            "async i32 f(){return await value();}i32 value(){return 42;}i32 main(){return 0;}",
            "async i32 f(){scope {auto h=spawn f();auto j=spawn h;return await j;}}i32 main(){return 0;}",
            "i32 main(){return await obj.foo::<i32>(5);}",
            "async i32 run(i32 f){return await f::<i32>(5);}i32 main(){return 0;}",
            "async i32 f(){scope{return spawn f();}}i32 main(){return 0;}",
            "async i32 f(){return f();}i32 main(){return 0;}",
            "async Option<i32> f(){return f();}i32 main(){return 0;}",
            "async Result<i32,bool> f(){scope{return spawn f();}}i32 main(){return 0;}",
            "async i32 f(){return f()+1;}i32 main(){return 0;}",
            "i32 main(){return view_mut::<i32>(1);}",
            "const i32 K=missing::<i32>(42);i32 main(){return 0;}",
            "async bool f(){return 7==f();}i32 main(){return 0;}",
            "async bool f(){scope{auto h=spawn f();return h==false;}}i32 main(){return 0;}",
            "struct Item{i32 x;};async Item f(){return f();}i32 main(){return 0;}",
            "struct Item{i32 x;};async bool f(Item x){return f(x)==x;}i32 main(){return 0;}",
            "async Result<i32,u64> f(){return Err(f()+1);}i32 main(){return 0;}",
            "i32 main(){u64 x=1+true;return 0;}",
            "void f(fn(i32)->async fn(i32)->i32 x){}i32 main(){return 0;}",
            "type A=fn(i32)->fn_ref(i32)->i32;i32 main(){return 0;}",
            "async i32 f(){return await read_byte()?;}i32 main(){return 0;}",
            "async i32 f(){return await 42;}i32 main(){return 0;}",
            "i32 main(){(free)();return 0;}",
            "i32 main(){auto p=((alloc))();return 0;}",
            "i32 main(){auto p=(alloc)(1,2);return 0;}",
            "i32 main(){return missing;}",
            "i32 main(){return "+"n"*4096+";}",
            "i32 main(){return "+"n"*4097+";}",
            "const i32 K=Err(1); i32 main(){return 0;}",
            "i32 main() #ensures(result[bad]>0){return 0;}",
            "type Num=i32; i32 main(){return Num;}",
            "i32 step(){return 1;} i32 main(){return step;}",
            "i32 main(){auto g=fn(fn_ref(i32)->i32 op)->void{};g(42);return 0;}",
            "enum Hue{Red}; type Shade=Hue; i32 main(){return Shade.Red;}",
            "enum Hue{Red}; i32 main(){return Hue.Blue;}",
            "i32 main(){return 1?;}",
            "i32 main(){return 1+;}",
            "i32 main(){return 1}",
            "i32 main(){i32[bad] a=[1];return 0;}",
            "i32 main(){return true;}",
            "isize f(){return false;} i32 main(){return 0;}",
            "f32 f(){return false;} i32 main(){return 0;}",
            "i32 main(){return 1.25;}",
            "void f(void x){} i32 main(){return 0;}",
            "i32 main(){return;}",
            "i32 main(){continue;}",
            "i32 main(){return Some(missing);}",
            "i32 main(){return 1+true;}",
            "i32 main(){return view(missing);}",
            "void f(){return f()!=f();} i32 main(){return 0;}",
            "i32 main(){return 1;missing();}",
            "void f(){return 1+2;} i32 main(){return 0;}",
            "void g(){} i32 main(){return g();}",
            "u8 f(){return 256;} i32 main(){return 0;}",
            "i32 f(){} i32 main(){return 0;}",
            "void f(){auto x=alloc(1);} i32 main(){return 0;}",
            "void f(){auto p=alloc(1);free(p);free(p);} i32 main(){return 0;}",
            "#pure void f(){free(alloc(1));} i32 main(){return 0;}",
            "#effects(bad) void f(){} i32 main(){return 0;}",
            "#effects(clock,clock) void f(){} i32 main(){return 0;}",
            "void f(){#prove(false);} i32 main(){return 0;}",
            "void f(bool b){#prove(b);} i32 main(){return 0;}",
            "void f(u32 n){#prove(n/0>0);} i32 main(){return 0;}",
            "#pure #terminates i32 f(i32 n){return f(n);} i32 main(){return 0;}",
            "void f(u32 n){while(n>0)#decreases(n){}} i32 main(){return 0;}")):
        src = project / f'diag 🌙 "{i}".c100'
        src.write_text("module demo; /* α */\r\n"+source)
        result = subprocess.run([driver, "check", src.name, "--json"], env=ENV, cwd=project,
                                capture_output=True, timeout=20)
        valid = i < len(counts) and counts[i] <= 65536
        assert result.returncode == int(not valid), result
        if valid:
            assert json.loads(result.stdout)["diagnostics"] == []
            issue = None
        else:
            issue, *secondary = json.loads(result.stdout)["diagnostics"]
            assert issue["file"] == src.name and issue["severity"] == "error"
            # MCP publishes the first source diagnostic. The CLI also
            # reports the failed termination summary for this cycle.
            if source.startswith("#pure #terminates i32 f(i32 n){return f(n);}"):
                assert issue["code"] == "E0700" and issue["message"] == "acyclic call graph unknown"
                assert secondary == [dict(issue, message="termination unknown")]
            else:
                assert not secondary, (source, secondary)
        if i < len(counts) and not valid:
            assert issue["code"] == "E0200" and issue["resource"] == "cells-per-array"
            assert issue["limit"] == 65536 and issue["requested"] == counts[i]
            assert issue["message"] == f"Exceeded cells per array (limit 65536, requested {counts[i]})"
            assert src.read_bytes()[issue["start"]:issue["end"]] == b"u8"
        for tool, kwargs in (("check", {}), ("index", {}), ("prove", {}),
                             ("index", {"scope": "bindings"}), ("certificate_coverage", {}),
                             ("prove", {"function": "main"})):
            requests.append(call(tool, len(requests), file=src.name, **kwargs))
            if valid and "function" in kwargs:
                # The accepted main has no proof contract.
                text = src.read_bytes()
                expected.append(dict(code="E0700", severity="error", file=src.name,
                                     start=text.index(b"i32 main"), end=len(text),
                                     message="Required proof not established"))
            else:
                expected.append(issue)
    replies = query([driver, "mcp", project], requests)
    assert len(replies) == len(requests)
    for i, (reply, issue) in enumerate(zip(replies, expected)):
        data = report(reply)
        assert reply["id"] == i and data["ok"] == (issue is None), reply
        assert data.get("diagnostics", []) == ([] if issue is None else [issue]), reply


def malformed_diagnostics(exe, stream, folder, level, tools):
    """An invalid worker response must not become a source diagnostic."""
    # Mirror the editor worker's stdout channel. The first byte chooses
    # the exit status, the rest is the simulated diagnostic payload.
    stub = b"""module fake;
i32 io_read(i32 i){return -1;} i32 io_write(i32 c){return 0;}
i32 io_finish(){return 0;}
i32 main(){
    i32 i=1;
    while(io_read(i)>=0){ i32 n=io_write(io_read(i)); i=i+1; }
    i32 flushed=io_finish();
    return io_read(0)-48;
}
"""
    _, fake = compile_module(folder, "diagnostics", command([stream, "--compiler"], stub), level, tools)
    # Reject incompatible worker profiles and duplicate strict keys.
    for data in (b'0{"ok":true,"strict":false}', b'0{"ok":true}', b'0{"ok":true,"strict":"true"}',
                 b'0{"ok":true,"strict":true,"strict":false}', b'1{"ok":false,"strict":true,"diagnostics":[0]}'):
        path = folder / "invalid-inventory.c100"
        path.write_bytes(data+b"\n")
        reply, = query([exe, "--mcp", fake, folder], [call("prove", 15, file=path.name, strict=True)])
        assert reply["error"]["code"] == -32603
    header = b"1E0200 at [0,1)\n"
    # A simulated older worker exercises the wire grammar independently
    # of the current 65536-cell limit. Keep its original valid/invalid bytes.
    note = b"Exceeded cells per array (limit 256, requested 257)\n"
    valid = header+note
    rule = b"1E0500 at [0,1)\n"
    wrong_type = b"1E0400 at [0,1)\nExpected i32, got bool\n"
    wrong_range = b"1E0401 at [0,1)\nLiteral is outside u8 range\n"
    requests = []
    for i, data in enumerate((valid, valid[1:], b"0"+valid[1:], valid[:-1], valid+b"extra\n",
                              valid.replace(b"257", b"0257"), valid.replace(b"256", b"01"),
                              valid.replace(b"257", b"18446744073709551616"),
                              valid.replace(b"257", b"-1"), valid.replace(b"cells", b'cells"'),
                              b"1E0301 at [0,1)\n"+note, b"1E5000 at [0,1)\n",
                              wrong_type.replace(b"bool", b'bool"'), wrong_type.replace(b"i32", b"i33"),
                              wrong_type.replace(b"E0400", b"E0401"), wrong_type[:-1], wrong_type+b"extra",
                              wrong_range.replace(b"u8", b"f32"), wrong_range.replace(b"u8", b"bool"),
                              wrong_range.replace(b"E0401", b"E0400"), wrong_range[:-1],
                              rule+b"R0\n", rule+b"R01\n", rule+b"R34\n", rule+b"R1\nextra",
                              rule+b"R1", rule+b"R-1\n", rule+b"R1\"\n", header+b"R1\n",
                              wrong_type.split(b"\n")[0]+b"\nR27\n", b"1E0701 at [0,1)\nR5\n",
                              b"1E0400 at [0,1)\nR32\n", b"1E0400 at [0,1)\nTi32 bool\n",
                              b"1E0400 at [0,1)\nR999\n", b"1E0400 at [0,1)\nR034\n",
                              b"1E0401 at [0,1)\nR2\n", b"1E0401 at [0,1)\nR01\n",
                              b"1E0400 at [0,1)\nTi32 cold task!\n",
                              b"1E0400 at [0,1)\nTi32 join hand\n",
                              b"1E0400 at [0,1)\nTjoin handle i32\n",
                              b"1E0400 at [0,1)\nTcold task i32\n",
                              b"1E0400 at [0,1)\nTi32 join  handle\n",
                              b"1E0400 at [0,1)\nTOption i32\n",
                              b"1E0400 at [0,1)\nTResult task\n",
                              b"1E0400 at [0,1)\nTarray cold task!\n",
                              b"1E0400 at [0,1)\nTOptionX join handle\n",
                              b"1E0400 at [0,1)\nTi32 Option\n",
                              b"1E0400 at [0,1)\nT!cold task! i32\n",
                              b"1E0400 at [0,1)\nT!i32 bool\n",
                              b"1E0400 at [0,1)\nT!join handle task\n",
                              b"1E0400 at [0,1)\nT!cold task %01\n",
                              b"1E0400 at [0,1)\nT%0 i32\n",
                              b"1E0400 at [0,1)\nT%00 cold task\n",
                              b"1E0400 at [0,1)\nT%0 join handle!\n",
                              b"1E0400 at [0,1)\nTi32 %0\n",
                              b"1E0400 at [0,1)\nTvoid %00\n", b"1E0400 at [0,1)\nTvoid %0!\n",
                              b"1E0400 at [0,1)\nTpointer bool\n", b"1E0400 at [0,1)\nTvoid slice\n",
                              b"1E0400 at [0,1)\nTi32 pointer!\n", b"1E0400 at [0,1)\nTi32 slicer\n",
                              b"1E0400 at [0,1)\nTvoid void\n", b"1E0400 at [0,1)\nTi32 void!\n",
                              b"1E0400 at [0,1)\nTi32 function!\n", b'1E0400 at [0,1)\nT" i32\n',
                              b"1E0400 at [0,1)\nTi32 @00\n", b"1E0400 at [0,1)\nV1\n",
                              b"1E0400 at [0,1)\nV2\n", b"1E0400 at [0,1)\nV0\n",
                              b"1E0301 at [0,1)\nV1\n", b"1E0301 at [0,1)\nM@0 1\n",
                              b"1E0302 at [0,1)\nN0 0\n", b"1E0301 at [0,1)\nN0 2\n",
                              b"1E0302 at [0,1)\nD0 2\n", b"1E0301 at [0,1)\nD0 1\n",
                              b"1E0302 at [0,1)\nD0 01\n", b"1E0302 at [0,1)\nD0 1\nextra",
                              b"1E0302 at [0,1)\nN01 1\n", b"1E0301 at [0,1)\nN0 01\n",
                              b"1E0302 at [0,1)\nN0 1\nextra", b"1E0302 at [0,1)\nN-1 1\n",
                              b"1E0302 at [0,1)\nN1234567899999 1\n", b"1E0302 at [0,1)\nN0 1",
                              b"1E0100 at [0,1)\nR24\n", b"1E0100 at [0,1)\nR-1\n",
                              b"1E0100 at [0,1)\nR1\nextra", b"1E0100 at [0,1)\nR01\n",
                              b"1E0301 at [0,0)\nR1\n", b"1E0301 at [0,1)\nR1\n",
                              b"1E0301 at [0,999)\n", header)):
        path = folder / f"case{i}.c100"
        path.write_bytes(data)
        requests.append(call("check", i, file=path.name))
    results = query([exe, "--mcp", fake, folder], requests)
    assert len(results) == len(requests)
    assert report(results[0])["diagnostics"][0]["requested"] == 257
    for reply in results[1:-1]:
        assert "result" not in reply and reply["error"]["code"] == -32603, reply
    issue, = report(results[-1])["diagnostics"]
    assert issue["message"] == "Unsupported construct or compiler limit" and "resource" not in issue

    # These type error reasons are valid only in the E0400 family.
    # Mixed workers are legal. The old same-worker reason 104 is retired.
    for reason, expected in enumerate(("Expected a local parallel input",
                                       "Expected independent parallel outputs", None), 102):
        path = folder / f"pair{reason}.c100"
        for code in ("E0400", "E0401"):
            path.write_bytes(f"1{code} at [0,1)\nR{reason}\n".encode())
            reply, = query([exe, "--mcp", fake, folder], [call("check", reason, file=path.name)])
            if code == "E0400" and expected is not None:
                item, = report(reply)["diagnostics"]
                assert (item["code"], item["message"]) == (code, expected), reply
            else:
                assert "result" not in reply and reply["error"]["code"] == -32603, reply

    # Exercise every accepted syntax ordinal separately from the parser,
    # including delimiters that rarely become the first source failure.
    labels = ["Expected expression", "Expected identifier", "Unclosed block", "Duplicate function flag",
              "Expected a private synchronous C import prototype", "Expected positive array length",
              "Expected '=>'", "Expected '->'"]
    labels.extend(f"Expected '{ch}'" for ch in "()*,:;<=>[]{}")
    requests = []
    for ordinal, label in enumerate(labels, 1):
        path = folder / f"syntax{ordinal}.c100"
        path.write_bytes(f"1E0100 at [0,1)\nR{ordinal}\n".encode())
        requests.append(call("check", ordinal, file=path.name))
    results = query([exe, "--mcp", fake, folder], requests)
    assert len(results) == len(labels) == 21
    for reply, label in zip(results, labels):
        issue, = report(reply)["diagnostics"]
        assert (issue["code"], issue["message"], issue["start"], issue["end"]) == ("E0100", label, 0, 1), reply


def installed_library(driver, project, locked):
    """Use the real installed launcher with a tiny complete checked catalogue."""
    home = driver.parent.parent
    name = "std.math.midpoint"
    rows = [("search", "OVERflow midPOINT"), ("describe", name),
            ("examples", name), ("examples", "std.math")]
    expected = [json.loads(command([driver, tool, key, "--json"])) for tool, key in rows]
    assert [m["id"] for m in expected[0]["matches"]] == [name]
    assert expected[2]["examples"][0]["id"] == "examples/quarter.c100"
    calls = [call(tool, i, **{"query" if tool == "search" else "id": key})
             for i, (tool, key) in enumerate(rows)]
    assert list(map(report, query(locked, calls))) == expected
    arm = "aarch64-linux-gnu"
    host_caps = json.loads(command([driver, "capabilities", "--json"]))
    arm_caps = json.loads(command([driver, "capabilities", "--target", arm, "--json"]))
    rejected = subprocess.run([driver, "capabilities", "--target", "wasm32", "--json"],
                              env=ENV, capture_output=True, timeout=60)
    assert rejected.returncode == 1 and not rejected.stderr
    unknown = json.loads(rejected.stdout)
    assert unknown["availability"] == "unavailable" and unknown["target"] == "wasm32"
    locked_caps = [call("capabilities", 8, scope="library", target=arm), call("capabilities", 9, scope="library")]
    assert list(map(report, query(locked, locked_caps))) == [arm_caps, host_caps]
    # Changing the installation after the first response cannot change this
    # session's library. Requests never become a new scan or a file lookup.
    example = home / "examples/quarter.c100"
    saved = example.read_bytes()
    with subprocess.Popen([driver, "mcp", project], env=ENV, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        def ask(msg):
            proc.stdin.write(encode(msg) + b"\n")
            proc.stdin.flush()
            reply = json.loads(proc.stdout.readline())
            if isinstance(msg, dict):
                assert reply["id"] == msg["id"]
            return reply
        try:
            listing = ask(request("tools/list", 0))["result"]["tools"]
            for tool in listing[3:7]:
                props = tool["inputSchema"]["properties"]
                assert props["target"]["type"] == "string"
                assert props["scope"] == {"type": "string", "enum": ["server", "library"]}
            example.write_text("invalid replacement")
            serving = report(ask(call("capabilities", 1)))
            assert serving["scope"] == "server" and report(ask(call("capabilities", 2, scope="server"))) == serving
            assert report(ask(call("capabilities", 3, scope="library"))) == host_caps
            assert report(ask(call("capabilities", 4, target=arm, scope="library"))) == arm_caps
            # Automatic dispatch must return to the host after selecting another profile.
            assert report(ask(calls[1])) == expected[1]
            assert report(ask(call("capabilities", 5, scope="library", target="wasm32"))) == unknown
            assert report(ask(call("search", 9, query="CERTIFICATE")))["matches"] == [
                "c100_prove", "c100_certificate_coverage"]
            assert report(ask(call("search", 10, scope="server", query="midpoint")))["matches"] == []
            assert report(ask(call("search", 11, scope="library", query="std")))["matches"]
            assert report(ask(call("describe", 12, id="c100_check")))["tool"]["name"] == "c100_check"
            for i, msg in enumerate(calls):
                assert report(ask(msg)) == expected[i]
                assert report(ask(call("index", "🌒", file="main.c100")))["ok"]
            for msg in [call("describe", 13, id=name, target="x86_64-pc-linux-gnu"),
                        call("examples", 14, id=name, file="../outside.c100"),
                        call("search", 15, query="std", scope="project"),
                        call("search", 16, query="std", scope=0),
                        call("search", 17, query="std", root=str(home)),
                        call("examples", 18, id=name+"\0"),
                        call("capabilities", 19, scope="server", target=arm),
                        call("capabilities", 22, target=arm),
                        call("capabilities", 23, scope="library", target=" "),
                        call("capabilities", 24, scope="library", target="x"*4097),
                        call("capabilities", 25, scope="library", target=1),
                        call("capabilities", 26, scope="library", target="wasm\0"),
                        call("capabilities", 27, scope="library", id=name),
                        b'{"jsonrpc":"2.0","method":"tools/call","id":28,"params":{"name":"c100_capabilities",'
                        b'"arguments":{"target":"A","scope":"library","t\\u0061rget":"B"}}}',
                        b'{"jsonrpc":"2.0","method":"tools/call","id":20,"params":{"name":"c100_search",'
                        b'"arguments":{"scope":"library","query":"math","s\\u0063ope":"server"}}}']:
                assert ask(msg)["error"]["code"] == -32602
            for key in ("std.math.absent", "../outside.c100", "--document", "c100_prove"):
                denied = report(ask(call("examples", 21, scope="library", id=key)))
                assert not denied["ok"] and "examples" not in denied
                assert denied["indexRevision"] == denied["revision"] == expected[0]["indexRevision"]
                assert denied["reason"] == f"{key} is unavailable for x86_64-pc-linux-gnu. Installed modules: std.math."
            assert report(ask(calls[2])) == expected[2]
            proc.stdin.close()
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()
            example.write_bytes(saved)
    # Fail closed on a new malformed scan, including a trusted name that
    # now points outside the installation. No partial catalogue or RPC.
    try:
        example.write_text("invalid replacement")
        command([driver, "mcp", project], encode(request("ping", 1)), status=2)
        example.unlink()
        example.symlink_to(ROOT / "examples/quarter.c100")
        command([driver, "mcp", project], encode(request("ping", 1)), status=2)
    finally:
        example.unlink(missing_ok=True)
        example.write_bytes(saved)
    for data in (b"", b"[]\n", b"[]\n{}\n", b"x" * 400001):
        command(["/bin/sh", "-c", 'exec "$1" --mcp-library "$2" "$3" "$4" 9<&0 </dev/null',
                 "bad-snapshot", driver.with_name("c100-lsp"), driver.with_name("c100-ir"),
                 project, home], data, status=2)


def editor_grants(driver, folder, project, pins):
    """Verify the installed editor plans and the resulting RPC permissions."""
    planner = driver.with_name("c100-plan")
    work = folder / "grants"
    work.mkdir()
    shutil.copytree(project, work / "--project")
    shutil.copytree(pins, work / "--locked")
    shutil.copytree(project, work / "-")
    shutil.copytree(project, work / "--other")
    (work / "alias").symlink_to(project)
    (work / "pin-alias").symlink_to(pins)
    entry = ("--project", "./--project///")
    locked = (*entry, "--locked", "./--locked///")

    for service, action in (("lsp", 51), ("mcp", 57)):
        def frame(args):
            return ("\0".join((service, *args))+"\0\0").encode()

        for args, root, lock, mode in (
            ((), 0, 0, 1 if service == "lsp" else 2),
            (("./-",), 2, 0, 3 if service == "lsp" else 2),
            (("./--other",), 2, 0, 3 if service == "lsp" else 2),
            (entry, 3, 0, 4), (locked, 3, 5, 5),
        ):
            response = command([planner], frame(args))
            assert list(map(int, response.split())) == [len(args)+1, root, lock, 0, action, mode]
        for bad in (frame(locked)[:-1], frame(locked)+b"x", frame(locked)+b"\0"):
            command([planner], bad, status=2)

        def launch(args, data=b"", status=0):
            proc = subprocess.run([driver, service, *args], env=ENV, cwd=work, input=data,
                                  capture_output=True, timeout=30)
            assert proc.returncode == status, (service, args, proc)
            assert not (proc.stdout if status else proc.stderr), (service, args, proc)
            return proc

        # These names exist. Unqualified options must not turn into
        # directory authority, even when a project or lock is missing.
        for args in (("-",), ("-///",), ("--other",), ("--project", "--project"),
                     ("--project", "--locked"), (*entry, "--locked", "--locked"),
                     (*entry, "--locked", ""), (*locked, "extra")):
            command([planner], frame(args), status=2)
            launch(args, status=2)
        for suffix in ("", "/", "///"):
            for args in (("alias"+suffix,), ("--project", "alias"+suffix),
                         (*entry, "--locked", "pin-alias"+suffix)):
                assert b"expected a readable directory" in launch(args, status=2).stderr

        # A qualified dash-prefixed path and trailing slashes must work.
        # Check the actual RPC-visible distinction between file and entry.
        for args in ((), ("./-",), entry, locked):
            if service == "mcp":
                caps = report(json.loads(launch(args, encode(call("capabilities", 1))+b"\n").stdout))
                if args in (entry, locked):
                    assert caps["entry"] == "main.c100" and caps["locked"] is (args == locked)
                else:
                    assert "entry" not in caps and "locked" not in caps
            else:
                requests = [request("initialize", 1), request("shutdown", 2),
                            dict(jsonrpc="2.0", method="exit")]
                rpc = b"".join(b"Content-Length: %d\r\n\r\n"%len(body)+body
                               for body in map(encode, requests))
                raw = launch(args, rpc).stdout
                caps = json.loads(raw.split(b"\r\n\r\n", 1)[1].split(b"Content-Length:", 1)[0])
                diagnostic = caps["result"]["capabilities"]["diagnosticProvider"]
                assert diagnostic["interFileDependencies"] is bool(args)


def strict_inventory(driver, project, pins, base, locked):
    """Match the CLI inventory, including the diagnostics of blocked obligations."""
    def expected(arguments, status):
        # File proofs create a private temporary pin. The MCP tests continue
        # to run with an empty PATH including for the checked worker process.
        run = subprocess.run([driver, "prove", *arguments, "--strict", "--json"], cwd=project,
                             env=dict(ENV, PATH=os.defpath), capture_output=True, timeout=30)
        assert run.returncode == status and not run.stderr, run
        data = json.loads(run.stdout)
        for issue in data["diagnostics"]:
            issue["file"] = issue["file"].removeprefix("./")
        return data

    name = 'strict 🌙 "name".c100'
    src = project / name
    src.write_text("module demo; i32 increment(i32 x){return x+1;}")
    messages = [call("prove", 1, file=name), call("prove", 2, strict=True, file=name),
                call("prove", 3, file=name, strict=False)]
    files = [driver, "mcp", project]
    ordinary, blocked, restored = map(report, query(files, messages))
    assert ordinary == restored and ordinary["ok"] and not ordinary["strict"] and ordinary["unknown"]
    assert blocked == expected([name], 1) and blocked["strict"] and not blocked["ok"]
    assert blocked["diagnostics"][0]["code"] == "E0700"
    assert blocked["inventory"]["enforcement"]["blocked"] > 0
    shutil.copyfile(MIDPOINT, src)
    assert report(query(files, [messages[1]])[0]) == expected([name], 0)

    entry = project / "main.c100"
    original = entry.read_bytes()
    strict = call("prove", 4, file=entry.name, strict=True)
    options = ["--project", ".", "--entry"]
    failure = expected(options, 1)
    assert failure["diagnostics"][0]["code"] == "E0701"
    assert failure == expected([*options, "--locked", pins], 1)
    for server in (base, locked):
        assert report(query(server, [strict])[0]) == failure
    # Changing the entry alone retains the imported module graph.
    entry.write_bytes(original.replace(b"#check(false);", b"#check(true);"))
    success = expected(options, 0)
    for server in (base, locked):
        assert report(query(server, [strict])[0]) == success
    # Root and imported diagnostics are ordered by display path. Neither
    # imported data nor the output path is passed in the worker argv.
    for module in ("after", "zzz"):
        (project / (module + ".c100")).write_text(
            f"module {module}; pub i32 add(i32 x){{return x+1;}}")
    entry.write_text("module demo; import after; import zzz; "
                     "i32 f(i32 x){return after.add(x)+zzz.add(x);}"
                     "i32 main(){return f(3);}")
    actual = report(query(base, [strict])[0])
    assert actual == expected(options, 1)
    paths = [d["file"] for d in actual["diagnostics"]]
    assert paths == sorted(paths) and set(paths) == {"main.c100", "after.c100", "zzz.c100"}
    entry.write_bytes(original)


def entries(exe, stream, folder, level, tools, trace):
    """Check the actual launcher and verify pinned entry requests stay read-only."""
    package = folder / "install"
    binary = package / "bin"
    binary.mkdir(parents=True)
    (package / "std").mkdir()
    shutil.copy2(ROOT / "std/math.c100", package / "std")
    (package / "examples").mkdir()
    shutil.copy2(ROOT / "examples/quarter.c100", package / "examples")
    driver = Path(shutil.copy2(ROOT / "tools/direct.sh", binary / "c100"))
    driver.chmod(0o700)
    shutil.copy2(exe, binary / "c100-lsp")
    shutil.copy2(stream, binary / "c100-ir")
    plan = command([stream, "--compiler"], (ROOT / "tools/direct.c100").read_bytes())
    compile_module(binary, "c100-plan", plan, level, tools)
    project = folder / "project $ 🌙"
    project.mkdir()
    dep = project / "local.c100"
    src = project / "main.c100"
    # A successful check or analysis cannot have invoked this main.
    body = MIDPOINT.read_text().replace("module demo;", "module demo; import local;").replace(
        "return 0;", "#check(false); return local.answer();")
    local = "module local; pub i32 answer(){return 42;}"
    dep.write_text(local)
    src.write_text(body)
    pins = folder / "entry locks"
    pins.mkdir()
    pin = pins / "main.c100.lock"
    expected = command(["/bin/sh", "-c", 'exec "$1" --lock-project < "$2/main.c100" 3< "$2" 4< "$3"',
                        "lock", stream, project, package])
    pin.write_bytes(expected)
    base = [driver, "mcp", "--project", project]
    locked = [*base, "--locked", pins]
    # Check the actual compiler stack independently of planner validation.
    # Only the editor supports graph mode, without a pin directory.
    alias = folder / "pins link"
    alias.symlink_to(pins)
    for mode in ("--stdio", "--mcp"):
        raw = [exe, mode, stream, project, package]
        for options in ([], ["--entry"], ["--entry", pins]):
            assert command([*raw, *options]) == b""
        assert command([*raw, "--graph"], status=0 if mode == "--stdio" else 2) == b""
        for options in (["--locked"], ["--graph", pins], ["--entry", pin],
                        ["--entry", alias], ["--entry", pins, "extra"]):
            assert command([*raw, *options], status=2) == b""
    editor_grants(driver, folder, project, pins)
    installed_library(driver, project, locked)
    installed_diagnostics(driver, project)
    strict_inventory(driver, project, pins, base, locked)
    for args in ([driver, "mcp", "--project"], [*base, "--locked", pin], [*locked, "--locked", pins]):
        command(args, status=2)
    calls = [call("check", 1, file=src.name), call("prove", 2, file=src.name),
             call("index", 3, file=src.name), call("prove", 4, file=src.name, function="midpoint"),
             call("certificate_coverage", 5, file=src.name),
             call("index", 6, file=src.name, scope="bindings")]
    ordinary = list(map(report, query(base, calls)))
    assert all(r["ok"] for r in ordinary)
    assert ordinary[1]["refuted"] == 1 and ordinary[1]["inventory"]["enforcement"]["guarded"] >= 1
    assert ordinary[3]["certificate"] == "checked"
    assert ordinary[4]["summary"]["unsupported"] == 1
    assert {s["file"] for s in ordinary[5]["symbols"]} == {"main.c100", "local.c100"}
    commands = [exe, "--mcp", stream, project, package, "--entry", pins]
    if trace:
        log = folder / "entry.log"
        commands = [shutil.which("strace"), "-qq", "-f", "-s", "256", "-o", log, "-e",
                    "trace=execve,execveat,openat2,dup2,alarm", *commands]
    strict = call("prove", 19, file=src.name, strict=True)
    results = list(map(report, query(commands, [*calls, strict])))
    assert results[:-1] == ordinary
    assert results[-1]["strict"] and not results[-1]["ok"]
    if trace:
        events = log.read_text()
        assert events.count("execve(") == 1 and events.count("execveat(") == 8
        assert events.count("alarm(20)") == 8 and events.count('"--mcp-locked"') == 8
        for op in ("check", "inventory", "inventory-strict", "symbols", "coverage", "bindings"):
            assert f'["c100-ir", "--mcp-locked", "--editor-{op}"]' in events
        assert 'openat2(5, "main.c100.lock"' in events
        for line in events.splitlines():
            if "openat2(" in line:
                assert all(x in line for x in ("RESOLVE_BENEATH", "RESOLVE_NO_XDEV", "RESOLVE_NO_SYMLINKS"))

    # Every project tool validates its lock. An override or alternate
    # spelling cannot read an unrelated file under the same grant.
    for target in (pin, dep):
        content = target.read_bytes()
        target.write_bytes(content + b" ")
        for reply in query(locked, [*calls, strict]):
            assert report(reply)["diagnostics"][0]["code"] == "E0304", reply
        target.write_bytes(content)
    bad = [call("check", 7, file="main.c100", locked=""), call("prove", 8, file="./main.c100"),
           call("index", 9, file=dep.name), call("certificate_coverage", 10, file=dep.name),
           call("index", 11, file=dep.name, scope="bindings"),
           call("prove", 12, file=dep.name, strict=True), call("prove", 13, file="./main.c100", strict=True)]
    assert all(r["error"]["code"] == -32602 for r in query(locked, bad))
    caps, examples, listing = query(locked, [call("capabilities", 11), call("examples", 12, id="c100_prove"),
                                              request("tools/list", 13)])
    assert report(caps)["entry"] == "main.c100" and report(caps)["locked"] is True
    assert report(examples)["examples"][0]["arguments"] == {"file": src.name}
    for tool in listing["result"]["tools"]:
        props = tool["inputSchema"]["properties"]
        if "file" in props:
            assert props["file"]["const"] == src.name

    with subprocess.Popen(locked, env=ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        def send(msg):
            proc.stdin.write(encode(msg) + b"\n")
            proc.stdin.flush()

        def receive():
            return json.loads(proc.stdout.readline())

        try:
            send(calls[0])
            assert report(receive())["ok"]
            pin.unlink()
            send(calls[1])
            assert receive()["error"]["code"] == -32603
            send(strict)
            assert receive()["error"]["code"] == -32603
            pin.write_bytes(expected)
            # Refuse a repointed project rather than routing to a new grant.
            moved = project.with_name("other")
            project.rename(moved)
            shutil.copytree(moved, project)
            send(calls[2])
            assert receive()["error"]["code"] == -32603
            send(strict)
            assert receive()["error"]["code"] == -32603
            shutil.rmtree(project)
            moved.rename(project)
            mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGIO})
            try:
                for action in [*calls[-2:], strict]:
                    src.write_text(body)
                    with dep.open("r+b") as gate:
                        fcntl.fcntl(gate, fcntl.F_SETLEASE, fcntl.F_WRLCK)
                        send(action)
                        assert signal.sigtimedwait({signal.SIGIO}, 10)
                        src.write_text(body+" ")
                        fcntl.fcntl(gate, fcntl.F_SETLEASE, fcntl.F_UNLCK)
                        assert receive()["error"]["code"] == -32603
            finally:
                signal.pthread_sigmask(signal.SIG_SETMASK, mask)
                src.write_text(body)
            send(calls[1])
            assert report(receive()) == ordinary[1]
            proc.stdin.close()
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
    assert src.read_text() == body and pin.read_bytes() == expected and dep.read_text() == local
    # A pinned entry can change its own source. Retain the successful
    # 257-cell edit, reject oversized updates and recover without repinning.
    regression = body+"\nvoid huge(u8[257] a){}"
    for count in (257, 512, 513, 768, 1024, 1025, 2048, 2049, 4096, 4097, 8192, 8193, 16383, 16384, 16385, 32767, 32768, 32769, 65535, 65536, 65537, 257):
        src.write_text(regression.replace("u8[257]", f"u8[{count}]"))
        start = src.read_bytes().rindex(b"u8")
        replies = query(locked, calls)
        assert len(replies) == len(calls)
        for reply in replies:
            data = report(reply)
            if count <= 65536:
                assert data["ok"], reply
            else:
                issue = dict(code="E0200", severity="error", file=src.name, start=start, end=start+2,
                             resource="cells-per-array", limit=65536, requested=count,
                             message=f"Exceeded cells per array (limit 65536, requested {count})")
                assert not data["ok"] and data["diagnostics"] == [issue], reply
        assert pin.read_bytes() == expected and dep.read_text() == local
    src.write_text("module demo; i32 main(){return missing;}")
    for reply in query(base, calls):
        issue, = report(reply)["diagnostics"]
        assert issue["file"] == "main.c100" and issue["severity"] == "error"
        assert issue["code"] == "E0301" and issue["message"] == "Unresolved name or module"
    src.write_text("module demo;")
    for reply in query(base, calls):
        issue, = report(reply)["diagnostics"]
        assert issue["code"] == "E0301" and issue["message"] == "Missing i32 main()", issue
        assert issue["start"] == issue["end"] == 0
    src.write_text("module demo; i32 main(){#prove(false); return 0;}")
    assert all(report(r)["diagnostics"][0]["code"] == "E0701" for r in query(base, calls))
    src.write_text("module demo; import saved; i32 main(){return 0;}")
    (project / "saved.c100").hardlink_to(src)
    assert all(report(r)["diagnostics"][0]["code"] == "E0303" for r in query(base, calls))
    for item in (pin, src):
        saved = item.with_name("unsafe")
        item.rename(saved)
        item.symlink_to(saved)
        command(locked, status=2)
        item.unlink()
        saved.rename(item)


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
        (root / "array.c100").write_text("module demo; void f(u8[257] a){}")
        (root / "call.c100").write_text("module demo; i32 f(){i32 n=2;return n();}")
        (root / "empty.c100").write_text("module empty;")
        (root / "imports.c100").write_text("module app; import empty; i32 main(){return 0;}")
        (root / "nul.c100").write_bytes(MIDPOINT.read_bytes() + b"\0bad")
        (root / "big.c100").write_bytes(b" " * 4194305)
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
            bindings(launch, root, args.zero)
            dispatch_sites(launch, root, args.zero)
            parallel_sites(launch, root, args.zero)
            denied(launch, outside)
            for invalid in ([stream, outside], [outside, root], [stream, root / "link"], [stream]):
                proc = subprocess.run([exe, "--mcp", *invalid], stdin=subprocess.DEVNULL,
                                      capture_output=True, timeout=5)
                assert proc.returncode == 2, (invalid, proc)
            sub = folder / str(level)
            sub.mkdir()
            malformed_diagnostics(exe, stream, sub, level, tools)
            pinning(exe, stream, sub, args.trace)
            projects(exe, stream, sub, args.trace)
            entries(exe, stream, sub, level, tools, args.trace)
    print("Standalone MCP passed eight tools, proof replay, project locks, checked index and confinement at O0 and O2")


if __name__ == "__main__":
    main()
