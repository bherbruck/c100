"""Compare the thin callback profile with stage zero, including rejected conversions."""
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]
HOST = ("--host", "bootstrap/host.c")


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=20)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def compare(path, out, expected):
    status = expected if isinstance(expected, int) else 101
    vm = run(STAGES[0], "run", path, status=status)
    if status == 101:
        assert vm.stderr.startswith(expected), (path.read_text(), vm.stderr)
    translations = {run(cc, "emit-c", path).stdout for cc in STAGES[1:]}
    assert len(translations) == 1, path
    for cc in STAGES[2:]:
        for opt in ("0", "2"):
            run(cc, "build", path, "-o", out, "--opt", opt)
            native = run(out, status=status)
            assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (native, vm)


def reject(path, source, code):
    path.write_text("module callbacks; " + source)
    errors = []
    for cc in STAGES:
        p = run(cc, "check", path, "--json", status=1)
        data = json.loads(p.stdout)
        assert not data["ok"]
        d = data["diagnostics"][0]
        errors.append((d["code"], d["start"], d["end"]))
    assert errors[0][0] == code and len(set(errors)) == 1, (source, errors)


# The alias appears after its consumers. A higher-order function with a
# callback result is stored twice, reassigned, then invoked immediately.
FORWARD = """
Op identity(Op f) { return f; }
Op replace(Op f) { f=twice; return f; }
i32 inc(i32 x) { return x+1; }
i32 twice(i32 x) { return 2*x; }
i32 main() {
    auto select=identity;
    auto copy=select;
    select=replace;
    const Op f=copy(inc);
    #check((f)(41)==42);
    return select(inc)(21);
}
type Op=fn(i32)->i32;
"""

GUARDED = """
type Op=fn(i32 a, i32 b)->i32 #pure #requires(a>0) #ensures(result==a+b);
type Other=fn(i32 x, i32 y)->i32 #requires(x>00) #ensures(result==(x+y));
#pure i32 apply(Op f) { return f(20,22); }
i32 main() {
    Op f=add;
    Other g=f;
    #check(g(40,2)==42);
    return apply(add);
}
i32 add(i32 n,i32 k) #requires(n>-0) #ensures(result==n+k) { n=n+k; return n; }
"""

SAME_BOUND = """
type NoAlloc=fn()->void #noalloc;
type Both=fn()->void #noblock #noalloc;
#noalloc void invoke(NoAlloc f){f();}
#pure void check(){#check(true);}
#noalloc i32 main(){Both f=check;invoke(f);return 42;}
"""

WIDE = """
type Op=fn(u32,bool ok)->u32 #pure;
#pure u32 step(u32 x,bool next){if(next){return x+1;}return x;}
#pure i32 main(){
    Op f=step;
    #check(f(4294967294,true)==4294967295);
    auto g=step;
    return cast<i32>(g(42,false));
}
"""

RECURSIVE = """
type Test=fn(i32)->bool #pure;
bool even(i32 n){return n==0 || odd(n-1);}
bool odd(i32 n){return n!=0 && even(n-1);}
#pure i32 main(){Test f=even; #check(f(42)); f=odd; #check(f(41)); return 42;}
"""

ORDER = """
type Op=fn(i32,i32)->i32;
i32 add(i32 a,i32 b){return a+b;}
Op get() #requires(false){return add;}
i32 main(){return get()(1/0,2147483647+1);}
"""

BASE = "type Op=fn(i32)->i32; i32 inc(i32 n){return n+1;} "
PURE = "type Safe=fn(i32)->i32 #pure; "
INTRO = BASE + "i32 main(){Op f=inc; "
OPEN_CYCLE = """
i32 start(i32 n){return other(n);}
i32 other(i32 n){if(n>0){return start(n-1);}Op f=inc;return f(n);}
i32 main(){Safe target=start;return 0;}
"""

