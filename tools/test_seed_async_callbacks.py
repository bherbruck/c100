"""Cross-stage async constructor pointers, poll effects and contract identity."""
import os
import tempfile
from pathlib import Path

from test_seed_async import BUILD, NO_TOOLS, SEEDS, STAGES, check, execute, run


GENERIC = """module pipeline;
T identity<T>(T x){return x;}
type Op=async fn(i32)->i32 #effects(suspend);
async i32 step(i32 x){await yield_now();return x+1;}
async i32 answer(){
    Op f=(identity)::<async fn(i32)->i32 #effects(suspend)>(step);
    Option<async fn(i32)->i32 #effects(suspend)> saved=Some(f);
    await yield_now();
    match(saved){
        Some(g)=>{return await identity::<Op>(g)(41);}
        None=>{return 0;}
    }
}
"""

# A thin function may cross suspension as a value. Its own parameters
# and result still participate in recursive signature comparison.
HIGHER = """module higher;
type Run=async fn(Op, i32)->i32;
type Factory=async fn()->Op;
type Op=fn(i32)->i32 #pure;
#pure i32 inc(i32 x){return x+1;}
async Op make(){await yield_now();return inc;}
async i32 run(Op op,i32 x){await yield_now();return op(x);}
async i32 answer(){
    Run apply=run;
    Factory build=make;
    Op f=await build();
    return await apply(f,41);
}
"""

# Capture the original constructor before reassigning its source.
RELAY = """module relay;
type Task=async fn(i32)->i32 #effects(suspend);
type Forward=async fn(Task)->Task;
async i32 inc(i32 n){await yield_now();return n+1;}
async i32 twice(i32 n){return 2*n;}
async Task hold(Task f){await yield_now();return f;}
async i32 answer(){
    Forward relay=hold;
    Task next=inc;
    auto pending=relay(next);
    next=twice;
    Task saved=await pending;
    return await next(await saved(20));
}
"""

MATRIX = """module matrix;
async i32 answer(){
    auto a=[[1,2,3],[4,5,42]];
    auto f=fn[a]()->i32{return a[1][2];};
    a[1][2]=9;
    await yield_now();
    return f();
}
"""

WORKERS = """module workers;
pub type Step = async fn(i32) -> i32 #effects(suspend);
pub async i32 increment(i32 n){await yield_now();return n+1;}
pub async i32 twice(i32 n){return n*2;}
"""

# The cold task retains the original constructor after reassignment. The
# callback itself survives suspension as a local, argument and result.
FORWARD = """module callbacks;
import workers;
type Local = workers.Step;
type Equivalent = async fn(i32 value) -> i32 #effects(suspend);
#effects(suspend)
async Local relay(Local step){await yield_now();return step;}
#effects(alloc,suspend)
async i32 apply(Equivalent step,i32 n){return await step(n);}
Local select(Local f){return f;}
#effects(alloc,spawn,suspend)
async i32 answer(){
    Local f=workers.increment;
    auto cold=f(19);
    f=workers.twice;
    scope {
        auto first=spawn cold;
        i32 a=await first;
        #check(a==20);
        Equivalent g=await relay(f);
        i32 b=await g(a);
        #check(b==40);
        auto c=await select(workers.increment)(b);
        return await apply(workers.increment,c);
    }
}
"""

# Exercise projections and an indirect call through a local whose type
# comes from a named declaration instead of an explicit alias.
TABLE = """module callbacks;
import workers;
struct Dispatch { workers.Step[2] operations; };
async i32 answer(){
    workers.Step[2] ops=[workers.increment,workers.twice];
    auto table=Dispatch{operations:ops};
    ops[0]=workers.twice;
    auto copy=workers.increment;
    await yield_now();
    scope {
        auto job=spawn table.operations[0](19);
        auto a=await job;
        auto b=await ops[0](a);
        auto c=await copy(b);
        return await table.operations[0](c);
    }
}
"""

IO = """module callbacks;
type Pause=async fn()->void #effects(suspend,clock);
type Reader=async fn()->Option<u8> #effects(io,suspend);
async void tick(){await sleep_ticks(3);}
async Option<u8> next(){return await read_byte();}
#effects(alloc,suspend,io,clock)
async i32 answer(){
    const Pause pause=tick;
    Reader get=next;
    await pause();
    match(await get()){Some(b)=>{return cast<i32>(b);}None=>{return 0;}}
}
"""

