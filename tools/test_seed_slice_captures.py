"""Direct and borrowed seed closures keep their shared slice storage alive."""
from pathlib import Path
import tempfile

from test_seed_borrowed import BUILD, NO_TOOLS, STAGES, check, compare, run

# The i32 and u64 slice wrapper types occur only inside these blocks.
# Mix captures so forwarding must preserve both the order and exact types
# of the adapter fields, including both slots of each slice.
LOCAL = """module mixed;
type Read=fn_ref(usize)->i32 #pure;
#pure i32 apply(Read f,usize n){return f(n);}
#pure i32 relay(Read f){return apply(f,1);}
#pure i32 main(){
    auto a=[0,39,40,7];
    auto b=[cast<u64>(0),18446744073709551615];
    auto head=view(a,0,4);
    auto s=view(head,1,3);
    const auto end=view(b,1,2);
    auto empty=view(s,s.len,s.len);
    auto extra=[2,3];
    Option<i32> one=Some(1);
    auto p=&extra;
    auto f=fn[s,&extra,&end,p,empty,&one](usize i)->i32{
        #check(end.len==1 && end[0]==18446744073709551615);
        #check(s.len==2 && empty.len==0 && (*p)[1]==3);
        match(one){Some(k)=>{return s[i]+extra[1]-k;}None=>{return -1;}}
    };
    auto copy=f;
    #check(copy(0)==41 && relay(borrow_fn(copy))==42);
    #check(f(1)==42 && relay(borrow_fn(f))==42);
    a[1]=1;
    b[1]=0;
    extra[1]=1;
    one=None;
    return 42;
}
"""

# No alias introduces these rows at file scope. The lifted parameters,
# nested closure and erased call all need the same underlying row type.
MATRIX = """module capture;
type Read=fn_ref(usize)->i32;
i32 apply(Read f){return f(1);}
i32 main(){
    auto a=[[1,2,3],[4,5,42]];
    auto copy=fn[a]()->i32{return a[1][2];};
    a[1][2]=40;
    auto p=&a;
    auto read=fn[p]()->i32{return (*p)[1][2];};
    auto rows=view(a,0,2);
    auto fetch=fn[&rows](usize i)->i32{
        auto nested=fn[rows,i]()->i32{return rows[i][2];};
        return nested();
    };
    #check(apply(borrow_fn(fetch))==40 && read()==40);
    return copy();
}
"""

PARAMS = """module parameters;
type Read=fn_ref()->i32 #pure;
#pure i32 call(Read f){return f();}
#pure i32 get(i32* p){return *p;}
#pure i32 take(slice<i32> data){
    auto f=fn[&data]()->i32{
        auto sub=view(data,1,data.len);
        auto again=fn[sub]()->i32{return get(&sub[0]);};
        return call(borrow_fn(again));
    };
    return call(borrow_fn(f));
}
i32 update(slice_mut<i32> m){
    auto first=view(m,0,m.len);
    auto copy=first;
    auto second=view(copy,0,copy.len);
    auto f=fn[&second]()->i32{return take(second);};
    auto n=f();
    m[1]=0;
    return n;
}
T selected<T>(slice<T> values){
    auto f=fn[values]()->T{return values[0];};
    return f();
}
i32 main(){
    i32[4] a=[7,41,42,0];
    #check(selected::<i32>(view(a,2,3))==42);
    u8[1] byte=[42];
    #check(selected::<u8>(view(byte,0,1))==42);
    auto answer=update(view_mut(a,1,3));
    #check(a[2]==0);
    return answer;
}
"""

