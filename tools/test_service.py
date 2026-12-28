"""Protocol checks over actual CLI subprocesses, including UTF-16 offsets."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile

CC = Path(sys.argv[1] if len(sys.argv)>1 else "build/c100").resolve()


def run(*args, data=b""):
    p = subprocess.run([CC,*args],input=data,capture_output=True,timeout=15)
    assert p.returncode == 0, (args, p.stderr)
    return p.stdout


def msg(method, ident=None, **params):
    obj = {"jsonrpc":"2.0", "method":method, "params":params}
    if ident is not None:
        obj["id"] = ident
    return json.dumps(obj).encode()


def lsp(src, content):
    doc = {"uri": src.as_uri()}
    at = {"line": 1, "character": 21}
    items = [
        msg("initialize",1),
        msg("initialized"),
        msg("textDocument/didOpen",textDocument=dict(doc,text=content,version=1)),
        msg("textDocument/documentSymbol",2,textDocument=doc),
        msg("textDocument/definition",3,textDocument=doc,position=at),
        msg("textDocument/hover",4,textDocument=doc,position=at),
        msg("textDocument/references",5,textDocument=doc,position=at,context={"includeDeclaration":True}),
        msg("textDocument/didChange",textDocument=dict(doc,version=3),
            contentChanges=[{"text":"module demo; /*🌙*/ i32 main(){return unknown;}"}]),
        msg("textDocument/didChange",textDocument=dict(doc,version=2),contentChanges=[{"text":content}]),
        msg("shutdown",6),msg("exit")
    ]
    data = b"".join(b"Content-Length: %d\r\n\r\n"%len(item)+item for item in items)
    stream = io.BytesIO(run("lsp",data=data))
    results = []
    while header := stream.readline():
        length = int(header.split(b":")[1])
        assert stream.readline() == b"\r\n"
        results.append(json.loads(stream.read(length)))
    assert len(results)==8,results
    assert not results[1]["params"]["diagnostics"]
    assert len(results[2]["result"])==2
    assert results[3]["result"][0]["range"]["start"]["line"]==0
    assert "answer" in results[4]["result"]["contents"]["value"]
    assert len(results[5]["result"])==2
    error = results[6]["params"]["diagnostics"][0]
    assert error["code"]=="E0301" and error["range"]["start"]=={"line":0,"character":38},error


def mcp(src):
    calls = [msg("initialize",1),msg("tools/list",2)]
    calls += [msg("tools/call",i,name="c100_"+name,arguments={"file":src.name})
              for i,name in enumerate(("check","prove","index"),3)]
    calls.append(msg("tools/call",6,name="c100_check",arguments={"file":"../outside.c100"}))
    data = run("mcp",src.parent,data=b"\n".join(calls)+b"\n")
    result = [json.loads(line) for line in data.splitlines()]
    assert len(result)==6 and len(result[1]["result"]["tools"])==3
    assert all(r["result"]["structuredContent"]["ok"] for r in result[2:5])
    assert "error" in result[5]


with tempfile.TemporaryDirectory() as folder:
    src = Path(folder)/"a file.c100"
    content = "module demo; i32 answer(){return 42;}\ni32 main() { return answer(); }\n"
    src.write_text(content)
    assert json.loads(run("status"))["schema"]==1
    assert b"## answer" in run("doc",src)
    lsp(src,content)
    mcp(src)
    src.write_text("module demo;\ni32 main(){ // {\n   return 0; \n}\n")
    fmt = run("fmt",src)
    assert b"\n    return 0;\n" in fmt
    src.write_bytes(fmt)
    assert run("fmt",src)==fmt
    run("test",src)
print("LSP, MCP, index, status, doc, fmt and test protocols passed")
