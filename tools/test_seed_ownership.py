"""Differential tests for the seed's scalar ownership and loan profile."""
from pathlib import Path
import tempfile

from test_seed_borrowed import BUILD, NO_TOOLS, ROOT, STAGES, check, compare, run
from test_sema import OWNER, PAIR, body


TRANSFERS = """module transfers;
#pure i32 read(i32* p){ return *p; }
own i32* take(own i32* item){ return move item; }
#effects(alloc) own i32* create(i32 x){return alloc(x);}
void add(mut i32* dest, i32* delta){*dest=*dest+*delta;}
i32 main(){
    own i32* first=create(10);
    auto second=take(move first);
    first=alloc(32);
    add(&mut *second, first);
    auto shared=&*second;
    auto copy=shared;
    auto get=fn[copy]()->i32{return *copy;};
    auto also=get;
    i32 n=also();
    *second=0;
    free(first);
    free(move second);
    free(create(1));
    free(alloc(1));
    return n;
}
"""
FLOW = """module flow;
i32 consume(own i32* p, bool early){
    i32 value=*p;
    if(early){free(p);return value;}
    auto q=move p;
    free(q);
    return value;
}
i32 main(){
    auto p=alloc(1);
    while(*p<42){
        i32 n=*p+1;
        free(p);
        p=alloc(n);
        auto tmp=alloc(*p);
        if(n<10){free(tmp);continue;}
        free(tmp);
        if(n==42){break;}
    }
    auto q=alloc(0);
    if(*p==42){free(q);}else{free(q);}
    q=alloc(42);
    #check(consume(move q,true)==42);
    return consume(move p,false);
}
"""
LOANS = """module loans;
i32 read(i32* x){return *x;}
void swap(mut i32* a, mut i32* b){
    auto held=*a;
    *a=*b;
    *b=held;
}
i32 main(){
    i32 x=0;
    i32 y=1;
    mut i32* outer=&mut x;
    auto inner=&mut *outer;
    *inner=20;
    *outer=*outer+22;
    swap(&mut x,&mut y);
    i32* q=&y;
    auto z=q;
    auto n=read(z);
    y=1;
    return n;
}
"""
ARENAS = """module arenas;
i32 get(i32* x){return *x;}
i32 main(){
    i32 n=0;
    arena a {
        auto x=alloc(a,40);
        while(n<3){
            arena b {
                auto y=alloc(b,n);
                n=n+1;
                if(*y==0){continue;}
                *x=*x+*y;
                break;
            }
        }
        auto ref=&*x;
        auto read=fn[ref]()->i32{return *ref;};
        #check(read()==41);
        *x=42;
        return get(&*x);
    }
}
"""
TAKE = "i32 take(own i32* q){free(q);return 2;}"
SET = "i32 set(mut i32* p){*p=2;return *p;}"
CAPTURE = OWNER + "auto r=&*p;auto f=fn[r]()->i32{return *r;};"
REJECTIONS = [
    body(OWNER),
    body(OWNER+"free(p);free(p);"),
    body(OWNER+"free(p);auto q=move p;free(q);"),
    body(OWNER+"auto q=move p;auto n=*p;free(q);"),
    body(OWNER+"auto q=move p;auto r=move p;free(q);free(r);"),
    body(OWNER+"auto q=p;free(p);free(q);"),
    body(OWNER+"p=alloc(2);free(p);"),
    body(OWNER+"auto q=&*p;free(p);auto n=*q;"),
    body(OWNER+"auto q=&*p;auto r=q;free(p);auto n=*r;"),
    body(OWNER+"auto r=&*p;auto q=move p;auto n=*r;free(q);"),
    body(OWNER+"auto r=&mut *p;auto n=*p;*r=n;free(p);"),
    body(OWNER+"auto q=alloc(move p);"),
    body(OWNER+"auto q=[move p];"),
    body(OWNER+"auto q=fn[p]()->i32{return *p;};free(p);"),
    body(OWNER+"auto n=take(p);",TAKE),
    body(OWNER+"*p=take(move p);",TAKE),
    body(OWNER+"pair(p,move p);","void pair(i32* a,own i32* b){free(b);}"),
    body(OWNER+"pair(move p,p);","void pair(own i32* a,i32* b){free(a);}"),
    body(OWNER+"pair(&mut *p,p);",PAIR),
    body(OWNER+"if(true){free(p);}"),
    body(OWNER+"while(false){free(p);}free(p);"),
    body("while(false){auto p=alloc(1);break;}"),
    body("while(false){auto p=alloc(1);continue;}"),
    body("if(true){auto p=alloc(1);}"),
    body("", "void bad(own i32* p){}"),
    body("", "own i32* bad(){auto p=alloc(42);return p;}"),
    body("", "i32* leak(){i32 x=1;return &x;}"),
    body("", "struct Bad{own i32* p;};"),
    body("", "struct Bad{i32* p;};"),
    body("i32 x=1;auto p=&mut x;auto q=p;"),
    body("i32 x=1;auto p=&mut x;auto q=&mut *p;*p=1;*q=2;"),
    body("i32 x=1;auto p=&mut x;auto y=x;*p=2;"),
    body("i32 x=1;auto p=&x;auto q=&mut *p;"),
    body("i32 x=1;auto p=&x;x=3;auto n=*p;"),
    body("i32 x=1;auto p=&mut x;while(*p==x){}"),
    body("i32 x=1;auto p=&x;auto f=fn[p]()->i32{return *p;};while(f()==set(&mut x)){}", SET),
    body("i32 x=1;pair(&mut x,&x);", PAIR),
    body("i32 x=1;x=set(&mut x);", SET),
    body("i32 x=1;auto p=&mut x;auto f=fn[&x]()->i32{return x;};*p=2;"),
    body("i32 x=1;auto f=fn[&x](i32 a)->i32{return x;};auto y=f(set(&mut x));", SET),
    body("i32 x=1;auto y=fn[&x](mut i32* q)->i32{return x;}(&mut x);"),
    body(CAPTURE+"auto copy=f;*p=42;auto y=copy();free(p);"),
    body(CAPTURE+"auto copy=f;free(p);auto y=copy();"),
    body(OWNER+"auto r=&*p;free(p);auto f=fn[r]()->i32{return *r;};"),
    body(OWNER+"auto r=&*p;auto f=fn[r](i32 n)->i32{return *r;};auto y=f(take(move p));",TAKE),
    body("arena a{auto p=alloc(a,1);free(p);}"),
    body("arena a{auto p=alloc(a,1);auto q=move p;}"),
    body("arena a{arena b{auto x=alloc(a,1);}}"),
    body("", "i32* leak(){arena r{auto x=alloc(r,1);return &*x;}}"),
]


