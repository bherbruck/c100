"""Compare concrete specializations, generated C, diagnostics and expansion limits."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]


def run(*cmd, status=0, env=None):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=30, env=env)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def check(path, code=None, stages=STAGES):
    results = set()
    for cc in stages:
        p = run(cc, "check", path, "--json", status=int(bool(code)))
        data = json.loads(p.stdout)
        assert data["ok"] == (not code), (cc, path.read_text(), data)
        if code:
            # Stage zero also reports up to eight instantiation sites.
            d = next(d for d in data["diagnostics"]
                     if not d["message"].startswith("While specializing "))
            assert d["code"] == code, (cc, path.read_text()[:500], d)
            results.add((data["revision"], d["file"], d["start"], d["end"]))
        else:
            results.add(data["revision"])
    assert len(results) == 1, (path.read_text()[:500], results)


def compare(path, out, status=42, trap=None):
    check(path)
    assert len({run(cc, "tokens", path).stdout for cc in STAGES}) == 1
    vm = run(STAGES[0], "run", path, status=status)
    if trap:
        assert trap in vm.stderr, vm
    units = {run(cc, "emit-c", path).stdout for cc in STAGES[1:]}
    assert len(units) == 1, path
    for cc, opt in zip(STAGES[2:], ("0", "2")):
        run(cc, "build", path, "--opt", opt, "-o", out)
        native = run(out, status=status)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (native, vm)
    return units.pop()


def reject_build(path, out):
    # Reject the source before even attempting to run Clang.
    out.write_bytes(b"previous output")
    run(STAGES[2], "build", path, "-o", out, status=1,
        env=dict(os.environ, C100_CLANG="/no/such/clang"))
    assert out.read_bytes() == b"previous output"


LIB = """module library;
struct Packet { bool wrong; };
pub T make<T>(u8 b){ return T{T:b}; }
pub T first<T>(T x, T y){ return id::<T>(x); }
#pure T id<T>(T x){ return x; }
pub T increase<T>(T x){ return x+1; }
"""

APP = """module demo;
import library;
type Small=u16;
struct Packet { u8 T; };
i32 main(){
    auto x=library.make::<Packet>(40);
    auto y=library.first::<Packet>(x,Packet{T:7});
    y.T=library.increase::<u8>(y.T);
    #check(x.T==40 && y.T==41);
    #check(library.first::<Small>(42,3)==library.first::<u16>(42,1));
    auto z=library.first::<Option<Packet>>(Some(y),None);
    match(z){
        Some(p)=>{return cast<i32>(library.increase::<u8>(p.T));}
        None=>{return 1;}
    }
}
"""

AGGREGATES = """module aggregates;
enum State { Start, End };
struct Row { State state; u8[2] bytes; };
T[2] pair<T>(T x){ return [x,x]; }
T id<T>(T x){return x;}
#effects(external) void put<T>(slice_mut<T> dst, T value) { dst[0]=value; }
T get<T>(slice<T> src) #requires(src.len>0) {return src[0];}
i32 main(){
    auto data=pair::<Row>(Row{state:State.Start,bytes:[0,42]});
    data[1].bytes[1]=7;
    auto bytes=id::<u8[2]>(get::<Row>(view(data,0,2)).bytes);
    auto flags=[State.Start];
    put::<State>(view_mut(flags,0,1), State.End);
    #check(flags[0]==State.End);
    #check(id::<State>(State.Start)==State.Start);
    #check(data[1].bytes[1]==7);
    return cast<i32>(bytes[1]);
}
"""

RECURSION = """module recursion;
T left<T>(T x, usize n){ if(n==0){return x;} return right::<T>(x,n-1); }
U right<U>(U x, usize n){ if(n==0){return x;} return left::<U>(x,n-1); }
#pure #terminates T id<T>(T x) #ensures(result==x){return x;}
i32 main(){
    #check(left::<u64>(18446744073709551615,3)==18446744073709551615);
    return right::<i32>(id::<i32>(42),6);
}
"""


# The result slot belongs to each concrete specialization. Exercise
# record, callable and scalar substitutions in the same declaration.
INLINE_RESULTS = """module results;
struct Box{i32 n;};
type Op=fn(i32)->i32;
fn(T)->T pass<T>(fn(T)->T f){return f;}
fn(i32)->i32 step(){return fn(i32 n)->i32{return n+1;};}
Op keep(Op f){return f;}
Box next(Box b){b.n=b.n+1;return b;}
i32 main(){
    #check(pass::<Box>(next)(Box{n:41}).n==42);
    #check(pass::<Op>(keep)(step())(41)==42);
    return pass::<i32>(step())(41);
}
"""

INLINE_GUARDS = """module guards;
fn(T a)->T #requires(a>limit) pass<T>(fn(T b)->T #requires(b>limit) f){return f;}
i32 step(i32 n) #requires(n>limit){return n+1;}
i32 main(){return pass::<i32>(step)(41);}
const i32 limit=0;
"""

# Syntax is checked without resolving names, creating tasks, or claiming
# any proof for the unused body. A concrete call must check all of these.
UNUSED_ASYNC = """module pending;
pub async T dormant<T>(T x){
    #prove(false);
    scope {
        auto child=spawn unresolved(x);
        return await child;
    }
}
i32 main(){return 42;}
"""

CALLABLES = """module ops;
type Op=fn(i32)->i32;
type Pure=fn(i32)->i32 #pure;
#pure i32 inc(i32 n){return n+1;}
T id<T>(T x){return x;}
i32 invoke<T>(T f){return f(41);}
i32 relay<T>(T f){return (invoke)::<T>((id)::<T>(f));}
i32 main(){
    Op f=((id))::<Op>(inc);
    #check(f(41)==42);
    #check(relay::<fn(i32)->i32>(f)==42);
    #check(relay::<fn(i32)->i32 #pure>(inc)==42);
    #check(id::<Pure>(inc)(41)==42);
    return ((invoke))::<Op>(f);
}
"""

# Resolve predicates before comparing aliases. Equal checked signatures
# share an instance, distinct predicates must survive until conversion.
GUARDS = """module ops;
type Pos=fn(i32 n)->i32 #requires(n>0);
type Big=fn(i32 n)->i32 #requires(n>1);
T id<T>(T x){return x;}
i32 one(i32 x) #requires(x>0){return x;}
i32 two(i32 x) #requires(x>1){return x+1;}
i32 main(){
    #check(id::<Pos>(one)(1)==1);
    #check(id::<Big>(two)(41)==42);
    return id::<fn(i32 v)->i32 #requires(v>1)>(two)(41);
}
"""

QUALIFIED = """module caller;
import library;
type F=fn(i32)->i32;
i32 inc(i32 n){return n+1;}
i32 main(){
   #check((library.first)::<F>(inc,inc)(41)==42);
   #check((library).first::<F>(inc,inc)(41)==42);
   return ((library).first)::<fn(i32)->i32>(inc,inc)(41);
}
"""


def params(n):
    names = ",".join(f"T{i}" for i in range(n))
    args = ",".join(["u8"] * n)
    return f"module arity;void f<{names}>(){{}} i32 main(){{f::<{args}>();return 0;}}"


def chain(n):
    return ("module chain;" +
            "".join(f"void f{i}<T>(){{f{i+1}::<T>();}}" for i in range(1, n)) +
            f"void f{n}<T>(){{}}i32 main(){{f1::<u8>();return 0;}}")


def count(n):
    # Many different tuples sharing hash buckets must still be distinct.
    return ("module many;void nop<A,B>(){} i32 main(){" +
            "".join(f"nop::<u8[{i//32+1}],u8[{i%32+1}]>();" for i in range(n)) +
            "return 0;}")


def exercise(tmp):
    work = Path(tmp)
    path, out = work / "main.c100", work / "app"
    unit = compare(ROOT / "examples/generics.c100", out, 0)
    # Two ordinary definitions plus four specializations.
    assert unit.count(b"{p(") == 6
    library = work / "library.c100"
    library.write_text(LIB)
    path.write_text(APP)
    unit = compare(path, out)
    # main, make, increase and three each of first and id. Aliases and
    # duplicate calls in different expressions share the same function.
    assert unit.count(b"{p(") == 9
    path.write_text(APP.replace("Packet>(40)", "Packet>(255)"))
    compare(path, out, 101, b"T0001")
    path.write_text(APP.replace("library.first::<Packet>(x,Packet{T:7})", "library.id::<Packet>(x)"))
    check(path, "E0301")
    path.write_text("module demo;import library;bool f(){return library.increase::<bool>(true);}")
    check(path, "E0400")
    for text in (AGGREGATES, RECURSION, INLINE_RESULTS, INLINE_GUARDS, UNUSED_ASYNC):
        path.write_text(text)
        compare(path, out)

    path.write_text(QUALIFIED)
    compare(path, out)
    path.write_text(QUALIFIED.replace("library.first", "library.id"))
    check(path, "E0301")

    path.write_text(CALLABLES)
    # Two ordinary functions. Each of id, invoke, relay has one pure
    # and one ordinary instance, shared across named and inline uses.
    assert compare(path, out).count(b"{p(") == 8
    path.write_text(GUARDS)
    assert compare(path, out).count(b"{p(") == 5
    path.write_text(GUARDS.replace("<Big>(two)", "<Big>(one)"))
    check(path, "E0400")
    reject_build(path, out)
    path.write_text(GUARDS.replace("(two)(41);", "(two)(1);"))
    compare(path, out, 101, b"T0004")

    for clauses, arg, trap in [
        ("#requires(x>0)", 0, b"T0004"),
        ("#ensures(result==x)", 1, b"T0005"),
        ("", 255, b"T0001"),
    ]:
        path.write_text("module trap; T inc<T>(T x) " + clauses + "{return x+1;}"
                        f"i32 main(){{return cast<i32>(inc::<u8>({arg}));}}")
        compare(path, out, 101, trap)

    for decl, code in [
        ("T id<T>(T x){return x;} i32 main(){return id(42);}", "E0400"),
        ("T id<T>(T x){return x;} i32 main(){return (id)::<i32>(true);}", "E0400"),
        ("void f<T>(){}void g(){(f)::<fn_ref(i32)->i32>();}", "E0500"),
        ("type B=fn_ref(i32)->i32;void f<T>(){}void g(){(f)::<B>();}", "E0500"),
        ("void f(){}void g(){((f))::<fn(i32)->i32>();}", "E0400"),
        ("void f<T>(){}void g(){f::<u8,fn(i32)->i32>();}", "E0400"),
        ("T id<T>(T x){return x;}void g(){auto n=1;auto f=id::<fn()->i32>(fn[n]()->i32{return n;});}", "E0400"),
        ("void f<T>(T x){} i32 wrong(u8 x){return 0;} void g(){f::<fn(i32)->i32>(wrong);}", "E0400"),
        ("T id<T>(T x){return x;} void f(){auto g=id;}", "E0400"),
        ("T id<T,T>(T x){return x;}", "E0302"),
        ("T main<T>(){return 0;}", "E0400"),
        ("void f<T>(){} type T=i32;void g(){f::<u8>();}", "E0302"),
        ("void f<T>(){auto T=0;}void g(){f::<u8>();}", "E0302"),
        ("void f<T>(){auto x=T;}void g(){f::<u8>();}", "E0301"),
        ("void f<T>(){}void g(){f::<Missing>();}", "E0301"),
        ("void f<T>(){}void g(){f::<void>();}", "E0400"),
        ("void f<T>(){}void g(){f::<slice<u8>>();}", "E0500"),
        ("void f<T>(){}void g(){f::<slice_mut<u8>>();}", "E0500"),
        ("void f<T>(){}void g(){f::<>();}", "E0100"),
        ("void f<T>(){}void g(){f::<u8,u16>();}", "E0400"),
        ("void f<T,U>(){}void g(){f::<u8>();}", "E0400"),
        ("void f(){}void g(){f::<u8>();}", "E0400"),
        ("void f<T>(T x){}void g(){f::<i32>();}", "E0400"),
        ("void f<T>(T x){}void g(){f::<u8>(256);}", "E0401"),
        ("void f<T>(T x){}void g(){f::<u8>(true);}", "E0400"),
        ("T inc<T>(T x){return x+1;}void f(){auto a=inc::<u8>(1);auto b=inc::<bool>(true);}", "E0400"),
        ("#pure void put<T>(slice_mut<T> dst){dst[0]=1;}"
         "void g(){auto data=[0];put::<i32>(view_mut(data,0,1));}", "E0600"),
        ("#terminates T loop<T>(T x){return loop::<T>(x);}i32 main(){return loop::<i32>(0);}", "E0700"),
        ("T id<T>(T x){return x;}void f() #requires(id::<bool>(true)){}", "E0400"),
    ]:
        path.write_text("module rejects;" + decl)
        check(path, code)

    for decl in [
        "T unused<T>(T x){return x;}",
        "T unused<T>(T x){return unresolved();}",
        "void unused<T>(){unused::<T>();}",
        "void tags<T>(Option<T> v){match(v){Some(x)=>{use(x);}None=>{}}}",
        "void local<T>(T x){auto f=fn[&x](T y)->T{return x+y;};}",
        "T cond<T>(T x) #requires(x<4 && x!=2){if(x<0){return x;}return cast<i32>(x+1);}",
        "T dead<T>(T x){#prove(false);return x;}",
        "void mixed<T>(T x){#check(x<y == z<w);}",
    ]:
        path.write_text("module library;"+decl+"i32 main(){return 42;}")
        compare(path, out)

    # The parser still checks every unused declaration. A concrete use
    # later must resolve names, prove assertions and check types.
    for body in ["return a < b < c;", "return a == b != c;", "return a < b+1 <= c;",
                 "return bad::<T>(,);", "return 1+;", "return x", "if (){}",
                 "auto a=[];", "auto a=record{x:1,};", "u8 y=;", "x=call(1,);"]:
        path.write_text("module broken; T unused<T>(T x){"+body+"} i32 main(){return 0;}")
        for cc in STAGES:
            assert b"E0100" in run(cc, "check", path, "--json", status=1).stdout
        reject_build(path, out)
    for decl, code in [
        ("T f<T>(T x){return unresolved();}", "E0301"),
        ("T f<T>(T x){#prove(false);return x;}", "E0701"),
    ]:
        path.write_text("module used;"+decl+"i32 main(){return f::<i32>(42);}")
        for cc in STAGES:
            assert code.encode() in run(cc, "check", path, "--json", status=1).stdout
        reject_build(path, out)
    # Concrete arguments are checked even when T is unused in the body.
    for n in (257, 512, 513, 768, 1024, 1025, 2048, 2049, 4096, 4097, 8192, 8193, 16383, 16384, 16385, 32767, 32768, 32769, 65535, 65536, 65537):
        decl = f"void f<T>(){{}}void g(){{f::<u16[{n}]>();}}"
        path.write_text("module limit;" + decl + "i32 main(){return 0;}")
        if n <= 65536:
            compare(path, out, 0)
        else:
            check(path, stages=STAGES[:1])
            check(path, "E0200", STAGES[1:])
            reject_build(path, out)

    path.write_text("module test;void grow<T>(){grow::<Option<T>>();}"
                    "i32 main(){grow::<u8>();return 0;}")
    check(path, "E0400")
    reject_build(path, out)
    path.write_text("module host;void io_read<T>(){}i32 main(){io_read::<u8>();return 0;}")
    for cc in STAGES[1:]:
        p = run(cc, "check", path, "--host", "bootstrap/host.c", "--json", status=1)
        assert json.loads(p.stdout)["diagnostics"][0]["code"] == "E0700"

    for source, limit in ((params, 32), (chain, 48), (count, 1024)):
        path.write_text(source(limit))
        check(path)
        path.write_text(source(limit + 1))
        check(path, "E0400")
        reject_build(path, out)

    # Each copied if contributes six tokens. The old stress input now
    # fits the 524,288-cell arena (384,000 body tokens plus overhead).
    # Doubling it must still fail before publication, even though the
    # original source by itself is small enough to tokenize.
    def budget(blocks):
        return ("module budget;void f<T>(){" + "if(false){}" * blocks +
                "}i32 main(){" + "".join(f"f::<u8[{i}]>();" for i in range(1, 65)) +
                "return 0;}")

    path.write_text(budget(1000))
    check(path, stages=STAGES[1:])
    path.write_text(budget(2000))
    for cc in STAGES[1:]:
        run(cc, "tokens", path)
    check(path, "E0200", STAGES[1:])
    reject_build(path, out)

    print("Seed explicit generic functions, canonical instances, guards, recursion and rejection limits passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed generics ") as tmp:
        exercise(tmp)
