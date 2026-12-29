"""Execute the unchanged JSON library, then invalidate its proof premises."""
import json
from pathlib import Path
import subprocess
import tempfile

from test_json import edges, ERRORS, KINDS

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]
LIB = ROOT / "std/json.c100"


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=60)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def check(path, reject=False):
    signatures = set()
    for cc in STAGES:
        report = json.loads(run(cc, "check", path, "--json", status=int(reject)).stdout)
        assert report["ok"] != reject, report
        if reject:
            d = report["diagnostics"][0]
            assert d["code"] == "E0700", (cc, d)
            signatures.add((report["revision"], d["file"], d["start"], d["end"]))
        else:
            signatures.add(report["revision"])
    assert len(signatures) == 1, (path, signatures)


def compare(path, exe):
    check(path)
    vm = run(STAGES[0], "run", path)
    assert len({run(cc, "emit-c", path).stdout for cc in STAGES[1:]}) == 1
    for cc, level in zip(STAGES[2:], ("0", "2")):
        run(cc, "build", path, "--opt", level, "-o", exe)
        app = run(exe)
        assert (app.stdout, app.stderr) == (vm.stdout, vm.stderr)


def vectors():
    yield """
module vectors;
import std.json;
void token(slice<u8> data, usize offset, json.Kind kind, usize start, usize end) {
    match (json.next(data,offset)) {
        Ok(item) => { #check(item.kind==kind && item.start==start && item.end==end); }
        Err(code) => { #check(false); }
    }
}
void error(slice<u8> data, usize offset, json.JsonError expected) {
    match (json.next(data,offset)) {
        Err(code) => { #check(code==expected); }
        Ok(item) => { #check(false); }
    }
}
"""
    calls = []
    for number, (data, offset, expected) in enumerate(edges()):
        # Keep each frame below the fixed temporary storage limit. The
        # guards are outside the supplied view, including at truncated escapes.
        if number % 3 == 0:
            if calls:
                yield "}"
            yield f"void batch{number}(){{"
            calls.append(f"batch{number}();")
        buf = [65, *data, 34]
        yield f"{{ u8[{len(buf)}] raw={buf};"
        args = f"view(raw,1,{len(buf)-1}),{offset}"
        if expected < 0:
            yield f"error({args},json.JsonError.{ERRORS[-expected-1]});"
        else:
            kind, span = divmod(expected, 1000000)
            start, end = divmod(span, 1000)
            yield f"token({args},json.Kind.{KINDS[kind-1]},{start},{end});"
        yield "}"
    yield "} i32 main(){" + "".join(calls) + "return 0;}"


HELPER = """
#terminates u8 last(slice<u8> data,usize pos)
    #requires(pos<=data.len && data.len-pos>=4) { return data[pos+3]; }
"""
POSITIVE = """
#terminates u8 read(slice<u8> b,usize i,bool branch) {
    if(i>b.len || b.len-i<6){return 0;}
    usize j=i;
    i=i+1;
    if(branch){j=b.len;return 0;}
    else{return last(b,j+2);}
}
#terminates u8 narrow(u32 x,bool branch){
    if(x>=256){return 0;}
    if(branch){x=256;}
    else{return cast<u8>(x);}
    return 0;
}
i32 main(){
    u8[6] buf=[0,1,2,3,4,255];
    auto data=view(buf,0,6);
    #check(read(data,0,false)==255);
    #check(read(data,0,true)==0);
    #check(read(data,1,false)==0);
    #check(narrow(255,false)==255 && narrow(256,false)==0);
    return 0;
}
"""