# The two address-width types deliberately have the same C representation
# as a 64-bit integer. They still have distinct C100 identities.
SCALARS = [
    ("i8", "-128", "127"), ("u8", "0", "255"),
    ("i16", "-32768", "32767"), ("u16", "0", "65535"),
    ("i32", "-2147483648", "2147483647"), ("u32", "0", "4294967295"),
    ("i64", "-9223372036854775808", "9223372036854775807"),
    ("u64", "0", "18446744073709551615"),
    ("isize", "-9223372036854775808", "9223372036854775807"),
    ("usize", "0", "18446744073709551615"),
    ("bool", "false", "true"),
    ("State", "State.Low", "State.High"),
]


def scalar_program():
    parts = ["module scalars;enum State{Low,High};"]
    calls = []
    for i, (ty, low, high) in enumerate(SCALARS):
        # An expected pointer slot supplies literal width on allocation.
        # auto takes the actual initializer type, including enum identity.
        parts.append(f"""
type Item{i}={ty};
type Holder{i}=own Item{i}*;
type Loan{i}=Item{i}*;
type Write{i}=mut Item{i}*;
type Getter{i}=fn_ref()->{ty};
#pure {ty} read{i}(Loan{i} p){{return *p;}}
#effects(external) void set{i}(Write{i} p,{ty} n){{*p=n;}}
{ty} invoke{i}(Getter{i} cb){{return cb();}}
Holder{i} create{i}(){{return alloc({low});}}
own {ty}* pass{i}(Holder{i} src){{return move src;}}
void test{i}(){{
    own {ty}* p=alloc({high});
    #check(read{i}(p)=={high});
    auto q=pass{i}(move p);
    set{i}(&mut *q,{low});
    {ty}* shared=&*q;
    auto getter=fn[shared]()->{ty}{{return *shared;}};
    #check(invoke{i}(borrow_fn(getter))=={low});
    *q={high};
    #check(*q=={high});
    free(move q);
    p=create{i}();
    #check(*p=={low});
    free(p);
    free(pass{i}(alloc({high})));
    {ty} local={low};
    mut {ty}* alias=&mut local;
    auto again=&mut *alias;
    *again={high};
    #check(*alias=={high});
    auto inferred=alloc(local);
    #check(*inferred=={high});
    free(inferred);
    arena r {{
        Write{i} a=alloc(r,{low});
        #check(*a=={low});
        *a={high};
        #check(read{i}(&*a)=={high});
        set{i}(alloc(r,local),{low});
    }}
}}
""")
        calls.append(f"test{i}();")
    parts.append("i32 main(){" + "".join(calls) + "return 42;}")
    return "\n".join(parts)


