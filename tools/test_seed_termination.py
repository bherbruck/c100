"""Cross-check loop-free termination obligations and fail-closed profile limits."""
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


with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed termination ") as tmp:
    work = Path(tmp)
    path, out = work / "main.c100", work / "app"

    def source(decl, body="return 0;"):
        path.write_text("module app;\n" + decl + "\ni32 main(){" + body + "}\n")

    # Exercise the real declarations independently of std import support.
    for name in ("math", "core", "slice"):
        raw = (ROOT / "std" / (name + ".c100")).read_text()
        copy = raw.replace("module std." + name + ";", "module sample_" + name + ";", 1)
        (work / ("sample_" + name + ".c100")).write_text(copy)
    path.write_text("""
module app;
import sample_core;
import sample_math;
import sample_slice;
i32 main(){
    const u8[3] bytes=[10,20,30];
    #check(sample_slice.is_empty(view(bytes,0,0)));
    #check(!sample_slice.is_empty(view(bytes,1,2)));
    #check(sample_core.select_u32(false,0,42)==42);
    #check(sample_math.clamp(-1,42,99)==42);
    #check(sample_math.midpoint(0,4294967295)==2147483647);
    return cast<i32>(sample_math.midpoint(40,44));
}
""")
    compare(path, out, 42)
    source("""
#terminates void root(){first();second();first();}
#terminates void first(){second();}
#terminates void second() #ensures(true){}
#terminates u32 caller(u32 x){if(x>0){return sub(x);}return 0;}
#terminates u32 sub(u32 x) #requires(x>0){return x-1;}
#terminates u32 delta(u32 a,u32 b) {
    if(a>b){if(a==0){return 0;}else{return a;}}
    #check(a<=b);
    return b-a;
}
""", "root();return cast<i32>(caller(delta(1,44)));")
    compare(path, out, 42)
    inc = ("#pure #terminates i32 inc(i32 x) #requires(x<2147483647) "
           "#ensures(result==x+1){return x+1;}")
    source(inc, "return inc(41);")
    compare(path, out, 42)
    source(inc, "return inc(2147483647);")
    compare(path, out, 101, b"T0004")

    midpoint = ("#terminates u32 m(u32 a,u32 b) #requires(a<=b) "
                "#ensures(a<=result && result<=b)")
    for decl in (
        # Facts from nested arms do not survive a join unless warranted.
        "#terminates void f(bool b){if(b){#check(b);}#check(b);}",
        "#terminates u32 f(u32 a,u32 b){if(a<=b){if(a==0){return 0;}}return b-a;}",
        "#terminates u32 f(u32 a,u32 b){if(a<=b){if(a==0){return 0;}else{return a;}}return b-a;}",
        "#terminates void f(bool b) #ensures(b){if(b){return;}}",
        "#terminates void f() #ensures(false){}",
        "#terminates bool f(bool b) #ensures(result==b){if(b){return false;}return true;}",
        "#terminates void f(){#check(false);}",
        # A false or trapping precondition is not a proof.
        "#terminates void f() #requires(false){}",
        "#terminates void f(i32 x) #requires(x==0) #requires(x==1){}",
        "#terminates void f(u32 a) #requires(a+1>a){}",
        "#terminates void f() #requires(1/0==0){}",
        "#terminates i32 f(i32 x) #requires(x>=0){return f(x);}",
        "#terminates i32 f(i32 x) #requires(x>=0){return g(x);}"
        "#terminates i32 g(i32 y) #requires(y>=0){return f(y);}",
        "#terminates void f(){if(false){f();}}",
        "#terminates void f(){while(true){}}",
        "#terminates i32 f(i32 x){return x;}#terminates i32 g(){auto ptr=f;return ptr(1);}",
        "#terminates i32 f(i32 x) #requires(x>0){return x;}#terminates i32 g(){return f(0);}",
        "#terminates i32 f(i32 x) #requires(x>0){return x;}#terminates i32 g(i32 a){return f(a);}",
        # Expressions at every executable position are safety obligations.
        "#terminates void f(){auto x=1/0;}",
        "#terminates void f(){if(1/0==1){return;}}",
        "#terminates i32 f(i32 x){return -x;}",
        "#terminates i32 f(i32 x){return x/-1;}",
        "#terminates i32 f(i32 x){return x+1;}",
        "#terminates i32 f(i32 x){return x;}#terminates i32 g(){return f(1/0);}",
        inc.replace("<214", "<=214"),
        inc.replace("return x+1;", "if(x==0){return x;}return x+1;"),
        midpoint + "{return b+(b-a)/2;}",
        midpoint + "{return a+(b-a)/0;}",
        midpoint.replace("a<=b", "b<=a") + "{return a+(b-a)/2;}",
        midpoint + "{return a+(b-a)/2;}#terminates u32 f(u32 x,u32 y) #requires(x<=y){return m(y,x);}",
    ):
        source(decl)
        check(path, "E0700")
    source("#terminates #terminates void f(){}")
    check(path, "E0100")
    source("#terminates i32 f(){return 1;}i32 g(){return 2;}void h(){auto x=f;x=g;}")
    check(path, "E0400")

    # Unsupported proofs must neither emit code nor replace a previous binary.
    for decl in (
        "#terminates void f(){while(false){}}",
        "i32 leaf(){return 1;}#terminates i32 f(){return leaf();}",
        "#terminates void f(){i32 x=0;x=1;}",
        "#terminates i32 f(i32 x){return cast<i32>(x);}",
    ):
        source(decl)
        check(path, stages=STAGES[:1])
        check(path, "E0700", STAGES[1:])
        out.write_bytes(b"previous")
        run(STAGES[2], "build", path, "-o", out, status=1)
        assert out.read_bytes() == b"previous"

    # A long acyclic graph can still exhaust the runtime frame budget.
    source("#terminates i32 f0(){return 42;}\n" + "".join(
        f"#terminates i32 f{i}(){{return f{i-1}();}}\n" for i in range(1, 520)
    ), "return f519();")
    check(path, "E0700", STAGES[:1])
    check(path, "E0700", STAGES[1:])

    source("#terminates i32 io_mode(){return 0;}", "return io_mode();")
    check(path)
    for cc in STAGES:
        p = run(cc, "build", path, "--host", "bootstrap/host.c", "-o", out, status=1)
        assert b"E0700" in p.stderr, (cc, p.stderr)

print("Seed loop-free termination, arithmetic, contract proofs, call graph and rejection checks passed")
