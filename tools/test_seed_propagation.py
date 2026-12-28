"""Seed propagation exits, pending owner arguments and typed pointer expressions."""
import argparse
from itertools import product
from pathlib import Path
import tempfile

from test_seed_borrowed import BUILD, NO_TOOLS, STAGES, check, compare, run


OWNERS = """module temporary;
type Maybe=Option<i32>;
type Box=own i32*;
Maybe release(Box p){auto n=*p;free(p);if(n==0){return None;}return Some(n);}
Box make(i32 n){return alloc(n);}
i32 pair(Box p,i32 n){auto a=*p;free(p);return a+n;}
i32 later(i32 n,Box p){return pair(move p,n);}
i32 fail(){#check(false);return 0;}
i32 expect_value(Maybe x){match(x){Some(v)=>{return v;}None=>{return -1;}}}
Maybe take(own Maybe* p){auto read=*p;free(p);return Some(read?);}
Maybe test(Maybe x){
    auto p=make(1);
    i32 first=release(move p)?;
    p=alloc(x?);
    return Some(first+release(move p)?);
}
Maybe order(Maybe x){return Some(later(x?,alloc(1)));}
Maybe after(Maybe x){return Some(pair(alloc(1),1)+x?);}
Maybe context(bool hit){
    if(hit){own i32* p=alloc(Some(42)?);return release(move p);}
    own i32* empty=alloc(None?);
    return release(move empty);
}
Maybe skip(Maybe x){return Some(later(x?,make(fail())));}
Maybe chained(Maybe x){auto p=alloc(1);free(p);return Some(pair(alloc(x?),1));}
Maybe context_arg(){return Some(pair(alloc(Some(41)?),1));}
Maybe nested(){
    auto p=alloc(42);
    auto q=&*p;
    auto read=fn[q]()->Maybe{Maybe missing=None;return Some(*q+missing?);};
    auto result_tag=read();
    free(p);
    return Some(result_tag?);
}
Maybe after_join(Maybe x){
    auto p=alloc(1);
    match(x){
        Some(n)=>{free(p);}
        None=>{free(p);}
    }
    return Some(x?);
}
Maybe flag(Option<bool> x){
    auto p=alloc(41);
    auto n=release(move p)?;
    if(x?&&n>0){return Some(n+1);}
    return None;
}
i32 main(){
    #check(expect_value(test(Some(41)))==42 && expect_value(test(None))==-1);
    #check(expect_value(order(Some(41)))==42 && expect_value(order(None))==-1);
    #check(expect_value(after(Some(40)))==42 && expect_value(after(None))==-1);
    #check(expect_value(context(true))==42 && expect_value(context(false))==-1);
    #check(expect_value(skip(None))==-1 && expect_value(nested())==-1);
    #check(expect_value(after_join(None))==-1 && expect_value(after_join(Some(42)))==42);
    #check(expect_value(context_arg())==42);
    #check(expect_value(take(alloc(Some(42))))==42 && expect_value(take(alloc(None)))==-1);
    #check(expect_value(chained(None))==-1);
    #check(expect_value(flag(None))==-1 && expect_value(flag(Some(true)))==42);
    return expect_value(chained(Some(41)));
}
"""

LOANS = """module borrowed;
type Maybe=Option<i32>;
struct Row{Maybe n;};
i32 value(Maybe x){match(x){None=>{return 0;}Some(n)=>{return n;}}}
#pure Maybe copy(Maybe* p){return Some((*p)?);}
Maybe bump(mut Maybe* p){
    *p=Some((*p)?+1);
    return *p;
}
i32 write(mut i32* dst,i32 n){*dst=n;return n;}
Maybe later(mut i32* dst,Maybe* src){return Some(write(dst,(*src)?));}
Maybe from(Row* p){return Some(p.n?);}
Maybe captured(Row r){
    auto p=&r;
    auto get=fn[p]()->Maybe{return Some(p.n?);};
    return get();
}
Maybe arm(Maybe x){
    arena a{
        mut Maybe* p=alloc(a,x);
        return Some((*p)?);
    }
}
Maybe at(Row* r,Option<usize> i){
    auto rows=[*r];
    return Some(rows[i?].n?);
}
i32 main(){
    Maybe x=Some(41);
    Maybe none=None;
    i32 result_code=5;
    #check(value(copy(&x))==41 && value(copy(&none))==0);
    #check(value(bump(&mut none))==0 && value(none)==0);
    #check(value(bump(&mut x))==42);
    #check(value(later(&mut result_code,&none))==0 && result_code==5);
    #check(value(later(&mut result_code,&x))==42 && result_code==42);
    auto r=Row{n:x};
    #check(value(from(&r))==42 && value(captured(r))==42);
    #check(value(captured(Row{n:None}))==0);
    #check(value(arm(None))==0 && value(arm(x))==42);
    #check(value(at(&r,None))==0 && value(at(&r,Some(0)))==42);
    return result_code;
}
"""

