"""Compare installed seed LLVM builds with stage zero and the seed C backend."""
import json
import os
from pathlib import Path
import resource
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
ZERO = BUILD / "c100"
SEEDS = tuple(BUILD / f"stage{i}" for i in range(1, 4))


def run(*args, status=0, env=None):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=30, env=env)
    assert p.returncode == status, (args, p.returncode, p.stdout[:400], p.stderr[:800])
    return p.stdout, p.stderr


def widths():
    # Compare around both ends, with the high bit set for unsigned operands.
    declarations, calls = [], []
    for name in ("i8", "i16", "i32", "i64", "isize", "u8", "u16", "u32", "u64", "usize"):
        signed = name.startswith("i")
        width = 64 if name.endswith("size") else int(name[1:])
        high = (1 << (width - signed)) - 1
        low = -high - 1 if signed else 0
        extra = """
    #check(bottom < 0 && bottom / 1 == bottom && bottom % 1 == 0);
    #check(top * -1 == bottom + 1 && -top == bottom + 1);
    #check(n / -3 == -2 && n % -3 == 1);
    n = -n;
    #check(n / 3 == -2 && n % 3 == -1);
""" if signed else f"""
    #check(top > {high // 2} && top / 2 == {high // 2} && top % 2 == 1);
    #check(bottom == 0 && -bottom == 0);
"""
        declarations.append(f"""
void test_{name}({name} top, {name} bottom, {name} n) {{
    #check(top > bottom && top >= top && bottom <= top && top != bottom);
    #check(top - 1 + 1 == top && bottom + 1 - 1 == bottom);
    #check(n * 3 == 21 && n / 3 == 2 && n % 3 == 1);
    {extra}
}}
""")
        calls.append(f"test_{name}({high},{low},7);")
    return "module widths;\n" + "".join(declarations) + "i32 main(){" + "".join(calls) + "return 42;}"


CONTROL = """module control;
bool guarded(i32 n, bool skip) {return !skip && (n == 0 || 7 / n > 0);}
void validate(bool test) {
    if(test){return;}
    #check(false);
}
i32 choose(i32 left, i32 right, bool first) {
    i32 answer=0;
    if(first){answer=left;}else{answer=right;}
    return answer;
}
i32 main(){
    validate(guarded(0,false));
    #check(true || 1/0 == 1);
    #check(!(false && 1/0 == 1));
    validate(!guarded(-1,false) && guarded(1,false));
    validate(!guarded(0,true) && true != false);
    #check(choose(7,9,true)==7);
    return choose(0,-2147483648,false);
}
"""

CONTRACT = """module contract;
i32 step(i32 n) #requires(n < 2147483647) #ensures(result == n + 1) {
    n = n + 1;
    return n;
}
i32 main(){return step(41);}
"""

RECURSE = "i32 down(i32 n){if(n==0){return 42;}return down(n-1);}"


LOOPS = """module nested;
const i32 LO = -4;
const u64 BIG = 18446744073709551615;
i32 bump(i32 x) #requires(x >= LO) #ensures(result > x && x >= LO) { return x + 1; }
i32 main(){
    i32 i = LO;
    i32 total = 0;
    while (i < 1000000) #invariant(i >= LO) {
        i = bump(i);
        if (i < 0) { continue; }
        i32 j = 0;
        while (j < 3) {
            const i32 c = 2;
            j = j + 1;
            if (j == c) { break; }
            total = total + 1;
        }
    }
    #check(BIG > cast<u64>(i));
    return cast<i32>(cast<u64>(total));
}
"""


THIN = """module types;
type Test = fn(i32) -> bool #pure;
enum Phase {One,Two,Three};
const Phase START = Phase.One;
#pure bool some(i32 n) { return n != 0; }
#pure bool zero(i32 n) { return n == 0; }
Test which(Phase flag) { if (flag == START) { return some; } return zero; }
i32 test(Test accepts) {
   Test copy = accepts;
   if (copy(3)) { return 42; }
   return 4;
}
i32 main() {
   #check(which(Phase.Two)(0));
   #check(test(zero) == 4);
   return test(which(Phase.One));
}
"""


