"""Closure loans of whole arrays, options and results across compiler stages."""
from pathlib import Path
import tempfile

from test_seed_borrowed import BUILD, NO_TOOLS, STAGES, check, compare, run

# None of these wrappers occur in a signature, alias or record. Exercise
# both direct calls and the fn_ref adapter after copying the environment.
LOCAL = """module local;
type Read=fn_ref(usize)->i32 #pure;
#pure i32 apply(Read f,usize n){return f(n);}
#pure i32 relay(Read f){return apply(f,1);}
#pure i32 main(){
    auto a=[-10,40,30];
    auto p=&a;
    Option<i32> t=Some(2);
    auto q=&t;
    auto f=fn[p,q](usize i)->i32{
        match(*q){
            Some(n)=>{return (*p)[i]+n;}
            None=>{return 0;}
        }
    };
    auto copy=f;
    auto indirect=fn[&p,&q](usize i)->i32{
        match(*q){
            Some(n)=>{return (*p)[i]+n;}
            None=>{return 0;}
        }
    };
    auto g=fn[&a,&t](usize i)->i32{
        match(t){
            Some(n)=>{return a[i]+n;}
            None=>{return 0;}
        }
    };
    auto saved=fn[t,a](usize i)->i32{
        match(t){
            Some(n)=>{return a[i]+n;}
            None=>{return 0;}
        }
    };
    #check(f(0)==-8 && copy(2)==32 && g(1)==42);
    #check(indirect(1)==42 && relay(borrow_fn(indirect))==42);
    #check(relay(borrow_fn(copy))==42 && relay(borrow_fn(g))==42);
    a[1]=1;
    t=None;
    #check(relay(borrow_fn(saved))==42);
    return saved(1);
}
"""

NAMED = """module named;
type Row=u8[2];
type Packet=Result<Option<Row>,u64>;
struct Block{Row bytes;Packet state;};
type Read=fn_ref()->i32;
i32 run(Read f){return f();}
Option<Row> contents(Packet* p){
    match(*p){Ok(data)=>{return data;}Err(err)=>{return None;}}
}
i32 number(Option<i32> x){match(x){Some(n)=>{return n;}None=>{return -1;}}}
i32 main(){
    auto r=Block{bytes:[0,40],state:Ok(Some([2,3]))};
    auto b=alloc(r);
    auto parent=&mut *b;
    auto p=&parent.bytes;
    auto q=&parent.state;
    auto f=fn[p,q]()->i32{
        auto nested=fn[p,q]()->Option<i32>{
            auto bytes=contents(q)?;
            return Some(cast<i32>((*p)[1])+cast<i32>(bytes[0]));
        };
        return number(nested());
    };
    auto copy=f;
    auto indirect=fn[&p,&q]()->i32{
        match(contents(q)){
            Some(v)=>{return cast<i32>((*p)[1])+cast<i32>(v[0]);}
            None=>{return -1;}
        }
    };
    #check(f()==42 && run(borrow_fn(copy))==42);
    #check(indirect()==42 && run(borrow_fn(indirect))==42);
    *parent=Block{bytes:[1,2],state:Err(18446744073709551615)};
    auto moved=move b;
    auto tag=&moved.state;
    auto check_error=fn[tag]()->bool{
        match(*tag){Err(e)=>{return e==18446744073709551615;}Ok(v)=>{return false;}}
    };
    #check(check_error());
    free(moved);
    arena storage {
        auto ptr=alloc(storage,r);
        auto row=&ptr.bytes;
        auto value=fn[row]()->Row{return *row;};
        auto old=value();
        ptr.bytes[1]=0;
        #check(old[1]==40);
    }
    return 42;
}
"""

NESTED = """module nested;
type Read=fn_ref()->i32;
i32 apply(Read f){return f();}
T roundtrip<T>(T item){
    Option<T> slot=Some(item);
    auto p=&slot;
    auto get=fn[p,item]()->T{match(*p){Some(x)=>{return x;}None=>{return item;}}};
    return get();
}
i32 main(){
    i32 Option=8;
    #check(Option < 10);
    Result<Option<i64[2]>,bool> input=Ok(Some([-9223372036854775808,42]));
    auto f=fn[&input]()->i32{
        auto p=&input;
        auto inner=fn[p]()->i32{
            match(*p){
                Ok(ok)=>{match(ok){
                    Some(v)=>{#check(v[0]==-9223372036854775808);return cast<i32>(v[1]);}
                    None=>{return 1;}
                }}
                Err(e)=>{return 2;}
            }
        };
        return apply(borrow_fn(inner));
    };
    #check(apply(borrow_fn(f))==42);
    input=Err(false);
    #check(roundtrip::<u8>(42)==42);
    return roundtrip::<i32>(42);
}
"""

