"""Checked addresses, whole-root conflicts and reborrows of projected places."""
from pathlib import Path
import tempfile

from test_seed_borrowed import BUILD, NO_TOOLS, STAGES, check, compare, run


FIELDS = """module fields;
enum State { Idle, Done };
type Row=u8[2];
struct Cell { bool live; u64 stamp; Row data; State state; };
type Items=Cell[2];
struct Table { Items entries; i32 total; };
#pure u8 get(u8* ptr){return *ptr;}
#pure u8 via(Table* src,usize i){return get(&(*src).entries[i].data[1]);}
void fill(mut Row* r){(*r)[0]=21;(*r)[1]=42;}
void copy(mut Cell* target, Cell* source){*target=*source;}
void advance(mut u8* ptr){*ptr=*ptr+1;}
void mark(mut State* ptr){*ptr=State.Done;}
void replace<T>(mut T* ptr,T v){*ptr=v;}
i32 main(){
    auto a=Cell{live:true,stamp:1,data:[40,0],state:State.Idle};
    Table original=Table{entries:[a,a],total:0};
    auto cells=&mut original.entries;
    Cell[2] before=*cells;
    auto cell=&mut (*cells)[1];
    u64* saved=&cell.stamp;
    #check(*saved==1);
    replace::<u64>(&mut (*cell).stamp,18446744073709551615);
    mark(&mut cell.state);
    auto first=&mut cell.data[0];
    advance(&mut *first);
    #check(*first==41);
    advance(first);
    (*cell).data[1]=cell.data[0];
    #check((*cells)[1].stamp==18446744073709551615 && (*cells)[1].state==State.Done);
    #check(original.entries[1].data[1]==42 && before[1].data[0]==40);
    auto p=alloc(original);
    auto whole=&mut *p;
    auto sub=&mut whole.entries[0];
    fill(&mut (*sub).data);
    auto flag=&mut sub.live;
    *flag=false;
    #check(!p.entries[0].live && original.entries[0].live);
    auto view_all=&*p;
    auto child=&view_all.entries[0];
    auto f=fn[child]()->u8{return get(&child.data[1]);};
    #check(f()==42);
    auto ptr=&p.entries[1].data[1];
    auto value=fn[ptr]()->u8{return *ptr;};
    auto copied=value;
    #check(copied()==42 && via(p,0)==42);
    auto moved=move p;
    Items snapshot=moved.entries;
    auto owned=alloc(snapshot);
    copy(&mut (*owned)[1],&moved.entries[0]);
    free(moved);
    auto row=&mut (*owned)[1].data;
    auto last=&mut (*row)[1];
    auto previous=get(&*last);
    *last=previous;
    auto result_code=*last;
    free(owned);
    arena r{
        auto t=alloc(r,original);
        auto total=&mut (*t).total;
        *total=cast<i32>(result_code);
        #check(t.total==42);
    }
    return cast<i32>(result_code);
}
"""

ORDER = """module order;
type Row=i32[2];
struct Pair { Row data; };
type Grid=Pair[2];
usize next(mut usize* p){auto old=*p;*p=old+1;return old;}
usize touch(mut Grid* p){
    (*p)[1].data[0]=41;
    return 1;
}
usize index(i32* n){#check(*n==1);return 0;}
void set(mut i32* p,usize seen){#check(seen==2);*p=*p+1;}
i32 main(){
    Pair pair=Pair{data:[1,1]};
    Grid table=[pair,pair];
    usize i=0;
    set(&mut table[next(&mut i)].data[next(&mut i)],next(&mut i));
    #check(i==3 && table[0].data[1]==2);
    auto earlier=&table[1].data[0];
    auto slot=&mut table[index(earlier)].data[index(&table[1].data[1])];
    *slot=3;
    #check(table[0].data[0]==3);
    auto p=alloc(table);
    auto elem=&mut (*p)[touch(&mut *p)].data[0];
    #check(*elem==41);
    *elem=*elem+1;
    #check((*p)[1].data[0]==42);
    auto parent=&mut *p;
    auto v=&(*parent)[touch(parent)].data[0];
    #check(*v==41);
    auto q=&mut (*parent)[1];
    i32 n=0;
    while(n<2){
        auto r=&mut q.data[cast<usize>(n)];
        *r=*r+1;
        n=n+1;
    }
    auto answer=(*p)[1].data[0];
    free(p);
    return answer;
}
"""