CAPTURES = """module captures;
type Apply = fn_ref(i32)->i32 #pure;
#pure i32 send(Apply f,i32 x){return f(x);}
#pure i32 relay(fn_ref(i32)->i32 #pure f){return send(f,1);}
struct Part { i32 x; bool on; };
#pure i32 main(){
    auto a=[3,39];
    auto live=view(a,1,2);
    auto empty=view(a,2,2);
    auto data=Part{x:1,on:true};
    auto other=[1,2];
    const i32 offset=1;
    auto f=fn[live,&empty,data,other,&offset](i32 n)->i32{
        #check(data.on && empty.len==0 && live.len==1 && other[1]==2);
        auto inner=fn[&data,live,offset]()->i32{return data.x+live[0]+offset;};
        return inner()+n;
    };
    data.x=99;
    other[1]=8;
    auto copy=f;
    #check(f(1)==42 && relay(borrow_fn(copy))==42);
    a[1]=0;
    return fn[a]()->i32{return a[0]+39;}();
}
"""

ADAPTERS = """module adapters;
type Pair = i32[2];
type Transform = fn_ref(Pair)->Pair;
type Change = fn_ref(slice_mut<i32>)->void;
Pair call(Transform f,Pair a){return f(a);}
void write(Change f,slice_mut<i32> dst){f(dst);}
Pair inc(Pair a){a[1]=a[1]+1;return a;}
i32 main(){
    auto plain=inc;
    auto add=fn[plain](Pair a)->Pair{return plain(a);};
    auto a=[0,40];
    auto b=call(borrow_fn(plain),a);
    auto c=call(borrow_fn(add),b);
    #check(a[1]==40 && b[1]==41 && c[1]==42);
    auto change=fn[c](slice_mut<i32> dst)->void{dst[0]=c[1];};
    write(borrow_fn(change),view_mut(a,0,1));
    return a[0];
}
"""

INVOKE = "i32 invoke(Read f,i32 n){return f(n);}"
DESCEND = """i32 down(i32 n){
    if(n==0){return 42;}
    auto step=down;
    return invoke(borrow_fn(step),n-1);
}"""
THUNK_DEPTH = """module depth;
type Read=fn_ref(i32)->i32;
""" + INVOKE + "\n" + DESCEND + "\n"

CALL_GUARD = """module guard;
type Op=fn_ref(i32 x)->i32 #requires(x > 0);
i32 apply(Op g){return g(0);}
i32 positive(i32 x) #requires(x>0){return x;}
i32 main(){auto f=positive;return apply(borrow_fn(f));}
"""


HIGHER_ORDER = """module higher;
type Map=fn(Op)->Op;
type Op=fn(i32 n)->i32 #requires(n>0);
type Invoke=fn(Map,fn(i32 x)->i32 #requires(x>0),i32)->i32;
Op keep(Op f){return f;}
i32 inc(i32 n)#requires(n>0){return n+1;}
i32 apply(Map m,Op f,i32 x){return m(f)(x);}
i32 main(){
    Invoke invoke=apply;
    fn(fn(i32 y)->i32 #requires(y>0))->Op echo=keep;
    return invoke(echo,inc,41);
}
"""


INLINE_FUNCS = """module inline;
#pure i32 inc(i32 n){return n+1;}
T apply<T>(fn(T)->T f,T n){return f(n);}
i32 checked(fn(i32 n)->i32 #requires(n > 0) f,i32 arg){return f(arg);}
i32 positive(i32 n) #requires(n>0){return n+1;}
i32 main(){
    const fn(i32 arg)->i32 #pure op=inc;
    fn(i32)->i32 plain=fn(i32 n)->i32{return n+1;};
    fn()->void noop=fn()->void{};
    noop();
    auto outer=fn[plain](i32 x)->i32{return plain(x);};
    #check(outer(41)==42);
    #check(apply::<i32>(plain,41)==42);
    #check(op(41)==42);
    return checked(positive,41);
}
"""


INLINE_LAMBDAS = """module nested;
#pure i32 step(i32 n){return n+1;}
i32 bounded(i32 n)#requires(n>0){return n+1;}
T relay<T>(fn(T)->T target,T v){
    auto choose=fn(fn(T)->T op)->fn(T)->T{return op;};
    return choose(target)(v);
}
i32 main(){
    auto pick=fn()->fn(i32)->i32 #pure{return step;};
    auto apply=fn(fn_ref(i32)->i32 op)->i32{return op(41);};
    auto chosen=pick();
    #check(apply(borrow_fn(chosen))==42);
    i32 bias=1;
    auto add=fn[bias](fn(i32)->i32 op)->i32{return op(40)+bias;};
    #check(add(step)==42);
    #check(relay::<i32>(step,41)==42);
    auto check=fn(fn(i32 x)->i32 #requires(x>0) op,i32 arg)->i32{return op(arg);};
    return check(bounded,41);
}
"""