TYPED = scalar_program()
QUALIFIED = """module qualified;
import prim;
type Ptr=own prim.Word*;
#pure prim.Word read(prim.Word* arg){return *arg;}
void modify(mut prim.Word* arg){*arg=18446744073709551615;}
own T* relay<T>(own T* x){return move x;}
i32 main(){
    Ptr p=prim.make();
    #check(read(p)==0);
    modify(&mut *p);
    auto q=relay::<u64>(move p);
    #check(read(q)==18446744073709551615);
    free(q);
    prim.State local=prim.State.One;
    mut prim.State* m=&mut local;
    *m=prim.State.Two;
    #check(local==prim.State.Two);
    return 42;
}
"""

TYPED_BAD = {
    "E0400": [
        "own u8* p=alloc(cast<i8>(42));free(p);",
        "own bool* p=alloc(1);free(p);",
        "own u32* p=alloc(false);free(p);",
        "own i64* p=alloc(0);own isize* q=move p;free(q);",
        "own usize* p=alloc(0);own u64* q=move p;free(q);",
        "own bool* p=alloc(true);*p=0;free(p);",
        "u8 n=42;u16* p=&n;",
        "arena r{auto n=otherMut(alloc(r,42));}",
        "u8 n=42;auto p=&n;*p=3;",
        "own u16* p=alloc(3);u32 a=*p;free(p);",
        "own bool* p=alloc(false);bool b=p;free(p);",
        "u8 n=42;auto p=&n;auto z=*n;",
        "u32 n=1;auto p=&n;bool b=p==p;",
        "u32 n=1;auto p=&n;u32 z=cast<u32>(p);",
        "own u64* p=alloc(42);auto n=other(p);free(p);",
        "own Left* p=alloc(Right.X);free(p);",
        "own Left* p=alloc(Left.X);*p=Right.X;free(p);",
        "own Left* p=alloc(0);free(p);",
    ],
    "E0401": [
        "own u8* p=alloc(256);free(p);",
        "own i8* p=alloc(-129);free(p);",
        "own u64* p=alloc(18446744073709551616);free(p);",
        "own i64* p=alloc(0);*p=-9223372036854775809;free(p);",
    ],
    "E0500": [
        "own u64* p=alloc(42);auto q=p;free(q);",
        "own i8* p=alloc(-1);free(p);free(p);",
        "own u16* p=alloc(1);auto q=move p;auto n=*p;free(q);",
        "own bool* p=alloc(true);auto r=&*p;free(p);auto b=*r;",
        "own i64* p=alloc(1);auto r=&*p;auto q=move p;auto x=*r;free(q);",
        "own usize* p=alloc(0);auto r=&mut *p;auto n=*p;*r=n;free(p);",
        "own i16* p=alloc(9);auto r=&*p;auto f=fn[r]()->i16{return *r;};"
        "free(p);auto n=f();",
        "bool flag=false;auto p=&mut flag;bool n=flag;*p=n;",
        "u16 n=1;auto p=&mut n;while(*p==n){}",
        "Left a=Left.X;auto p=&a;a=Left.X;auto n=*p;",
        "u8 n=1;auto p=&mut n;auto f=fn[n]()->u8{return n;};*p=f();",
        "own u8* p=alloc(1);auto q=alloc(move p);",
        "own u16* p=alloc(1);auto q=&p;free(p);",
        "own bool* p=alloc(true);auto q=[move p];",
        "own u32* p=alloc(1);if(true){free(p);}",
        "arena r{mut i64* p=alloc(r,0);free(p);}",
        "arena r{mut u16* p=alloc(r,0);auto q=move p;}",
        "arena r{arena b{mut i8* p=alloc(r,-1);}}",
    ],
}
TYPED_PREFIX = ("module demo;enum Left{X};enum Right{X};"
                "usize other(usize* n){return *n;}i8 otherMut(mut i8* p){return *p;}")


