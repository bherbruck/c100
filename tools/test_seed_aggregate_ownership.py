"""Seed whole-object allocation, ownership transfer and exclusive loans."""
import os
from pathlib import Path
import tempfile

from test_seed_borrowed import BUILD, NO_TOOLS, STAGES, check, compare, run


RECORDS = """module packets;
struct Stamp { u8 flag; u64 serial; bool live; };
struct Packet { Stamp[2] marks; i16 code; u8[3] bytes; };
type Owner=own Packet*;
type Snapshot=Packet;
#pure Snapshot read(Packet* source){return *source;}
#effects(alloc) Owner create(Packet value){return alloc(value);}
void store(mut Packet* p, Packet v){*p=v;}
Owner relay(Owner p){*p=*p;return move p;}
i32 main(){
    auto stamp=Stamp{flag:1,serial:18446744073709551615,live:true};
    Packet original=Packet{marks:[stamp,stamp],code:-32768,bytes:[0,1,42]};
    auto p=create(original);
    original.marks[0].serial=11;
    original.bytes[2]=0;
    auto q=relay(move p);
    Packet before=read(q);
    const auto ref=&*q;
    auto get=fn[ref]()->Packet{return *ref;};
    auto saved=get();
    auto writable=&mut *q;
    store(&mut *writable,original);
    auto after=*writable;
    #check(after.marks[0].serial==11 && after.bytes[2]==0);
    #check(before.marks[0].serial==18446744073709551615);
    #check(saved.marks[1].live && saved.code==-32768);
    p=alloc(*q);
    free(q);
    *p=before;
    auto last=*p;
    free(move p);
    free(create(original));
    return cast<i32>(last.bytes[2]);
}
"""

ARRAYS = """module arrays;
enum On { No, Yes };
struct Pair { bool valid; i64 n; };
type Block=u64[2];
type Pairs=Pair[2];
type States=On[2];
#pure Block read(Block* inbuf){return *inbuf;}
void replace(mut Block* dest, Block values){*dest=values;}
own Block* build(){return alloc([18446744073709551615,12]);}
own T* relay<T>(own T* p){return move p;}
i32 main(){
    own Block* p=build();
    auto q=relay::<Block>(move p);
    auto copy=read(q);
    replace(&mut *q,[0,42]);
    auto now=*q;
    free(q);
    #check(copy[0]==18446744073709551615 && now[0]==0);
    Block original=[1,2];
    auto loan=&mut original;
    auto nested=&mut *loan;
    *nested=now;
    auto view_copy=*loan;
    original[1]=0;
    #check(view_copy[1]==42);
    Pair a=Pair{valid:true,n:-9223372036854775808};
    Pair b=Pair{valid:false,n:17};
    own Pairs* list=alloc([a,b]);
    auto saved=*list;
    *list=[b,a];
    auto changed=*list;
    free(list);
    #check(saved[0].n==-9223372036854775808 && !changed[0].valid);
    own States* flags=alloc([On.No,On.Yes]);
    const States* r=&*flags;
    auto states=*r;
    free(flags);
    #check(states[1]==On.Yes);
    auto inferred=alloc([0,1]);
    *inferred=[5,6];
    auto ints=*inferred;
    free(inferred);
    #check(ints[1]==6);
    return cast<i32>(now[1]);
}
"""

ORDER = """module order;
struct Point {i32 x;i32 y;};
type Row=u8[3];
i32 tick(mut i32* n){*n=*n+1;return *n;}
Point exchange(mut Point* p){auto first=*p;*p=Point{x:0,y:0};return first;}
void pair(Point a, Point b){#check(a.x==41 && a.y==42 && b.x==41 && b.y==42);}
i32 main(){
    i32 n=40;
    auto p=alloc(Point{x:tick(&mut n),y:tick(&mut n)});
    pair(*p,exchange(&mut *p));
    auto final=*p;
    free(p);
    #check(final.y==0 && n==42);
    arena r{
        mut Row* first=alloc(r,[1,2,3]);
        mut Row* second=alloc(r,*first);
        *first=[4,5,6];
        auto prev=*second;
        #check(prev[0]==1);
        mut Point* local=alloc(r,final);
        *local=Point{x:n,y:9};
        auto value=*local;
        #check(value.x==42 && final.x==0);
    }
    return n;
}
"""

LIB = """module objects;
pub struct Pair { u8 n; u64 value; };
pub type Row=Pair[2];
pub own Pair* make(){return alloc(Pair{n:42,value:1});}
pub Row copy(Row* p){return *p;}
"""

CLIENT = """module client;
import objects;
type Buffer=objects.Pair[2];
type Owned=own objects.Row*;
i32 main(){
    own objects.Pair* p=objects.make();
    auto v=*p;
    Owned q=alloc([v,v]);
    free(p);
    Buffer b=objects.copy(q);
    free(q);
    return cast<i32>(b[1].n);
}
"""