def fixtures():
    yield "total_callback", """module signatures;
        type Op=fn(i32)->i32 #terminates;
        #terminates i32 id(i32 n){return n;}
        Op get(){return id;}
        i32 main(){
            fn(i32)->i32 #terminates f=get();
            Op[2] a=[id,f];
            return a[1](42);
        }""", 42
    yield "higher_order", HIGHER_ORDER, 42
    # The alias repeats this contract. Only the callee owns the trap.
    yield "higher_guard", HIGHER_ORDER.replace("inc,41", "inc,0"), ("T0004", ("i32 inc(i32 n)", "#requires(n>0)"))
    yield "inline_functions", INLINE_FUNCS, 42
    yield "void_result_alias", """module completion;
        type Done=void;
        type End=Done;
        type Flush=fn()->End;
        Done flush(){}
        i32 main(){Flush f=flush;f();return 42;}
    """, 42
    yield "inline_lambdas", INLINE_LAMBDAS, 42
    yield "inline_lambda_guard", INLINE_LAMBDAS.replace("bounded,41", "bounded,0"), (
        "T0004", "#requires(n>0)")
    yield "inline_precondition", INLINE_FUNCS.replace("checked(positive,41)", "checked(positive,0)"), ("T0004", "#requires(n>0)")
    yield "lambda", (ROOT / "examples/seed_lambdas.c100").read_text(), 0
    yield "borrowed", (ROOT / "examples/borrowed.c100").read_text(), 42
    yield "captures", CAPTURES, 42
    yield "adapters", ADAPTERS, 42
    yield "borrow_guard", CALL_GUARD, ("T0004", "#requires(x>0)")
    # Each step adds invoke, the thin adapter and down. Shift the entry
    # by zero, one or two frames to check every possible trap origin.
    for name, entry, expected in [
        ("limit", "i32 main(){return down(170);}", 42),
        ("invoke", "i32 main(){return down(171);}", ("T0011", INVOKE)),
        ("source", "i32 a(){return down(170);}i32 main(){return a();}", ("T0011", DESCEND)),
        ("site", "i32 a(){return down(170);}i32 b(){return a();}i32 main(){return b();}",
         ("T0011", "borrow_fn(step)")),
    ]:
        yield "depth_" + name, THUNK_DEPTH + entry, expected
    yield "enum_table", THIN.replace("Test copy = accepts;", "Test copy = accepts; const Phase[2] steps = [Phase.Two,Phase.One]; #check(steps[1]==START);"), 42
    yield "computed", THIN, 42
    yield "computed_trap", THIN.replace("return n != 0;", "return 1 / (n - 3) > 0;"), ("T0002", "1 / (n - 3)")
    yield from scalar_fixtures()


def scalar_fixtures():
    yield "loops", LOOPS.replace("1000000","41"), 42
    yield "invariant", LOOPS.replace("i >= LO", "i < 5"), ("T0008", "#invariant(i < 5)")
    yield "midpoint", (ROOT / "examples/midpoint.c100").read_text(), 0
    yield "widths", widths(), 42
    yield "control", CONTROL, -2147483648
    yield "post", CONTRACT, 42
    yield "requires", CONTRACT.replace("step(41)", "step(2147483647)"), ("T0004", "#requires(n < 2147483647)")
    yield "ensures", CONTRACT.replace("n + 1)", "n)"), ("T0005", "#ensures(result == n)")
    yield "check", CONTROL.replace("guarded(0,false)", "false"), ("T0003", "#check(false);")
    for depth, expected in [(510, 42), (511, ("T0011", RECURSE))]:
        yield f"depth{depth}", f"module calls;{RECURSE}i32 main(){{return down({depth});}}", expected
    # The first argument traps before either the second argument or the precondition.
    yield "order", """module order; // λ counts as two source bytes
i32 two(i32 x,i32 y) #requires(false){return x+y;}
i32 main(){return two(1/0,2147483647+1);}
""", ("T0002", "1/0")
    for i, (ty, x, expr, trap) in enumerate((
        ("i8", 127, "x + 1", 1), ("u8", 255, "x + 1", 1),
        ("i16", -32768, "x - 1", 1), ("u16", 0, "x - 1", 1),
        ("i32", -2147483648, "-x", 1), ("u32", 1, "-x", 1),
        ("i64", -(1 << 63), "x / -1", 1), ("isize", -(1 << 63), "x % -1", 1),
        ("u64", (1 << 64)-1, "x * 2", 1), ("usize", 1 << 63, "x + x", 1),
        ("i64", -(1 << 63), "x * -1", 1), ("i8", -128, "x % -1", 1),
        ("u64", (1 << 64)-1, "x / 0", 2), ("i16", -30, "x % 0", 2),
    )):
        yield f"arithmetic{i}", (f"module arithmetic; {ty} bad({ty} x){{return {expr};}}"
                                  f"i32 main(){{auto value=bad({x});return 0;}}"), (f"T{trap:04}", expr)


