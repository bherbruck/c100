"""Semantic and runtime regressions for tagged values and effect bounds."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile

CC = Path(sys.argv[1] if len(sys.argv) > 1 else "build/c100").resolve()

# Expected exit status or trap, then a complete source without the module.
PROGRAMS = [
    (42, """
        #pure Result<u32,u32> nonzero(u32 x) {
            if (x == 0) { return Err(9); }
            return Ok(x);
        }
        #pure Result<u32,u32> half(u32 x) { return Ok(nonzero(x)? / 2); }
        i32 main() {
            match (half(0)) {
                Err(code) => { #check(code == 9); }
                Ok(n) => { #check(false); }
            }
            match (half(84)) {
                Ok(n) => { return cast<i32>(n); }
                Err(code) => { return -1; }
            }
        }"""),
    (42, """
        type Input=Option<i32>;
        Input tick(mut i32* p) {
            *p=*p+1;
            if (*p == 1) {return Some(42);}
            return None;
        }
        Option<u8> read(mut i32* p) {
            arena scratch {
                auto q=alloc(scratch, tick(p)?);
                return Some(cast<u8>(*q));
            }
        }
        i32 main(){
            i32 calls=0;
            auto first=read(&mut calls);
            #check(calls==1);
            match (read(&mut calls)) {
                None => { #check(calls==2); }
                Some(n) => { #check(false); }
            }
            match (first) {
                Some(x) => { return cast<i32>(x); }
                None => { return -1; }
            }
        }"""),
    (42, """
        struct Pair { i32 a; i32 b; };
        type R=Result<Pair,i32[3]>;
        R fail() { return Err([10,12,20]); }
        Result<bool,i32[3]> forward() {
            auto ignored=fail()?;
            return Ok(false);
        }
        i32 main() {
            match (forward()) {
                Err(a) => { return a[0]+a[1]+a[2]; }
                Ok(b) => { return 1; }
            }
        }"""),
    (42, """
        type Nested = Option<Result<Option<i32>,bool>>;
        i32 main() {
            Nested data=Some(Ok(Some(41)));
            match (data) {
                None => {return -1;}
                Some(r) => {
                    match (r) {
                        Ok(o) => {
                            match (o) {
                                Some(n) => {n=n+1; return n;}
                                None => {return -2;}
                            }
                        }
                        Err(b) => {return -3;}
                    }
                }
            }
        }"""),
    (42, """
        type Op = fn(i32)->i32 #effects();
        struct Record { Option<Op> f; };
        #noblock #effects() i32 plus(i32 x){return x+1;}
        #noblock i32 apply(Record r) {
            match (r.f) {
                Some(op) => {return op(41);}
                None => {return 0;}
            }
        }
        i32 main(){return apply(Record{f:Some(plus)});}"""),
    (42, """
        Result<T,u8> wrap<T>(T x){return Ok(x);}
        i32 main(){
            match (wrap::<Option<i32>>(Some(42))) {
                Err(e) => {return -1;}
                Ok(v) => {
                    match (v) {
                        None => {return -2;}
                        Some(n) => {return n;}
                    }
                }
            }
        }"""),
    (42, """
        i32 Ok(i32 x){return x+1;}
        i32 Some(i32 x){return x+2;}
        i32 main(){i32 None=39; return Some(Ok(None));}"""),
    (42, """
        #effects(alloc,external_write) #noblock
        i32 use() { auto p=alloc(42); auto n=*p; free(p); return n; }
        #effects(alloc,external) i32 run(fn()->i32 #effects(alloc,external) op) {return op();}
        i32 main(){return run(use);}"""),
    (42, """
        i32 repeat<T>(fn_ref(T)->T op, T x, i32 count) {
            if(count==0){return cast<i32>(x);}
            return repeat::<T>(op,op(x),count-1);
        }
        i32 main() {
            auto factor=3;
            auto f=fn[&factor](i32 n)->i32{return n+factor;};
            return repeat::<i32>(borrow_fn(f),36,2);
        }"""),
    (42, """
        type Callback=fn_ref(i32)->i32;
        type Wrapper=fn(Callback,i32)->i32;
        type Plain=fn(i32)->i32;
        i32 apply(Callback cb, i32 n){return cb(n);}
        i32 inc(i32 x){return x+1;}
        i32 dec(i32 x){return x-1;}
        T identity<T>(T x){return x;}
        i32 main(){
            Wrapper wrapper=identity::<Wrapper>(apply);
            Plain slot=identity::<Plain>(inc);
            #check(wrapper(borrow_fn(slot),40)==41);
            slot=dec;
            return wrapper(borrow_fn(slot),43);
        }"""),
    (42, """
        type Ref=fn_ref(i32)->i32;
        i32 apply(Ref cb,i32 n){return cb(n);}
        i32 main(){
            auto q=alloc(2);
            auto k=&*q;
            auto f=fn[k](i32 n)->i32{return n+*k;};
            auto g=f;
            i32 answer=apply(borrow_fn(g),40);
            free(q);
            return answer;
        }"""),
    (42, "type A0=i32; type B0=i32;" + "".join(
        f"type {p}{i+1}=Result<{p}{i},{p}{i}>;" for p in "AB" for i in range(30))
        + "void same(A30 p){B30 q=p;} i32 main(){return 42;}"),
    ("T0005", """
        Result<i32,u8> fail(){return Err(5);}
        Result<bool,u8> propagate() #ensures(false) {
            i32 n=fail()?;
            return Ok(n==0);
        }
        i32 main(){auto r=propagate(); return 1;}"""),
    ("T0002", """
        Option<i32> trap(){return Some(1/0);}
        Option<i32> forward(){return Some(trap()?);}
        i32 main(){auto resultValue=forward(); return 1;}"""),
]


def body(s):
    return "i32 main(){" + s + " return 0;}"


CALLBACKS = """
    type Ref=fn_ref(i32)->i32;
    type Plain=fn(i32)->i32;
    i32 apply(Ref cb,i32 n){return cb(n);}
    i32 add(i32 n){return n+1;}
    i32 change(mut Plain* p){*p=add;return 41;}
    T id<T>(T x){return x;}
"""

ERRORS = [
    ("E0400", body("auto x=Some(1);")),
    ("E0400", body("auto x=None;")),
    ("E0400", body("auto x=Ok(1);")),
    ("E0400", body("Result<i32,u8> x=Some(1);")),
    ("E0400", body("Result<i32,u8> x=Ok(1,2);")),
    ("E0400", body("Result<i32,u8> x=Err();")),
    ("E0401", body("Result<i32,u8> x=Err(256);")),
    ("E0400", body("Option<i32> x=Some(true);")),
    ("E0400", body("Option<i32> x=None; auto n=x?;")),
    ("E0400", "Option<i32> f(){i32 x=1; return Some(x?);}"),
    ("E0400", "Option<i32> f(Result<i32,u8> x){return Some(x?);}"),
    ("E0400", "Result<i32,u8> f(Result<i32,i8> x){return Ok(x?);}"),
    ("E0400", "Result<i32,u8> f(Option<i32> x){return Ok(x?);}"),
    ("E0400", "Result<i32,u8> f(Result<i32,u8> x) #requires(x? > 0){return x;}"),
    ("E0400", "type Bad=Result<i32>;"),
    ("E0400", "type Bad=Option<i32,i32>;"),
    ("E0400", "type Bad=Result<i32,void>;"),
    ("E0400", "type Bad=Option<i32[1152921504606846975]>;"),
    ("E0500", "type Bad=Result<own i32*,i32>;"),
    ("E0500", "type Bad=Result<i32,slice<i32>>;"),
    ("E0500", "type Bad=Option<i32*>;"),
    ("E0400", body("auto x=7; Option<fn()->i32> f=Some(fn[x]()->i32{return x;});")),
    ("E0400", body("Option<i32> x=None; match(x){Some(a)=>{} Some(b)=>{}}")),
    ("E0400", body("Option<i32> x=None; match(x){Some(a)=>{} None(b)=>{}}")),
    ("E0400", body("Option<i32> x=None; match(x){Some=>{} None=>{}}")),
    ("E0400", body("Option<i32> x=None; match(x){Err(e)=>{} Ok(y)=>{}}")),
    ("E0400", body("match(1){Some(a)=>{} None=>{}}")),
    ("E0301", body("Option<i32> x=None; match(x){Some(a)=>{} None=>{auto n=a;}}")),
    ("E0302", body("Option<i32> x=None; match(x){Some(x)=>{} None=>{}}")),
    ("E0400", "i32 f(Option<i32> x){match(x){Some(n)=>{return n;} None=>{}}}"),
    ("E0500", "Option<i32> f(Option<i32> x){auto p=alloc(1); auto n=x?; free(p); return Some(n);}"),
    ("E0600", "#effects() void f(){free(alloc(1));}"),
    ("E0600", "#effects(alloc) #noalloc void f(){arena r {auto p=alloc(r,1);}}"),
    ("E0600", "#effects(io) #pure void f(fn()->void #effects(io) g){g();}"),
    ("E0600", "#effects(alloc,alloc) void f(){}"),
    ("E0600", "#effects(bogus) void f(){}"),
    ("E0600", "#noblock void f(fn()->void g){g();}"),
    ("E0600", "#noblock void f(fn()->void #effects(block) g){g();}"),
    ("E0600", "#effects(io) void f(fn()->void #effects(io,clock) g){g();}"),
    ("E0600", "#effects() void f(){g();} void g(){free(alloc(0));}"),
    ("E0400", "void f(fn()->void #effects(io) g){fn()->void #effects(clock) h=g;}"),
    ("E0500", CALLBACKS + "void save(Ref input){auto x=fn[&input](i32 p)->i32{return input(p);};}"),
    ("E0500", CALLBACKS + "void save(Ref input){auto x=id::<Ref>(input);}"),
    ("E0500", CALLBACKS + "void save(Ref input){auto x=id::<Option<Ref>>(Some(input));}"),
    ("E0500", CALLBACKS + "void save(Ref input){auto x=alloc(input);}"),
    ("E0500", CALLBACKS + "void save(Ref input){auto x=&input;}"),
    ("E0500", CALLBACKS + "void save(Ref input){auto x=[input];}"),
    ("E0500", CALLBACKS + "type Alias=Ref; type Saved=fn()->Alias;"),
    ("E0500", CALLBACKS + "type Saved=Ref[2];"),
    ("E0500", CALLBACKS + "type Saved=Result<Plain,Ref>;"),
    ("E0500", CALLBACKS + "type Saved=own Ref*;"),
    ("E0400", CALLBACKS + "void save(Ref input){auto x=id::<Plain>(input);}"),
    ("E0500", CALLBACKS + body("auto x=id::<own i32*>(alloc(1)); free(x);")),
    ("E0500", CALLBACKS + body("Plain f=add; auto x=apply(borrow_fn(f),change(&mut f));")),
    ("E0500", CALLBACKS + body("""
        Plain f=add;
        auto p=&mut f;
        auto x=apply(borrow_fn(f),change(&mut *p));""")),
    ("E0500", CALLBACKS + body("""
        auto q=alloc(2);
        auto k=&*q;
        auto f=fn[k](i32 n)->i32{return n+*k;};
        auto g=f;
        free(q);
        auto x=apply(borrow_fn(g),40);""")),
    ("E0400", CALLBACKS + body("""
        auto k=1;
        auto f=fn[k](i32 n)->i32{return k+n;};
        auto q=id::<Plain>(f);""")),
    ("E0400", CALLBACKS + """
        i32 safe(fn_ref(i32)->i32 #noblock cb){return cb(42);}
        i32 main(){auto f=add;return safe(borrow_fn(f));}"""),
    ("E0400", "void grow<T>(T x){grow::<Option<T>>(Some(x));}" + body("grow::<i32>(1);")),
    ("E0302", "T shadow<T>(T T){return T;}" + body("auto n=shadow::<i32>(42);")),
    ("E0302", "T shadow<T>(T x){i32 T=1;return x;}" + body("auto n=shadow::<i32>(42);")),
]


def run(*args, status=0):
    p = subprocess.run(args, capture_output=True, text=True, timeout=15)
    if p.returncode != status:
        raise ValueError((args, status, p.returncode, p.stdout, p.stderr))
    return p


def main():
    with tempfile.TemporaryDirectory(prefix="c100 extension ") as tmp:
        src = Path(tmp) / "test.c100"
        out = Path(tmp) / "app"
        for code, source in ERRORS:
            src.write_text("module demo;\n" + source)
            p = run(CC, "check", src, "--json", status=1)
            errors = json.loads(p.stdout)["diagnostics"]
            if code not in [d["code"] for d in errors]:
                raise ValueError((source, code, errors))
        for want, source in PROGRAMS:
            src.write_text("module demo;\n" + source)
            run(CC, "check", src, "--json")
            for mode in ("run", "0", "2"):
                cmd = [CC, "run", src]
                if mode != "run":
                    run(CC, "build", src, "-o", out, "--opt", mode)
                    cmd = [out]
                p = run(*cmd, status=want if isinstance(want, int) else 101)
                if isinstance(want, str) and want not in p.stderr:
                    raise ValueError((source, want, p.stderr))
    print(f"{len(ERRORS)} extension rejections and {len(PROGRAMS)} interpreter/native cases passed")


if __name__ == "__main__":
    main()
