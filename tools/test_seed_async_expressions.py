"""Nested suspension, typed operand lifetimes and traps in generated polls."""
from pathlib import Path
import tempfile

from test_seed_async import BUILD, NO_TOOLS, SEEDS, STAGES, ZERO, check, execute, run


# The second join must survive the first await even though the parser
# has already consumed it by the time the first poll site is emitted.
HANDLES = """module handles;
async i32 id(i32 n){await yield_now();return n;}
async i32 pair(i32 x, i32 y){await sleep_ticks(2);return x+y;}
async u32 delay(){await yield_now();return 3;}
async i32 answer(){
    auto a=id(2);
    auto b=id(3);
    #check(await a*await b==6);
    scope {
        auto first=spawn id(await id(20));
        auto second=spawn id(22);
        await sleep_ticks(await delay());
        return await pair(await id(await first),await second);
    }
}
"""

# Keep scalar, aggregate, thin pointer and indirect callee values while a
# later argument suspends. A leading call mutates a local exactly once.
TYPED = """module typed;
type Step=async fn(i32)->i32;
type Next=fn(i32)->i32;
struct Info{u8 tag; u64 high; i32 value;};
i32 inc(i32 n){return n+1;}
i32 take(mut i32* p){auto old=*p;*p=old+1;return old;}
async i32 id(i32 n){await yield_now();return n;}
async Step select(){await yield_now();return id;}
async Info record(i32 n){return Info{tag:1,high:18446744073709551615,value:n};}
i32 combine(i32 x,Info info,i32[2] row,Option<i32> extra,Next f,i32 y){
    #check(info.tag==1 && info.high==18446744073709551615);
    match(extra){
        Some(n)=>{return f(info.value+row[0]+row[1]+x+y+n);}
        None=>{return -1;}
    }
}
async i32 answer(){
    i32 count=1;
    Step step=await select();
    auto value=combine(take(&mut count),
        Info{tag:1,high:18446744073709551615,value:await step(await id(10))},
        [await id(4),await step(6)],Some(await id(8)),inc,
        (await record(await id(12))).value);
    #check(count==2 && value==42);
    return await (await select())(await step(value));
}
"""

FLOW = """module flow;
async bool flag(bool b){await yield_now();return b;}
async bool fail(){#check(false);return false;}
async i32 number(i32 n){await yield_now();return n;}
async i32 sum(i32 n){
    if(n==0){return 0;}
    return n+await sum(n-1);
}
async i32 answer(){
    #check(!(await flag(false)) || await fail());
    #check(!((await flag(false)) && await fail()));
    #check((await flag(true) && await flag(true)) || await fail());
    i32 n=0;
    while(n<4 && await flag(n<2)){
        if(await flag(true) && (await number(n)==n)){n=n+1;}
    }
    #check(n==2);
    return -await number(3)+await sum(9);
}
"""

INPUT = """module bytes;
async Option<u8> next(){return await read_byte();}
async Option<i32> parse(){
    return Some(cast<i32>((await read_byte())?)*10+cast<i32>((await next())?));
}
async i32 answer(){
    match(await parse()){Some(n)=>{return n;}None=>{return -1;}}
}
"""

ID = "async i32 id(i32 n){await yield_now();return n;}"
PREFIX = """module guards;
async i32 id(i32 n){await yield_now();return n;}
i32 pair(i32 a,i32 b){return a+b;}
i32 read(i32* p,i32 n){return *p+n;}
i32 first(slice<i32> s,i32 n){return s[0]+n;}
i32 consume(own i32* p,i32 n){auto x=*p;free(p);return x+n;}
i32 release(own i32* p){free(p);return 0;}
type Ref=fn_ref(i32)->i32;
i32 apply(Ref f,i32 n){return f(n);}
i32 sync(i32 n){return n;}
"""