def oracle(src, text, expected):
    if isinstance(expected, int):
        status, streams = 0, (f"{expected}\n".encode(), b"")
    else:
        code, span = expected
        anchor, token = span if isinstance(span, tuple) else ("", span)
        data, needle = text.encode(), token.encode()
        start = data.index(needle, data.index(anchor.encode()) + len(anchor.encode()))
        status, streams = 101, (b"", f"{code} at [{start},{start+len(needle)})\n".encode())
    actual = run(ZERO, "run", src, "--print-result", status=status)
    assert actual == streams, (src, actual, streams)
    return status, streams


def tool_env():
    # Never let the native lane find a C compiler via PATH or C100_CLANG.
    env = dict(os.environ, PATH="", C100_CLANG="/missing/clang")
    for key in ("LLC", "LD"):
        var = f"C100_{key}"
        found = shutil.which(os.environ.get(var) or key.lower())
        assert found, f"Set {var} to the installed {key.lower()} executable"
        env[var] = os.path.abspath(found)
    return env


def differential(folder, env):
    out = folder / "@output"
    for index, (name, text, expected) in enumerate(fixtures()):
        src = folder / f"{name}.c100"
        src.write_text(text)
        status, streams = oracle(src, text, expected)
        emitted = {run(cc, "emit-llvm", src, "--print-result", env=env) for cc in SEEDS}
        assert len(emitted) == 1, (src, "different LLVM modules")
        unit, errors = emitted.pop()
        assert not errors and b"_start" in unit and b"#include" not in unit, (name, unit[:300])
        # Rotate the builders to cover all three stages without recompiling
        # each identical module six times in the native lane.
        for opt in ("0", "2"):
            seed = SEEDS[(index + int(opt)) % len(SEEDS)]
            args = (seed, "build", src, "--print-result", "--opt", opt, "-o", out)
            run(*args)
            legacy = run(out, status=status)
            assert legacy == streams, (seed, opt, name, legacy, streams)
            out.unlink()
            result, errors = run(*args, "--native", "--json", env=env)
            report = json.loads(result)
            assert not errors and report["ok"] and not report["diagnostics"], (seed, name, errors, report)
            native = run(out, status=status)
            assert native == streams, (seed, opt, name, native, streams)
            out.unlink()


def stack_limit(folder, env):
    src, out = folder / "loops.c100", folder / "loops"
    src.write_text(LOOPS)
    def small_stack():
        _, hard = resource.getrlimit(resource.RLIMIT_STACK)
        resource.setrlimit(resource.RLIMIT_STACK, (512 * 1024, hard))
    for opt in ("0", "2"):
        run(SEEDS[-1], "build", src, "--native", "--opt", opt, "--print-result",
            "-o", out, env=env)
        result = subprocess.run([out], env=env, capture_output=True,
                                timeout=30, preexec_fn=small_stack)
        assert (result.returncode, result.stdout, result.stderr) == (0, b"1000001\n", b""), result


