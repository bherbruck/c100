"""Cross-check local theorem safety, diagnostics and absence from generated code."""
import json
from pathlib import Path
import subprocess
import tempfile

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


with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed assert ") as tmp:
    path, exe = Path(tmp) / "case.c100", Path(tmp) / "app"
    assert len({run(cc, "tokens", COUNT).stdout for cc in STAGES}) == 1
    compare(COUNT, exe)
    path.write_text(ORDERS)
    compare(path, exe, 42)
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

    # Unsupported proofs must fail closed even for unused functions.
    path.write_text("module limit;void f(bool b){if(b){#prove(b);}}i32 main(){return 0;}")
    check(path, stages=STAGES[:1])
    check(path, "E0700", STAGES[1:])
    exe.write_bytes(b"previous")
    for cc in STAGES[1:]:
        run(cc, "emit-c", path, status=1)
        run(cc, "build", path, "-o", exe, status=1)
        assert exe.read_bytes() == b"previous"

print("Seed local theorem checks, unsigned bounds, guard retention and diagnostic spans passed")