SLICES = """module slice_loans;
type Row=u8[2];
struct Cell { bool used; Row data; u64 stamp; };
#pure u8 read(u8* p){return *p;}
#pure u8 from_slice(slice<Cell> xs,usize i){return read(&xs[i].data[1]);}
void add(mut u8* p){*p=*p+1;}
void set(mut Row* p){(*p)[0]=9;(*p)[1]=40;}
void update(slice_mut<Cell> xs){
    auto row=&mut xs[0].data;
    set(row);
    add(&mut (*row)[1]);
    auto bit=&mut xs[0].used;
    *bit=true;
    mut u64* n=&mut xs[0].stamp;
    *n=18446744073709551615;
}
i32 main(){
    Cell item=Cell{used:false,data:[1,2],stamp:0};
    Cell[3] cells=[item,item,item];
    auto all=view_mut(cells,0,3);
    auto part=view_mut(all,1,3);
    update(part);
    auto copied=view(part,0,2);
    auto r=&copied[0].data[1];
    auto clone=r;
    auto f=fn[clone]()->u8{return *clone;};
    auto left=&copied[0];
    #check(f()==41 && left.used && left.stamp==18446744073709551615);
    #check(read(&part[0].data[0])==9);
    auto first=&mut part[0];
    auto nested=&mut first.data;
    add(&mut (*nested)[1]);
    #check(part[0].data[1]==42 && all[0].data[1]==2);
    auto second=&mut view_mut(all,1,3)[1];
    second.used=true;
    second.data=[7,41];
    auto ptr=&mut view_mut(cells,2,3)[0].data[1];
    add(ptr);
    #check(cells[2].used && cells[2].data[1]==42);
    #check(from_slice(view(cells,0,3),1)==42);
    auto final=&view(cells,1,3)[0].data[1];
    return cast<i32>(*final);
}
"""

SLICE_ORDER = """module slice_order;
usize next(mut usize* p){auto old=*p;*p=old+1;return old;}
usize touch(slice_mut<u8> s){s[0]=s[0]+1;return 0;}
usize pos(u8* p){return cast<usize>(*p);}
void put(mut u8* p,usize n){#check(n==3);*p=41;}
i32 main(){
    u8[4] a=[0,1,2,3];
    usize i=0;
    put(&mut view_mut(a,next(&mut i),next(&mut i)+2)[next(&mut i)],next(&mut i));
    #check(i==4 && a[0]==0 && a[2]==41 && a[3]==3);
    auto s=view_mut(a,2,4);
    auto v=&mut s[touch(s)];
    #check(*v==42);
    auto old=&s[1];
    auto q=&mut s[pos(old)-3];
    *q=*q-1;
    auto after=&s[touch(s)];
    #check(*after==42);
    auto r=&view(a,1,4)[1];
    return cast<i32>(*r);
}
"""

PREFIX = """module roots;
type Row=u8[2];
struct Cell {Row items;u8 x;};
struct Twin {Row items;u8 x;};
type Table=Cell[2];
void put(mut u8* p,u8 n){*p=n;}
void use(u8* p,u8 n){}
void duo(mut u8* a,mut u8* b){}
u8 read(u8* p){return *p;}
u8 consume(own Cell* p){free(p);return 0;}
usize release(own Cell* p){free(p);return 0;}
usize bump(mut Cell* p){p.x=3;return 0;}
usize slot(u8* p){return cast<usize>(*p);}
usize bad(){#check(false);return 0;}
u8 rhs(){#check(false);return 0;}
type Read=fn_ref()->u8;
void apply(Read op,u8 n){auto v=op();}
Cell make(){return Cell{items:[0,1],x:0};}
"""
LOCAL = "Cell c=make();"
HEAP = "auto c=alloc(make());"
ARRAY = "Row a=[1,2];"
TABLE = "own Table* p=alloc([make(),make()]);"