INVALID = [
    ("E0400", INTRO + tail + "}") for tail in [
        "return f(true);", "return f();", "return f(1,2);",
        "return cast<i32>(f);", "return cast<Op>(f);", "return cast<u32>(inc);",
        "auto bad=f+f;return 0;", "auto bad=f==f;return 0;",
        "f=main;return 0;", "f=1;return 0;", "i32 x=f;return 0;",
        "auto bad=Op;return 0;", "return Op(1);",
    ]
] + [
    ("E0400", BASE + "u32 wrong(i32 a){return 0;} i32 main(){Op f=wrong;return 0;}"),
    ("E0400", BASE + "i32 wrong(bool a){return 0;} i32 main(){Op f=wrong;return 0;}"),
    ("E0400", BASE + PURE + "i32 main(){auto x=inc; Safe f=x;return 0;}"),
    ("E0400", BASE + PURE + "i32 main(){Op x=inc; Safe f=x;return 0;}"),
    ("E0400", BASE + PURE + "Safe convert(Op f){return f;} i32 main(){return 0;}"),
    ("E0400", BASE + PURE + "Op give(){return inc;} i32 main(){Safe f=give();return 0;}"),
    ("E0400", BASE + "i32 guard(i32 x)#requires(x>0){return x;} i32 main(){Op f=guard;return 0;}"),
    ("E0400", GUARDED.replace("n>-0", "k>0")),
    ("E0400", GUARDED.replace("result==n+k", "result==k+n")),
    ("E0400", GUARDED.replace("#requires(n>-0)", "")),
    ("E0400", "type F=fn(i32 x)->void #ensures(result);i32 main(){return 0;}"),
    ("E0400", "type F=fn(i32 x)->void #requires(x);i32 main(){return 0;}"),
    ("E0301", "type F=fn(i32)->i32 #requires(x>0);i32 main(){return 0;}"),
    ("E0302", "type F=fn(i32 x,bool x)->i32;i32 main(){return 0;}"),
    ("E0100", "type F=fn()->i32 #pure #pure;i32 main(){return 0;}"),
    ("E0600", BASE + PURE + OPEN_CYCLE),
    ("E0600", BASE + "#pure i32 main(){auto f=inc;return f(41);}"),
    ("E0600", BASE + "#noalloc i32 main(){Op f=inc;return f(41);}"),
    ("E0600", SAME_BOUND.replace("#noalloc void invoke", "#noblock void invoke")),
    ("E0600", SAME_BOUND.replace("#noalloc void invoke", "#pure void invoke")),
    ("E0400", "type A=fn()->void #noalloc;type B=fn()->void #noblock;"
              "void take(A a){B b=a;} i32 main(){return 0;}"),
    ("E0400", BASE + PURE + "void x(Op f){} void y(Safe f){} i32 main(){auto g=x;g=y;return 0;}"),
    ("E0400", BASE + PURE + "Op x(){return inc;} Safe y(){return inc;} "
              "i32 main(){auto g=x;g=y;return 0;}"),
]

