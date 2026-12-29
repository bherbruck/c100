"""Borrow array storage reached through checked field and index paths."""
from pathlib import Path
import tempfile

from test_seed_borrowed import BUILD, NO_TOOLS, STAGES, check, compare, run


RECORDS = """module records;
struct Cell { bool used; u8[3] data; };
struct Batch { Cell[2] cells; u64 id; };
#pure u8 first(slice<u8> s){return s[0];}
void write(slice_mut<u8> s,u8 b){s[0]=b;}
#pure u8 get(Cell c){return first(view(c.data,1,c.data.len));}
void adjust(slice_mut<Cell> s){
    auto q=view_mut(s[1].data,0,2);
    write(view_mut(q,1,q.len),42);
    #check(first(view(s[1].data,1,3))==42);
}
i32 main(){
    auto item=Cell{used:false,data:[1,2,3]};
    Batch b=Batch{cells:[item,item],id:18446744073709551615};
    auto copy=b;
    auto values=view_mut(b.cells,0,b.cells.len);
    adjust(values);
    #check(b.cells[1].data[1]==42 && get(copy.cells[1])==2);
    auto live=view(b.cells[1].data,1,3);
    auto shared=live;
    #check(shared.len==2 && shared[0]==42 && live[1]==3);
    view_mut(b.cells[0].data,0,3)[1]=b.cells[1].data[1];
    #check(get(b.cells[0])==42);
    auto tail=view(b.cells[0].data,3,3);
    #check(tail.len==0);
    auto cell=view_mut(view_mut(b.cells,0,2)[0].data,1,3);
    cell[0]=41;
    #check(b.cells[0].data[1]==41 && b.id==18446744073709551615);
    auto snap=fn[b]()->u8{return first(view(b.cells[0].data,1,2));};
    write(view_mut(b.cells[0].data,1,2),42);
    auto fetch=fn[&b]()->u8{return first(view(b.cells[0].data,1,2));};
    #check(snap()==41 && fetch()==42);
    return cast<i32>(view(view(b.cells,0,2)[1].data,1,2)[0]);
}
"""

POINTERS = """module pointer_views;
type Row=u64[2];
struct Item {bool used; Row row;};
type Table=Item[2];
#pure u64 top(Item* p){return view(p.row,0,1)[0];}
void change(mut Item* p){
    auto v=view_mut((*p).row,1,2);
    v[0]=41;
}
void inc(mut u64* x){*x=*x+1;}
i32 main(){
    auto a=Item{used:true,row:[18446744073709551615,1]};
    own Table* t=alloc([a,a]);
    auto all=view_mut(*t,0,2);
    auto entry=&mut all[1];
    change(entry);
    #check(top(&*entry)==18446744073709551615);
    auto q=&mut (*entry).row;
    inc(&mut view_mut(*q,1,2)[0]);
    auto moved=move t;
    auto bytes=view((*moved)[1].row,1,2);
    auto copy=bytes;
    #check(copy[0]==42 && (*moved)[0].row[1]==1);
    auto orig=&*moved;
    auto from_shared=view((*orig)[1].row,0,2);
    auto p=&from_shared[1];
    auto get=fn[p]()->u64{return *p;};
    auto answer=get();
    free(moved);
    auto heap=alloc(a);
    view_mut(heap.row,1,2)[0]=answer;
    auto ptr=&view((*heap).row,0,2)[1];
    #check(*ptr==42);
    free(heap);
    arena work{
        auto local=alloc(work,a);
        auto view1=view_mut(local.row,1,2);
        view1[0]=answer;
        #check(local.row[1]==42);
    }
    return cast<i32>(answer);
}
"""

ORDER = """module evaluation;
struct Item { i32[3] data; };
type Items=Item[2];
usize step(mut usize* n){auto i=*n;*n=i+1;return i;}
usize touch(mut Items* p){(*p)[1].data[0]=41;return 1;}
void put(slice_mut<i32> s,usize n){#check(n==3);s[0]=42;}
i32 main(){
    auto a=Item{data:[0,1,2]};
    Items items=[a,a];
    usize n=0;
    put(view_mut(items[step(&mut n)].data,step(&mut n),step(&mut n)),step(&mut n));
    #check(n==4 && items[0].data[1]==42 && items[1].data[1]==1);
    auto p=alloc(items);
    auto v=view_mut((*p)[touch(&mut *p)].data,0,1);
    #check(v[0]==41);
    v[0]=v[0]+1;
    auto result_code=(*p)[1].data[0];
    free(p);
    return result_code;
}
"""