SHARED = ARRAY+"auto s=view(a,0,2);"
MUT = ARRAY+"auto s=view_mut(a,0,2);"
SLICE_ERRORS = [
    SHARED+"auto p=&mut s[0];",
    SHARED+"auto p=&s[0];a[1]=3;auto n=*p;",
    SHARED+"auto copy=s;auto p=&copy[0];auto x=view_mut(a,1,2);auto n=*p;",
    MUT+"auto p=&mut s[0];auto n=s[1];*p=n;",
    MUT+"auto p=&mut s[0];auto n=a[1];*p=n;",
    MUT+"auto p=&s[0];s[0]=1;auto n=*p;",
    MUT+"auto p=&s[0];a[1]=1;auto n=*p;",
    MUT+"auto p=&s[0];auto copy=p;auto sub=view_mut(s,1,2);auto n=*copy;",
    MUT+"auto child=view_mut(s,0,1);auto p=&mut child[0];s[1]=0;*p=1;",
    MUT+"auto child=view(s,0,1);auto p=&child[0];s[1]=0;auto n=*p;",
    MUT+"auto p=&s[0];auto f=fn[p]()->u8{return *p;};s[1]=0;auto n=f();",
    MUT+"auto p=&s[0];while(*p==1){s[1]=2;}",
    MUT+"duo(&mut s[0],&mut s[1]);",
    MUT+"put(&mut s[0],s[1]);",
    MUT+"s[0]=read(&s[1]);",
    MUT+"auto p=&mut s[slot(&a[0])];",
    MUT+"auto p=&mut view_mut(s,0,1)[0];s[1]=0;*p=2;",
    MUT+"auto p=&view(s,0,1)[0];a[1]=0;auto n=*p;",
    ARRAY+"auto p=&mut view(a,0,1)[0];",
    ARRAY+"const auto s=view_mut(a,0,2);auto p=&mut s[0];",
    ARRAY+"auto p=&view_mut(a,0,1)[0];a[1]=1;auto n=*p;",
    ARRAY+"auto p=&mut view_mut(a,0,1)[0];a[1]=0;*p=2;",
    ARRAY+"put(&mut view_mut(a,0,1)[0],a[1]);",
]

SLICE_TRAPS = [
    (SHARED+"auto p=&s[18446744073709551615];", b"T0006"),
    (MUT+"put(&mut s[2],rhs());", b"T0006"),
    (ARRAY+"auto p=&view(a,1,1)[0];", b"T0006"),
    (ARRAY+"auto p=&mut view_mut(a,0,3)[bad()];", b"T0006"),
    (ARRAY+"auto p=&mut view_mut(a,0,2)[bad()];", b"T0003"),
    (MUT+"auto p=&mut s[0];*p=*p+255;", b"T0001"),
]

CODES = {
    "E0400": [
        SHARED+"u16* p=&s[0];",
        MUT+"auto p=&s[0];*p=2;",
        LOCAL+"u16* p=&c.x;",
        TABLE+"Twin* q=&(*p)[0];free(p);",
        LOCAL+"mut u8* p=&c.x;",
        LOCAL+"Row* p=&c.items[0];",
        HEAP+"auto p=&c.x;*p=1;free(c);",
        HEAP+"auto p=&c.items;(*p)[1]=1;free(c);",
        ARRAY+"auto p=&a[false];",
    ],
    "E0401": [ARRAY+"auto p=&mut a[1];*p=256;", MUT+"auto p=&mut s[0];*p=256;"],
    "E0500": [
        *SLICE_ERRORS,
        LOCAL+"auto x=&mut c.x;c.x=1;auto n=*x;",
        LOCAL+"auto items=&mut c.items;c.x=1;(*items)[0]=2;",
        LOCAL+"auto items=&c.items;c.items[1]=1;auto n=(*items)[0];",
        LOCAL+"auto q=&c;auto r=&mut q.x;",
        LOCAL+"auto q=&c;auto r=&mut (*q).items[0];",
        LOCAL+"auto q=&mut c.items;auto r=&(*q)[0];*q=[0,1];auto n=*r;",
        LOCAL+"auto q=&mut c.items;auto r=&mut (*q)[0];(*q)[1]=2;*r=3;",
        LOCAL+"auto q=&mut c.x;auto r=&c.items;*q=2;",
        LOCAL+"auto f=fn[c]()->u8{auto p=&mut c.x;return *p;};",
        LOCAL+"duo(&mut c.x,&mut c.items[0]);",
        LOCAL+"put(&mut c.x,c.items[0]);",
        LOCAL+"c.x=read(&c.items[0]);",
        LOCAL+"c.x=read(&c.x);",
        LOCAL+"auto p=&c.x;auto f=fn[p]()->u8{return *p;};c.x=1;auto n=f();",
        "const Cell c=make();auto p=&mut c.items[0];",
        "auto p=&make().x;",
        ARRAY+"auto q=&a[0];a[1]=0;auto n=*q;",
        ARRAY+"auto q=&mut a[0];auto s=view(a,0,2);*q=1;",
        ARRAY+"auto s=view(a,0,1);auto q=&mut a[1];auto n=s[0];",
        ARRAY+"auto p=&a[0];while(*p==0){a[1]=1;}",
        ARRAY+"duo(&mut a[0],&mut a[1]);",
        ARRAY+"auto p=&mut a[0];*p=read(&*p);",
        HEAP+"auto p=&c.x;free(c);auto n=*p;",
        HEAP+"auto p=&mut (*c).items;auto d=move c;(*p)[0]=0;free(d);",
        HEAP+"auto p=&c.x;auto f=fn[p]()->u8{return *p;};auto g=f;free(c);auto n=g();",
        HEAP+"auto p=&c.x;auto f=fn[p](u8 n)->u8{return *p;};auto n=f(consume(move c));",
        HEAP+"auto p=&c.x;auto f=fn[p]()->u8{return *p;};apply(borrow_fn(f),consume(move c));",
        HEAP+"auto p=&c.items;auto child=&(*p)[0];free(c);auto n=*child;",
        HEAP+"auto p=&mut c.items;auto child=&mut (*p)[0];free(c);*child=3;",
        HEAP+"auto p=&c.items[release(move c)];",
        HEAP+"auto p=&mut c.items[release(move c)];",
        HEAP+"auto q=&*c;auto p=&q.items[bump(&mut *c)];free(c);",
        HEAP+"auto q=&mut *c;auto p=&mut q.items[release(move c)];",
        HEAP+"use(&c.items[0],consume(move c));",
        HEAP+"use(&c.x,c.items[release(move c)]);",
        HEAP+"auto p=&mut c.items[0];auto q=move p;free(c);",
        HEAP+"free(c);auto p=&c.x;",
        TABLE+"auto p0=&mut (*p)[0];auto p1=&mut (*p)[1];p0.x=1;free(p);",
        TABLE+"auto p0=&(*p)[0];auto child=&p0.x;free(p);auto v=*child;",
        "arena r{auto c=alloc(r,make());auto x=&mut c.x;free(x);}",
    ],
}