with tempfile.TemporaryDirectory(dir=BUILD) as directory:
    path = Path(directory) / "seed callbacks.c100"
    out = path.with_suffix(".out")
    from test_seed_native import HIGHER_ORDER, INLINE_FUNCS
    path.write_text(HIGHER_ORDER)
    compare(path, out, 42)
    path.write_text(HIGHER_ORDER.replace("inc,41", "inc,0"))
    compare(path, out, "T0004")
    # These shared type graphs would require 2**30 leaf comparisons
    # if signature checking unfolded both arguments on every visit.
    dag = ("type A0=i32;type B0=i32;" + "".join(
        f"type {p}{i+1}=fn({p}{i},{p}{i})->i32;" for p in "AB" for i in range(30))
        + "void invoke(A30 a){B30 b=a;} i32 main(){return 0;}")
    path.write_text("module callbacks; " + dag)
    for cc in STAGES:
        run(cc, "check", path, "--json")
    reject(path, dag.replace("B0=i32", "B0=u32"), "E0400")
    for code, decl in (
        ("E0400", "type A=fn(A)->i32;"),
        ("E0100", "type A=fn(fn(i32)->i32)->fn(i32)->i32;"),
        ("E0600", "type Safe=fn(fn()->void)->void #noalloc;void invoke(fn()->void f){f();}"
                  "void bad(){Safe g=invoke;}"),
        ("E0400", BASE + PURE + "type Call=fn(Op)->Op;Op id(Safe f){return inc;}void bad(){Call g=id;}"),
        ("E0400", BASE + "type Call=fn(Op)->Op;type P=fn(i32 n)->i32 #requires(n>0);"
                  "Op id(P f){return inc;}void bad(){Call g=id;}"),
    ):
        reject(path, decl, code)
    path.write_text(INLINE_FUNCS)
    compare(path, out, 42)
    path.write_text(INLINE_FUNCS.replace("checked(positive,41)", "checked(positive,0)"))
    compare(path, out, "T0004")
    compare(ROOT / "examples/callback.c100", out, 42)
    for source, expected in [
        (FORWARD, 42), (GUARDED, 42), (SAME_BOUND, 42), (WIDE, 42), (RECURSIVE, 42),
        (GUARDED.replace("f(20,22)", "f(0,22)"), "T0004"),
        (GUARDED.replace("n=n+k", "n=n-k"), "T0005"),
        (ORDER, "T0004"), (ORDER.replace("#requires(false)", ""), "T0002"),
    ]:
        path.write_text("module callbacks; " + source)
        compare(path, out, expected)
    for body in (
        "fn(i32)->i32 f=inc;return f(true);",
        "fn(i32)->i32 f=pos;return f(41);",
        "auto v=1;fn(i32)->i32 f=fn[v](i32 n)->i32{return n+v;};return f(41);",
        "fn(i32 x)->i32 #requires(x>0) f=inc;return f(41);",
    ):
        reject(path, BASE+"i32 pos(i32 x) #requires(x>0){return x+1;}i32 main(){"+body+"}", "E0400")
    for code, source in INVALID:
        reject(path, source, code)
    path.write_text("module callbacks; type F=fn()->void #terminates;i32 main(){return 0;}")
    compare(path, out, 0)
    total = ("type Op=fn(i32)->i32 #terminates;"
             "#terminates i32 id(i32 n){return n;}i32 bad(i32 n){return n;}")
    for body in (
        "i32 main(){Op f=bad;return f(42);}",
        "i32 main(){Op f=id;f=bad;return f(42);}",
        "i32 call(Op f){return f(42);}i32 main(){return call(bad);}",
        "type P=fn(i32)->i32;i32 main(){P f=id;Op g=f;return g(42);}",
        "Op get(){return bad;} i32 main(){return get()(42);}",
        "i32 main(){Op f=fn(i32 n)->i32{return n;};return f(42);}",
        "i32 main(){Op[2] a=[id,bad];return a[0](42);}",
        "i32 main(){Op f=id;auto g=f;g=bad;return g(42);}",
    ):
        reject(path, total+body, "E0400")
    path.write_text("module callbacks;"+total+
                    "Op get(){return id;}i32 main(){Op f=get();return f(42);}")
    compare(path, out, 42)
    # The same source is valid for ordinary builds. Host replacement makes
    # the named function effectful even when it is only taken as a value.
    path.write_text("module callbacks; " + PURE +
                    "i32 io_read(i32 x){return 42;} i32 main(){Safe f=io_read;return f(0);}")
    compare(path, out, 42)
    before = out.read_bytes()
    errors = []
    for cc in STAGES:
        p = run(cc, "build", path, *HOST, "-o", out, status=1)
        assert out.read_bytes() == before
        errors.append(re.search(r":(\d+)-(\d+): E0600", p.stderr).groups())
    assert len(set(errors)) == 1, errors
print("Seed callback calls, assignments, contract matching, effect bounds and diagnostics passed")
