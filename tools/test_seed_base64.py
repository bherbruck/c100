"""Exercise guarded unsigned sums, partial writes and the complete Base64 module."""
import json
from pathlib import Path
import subprocess
import tempfile
from test_base64 import RFC, lengths

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=30)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def check(path, error=False, stages=STAGES):
    results = set()
    for cc in stages:
        p = run(cc, "check", path, "--json", status=int(error))
        data = json.loads(p.stdout)
        assert data["ok"] != error, data
        if error:
            d = data["diagnostics"][0]
            assert d["code"] == "E0700", (cc, path.read_text(), d)
            results.add((data["revision"], d["file"], d["start"], d["end"]))
        else:
            results.add(data["revision"])
    assert len(results) == 1, (path.read_text(), results)


def compare(path, out):
    check(path)
    vm = run(STAGES[0], "run", path)
    units = {run(cc, "emit-c", path).stdout for cc in STAGES[1:]}
    assert len(units) == 1, path
    for cc, opt in zip(STAGES[2:], ("0", "2")):
        run(cc, "build", path, "--opt", opt, "-o", out)
        native = run(out)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (native, vm)


def cases():
    # Keep sentinels on both sides of each checked destination. Use
    # nonempty storage even when the passed slice has length zero.
    yield "module cases; import std.base64; import std.mem; i32 main(){"
    for raw, text in RFC:
        for data, result, op in ((raw, text, "encode"), (text, raw, "decode")):
            yield f"{{ u8[{len(data)+1}] data={list(data)+[0]};"
            yield f"u8[{len(result)+1}] expected={list(result)+[0]};"
            yield f"u8[{len(result)+2}] dst={[165]*(len(result)+2)};"
            yield f"match(base64.{op}(view(data,0,{len(data)}),view_mut(dst,1,{len(result)+1}))){{"
            yield f"Ok(n)=>{{#check(n=={len(result)});}} Err(e)=>{{return 1;}} }}"
            yield f"#check(mem.equal(view(dst,1,{len(result)+1}),view(expected,0,{len(result)})));"
            yield f"#check(dst[0]==165 && dst[{len(result)+1}]==165); }}"
    yield "return 0;}"


LIB = ROOT / "std/base64.c100"
check(LIB)
with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed b64 ") as tmp:
    path = Path(tmp) / "app.c100"
    out = Path(tmp) / "app"
    compare(ROOT / "examples/base64.c100", out)
    for program in (lengths(), "\n".join(cases())):
        path.write_text(program)
        compare(path, out)

    # The same arithmetic must work with a narrower declared type,
    # renamed helpers, swapped addition operands and a smaller ceiling.
    path.write_text("""
module small;
const u16 TOP=65535;
#terminates u16 combine(u16 x, u16 y) {
    if (y > TOP-x) { return 0; }
    return y+x;
}
#terminates u8 shift(u8 x) {
    if (x >= 16 && x <= 32) { return 223+x; }
    if (x > 32) { return x-31; }
    return 0;
}
#terminates bool fits(slice<u8> b, usize at) {
    return at <= b.len && b.len-at >= 1 && b[at] != 0;
}
i32 main(){
    #check(combine(65535,1)==0);
    #check(combine(255,65280)==65535);
    #check(shift(32)==255 && shift(33)==2);
    u8[1] data=[255];
    #check(fits(view(data,0,1),0));
    #check(!fits(view(data,0,1),18446744073709551615));
    return 0;
}
""")
    compare(path, out)

    code = LIB.read_text().replace("module std.base64;", "module altered;")
    for old, new in (
        ("18446744073709551615", "18446744073709551614"),
        ("MAX_SIZE - n", "MAX_SIZE - 1"),
        ("n > MAX_SIZE", "n < MAX_SIZE"),
        ("if (length < 1)", "if (length < 0)"),
        ("65 + index", "231 + index"),
        ("index - 4", "index - 53"),
        ("c >= 97 && c <= 122", "c >= 70 && c <= 122"),
        ("c >= 48 && c <= 57", "c >= 48 || c <= 57"),
        ("c + 4", "c + 199"),
        ("bytes.len - at < 3", "bytes.len - at < 2"),
        ("at > text.len ||", "at > text.len &&"),
        ("text.len - at < 4", "text.len - at < 3"),
        ("text[at + 3]", "text[at + 4]"),
        ("out.len - pos < 4", "out.len - pos < 3"),
        ("out[pos + 3]", "out[pos + 4]"),
        ("i = i + count;", "i = i + 2;"),
        ("pos = pos + 4;", "pos = pos + 5;"),
        ("text.len % 4", "text.len % 0"),
        ("text.len - i < 4", "text.len - i < 3"),
        ("width > 3", "width > 5"),
        ("length = length + width;", "length = length + width;length=length+width;"),
        ("width > out.len - pos", "width < out.len - pos"),
        ("width >= 2", "width >= 1"),
        ("width == 3", "width == 2"),
        ("out[pos + 2] = group.c; }", "out[pos + 3] = group.c; }"),
        ("out[pos + 2] = group.c; }", "out[pos + 2] = group.c/0; }"),
    ):
        assert old in code
        path.write_text(code.replace(old, new, 1))
        check(path, True)

    for decl in (
        "u8 f(u8 n){if(n>254-n){return 0;}return n+n;}",
        "u8 f(u8 x,u8 y){if(x>255-y){return 0;}return x+x;}",
        "u8 f(u8 x,u8 y){if(x>255-y){return 0;}y=255;return x+y;}",
        "u8 f(u8 x,u8 y){if(x>255-y){return 0;}x=255;return x+y;}",
        "u8 f(u8 x,u8 y){if(x<=255-y || y==255){return x+y;}return 0;}",
        "u8 f(u8 x,u8 y){if(x>255-y && y==1){return 0;}return x+y;}",
        "bool f(slice<u8> b,usize i){return i<=b.len || b.len-i>=1;}",
        "bool f(slice<u8> b,usize i){return i>b.len && b.len-i>=1;}",
        "u8 f(slice<u8> b,usize i){if(i<b.len && b[i]>0){}return b[i];}",
        "u8 f(slice<u8> b,usize i){if(i>b.len || b.len-i<1){}return b[i];}",
        "u8 f(u8 x){if(x<5 && x>=0){return 252+x;}return 0;}",
        "u8 f(u8 x){if(x>=15 && x<21){return x-16;}return 0;}",
    ):
        path.write_text("module invalid;#terminates " + decl)
        check(path, True)

    loop = """
module stride;
#terminates void f(slice_mut<u8> b, usize width, bool write){
    usize i=0;
    while(i<b.len)#invariant(i<=b.len)#decreases(b.len-i){
        if(width<2 || width>b.len-i){return;}
        if(write){b[i+1]=1;}
        i=i+width;
    }
}
"""
    path.write_text(loop)
    check(path)
    for body in (
        "if(write){b[i+width]=1;}",
        "if(write){b[i+2]=1;}",
        "if(write){b[i+1]=b[i+width];}",
        "if(write){i=i+width;}",
        "if(write){b[i]=255;}b[i]=b[i]+1;",
        "u8 old=b[i];if(old<255){if(write){b[i]=255;}b[i]=b[i]+1;}",
    ):
        path.write_text(loop.replace("if(write){b[i+1]=1;}", body))
        check(path, True)
    out.write_bytes(b"previous")
    run(STAGES[2], "build", path, "-o", out, status=1)
    assert out.read_bytes() == b"previous"

print("Seed Base64 vectors, exact lengths, guarded sums and conditional stores passed")
