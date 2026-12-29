"""Compare tagged values, match and early returns across all compiler stages."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from test_seed_record_native import TAG_CALLBACK_ERRORS, TAG_NESTED_ERRORS

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]


def run(*args, status=0):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=30)
    assert p.returncode == status, (args, p.returncode, p.stdout[:500], p.stderr[:500])
    return p.stdout, p.stderr


def check(path, code=None, stages=STAGES):
    answers = set()
    for cc in stages:
        data, _ = run(cc, "check", path, "--json", status=int(bool(code)))
        answer = json.loads(data)
        assert answer["ok"] == (not code), answer
        if code:
            d = answer["diagnostics"][0]
            assert d["code"] == code, (cc, path.read_text(), d)
            answers.add((answer["revision"], d["file"], d["start"], d["end"]))
        else:
            answers.add(answer["revision"])
    assert len(answers) == 1, (path.read_text(), answers)


def compare(path, status=42, trap=None):
    check(path)
    expected = run(STAGES[0], "run", path, status=status)
    if trap:
        assert expected[1].startswith(trap), expected
    assert len({run(cc, "emit-c", path) for cc in STAGES[1:]}) == 1
    for cc, opt in zip(STAGES[2:], ("0", "2")):
        out = path.with_suffix(".out")
        run(cc, "build", path, "--opt", opt, "-o", out)
        assert run(out, status=status) == expected, (cc, path.read_text())


PROGRAMS = [
    # Change success type while preserving the error. The first match
    # reads an array copied out of the error arm. The second reads a record.
    """
    struct Pair {i32 a; i32 b;};
    type R = Result<Pair,i32[3]>;
    R load(bool valid) {
        if(valid){return Ok(Pair{a:40,b:2});}
        return Err([10,12,20]);
    }
    Result<i32,i32[3]> forward(bool valid) {
        auto pair=load(valid)?;
        return Ok(pair.a+pair.b);
    }
    i32 main() {
        match(forward(false)){
            Err(a)=>{#check(a[0]+a[1]+a[2]==42);}
            Ok(x)=>{return -1;}
        }
        match(forward(true)){
            Ok(x)=>{return x;}
            Err(a)=>{return -2;}
        }
    }
    """,
    # Nested tags in a callback signature, both arm orders, mutation of
    # a copied binder, same binder name reused in another arm.
    """
    type Nested = Option<Result<Option<i32>,bool>>;
    type Reader = fn(bool)->Nested #pure;
    #pure Nested read(bool yes) {
        if(yes){return Some(Ok(Some(41)));}
        return None;
    }
    i32 main(){
        Reader f=read;
        Nested data=f(false);
        match(data){
            Some(r)=>{return -1;}
            None=>{data=f(true);}
        }
        match(data){
            None=>{return -2;}
            Some(r)=>{
                match(r){
                    Ok(o)=>{match(o){Some(n)=>{n=n+1;return n;} None=>{return -3;}}}
                    Err(o)=>{return -4;}
                }
            }
        }
    }
    """,
    # Contextual constructors, propagation in a condition, and an error
    # in the first argument preventing a later trap.
    """
    enum Reason {Bad, Empty};
    type R=Result<i32,Reason>;
    R add(i32 a,i32 b){return Ok(a+b);}
    R test(bool yes){
        if(!yes){return add(Err(Reason.Empty)?,1/0);}
        if(yes || Err(Reason.Bad)?){return Ok(Ok(40)? + 2);}
        return Err(Reason.Bad);
    }
    i32 main(){
        match(test(false)){
            Ok(n)=>{return -1;}
            Err(e)=>{#check(e==Reason.Empty);}
        }
        match(test(true)){
            Ok(n)=>{return n;}
            Err(e)=>{return -2;}
        }
    }
    """,
    # Exactly-once evaluation and ordering through a mutable slice.
    """
    Option<i32> next(slice_mut<i32> count) {
        count[0]=count[0]+1;
        if(count[0]>1){return None;}
        return Some(42);
    }
    Option<u8> read(slice_mut<i32> count) { return Some(cast<u8>(next(count)?)); }
    i32 main(){
        i32[1] data=[0];
        auto first=read(view_mut(data,0,1));
        #check(data[0]==1);
        match(read(view_mut(data,0,1))){
            Some(v)=>{return -1;}
            None=>{#check(data[0]==2);}
        }
        match(first){Some(v)=>{return cast<i32>(v);} None=>{return -2;}}
    }
    """,
    # Ordinary declarations with constructor names still win lookup.
    """
    i32 Ok(i32 x){return x+1;}
    i32 Some(i32 x){return x+2;}
    i32 match(i32 x){return x;}
    i32 main(){i32 None=39;return match(Some(Ok(None)));}
    """,
    # A loop with both break and continue leaving match arms.
    """
    i32 main(){
        i32 n=0;
        Option<i32> step=Some(21);
        while(true){
            match(step){
                None=>{break;}
                Some(delta)=>{n=n+delta;if(n>=42){step=None;}continue;}
            }
        }
        return n;
    }
    """
]


def body(text):
    return "i32 main(){" + text + "return 0;}"


ERRORS = [
    *TAG_CALLBACK_ERRORS,
    *TAG_NESTED_ERRORS,
    ("E0400", "Option<u32> f(u32 n){while(n>0)#decreases(Some(n)?){n=n-1;}return Some(n);}"),
    ("E0400", "Option<i32> f() #requires((Some(1))??==0){return Some(1);}"),
    ("E0400", "Option<i32> f() #requires(None?==0){return Some(1);}"),
    ("E0400", "Option<i32> f() #requires(cast<u8>(1)?==0){return Some(1);}"),
    ("E0500", "Option<i32> f(slice<u8> x){slice<u8> data=Some(x)?;return Some(1);}"),
    ("E0400", "Option<i32> f(){f32 y=abs(Some(true)?);return Some(1);}"),
    ("E0400", "Option<i32> f(){f32[1] y=[Some(true)?];return Some(1);}"),
    ("E0400", "Option<i32> f(){f32 y=abs(Err(7)?);return Some(1);}"),
    ("E0400", "Option<i32> f(){f32[1] y=[Err(7)?];return Some(1);}"),
    ("E0500", "Option<i32> f(){auto x=alloc(1);f32 y=abs(Some(1)?);free(x);return Some(1);}"),
    ("E0500", "Option<i32> f(){auto x=alloc(1);f32[1] y=[None?];free(x);return Some(1);}"),
    ("E0500", "i32 use(own i32* x,f32 y){free(x);return 0;}"
              "Option<i32> f(){auto k=use(alloc(1),fma(1,None?,0));return Some(k);}"),
    ("E0400", body("auto x=Some(42);")),
    ("E0400", body("auto x=None;")),
    ("E0400", body("Result<i32,u8> x=Some(1);")),
    ("E0400", body("Result<i32,u8> x=Ok(1,2);")),
    ("E0400", body("Result<i32,u8> x=Err();")),
    ("E0401", body("Result<i32,u8> x=Err(256);")),
    ("E0400", body("Option<i32> x=Some(true);")),
    ("E0400", body("Option<i32> x=None; auto n=x?;")),
    ("E0400", "Option<i32> f(){i32 x=1;return Some(x?);}"),
    ("E0400", "Option<i32> f(Result<i32,u8> x){return Some(x?);}"),
    ("E0400", "Result<i32,u8> f(Result<i32,i8> x){return Ok(x?);}"),
    ("E0400", "Result<i32,u8> f(Option<i32> x){return Ok(x?);}"),
    ("E0400", "Result<i32,u8> f(Result<i32,u8> x) #requires(x? > 0){return x;}"),
    ("E0400", "type Bad=Result<i32>;"),
    ("E0400", "type Bad=Option<i32,i32>;"),
    ("E0400", "type Bad=Result<i32,void>;"),
    ("E0500", "type Bad=Result<i32,slice<i32>>;"),
    ("E0400", body("Option<i32> x=None; match(x){Some(a)=>{} Some(b)=>{}}")),
    ("E0400", body("Option<i32> x=None; match(x){Some(a)=>{} None(b)=>{}}")),
    ("E0400", body("Option<i32> x=None; match(x){Some=>{} None=>{}}")),
    ("E0400", body("Option<i32> x=None; match(x){Err(e)=>{} Ok(y)=>{}}")),
    ("E0400", body("match(1){Some(a)=>{} None=>{}}")),
    ("E0301", body("Option<i32> x=None; match(x){Some(a)=>{} None=>{auto n=a;}}")),
    ("E0302", body("Option<i32> x=None; match(x){Some(x)=>{} None=>{}}")),
    ("E0400", "i32 f(Option<i32> x){match(x){Some(n)=>{return n;} None=>{}}}"),
]


def http_example(directory):
    # This is a local, unmarked fixture. Keep the original implementation,
    # contracts and loop invariants, dropping only unsupported proof requests.
    for src, name in (("std/mem", "mem"), ("std/http", "http"), ("examples/http", "app")):
        text = (ROOT / (src + ".c100")).read_text()
        text = text.replace("module std.", "module ").replace("import std.", "import ")
        text = re.sub(r"(?m)^\s*#decreases\(.*\)$", "", text.replace("#terminates", ""))
        (directory / (name + ".c100")).write_text(text)
    compare(directory / "app.c100", 0)


with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
    path = Path(tmp) / "tags.c100"
    path.write_bytes((ROOT / "examples/seed_tags.c100").read_bytes())
    compare(path, 0)
    # Match arms have their own control flow. A loop proof may not
    # silently assume changes made in one arm hold in both.
    path.write_text("""module demo;
        void scan(Option<u32> choice, u32 n){
            while(n>0) #decreases(n) {
                match(choice){Some(x)=>{n=n-1;} None=>{}}
            }
        }""")
    check(path, "E0700", STAGES[1:])
    for program in PROGRAMS:
        path.write_text("module tags;" + program)
        compare(path)
    # Propagation must check the enclosing postcondition on failure as well.
    path.write_text("""module tags;
        Option<i32> none(){return None;}
        Option<i32> test(i32 n) #ensures(n>0){return Some(none()?);}
        i32 main(){auto ignored=test(0);return 0;}
    """)
    compare(path, 101, b"T0005")
    for code, program in ERRORS:
        path.write_text("module tags;" + program)
        check(path, code)
    for body_text in ("#terminates Option<i32> f(){return Some(1);}",
                      "#terminates i32 f(){Option<i32> x=None;return 0;}",
                      "#terminates i32 f(Option<i32> x){return 0;}",
                      "#terminates i32 f(){Option<i32> x=None;"
                      "match(x){Some(n)=>{return n;} None=>{return 0;}}}"):
        path.write_text("module tags;" + body_text)
        check(path)
    path.write_text("module tags;#terminates Option<i32> f(){return Some(Some(1)?);}")
    check(path)
    path.write_text("""module tags;
        #terminates Option<i32> present() #ensures(true) {return Some(Some(42)?);}
        #terminates Option<i32> absent() #ensures(true) {return Some(None?);}
        #terminates Result<i32,i32> failed() #ensures(true) {return Ok(Err(42)?);}
        #terminates Result<i32,i32> carry(Result<i32,i32> r,bool gate)
            #requires(gate) #ensures(gate) {return Ok(r?);}
        i32 main(){
            match(present()){Some(x)=>{#check(x==42);} None=>{return 1;}}
            match(absent()){Some(x)=>{return 2;} None=>{}}
            match(carry(Ok(42),true)){Ok(x)=>{#check(x==42);} Err(e)=>{return 3;}}
            match(carry(failed(),true)){Ok(x)=>{return 4;} Err(e)=>{return e;}}
        }
    """)
    compare(path)
    # A constructor's tag alone cannot prove the payload is safe. Every
    # possible implicit return must satisfy every postcondition.
    for decl in (
        "Option<i32> f(){return Some(Some(1/0)?);}",
        "Result<i32,i32> f(){return Ok(Err(1/0)?);}",
        "Option<i32> f() #ensures(false){return Some(None?);}",
        "Option<i32> f(Option<i32> r,bool a,bool b) #requires(a) "
        "#ensures(a) #ensures(b){return Some(r?);}",
    ):
        path.write_text("module tags;#terminates " + decl)
        check(path, "E0700")
    # Depth must include already interned aliases. A repeated child DAG
    # must neither double storage nor force exponential typedef emission.
    aliases = "module tags;type X0=i32;"
    for i in range(48):
        aliases += f"type X{i+1}=Result<X{i},X{i}>;"
    path.write_text(aliases + "X48 echo(X48 x){return x;}")
    check(path, stages=STAGES[1:])
    path.write_text(aliases + "type TooDeep=Option<X48>;")
    check(path, "E0200", STAGES[1:])
    # Each nested callback consumes one layout level in addition to
    # the enclosing tag. Inline spelling must preserve the same bound.
    slot = "i32"
    for depth in range(1, 18):
        slot = f"Option<fn({slot})->i32>"
        if depth >= 16:
            path.write_text(f"module tags;type Nested={slot};")
            check(path, "E0200" if depth > 16 else None, STAGES[1:])
    # A successful comparison must not revisit 2**29 shared leaves.
    aliases = ("module graph;type A=fn(i32)->i32;type B=fn(i32)->i32;"
               "type X0=Option<A>;type Y0=Option<B>;")
    for i in range(29):
        for name in ("X", "Y"):
            aliases += f"type {name}{i+1}=Result<{name}{i},{name}{i}>;"
    path.write_text(aliases + "X29 convert(Y29 x){return x;}")
    check(path)
    # Equivalent signatures share the original pointer and loan.
    path.write_text("module test;type A=fn()->i32;type B=fn()->i32;"
                    "void bind(Option<A> x){Option<B>* p=&x;}")
    check(path)
    pointers = path.read_text() + """
        type X=Option<A>;
        type Y=Option<B>;
        i32 answer(){return 42;}
        void set(mut Y* p){*p=Some(answer);}
        i32 read(Y* p){match(*p){Some(f)=>{return f();}None=>{return 0;}}}
        i32 take(own Y* p){auto n=read(p);free(p);return n;}
    """
    path.write_text(pointers + """
        i32 main(){
            own X* p=alloc(None);
            mut Y* q=&mut *p;
            set(q);
            match(*p){Some(f)=>{#check(f()==42);}None=>{free(p);return -1;}}
            *p=None;
            #check(read(p)==0);
            set(&mut *p);
            return take(move p);
        }
    """)
    compare(path)
    # Both wrapper names must refer to one C union type. An aliasing
    # write through Y is observed through X and conversely.
    unit = path.with_suffix(".c")
    unit.write_bytes(run(STAGES[-1], "emit-c", path)[0])
    assert re.search(rb"typedef y\d+ y\d+\s*;", unit.read_bytes())
    app = path.with_suffix(".out")
    run(os.environ.get("CC", "cc"), "-std=c99", "-O2", "-pedantic-errors",
        "-fstrict-aliasing", "-Werror=incompatible-pointer-types",
        "-include", "compiler/seed_rt.h", unit, "-o", app)
    run(app, status=42)
    for code, body in (
        ("E0400", "void bad(X x){mut Y* p=&x;}"),
        ("E0400", "void bad(X x){Y* p=&mut x;}"),
        ("E0500", "void bad(X x){Y* p=&x;set(&mut x);auto n=read(p);}"),
        ("E0500", "void bad(own X* x){auto n=take(x);}"),
        ("E0500", "void bad(own X* x){own Y* y=x;free(y);}"),
        ("E0400", "void bad(X x){Option<Pure>* p=&x;}type Pure=fn()->i32 #pure;"),
        ("E0400", "void bad(Option<G> x){Option<H>* p=&x;}"
                  "type G=fn(i32 n)->i32 #requires(n>0);type H=fn(i32 m)->i32 #requires(m>1);"),
    ):
        path.write_text(pointers + body + "i32 main(){return 0;}")
        check(path, code)
    http_example(path.parent)

print("Seed tagged data, match scopes, early returns, nested layouts and HTTP fixture passed")
