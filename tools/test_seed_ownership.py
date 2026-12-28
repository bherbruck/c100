"""Differential tests for the seed's i32 ownership and loan profile."""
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


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed owners ") as tmp:
        src, out = Path(tmp) / "owner.c100", Path(tmp) / "app"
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
            body("own u8* small=alloc(cast<u8>(42));free(small);"),
            body("u8 x=42;auto p=alloc(x);free(p);"),
            body(OWNER+"Option<i32> o=Some(42);match(o){Some(n)=>{free(p);}None=>{free(p);}}"),
            body("", "Option<i32> get(Option<i32> o){auto x=alloc(1);free(x);return Some(o?);}"),
        ]:
            src.write_text("module limited;"+snippet)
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