PROJECTED = """module owners;
struct Entry {u8[2] data; bool live;};
struct Table {Entry[2] cells; i32 count;};
type Read=fn_ref()->i32;
i32 apply(Read f){return f();}
i32 main(){
    auto cell=Entry{data:[1,41],live:true};
    auto h=alloc(Table{cells:[cell,cell],count:2});
    auto m=&mut *h;
    auto view_cells=view_mut(m.cells,0,2);
    auto cells=view(view_cells,1,2);
    auto data=view(cells[0].data,1,2);
    auto f=fn[&cells,data]()->i32{
        #check(cells[0].live);
        return cast<i32>(data[0])+cast<i32>(cells[0].data[0]);
    };
    const auto copy=f;
    #check(f()==42 && apply(borrow_fn(copy))==42);
    view_cells[1].live=false;
    auto moved=move h;
    #check(!moved.cells[1].live);
    free(moved);
    arena r {
        auto slot=alloc(r,cell);
        auto row=view(slot.data,0,2);
        auto sum=fn[row]()->u8{return row[0]+row[1];};
        auto n=sum();
        slot.data[1]=0;
        #check(n==42);
    }
    return 42;
}
"""

CALLBACKS = """module indirect;
type Func=fn(i32)->i32;
type Read=fn_ref()->i32;
i32 inc(i32 n){return n+1;}
i32 call(Read f){return f();}
i32 main(){
    Func[2] ops=[inc,inc];
    auto tail=view(ops,1,2);
    auto f=fn[&tail]()->i32{return tail[0](41);};
    auto g=fn[tail]()->i32{return tail[0](41);};
    #check(f()==42 && call(borrow_fn(g))==42);
    return call(borrow_fn(f));
}
"""

PREFIX = """module guards;
type Read=fn_ref(i32)->i32;
type Thin=fn(i32)->i32;
struct Store{i32[2] data;i32 other;};
i32 apply(Read f,i32 x){return f(x);}
i32 put(slice_mut<i32> m){m[0]=3;return 1;}
i32 write(mut i32* p){*p=2;return 0;}
i32 consume(own Store* h){free(h);return 0;}
"""
ARRAY = "auto a=[1,2];"
VIEW = ARRAY+"auto s=view(a,0,1);"
HEAP = "auto h=alloc(Store{data:[1,2],other:0});auto s=view(h.data,1,2);"
MUT = ARRAY+"auto m=view_mut(a,0,2);"
CHILD = MUT+"auto v=view(m,0,2);auto other=v;auto s=view(other,1,2);"
CAPTURE = "auto f=fn[s](i32 n)->i32{return s[0]+n;};"

