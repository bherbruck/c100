"""Cross-check local theorem safety, diagnostics and absence from generated code."""
import itertools
import json
from pathlib import Path
import subprocess
import tempfile

from test_intervals import ENDPOINTS, GUARD, SIGNED_WRITES

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
COUNT = ROOT / "examples/count.c100"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=60)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def check(path, code=None, stages=STAGES):
    results = set()
    for cc in stages:
        report = json.loads(run(cc, "check", path, "--json", status=int(bool(code))).stdout)
        assert report["ok"] == (not code), report
        if code:
            d = report["diagnostics"][0]
            assert d["code"] == code, (cc, path.read_text(), d)
            assert 0 <= d["start"] < d["end"] <= len(path.read_bytes()), d
            results.add((report["revision"], d["file"], d["start"], d["end"]))
        else:
            results.add(report["revision"])
    assert len(results) == 1, (path.read_text(), results)


def compare(path, out, status=0, trap=None):
    check(path)
    vm = run(STAGES[0], "run", path, status=status)
    if trap:
        assert trap in vm.stderr, vm
    units = {run(cc, "emit-c", path).stdout for cc in STAGES[1:]}
    assert len(units) == 1, path.read_text()
    for compiler, level in zip(STAGES[2:], ("0", "2")):
        run(compiler, "build", path, "--opt", level, "-o", out)
        p = run(out, status=status)
        assert (p.stdout, p.stderr) == (vm.stdout, vm.stderr), (p, vm)
    return units.pop()


ORDERS = """
module orders;
#terminates void bounded(u32 lo, u32 hi, u32 mid) #requires(lo <= mid && mid < hi) {
    #prove(lo < hi && lo + 1 <= hi);
    #prove(hi - lo <= hi);
    #prove(hi - 1 < hi);
}
void widths(u8 tiny, u16 small, u32 word, u64 wide) {
    #prove(0 <= tiny && tiny <= 255);
    #prove(0 <= small && small <= 65535);
    #prove(0 <= word && word <= 4294967295);
    #prove(0 <= wide && wide <= 18446744073709551615);
}
void at(slice<u8> bytes, usize i) {
    if (i >= bytes.len) { return; }
    #prove(i + 1 <= bytes.len);
}
void step(usize n) {
    usize i = 0;
    #prove(i == 0);
    while (i < n) #invariant(i <= n) #decreases(n - i) {
        #prove(i < n);
        i = i + 1;
        #prove(i <= n);
    }
    #prove(i == n);
}
u32 checked(u32 x, u32 y) {
    #check(x < y);
    #prove(y > x && !(x == y));
    u32 prior = x;
    x = x + 1;
    #prove(prior < x && x <= y);
    return x;
}
i32 main() {
    #prove(true || 1 / 0 == 0);
    #prove(!(false && 1 / 0 == 0));
    bounded(0, 1, 0);
    bounded(1, 4294967295, 4294967294);
    widths(255, 65535, 4294967295, 18446744073709551615);
    u8[2] raw = [41,42];
    at(view(raw,0,2),1);
    at(view(raw,0,0),0);
    step(0);
    step(17);
    return cast<i32>(checked(41,42));
}
"""