def unsafe():
    # Alter only a private fixture. These changes invalidate a particular
    # array bound, call precondition, conversion, guard or loop measure.
    src = LIB.read_text().replace("module std.json;", "module changed;")
    for old, new in (
        ("start + 1;", "start + 2;"),
        ("end <= i || end > bytes.len", "end < i || end > bytes.len"),
        ("usize i = start;\n    if (bytes[i]", "usize i=start;i=bytes.len;\n    if (bytes[i]"),
        ("i = digits(bytes, i);", "i = bytes.len; i = digits(bytes, i+1);"),
        ("u8 first = bytes[offset];", "u8 first = bytes[offset + 1];"),
        ("offset = offset + 1;", "offset = offset;"),
        ("usize end = offset + 1;", "usize end = offset + 2;"),
        ("end <= offset || end > bytes.len", "end < offset || end > bytes.len"),
        ("depth = depth - 1;", "depth = depth - 2;"),
        ("stack[depth] = 93;", "stack[depth + 1] = 93;"),
        ("i <= bytes.len && bytes.len - i >= 4", "i <= bytes.len && bytes.len - i >= 3"),
        ("value < 128", "value <= 256"),
        ("size < 6", "size < 5"),
        ("size != 12", "size != 11"),
        ("unit_value(bytes, i + 8)", "unit_value(bytes, i + 9)"),
        ("unit_value(bytes, i + 2)", "unit_value(bytes, i + 3)"),
        ("width > out.len - pos", "width > out.len"),
        ("width >= 4) { out[pos + 3]", "width >= 4) { out[pos + 4]"),
        ("segment = view(path, start, end)", "segment = view(path, end, start)"),
        ("segment = view(path, start, end)", "segment = view(path, start, end + 1)"),
        ("i = end;\n    }\n    return Ok(value);", "i = i;\n    }\n    return Ok(value);"),
    ):
        assert old in src
        yield src.replace(old, new, 1)

    # Alias the source or destination of a copied read. Mutations on a
    # continuing branch must remain visible, even with repeated conditions.
    for body in (
        "if(n<257){return cast<u8>(n);}",
        "if(n<256){n=n+1;return cast<u8>(n);}",
        "u32 v=n;if(n<256){v=256;return cast<u8>(v);}",
        "u32 v=n;n=0;if(n<256){return cast<u8>(v);}",
        "u32 v=n;if(v<256){n=300;return cast<u8>(n);}",
        "if(n>=256){return 0;}if(c){n=256;}return cast<u8>(n);",
        "if(n>=256){return 0;}if(c){n=256;}if(c){return cast<u8>(n);}",
        "if(n>=256){return 0;}if(c){n=256;}else{n=256;return cast<u8>(n);}",
    ):
        if not body.endswith(";"):
            body += "return 0;"
        yield "module casts;#terminates u8 f(u32 n,bool c){" + body + "}"

    for step in ("return last(b,i+3);", "return last(c,i+2);", "i=i+1;return last(b,i+2);",
                 "usize j=i;j=j+1;return last(b,j+2);", "auto v=view(b,0,i);return last(v,i+2);"):
        yield ("module suffix;" + HELPER + "#terminates u8 f(slice<u8> b,slice<u8> c,usize i){"
               "if(i>b.len || b.len-i<6){return 0;}" + step + "}")

    for body in (
        "enum T{A,B};#terminates void f(T x){if(x==T.A){x=T.B;#check(x==T.A);}}",
        "struct R{usize i;};#terminates u8 f(slice<u8> b,R r){usize x=0;"
        "while(x<b.len)#invariant(x<=b.len)#decreases(b.len-x){r=R{i:b.len};return b[r.i];}return 0;}",
        "#terminates Option<usize> g(usize n){return Some(n);}#terminates void f(usize n){"
        "while(n>0)#decreases(n){usize y=0;match(g(n)){Some(v)=>{y=v;}None=>{return;}}n=y;}}",
        "#terminates Option<usize> g(usize n){return Some(n);}#terminates void f(usize n){"
        "while(n>0)#decreases(n){match(g(n)){Some(v)=>{n=0;}None=>{return;}}n=n-1;}}",
        "#terminates void f(slice<u8> a){usize i=0;while(i<a.len)#invariant(i<=a.len)"
        "#decreases(a.len-i){auto v=view(a,i,a.len);u8 x=v[i];i=i+1;}}",
        "#terminates void f(slice<u8> a){usize i=0;while(i<a.len)#invariant(i<=a.len)"
        "#decreases(a.len-i){auto v=view(a,0,i);auto w=view(v,0,i+1);i=i+1;}}",
        "#terminates void f(slice<u8> a,usize p)#requires(a.len-p>=4){}",
        "#terminates void f(slice<u8> a,usize p)#requires(p<=a.len && a.len-p>=4 && a.len<4){}",
    ):
        yield "module invalid;" + body


check(LIB)
with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed json ") as folder:
    path, exe = Path(folder)/"check.c100", Path(folder)/"app"
    for name in ("tokens", "members", "encode", "pointer"):
        compare(ROOT / "examples" / f"json_{name}.c100", exe)
    path.write_text("\n".join(vectors()))
    compare(path, exe)
    path.write_text("module copies;\n" + HELPER + POSITIVE)
    compare(path, exe)
    for bad in unsafe():
        path.write_text(bad)
        check(path, reject=True)
    exe.write_bytes(b"previous")
    run(STAGES[2], "build", path, "-o", exe, status=1)
    assert exe.read_bytes() == b"previous"

print("Seed std.json examples, token vectors, branch snapshots, suffix bounds and rejection checks passed")