# The written element can be outside the captured interval. The loan
# follows the entire source through slice copies and subviews.
CONFLICTS = [
    (ARRAY+"auto s=view(a,2,2);", "a[0]=1;auto x=f(1);"),
    (VIEW, "a[1]=0;auto n=f(1);"),
    (VIEW, "auto copy=f;a[1]=0;auto n=copy(1);"),
    (VIEW, "auto n=f(put(view_mut(a,1,2)));"),
    (VIEW, "auto n=apply(borrow_fn(f),write(&mut a[1]));"),
    (VIEW, "auto p=&mut a[0];auto n=f(1);"),
    (VIEW, "while(f(1)==2){a[1]=0;}"),
    (VIEW, "while(f(1)==put(view_mut(a,1,2))){}"),
    (VIEW, "if(f(1)==2){a[0]=2;}auto n=f(1);"),
    (VIEW, "a[0]=f(1);"),
    (CHILD, "m[0]=0;auto n=f(1);"),
    (CHILD, "auto n=apply(borrow_fn(f),put(m));"),
    (CHILD, "auto n=f(write(&mut m[1]));"),
    (CHILD, "auto n=f(put(view_mut(m,0,1)));"),
    (HEAP, "free(h);auto n=f(1);"),
    (HEAP, "auto p=move h;auto n=f(1);free(p);"),
    (HEAP, "auto n=f(consume(move h));"),
    (HEAP, "auto n=apply(borrow_fn(f),consume(move h));"),
    (HEAP, "auto copy=f;free(h);auto n=apply(borrow_fn(copy),1);"),
    (HEAP, "h.other=3;auto n=f(1);free(h);"),
]
BAD = {
    "E0400": [
        VIEW+"auto f=fn[s]()->void{s[0]=0;};",
        VIEW+"auto f=fn[&s]()->void{s[0]=0;};",
        VIEW+"Thin f=fn[s](i32 n)->i32{return s[0];};",
    ],
    "E0500": [
        MUT+"auto f=fn[m]()->i32{return m[0];};",
        MUT+"auto f=fn[&m]()->i32{return m[0];};",
        VIEW+"auto f=fn[s]()->void{auto v=view_mut(s,0,1);};",
        VIEW+"auto f=fn[&s]()->void{auto p=&mut s[0];};",
        VIEW+CAPTURE+"auto table=[f];",
        VIEW+CAPTURE+"auto nested=fn[f]()->i32{return f(0);};",
        VIEW+CAPTURE+"f=f;",
        VIEW+"auto f=fn[s]()->slice<i32>{return s;};",
    ],
}


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed shared views ") as folder:
        src, out = Path(folder)/"main.c100", Path(folder)/"app"
        for text in (LOCAL, MATRIX, PARAMS, PROJECTED, CALLBACKS):
            compare(src, out, text)
        # One-past empty subviews carry a pointer that must never be
        # dereferenced, even after two rounds of callback forwarding.
        compare(src, out, LOCAL.replace("copy(0)==41 && ", "").replace(
            "s[i]+extra", "empty[i]+extra"), b"T0006")
        compare(src, out, PARAMS.replace("get(&sub[0])", "get(&sub[2])"), b"T0006")
        # Test capture cost at both sides of the seed's 256-cell bound.
        for size in (254, 255):
            values = ",".join(["0"]*(size-1)+["42"])
            text = ("module limit;i32 main(){auto a=["+values+"];auto s=view(a,0,a.len);"
                    "auto f=fn[s,a]()->i32{return s[s.len-1]+a[0];};return f();}")
            if size == 254:
                compare(src, out, text)
            else:
                src.write_text(text)
                check(src, stages=STAGES[:1])
                check(src, "E0200", stages=STAGES[1:])
        for capture in (CAPTURE, CAPTURE.replace("[s]", "[&s]")):
            for setup, action in CONFLICTS:
                src.write_text(PREFIX+"i32 main(){"+setup+capture+action+"return 0;}")
                check(src, "E0500")
            # The original binding can itself be a mutable parameter.
            # This root has no fixed array or owner visible in scope.
            for action in ("m[0]=3;auto n=f(1);", "auto n=f(put(m));",
                           "auto n=apply(borrow_fn(f),put(m));",
                           "auto child=view_mut(m,0,1);auto n=f(1);"):
                src.write_text(PREFIX+"void bad(slice_mut<i32> m){auto v=view(m,0,1);"
                               "auto s=view(v,0,1);"+capture+action+"}")
                check(src, "E0500")
        for code, bodies in BAD.items():
            for body in bodies:
                src.write_text(PREFIX+"i32 main(){"+body+"return 0;}")
                check(src, code)
        for code, decl in [
            ("E0400", "Thin bad(slice<i32> s){return fn[s](i32 n)->i32{return s[0];};}"),
            ("E0400", "Thin bad(slice<i32> s){return fn[&s](i32 n)->i32{return s[0];};}"),
            ("E0600", "#noalloc i32 bad(slice<i32> s){auto f=fn[s]()->i32{auto p=alloc(s[0]);"
             "free(p);return 1;};return f();}"),
            ("E0600", "#pure i32 bad(slice<Thin> s){auto f=fn[s]()->i32{return s[0](1);};return f();}"),
            ("E0700", "#terminates i32 bad(slice<i32> s){auto f=fn[s]()->i32{return s[0];};return f();}"),
        ]:
            src.write_text(PREFIX+decl)
            check(src, code)
        # A rejection comes before invoking the backend or publishing output.
        src.write_text(PREFIX+"i32 main(){"+HEAP+CAPTURE+
                       "auto copy=f;free(h);return apply(borrow_fn(copy),1);}")
        for cc in STAGES:
            out.write_bytes(b"previous")
            run(cc, "build", src, "-o", out, status=1, env=NO_TOOLS)
            assert out.read_bytes() == b"previous"
    print("Seed shared slice captures, typed adapters, guarded storage and loan lifetimes passed")


if __name__ == "__main__":
    main()