FLAGS = """
module flags;
const bool ENABLED = true;
#terminates bool identity(bool b) #ensures(result == b) {
    #prove(b || !b);
    #prove(!(b && !b));
    return b;
}
#terminates void off(bool b) #requires(!b) {
    #prove(!b);
    #prove(b == false);
}
void branch(bool b, bool c) {
    if (b) {
        #prove(b && b == true);
        #prove(b || 1 / 0 == 0);
        bool saved = b;
        b = false;
        #prove(saved && !b);
    } else {
        #prove(!b && b == false);
        #prove(!b || 1 / 0 == 0);
        b = !b;
        #prove(b);
    }
    if (!b) { #prove(!b); } else { #prove(b); }
    if (b == c && c) { #prove(b); }
    if (b != c) { #prove(b != c); }
    if (b || c) { return; }
    #prove(!b && !c);
}
void flip(bool b) {
    bool inverse = !b;
    b = !b;
    #prove(inverse == b);
}
void guard(bool b, bool c) {
    #check(b == c);
    #prove(b == c);
    if (!b || !c) { return; }
    #prove(b && c);
}
void loop(bool b, u32 n) {
    if (!b) { return; }
    while (n > 0) #invariant(b) #decreases(n) {
        #prove(b);
        b = false;
        #prove(!b);
        b = true;
        n = n - 1;
    }
    #prove(b);
}
i32 main() {
    #prove(ENABLED);
    #check(identity(true) && !identity(false));
    flip(false);
    flip(true);
    off(false);
    guard(false, false);
    guard(true, true);
    branch(true, true);
    branch(true, false);
    branch(false, true);
    branch(false, false);
    loop(false, 4);
    loop(true, 0);
    loop(true, 4);
    return 0;
}
"""


def truth_tables(path):
    # Stage zero can report unknown for complemented identities. Check
    # all eight possible input triples independently of either prover.
    for ab, bc in itertools.product(("==", "!="), repeat=2):
        guard = f"a{ab}b && b{bc}c"
        states = [(a, b, c) for a, b, c in itertools.product((False, True), repeat=3)
                  if (a == b) == (ab == "==") and (b == c) == (bc == "==")]
        assert len(states) == 2
        for change, update in (
            ("", lambda a, b, c: (a, c)),
            ("a=!a;", lambda a, b, c: (not a, c)),
            ("c=!b;", lambda a, b, c: (a, not b)),
            ("bool old=a;a=!a;c=old;", lambda a, b, c: (not a, a)),
        ):
            for expr, evaluate in (
                ("a==c", lambda a, c: a == c),
                ("!a==c", lambda a, c: (not a) == c),
                ("a!=!c", lambda a, c: a != (not c)),
                ("!a!=!c", lambda a, c: (not a) != (not c)),
                ("a", lambda a, c: a),
            ):
                outcomes = {evaluate(*update(*state)) for state in states}
                code = None if outcomes == {True} else "E0701" if outcomes == {False} else "E0700"
                path.write_text("module table;void f(bool a,bool b,bool c){"
                                f"if({guard}){{{change}#prove({expr});}}}}")
                check(path, code, STAGES[1:])


