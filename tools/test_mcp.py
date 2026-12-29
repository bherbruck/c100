"""Exercise the C100 protocol loop with no external programs on PATH."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

import service

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("compiler", nargs="?", type=Path)
parser.add_argument("--standalone", action="store_true", help="test an installed standalone package")
options = parser.parse_args()
STANDALONE = options.standalone
default = "build/c100-ir-linux-x86_64/bin/c100" if STANDALONE else "build/c100"
CC = (options.compiler or ROOT / default).resolve()
ENV = dict(os.environ, PATH="/nonexistent", C100_CLANG="/nonexistent/clang")


INSTALLED = {
    "check": "Check a root-relative C100 file and its imports",
    "prove": "Report proof obligations with optional strict checks or issue and replay a certificate for one root function",
    "index": "List root functions or checked bindings and references by byte span",
    "search": "Search server tools first or set scope to library to search installed exports",
    "describe": "Describe a c100_ tool or an installed std. export",
    "examples": "Show arguments for a c100_ tool or checked examples for a std. export or module",
    "capabilities": "List server tools and limits or set scope to library for installed capabilities",
    "certificate_coverage": "Report certificate coverage for root functions",
}


def tool(cmd):
    props = {}
    field = service.DISCOVERY.get(cmd, "file")
    if field:
        props[field] = {"type": "string"}
    if cmd in service.DISCOVERY:
        props["target"] = {"type": "string"}
    if STANDALONE:
        if cmd == "prove":
            props["function"] = {"type": "string"}
            props["strict"] = {"type": "boolean"}
        if cmd == "index":
            props["scope"] = {"type": "string", "enum": ["functions", "bindings"]}
        if cmd in service.DISCOVERY:
            props["scope"] = {"type": "string", "enum": ["server", "library"]}
            props["target"]["description"] = "Only with scope library"
    description = INSTALLED[cmd] if STANDALONE else f"C100 {cmd} query"
    schema = {"type": "object", "properties": props,
              "required": [field] if field else [], "additionalProperties": False}
    if STANDALONE and cmd == "prove":
        schema["not"] = {"required": ["strict", "function"]}
    return dict(name="c100_" + cmd, description=description, inputSchema=schema,
                annotations={"readOnlyHint": True})


def req(method, ident, **params):
    return {"params":params, "method":method, "id":ident, "jsonrpc":"2.0"}


def call(name, ident, **arguments):
    return req("tools/call", ident, arguments=arguments, name="c100_"+name)


def rpc(commands, cwd, *roots):
    lines = [q if isinstance(q,bytes) else json.dumps(q).encode() for q in commands]
    p = subprocess.run([CC, "mcp", *roots], cwd=cwd, env=ENV, input=b"\r\n".join(lines),
                       timeout=120 if STANDALONE else 60, capture_output=True)
    assert p.returncode==0, (p.returncode, p.stderr, p.stdout[:200])
    return [json.loads(line) for line in p.stdout.splitlines()]


def report(reply):
    result = reply["result"]
    content, = result["content"]
    assert content["type"]=="text"
    data = result["structuredContent"]
    assert json.loads(content["text"])==data
    assert result["isError"] is (not data["ok"])
    return data


with tempfile.TemporaryDirectory(prefix="agent queries ") as work:
    outer = Path(work)
    root = outer / "source"
    root.mkdir()
    path = 'café 🌕 "thing".c100'
    src = root / path
    src.write_text("module test;import local; i32 main(){return local.answer();}")
    (root/"local.c100").write_text("module local; pub #pure i32 answer(){return 42;}")
    (root/"bad.c100").write_text("module bad; i32 main(){return missing;}")
    outside = outer / "outside.c100"
    outside.write_text("module outside; i32 main(){return 0;}")
    (root/"out.c100").symlink_to(outside)
    os.mkfifo(root/"fifo.c100")

    # Installed file authority is root-relative only. Installed target
    # selection is explicit because discovery also indexes server tools.
    location = path if STANDALONE else str(src)
    library = {"scope": "library"} if STANDALONE else {}
    good = [
        req("initialize", 0), {"jsonrpc":"2.0","method":"notifications/initialized"},
        req("ping", 1234567890123456789012345), req("tools/list", "🌒"),
        call("check", 3, file=path), call("index", 4, file=location),
        call("prove", -1, file=path), call("check", 5, file="bad.c100"),
        call("search", 6, query="--json"), call("describe", 7, id="std.json.decode_string"),
        call("examples", 8, id="std.json"), call("capabilities", 9, target="--json", **library),
        req("tools/call", 10, name="c100_capabilities"),
        b'{"id":"escape","jsonrpc":"2.0","metho\\u0064":"p\\u0069ng"}',
    ]
    if STANDALONE:
        good.append(call("certificate_coverage", 11, file=path))
    items = rpc(good, outer, root)
    if STANDALONE:
        coverage = items[-1]
        assert coverage["jsonrpc"] == "2.0" and coverage["id"] == 11
        summary = report(coverage)
        assert summary["ok"] and summary["module"] == "test"
        assert summary["summary"] == dict(total=1, unsupported=1, checked=0, rejected=0, failed=0)
        assert not summary["whole_program"] and not summary["native_code"]
        items = items[:-1]
    assert [i["id"] for i in items]==[0,1234567890123456789012345,"🌒",3,4,-1,5,6,7,8,9,10,"escape"]
    assert all(i["jsonrpc"]=="2.0" for i in items)
    assert items[0]["result"]["protocolVersion"]=="2025-06-18"
    assert items[0]["result"]["serverInfo"]["version"]==subprocess.check_output(
        [CC,"--version"],text=True,env=ENV).split()[1]
    assert items[1]["result"]==items[-1]["result"]=={}
    names = INSTALLED if STANDALONE else (*service.QUERIES, *service.DISCOVERY)
    assert items[2]["result"]["tools"] == [tool(cmd) for cmd in names]
    assert report(items[3])["ok"] and report(items[4])["module"]=="test" and report(items[5])["ok"]
    issue, = report(items[6])["diagnostics"]
    assert issue["code"] == "E0301" and issue["severity"] == "error"
    assert issue["message"] == "Unknown name 'missing'"
    assert issue["file"] == ("bad.c100" if STANDALONE else str(root / "bad.c100"))
    assert report(items[7])["ok"]
    assert report(items[8])["capabilities"]==["core"]
    assert report(items[9])["examples"]
    assert report(items[10])["target"]=="--json" and not report(items[10])["ok"]
    assert report(items[11])["ok"]

    denied = [call("index",n,file=name) for n,name in enumerate(
        ("../outside.c100", str(outside), "out.c100", "missing.c100", "fifo.c100",
         "local.c100\x00suffix", ".", " ", 9))]
    denied.extend([call("build",10,file=path), call("check",11,file=path,root="/"),
                   call("search",12,query="x"*4097),call("search",13,query=" "),
                   call("describe",14,query="name"),call("check",15,file=path,target="t"),
                   call("capabilities",16,id="x"),call("index",17),
                   req("tools/call",18,name="c100_search",arguments=[]),
                   req("tools/call",19,name="c100_run",arguments={"file":path}),
                   b'{"jsonrpc":"2.0","id":20,"method":"tools/call","params":{"name":"c100_check",'
                   b'"arguments":{"file":"local.c100","f\\u0069le":"bad.c100"}}}'])
    if STANDALONE:
        denied.extend([call("index",21,file=str(src)), call("capabilities",22,target="--json"),
                       call("certificate_coverage",23,file="out.c100")])
    items = rpc(denied,root)
    assert len(items)==len(denied) and all(i["error"]["code"]==-32602 for i in items), items

    bad = [b'{', b'\xff', b'[]', req("ping",False), req("ping",2.0),
           b'{"id":1,"jsonrpc":"2.0","method":"ping","method":"tools/list"}',
           b' ' * 65537, req("other",123), req("ping","recovered")]
    items = rpc(bad,root)
    assert [i["error"]["code"] for i in items[:-1]]==[-32700,-32700,-32600,-32600,-32600,
                                                       -32600,-32600,-32601],items
    assert items[-1]["id"]=="recovered" and items[-1]["result"]=={}
    assert subprocess.run([CC,"mcp",outside],stdin=subprocess.DEVNULL,
                          capture_output=True,env=ENV,timeout=120 if STANDALONE else 10).returncode==2
print(f"C100 MCP, Unicode escapes, exact IDs, all {len(names)} tools, path confinement and recovery passed")