LIFETIMES = [
    "auto p=alloc(3);return await id(1)+release(move p);",
    "auto p=alloc(3);return pair(await id(1),release(move p));",
    "auto p=alloc(3);return consume(move p,await id(1));",
    "return consume(alloc(1),await id(1));",
    "i32 x=1;return read(&x,await id(1));",
    "i32 x=1;auto p=&x;return read(p,await id(1));",
    "i32 x=1;auto p=&x;return await id(1)+*p;",
    "auto a=[1];return first(view(a,0,1),await id(1));",
    "auto a=[1];auto s=view(a,0,1);return first(s,await id(1));",
    "auto f=sync;return apply(borrow_fn(f),await id(1));",
    "i32 x=0;x=1+await id(1);return x;",
    "arena r{return 1+await id(1);}",
    "auto a=id(1);return await a+await a;",
    "scope {auto a=spawn id(1);return await a+await a;}",
]

# Borrowed arguments to a completed synchronous call are dead before
# the suspension. Likewise, the allocation starts only after its input
# is ready and the owner is released before the next suspension.
RELEASED = PREFIX+"""async i32 answer(){
    i32 x=20;
    auto p=&x;
    auto a=await id(read(p,1));
    auto buffer=[a];
    auto s=view(buffer,0,1);
    auto b=await id(s[0]);
    auto owner=alloc(await id(40));
    #check(*owner==40);
    return pair(release(move owner),a+await id(b));
}
"""

TRAPS = [
    ("T0002", "return 1/0+await fail();"),
    ("T0003", "return await fail()+1/0;"),
    ("T0001", "return 2147483647+await id(1);"),
    ("T0004", "return 1+await positive(await id(0));"),
]


def limits(src):
    # Parameter snapshots and current values occupy 2*4095 words. The
    # remaining two words hold one completed operand and the awaited
    # result. A long left spine reuses its operand slot at each step.
    args = ",".join([f"u8[256] a{i}" for i in range(15)]+["u8[255] tail"])
    for expr, error in [
        ("1+await id(41)", None),
        ("1+1+await id(40)", None),
        ("1+(1+await id(40))", "E0200"),
    ]:
        src.write_text("module bound;"+ID+f"async i32 large({args}){{return {expr};}}")
        check(src, stages=[ZERO])
        check(src, error, SEEDS)


def main():
    from test_seed_async_callbacks import strict

    with tempfile.TemporaryDirectory(dir=BUILD, prefix="poll expressions ") as folder:
        src, exe = Path(folder)/"expressions.c100", Path(folder)/"answer"
        for program in (HANDLES, TYPED, FLOW, RELEASED):
            src.write_text(program)
            execute(src, exe, "answer", 42, clock=5 if program == HANDLES else None)
            strict(src, "--async", "answer")
        src.write_text(INPUT)
        execute(src, exe, "answer", 42, bytes([4, 2]))
        execute(src, exe, "answer", -1, bytes([4]))
        for code, body in TRAPS:
            src.write_text(PREFIX+"async i32 fail(){await yield_now();#check(false);return 0;}"
                           "async i32 positive(i32 n) #requires(n>0){return n;}"
                           "async i32 answer(){"+body+"}")
            execute(src, exe, "answer", code)
        for body in LIFETIMES:
            src.write_text(PREFIX+"async i32 answer(){"+body+"}")
            check(src, "E0500")
        for code, function in [
            ("E0400", "async i32 bad(){return 1+await id(true);}"),
            ("E0400", "async i32 bad(){return 1+await id(1)+true;}"),
            ("E0600", "#noalloc async i32 bad(){return 1+await id(1);}"),
            ("E0600", "#effects(suspend) async i32 bad(){return await id(await id(1));}"),
        ]:
            src.write_text(PREFIX+function)
            check(src, code)
        limits(src)
        src.write_text(PREFIX+"async i32 answer(){return consume(alloc(1),await id(2));}")
        for cc in STAGES:
            exe.write_bytes(b"previous")
            run(cc, "build", src, "--async", "answer", "-o", exe, env=NO_TOOLS, status=1)
            assert exe.read_bytes() == b"previous"
    print("Seed nested awaits, typed frame spills, operand order, traps and lifetime checks passed")


if __name__ == "__main__":
    main()
