"""Compare fixed-size arrays and precise bounds traps across the interpreter and self-hosted stages."""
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
    assert len(units) == 1 and b"typedef struct{" in units.pop(), path
    for cc, opt in zip(STAGES[2:], ("0", "2")):
        run(cc, "build", path, "--opt", opt, "-o", out)
        native = run(out, status=status)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (native, vm)


LIB = """module lib.math;
pub type Buffer = u8[3];
pub type Shift = fn(u8[3] x)->Buffer #pure #requires(x.len==3) #ensures(result.len==x.len);
pub #pure u8[3] next(Buffer a) #requires(a.len==3) #ensures(result.len==a.len) {
    usize i=0;
    while(i<a.len) { a[i]=a[i]+1; i=i+1; }
    return a;
}
pub enum Kind {Count, Price};
pub struct Entry {Kind unit; i32 quantity;};
"""

APP = """module app;
import lib.math;
type Local=math.Buffer;
i32 main() {
    const Local a=[1,39,3];
    auto b=a;
    b[1]=b[1]+2;
    math.Shift f=math.next;
    u8[3] c=f(b);
    #check(a[1]==39 && b[1]==41);
    #check(f([1,2,254])[2]==255);
    math.Entry[2] rows=[
        math.Entry{unit:math.Kind.Count,quantity:1},
        math.Entry{unit:math.Kind.Price,quantity:3}
    ];
    auto copy=rows;
    rows[0].quantity=rows[1].quantity;
    #check(copy[0].quantity==1 && rows[0].quantity==3);
    rows[0]=rows[1];
    #check(rows[0].unit==math.Kind.Price);
    b=c;
    return cast<i32>(b[1]);
}
"""

SCOPES = """module scopes;
i32 main(){
    while([true,false][1]){return 1;}
    auto flags=[true,false];
    #check(flags.len==2 && flags[0] && !flags[1]);
    if(false){auto first=[1,2];#check(first[0]==1);}
    else {auto second=[3,4];#check(second[1]==4);}
    auto n=[0,42];
    #check(n[1]==42 || n[2]==0);
    #check(!(false && n[999]==1));
    i16 typed=-123;
    auto values=[-32768,typed,32767];
    #check(values[0]==-32768);
    u64[2] big=[18446744073709551615,42];
    #check(big[1]==42 && big[0]>big[1]);
    return n[1];
}
"""