PREFIX = """module negative;
struct A { i32 x; };
struct B { i32 x; };
type Row=u8[2];
type List=A[2];
type Other=B[2];
type Slot=own A*;
A consume(Slot p){auto v=*p;free(p);return v;}
void transfer(A* x, Slot y){free(y);}
void swap(mut A* x, A* y){*x=*y;}
"""
OBJ = "auto a=A{x:1};"
HEAP = OBJ+"auto p=alloc(a);"
BAD = {
    "E0400": [
        OBJ+"own B* p=alloc(a);free(p);",
        HEAP+"own B* q=move p;free(q);",
        HEAP+"*p=B{x:2};free(p);",
        HEAP+"B b=*p;free(p);",
        HEAP+"i32 v=p;free(p);",
        OBJ+"auto p=&a;*p=a;",
        OBJ+"B* p=&a;",
        OBJ+"own List* p=alloc([a,a]);own Other* q=move p;free(q);",
        "own Row* p=alloc([1,2,3]);free(p);",
        "u16[2] v=[1,2];own Row* p=alloc(v);free(p);",
        "own Row* p=alloc([1,2]);*p=[false,true];free(p);",
    ],
    "E0401": [
        "own Row* p=alloc([256,0]);free(p);",
        "own Row* p=alloc([0,0]);*p=[0,256];free(p);",
    ],
    "E0500": [
        HEAP+"auto q=p;free(q);",
        HEAP+"auto q=move p;auto b=*p;free(q);",
        HEAP+"free(p);free(p);",
        HEAP+"auto b=&*p;free(p);auto q=*b;",
        HEAP+"auto b=&*p;auto f=fn[b]()->A{return *b;};free(p);auto q=f();",
        HEAP+"auto b=&mut *p;auto q=*p;*b=q;free(p);",
        HEAP+"transfer(p,move p);",
        HEAP+"*p=consume(move p);",
        HEAP+"auto q=alloc(move p);",
        HEAP+"auto q=[move p];",
        OBJ+"swap(&mut a,&a);",
        OBJ+"auto p=&a;a.x=0;auto q=*p;",
        OBJ+"auto p=&mut a;auto q=a;*p=q;",
        OBJ+"auto p=&mut a;auto q=a.x;*p=A{x:q};",
        OBJ+"auto p=&mut a;auto f=fn[a]()->A{return a;};*p=f();",
        OBJ+"auto p=&a;a=A{x:2};auto b=*p;",
        OBJ+"arena r{auto p=alloc(r,a);free(p);}",
        "Row a=[1,2];auto p=&mut a;auto b=view(a,0,1);*p=[3,4];",
        "Row a=[1,2];auto v=view(a,0,1);auto p=&mut a;auto b=v[0];",
        "Row a=[1,2];auto p=&a;a[0]=3;auto b=*p;",
        "Row a=[1,2];auto p=&mut a;auto q=a[1];*p=[3,4];",
        "own Row* p=alloc([1,2]);if(true){free(p);}",
    ],
}

# The seed has no cross-block ABI for anonymous array loan captures.
# Projections through pointers would require separate address tracking.
UNSUPPORTED = [
    HEAP+"auto v=p.x;free(p);",
    HEAP+"auto v=(*p).x;free(p);",
    HEAP+"(*p).x=2;free(p);",
    "own Row* p=alloc([1,2]);auto v=(*p)[0];free(p);",
    "own Row* p=alloc([1,2]);(*p)[0]=2;free(p);",
    "Row a=[1,2];auto p=&a;auto get=fn[p]()->Row{return *p;};auto b=get();",
]


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed objects ") as tmp:
        work = Path(tmp)
        src, out = work / "demo.c100", work / "app"
        src.with_name("objects.c100").write_text(LIB)
        for text in (RECORDS, ARRAYS, ORDER, CLIENT):
            compare(src, out, text)
        # Trigger the exact one-byte length boundary in the pointer key.
        table = ",".join(["0"]*255+["42"])
        compare(src, out, f"module full;type Big=u64[256];i32 main(){{own Big* p=alloc([{table}]);"
                "auto saved=*p;free(p);return cast<i32>(saved[255]);}")
        for code, cases in BAD.items():
            for text in cases:
                src.write_text(PREFIX+"i32 main(){"+text+"return 0;}")
                check(src, code)
        for text, code in [
            ("A* escape(){A a=A{x:1};return &a;}", "E0500"),
            ("struct Bad {Slot p;};", "E0500"),
            ("struct Bad {Row* p;};", "E0500"),
            ("type Bad=Slot[1];", "E0500"),
            ("async void bad(){auto p=alloc(A{x:1});await yield_now();free(p);}", "E0500"),
            ("#pure A bad(mut A* p){return *p;}", "E0600"),
            ("#noalloc Slot bad(A a){return alloc(a);}", "E0600"),
        ]:
            src.write_text(PREFIX+text)
            check(src, code)
        for text in UNSUPPORTED:
            src.write_text(PREFIX+"i32 main(){"+text+"return 0;}")
            check(src, stages=STAGES[:1])
            check(src, "E0200", STAGES[1:])
        src.write_text(PREFIX+"i32 main(){"+HEAP+"*p=consume(move p);return 0;}")
        out.write_bytes(b"old")
        for cc in STAGES:
            run(cc, "build", src, "-o", out, env=NO_TOOLS, status=1)
            assert out.read_bytes()==b"old"
        # Trap while constructing a field, before any allocation.
        compare(src, out, PREFIX+"i32 main(){free(alloc(A{x:2147483647+1}));return 0;}", b"T0001")
        # Force allocation failure and check that it names the entire alloc call.
        src.write_text(PREFIX+"i32 main(){free(alloc(A{x:42}));return 0;}")
        unit = work/"unit.c"
        unit.write_bytes(run(STAGES[3], "emit-c", src)[0] +
                         b"\nvoid *__wrap_malloc(size_t size){(void)size;return NULL;}\n")
        lo = src.read_bytes().index(b"alloc(A{x:42})")
        hi = lo + len(b"alloc(A{x:42})")
        for opt in ("-O0", "-O2"):
            run(os.environ.get("CC","cc"), "-std=c99", "-pedantic-errors", opt, "-fstrict-aliasing",
                "-fno-builtin-malloc", "-Wl,--wrap=malloc", "-include", "compiler/seed_rt.h",
                unit, "-o", out)
            assert run(out, status=101)[1] == f"T0007 at [{lo},{hi})\n".encode()
    print("Seed aggregate allocation, loans, nominal types, guards and rollback passed")


if __name__ == "__main__":
    main()
