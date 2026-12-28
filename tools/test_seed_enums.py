"""Compare nominal enum identity, imports and contracts across all four stages."""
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


def check(path, code=None):
    results = set()
    for cc in STAGES:
        data = json.loads(run(cc, "check", path, "--json", status=int(bool(code))).stdout)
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
    unit = units.pop()
    assert b"uint32_t " in unit, unit[:300]
    for cc, opt in zip(STAGES[2:], ("0", "2")):
        run(cc, "build", path, "--opt", opt, "-o", out)
        native = run(out, status=status)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (native, vm)
    return unit


PALETTE = """module lib.palette;
pub enum Color { Red, Green, Blue };
enum Private { Red };
pub type Shade=Color;
pub const Color FIRST=Shade.Red;
pub type Map=fn(Color x)->Shade #pure #requires(x!=Color.Blue) #ensures(result!=x);
pub #pure Color next(Color n) #requires(n!=Color.Blue) #ensures(result!=n) {
    if(n==Color.Red){return Color.Green;}
    return Color.Blue;
}
"""

APP = """module demo;
import lib.palette;
type Choice=Middle;
type Middle=palette.Color;
type Map=fn(palette.Color x, bool pick, palette.Shade y)->palette.Color #pure
    #ensures(result==x || result==y);
#pure palette.Color select(palette.Shade a,bool yes,palette.Color b)
    #ensures(result==a || result==b) {
    if(yes){return a;}return b;
}
const palette.Color FINAL=palette.Shade.Blue;
i32 main(){
    palette.Map f=palette.next;
    palette.Color n=f(palette.FIRST);
    #check(n==Choice.Green);
    n=f(n);
    #check(n==FINAL && n!=palette.Color.Red);
    Map g=select;
    const auto x=g(n,false,palette.Color.Green);
    #check(x==Choice.Green);
    return 42;
}
"""

FORWARD = """module forward;
type Transform=fn(Mode m)->Mode #pure #ensures(result!=m);
type Count=i32;
type Mode=State;
const Mode INITIAL=State.Start;
#pure State step(Mode current) #ensures(result!=current) {
    if(current==Mode.Start) {current=State.Stop;} else {current=Mode.Start;}
    return current;
}
#pure State repeat(Transform f, Count n, State x) {
    if(n==0){return x;}
    return repeat(f,n-1,f(x));
}
enum State {Start,Stop};
i32 main(){
    const Mode end=repeat(step,3,INITIAL);
    #check(end==State.Stop);
    return 0;
}
"""

with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed enums ") as tmp:
    work = Path(tmp)
    path, out = work / "main.c100", work / "app"
    compare(ROOT / "examples/seed_enums.c100", out)
    path.write_text(FORWARD)
    compare(path, out)

    # More than a byte of ordinal space and two members with the same low byte.
    names = ",".join(f"V{i}" for i in range(257))
    path.write_text("module wide;enum E{" + names + "};const E TOP=E.V256;"
                    "i32 main(){#check(TOP!=E.V0 && TOP==E.V256);return 0;}")
    assert b"=256;" in compare(path, out)

    (work / "lib").mkdir()
    palette = work / "lib/palette.c100"
    palette.write_text(PALETTE)
    path.write_text(APP)
    compare(path, out, 42)
    path.write_text(APP.replace("f(palette.FIRST)", "f(FINAL)"))
    compare(path, out, 101, b"T0004")
    path.write_text(APP)
    palette.write_text(PALETTE.replace("return Color.Green;", "return n;"))
    compare(path, out, 101, b"T0005")
    palette.write_text(PALETTE.replace("Green, Blue", "Green, Green"))
    check(path, "E0302")
    palette.write_text(PALETTE)

    for body, code in [
        ("auto x=palette.Private.Red;", "E0301"),
        ("palette.Private x=palette.Private.Red;", "E0301"),
        ("auto x=palette.Color.Purple;", "E0301"),
        ("auto x=palette.Color.Red.Blue;", "E0400"),
        ("Color x=palette.Color.Red;", "E0400"),
        ("auto x=palette.next(Color.Red);", "E0400"),
        ("#check(Color.Red==palette.Color.Red);", "E0400"),
    ]:
        path.write_text("module demo; import lib.palette; enum Color {Red,Green,Blue};"
                        "i32 main(){" + body + "return 0;}")
        check(path, code)

    for body in [
        "E x=0;", "E x=F.A;", "E x=E;", "E x=E.A; x=F.B;", "E x=E.A; E y=x.B;",
        "E x=E.A; auto v=x+E.A;", "#check(E.A<E.B);", "#check(E.A==0);",
        "#check(1==E.A);", "i32 x=cast<i32>(E.A);", "E x=cast<E>(0);",
        "E x=cast<E>(E.B);", "auto x=-E.A;", "auto y=E.A();", "if(E.A){}",
    ]:
        path.write_text("module demo; enum E{A,B}; enum F{A,B}; i32 main(){" +
                        body + "return 0;}")
        check(path, "E0400")

    for decl, code in [
        ("enum E {};", "E0100"),
        ("enum E{A,};", "E0100"),
        ("enum E{A=1};", "E0100"),
        ("enum E{A,B,A};", "E0302"),
        ("pub enum E{A}; pub enum E{B};", "E0302"),
        ("type A=B; type B=A;", "E0400"),
        ("enum E{A}; const i32 x=E.A;", "E0400"),
        ("enum E{A}; enum F{A}; const E x=F.A;", "E0400"),
        ("enum E{A}; type Fn=fn(E)->E; #pure E apply(Fn f,E x){return f(x);}", "E0600"),
        ("enum E{A}; enum F{A}; type Fn=fn(E)->E; F f(F x){return x;}"
         "void g(){Fn y=f;}", "E0400"),
        ("enum E{A}; type T=E; type Fn=fn(E x)->E #requires(x!=E.A);"
         "E f(E x) #requires(x!=T.A){return x;} void g(){Fn y=f;}", "E0400"),
    ]:
        path.write_text("module demo; " + decl + " i32 main(){return 0;}")
        check(path, code)

    for stub in ["E io_mode(){return E.A;}", "i32 io_read(E arg){return 0;}"]:
        path.write_text("module demo; enum E{A}; " + stub + " i32 main(){return 0;}")
        out.write_bytes(b"previous output")
        for cc in STAGES:
            p = run(cc, "build", path, "--host", "bootstrap/host.c", "-o", out, status=1)
            assert b"E0700" in p.stderr and out.read_bytes() == b"previous output", p
print("Seed nominal enums, member ordinals, aliases, imports, guards and diagnostics passed")