INDEX_PATH = """module index_path;
enum State { Idle, Done };
type Flags=State[2];
struct Item { Flags bits; };
struct Book { Item[2] items; i32 code; };
Book make(){
    auto item=Item{bits:[State.Idle,State.Idle]};
    return Book{items:[item,item],code:42};
}
own Book* owned(){return alloc(make());}
usize mark(mut State* p){*p=State.Done;return 0;}
usize reset(mut Book* p){*p=make();return 0;}
i32 main(){
    auto b=make();
    #check(view(b.items[0].bits,0,2)[mark(&mut b.items[0].bits[0])]==State.Done);
    #check(view(b.items[0].bits,0,2)[reset(&mut b)]==State.Idle);
    auto p=owned();
    auto slot=&mut view_mut(p.items[0].bits,0,2)[mark(&mut p.items[0].bits[1])];
    *slot=State.Done;
    #check(p.items[0].bits[0]==State.Done && p.items[0].bits[1]==State.Done);
    auto q=&mut *p;
    #check(view(q.items[0].bits,0,2)[reset(q)]==State.Idle);
    auto s=view_mut(q.items,0,2);
    auto cell=&view(view_mut(s,0,2)[1].bits,0,2)[mark(&mut s[1].bits[0])];
    auto read=fn[cell]()->State{return *cell;};
    auto copy=read;
    #check(copy()==State.Done);
    auto answer=p.code;
    free(p);
    return answer;
}
"""

PREFIX = """module roots;
type Row=u8[2];
struct Item {Row data;usize n;};
type Table=Item[2];
struct Box {Table items;};
Item make(){return Item{data:[1,2],n:0};}
void both(slice_mut<u8> a,slice<u8> b){}
void use(slice<u8> s,usize n){}
usize read(slice<u8> s){return s.len;}
usize drop(own Item* p){free(p);return 0;}
usize release(own Table* p){free(p);return 0;}
usize change(mut Item* p){p.n=1;return 0;}
usize dead(){#check(false);return 0;}
u8 rhs(){#check(false);return 0;}
"""
LOCAL = "auto a=make();"
HEAP = "auto p=alloc(make());"
CAPTURE = HEAP+"auto q=&p.data[0];auto f=fn[q]()->u8{return *q;};auto g=f;"
ARRAY = "Table a=[make(),make()];"
TABLE = "own Table* t=alloc([make(),make()]);"
BOX = "auto b=Box{items:[make(),make()]};"
MUT = ARRAY+"auto s=view_mut(a,0,2);"

