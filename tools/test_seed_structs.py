"""Compare scalar-field structs across the interpreter and self-hosted stages."""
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


LIB = """module lib.points;
pub type Shift=fn(P)->Point #pure;
pub type P=Point;
struct Hidden { i32 x; };
pub struct Point { Axis axis; Width x; bool active; i64 offset; };
pub type Width=u8;
pub enum Axis { X, Y };
pub #pure P shift(Point p) {
    p.x=p.x+1;
    p.active=!p.active;
    return p;
}
"""

APP = """module demo;
import lib.points;
type Position=points.P;
#pure Position repeat(points.Shift f, Position p, i32 n) {
    if(n==0){return p;}
    return repeat(f,f(p),n-1);
}
i32 main(){
    const auto start=points.Point{axis:points.Axis.X,x:39,active:false,offset:-9223372036854775808};
    points.P finish=repeat(points.shift,start,3);
    #check(finish.x==42 && finish.active);
    #check(start.x==39 && !start.active);
    #check(finish.offset==start.offset && finish.axis==points.Axis.X);
    finish.axis=points.Axis.Y;
    auto copy=finish;
    finish=Position{axis:points.Axis.X,x:0,active:true,offset:0};
    #check(copy.axis==points.Axis.Y && finish.x==0);
    return cast<i32>(copy.x);
}
"""

EMPTY = """module markers;
struct Marker {};
Marker id(Marker x){ return x; }
struct Data { u64 result; usize len; };
i32 main(){
    auto m=Marker{};
    m=id(m);
    const Data d=Data{result:18446744073709551615,len:42};
    #check(d.result==18446744073709551615);
    return cast<i32>(d.len);
}
"""

ORDER = """module order;
struct Pair { i32 first; i32 second; };
i32 explode() { return 1/0; }
i32 fail() { #check(false); return 0; }
i32 main() { return Pair{first:explode(),second:fail()}.first; }
"""

with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed structs ") as tmp:
    work = Path(tmp)
    path, out = work / "main.c100", work / "app"
    compare(ROOT / "examples/seed_structs.c100", out)
    (work / "lib").mkdir()
    library = work / "lib/points.c100"
    library.write_text(LIB)
    path.write_text(APP)
    compare(path, out, 42)
    path.write_text(APP.replace("x:39", "x:255"))
    compare(path, out, 101, b"T0001")
    path.write_text(EMPTY)
    compare(path, out, 42)
    path.write_text(ORDER)
    compare(path, out, 101, b"T0002")
    path.write_text(ORDER.replace("first:explode(),second:fail()", "first:fail(),second:explode()"))
    compare(path, out, 101, b"T0003")

    path.write_text("module demo; import lib.points; i32 main(){auto p=points.Hidden{x:0};return 0;}")
    check(path, "E0301")
    path.write_text(APP)
    library.write_text(LIB.replace("bool active;", "bool axis;"))
    check(path, "E0302")

    for body, code in [
        ("auto s=S{x:1};", "E0400"),
        ("auto s=S{y:true,x:1};", "E0400"),
        ("auto s=S{x:1,x:1};", "E0400"),
        ("auto s=S{x:true,y:true};", "E0400"),
        ("auto s=S{x:1,y:true,z:0};", "E0400"),
        ("auto s=S{x:1,y:true,};", "E0100"),
        ("auto s=S{x:1,y:true}.z;", "E0301"),
        ("const auto s=S{x:1,y:true};s.x=2;", "E0400"),
        ("S{x:1,y:true}.x=2;", "E0400"),
        ("S a=T{x:1,y:true};", "E0400"),
        ("S s=S{x:1,y:true};#check(s==s);", "E0400"),
        ("S s=S{x:1,y:true};s.y=1;", "E0400"),
        ("auto x=Missing{x:1};", "E0301"),
        ("auto x=S.x;", "E0400"),
        ("auto x=S;", "E0400"),
        ("auto x=1;auto t=x{};", "E0400"),
    ]:
        path.write_text("module demo; struct S{i32 x;bool y;};struct T{i32 x;bool y;};"
                        "i32 main(){" + body + "return 0;}")
        check(path, code)

    for decl, code in [
        ("struct S{i32 x;bool x;};", "E0302"),
        ("struct S{void x;};", "E0400"),
        ("struct S{S item;};", "E0400"),
        ("struct S{u8 x;}; const S a=S{x:0};", "E0400"),
        ("struct S{u8 x;}; void f(){auto p=S{x:256};}", "E0401"),
        ("struct S{i32 x;}; i32 f(S s) #requires(s.x>0){return 0;}", "E0400"),
        ("struct S{i32 x;}; S f() #ensures(result.x==0){return S{x:0};}", "E0400"),
        ("struct S{i32 x;}; i32 f() #requires(S{x:1}.x==1){return 0;}", "E0400"),
        ("struct S{i32 x;}; type Fn=fn(S)->S; #pure S f(Fn g,S x){return g(x);}", "E0600"),
        ("struct S{i32 x;}; struct T{i32 x;}; type Fn=fn(S)->S; T id(T x){return x;}"
         "void f(){Fn p=id;}", "E0400"),
    ]:
        path.write_text("module demo; " + decl + " i32 main(){return 0;}")
        check(path, code)

    callbacks = "type Fn=fn(i32)->i32; struct S{Fn[256] a;Fn[256] b;Fn[256] c;Fn[256] d;};"
    path.write_text("module demo; " + callbacks + " i32 main(){return 0;}")
    compare(path, out)

    # Deliberate seed limits. Stage zero accepts both declarations.
    for decl in [
        callbacks + "void take(S x){}",
        "struct S{" + "".join(f"u8 f{i};" for i in range(65)) + "};",
    ]:
        path.write_text("module demo; " + decl + " i32 main(){return 0;}")
        check(path, stages=STAGES[:1])
        check(path, "E0200", STAGES[1:])
        out.write_bytes(b"previous output")
        run(STAGES[2], "build", path, "-o", out, status=1)
        assert out.read_bytes() == b"previous output"

print("Seed scalar-field structs, copy semantics, callback calls, evaluation order and diagnostics passed")