GUARDS = """module callbacks;
type Checked=async fn(i32 entry)->i32 #effects(suspend)
    #requires(entry>0) #ensures(result==entry+1);
async i32 step(i32 n) #requires(n>0) #ensures(result==n+1){
    n=n+1;
    await yield_now();
    return n;
}
async i32 answer(){
    Checked op=step;
    auto job=op(41);
    return await job;
}
"""

# A declaration with an unbounded signature can satisfy a tighter
# destination at its direct assignment by the inferred effect fixed point.
PURE = """module callbacks;
type Exact=async fn(i32)->i32 #pure;
async i32 forward(i32 arg){return arg;}
#effects(alloc,suspend)
async i32 answer(){
    Exact op=forward;
    return await op(42);
}
"""

# Every suspended worker owns its own copies. A thin callee can also
# survive suspension while an argument is being evaluated.
LAMBDAS = """module callbacks;
type Apply = fn_ref(i32)->i32;
i32 invoke(Apply action,i32 n){return action(n);}
async i32 id(i32 n){await yield_now();return n;}
async i32 worker(i32 base){
    auto delta = [1,2];
    auto add = fn[base,delta](i32 n)->i32{return base+delta[0]+n;};
    auto copy = add;
    base = 100;
    delta[0] = 200;
    auto twice = fn(i32 x)->i32{return x*2;};
    await yield_now();
    i32 n = twice(await id(1));
    #check(add(n)==copy(n));
    return invoke(borrow_fn(copy),n);
}
async i32 answer(){
    scope {
        auto a=spawn worker(17);
        auto b=spawn worker(19);
        return await a + await b;
    }
}
"""

# A shared capture or copied slice may die before the next suspension.
LOANS = """module callbacks;
async i32 answer(){
    i32 k=40;
    auto shared=fn[&k]()->i32{return k;};
    auto values=[2];
    auto v=view(values,0,1);
    auto read=fn[v]()->i32{return v[0];};
    i32 saved=shared()+read();
    k=0;
    values[0]=0;
    await yield_now();
    return saved;
}
"""

REPEAT = """module callbacks;
async i32 answer(){
    i32 total=0;
    i32 i=20;
    while(i<22){
        auto inc=fn[i]()->i32{return i;};
        await yield_now();
        total=total+inc();
        i=i+1;
    }
    return total+1;
}
"""

LAMBDA_TRAP = """module callbacks;
async i32 answer(){
    i32 n=0;
    auto f=fn[n]()->i32{return 1/n;};
    await yield_now();
    return f();
}
"""

# The same constructor crosses an inline parameter boundary, a
# suspension while evaluating its argument and renamed guards.
INLINE = """module callbacks;
async i32 inc(i32 n) #requires(n>0) #ensures(result==n+1){
    await yield_now();
    return n+1;
}
async void pause(){await yield_now();}
#effects(alloc,suspend)
async i32 apply(i32 n, async fn(i32 x)->i32 #effects(suspend)
                  #requires(x>0) #ensures(result==x+1) op){
    await yield_now();
    return await op(n);
}
#effects(alloc,suspend)
async i32 answer(){
    const async fn(i32 y)->i32 #effects(suspend)
        #requires(y>0) #ensures(result==y+1) step=inc;
    async fn()->void #effects(suspend) wait=pause;
    i32 async=40;
    await wait();
    return await step(await apply(async,step));
}
"""

INLINE_TRAPS = [
    (INLINE.replace("async=40", "async=0"), "T0004"),
    (INLINE.replace("return n+1", "return n+2"), "T0005"),
]

# The only async declaration here is a type. This C translation must
# compile without the scheduler, just like a purely synchronous program.
ALIAS_ONLY = """module callbacks;
type Step=async fn(i32)->i32;
Step passthrough(Step input){return input;}
Step inline_pass(async fn(i32)->i32 input){
    async fn(i32)->i32 local=input;
    return local;
}
i32 main(){return 42;}
"""

