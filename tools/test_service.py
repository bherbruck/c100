"""Protocol checks over actual CLI subprocesses, including UTF-16 offsets."""
import argparse
import io
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("compiler", nargs="?", type=Path)
parser.add_argument("--standalone", action="store_true", help="test the installed C100 service package")
options = parser.parse_args()
STANDALONE = options.standalone
default = "build/c100-ir-linux-x86_64/bin/c100" if STANDALONE else "build/c100"
CC = Path(options.compiler or default).resolve()
LIBRARY = CC.parent.parent if STANDALONE else ROOT


def run(*args, data=b"", status=0, cwd=None):
    # The installed default index is compact. Request API and call metadata.
    if STANDALONE and args[0] == "index":
        args = (*args, "--bindings")
    p = subprocess.run([CC,*args],input=data,capture_output=True,timeout=60 if STANDALONE else 15,cwd=cwd)
    assert p.returncode == status, (args, p.stderr, p.stdout[:400])
    return p.stdout


def msg(method, ident=None, **params):
    obj = {"jsonrpc":"2.0", "method":method, "params":params}
    if ident is not None:
        obj["id"] = ident
    return json.dumps(obj).encode()


def lsp_exchange(items, root=None):
    data = b"".join(b"Content-Length: %d\r\n\r\n"%len(item)+item for item in items)
    # Grant project access explicitly only for import navigation.
    roots = [root] if STANDALONE and root is not None else []
    stream = io.BytesIO(run("lsp", *roots, data=data))
    results = []
    while header := stream.readline():
        length = int(header.split(b":")[1])
        assert stream.readline() == b"\r\n"
        results.append(json.loads(stream.read(length)))
    return results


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
    results = lsp_exchange(items)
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
    assert len(result) == 6
    tools = result[1]["result"]["tools"]
    expected = {
        "c100_check", "c100_prove", "c100_index", "c100_search",
        "c100_describe", "c100_examples", "c100_capabilities",
    }
    if STANDALONE:
        expected.add("c100_certificate_coverage")
    assert {t["name"] for t in tools} == expected
    assert all(t["annotations"]["readOnlyHint"] for t in tools)
    assert all(r["result"]["structuredContent"]["ok"] for r in result[2:5])
    assert "error" in result[5]