PREFIX = """module storage;
type A=i32[2];
type T=Option<i32>;
struct Pair{ A data; T count; };
type Read=fn_ref(i32)->i32;
type Thin=fn(i32)->i32;
i32 consume(own Pair* p){free(p);return 1;}
i32 apply(Read f,i32 x){return f(x);}
i32 change(mut A* p){(*p)[0]=0;return 1;}
i32 modify(slice_mut<i32> s){s[0]=0;return 1;}
i32 val(T t){match(t){Some(x)=>{return x;}None=>{return 0;}}}
"""
HEAP = "auto h=alloc(Pair{data:[1,2],count:Some(3)});"
CAP = "auto p=&h.data;auto q=&h.count;auto f=fn[p,q](i32 i)->i32{return (*p)[0]+val(*q)+i;};"
A = "A a=[1,2];"
T = "T t=Some(2);"
BAD = {
    "E0400": [
        "i32 a=1;Option<a> x=None;",
        "i32 a=1;Result<Option<a>,bool> x=Err(false);",
        A+"auto p=&a;auto f=fn[p]()->void{(*p)[0]=1;};",
        A+"auto f=fn[&a]()->void{a[0]=1;};",
        T+"auto p=&t;auto f=fn[p]()->void{*p=None;};",
        T+"auto f=fn[&t]()->void{t=None;};",
        T+"auto p=&t;Thin f=fn[p](i32 i)->i32{return val(*p);};",
    ],
    "E0500": [
        HEAP+CAP+"auto other=f;free(h);auto n=other(1);",
        HEAP+CAP+"auto moved=move h;auto n=f(1);free(moved);",
        HEAP+CAP+"auto n=f(consume(move h));",
        HEAP+CAP+"auto n=apply(borrow_fn(f),consume(move h));",
        HEAP+CAP+"h.data[1]=1;auto n=f(1);free(h);",
        HEAP+CAP+"h.count=None;auto n=f(1);free(h);",
        HEAP+"auto p=&h.count;auto f=fn[p]()->T{return *p;};free(h);auto t=f();",
        HEAP+"auto p=&h.data;auto f=fn[&p]()->A{return *p;};free(h);auto row=f();",
        A+"auto p=&a;auto f=fn[&p](i32 i)->i32{return (*p)[0];};"
        "auto n=apply(borrow_fn(f),change(&mut a));",
        A+"auto p=&a;auto f=fn[p]()->A{return *p;};a[0]=1;auto n=f();",
        A+"auto p=&mut a;auto f=fn[p]()->A{return *p;};",
        A+"auto p=&mut a;auto f=fn[&p]()->A{return *p;};",
        A+"auto p=alloc(a);auto f=fn[&p]()->A{return *p;};free(p);",
        A+"auto f=fn[&a]()->i32{return a[0];};auto v=view_mut(a,0,2);auto n=f();",
        A+"auto v=view_mut(a,0,2);auto f=fn[&a]()->i32{return a[0];};v[0]=2;",
        A+"auto f=fn[&a](i32 n)->i32{return a[0];};auto z=f(modify(view_mut(a,0,2)));",
        A+"auto f=fn[&a](i32 n)->i32{return a[0];};auto z=apply(borrow_fn(f),change(&mut a));",
        A+"auto f=fn[&a]()->i32{return a[0];};while(f()==1){a[0]=2;}",
        A+"a[0]=fn[&a]()->i32{return a[1];}();",
        A+"auto p=&a;auto f=fn[p]()->i32{return (*p)[0];};auto g=[f];",
        T+"auto p=&t;auto f=fn[p]()->T{return *p;};auto g=f;t=None;auto v=g();",
        T+"auto f=fn[&t]()->T{return t;};auto g=fn[f]()->T{return f();};",
        T+"auto f=fn[&t]()->T{return t;};auto m=&mut t;auto v=f();",
        T+"auto m=&mut t;auto f=fn[&t]()->T{return t;};*m=None;",
        T+"auto m=&mut t;auto p=&*m;auto f=fn[p]()->T{return *p;};*m=None;auto v=f();",
        T+"auto p=&t;auto f=fn[p]()->T{return *p;};t=f();",
        T+"auto p=&t;auto f=fn[&p]()->T{return *p;};t=None;auto n=f();",
    ],
}


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="loan captures ") as folder:
        src, out = Path(folder)/"main.c100", Path(folder)/"app"
        for text in LOCAL, NAMED, NESTED:
            compare(src, out, text)
        compare(src, out, LOCAL.replace("(*p)[i]", "(*p)[3]"), b"T0006")
        compare(src, out, PREFIX+"i32 main(){"+T+
                "auto p=&t;auto f=fn[p](i32 n)->i32{return val(*p)+n;};"
                "return apply(borrow_fn(f),2147483647);}", b"T0001")
        for code, cases in BAD.items():
            for body in cases:
                src.write_text(PREFIX+"i32 main(){"+body+"return 0;}")
                check(src, code)
        for code, function in [
            ("E0400", "Thin escape(A a){auto p=&a;return fn[p](i32 i)->i32{return (*p)[0];};}"),
            ("E0400", "Thin escape(T t){return fn[&t](i32 i)->i32{return val(t);};}"),
            ("E0600", "#noalloc i32 bad(T* p){auto f=fn[p]()->i32{auto x=alloc(*p);"
             "free(x);return 1;};return f();}"),
            ("E0600", "#pure i32 bad(A* p){auto f=fn[p]()->i32{auto x=alloc(*p);"
             "free(x);return 1;};auto copy=f;return copy();}"),
        ]:
            src.write_text(PREFIX+function)
            check(src, code)
        # An inferred, local wrapper costs its reconstructed storage in
        # the lifted function. Test both sides of the 256-cell limit.
        values = ",".join(["0"]*255+["42"])
        for extra in ("", ",x"):
            text = ("module bound; i32 main(){i32 x=1;auto a=["+values+"];auto p=&a;"
                    "auto f=fn[p"+extra+"]()->i32{return (*p)[255];};return f();}")
            if not extra:
                compare(src, out, text)
            else:
                src.write_text(text)
                check(src, stages=STAGES[:1])
                check(src, "E0200", stages=STAGES[1:])
        # A capture cannot outlive a loan even through a copied closure.
        src.write_text(PREFIX+"i32 main(){"+HEAP+CAP+
                       "auto other=f;free(h);return apply(borrow_fn(other),1);}")
        for cc in STAGES:
            out.write_bytes(b"old")
            run(cc, "build", src, "-o", out, status=1, env=NO_TOOLS)
            assert out.read_bytes() == b"old"
    print("Seed array and tagged captures, local wrappers, callbacks and lifetime checks passed")


if __name__ == "__main__":
    main()
