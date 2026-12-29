"""Whole Option and Result storage, lifetime, branch joins and constructor hints."""
from pathlib import Path
import tempfile

from test_seed_borrowed import BUILD, NO_TOOLS, STAGES, check, compare, run


OWNERS = """module demo;
type Data=Option<u8>;
struct Entry { Data data; u8[3] bytes; };
enum Error{Empty,Other};
type Reply=Result<Entry,Error>;
#pure u8 code(Option<u8>* v){
    match(*v){ Some(n)=>{return n;} None=>{return 0;} }
}
void clear(mut Option<u8>* v){*v=None;}
void write(mut Data* v,u8 n){ *v=Some(n); }
own Reply* create(){return alloc(Ok(Entry{data:Some(42),bytes:[10,20,30]}));}
own Reply* move_it(own Result<Entry,Error>* x){return move x;}
u8 take(own Reply* x){
    match(*x){
        Ok(entry)=>{free(x);return code(&entry.data);}
        Err(e)=>{free(x);return 0;}
    }
}
u8 read(own Data* x) {
    match(*x) { Some(n)=>{free(x);return n;} None=>{free(x);return 0;} }
}
i32 main(){
    own Option<u8>* a=alloc(Some(42));
    #check(code(a)==42);
    clear(&mut *a);
    #check(code(&*a)==0);
    write(&mut *a,41);
    auto b=move a;
    #check(read(move b)==41 && read(alloc(Some(42)))==42);
    auto h=alloc(Entry{data:None,bytes:[1,2,3]});
    write(&mut h.data,41);
    #check(code(&h.data)==41);
    auto r=alloc(h.data);
    free(h);
    *r=None;
    free(r);
    auto x=create();
    auto copy=*x;
    *x=Err(Error.Empty);
    #check(take(move x)==0);
    auto sink=move_it(alloc(copy));
    arena a1 {
        mut Option<u8>* e=alloc(a1,Some(42));
        clear(&mut *e);
        #check(code(&*e)==0);
    }
    return cast<i32>(take(move sink));
}
"""

IMMEDIATE = """module reads;
type Data=Option<u8[9]>;
type Reply=Result<Data,u8>;
struct Cell { Reply data; };
usize next(mut i32* calls) { *calls=*calls+1; return 1; }
Result<u8,u8> take(Reply* p) {
    auto item=(*(&*p))?;
    match(item) {
        Some(bytes)=>{return Ok(bytes[8]);}
        None=>{return Err(1);}
    }
}
i32 prior(Reply value,mut Reply* p) {
    *p=Err(17);
    match(take(&value)) { Ok(n)=>{return cast<i32>(n);} Err(e)=>{return 0;} }
}
i32 main() {
    auto row=Cell{data:Ok(Some([0,1,2,3,4,5,6,7,42]))};
    auto rows=[row,row];
    i32 calls=0;
    auto copy=*(&rows[next(&mut calls)].data);
    #check(calls==1 && prior(*(&mut row.data),&mut row.data)==42);
    match(take(&row.data)) { Err(e)=>{#check(e==17);} Ok(v)=>{#check(false);} }
    auto p=alloc(copy);
    auto saved=*(&*p);
    *p=Ok(None);
    auto absent=*(&mut *p);
    free(p);
    match(take(&absent)) { Err(e)=>{#check(e==1);} Ok(v)=>{#check(false);} }
    match(take(&saved)) { Ok(n)=>{return cast<i32>(n);} Err(e)=>{return 0;} }
}
"""


BRANCHES = """module branches;
type Variant=Result<Option<u64>,i64>;
type Storage=own Variant*;
Storage next(bool success){
    if(success){return alloc(Ok(Some(18446744073709551615)));}
    return alloc(Err(-9223372036854775808));
}
void bump(mut u64* p){*p=*p-1;}
u64 extract(Storage x){
    match(*x){
        Err(e)=>{free(x);#check(e==-9223372036854775808);return 0;}
        Ok(inner)=>{
            auto child=alloc(inner);
            free(x);
            match(*child){
                Some(n)=>{free(child);bump(&mut n);return n;}
                None=>{free(child);return 1;}
            }
        }
    }
}
void joined(own Variant* p){
    match(*p){Ok(v)=>{auto q=move p;free(q);} Err(e)=>{free(p);}}
    p=alloc(Ok(None));
    #check(extract(move p)==1);
}
i32 main(){
    #check(extract(next(true))==18446744073709551614);
    #check(extract(next(false))==0);
    joined(next(false));
    joined(next(true));
    own Result<Option<u64>,i64>* p=alloc(Err(-2));
    *p=Ok(Some(43));
    return cast<i32>(extract(move p));
}
"""