BASE = "type Step=async fn(i32)->i32;async i32 id(i32 x){return x;}"
INVALID = {
    "E0400": [
        "i32 sync(i32 y){return y;} void f(){Step g=sync;}",
        "type Sync=fn(i32)->i32;void f(){Sync g=id;}",
        # Both constructor and regular result have uint64_t representation.
        "type U=fn()->u64;async u64 get(){return 12;} void f(){U s=get;}",
        "type U=async fn()->u64;u64 get(){return 12;} void f(){U s=get;}",
        "void f(){Step g=fn(i32 n)->i32{return n;};}",
        "async i32 v(bool y){return 0;} void f(){Step g=v;}",
        "async u32 v(i32 y){return 0;} void f(){Step g=v;}",
        "async i32 v(i32 y,i32 z){return 0;} void f(){Step g=v;}",
        "async i32 v(i32 y)#requires(y>0){return y;} void f(){Step g=v;}",
        "async i32 v(i32 y)#ensures(result==y){return y;} void f(){Step g=v;}",
        "type Safe=async fn(i32)->i32 #pure; void f(Step s){Safe t=s;}",
        "type Safe=async fn(i32)->i32 #pure; void f(){auto s=id;Safe t=s;}",
        "type Sync=fn(i32)->i32;void a(Step n){} void b(Sync n){} void f(){auto g=a;g=b;}",
        "type Sync=fn(i32)->i32;Sync a(){return id;}",
        "type Sync=fn(i32)->i32;void f(Step[1] b){Sync[1] a=b;}",
        "type Sync=fn(i32)->i32;struct Box{Sync item;};void f(){auto b=Box{item:id};}",
        "type Ref=fn_ref(i32)->i32;void take(Ref u){} void f(){Step s=id;take(borrow_fn(s));}",
        "type Bad=async fn()->i32 #terminates;",
        "type Cycle=async fn()->Cycle;",
        "type Sync=fn(i32)->i32;type Run=async fn(Step)->i32;"
        "async i32 run(Sync op){return op(42);}void test(){Run x=run;}",
        "type Sync=fn(i32)->i32;type Make=async fn()->Sync;"
        "async Step make(){return id;}void test(){Make x=make;}",
        "type Bound=fn(i32)->i32 #pure;type Arg=fn(i32)->i32;type Higher=async fn(Arg)->i32;"
        "async i32 run(Bound op){return op(42);}void test(){Higher x=run;}",
        "type Bad=async fn(i32 n)->i32 #ensures(result);",
        "void f(){Step s=id;auto t=s(1);}",
        "async i32 f(){Step s=id;return await s(true);}",
        "async i32 f(){Step s=id;return await s();}",
        "async i32 f(){auto g=fn()->i32{return await id(1);};return g();}",
        "async i32 f(){async fn(i32)->i32 #terminates g=id;return await g(42);}",
        "async i32 f(){async fn(i32)->i32 g=fn(i32 n)->i32{return n;};return await g(42);}",
        "async i32 f(){async fn(i32)->i32 g=id;async fn(i32)->i32 #pure h=g;return await h(42);}",
        "async i32 f(){async fn(i32 n)->i32 #requires(n>0) g=id;return await g(42);}",
    ],
    "E0500": [
        "async i32 f(){async fn(i32* p)->i32 g=id;return await g(42);}",
        "async i32 f(){async fn(slice<i32> p)->i32 g=id;return await g(42);}",
        "async i32 f(){async fn(i32)->i32 g=id;auto t=g(42);return 42;}",
        "async i32 f(){i32 n=42;auto g=fn[&n]()->i32{return n;};auto copy=g;await yield_now();return copy();}",
        "async i32 f(){auto a=[42];auto v=view(a,0,1);auto g=fn[v]()->i32{return v[0];};"
        "await yield_now();return g();}",
        "async i32 f(){i32 n=42;auto p=&n;auto g=fn[p]()->i32{return *p;};await yield_now();return g();}",
        "async i32 f(){i32 n=1;auto g=fn[n](i32 x)->i32{return x+n;};return g(await id(1));}",
        "async i32 f(){i32 n=42;auto g=fn[&n]()->i32{return n;};n=1;return g();}",
        "async i32 f(){i32 n=42;auto g=fn[&n]()->i32{return n;};while(g()>0){await yield_now();}return 1;}",
        "async i32 f(){i32 n=42;auto g=fn[&n]()->i32{return n;};auto saved=[g];return saved[0]();}",
        "type Ref=fn_ref(i32)->i32;i32 use(Ref op,i32 n){return op(n);}"
        "async i32 f(){i32 n=1;auto g=fn[n](i32 x)->i32{return x+n;};return use(borrow_fn(g),await id(1));}",
        "type Ref=fn_ref(i32)->i32;type Bad=async fn(Ref u)->i32;",
        "type Ref=fn_ref(i32)->i32;type Bad=async fn()->Ref;",
        "type Bad=async fn(i32* p)->i32;",
        "type Bad=async fn(slice<i32> p)->i32;",
        "type Bad=async fn(own i32* p)->i32;",
        "async void f(){Step s=id;auto t=s(1);}",
        "async i32 f(){Step s=id;scope {auto t=spawn s(1);auto n=await t;return await t;}}",
    ],
    "E0600": [
        "async i32 wait(i32 n){await yield_now();return n;}"
        "async i32 f(){async fn(i32)->i32 #pure op=wait;return await op(42);}",
        "#effects(suspend) async i32 f(){i32 n=0;auto g=fn[n]()->i32{auto p=alloc(n);free(p);return 42;};"
        "await yield_now();return g();}",
        "type Safe=async fn(i32)->i32 #pure;async i32 wait(i32 n){await yield_now();return n;}"
        "void f(){Safe v=wait;}",
        "type Safe=async fn(i32)->i32 #pure;async i32 wait(i32 n){return await id(n);}"
        "void f(){Safe v=wait;}",
        "#noblock async i32 f(){Step s=id;return await s(1);}",
        "#effects(alloc,suspend) async i32 f(){Step s=id;return await s(1);}",
        "#effects(alloc,suspend) async i32 f(){auto s=id;return await s(1);}",
        "type Safe=async fn(i32)->i32 #pure;#noalloc async i32 f(){Safe s=id;return await s(1);}",
        "type T=async fn(i32)->i32 #effects(clock,suspend);"
        "#effects(alloc,suspend) async i32 f(T s){auto t=s(1);return await t;}",
    ],
}