# Each stage must agree which access fails and on its exact byte range.
TRAPS = [
    *SLICE_TRAPS,
    (LOCAL+"auto p=&c.items[2];", b"T0006"),
    (HEAP+"put(&mut (*c).items[2],rhs());free(c);", b"T0006"),
    (TABLE+"auto q=&mut (*p)[2].items[bad()];free(p);", b"T0006"),
    (TABLE+"auto q=&(*p)[1].items[bad()];free(p);", b"T0003"),
    (TABLE+"auto q=&(*p)[1].items[18446744073709551615];free(p);", b"T0006"),
]


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="projected loans ") as tmp:
        src, out = Path(tmp)/"demo.c100", Path(tmp)/"app"
        for program in (FIELDS, ORDER, SLICES, SLICE_ORDER):
            compare(src, out, program)
        for statement, trap in TRAPS:
            compare(src, out, PREFIX+"i32 main(){"+statement+"return 0;}", trap)
        for code, cases in CODES.items():
            for statement in cases:
                src.write_text(PREFIX+"i32 main(){"+statement+"return 0;}")
                check(src, code)
        for declaration, code in [
            ("u8* escape(slice<u8> s){return &s[0];}", "E0500"),
            ("async u8 wait(){Row a=[0,1];auto p=&view(a,0,1)[0];await yield_now();return *p;}", "E0500"),
            ("#pure u8 fetch(slice_mut<u8> s){return read(&s[0]);}", "E0600"),
            ("#pure u8 fetch2(Row a){return read(&view_mut(a,0,2)[0]);}", "E0600"),
            ("u8* escape(){Cell v=make();return &v.x;}", "E0500"),
            ("u8* escape(){arena r{auto v=alloc(r,make());return &v.x;}}", "E0500"),
            ("async u8 wait(){Cell v=make();auto p=&v.x;await yield_now();return *p;}", "E0500"),
            ("#pure u8 fetch(mut Cell* p){return read(&p.x);}", "E0600"),
        ]:
            src.write_text(PREFIX+declaration)
            check(src, code)
        src.write_text(PREFIX+"i32 main(){"+LOCAL+"auto q=&c.items;"
                       "auto f=fn[q]()->u8{return (*q)[1];};auto value=f();return 0;}")
        check(src)
        # A temporary shared read through s ends before the exclusive
        # element address forms. Reading through its root is a conflict.
        body = PREFIX+"i32 main(){"+MUT+"auto p=&mut view_mut(s,0,2)[slot(&s[0])];"
        src.write_text(body+"return 0;}")
        check(src)
        compare(src, out, body+"*p=42;return cast<i32>(a[1]);}")
        src.write_text(body.replace("slot(&s", "slot(&a")+"return 0;}")
        check(src, "E0500")
        # A rejected move during indexing never reaches the C backend.
        src.write_text(PREFIX+"i32 main(){"+HEAP+"auto p=&c.items[release(move c)];return 0;}")
        out.write_bytes(b"previous")
        for cc in STAGES:
            run(cc, "build", src, "-o", out, env=NO_TOOLS, status=1)
            assert out.read_bytes() == b"previous"
    print("Projected field, array and slice loans, checked addresses, conflicts and lifetime passed")


if __name__ == "__main__":
    main()
