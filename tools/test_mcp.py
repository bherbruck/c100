"""Exercise the C100 protocol loop with no external programs on PATH."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import service

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv)>1 else ROOT / "build/c100").resolve()
ENV = dict(os.environ, PATH="/nonexistent", C100_CLANG="/nonexistent/clang")


def tool(cmd):
    props = {}
    field = "file" if cmd in service.QUERIES else service.DISCOVERY[cmd]
    if field:
        props[field] = {"type": "string"}
    if cmd in service.DISCOVERY:
        props["target"] = {"type": "string"}
    return dict(name="c100_" + cmd, description=f"C100 {cmd} query",
                inputSchema={"type": "object", "properties": props,
                             "required": [field] if field else [], "additionalProperties": False},
                annotations={"readOnlyHint": True})


def req(method, ident, **params):
    return {"params":params, "method":method, "id":ident, "jsonrpc":"2.0"}


def call(name, ident, **arguments):
    return req("tools/call", ident, arguments=arguments, name="c100_"+name)


def rpc(commands, cwd, *roots):
    lines = [q if isinstance(q,bytes) else json.dumps(q).encode() for q in commands]
    p = subprocess.run([CC, "mcp", *roots], cwd=cwd, env=ENV, input=b"\r\n".join(lines),
                       timeout=60, capture_output=True)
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

    good = [
        req("initialize", 0), {"jsonrpc":"2.0","method":"notifications/initialized"},
        req("ping", 1234567890123456789012345), req("tools/list", "🌒"),
        call("check", 3, file=path), call("index", 4, file=str(src)),
        call("prove", -1, file=path), call("check", 5, file="bad.c100"),
        call("search", 6, query="--json"), call("describe", 7, id="std.json.decode_string"),
        call("examples", 8, id="std.json"), call("capabilities", 9, target="--json"),
        req("tools/call", 10, name="c100_capabilities"),
        b'{"id":"escape","jsonrpc":"2.0","metho\\u0064":"p\\u0069ng"}',
    ]
    items = rpc(good, outer, root)
    assert [i["id"] for i in items]==[0,1234567890123456789012345,"🌒",3,4,-1,5,6,7,8,9,10,"escape"]
    assert all(i["jsonrpc"]=="2.0" for i in items)
    assert items[0]["result"]["protocolVersion"]=="2025-06-18"
    assert items[0]["result"]["serverInfo"]["version"]==subprocess.check_output(
        [CC,"--version"],text=True).split()[1]
    assert items[1]["result"]==items[-1]["result"]=={}
    assert items[2]["result"]["tools"]==[tool(cmd) for cmd in (*service.QUERIES,*service.DISCOVERY)]
    assert report(items[3])["ok"] and report(items[4])["module"]=="test" and report(items[5])["ok"]
    assert report(items[6])["diagnostics"][0]["code"]=="E0301"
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
                          capture_output=True,timeout=10).returncode==2
print("C100 MCP, Unicode escapes, exact IDs, all seven tools, path confinement and recovery passed")