def strict(src, *args):
    unit = src.with_suffix(".c")
    unit.write_bytes(run(SEEDS[-1], "emit-c", src, *args, env=NO_TOOLS)[0])
    defines = ["-DC100_ASYNC"] if args else []
    run(os.environ.get("C100_CLANG", "clang"), "-std=c99", "-pedantic-errors",
        "-Werror=incompatible-function-pointer-types", "-Werror=incompatible-pointer-types",
        "-D_XOPEN_SOURCE=700", *defines, "-iquote", "runtime", "-include",
        "compiler/seed_rt.h", "-fsyntax-only", unit)


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="async callbacks ") as temp:
        folder = Path(temp)
        src, exe = folder / "callbacks.c100", folder / "program"
        (folder / "workers.c100").write_text(WORKERS)
        for source in (FORWARD, TABLE, GUARDS, PURE, LAMBDAS, LOANS, REPEAT, INLINE, MATRIX, GENERIC, HIGHER, RELAY):
            src.write_text(source)
            execute(src, exe, "answer", 42)
            strict(src, "--async", "answer")
        for source, trap in [(LAMBDA_TRAP, "T0002"), *INLINE_TRAPS]:
            src.write_text(source)
            execute(src, exe, "answer", trap)
        src.write_text(IO)
        execute(src, exe, "answer", 42, b"*", clock=3)
        strict(src, "--async", "answer")
        for old, new, trap in [
            ("op(41);", "op(0);#check(false);", "T0004"),
            ("op(41);", "op(1/0);", "T0002"),
            ("n=n+1;", "n=n+2;", "T0005"),
        ]:
            src.write_text(GUARDS.replace(old, new))
            execute(src, exe, "answer", trap)
        src.write_text(ALIAS_ONLY)
        check(src)
        strict(src)
        for cc in STAGES:
            run(cc, "build", src, "-o", exe)
            run(exe, status=42, env=NO_TOOLS)
        for code, cases in INVALID.items():
            for text in cases:
                src.write_text("module callbacks;" + BASE + text)
                check(src, code)
        # Neither a type name selected as an entry point nor a mismatched
        # calling convention can reach native tools or replace an output.
        before = exe.read_bytes()
        for source, args in [
            (PURE, ["--async", "Exact"]),
            ("module callbacks;" + BASE + INVALID["E0400"][2] + "i32 main(){return 0;}", []),
        ]:
            src.write_text(source)
            for cc in STAGES:
                _, errors = run(cc, "build", src, *args, "-o", exe, status=1, env=NO_TOOLS)
                assert b"E0400" in errors and exe.read_bytes() == before
    print("Seed async callback dispatch, effects, signatures, guards and lifetimes passed")


if __name__ == "__main__":
    main()