ERRORS = """module errors;
struct Failure{u64 status; u8[2] bytes;};
type Item=Result<u8,Failure>;
type Count=Result<i32,Failure>;
Item release(own Item* p){auto saved=*p;free(p);return saved;}
Count transfer(own Item* p){return Ok(cast<i32>(release(move p)?));}
Count borrow(Item* p){return Ok(cast<i32>((*p)?));}
Count create(bool hit){
    if(hit){own u8* p=alloc(Ok(42)?);auto n=*p;free(p);return Ok(cast<i32>(n));}
    own u8* other=alloc(Err(Failure{status:18446744073709551615,bytes:[1,2]})?);
    free(other);
    return Ok(0);
}
i32 check_result(Count c){
    match(c){
        Ok(n)=>{return n;}
        Err(e)=>{#check(e.status==18446744073709551615 && e.bytes[0]==1 && e.bytes[1]==2);return -1;}
    }
}
i32 main(){
    Item bad=Err(Failure{status:18446744073709551615,bytes:[1,2]});
    #check(check_result(transfer(alloc(bad)))==-1);
    #check(check_result(borrow(&bad))==-1);
    #check(check_result(create(false))==-1 && check_result(create(true))==42);
    return check_result(transfer(alloc(Ok(42))));
}
"""

PREFIX = """module propagation;
type Tag = Option<i32>;
type Box = own i32*;
Tag read(Box p){auto n=*p;free(p);return Some(n);}
Box create(){return alloc(1);}
i32 pair(Box p,i32 x){free(p);return x;}
i32 inc(i32 x){return x+1;}
i32 flip(i32 x,Box p){free(p);return x;}
Tag absent(){return None;}
"""

# The operand is evaluated before the failure edge. Consumption in the
# operand is visible, while consumption later in the expression is not.
ALLOC = "auto p=alloc(1);"
BAD = [
    ALLOC+"auto y=x?;free(p);return Some(y);",
    ALLOC+"auto y=absent()?;free(p);return Some(y);",
    ALLOC+"if(false && x?>0){free(p);return x;}free(p);return x;",
    ALLOC+"while(x?>0){free(p);return x;}free(p);return x;",
    ALLOC+"*p=x?;free(p);return x;",
    ALLOC+"return Some(x?+read(move p)?);",
    ALLOC+"auto q=&*p;auto g=fn[q]()->Tag{Tag y=None;return Some(*q+y?);};"
          "auto n=g()?;free(p);return Some(n);",
    "auto fnc=fn(Box p,i32 y)->i32{free(p);return y;};return Some(fnc(alloc(1),x?));",
    "auto p=alloc(x);auto y=(*p)?;free(p);return Some(y);",
    "auto p=alloc(x);*p=Some((*p)?+1);free(p);return x;",
    "if(true){auto p=alloc(1);auto m=x?;free(p);}return x;",
    # A borrow may end on failure. It still excludes incompatible reads
    # and writes on the continuation, including the reserved destination.
    "auto p=&mut x;auto y=x?;*p=None;return Some(y);",
    "auto p=&x;x=Some(1);return Some((*p)?);",
    "auto p=alloc(x);auto r=&*p;free(p);return Some((*r)?);",
    ALLOC+"*p=read(move p)?;return x;",
    ALLOC+"auto r=&*p;auto y=read(move p)?;return Some(*r);",
    ALLOC+"free(p);auto y=x?;return Some(*p);",
    ALLOC+"free(p);p=alloc(x?);return x;",
    # Contextual variants must not smuggle an owner or borrow into a tag.
    ALLOC+"own i32* q=Some(move p)?;free(q);return x;",
    "i32 n=1;i32* p=Some(&n)?;return Some(*p);",
    "return Some(pair(Some(alloc(1))?,x?));",
]

# The inner call must restore the pending status of every enclosing
# call. A single flag with no stack discipline misses later arguments.
for owner in ("alloc(1)", "create()", "move p", "alloc(x?)"):
    for later in ("x?", "inc(x?)", "inc(1)+absent()?", "read(alloc(2))?",
                  "pair(alloc(2),1)+x?", "pair(create(),absent()?)", "Some(42)?"):
        setup = ALLOC if owner == "move p" else ""
        BAD.append(setup+f"return Some(pair({owner},{later}));")

