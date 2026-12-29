"""Seed aggregate owners, projections, ownership transfer and exclusive loans."""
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

PROJECTIONS = """module projected;
type Row=i32[2];
type Op=fn(i32)->i32;
struct Item { bool ok; Row data; u64 serial; };
struct Table { Item[2] list; Op act; };
#pure i32 read(Table* src, usize i){return src.list[i].data[0];}
#pure i32 first(Row* p){return (*p)[0];}
i32 plus(i32 n){return n+1;}
i32 twice(i32 n){return n*2;}
usize touch(mut Table* p){
    p.list[1].data[0]=41;
    return 1;
}
usize bump(mut Row* p){
    (*p)[0]=(*p)[0]+1;
    return 0;
}
usize step(mut usize* n){
    auto i=*n;
    *n=i+1;
    return i;
}
i32 final(mut usize* n){
    #check(*n==2);
    *n=3;
    return 42;
}
i32 main(){
    Item a=Item{ok:true,data:[2,3],serial:0};
    auto p=alloc(Table{list:[a,a],act:plus});
    (*p).list[1].serial=18446744073709551615;
    auto saved=p.list;
    #check((*p).list[touch(&mut *p)].data[0]==41);
    #check(read(p,1)==41 && saved[1].data[0]==2);
    auto ref=&*p;
    auto f=fn[ref]()->i32{return ref.act((*ref).list[1].data[0]);};
    #check(f()==42);
    auto q=&mut *p;
    usize n=0;
    q.list[step(&mut n)].data[step(&mut n)]=final(&mut n);
    #check(n==3 && (*q).list[0].data[1]==42);
    q.list[0].data=[20,21];
    q.act=twice;
    (*q).list[1].ok=false;
    #check(q.list[1].serial==18446744073709551615 && !q.list[1].ok);
    #check((*q).list[0].data.len==2);
    (*q).list[1]=q.list[0];
    (*q).list[1].data[0]=q.list[0].data[1];
    #check(q.list[0].data[0]==20 && q.act(q.list[1].data[0])==42);
    auto moved=move p;
    auto row=alloc(moved.list[0].data);
    free(moved);
    #check((*row).len==2 && (*row)[bump(&mut *row)]==21);
    auto loan=&mut *row;
    (*loan)[bump(loan)]=42;
    #check((*loan)[0]==42 && (*loan)[1]==21);
    Row copy=*row;
    free(row);
    arena r{
        auto payload=alloc(r,a);
        payload.data=copy;
        (*payload).data[1]=payload.data[0];
        #check((*payload).data[1]==42);
        auto b=alloc(r,copy);
        (*b)[1]=0;
        #check((*b)[1]==0 && copy[1]==21);
    }
    return first(&copy);
}
"""

P_PREFIX = """module places;
type Row=u8[2];
struct Item {Row data;usize i;};
type Batch=Item[2];
type Grid=Row[2];
usize dispose(own Grid* p){free(p);return 0;}
usize release(own Item* p){free(p);return 0;}
usize drop(own Row* p){free(p);return 0;}
usize touch(mut Item* p){p.i=0;return p.i;}
usize where(Item* p){return p.i;}
usize zero(mut Row* p){(*p)[0]=0;return 0;}
usize dead(){#check(false);return 0;}
u8 fail(){#check(false);return 0;}
"""
P_ITEM = "auto p=alloc(Item{data:[0,1],i:0});"
P_ARRAY = "own Row* p=alloc([0,1]);"
P_BAD = {
    "E0301": [P_ITEM+"auto i=p.missing;free(p);"],
    "E0400": [
        P_ITEM+"auto q=&*p;q.i=1;free(p);",
        P_ITEM+"auto q=&*p;(*q).data[0]=0;free(p);",
        P_ITEM+"const auto q=move p;q.i=2;free(q);",
        P_ITEM+"(*p).data[0]=false;free(p);",
        P_ITEM+"p.data[true]=1;free(p);",
        P_ARRAY+"auto q=&*p;(*q)[0]=1;free(p);",
        P_ARRAY+"auto v=p[0];free(p);",
        P_ARRAY+"auto n=p.len;free(p);",
        P_ARRAY+"(*p).len=0;free(p);",
    ],
    "E0401": [P_ITEM+"p.data[0]=256;free(p);"],
    "E0500": [
        P_ITEM+"free(p);auto v=p.i;",
        P_ITEM+"auto q=move p;(*p).i=0;free(q);",
        P_ITEM+"auto x=p.data[release(move p)];",
        P_ITEM+"auto x=(&*p).data[release(move p)];",
        P_ITEM+"auto x=(*(&*p)).data[release(move p)];",
        P_ITEM+"auto x=(*(&p.data))[release(move p)];",
        P_ITEM+"auto q=&*p;auto x=(&*q).data[release(move p)];",
        P_ITEM+"auto q=&*p;auto x=(*(&*q)).data[release(move p)];",
        P_ITEM+"auto q=&*p;auto x=(*(&q.data))[release(move p)];",
        P_ITEM+"(*p).data[release(move p)]=0;",
        P_ITEM+"p.i=release(move p);",
        P_ITEM+"p.i=where(p);free(p);",
        P_ITEM+"p.i=touch(&mut *p);free(p);",
        P_ITEM+"auto q=&*p;p.i=2;auto i=q.i;free(p);",
        P_ITEM+"auto q=&mut *p;auto i=p.i;q.i=i;free(p);",
        P_ITEM+"auto q=&*p;auto i=q.data[touch(&mut *p)];free(p);",
        P_ITEM+"auto q=&mut *p;auto i=q.data[touch(&mut *p)];free(p);",
        P_ITEM+"auto q=&*p;auto f=fn[q]()->usize{return q.i;};p.i=1;auto i=f();free(p);",
        "own Grid* p=alloc([[1,2],[3,4]]);auto x=(*(&*p))[1][dispose(move p)];",
        "own Grid* p=alloc([[1,2],[3,4]]);auto x=(*(&*p))[dispose(move p)][1];",
        P_ARRAY+"auto x=(*p)[drop(move p)];",
        P_ARRAY+"(*p)[drop(move p)]=1;",
        P_ARRAY+"auto q=&*p;auto x=(*q)[drop(move p)];",
        P_ARRAY+"auto q=&mut *p;auto i=(*q)[zero(&mut *p)];free(p);",
        P_ARRAY+"auto q=&*p;(*p)[1]=0;auto i=(*q)[0];free(p);",
        P_ARRAY+"auto q=&mut *p;auto v=(*p)[1];(*q)[1]=v;free(p);",
        P_ARRAY+"auto q=&*p;free(p);auto i=(*q).len;",
    ],
}