FIELDS = """module nested;
type Bytes=u8[4];
type Packet=Result<Bytes,u32>;
struct Cell{Packet data;};
struct Batch{Cell[2] cells;};
void replace(mut Packet* p){*p=Ok([0,1,2,42]);}
usize select(mut u8* p){*p=*p+1;return 1;}
i32 main(){
    auto e=Cell{data:Err(10)};
    auto b=alloc(Batch{cells:[e,e]});
    u8 n=0;
    replace(&mut b.cells[select(&mut n)].data);
    #check(n==1);
    auto snapshot=alloc(b.cells[1].data);
    b.cells[1].data=Err(5);
    free(b);
    match(*snapshot){
        Ok(bytes)=>{free(snapshot);return cast<i32>(bytes[3]);}
        Err(code)=>{free(snapshot);return 0;}
    }
}
"""

GENERIC = """module code;
own T* owned<T>(T value){return alloc(value);}
T release<T>(own T* p){auto copy=*p;free(p);return copy;}
i32 main(){
    auto f=fn(Option<u8>* p)->u8{
        match(*p){Some(n)=>{return n;} None=>{return 0;}}
    };
    auto p=owned::<Option<u8>>(Some(42));
    #check(f(p)==42);
    auto q=release::<Option<u8>>(move p);
    return cast<i32>(f(&q));
}
"""

LIB = """module packets;
pub type Item=Result<Option<u16>,u64>;
pub own Item* make(){return alloc(Ok(Some(65535)));}
pub void reset(mut Item* p){*p=Err(18446744073709551615);}
"""
CLIENT = """module client;
import packets;
i32 main(){
    own Result<Option<u16>,u64>* p=packets.make();
    packets.Item old=*p;
    packets.reset(&mut *p);
    match(*p){
        Err(n)=>{#check(n==18446744073709551615);}
        Ok(item)=>{#check(false);}
    }
    free(p);
    match(old){
        Ok(item)=>{
            match(item){
                Some(n)=>{#check(n==65535);return 42;}
                None=>{return 1;}
            }
        }
        Err(n)=>{return 2;}
    }
}
"""

PREFIX = """module rejected;
type T=Option<u8>;
type R=Result<u8,bool>;
type Ref=T*;
type Own=own T*;
struct S{T field;};
void two(T* a,mut T* b){}
void tx(mut T* a,T b){}
T drop(own T* p){auto old=*p;free(p);return old;}
"""
OWNER = "own T* p=alloc(None);"
BOX = "auto p=alloc(S{field:None});"
BAD = {
    "E0400": [
        "own T* p=alloc(Err(true));free(p);",
        "own T* p=alloc(Ok(42));free(p);",
        OWNER+"*p=Err(false);free(p);",
        "T x=None;*(&mut x)=Some(1);",
        OWNER+"auto q=&*p;*q=None;free(p);",
        "T x=None;R* v=&x;",
        "T x=None;Option<i8>* v=&x;",
        "R x=Err(false);Result<u8,u8>* p=&x;",
        "R x=Err(false);Result<i8,bool>* p=&x;",
        "Option<Option<u8>> x=None;Option<Option<i8>>* p=&x;",
        "own R* p=alloc(Err(false));*p=Err(1);free(p);",
        "R r=Err(true);own T* p=alloc(r);free(p);",
        "auto p=alloc(Some(1));free(p);",
        "free(alloc(None));",
        "auto p=alloc(None);",
    ],
    "E0401": [
        "own T* p=alloc(Some(256));free(p);",
        OWNER+"*p=Some(256);free(p);",
    ],
    "E0500": [
        OWNER+"auto q=p;free(p);",
        OWNER+"free(p);free(p);",
        OWNER+"auto q=&*p;free(p);auto old=*q;",
        OWNER+"auto q=&*p;match(*p){Some(v)=>{free(p);}None=>{free(p);}}auto old=*q;",
        OWNER+"auto q=&*p;auto r=move p;auto old=*q;free(r);",
        OWNER+"auto q=&mut *p;auto x=*p;*q=None;free(p);",
        OWNER+"auto q=&*p;tx(&mut *p,*q);free(p);",
        OWNER+"*p=drop(move p);",
        OWNER+"two(p,&mut *p);free(p);",
        OWNER+"match(*p){Some(n)=>{free(p);}None=>{}}",
        OWNER+"match(*p){Some(n)=>{return 0;}None=>{free(p);}}",
        OWNER+"match(*p){Some(n)=>{free(p);}None=>{free(p);}}free(p);",
        OWNER+"match(*p){Some(n)=>{auto q=&*p;free(p);auto x=*q;}None=>{free(p);}}",
        OWNER+"match(*p){Some(n)=>{auto q=alloc(n);}None=>{}}free(p);",
        OWNER+"auto q=alloc(move p);free(q);",
        OWNER+"auto q=&p;free(p);",
        "T x=Some(1);auto m=&mut x;auto old=x;*m=None;",
        "T x=Some(1);auto m=&x;x=None;auto old=*m;",
        "T x=Some(1);auto m=&mut x;match(x){Some(n)=>{} None=>{}}*m=None;",
        "T x=Some(1);auto m=&mut x;auto another=alloc(x);*m=None;free(another);",
        "T x=Some(1);tx(&mut x,x);",
        "T x=Some(1);tx(&mut x,*(&x));",
        "T x=Some(1);auto p=&mut x;auto y=*(&x);*p=None;",
        "T x=Some(1);auto p=&x;auto y=*(&mut x);auto z=*p;",
        "T x=Some(1);auto p=&mut x;auto q=&*p;*p=None;auto val=*q;",
        "T x=Some(1);auto p=&x;auto q=&mut *p;",
        "T x=None;auto p=&x;auto q=alloc(p);free(q);",
        BOX+"auto q=&p.field;free(p);auto old=*q;",
        BOX+"auto q=&mut p.field;auto copy=*p;*q=None;free(p);",
        "T x=None;auto p=&mut x;auto f=fn[p]()->T{return *p;};",
        OWNER+"auto f=fn[p]()->T{return *p;};free(p);",
    ],
}