def discovery(folder):
    # Compare the entire response across all interfaces at one revision.
    queries = [
        ("search", {"query": "empty slice borrowed"}),
        ("describe", {"id": "std.slice.is_empty"}),
        ("examples", {"id": "std.math"}),
        ("capabilities", {}),
        ("capabilities", {"target": "wasm32"}),
        ("describe", {"id": "std.fs.read"}),
        ("describe", {"id": "std.real.sqrt"}),
        ("examples", {"id": "std.real"}),
        ("search", {"query": "read file"}),
        ("search", {"query": "write file"}),
    ]
    cli = []
    for command, params in queries:
        args = [params[k] for k in ("query", "id") if k in params]
        if "target" in params:
            args += ["--target", params["target"]]
        unavailable = "target" in params or params.get("id") == "std.fs.read"
        cli.append(json.loads(run(command, *args, "--json", cwd=folder, status=int(unavailable))))
    editor = lsp_exchange([msg("initialize", 0)] +
                          [msg("c100/" + cmd, i, **args) for i, (cmd, args) in enumerate(queries, 1)] +
                          [msg("shutdown", len(queries)+1), msg("exit")])
    assert "c100/search" in editor[0]["result"]["capabilities"]["experimental"]["c100"]["methods"]
    assert [item["result"] for item in editor[1:-1]] == cli
    # Standalone offers a separate server catalogue for the same tool names.
    agent = [msg("tools/call", i, name="c100_" + cmd,
                 arguments=dict(scope="library", **args) if STANDALONE else args)
             for i, (cmd, args) in enumerate(queries)]
    replies = run("mcp", folder, data=b"\n".join(agent) + b"\n").splitlines()
    assert [json.loads(r)["result"]["structuredContent"] for r in replies] == cli
    hits, entry, examples, caps, wasm, missing, sqrt, real, readers, writers = cli
    assert sqrt["result"] == "f64" and sqrt["capabilities"] == ["core"]
    assert sqrt["verification"] == "unknown" and sqrt["examples"] == ["examples/radical.c100"]
    assert [e["id"] for e in real["examples"]] == sqrt["examples"]
    assert caps["runtimeABI"] == 4 and caps["capabilities"] == ["alloc", "async", "core", "io"]
    assert {"std.workers", "std.net", "std.dns", "std.math", "std.real", "std.core", "std.search", "std.slice", "std.text", "std.mem", "std.io",
            "std.utf8", "std.csv", "std.json", "std.stream", "std.compress", "std.http", "std.ws", "std.url", "std.base64", "std.position"} <= set(caps["modules"])
    assert wasm["availability"] == missing["availability"] == "unavailable"
    assert not wasm["capabilities"] and wasm["indexRevision"] != caps["indexRevision"]
    assert entry["indexRevision"] == hits["indexRevision"] == examples["indexRevision"]
    assert [m["id"] for m in hits["matches"]] == [entry["id"]]
    assert entry["verification"] == "verified" and entry["representation"] == "thin"
    assert entry["modes"] == ["shared"] and entry["parameters"][0]["type"] == "slice<u8>"
    assert entry["result"] == "bool" and entry["effects"] == [] and entry["allocation"] == "none"
    assert entry["ensures"] == ["result == (bytes.len == 0)"] and entry["documentation"]
    assert [row["id"] for row in readers["matches"]] == ["std.net.read_file"]
    assert not writers["matches"]
    code = "module demo; import std.slice; bool empty(slice<u8> b) { return slice.is_empty(b); }"
    doc = {"uri": (folder / "demo.c100").as_uri()}
    position = {"line": 0, "character": code.index("is_empty")}
    items = lsp_exchange([
        msg("initialize", 0),
        msg("textDocument/didOpen", textDocument=dict(doc, text=code, version=1)),
        msg("textDocument/hover", 1, textDocument=doc, position=position),
        msg("textDocument/definition", 2, textDocument=doc, position=position),
        msg("shutdown", 3), msg("exit")], folder)
    assert not items[1]["params"]["diagnostics"], items
    assert entry["documentation"] in items[2]["result"]["contents"]["value"]
    assert items[3]["result"][0]["uri"] == (LIBRARY / "std" / "slice.c100").as_uri()
    # All examples associated with actually exported symbols compile and run.
    published = set()
    for module in caps["modules"]:
        src = LIBRARY / (module.replace(".", "/") + ".c100")
        index = json.loads(run("index", src))
        library = json.loads(run("examples", module, "--json"))
        for fn in index["api"]:
            if fn["public"]:
                described = json.loads(run("describe", fn["id"], "--json"))
                assert all(described[k] == value for k, value in fn.items())
                assert described["examples"], fn["id"]
        for example in library["examples"]:
            if example["id"] in published:
                continue
            published.add(example["id"])
            source = LIBRARY / example["id"]
            assert source.read_text() == example["source"]
            assert json.loads(run("index", source))["revision"] == example["revision"]
            args = ["--async", example["asyncEntry"]] if "asyncEntry" in example else []
            run("run", source, *args)
            binary = folder / "published example"
            run("build", source, *args, "-o", binary, "--opt", "2")
            subprocess.run([binary], check=True, timeout=10)
    assert {"examples/modules.c100", "examples/message.c100", "examples/memory.c100",
            "examples/binary.c100", "examples/unicode.c100", "examples/json_tokens.c100",
            "examples/csv_fields.c100", "examples/packets.c100", "examples/http.c100", "examples/chunked.c100",
            "examples/ws.c100", "examples/channels.c100", "examples/wire.c100",
            "examples/partial.c100", "examples/radical.c100"} <= published
    parser = json.loads(run("describe", "std.text.parse_message", "--json"))
    assert parser["family"] == "Result" and parser["successType"] == "usize"
    assert parser["errorType"] == "std.text.MessageError"
    assert parser["errors"] == ["std.text.MessageError.Truncated", "std.text.MessageError.Oversize"]
    assert parser["capabilities"] == ["core"] and parser["verification"] == "verified"