def typed_checks(src, out):
    compare(src, out, TYPED)
    src.with_name("prim.c100").write_text("module prim;pub type Word=u64;pub enum State{One,Two};"
                                          "pub own Word* make(){return alloc(0);}")
    compare(src, out, QUALIFIED)
    for code, cases in TYPED_BAD.items():
        for text in cases:
            src.write_text(TYPED_PREFIX + "i32 main(){" + text + "return 0;}")
            check(src, code)
    for ty, expression in [
        ("i8", "127+1"), ("u8", "0-1"),
        ("i64", "-9223372036854775808/-1"), ("u64", "18446744073709551615+1"),
    ]:
        compare(src, out, f"module trap;i32 main(){{own {ty}* p=alloc(0);"
                f"*p={expression};free(p);return 0;}}", b"T0001")
    for code, text in [
        ("E0500", "type N=u16;N* escape(){N n=1;return &n;}"),
        ("E0500", "type P=own u32*;struct Bad{P item;};"),
        ("E0500", "type P=own bool*;async void bad(P p){free(p);}"),
        ("E0500", "async void bad(){own i64* p=alloc(1);await yield_now();free(p);}"),
        ("E0600", "#pure u64 impure(mut u64* n){return *n;}"),
        ("E0600", "#noalloc void bad(){auto p=alloc(false);free(p);}"),
    ]:
        src.write_text("module demo;" + text)
        check(src, code)


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed owners ") as tmp:
        src, out = Path(tmp) / "owner.c100", Path(tmp) / "app"
        typed_checks(src, out)
        for example in ("ownership", "regions"):
            compare(src, out, (ROOT / f"examples/{example}.c100").read_text(), status=0)
        for text in (TRANSFERS, FLOW, LOANS, ARENAS):
            compare(src, out, text)
        compare(src, out, "module overflow;i32 main(){auto p=alloc(2147483647);"
                "*p=*p+1;free(p);return 0;}", b"T0001")
        for snippet in REJECTIONS:
            src.write_text("module demo;"+snippet)
            check(src, "E0500")
        for code, snippet in [
            ("E0400", body("auto x=1;auto p=&x;*p=42;")),
            ("E0400", body(OWNER+"auto b=p==p;free(p);")),
            ("E0600", body("", "#pure void bad(mut i32* p){*p=1;}")),
            ("E0600", body("", "#noalloc void bad(){free(alloc(1));}")),
            ("E0600", body("", "#pure void f(){g();}void g(){free(alloc(1));}")),
            ("E0600", body("", "#noalloc void f(){arena a{auto p=alloc(a,1);}}")),
        ]:
            src.write_text("module demo;"+snippet)
            check(src, code)
        for snippet in [
            body("auto p=alloc([42]);free(p);"),
            body("auto p=alloc(Box{x:1});free(p);", "struct Box{i32 x;};"),
            body(OWNER+"Option<i32> o=Some(42);match(o){Some(n)=>{free(p);}None=>{free(p);}}"),
        ]:
            src.write_text("module objects;"+snippet)
            check(src)
        # A match finishes its subject before either owner flow begins.
        # Early propagation can exit in the middle of an expression.
        src.write_text("module limited;"+body("",
            "Option<i32> get(Option<i32> o){auto x=alloc(1);free(x);return Some(o?);}"))
        check(src, stages=STAGES[:1])
        check(src, "E0200", STAGES[1:])
        # Stage zero finds the leaked owner on the skipping branch at
        # the return. The seed diagnoses the state change at the operator.
        src.write_text("module short;"+body(OWNER+"bool b=true&&take(move p);",
                       "bool take(own i32* p){free(p);return true;}"))
        check(src, "E0500", STAGES[:1])
        check(src, "E0500", STAGES[1:])
        # At most 30 simultaneous declarations. Sequential blocks recycle slots.
        for n in (30,31):
            names = [f"v{i}" for i in range(n)]
            scope = "{"+"".join(f"auto {x}=alloc(1);" for x in names)
            scope += "".join(f"free({x});" for x in names)+"}"
            src.write_text("module limit;"+body(scope*2))
            check(src, stages=STAGES[:1])
            check(src, "E0200" if n > 30 else None, STAGES[1:])
        src.write_text("module bad;"+body(CAPTURE+"free(p);auto n=f();"))
        out.write_bytes(b"old")
        for cc in STAGES:
            _, error = run(cc, "build", src, "-o", out, env=NO_TOOLS, status=1)
            assert b"E0500" in error and out.read_bytes() == b"old"
    print("Seed owner transfers, mutable loans, captured pointers, arenas and joins passed")


if __name__ == "__main__":
    main()
