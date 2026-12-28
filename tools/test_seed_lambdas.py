"""Differential tests for captureless lambdas in the self-hosted profile."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]
NO_TOOLS = dict(os.environ, PATH="", C100_CLANG="/no/such/compiler")


def run(*cmd, status=0, env=None):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=30, env=env)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p.stdout, p.stderr


def check(src, code=None, stages=STAGES):
    answers = set()
    for cc in stages:
        data, _ = run(cc, "check", src, "--json", status=int(bool(code)), env=NO_TOOLS)
        answer = json.loads(data)
        assert answer["ok"] == (not code), (src.read_text(), answer)
        if code:
            d = answer["diagnostics"][0]
            assert d["code"] == code, (cc, src.read_text(), d)
            answers.add((answer["revision"], d["file"], d["start"], d["end"]))
        else:
            answers.add(answer["revision"])
    assert len(answers) == 1, (src.read_text(), answers)


def compare(src, exe, text, status=42, trap=None):
    src.write_text(text)
    check(src)
    expected = run(STAGES[0], "run", src, status=status)
    if trap:
        assert expected[1].startswith(trap), expected
    units = {run(cc, "emit-c", src, env=NO_TOOLS)[0] for cc in STAGES[1:]}
    assert len(units) == 1, src.read_text()
    for cc in STAGES:
        for opt in ("0", "2"):
            run(cc, "build", src, "-o", exe, "--opt", opt)
            assert run(exe, status=status) == expected, (cc, opt, text)


BASE = """module demo;
type Op = fn(i32) -> i32;
type Pure = fn(i32) -> i32 #pure;
type Guard = fn(i32 x) -> i32 #requires(x>0);
i32 inc(i32 n) { return n+1; }
"""

SLOTS = BASE + """
struct Methods { Op[2] table; };
Op factory(bool flag){
    if(flag){return fn(i32 x)->i32{return inc(x);};}
    return fn(i32 y)->i32{return 2*y;};
}
i32 main(){
    auto f=fn(i32 x)->i32{return x;};
    auto copy=f;
    f=factory(false);
    #check(copy(42)==42 && f(21)==42);
    auto m=Methods{table:[factory(true),fn(i32 y)->i32{return y*2;}]};
    #check(m.table[1](21)==42);
    #check(fn(Op step,i32 arg)->i32{return step(arg);}(m.table[0],41)==42);
    return fn()->Op{return fn(i32 z)->i32{return inc(z);};}()(41);
}
"""

LIB = """module helper;
pub type Step = fn(i32)->i32 #pure;
const i32 K=2;
pub Step get(){ return fn(i32 n)->i32{return n+K;}; }
pub T wrap<T>(T arg){return fn(T value)->T{return id::<T>(value);}(arg);}
T id<T>(T arg){return arg;}
pub #pure i32 apply(Step f){return f(40);}
"""

CLIENT = """module client;
import helper;
const i32 K=7;
struct Pair { u8 a; u8 b; };
#pure i32 main(){
    // Creating an effectful function value does not run its body.
    auto unused=fn()->i32{auto ptr=helper.get;return ptr()(40);};
    auto p=helper.wrap::<Pair>(Pair{a:41,b:42});
    #check(p.b==helper.wrap::<u8>(42));
    #check(helper.get()(40)==42);
    #check(helper.apply(fn(i32 x)->i32{return x+2;})==42);
    return fn(helper.Step step)->i32{return step(40);}(helper.get());
}
"""

LOANS = """module loans;
i32 main(){
    u8[2] a=[1,2];
    auto v=view(a,0,2);
    #check(v[0]==1);
    a[0]=40;
    // This local is independent of the caller's last use of v.
    auto change=fn(slice_mut<u8> dst)->void{
        u8 v=2;
        dst[0]=dst[0]+v;
    };
    change(view_mut(a,0,2));
    auto identity=fn(u8[2] data)->u8[2]{return data;};
    #check(identity(a)[0]==42);
    return fn(slice<u8> data)->i32{return cast<i32>(data[0]);}(view(a,0,2));
}
"""

PROOFS = """module proofs;
#terminates i32 value(){
    auto unused=fn()->i32{return 1/0;};
    return 42;
}
i32 main(){
    auto f=fn(u32 n)->u32{
        if(n==0){return 0;}
        #prove(n==n);
        return n-1;
    };
    #check(f(43)==42);
    #check(true || fn()->bool{#check(false);return false;}());
    return value();
}
"""

INVALID = {
    "E0100": [
        "auto f=fn(i32)->i32{return 42;};",
        "auto f=fn(i32 n)->i32 #pure {return n;};",
        "auto f=fn[]()->i32{return 42;};",
    ],
    "E0301": [
        "i32 x=0;auto f=fn(i32 y)->i32{return x;};",
        "auto f=fn(i32 n)->i32{return f(n);};",
        "auto f=fn(i32 n)->i32{return fn()->i32{return n;}();};",
        "#check(true || fn()->bool{return missing;}());",
    ],
    "E0302": [
        "auto f=fn(i32 x,i32 x)->i32{return x;};",
        "auto f=fn(i32 inc)->i32{return 2;};",
        "i32 x=0;auto f=fn(i32 x)->i32{return x;};",
        "auto f=fn(i32 n)->i32{return fn(i32 n)->i32{return n;}(1);};",
    ],
    "E0400": [
        "auto f=fn(i32 x)->i32{return true;};",
        "auto f=fn(i32 x)->i32{if(x>0){return x;}};",
        "auto f=fn(i32 x)->i32{return x;};auto bad=f(false);",
        "auto f=fn(i32 x)->i32{return x;}();",
        "auto f=fn(void x)->void{};",
        "Op f=fn(bool x)->i32{return 2;};",
        "Guard f=fn(i32 x)->i32{return x;};",
        "auto f=fn(i32 n)->i32{return n;}; Pure g=f;",
        "auto f=fn(slice<u8> v)->void{v[0]=1;};",
        "while(true){fn()->void{break;}();}",
        "while(true){fn()->void{continue;}();}",
    ],
    "E0500": [
        "auto f=fn()->slice<u8>{u8[1] a=[1];return view(a,0,1);};",
        "auto f=fn()->void{u8[1] a=[1];auto x=view(a,0,1);a[0]=7;#check(x[0]==7);};",
        "u8[1] a=[1];auto v=view(a,0,1);a[0]=7;auto f=fn()->void{u8 v=2;};#check(v[0]==7);",
        "auto f=fn(slice_mut<u8> x,slice<u8> y)->void{x[0]=y[0];};"
        "u8[2] a=[1,2];f(view_mut(a,0,1),view(a,0,2));",
    ],
    "E0600": ["Pure f=fn(i32 x)->i32{Op g=inc;return g(x);};"],
    "E0700": ["auto f=fn(u32 n)->void{#prove(n>0);};"],
    "E0701": ["auto f=fn()->void{#prove(false);};"],
}


with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed lambda ") as tmp:
    work = Path(tmp)
    src, out = work / "client.c100", work / "app"
    prefix, sep, _ = (ROOT / "examples/callables.c100").read_text().partition("    i32 factor")
    assert sep and "Op double_it = fn(" in prefix
    compare(src, out, prefix + "return 0;}", 0)
    (work / "helper.c100").write_text(LIB)
    for source in (SLOTS, CLIENT, LOANS, PROOFS):
        compare(src, out, source)
    for body, trap in [
        ("return fn(i32 n)->i32{return n+1;}(2147483647);", b"T0001"),
        ("return fn(i32 n)->i32{return 1/0;}(1/0);", b"T0002"),
        ("fn()->void{#check(false);}();return 0;", b"T0003"),
        ("return fn()->i32{return main();}();", b"T0011"),
    ]:
        compare(src, out, BASE+"i32 main(){"+body+"}", 101, trap)
    for code, snippets in INVALID.items():
        for snippet in snippets:
            src.write_text(BASE+"i32 main(){"+snippet+"return 0;}")
            check(src, code)
    for code, body in [
        ("E0600", "#pure i32 main(){auto f=fn()->i32{return 42;};return f();}"),
        ("E0600", "#pure i32 main(){return fn()->i32{Op f=inc;return f(41);}();}"),
        ("E0600", "i32 g(i32 n){if(n>0){return loop(n-1);}Op f=inc;return f(n);}"
         "i32 loop(i32 n){return fn(i32 k)->i32{return g(k);}(n);}"
         "#pure i32 main(){return loop(3);}"),
        ("E0700", "#terminates i32 main(){return fn()->i32{return 42;}();}"),
    ]:
        src.write_text(BASE+body)
        check(src, code)
    # A bridge replacement can change the inferred effects of a literal,
    # even though its own source and the stub body remain unchanged.
    src.write_text(BASE + "i32 io_read(i32 x){return 42;}i32 main(){"
                   "Pure get=fn(i32 n)->i32{return io_read(n);};return get(42);}")
    check(src)
    out.write_bytes(b"old")
    for cc in STAGES:
        _, errors = run(cc, "build", src, "--host", "bootstrap/host.c", "-o", out,
                        status=1, env=NO_TOOLS)
        assert b"E0600" in errors and out.read_bytes() == b"old", (cc, errors)
    for capture in ("n", "&n"):
        src.write_text(BASE+"i32 main(){i32 n=42;auto f=fn["+capture+"]()->i32{return n;};return f();}")
        check(src, stages=STAGES[:1])
        check(src, "E0200", STAGES[1:])
        out.write_bytes(b"old")
        run(STAGES[3], "build", src, "-o", out, env=NO_TOOLS, status=1)
        assert out.read_bytes() == b"old"
    for n in (32, 33):
        expr = "fn()->i32{return "*n + "42" + ";}()"*n
        src.write_text(BASE+"i32 main(){return "+expr+";}")
        check(src, stages=STAGES[:1])
        check(src, "E0200" if n > 32 else None, STAGES[1:])
    for n in (64, 65):
        params = ",".join(f"i32 x{i}" for i in range(n))
        src.write_text(BASE+"i32 main(){auto f=fn("+params+")->i32{return 42;};return 42;}")
        check(src, stages=STAGES[:1])
        check(src, "E0200" if n > 64 else None, STAGES[1:])

    # The 262140 source tokens fit. The extra three metadata cells do not.
    src.write_text("module demo; i32 main(){" + "#check(true);"*52423 +
                   "{}auto f=fn()->void{};return 0;}")
    check(src, "E0200", STAGES[1:])

print("Seed captureless lambdas, scopes, effects, loans, bounds and traps passed")