CASES = {
    "E0400": [
        LOCAL+"auto v=view(a.n,0,1);",
        LOCAL+"auto v=view(a.data,0,false);",
        LOCAL+"auto v=view(a.data,0,2);v[1]=1;",
        LOCAL+"slice<u16> v=view(a.data,0,1);",
        LOCAL+"auto v=view_mut(a.data,0,2);v[0]=true;",
    ],
    "E0401": [LOCAL+"auto v=view_mut(a.data,0,2);v[0]=256;"],
    "E0500": [
        "auto v=view(make().data,0,1);",
        "const Item a=make();auto v=view_mut(a.data,0,1);",
        LOCAL+"auto v=view(a.data,0,1);a.n=2;auto n=v.len;",
        LOCAL+"auto v=view(a.data,0,1);auto copy=v;a=make();auto n=copy.len;",
        LOCAL+"auto v=view_mut(a.data,0,1);auto n=a.n;v[0]=1;",
        LOCAL+"auto v=view_mut(a.data,0,1);auto b=a;v[0]=1;",
        LOCAL+"auto v=view_mut(a.data,0,1);auto f=fn[a]()->usize{return a.n;};v[0]=1;",
        LOCAL+"auto v=view_mut(a.data,0,1);auto f=fn[&a]()->usize{return a.n;};v[0]=1;",
        LOCAL+"auto f=fn[&a]()->usize{return a.n;};auto v=view_mut(a.data,0,2);auto n=f();",
        LOCAL+"both(view_mut(a.data,0,1),view(a.data,1,2));",
        LOCAL+"a.n=read(view(a.data,0,1));",
        LOCAL+"auto v=view(a.data,0,1);while(v.len==1){a.n=0;}",
        LOCAL+"auto q=&a;auto v=view_mut(q.data,0,2);",
        LOCAL+"auto v=view_mut(a.data,0,2);auto q=&a.n;v[0]=1;",
        LOCAL+"auto v=view_mut(a.data,0,read(view(a.data,0,2)));",
        HEAP+"auto v=view(p.data,0,2);free(p);auto x=v[0];",
        HEAP+"auto v=view_mut((*p).data,0,2);auto q=move p;v[0]=1;free(q);",
        HEAP+"auto v=view_mut(p.data,0,2);auto child=view(v,0,1);free(p);auto x=child[0];",
        HEAP+"auto q=&view(p.data,0,2)[1];free(p);auto x=*q;",
        HEAP+"auto q=&mut view_mut(p.data,0,2)[1];free(p);*q=0;",
        HEAP+"auto q=&view(p.data,0,2)[1];auto f=fn[q]()->u8{return *q;};free(p);auto x=f();",
        HEAP+"auto v=view(p.data,drop(move p),2);",
        HEAP+"auto x=view(p.data,0,2)[drop(move p)];",
        HEAP+"auto x=&mut view_mut(p.data,0,2)[drop(move p)];",
        HEAP+"auto q=&view(p.data,0,2)[change(&mut *p)];"
             "auto f=fn[q]()->u8{return *q;};auto g=f;free(p);auto x=g();",
        # The captured element is live at the move for a shared view,
        # at the field for a mutable view and dead on a disjoint exit.
        CAPTURE+"auto x=view(p.data,0,2)[drop(move p)];auto y=g();",
        CAPTURE+"auto x=view_mut(p.data,0,2)[drop(move p)];auto y=g();",
        CAPTURE+"if(p.n==0){auto x=view_mut(p.data,0,2)[drop(move p)];return 0;}auto y=g();free(p);",
        HEAP+"auto v=view_mut(p.data,0,drop(move p));",
        HEAP+"use(view(p.data,0,1),drop(move p));",
        HEAP+"view_mut(p.data,0,2)[1]=cast<u8>(drop(move p));",
        HEAP+"auto q=&mut *p;auto v=view(q.data,0,change(q));free(p);",
        HEAP+"auto q=&mut *p;auto x=view(q.data,0,1)[change(&mut *p)];free(p);",
        HEAP+"auto q=&*p;auto v=view_mut((*q).data,0,1);free(p);",
        HEAP+"free(p);auto v=view(p.data,0,1);",
        ARRAY+"auto s=view(a,0,2);auto v=view_mut(s[0].data,0,2);",
        ARRAY+"auto v=view_mut(view(a,0,2)[0].data,0,2);",
        MUT+"auto v=view_mut(s[0].data,0,2);auto x=s[1];v[0]=1;",
        MUT+"auto v=view(s[0].data,0,2);a[1].n=2;auto x=v[1];",
        MUT+"auto v=view_mut(s[0].data,0,2);s[0].data[1]=1;v[0]=1;",
        BOX+"auto v=view_mut(b.items[1].data,0,1);auto x=b.items[0];v[0]=2;",
        BOX+"auto v=view_mut(b.items[1].data,0,1);auto x=view(b.items[0].data,1,2);v[0]=2;",
        LOCAL+"auto v=view(view(a.data,0,2),0,1);",
        LOCAL+"auto v=view_mut(view_mut(a.data,0,2),0,1);",
        TABLE+"auto v=view((*t)[release(move t)].data,0,1);",
        TABLE+"auto v=view_mut((*t)[1].data,0,2);free(t);v[0]=1;",
        TABLE+"auto q=&mut view_mut(view_mut(*t,0,2)[0].data,0,2)[1];free(t);*q=0;",
    ],
}