def refusal(folder, env):
    src, out = folder / "native.c100", folder / "old"
    marker = b"existing binary\n"
    out.write_bytes(marker)
    src.write_text("module unsupported; #extern_c i32 host(i32 v);i32 main(){return host(42);}")
    # A valid C-backend program outside this profile must fail at the source
    # level even if no tools are available and an output already exists.
    none = dict(env, C100_LD="/missing/ld", C100_LLC="/missing/llc")
    for cc in SEEDS:
        info = json.loads(run(cc, "check", src, "--json", env=none)[0])
        assert info["ok"]
        for args in [("emit-llvm", src), ("build", src, "--native", "-o", out)]:
            raw, errors = run(cc, *args, "--json", env=none, status=1)
            data = json.loads(raw)
            d, = data["diagnostics"]
            assert not errors and not data["ok"] and data["revision"] == info["revision"], data
            assert d["code"] == "E0700" and d["file"] == str(src), d
            assert 0 <= d["start"] <= d["end"] <= src.stat().st_size, d
            assert out.read_bytes() == marker
        raw, errors = run(cc, "emit-llvm", src, env=none, status=1)
        assert raw == b"" and b"E0700" in errors, (raw, errors)

    # Diagnostics shared with the regular checker retain their source
    # locations, even when the native build cannot launch either tool.
    for code, declaration in [
        ("E0301", "i32 main(){return unknown(1);}"),
        ("E0500", "i32 main(){i32 x=1;auto f=fn[&x]()->i32{return x;};auto g=f;x=2;return g();}"),
        ("E0500", "i32 run(fn_ref()->i32 f){auto copy=f;return copy();}i32 main(){return 0;}"),
        ("E0600", "#pure i32 run(fn_ref()->i32 f){return f();}i32 main(){return 0;}"),
        ("E0400", "i32 main(){return false;}"),
        ("E0401", "i32 main(){u8 x=256;return 1;}"),
        ("E0700", "#terminates i32 main(){return 1/0;}"),
    ]:
        src.write_text("module invalid; " + declaration)
        ref = json.loads(run(ZERO, "check", src, "--json", status=1)[0])
        expected = ref["diagnostics"][0]
        assert expected["code"] == code
        for cc in SEEDS:
            data = json.loads(run(cc, "build", src, "--native", "--json", "-o", out,
                                  status=1, env=none)[0])
            actual = data["diagnostics"][0]
            assert all(actual[k] == expected[k] for k in ("code", "file", "start", "end")), data
            assert not data["ok"] and data["revision"] == ref["revision"], data
            assert out.read_bytes() == marker

    src.write_text(CONTRACT)
    cc = SEEDS[-1]
    raw, errors = run(cc, "emit-llvm", src, env=none)
    assert b"_start" in raw and not errors
    cmd = (cc, "build", src, "--native", "-o", out)
    for bad in (("--native",), ("--opt", "1"), ("--host", "bootstrap/host.c"),
                ("--c-api", "--print-result"), ("--async",), ("--opt", "0", "--opt", "2")):
        run(*cmd, *bad, env=env, status=2)
        assert out.read_bytes() == marker
    for var in ("C100_LLC", "C100_LD"):
        for bad in ("/missing/tool", "/bin/false", "/bin/true"):
            result, errors = run(*cmd, "--json", env=dict(env, **{var: bad}), status=2)
            data = json.loads(result)
            assert errors and not data["ok"] and not data["diagnostics"], (errors, data)
            assert out.read_bytes() == marker and not list(folder.glob(".c100-llvm-*"))

    link = folder / "alias"
    os.link(src, link)
    private = folder / "seed-copy"
    shutil.copy2(cc, private)
    run(private, "build", src, "--native", "-o", private, env=env, status=2)
    assert private.read_bytes() == cc.read_bytes()
    for alias in (src, link):
        run(cc, "build", src, "--native", "-o", alias, env=env, status=2)
        assert src.read_text() == CONTRACT
    # No print flag requests the process status, with no stdout.
    run(*cmd, env=env)
    assert run(out, status=42) == (b"", b"")