P_BATCH = "auto a=Item{data:[0,1],i:0};own Batch* p=alloc([a,a]);"
P_TRAPS = [
    (P_BATCH+"(*p)[2].data[dead()]=fail();free(p);", b"T0006"),
    (P_BATCH+"auto n=(*p)[2].data.len;free(p);", b"T0006"),
    (P_BATCH+"auto x=(*(&(*p)[2])).data[dead()];free(p);", b"T0006"),
    (P_BATCH+"auto x=(&(*p)[2]).data.len;free(p);", b"T0006"),
    (P_ARRAY+"(*p)[2]=fail();free(p);", b"T0006"),
    (P_ITEM+"auto x=(*p).data[18446744073709551615];free(p);", b"T0006"),
    (P_ITEM+"p.data[dead()]=fail();free(p);", b"T0003"),
    (P_ITEM+"p.data[1]=fail();free(p);", b"T0003"),
    (P_ARRAY+"auto q=&mut *p;(*q)[0]=(*q)[1]+255;free(p);", b"T0001"),
]

IMMEDIATE = """module reads;
type Bytes=u8[2];
type Grid=Bytes[2];
usize change(mut Grid* p){(*p)[1][1]=42;return 1;}
struct Row { i32 x; u8[2] data; };
usize advance(mut i32* count) { *count = *count + 1; return 0; }
usize set(mut Row* p) { p.data[1] = 42; return 1; }
i32 save(Row prior, mut Row* p) { p.x = 0; return prior.x; }
i32 main() {
    auto row = Row{x:41, data:[0,1]};
    auto p = alloc(row);
    auto x = (&*p).x;
    auto bytes = *(&p.data);
    auto snapshot = *(&*p);
    #check(x == 41 && (*(&*p)).data[set(&mut *p)] == 42);
    p.data[1] = 1;
    #check((&*p).data[set(&mut *p)] == 42);
    p.data[1] = 1;
    #check((*(&p.data))[set(&mut *p)] == 42);
    #check(save(*(&*p), &mut *p) == 41 && p.x == 0);
    free(p);
    #check(bytes[1] == 1 && snapshot.x == 41 && snapshot.data[1] == 1);
    i32 calls = 0;
    auto rows = [row,row];
    #check((*(&rows[advance(&mut calls)])).x == 41 && calls == 1);
    #check((&mut rows[advance(&mut calls)]).data[1] == 1 && calls == 2);
    #check((*(&rows[advance(&mut calls)].data)).len == 2 && calls == 3);
    auto ref = &mut rows;
    #check((*(&mut *ref))[advance(&mut calls)].x == 41 && calls == 4);
    Grid data=[[0,1],[2,3]];
    auto grid=alloc(data);
    auto copy=*(&mut *grid);
    #check((*(&*grid))[1][change(&mut *grid)]==42);
    auto after=*(&*grid);
    free(grid);
    #check(copy[1][1]==3 && after[1][1]==42 && (*(&data))[1][1]==3);
    return x + cast<i32>(bytes[1]);
}
"""


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed objects ") as tmp:
        work = Path(tmp)
        src, out = work / "demo.c100", work / "app"
        src.with_name("objects.c100").write_text(LIB)
        for text in (RECORDS, ARRAYS, ORDER, CLIENT, PROJECTIONS, IMMEDIATE):
            compare(src, out, text)
        # Trigger the exact one-byte length boundary in the pointer key.
        table = ",".join(["0"]*255+["42"])
        compare(src, out, f"module full;type Big=u64[256];i32 main(){{own Big* p=alloc([{table}]);"
                "auto saved=*p;free(p);return cast<i32>(saved[255]);}")
        for prefix, suite in [(PREFIX, BAD), (P_PREFIX, P_BAD)]:
            for code, cases in suite.items():
                for text in cases:
                    src.write_text(prefix+"i32 main(){"+text+"return 0;}")
                    check(src, code)
        src.write_text(P_PREFIX+"#pure usize bad(mut Item* p){return p.i;}")
        check(src, "E0600")
        for text, trap in P_TRAPS:
            compare(src, out, P_PREFIX+"i32 main(){"+text+"return 0;}", trap)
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
        # Failure inside the closure exits only that invocation. The
        # caller still owns the captured loan's source and releases it.
        src.write_text(PREFIX+"i32 main(){"+HEAP+
                       "auto r=&*p;auto f=fn[r]()->Option<i32>{Option<i32> v=Some(r.x);"
                       "return Some(v?);};auto c=f();free(p);return 0;}")
        check(src)
        src.write_text(PREFIX+"i32 main(){Row a=[1,2];auto p=&a;"
                       "auto get=fn[p]()->Row{return *p;};auto b=get();return 0;}")
        check(src)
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
    print("Seed aggregate allocation, projections, loans, nominal types, guards and rollback passed")


if __name__ == "__main__":
    main()