with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed assert ") as tmp:
    path, exe = Path(tmp) / "case.c100", Path(tmp) / "app"
    assert len({run(cc, "tokens", COUNT).stdout for cc in STAGES}) == 1
    compare(COUNT, exe)
    path.write_text(FLAGS)
    compare(path, exe)
    path.write_text(FLAGS.replace("guard(true, true);", "guard(true, false);"))
    compare(path, exe, 101, b"T0003")
    path.write_text(FLAGS.replace("off(false);", "off(true);"))
    compare(path, exe, 101, b"T0004")
    truth_tables(path)
    path.write_text(ORDERS)
    compare(path, exe, 42)
    # A successful scalar callback cannot change an unrelated local.
    # Neither its result nor success follows from a zero effect mask.
    flow = ("module flow;type Op=fn_ref(i32)->i32 #effects();"
            "i32 apply(Op f){i32 x=0;auto v=f(0);#prove(x==0);return v;}")
    path.write_text(flow)
    check(path)
    path.write_text(flow.replace("x==0","v==0"))
    check(path, "E0700")
    path.write_text(flow.replace("x==0","x==1"))
    check(path, "E0701")
    # A theorem can rely on reaching a guard's success continuation.
    # The emitted program must still trap on the other input.
    path.write_text(ORDERS.replace("checked(41,42)", "checked(42,42)"))
    compare(path, exe, 101, b"T0003")
    path.write_text(ORDERS.replace("bounded(0, 1, 0)", "bounded(0, 1, 1)"))
    compare(path, exe, 101, b"T0004")
    # A mandatory local claim does not erase a later overflow check.
    path.write_text("module guard;u8 f(u8 x){#prove(x<=255);return x+1;}"
                    "i32 main(){return cast<i32>(f(255));}")
    compare(path, exe, 101, b"T0001")

    # The assertion must leave no branch, comparison, temporary or trap.
    proof = "#prove(n+1<=m);"
    src = ("module erase;i32 main(){return 0;}"
           "u32 f(u32 n,u32 m){if(n<m){" + proof + "}return n;}")
    path.write_text(src)
    unit = compare(path, exe)
    path.write_text(src.replace(proof, " " * len(proof)))
    assert compare(path, exe) == unit

    # Check the first diagnostic. In a marked function stage zero also
    # reports the failing theorem after the function-wide failure.
    for old, new in (("i == n", "i < n"), ("i = i + 1", "i = i"),
                     ("i = i + 1", "break"), ("i = i + 1", "continue")):
        assert old in COUNT.read_text()
        path.write_text(COUNT.read_text().replace(old, new))
        check(path, "E0700")

    for code, body in (
        ("E0701", "#prove(false);"),
        ("E0701", "#prove(x<x);"),
        ("E0701", "#prove(x<0);"),
        ("E0701", "#prove(x>4294967295);"),
        ("E0701", "#prove(false&&1/0==0);"),
        ("E0701", "#prove(1/0==0);"),
        ("E0701", "#check(x<y);x=y;#prove(x<y);"),
        ("E0701", "if(x<y){u32 copy=x;x=y;#prove(copy==x);}"),
        ("E0701", "if(x<y){y=x;#prove(x<y);}"),
        ("E0700", "#prove(x+1>x);"),
        ("E0700", "#prove(x>0);"),
        ("E0700", "#prove(c);"),
        ("E0700", "#prove(x>y||x<y);"),
        ("E0700", "#prove(x<=y||x>y);#prove(x<=y);"),
        ("E0700", "if(x<y){if(c){x=y;}#prove(x<y);}"),
        ("E0700", "if(x<y){match(a){Some(n)=>{x=n;}None=>{return;}}#prove(x<y);}"),
        ("E0701", "#prove(true);while(x>0)#decreases(x){x=x;}"),
        ("E0400", "#prove(x);"),
        ("E0400", "#prove(f(0));"),
        ("E0400", "#prove(cast<u8>(x)==0);"),
        ("E0400", "#prove(result==x);"),
        ("E0100", "#prove(x==x)"),
        ("E0100", "#prove(x==x;"),
        ("E0100", "#prove(x==);"),
    ):
        path.write_text("module bad;void f(u32 x,u32 y,bool c,Option<u32> a){" + body + "}")
        check(path, code)

    for code, decl in (
        ("E0400", "void f(slice<u8> b,usize i){#prove(b[i]==1);}"),
        ("E0401", "void f(u8 x){#prove(x<256);}"),
        ("E0700", "void f(slice<u8> a,slice<u8> b,usize i){if(i<a.len){#prove(i<b.len);}}"),
        ("E0700", "void f(usize n){usize i=0;while(i<n)#invariant(i<=n)#decreases(n-i)"
                  "{break;}#prove(i==n);}"),
        ("E0701", "void f(usize n){usize i=0;while(i<n)#invariant(i<=n)#decreases(n-i)"
                  "{#prove(i==n);i=i+1;}}"),
        ("E0700", "#terminates void f(){#prove(true);#check(false);}"),
        ("E0700", "#terminates void f(){#prove(false);}"),
        ("E0700", "#terminates u8 f(u8 x){#prove(x<=255);return x+1;}"),
    ):
        path.write_text("module bad;" + decl)
        check(path, code)

    # Invalidate Boolean snapshots at writes, joins and each loop head.
    for code, body in (
        ("E0701", "if(b){#prove(!b);}"),
        ("E0701", "if(b){#prove(b!=true);}"),
        ("E0701", "if(b==c){#prove(b!=c);}"),
        ("E0701", "if(b!=c){#prove(b==c);}"),
        ("E0701", "#prove(b&&!b);"),
        ("E0701", "#check(b);b=!b;#prove(b);"),
        ("E0701", "if(!b){bool old=b;b=true;#prove(old);}"),
        ("E0701", "if(b){bool copy=b;b=false;#prove(copy==b);}"),
        ("E0701", "if(b){if(c){b=false;}else{return;}#prove(b);}"),
        ("E0700", "if(b){if(c){b=false;}#prove(b);}"),
        ("E0700", "if(!b){if(c){b=true;}#prove(!b);}"),
        ("E0700", "if(b==c){c=d;#prove(b==c);}"),
        ("E0700", "if(b){b=!c;c=false;#prove(b);}"),
        ("E0700", "if(b||c){#prove(b);}"),
        ("E0700", "if(b==c&&c==d&&d==b){#prove(b);}"),
        ("E0700", "if(b&&c){#prove(b);}#prove(c);"),
        ("E0700", "#prove(b||!b);#prove(!b);"),
        ("E0700", "if(b){#prove(!b||c);}"),
        ("E0700", "if(b){#prove(b&&c);}"),
        ("E0700", "if(b){match(v){Some(x)=>{b=x;}None=>{return;}}#prove(b);}"),
        ("E0700", "if(b){while(n>0)#decreases(n){#prove(b);b=false;n=n-1;}}"),
        ("E0700", "if(b){while(n>0)#decreases(n){b=false;n=n-1;continue;}#prove(b);}"),
        ("E0700", "if(b){while(n>0)#invariant(b)#decreases(n){b=false;break;}#prove(b);}"),
        ("E0700", "if(b){while(n>0)#decreases(n){u32 k=n;while(k>0)#decreases(k)"
                  "{b=false;k=k-1;}n=n-1;}#prove(b);}"),
        ("E0700", "if(b){while(n>0)#decreases(n){n=n-1;match(v){Some(x)=>{b=false;}"
                  "None=>{continue;}}}#prove(b);}"),
    ):
        path.write_text("module bad;void f(bool b,bool c,bool d,u32 n,Option<bool> v){" + body + "}")
        check(path, code)

    # The converse of the skipped divisions in FLAGS must fail. Stage
    # zero reports the unresolved theorem. The seed identifies the
    # refuted divisor check on the reachable right-hand path.
    for body in ("if(b){#prove(!b||1/0==0);}", "if(!b){#prove(!b&&1/0==0);}"):
        path.write_text("module rhs;void f(bool b){" + body + "}")
        check(path, "E0700", STAGES[:1])
        check(path, "E0701", STAGES[1:])

    path.write_text(ENDPOINTS)
    check(path)
    path.write_text(GUARD)
    compare(path, exe, 101, b"T0003")
    for body in (
        "if(x>0){#prove(x>0);#prove(0<=x);#prove(x!=0);}",
        "if(x!=-128){#prove(-128<x);}",
        "if(false){#prove(false);} if(true){}else{#prove(false);}",
    ):
        path.write_text("module signs;void f(i8 x){" + body + "}")
        check(path)

    for code, body in (
        ("E0700", "if(x==0){return;}#prove(x>0);"),
        ("E0700", "if(x!=126){#prove(x<126);}"),
        ("E0700", "if(x!=-127){#prove(x>-127);}"),
        ("E0700", "if(x>0){}#prove(x>0);"),
        ("E0700", "if(x>0){#prove(y>0);}"),
        ("E0701", "if(false){#prove(false);}#prove(false);"),
        ("E0701", "if(true){}else{#prove(false);}#prove(false);"),
        ("E0701", "if(x>0){if(false){#prove(false);}#prove(false);}"),
        ("E0400", "if(false){#prove(1);}"),
    ):
        path.write_text("module signs;void f(i8 x,i8 y){" + body + "}")
        check(path, code)

    # Widening a bound is safe on the same snapshot, including at
    # both i64 endpoints. A direct zero initializer is an exact value.
    path.write_text("module limit;void f(i32 x){if(x>1){#prove(x>0);}}i32 main(){return 0;}")
    check(path)
    path.write_text("""module signs;
        void edges(i64 x) {
            if(x> -9223372036854775808){#prove(x>=-9223372036854775807);}
            if(x<9223372036854775807){#prove(x<=9223372036854775806);}
            if(0>x){#prove(x<1);}
        }
        void locals(i8 x,bool b,u32 n) {
            i8 a=0;
            #prove(a==0);
            a=-128;
            #prove(a< -127);
            a=127;
            #prove(a>126);
            if(x< -10 && x>= -11){#prove(x==-11);}
            if(x>1){
                if(b){x=0;return;}
                #prove(x>=2);
                i8 old=x;
                while(n>0)#decreases(n){x=0;#prove(x==0);n=n-1;}
                #prove(old>0);
            }
        }
    """)
    check(path)
    path.write_text(SIGNED_WRITES)
    compare(path, exe, 42)
    path.write_text("module signs;void f(i8 x){if(x>0){x=0;#prove(x>0);}}")
    check(path, "E0701")
    for code, body in (
        ("E0701", "x=-128;#prove(x>0);"),
        ("E0701", "i8 old=x;x=0;#prove(old==x);"),
        ("E0701", "if(b){x=0;}else{return;}#prove(x>0);"),
        ("E0700", "if(b){x=0;}#prove(x>0);"),
        ("E0700", "x=y;#prove(x>0);"),
        ("E0700", "match(v){Some(k)=>{x=k;}None=>{return;}}#prove(x>0);"),
        ("E0700", "while(n>0)#decreases(n){#prove(x>0);x=0;n=n-1;}"),
        ("E0701", "while(n>0)#decreases(n){x=0;#prove(x>0);n=n-1;}"),
        ("E0700", "while(n>0)#decreases(n){x=0;break;}#prove(x>0);"),
        ("E0700", "while(n>0)#decreases(n){x=0;n=n-1;continue;}#prove(x>0);"),
        ("E0700", "while(n>0)#decreases(n){u32 m=n;while(m>0)#decreases(m){"
                  "x=0;m=m-1;}n=n-1;}#prove(x>0);"),
    ):
        path.write_text("module signs;void f(i8 x,i8 y,bool b,u32 n,Option<i8> v){"
                        "if(x>1){" + body + "}}")
        check(path, code)
    # Mutable aliases remain outside the forward proof profile.
    path.write_text("module signs;void f(i8 x){if(x>1){auto p=&mut x;" + "*p=0;#prove(x>0);}}")
    for cc in STAGES:
        run(cc, "check", path, status=1)

    # A zero-argument total helper's literal is the value at the call.
    leaf = "#pure #terminates i32 leaf(){return 42;}"
    body = "i32 main(){auto x=leaf();#prove(x==42);return x;}"
    for program in (leaf+body, body+leaf):
        path.write_text("module exact;" + program)
        compare(path, exe, 42)
    path.write_text("module exact;" + leaf.replace("42", "41") + body)
    check(path, "E0701")
    for program in (leaf+body.replace("#prove", "x=0;#prove"),
                    leaf.replace("return 42;", "return 43;")+body,
                    leaf.replace("(){", "() #requires(false) {")+body):
        path.write_text("module exact;" + program)
        for cc in STAGES:
            run(cc, "check", path, status=1)

    # An inconclusive proof in an unused function must fail closed.
    path.write_text("module limit;void f(i32 x){if(x>1){#prove(x>2);}}i32 main(){return 0;}")
    check(path, "E0700")
    exe.write_bytes(b"previous")
    for cc in STAGES[1:]:
        run(cc, "emit-c", path, status=1)
        run(cc, "build", path, "-o", exe, status=1)
        assert exe.read_bytes() == b"previous"

print("Seed local theorem checks, Boolean snapshots, unsigned bounds, guards and spans passed")
