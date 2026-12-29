"""Verify direct helper calls, fallible UTF-8 decoding and position loops."""
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=30)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def check(path, code=None, stages=STAGES):
    results = set()
    for cc in stages:
        p = run(cc, "check", path, "--json", status=int(bool(code)))
        data = json.loads(p.stdout)
        assert data["ok"] == (not code), data
        if code:
            d = data["diagnostics"][0]
            assert d["code"] == code, (cc, path.read_text(), d)
            results.add((data["revision"], d["file"], d["start"], d["end"]))
        else:
            results.add(data["revision"])
    assert len(results) == 1, (path.read_text(), results)


def compare(path, out, status=0, trap=None):
    check(path)
    vm = run(STAGES[0], "run", path, status=status)
    if trap:
        assert trap in vm.stderr, vm
    units = {run(cc, "emit-c", path).stdout for cc in STAGES[1:]}
    assert len(units) == 1, path
    for cc, opt in zip(STAGES[2:], ("0", "2")):
        run(cc, "build", path, "--opt", opt, "-o", out)
        native = run(out, status=status)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (native, vm)


UTF = ROOT / "std/utf8.c100"
POS = ROOT / "std/position.c100"
check(UTF)
check(POS)

with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed unicode ") as tmp:
    path = Path(tmp) / "app.c100"
    out = Path(tmp) / "app"
    compare(ROOT / "examples/unicode.c100", out)
    compare(ROOT / "examples/positions.c100", out)

    # Direct helper calls may propagate errors with no enclosing postcondition.
    # Struct fields and all match arms remain independent proof obligations.
    path.write_text("""
module probes;
import std.utf8;
import std.position;
struct Byte { u8 value; };
#terminates Option<Byte> load(slice<u8> src) {
    if(src.len<1){return None;}
    return Some(Byte{value:src[0]});
}
#terminates Option<u8> first(slice<u8> src) {
    Byte item=load(src)?;
    return Some(item.value);
}
#terminates i32 check_first(slice<u8> src) {
    match(first(src)){
        Some(v)=>{if(v==42){return 42;}return -1;}
        None=>{return 0;}
    }
}
i32 main(){
    u8[4] raw=[42,237,160,128];
    auto data=view(raw,0,raw.len);
    #check(check_first(view(data,0,0))==0);
    match(utf8.validate(data)){
        Ok(count)=>{return 1;}
        Err(code)=>{#check(code==utf8.Utf8Error.Surrogate);}
    }
    match(position.position_at(data,0)){
        Ok(point)=>{return 2;}
        Err(code)=>{#check(code==position.PositionError.InvalidUtf8);}
    }
    // Multiple ASCII runs after 2-, 3- and 4-byte scalars, then a
    // continuation error. The decoder must stop at the view boundary.
    u8[17] mix=[65,194,162,65,66,226,130,172,67,240,159,152,128,68,69,194,127];
    match(utf8.validate(view(mix,0,15))){
        Ok(n)=>{#check(n==9);}
        Err(code)=>{return 3;}
    }
    match(utf8.validate(view(mix,0,16))){
        Ok(n)=>{return 4;}
        Err(code)=>{#check(code==utf8.Utf8Error.Truncated);}
    }
    match(utf8.validate(view(mix,0,17))){
        Ok(n)=>{return 5;}
        Err(code)=>{#check(code==utf8.Utf8Error.InvalidContinuation);}
    }
    return check_first(data);
}
""")
    compare(path, out, 42)

    def mutate(src, old, new):
        module = "module std." + src.stem + ";"
        original = src.read_text().replace(module, "module probe;")
        assert old in original
        path.write_text(original.replace(old, new, 1))
        check(path, "E0700")

    for old, new in (
        ("byte < 128 ||", "byte < 127 ||"),
        ("byte < 128 ||", "byte < 128 &&"),
        ("byte - 128", "byte - 129"),
        ("available < 1", "available < 0"),
        ("available < 2", "available < 1"),
        ("available < 4", "available < 3"),
        ("offset + 4", "offset + 5"),
        ("lead - 224", "lead - 225"),
        ("lead - 240", "lead - 241"),
        ("offset + 2];", "offset + 3];"),
        ("third < 128 ||", "third < 127 ||"),
        ("third - 128", "third - 129"),
        ("fourth < 128 ||", "fourth < 127 ||"),
        ("fourth - 128", "fourth - 129"),
        ("usize i = start + 1;", "usize i = start + 2;"),
        ("i < bytes.len &&", "i <= bytes.len &&"),
        ("count = end - (offset - count)", "count = end - (count - offset)"),
        ("next <= offset", "next < offset"),
        ("next <= offset ||", "next <= offset &&"),
        ("offset = next;", "offset = offset;"),
        ("count = count + 1;", "count=count+1;count=count+1;"),
        ("scalar.next;", "scalar.next+1;"),
        ("value: value,", "value: 1/0,"),
        ("decode(slice<u8> bytes, usize offset) {",
         "decode(slice<u8> bytes, usize offset) #requires(offset>0) {"),
        ("decode(slice<u8> bytes, usize offset) {",
         "decode(slice<u8> bytes, usize offset) #ensures(false) {"),
    ):
        mutate(UTF, old, new)

    for old, new in (
        ("1 <= result", "0 <= result"),
        ("return 1;", "return 0;"),
        ("if (text.len - i < n)", "if (text.len - i < 1)"),
        ("if (text.len - i < n)", "if (text.len - i > n)"),
        ("i + 1 < text.len", "i + 1 <= text.len"),
        ("text[i + 1]", "text[i + 2]"),
        ("&& text[i + 1]", "|| text[i + 1]"),
        ("i = i + n;", "i = i;"),
        ("i = i + n;", "i = i + 1;"),
        ("character = character + 2;", "character = character + 5;"),
        ("if (n == 4)", "if (n == 1)"),
        ("line = line + 1;", "line = line + 2;"),
        ("width(u8 lead)", "width(u8 lead) #requires(lead>0)"),
        ("line: point.line", "line: point.line + 1"),
    ):
        mutate(POS, old, new)

    option = "#terminates Option<u8> g(){return None;}"
    for body in (
        "#terminates Result<u8,u8> read(u8 x)#requires(x>0){return Ok(x);}"
        "#terminates Result<u8,u8> f(u8 x){return Ok(read(x)?);}",
        option + "#terminates Option<u8> f() #ensures(false){return Some(g()?);}",
        option + "#terminates void f(){match(g()){Some(x)=>{} None=>{#check(false);}}}",
        "#terminates Option<u8> h(){return Some(2);}"
        "#terminates void f(){match(h()){Some(x)=>{#check(false);} None=>{}}}",
        option + "#terminates u32 f(u32 i){match(g()){Some(x)=>{if(i<1){return 0;}}"
        "None=>{return i-1;}}return 0;}",
        option + "#terminates u32 f(u32 i){match(g()){Some(x)=>{if(i<1){return 0;}}"
        "None=>{}}return i-1;}",
        "#terminates void f(u32 n){while(n>0)#decreases(n){g(n);n=n-1;}}"
        "#terminates void g(u32 n)#requires(n==0){}",
        "#terminates void f(u32 n){while(n>0)#decreases(n){g();n=n-1;}}"
        "#terminates void g()#requires(false){}",
        "#terminates void f(u32 n){while(n>0)#decreases(n){f(n);n=n-1;}}",
        "#terminates void f(){u8[3] a=[1,2,3];auto b=view(a,0,2);auto c=view(b,0,3);}",
        "#terminates void f(){u8[3] a=[1,2,3];auto b=view(a,1,a.len);auto c=view(b,0,3);}",
    ):
        path.write_text("module invalid;" + body)
        check(path, "E0700")

    # A success-only proof is insufficient when ? can leave via a second exit.
    path.write_text("module limited;" + option +
                    "#terminates Option<u8> f() #ensures(true){return Some(g()?);}")
    check(path)
    path.write_text(path.read_text().replace("#ensures(true)", "#ensures(false)"))
    check(path, "E0700")
    out.write_bytes(b"previous")
    run(STAGES[2], "build", path, "-o", out, status=1)
    assert out.read_bytes() == b"previous"

print("Seed UTF-8, positions, match arms, checked propagation and guarded strides passed")