def summaries(src):
    src.write_text("""module effects;
type Op = fn(i32) -> i32;
pub #noalloc i32 identity(i32 x) { return x; }
pub i32 same(i32 x) { return x; }
pub #noblock #effects(io,block,clock) i32 read_clock(i32 x) { return x; }
pub i32 apply(Op f) { return f(0); }
pub i32 direct() { return identity(1); }
pub i32 predicate(bool a, bool b)
    #requires /* ( */ ((a && b) || (!a && !b))
    { return 0; }
""")
    index = json.loads(run("index", src))
    items = {entry["id"]: entry for entry in index["api"]}
    noalloc = ["external", "block", "suspend", "spawn", "io", "clock", "random", "foreign"]
    assert items["effects.read_clock"]["effects"] == ["io", "clock"]
    assert items["effects.read_clock"]["capabilities"] is None
    assert items["effects.identity"]["effectSummary"] == {
        "version": 2, "declared": noalloc, "inferred": [], "published": noalloc
    }
    assert items["effects.same"]["effectSummary"]["published"] == []
    assert items["effects.same"]["verification"] == "unknown"
    assert items["effects.predicate"]["requires"] == ["(a && b) || (!a && !b)"]
    assert items["effects.apply"]["effects"] == "unknown"
    indirect, direct = index["calls"]
    assert indirect["consumed"] == "declared" and indirect["effects"] == "unknown"
    assert direct["consumed"] == "inferred" and direct["effects"] == []
    assert direct["caller"] == "effects.direct" and direct["target"] == "effects.identity"
    assert direct["size"] == 8 and direct["callingConvention"] == "c100"
    # A direct, checked pure helper is safe. An opaque callback stays unknown.
    src.write_text("""module caps;
#effects(external) void change(slice_mut<u8> b) { if(b.len>0){ b[0]=0; } }
#effects(external) void release(slice_mut<u8> b, own i32* p){free(p);}
#effects(external) void forward(slice_mut<u8> b){change(b);}
#effects(external) void noop(slice_mut<u8> b){}
type Convert = fn(u8) -> u8 #pure;
#pure u8 identity(u8 x){return x;}
#effects(external) void direct(slice_mut<u8> b){if(b.len>0){b[0]=identity(b[0]);}}
#effects(external) void indirect(slice_mut<u8> b, Convert f){if(b.len>0){b[0]=f(b[0]);}}
""")
    api = json.loads(run("index", src))["api"]
    assert {e["id"]: e["capabilities"] for e in api} == {
        "caps.change": ["core"], "caps.release": None, "caps.forward": None, "caps.noop": None,
        "caps.identity": ["core"], "caps.direct": ["core"], "caps.indirect": None
    }
    revisions = set()
    for mode, ty in [("shared", "i32*"), ("exclusive", "mut i32*")]:
        src.write_text(f"module effects; pub i32 read({ty} x) {{return *x;}}")
        fn = json.loads(run("index", src))["api"][0]
        assert fn["id"] == "effects.read" and fn["modes"] == [mode]
        revisions.add(fn["revision"])
    assert len(revisions) == 2
    sites = json.loads(run("index", ROOT / "examples/callables.c100"))["calls"]
    closure = next(c for c in sites if c["callee"] == "add")
    assert closure["representation"] == "closure" and closure["size"] == 16
    assert [field["offset"] for field in closure["captures"]] == [0, 4, 8]
    assert [field["mode"] for field in closure["captures"]] == ["copy", "copy", "shared"]


def specializations(src):
    src.write_text("""module types;
pub T id<T>(T x) { return x; }
pub T unused<T>(T x) { return x; }
pub Option<T> box<T>(T x) { return Some(id::<T>(x)); }
i32 main() { auto x = box::<u8>(1); return id::<i32>(0); }
""")
    index = json.loads(run("index", src))
    assert all("$" not in a["id"] for a in index["api"])
    doc = run("doc", src)
    assert doc.count(b"## id") == 1 and b"## unused" in doc
    records = lsp_exchange([
        msg("initialize", 0),
        msg("textDocument/didOpen", textDocument=dict(uri=src.as_uri(), text=src.read_text(), version=1)),
        msg("textDocument/documentSymbol", 1, textDocument=dict(uri=src.as_uri())),
        msg("shutdown", 2), msg("exit")])
    names = [s["name"] for s in records[2]["result"]]
    assert names.count("id") == 1 and "unused" in names
    templates = {t["id"]: t for t in index["templates"]}
    assert set(templates) == {"types.id", "types.unused", "types.box"}
    assert templates["types.unused"]["typeParameters"] == ["T"]
    ids = [a for a in index["api"] if a["id"] == "types.id"]
    assert sorted(a["typeArguments"] for a in ids) == [["i32"], ["u8"]]
    for fn in ids:
        assert fn["parameters"][0]["type"] == fn["result"] == fn["typeArguments"][0]
    box = next(a for a in index["api"] if a["id"] == "types.box")
    assert box["result"] == "Option<u8>" and box["errors"] == ["None"]
    use = box["firstUse"]
    if STANDALONE:
        # The standalone entry is an anonymous stream. Its byte range is exact.
        assert use["file"] is None
    else:
        assert Path(use["file"]) == src
    assert src.read_text()[use["start"]:use["end"]] == "box::<u8>(1)"
    site = next(a for a in index["calls"] if a["caller"] == "types.box")
    assert site["callerTypeArguments"] == site["typeArguments"] == ["u8"]
    assert site["target"] == "types.id"
    src.write_text("""module refs;
type Op = fn_ref(i32) -> i32 #effects();
pub i32 apply(Op f) { return f(1); }
""")
    index = json.loads(run("index", src))
    param = index["api"][0]["parameters"][0]
    assert param["mode"] == "shared"
    for record in (param["callable"], index["calls"][0]):
        assert record["representation"] == "fn_ref"
        assert (record["size"], record["alignment"]) == (16, 8)
        assert record["effects"] == []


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
    discovery(Path(folder))
    summaries(src)
    specializations(src)
print("LSP, MCP, callable metadata, standard library discovery and CLI protocols passed")