with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed arrays ") as tmp:
    work = Path(tmp)
    path, out = work / "main.c100", work / "app"
    compare(ROOT / "examples/seed_arrays.c100", out)
    (work / "lib").mkdir()
    library = work / "lib/math.c100"
    library.write_text(LIB)
    path.write_text(APP)
    compare(path, out, 42)
    library.write_text(LIB.replace("a[i]=a[i]+1", "a[i]=a[a.len]+1"))
    compare(path, out, 101, b"T0006")
    library.write_text(LIB)
    path.write_text(SCOPES)
    compare(path, out, 42)

    items = ",".join(str(i) for i in range(256))
    path.write_text("module limit; i32 main(){u8[256] bytes=[" + items + "];"
                    "bytes[255]=42;#check(bytes.len==256);return cast<i32>(bytes[255]);}")
    compare(path, out, 42)

    # Two full literal tables once exhausted 1024 temporaries. Their
    # aggregate storage still counts, so four tables must be rejected.
    tables = [f"u64[256] tab{i}=[{items}];" for i in range(4)]
    path.write_text("module tables; i32 main(){" + "".join(tables[:2]) +
                    "u64[2] limits=[00042,18446744073709551615];"
                    "#check(limits[1]==18446744073709551615);"
                    "return cast<i32>(tab0[0]+tab1[1]+limits[0]-1);}")
    compare(path, out, 42)
    path.write_text("module tables; i32 main(){" + "".join(tables) + "return 0;}")
    check(path, "E0200", STAGES[1:])

    # Exercise the actual CRC tables and gzip algorithm without asking
    # the seed for the original module's wider termination proofs. Keep
    # every call, contract, invariant and bounds check in this fixture.
    source = (ROOT / "std/compress.c100").read_text().replace("module std.compress;", "module compress;")
    source = "\n".join(line for line in source.splitlines() if not line.strip().startswith("#decreases"))
    (work / "compress.c100").write_text(source.replace("#terminates", ""))
    app = (ROOT / "examples/compress.c100").read_text().replace("import std.compress;", "import compress;")
    path.write_text(app.replace("#terminates", ""))
    compare(path, out)

    # Evaluate the base before its index, then check the index before
    # producing a store value. Length queries still evaluate the base.
    for body, trap in [
        ("auto x=a[2];", b"T0006"),
        ("usize i=18446744073709551615; a[i]=1;", b"T0006"),
        ("a[a.len]=1/0;", b"T0006"),
        ("a[0-1]=0;", b"T0001"),
        ("auto x=a[1/0];", b"T0002"),
        ("auto x=[fail(),1/0][3];", b"T0003"),
        ("auto x=[1/0,fail()].len;", b"T0002"),
        ("auto x=[1/0,0][0-1];", b"T0002"),
    ]:
        path.write_text("module bad; i32 fail(){#check(false);return 0;}"
                        "i32 main(){auto a=[1,2];" + body + "return 0;}")
        compare(path, out, 101, trap)

    for body, code in [
        ("auto a=[];", "E0100"),
        ("auto a=[1,];", "E0100"),
        ("auto a=[1,true];", "E0400"),
        ("auto a=[true,1];", "E0400"),
        ("i32[0] a=[1];", "E0400"),
        ("i32[-1] a=[1];", "E0100"),
        ("auto a=[1,2];auto x=a[true];", "E0400"),
        ("auto a=[1,2];auto x=a[-1];", "E0400"),
        ("auto a=[1];i32 i=0;a[i]=2;", "E0400"),
        ("auto a=[1];auto x=a[18446744073709551616];", "E0401"),
        ("auto x=1;auto a=x[0];", "E0400"),
        ("const auto a=[1];a[0]=2;", "E0400"),
        ("auto a=[1,2];a.len=0;", "E0400"),
        ("i32[1] a=[1,2];", "E0400"),
        ("u8[2] a=[1,256];", "E0401"),
        ("u64[1] a=[18446744073709551616];", "E0401"),
        ("i8[1] a=[128];", "E0401"),
        ("bool[2] a=[1,0];", "E0400"),
        ("auto a=[1];auto b=[2,3];a=b;", "E0400"),
        ("auto a=[1];#check(a==a);", "E0400"),
        ("auto a=[1];auto b=a.wrong;", "E0400"),
        ("auto a=[1,2];u8[2] b=a;", "E0400"),
        ("auto a=cast<i32>([1]);", "E0400"),
    ]:
        path.write_text("module demo; i32 main(){" + body + "return 0;}")
        check(path, code)

    for decl, code in [
        ("type A=i32[0];", "E0400"),
        ("type A=void[1];", "E0400"),
        ("type A=i32[18446744073709551615];", "E0400"),
        ("type A=i32[18446744073709551616];", "E0401"),
        ("const i32[1] A=[1];", "E0400"),
        ("i32 f(i32[2] a) #requires(a[0]==1){return 0;}", "E0400"),
        ("i32 f() #requires([1].len==1){return 0;}", "E0400"),
        ("type Fn=fn(i32[2])->i32; i32 f(i32[3] a){return 0;} void g(){Fn s=f;}", "E0400"),
        ("type Fn=fn(u8[2])->i32; #pure i32 f(Fn s){return s([1,2]);}", "E0600"),
    ]:
        path.write_text("module demo; " + decl + " i32 main(){return 0;}")
        check(path, code)

    # These representations are outside the bounded seed profile.
    for decl in [
        "type A=i32[257];",
        "struct Pair{i32 x;i32 y;};type A=Pair[129];",
        "type A=i32[1];type B=A[2];",
        "type Fn=fn(i32)->i32;type Callbacks=Fn[2];",
        "void f(){auto nested=[[1],[2]];}",
    ]:
        path.write_text("module demo; " + decl + " i32 main(){return 0;}")
        check(path, stages=STAGES[:1])
        check(path, "E0200", STAGES[1:])
        out.write_bytes(b"previous output")
        run(STAGES[2], "build", path, "-o", out, status=1)
        assert out.read_bytes() == b"previous output"
print("Seed fixed arrays, bounds traps, aliases, value copies and diagnostics passed")