DECLS = [
    ("T* f(){T x=None;return &x;}", "E0500"),
    ("Option<u8>* f(){T x=None;return &x;}", "E0500"),
    ("struct Bad{Own state;};", "E0500"),
    ("struct Bad{Option<u8>* state;};", "E0500"),
    ("type Bad=Ref*;", "E0500"),
    ("type Bad=Option<Ref>;", "E0500"),
    ("type Bad=Option<Option<u8>*>;", "E0500"),
    ("type Bad=Option<own Option<u8>*>;", "E0500"),
    ("type Bad=Result<mut Option<u8>*,i32>;", "E0500"),
    ("type Bad=Result<Own,u8>;", "E0500"),
    ("#pure T f(mut T* p){return *p;}", "E0600"),
    ("#noalloc own Option<u8>* f(){return alloc(Some(1));}", "E0600"),
    ("async i32 f(){own T* p=alloc(None);await yield_now();free(p);return 0;}", "E0500"),
    ("async i32 f(){T x=None;auto p=&x;await yield_now();auto old=*p;return 0;}", "E0500"),
]


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed tagged owners ") as tmp:
        src, out = Path(tmp)/"main.c100", Path(tmp)/"app"
        src.with_name("packets.c100").write_text(LIB)
        for text in (OWNERS, IMMEDIATE, BRANCHES, FIELDS, GENERIC, CLIENT):
            compare(src, out, text)
        # Overflow before allocating, a fault while evaluating a replacement
        # value and a failed projected borrow all keep their original spans.
        for body, trap in [
            ("own T* p=alloc(Some(255+1));free(p);", b"T0001"),
            (OWNER+"*p=Some(1/0);free(p);", b"T0002"),
            ("auto e=S{field:None};auto p=alloc([e]);auto q=&(*p)[1].field;free(p);", b"T0006"),
        ]:
            compare(src, out, PREFIX+"i32 main(){"+body+"return 0;}", trap)
        for code, examples in BAD.items():
            for body in examples:
                src.write_text(PREFIX+"i32 main(){"+body+"return 0;}")
                check(src, code)
        for decl, code in DECLS:
            src.write_text(PREFIX+decl)
            check(src, code)

        # No owner may remain live on just one normal continuation.
        src.write_text(PREFIX+"i32 main(){"+OWNER+
                       "match(*p){Some(n)=>{free(p);}None=>{}}return 0;}")
        for cc in STAGES:
            out.write_bytes(b"previous output")
            run(cc, "build", src, "-o", out, env=NO_TOOLS, status=1)
            assert out.read_bytes() == b"previous output"

        # Pointer decoration preserves the tagged layout depth limit.
        for depth in (32, 33, 48, 49):
            tag = "Option<"*depth+"u8"+">"*depth
            src.write_text(f"module depth;i32 main(){{own {tag}* p=alloc(None);free(p);return 0;}}")
            check(src, stages=STAGES[:1])
            check(src, "E0200" if depth == 49 else None, stages=STAGES[1:])

        # A shared pointer to a tagged value can cross a lifted lambda interface.
        src.write_text(PREFIX+"i32 main(){T v=None;auto p=&v;"
                       "auto f=fn[p]()->T{return *p;};auto value=f();return 0;}")
        check(src)
    print("Seed tagged owners, loans, match joins, typed storage and rollback passed")


if __name__ == "__main__":
    main()