ASYNC = "async i32 step(){return 1;}async Tag f(Tag x){"
DECLS = [
    ("T generic<T>(own T* p,T n){free(p);return n;}"
     "Tag f(Tag x){return Some(generic::<i32>(alloc(1),x?));}", "E0500"),
    ("Tag f(Tag x,Box p){auto m=x?;free(p);return Some(m);}", "E0500"),
    (ASYNC+"auto t=step();auto y=x?;auto z=await t;return Some(y);}", "E0500"),
    (ASYNC+"scope{auto j=spawn step();auto y=x?;auto z=await j;return Some(y);}}", "E0500"),
    (ASYNC+ALLOC+"auto y=x?;free(p);return Some(y);}", "E0500"),
    (ASYNC+ALLOC+"free(p);auto y=x?;return Some(y);}", None),
    # Diagnose ill-typed operands before checking a potential exit.
    ("Tag f(){"+ALLOC+"auto y=(*p)?;free(p);return Some(y);}", "E0400"),
    ("Tag f(){"+ALLOC+"auto y=Some(1)?;free(p);return Some(y);}", "E0400"),
    ("Tag f(){"+ALLOC+"i32 y=Some(true)?;free(p);return Some(y);}", "E0400"),
    ("Tag f(){"+ALLOC+"u8 y=Some(256)?;free(p);return None;}", "E0401"),
    ("Tag f(Tag x){"+ALLOC+"u8 y=x?;free(p);return None;}", "E0400"),
    ("Tag f(){"+ALLOC+"auto y=Some(move p)?;return None;}", "E0400"),
    ("Tag f(){auto p=alloc(None?);free(p);return None;}", "E0400"),
    ("#pure Tag f(mut Tag* p){return Some((*p)?);}", "E0600"),
    ("#noalloc Tag f(Tag x){auto p=alloc(x?);free(p);return x;}", "E0600"),
]

TRAPS = [
    ("Tag f(i32 n) #ensures(n>0){auto p=create();free(p);return Some(absent()?);}"
     "i32 main(){auto n=f(0);return 0;}", b"T0005"),
    ("Tag f(){auto p=alloc(read(alloc(1))? / 0);free(p);return None;}"
     "i32 main(){auto n=f();return 0;}", b"T0002"),
    ("Tag f(){auto p=alloc(1);free(p);return Some(2147483647+read(create())?);}"
     "i32 main(){auto n=f();return 0;}", b"T0001"),
]


def nesting_matrix(src):
    # Each wrapper puts the operand in one of six evaluation contexts.
    # Only the second holds an earlier owner argument across the operand.
    contexts = [
        ("inc({})", False),
        ("pair(create(),{})", True),
        ("flip({},create())", False),
        ("pair(alloc({}),1)", False),
        ("pair(alloc(1),1)+{}", False),
        ("read(alloc({}))?", False),
    ]
    accepted = rejected = 0
    for shape in product(contexts, repeat=3):
        expr = "x?"
        pending = False
        for wrapper, holds_owner in shape:
            expr = wrapper.format(expr)
            pending |= holds_owner
        src.write_text(PREFIX+"Tag f(Tag x){return Some("+expr+");}")
        check(src, "E0500" if pending else None)
        if pending:
            rejected += 1
        else:
            accepted += 1
    print(f"Three nested argument contexts passed with {accepted} accepts and {rejected} rejections")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", action="store_true",
                        help="also check all 216 three-level call combinations")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="owner exits ") as tmp:
        src, out = Path(tmp)/"main.c100", Path(tmp)/"app"
        for text in (OWNERS, LOANS, ERRORS):
            compare(src, out, text)
        for text, trap in TRAPS:
            compare(src, out, PREFIX+text, trap)
        for body in BAD:
            src.write_text(PREFIX+"Tag f(Tag x){"+body+"}")
            check(src, "E0500")
        for text, code in DECLS:
            src.write_text(PREFIX+text)
            check(src, code)

        if args.matrix:
            nesting_matrix(src)

        src.write_text(PREFIX+"Tag f(Tag x){return Some(pair(create(),read(create())?));}"
                       "i32 main(){auto n=f(None);return 0;}")
        for cc in STAGES:
            out.write_bytes(b"prior binary")
            run(cc, "build", src, "-o", out, status=1, env=NO_TOOLS)
            assert out.read_bytes() == b"prior binary"
        for cc in STAGES[1:]:
            assert not run(cc, "emit-c", src, status=1, env=NO_TOOLS)[0]

    print("Seed propagation, owner handoff, loans, nested calls and exit checks passed")


if __name__ == "__main__":
    main()
