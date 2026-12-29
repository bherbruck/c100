"""Cross-check loop-free termination obligations and fail-closed profile limits."""
import json
from pathlib import Path
import subprocess
import tempfile

from test_intervals import SAFE, MIXED, WITNESSES
from test_position import PROBE

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=30)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def check(path, code=None, stages=STAGES):
    results = set()
    for cc in stages:
        p = run(cc, "check", path, "--json", status=int(bool(code)))
        data = json.loads(p.stdout)
        assert data["ok"] == (not code), data
        if code:
            d = data["diagnostics"][0]
            assert d["code"] == code, (cc, path.read_text(), d)
            results.add((data["revision"], d["file"], d["start"], d["end"]))
        else:
            results.add(data["revision"])
    assert len(results) == 1, (path.read_text(), results)


def compare(path, out, status=0, trap=None):
    check(path)
    vm = run(STAGES[0], "run", path, status=status)
    if trap:
        assert trap in vm.stderr, vm
    units = {run(cc, "emit-c", path).stdout for cc in STAGES[1:]}
    assert len(units) == 1, path
    for cc, opt in zip(STAGES[2:], ("0", "2")):
        run(cc, "build", path, "--opt", opt, "-o", out)
        native = run(out, status=status)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (native, vm)


with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed termination ") as tmp:
    work = Path(tmp)
    path, out = work / "main.c100", work / "app"

    def source(decl, body="return 0;"):
        path.write_text("module app;\n" + decl + "\ni32 main(){" + body + "}\n")

    # The std.position adapter starts its text immediately after a header.
    # Its checked end includes a byte count which can be zero.
    path.write_text(PROBE)
    check(path)
    window = """#pure #terminates i32 window(slice<u8> packet,slice<u8> other){
        if(packet.len<7){return 2;}
        usize start=7;
        usize end=cast<usize>(packet[0])+start;
        if(end>packet.len){return 3;}
        auto text=view(packet,start,end);
        return 0;
    }"""
    source(window)
    check(path)
    source(window.replace("cast<usize>(packet[0])+start", "7"))
    check(path)
    # Neither the literal floor nor the upper guard suffices on its own.
    # Every input read and the addition itself must still be proved safe.
    for old, new in (
        ("cast<usize>(packet[0])+start", "6"),
        ("+start", "+6"),
        ("+start", "*start"),
        ("cast<usize>(packet[0])", "packet.len"),
        ("packet[0]", "packet[7]"),
        ("end>packet.len", "end>other.len"),
        ("if(end>", "if(packet[1]==0){end=6;} if(end>"),
        ("if(end>", "start=8; if(end>"),
    ):
        source(window.replace(old, new))
        check(path, "E0700")

    # Exercise the real declarations independently of std import support.
    for name in ("math", "core", "slice"):
        raw = (ROOT / "std" / (name + ".c100")).read_text()
        copy = raw.replace("module std." + name + ";", "module sample_" + name + ";", 1)
        (work / ("sample_" + name + ".c100")).write_text(copy)
    path.write_text("""
module app;
import sample_core;
import sample_math;
import sample_slice;
i32 main(){
    const u8[3] bytes=[10,20,30];
    #check(sample_slice.is_empty(view(bytes,0,0)));
    #check(!sample_slice.is_empty(view(bytes,1,2)));
    #check(sample_core.select_u32(false,0,42)==42);
    #check(sample_math.clamp(-1,42,99)==42);
    #check(sample_math.midpoint(0,4294967295)==2147483647);
    return cast<i32>(sample_math.midpoint(40,44));
}
""")
    compare(path, out, 42)
    source("""
#terminates void root(){first();second();first();}
#terminates void first(){second();}
#terminates void second() #ensures(true){}
#terminates u32 caller(u32 x){if(x>0){return sub(x);}return 0;}
#terminates u32 sub(u32 x) #requires(x>0){return x-1;}
#terminates u32 delta(u32 a,u32 b) {
    if(a>b){if(a==0){return 0;}else{return a;}}
    #check(a<=b);
    return b-a;
}
""", "root();return cast<i32>(caller(delta(1,44)));")
    compare(path, out, 42)
    inc = ("#pure #terminates i32 inc(i32 x) #requires(x<2147483647) "
           "#ensures(result==x+1){return x+1;}")
    source(inc, "return inc(41);")
    compare(path, out, 42)
    source(inc, "return inc(2147483647);")
    compare(path, out, 101, b"T0004")

    # The false edge of p == 0 and the true edge of p != 0 both
    # establish positivity for an unchanged unsigned read.
    defs, calls = [], []
    for ty in ("u8","u16","u32","u64","usize"):
        defs.append(f"#pure #terminates {ty} div_{ty}({ty} n,{ty} p){{"
                    "if(p==0 || n==0){return 0;} return n/p;}")
        defs.append(f"#pure #terminates {ty} rem_{ty}({ty} n,{ty} p){{"
                    "if(0!=p && n!=0){return n%p;} return 0;}")
        calls.append(f"#check(div_{ty}(9,0)==0 && div_{ty}(9,4)==2);")
        calls.append(f"#check(rem_{ty}(9,0)==0 && rem_{ty}(9,4)==1);")
    source("".join(defs),"".join(calls)+"return 42;")
    compare(path,out,42)

    midpoint = ("#terminates u32 m(u32 a,u32 b) #requires(a<=b) "
                "#ensures(a<=result && result<=b)")
    for decl in (
        # Neither a possible assignment nor a disjunction supplies
        # a nonzero divisor. Signed MIN/-1 is a separate obligation.
        "#terminates u32 f(u32 n,u32 p){if(p==0){return 0;}p=0;return n/p;}",
        "#terminates u32 f(u32 n,u32 p){if(p==0){return 1;}if(n>0){p=0;}return n%p;}",
        "#terminates u32 f(u32 n,u32 p){if(n==0){return 0;}return n/p;}",
        "#terminates u32 f(u32 n,u32 p){if(p!=0 || n!=0){return n%p;}return 0;}",
        "#terminates u32 f(u32 n,u32 p){if(p==0 && n==0){return 0;}return n/p;}",
        "#terminates u32 f(u32 n,u32 p){if(p==1){return 0;}return n/p;}",
        "#terminates i64 f(i64 n,i64 p){if(p==0){return 0;}return n/p;}",
        # Facts from nested arms do not survive a join unless warranted.
        "#terminates void f(bool b){if(b){#check(b);}#check(b);}",
        "#terminates u32 f(u32 a,u32 b){if(a<=b){if(a==0){return 0;}}return b-a;}",
        "#terminates u32 f(u32 a,u32 b){if(a<=b){if(a==0){return 0;}else{return a;}}return b-a;}",
        "#terminates void f(bool b) #ensures(b){if(b){return;}}",
        "#terminates void f() #ensures(false){}",
        "#terminates bool f(bool b) #ensures(result==b){if(b){return false;}return true;}",
        "#terminates void f(){#check(false);}",
        # A false or trapping precondition is not a proof.
        "#terminates void f() #requires(false){}",
        "#terminates void f(i32 x) #requires(x==0) #requires(x==1){}",
        "#terminates void f(u32 a) #requires(a+1>a){}",
        "#terminates void f() #requires(1/0==0){}",
        "#terminates i32 f(i32 x) #requires(x>=0){return f(x);}",
        "#terminates i32 f(i32 x) #requires(x>=0){return g(x);}"
        "#terminates i32 g(i32 y) #requires(y>=0){return f(y);}",
        "#terminates void f(){if(false){f();}}",
        "#terminates void f(){while(true){}}",
        "#terminates i32 f(i32 x){return x;}#terminates i32 g(){auto ptr=f;return ptr(1);}",
        "#terminates i32 f(i32 x) #requires(x>0){return x;}#terminates i32 g(){return f(0);}",
        "#terminates i32 f(i32 x) #requires(x>0){return x;}#terminates i32 g(i32 a){return f(a);}",
        # Expressions at every executable position are safety obligations.
        "#terminates void f(){auto x=1/0;}",
        "#terminates void f(){if(1/0==1){return;}}",
        "#terminates i32 f(i32 x){return -x;}",
        "#terminates i32 f(i32 x){return x/-1;}",
        "#terminates i32 f(i32 x){return x+1;}",
        "#terminates i32 f(i32 x){return x;}#terminates i32 g(){return f(1/0);}",
        inc.replace("<214", "<=214"),
        inc.replace("return x+1;", "if(x==0){return x;}return x+1;"),
        midpoint + "{return b+(b-a)/2;}",
        midpoint + "{return a+(b-a)/0;}",
        midpoint.replace("a<=b", "b<=a") + "{return a+(b-a)/2;}",
        midpoint + "{return a+(b-a)/2;}#terminates u32 f(u32 x,u32 y) #requires(x<=y){return m(y,x);}",
    ):
        source(decl)
        check(path, "E0700")
    source("#terminates #terminates void f(){}")
    check(path, "E0100")
    source("#terminates i32 f(){return 1;}i32 g(){return 2;}void h(){auto x=f;x=g;}")
    check(path, "E0400")

    source("#terminates async i32 f(){return 1;}")
    check(path, "E0400")
    source("async i32 hidden(){return 0;}#terminates i32 f(){return hidden();}")
    check(path, "E0400")
    source("#terminates i32 f(i32 x){auto g=fn[x]()->i32{return x;};return g();}")
    check(path, "E0700")

    # Only direct calls in the reachable proof graph count. The explicitly
    # instantiated, imported and forward-referenced leaves keep ordinary
    # function types. A private proof never changes callback compatibility.
    (work / "helpers.c100").write_text("""module helpers;
pub #pure u32 sub(u32 n) #requires(n>0){return n-1;}
pub i32 id<T>(T x){return 42;}
""")
    source("""import helpers;
#terminates i32 answer(){return first();}
i32 first(){return second();}
i32 second(){return cast<i32>(leaf());}
i32 leaf(){return 42;}
#terminates u32 pred(u32 x) #requires(x>0){return guarded(x);}
u32 guarded(u32 x) #requires(x>0){return helpers.sub(x);}
#terminates i32 concrete(){return helpers.id::<u8>(2);}
#terminates bool twice(bool b){return flip(flip(b));}
bool flip(bool x){return !x;}
i32 unused(){return unused();}
""", "#check(twice(true) && pred(42)==41 && concrete()==42); return answer();")
    compare(path, out, 42)
    source("""#terminates i32 start(){return step();}
i32 step(){return inc(41);}
i32 inc(i32 x){return 1+x;}
i32 other(){return inc(2147483647);}
""", "return start();")
    compare(path, out, 42)
    source("""#terminates i32 start(){return step();}
i32 step(){return inc(41);}
i32 inc(i32 x){return 1+x;}
""", "return inc(2147483647);")
    compare(path, out, 101, b"T0001")
    source("""i32 inc(i32 x) #requires(x<2147483647) #ensures(result==x+1){return x+1;}
#terminates i32 call_inc(i32 x) #requires(x<2147483647){return inc(x);}
""", "return inc(2147483647);")
    compare(path, out, 101, b"T0004")
    source("""#terminates i32 value(){return next();}
i32 next(){return known();}
#terminates i32 known(){return 42;}
#terminates i32 signed_copy(i32 x){return cast<i32>(x);}
""", "#check(signed_copy(-2147483648)==-2147483648);return value();")
    compare(path, out, 42)
    source("""#terminates void walk(u32 n) {
    while(n>0) #decreases(n) {auto ok=valid(n); n=n-1;}
}
bool valid(u32 x){return x>0;}
""", "walk(31);return 42;")
    compare(path, out, 42)

    # A private proof can use facts from each direct call in a total
    # function. Ordinary entries retain both the outer contract check
    # and the helper's arithmetic trap.
    guarded = ("i32 f(i32 x){return x+1;}"
               "#terminates i32 g(i32 x)#requires(x<2147483647){return f(x);}")
    for call, status, trap in (("g(41)", 42, None), ("g(2147483647)", 101, b"T0004"),
                                ("f(2147483647)", 101, b"T0001")):
        source(guarded, f"return {call};")
        compare(path, out, status, trap)

    step = ("u8 step(u8 n){return 2+n;}"
            "#terminates u8 next(u8 y)#requires(y<=253){return step(y);}")
    for decl in (
        step,
        step.replace("return step(y);", "auto first=step(1);return step(y);"),
        step.replace("return step(y);", "auto z=y;y=254;return step(z);"),
        step.replace("return step(y);", "if(y==1){y=254;}else{return step(y);}return 0;"),
        guarded.replace("#requires(x<2147483647){", "{if(x>=2147483647){return 0;}"),
        guarded.replace("x<2147483647", "x>=0 && 2147483647>x"),
        guarded.replace("i32", "i64").replace("2147483647", "9223372036854775807"),
        guarded.replace("i32", "u64").replace("2147483647", "18446744073709551615"),
    ):
        source(decl)
        check(path)

    # Only unconditional direct calls supply a witness. A second caller
    # must not inherit the first caller's precondition.
    for decl in (
        guarded + "#terminates i32 fail(){return f(2147483647);}",
        "u8 f(u8 x){return 2+x;}#terminates u8 g(){return f(254);}",
        "u64 f(u64 x){return x+1;}#terminates u64 g(){return f(18446744073709551615);}",
    ):
        source(decl)
        check(path, "E0701")

    # Include calls through unmarked intermediate helpers, repeated
    # edges and explicit promises in cycles. Preserve failure rollback.
    for decl in (
        guarded.replace("x<2147483647", "x<=2147483647"),
        guarded.replace("f(x);", "f(x+1);"),
        guarded.replace("#requires(x<2147483647){", "{if(x<2147483647){return f(x);}"),
        guarded + "#terminates i32 other(i32 x){return f(x);}",
        step.replace("y<=253", "y<=254"),
        step.replace("y<=253", "y<=253 || y==255"),
        step.replace("return step(y);", "y=254;return step(y);"),
        step.replace("return step(y);", "if(y==1){y=254;}return step(y);"),
        step.replace("return step(y);", "auto z=y;z=254;return step(z);"),
        step.replace("return step(y);", "auto z=step(y);return step(z);"),
        step.replace("return step(y);", "auto z=step(y);return step(254);"),
        "i32 f(){return f();}#terminates i32 g(){return f();}",
        "i32 f(){return h();}i32 h(){return f();}#terminates i32 g(){return f();}",
        "i32 f(){return h();}i32 h(){return g();}#terminates i32 g(){return f();}",
        "i32 f(){return 42;}#terminates i32 g(){auto a=f;return a();}",
        "i32 f(){while(true){}return 1;}#terminates i32 g(){return f();}",
        "i32 f(){return 1/0;}i32 h(){return f();}#terminates i32 g(){return h();}",
        "i32 f(i32 x){return x+1;}#terminates i32 g(i32 x){return f(x);}",
        "i32 f(i32 x){return x+1;}#terminates i32 g(){return f(2147483647);}",
        "u8 f(u8 x){return 2+x;}#terminates u8 g(){auto a=f(1);return f(254);}",
        "u8 f(u8 x){return x+1;}#terminates u8 g(){return f(2);}#terminates u8 h(){return f(255);}",
        "i32 f(i32 x) #requires(x>=1){return x;}i32 h(){return f(0);}#terminates i32 g(){return h();}",
        "i32 f(i32 x) #ensures(false){return x;}i32 h(){return f(0);}#terminates i32 g(){return h();}",
        "i32 f(i32 x) #ensures(result==2){return x;}#terminates i32 g(){return f(1);}",
        "i32 f(i32 x){return cast<i32>(cast<f32>(x));}#terminates i32 g(){return f(2147483647);}",
        "#terminates i32 f(i32 x){return x+1;}#terminates i32 g(){return f(1);}",
        "bool f(u32 x){return x/0>0;}#terminates void g(u32 n){"
        "while(n>0) #decreases(n){auto v=f(n);n=n-1;}}",
    ):
        source(decl)
        out.write_bytes(b"old")
        for cc in STAGES:
            info = json.loads(run(cc,"check",path,"--json",status=1).stdout)
            assert info["diagnostics"][0]["code"] in ("E0700","E0701"), (decl, info)
            run(cc,"build",path,"-o",out,status=1)
            assert out.read_bytes() == b"old"

    # Both the depth and total work limits fail closed without unfolding
    # a recursive proof or exponentially expanding the source graph.
    def chain(count, fanout):
        return ("bool part0(){return true;}" + "".join(
            f"bool part{i}(){{return part{i-1}()" + (f"==part{i-1}()" if fanout else "") + ";}"
            for i in range(1,count)) + f"#terminates bool top(){{return part{count-1}();}}")

    source(chain(32,False))
    check(path)
    for spec in [(33,False),(24,True)]:
        source(chain(*spec))
        check(path, "E0700", STAGES[:1])
        check(path, "E0700", STAGES[1:])

    for fixture in (SAFE, MIXED):
        path.write_text(fixture)
        compare(path, out)
    for ty, _, body, _ in WITNESSES:
        source(f"#terminates void witness({ty} x){{{body}}}")
        check(path, "E0700")

    # Former disagreements. Keep both standalone declarations intact.
    for decl in ("#terminates void f(){while(false){}}",
                 "#terminates void f(){i32 x=0;x=1;}"):
        source(decl)
        check(path)

    # No edge enters this body. A guard bounds the read on the RHS of
    # the assignment, before the write takes effect.
    source("""
#terminates void unreachable(){while(false){#check(false);i32 x=1/0;continue;}}
#terminates i32 bump(i32 n){i32 x=n;if(x<2147483647){x=x+1;}return x;}
""", "unreachable();return bump(41);")
    compare(path, out, 42)

    # Continue checking the body for frontend errors and call cycles.
    for decl, code in (
        ("#terminates void f(){while(false){i32 x=missing;}}", "E0301"),
        ("#terminates void f(){while(false){i32 x=true;}}", "E0400"),
        ("#terminates void f(){while(false){u8 x=256;}}", "E0401"),
        ("#terminates void f(slice_mut<u8> x){while(false){"
         "auto y=view(x,0,1);x[0]=1;auto z=y[0];}}", "E0500"),
        ("#pure #terminates void f(slice_mut<u8> x){while(false){x[0]=0;}}", "E0600"),
        ("#terminates void f(){while(false){f();}}", "E0700"),
    ):
        source(decl)
        check(path, code)

    for decl in (
        # Discard only unreachable obligations. Never export body facts
        # or bypass a guard before the condition, including an invariant.
        "#terminates void f(){#check(false);while(false){}}",
        "#terminates void f(){while(false){}#check(false);}",
        "#terminates void f(){while(false)#invariant(false){}}",
        "#terminates void f(){while(false || true){}}",
        "#terminates void f(bool b){while(b){}}",
        "#terminates i32 f(i32 x){while(false){if(x>=2147483647){continue;}}return x+1;}",
        # A previous bound cannot justify a second increment, an assertion
        # after a possible write, or a call using the new value.
        "#terminates i32 f(i32 n){i32 x=n;if(x<2147483647){x=x+1;return x+1;}return 0;}",
        "#terminates void f(i32 n,bool b){i32 x=n;if(x>0){if(b){x=0;}#check(x>0);}}",
        "#terminates void g(i32 x)#requires(x>0){}"
        "#terminates void f(i32 n){i32 x=n;if(x>0){x=0;g(x);}}",
        "#terminates void f(){i32 x=0;x=1/0;}",
        "#terminates i8 f(i32 n){if(n>=0 && n<=127){n=128;return cast<i8>(n);}return 0;}",
    ):
        source(decl)
        check(path, "E0700")

    # A failed proof must leave an existing executable intact.
    out.write_bytes(b"previous")
    run(STAGES[-1], "build", path, "-o", out, status=1)
    assert out.read_bytes() == b"previous"

    # A long acyclic graph can still exhaust the runtime frame budget.
    source("#terminates i32 f0(){return 42;}\n" + "".join(
        f"#terminates i32 f{i}(){{return f{i-1}();}}\n" for i in range(1, 520)
    ), "return f519();")
    check(path, "E0700", STAGES[:1])
    check(path, "E0700", STAGES[1:])

    for decl in (
        "#terminates i32 io_mode(){return 0;}",
        "i32 io_mode(){return 0;}#terminates i32 user(){return io_mode();}",
    ):
        source(decl, "return io_mode();")
        check(path)
        for cc in STAGES:
            p = run(cc, "build", path, "--host", "bootstrap/host.c", "-o", out, status=1)
            assert b"E0700" in p.stderr, (cc, p.stderr)

print("Seed loop-free termination, arithmetic, contract proofs, call graph and rejection checks passed")