def exports(folder, env):
    import test_interop as api

    def build_native(src, dest, *args):
        run(SEEDS[-1], "build", src, "--native", "--c-api", *args, "-o", dest, env=env)
        assert sorted(p.name for p in dest.iterdir()) == ["c100.h", "libc100.so"]

    # Reuse the independent scalar caller, including pthread races, all
    # integer widths, null output, two library handles, depth and fuel.
    # PATH remains empty for every actual library build.
    api.execution(folder, build_native)
    src = folder / "scalar.c100"
    src.write_text("""module scalar;
pub f64 same(f64 x){return x;}
pub f32 add(f32 a,f32 b){return a+b;}
pub f64 div(f64 a,f64 b){return a/b;}
pub i32 nested(i32 n){auto sum=fn[n](i32 y)->i32{return n+y;};return sum(1);}
pub i32 index(usize i){i32[2] a=[1,2];return a[i];}
pub i32 unwrap(i32 n){
    match(step(n)){Some(v)=>{return v;}None=>{return -1;}}
}
Option<i32> step(i32 n){return Some(n+1);}
""")
    irs = {run(cc, "emit-llvm", src, "--c-api", env=env) for cc in SEEDS}
    assert len(irs) == 1
    ir, errors = irs.pop()
    assert not errors and b"define i32 @c100abi1_scalar_" in ir
    assert not any(item in ir for item in (b"#include", b"_start:", b"@exit(", b"@report("))
    legacy = folder / "reference"
    run(SEEDS[-1], "build", src, "--c-api", "-o", legacy)
    caller = folder / "float.c"
    caller.write_text("""#include "c100.h"
#include <assert.h>
#include <fenv.h>
#include <string.h>
int main(void){
    uint64_t bits=UINT64_C(0x7ff8000000000123), raw=0;
    double x, y;
    memcpy(&x,&bits,sizeof x);
    assert(!c100_scalar_same(x,&y));
    memcpy(&raw,&y,sizeof y);
    assert(raw==bits);
    assert(!c100_scalar_div(-0.0,2,&y));
    memcpy(&raw,&y,sizeof y);
    assert(raw==UINT64_C(0x8000000000000000));
    float f=1;
    assert(!fesetround(FE_DOWNWARD));
    assert(c100_scalar_add(f,1,&f)==14 && f==1);
    assert(!fesetround(FE_TONEAREST));
    assert(!c100_scalar_add(f,1,&f) && f==2);
    int32_t out=42;
    assert(c100_scalar_nested(INT32_MAX,&out)==1 && out==42);
    assert(c100_scalar_unwrap(INT32_MAX,&out)==1 && out==42);
    assert(c100_scalar_index(2,&out)==6 && out==42);
    assert(c100_scalar_index(2,(int32_t *)(uintptr_t)1)==-1);
    assert(c100_scalar_index(2,(int32_t *)(UINTPTR_MAX-3))==-1);
    assert(!c100_scalar_unwrap(6,&out) && out==7);
    return 0;
}
""")
    for level in ("0", "2"):
        dest = folder / ("strict " + level)
        build_native(src, dest, "--opt", level)
        assert (dest / "c100.h").read_bytes() == (legacy / "c100.h").read_bytes()
        exe = folder / "run"
        run(api.CC, "-std=c99", "-I", legacy, caller, dest / "libc100.so", "-lm", "-o", exe)
        run(exe, env=env)

    src.write_text("module mixed;pub i32 ok(){return 42;}pub i32 first(slice<i32> a){return a[0];}")
    all_public = folder / "mixed"
    build_native(src, all_public)
    api.first_view(folder, all_public, "c100_mixed_first")
    # Check the same C11 caller against both hosted producers, including
    # record views, rollback and floating environment checks.
    data, client = folder / "views.c100", folder / "views.c"
    data.write_text(api.DATA)
    client.write_text(api.DATA_CALLER)
    oracle, direct = folder / "views-c", folder / "views-ir"
    run(SEEDS[-1], "build", data, "--c-api", "-o", oracle)
    build_native(data, direct)
    assert (direct / "c100.h").read_bytes() == (oracle / "c100.h").read_bytes()
    for library in (oracle, direct):
        api.link(client, exe, library, standard="c11")
        run(exe, env=env)

    src.write_text("module mixed;struct Hidden{i32 value;};pub i32 ok(){return 42;}"
                   "pub i32 first(slice<Hidden> v){return v[0].value;}")
    dest = folder / "selected"
    blocked = dict(env, C100_LLC="/missing/llc", C100_LD="/missing/ld")
    args = (SEEDS[-1], "build", src, "--native", "--c-api", "-o", dest)
    raw, err = run(*args, "--json", status=1, env=blocked)
    assert not err and json.loads(raw)["diagnostics"][0]["code"] == "E0400"
    assert not dest.exists()
    run(*args, "--export", "ok", status=2, env=blocked)
    assert not dest.exists() and not list(folder.glob(".c100-api-*"))
    run(*args, "--export", "ok", env=env)
    header = (dest / "c100.h").read_bytes()
    assert b"c100_mixed_ok" in header and b"c100_mixed_first" not in header
    run(*args, "--export", "ok", env=env, status=2)
    assert (dest / "c100.h").read_bytes() == header


def main():
    env = tool_env()
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="native seed '") as tmp:
        folder = Path(tmp)
        differential(folder, env)
        stack_limit(folder, env)
        refusal(folder, env)
        with tempfile.TemporaryDirectory(dir=BUILD, prefix="api caller ") as temp:
            exports(Path(temp), env)
    print("Seed LLVM parity, checked widths, traps, depth, contracts and rollback passed")


if __name__ == "__main__":
    main()