TRAPS = [
    (ARRAY+"auto v=view(a[2].data,dead(),0);",b"T0006"),
    (LOCAL+"auto v=view_mut(a.data,2,1);",b"T0006"),
    (HEAP+"auto v=view(p.data,0,18446744073709551615);free(p);",b"T0006"),
    (HEAP+"view_mut((*p).data,0,3)[dead()]=rhs();free(p);",b"T0006"),
    (MUT+"view_mut(s[0].data,2,2)[0]=rhs();",b"T0006"),
    (TABLE+"auto v=view((*t)[dead()].data,0,3);free(t);",b"T0003"),
    (BOX+"view_mut(b.items[1].data,0,1)[0]=rhs();",b"T0003"),
    (LOCAL+"auto v=view_mut(a.data,0,2);v[0]=v[1]+255;",b"T0001"),
]


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="projected views ") as tmp:
        src, out = Path(tmp)/"demo.c100", Path(tmp)/"app"
        for program in (RECORDS, POINTERS, ORDER, INDEX_PATH):
            compare(src, out, program)
        for statement, trap in TRAPS:
            compare(src, out, PREFIX+"i32 main(){"+statement+"return 0;}", trap)
        for code, cases in CASES.items():
            for statement in cases:
                src.write_text(PREFIX+"i32 main(){"+statement+"return 0;}")
                check(src, code)
        for declaration, code in [
            ("slice<u8> escape(Item x){return view(x.data,0,1);}", "E0500"),
            ("#pure u8 bad(own Item* p){auto v=view(p.data,0,1);auto x=v[0];free(p);return x;}", "E0600"),
            ("async u8 wait(){auto a=make();auto v=view(a.data,0,2);await yield_now();return v[1];}", "E0500"),
            ("async usize delay(){return 0;}async i32 test(){"+CAPTURE+
             "auto x=view_mut(p.data,0,2)[await delay()];auto y=g();free(p);return 0;}", "E0500"),
            ("async usize delay(){return 0;}async i32 test(){"+CAPTURE+
             "if(p.n==0){auto x=view_mut(p.data,0,2)[await delay()];free(p);return 0;}"
             "auto y=g();free(p);return 0;}", "E0500"),
            ("#terminates void proof(Item a){auto v=view(a.data,0,3);}", "E0700"),
        ]:
            src.write_text(PREFIX+declaration)
            check(src, code)

        # The last use of q can be in the projection. Keep the root
        # reserved through the bound even when q itself is dead.
        program = PREFIX+"i32 main(){"+HEAP+"""
            p.n=2;
            auto q=&mut *p;
            auto v=view_mut(q.data,0,p.n);
            v[0]=40;
            auto n=v[0]+v[1];
            free(p);
            return cast<i32>(n);
        }"""
        compare(src, out, program)
        for statement in (
            "auto q=&mut *p;auto v=view(q.data,0,change(&mut *p));free(p);",
            "auto q=&mut *p;auto v=view(q.data,0,p.n);auto n=q.n;free(p);",
            "auto q=&mut *p;auto v=view_mut(q.data,0,drop(move p));",
            "auto q=&mut *p;auto v=view_mut(q.data,0,p.n);free(p);auto n=v.len;",
            "auto q=&mut *p;auto v=view_mut(q.data,0,p.n);if(p.n==2){auto n=q.n;}free(p);",
        ):
            src.write_text(PREFIX+"i32 main(){"+HEAP+statement+"return 0;}")
            check(src, "E0500")
        src.write_text(PREFIX+"i32 main(){"+HEAP+"auto v=view_mut(p.data,0,drop(move p));return 0;}")
        out.write_bytes(b"old")
        for cc in STAGES:
            run(cc, "build", src, "-o", out, env=NO_TOOLS, status=1)
            assert out.read_bytes() == b"old"
    print("Projected array views, root loans, checked paths, evaluation order and rollback passed")


if __name__ == "__main__":
    main()
