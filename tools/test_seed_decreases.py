"""Differential tests for bounded unsigned loops in self-hosted stages."""
import json
from pathlib import Path
import subprocess
import tempfile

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


SEARCH = ROOT / "std/search.c100"
check(SEARCH)

with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed decreases ") as tmp:
    work = Path(tmp)
    path, out = work / "main.c100", work / "app"
    compare(ROOT / "examples/modules.c100", out)
    path.write_text("""
module loops;
#terminates u32 upto(u32 n) #ensures(result==n) {
    u32 i=0;
    while(i<n) #invariant(i<=n) #decreases(n-i) { i=i+1; }
    return i;
}
#terminates u64 down(u64 n) #ensures(result==0) {
    u64 i=n;
    while(i>0) #decreases(i) { i=i-1; continue; }
    return i;
}
#terminates usize find(slice<i32> src, i32 key) #ensures(result<=src.len) {
    usize pos=0;
    while(pos<src.len) #invariant(pos<=src.len) #decreases(src.len-pos) {
        if(src[pos]==key){ return pos; }
        pos=pos+1;
    }
    return pos;
}
void unmarked(u8 n){while(n>0) #decreases(n){n=n-1;}}
i32 main(){
    #check(upto(0)==0);
    #check(upto(42)==42);
    #check(down(99)==0);
    unmarked(255);
    i32[4] values=[9,18,27,36];
    #check(find(view(values,0,0),0)==0);
    #check(find(view(values,1,3),27)==1);
    #check(find(view(values,0,4),3)==4);
    return 42;
}
""")
    compare(path, out, 42)

    # Rename the real module so malformed variants cannot touch the
    # installed source. Change both names and divisor on a valid example.
    base = SEARCH.read_text().replace("module std.search;", "module probe;")
    base += "\ni32 main(){i32[3] v=[10,20,30];return cast<i32>(lower_bound(view(v,0,3),21));}\n"
    path.write_text(base.replace("mid", "pivot").replace("/ 2", "/ 3"))
    compare(path, out, 2)

    for old, new in (
        # Initialization, preservation and postconditions.
        ("usize lo = 0;", "usize lo = 1;"),
        ("lo <= hi && ", ""),
        (" && hi <= values.len", ""),
        ("result <=", "result <"),
        ("hi = mid;", "return hi + 1;"),
        ("hi = mid;", "#check(hi < values.len);hi = mid;"),
        # Every path to the header must make strict progress.
        ("#decreases(hi - lo)", ""),
        ("#decreases(hi - lo)", "#decreases(hi)"),
        ("#decreases(hi - lo)", "#decreases(lo - hi)"),
        ("lo = mid + 1;", "lo = mid;"),
        ("lo = mid + 1;", ""),
        ("lo = mid + 1;", "if(key>0){lo=mid+1;}"),
        ("lo = mid + 1;", "if(key<0){lo=mid+1;continue;}"),
        ("lo = mid + 1;", "usize old=lo;lo=mid+1;lo=old;"),
        ("lo = mid + 1;", "lo=mid+1;hi=values.len;"),
        ("hi = mid;", "hi = hi;"),
        ("hi = mid;", "hi = mid + 1;"),
        # No off-by-one indexes or unchecked integer operations.
        ("values[mid]", "values[hi]"),
        ("values[mid]", "values[mid+1]"),
        ("lo = mid + 1;", "lo=mid+1;lo=lo+1;"),
        ("lo = mid + 1;", "lo=hi+1;"),
        ("while (lo <", "while (lo <="),
        ("lo + (hi - lo)", "hi + (hi - lo)"),
        ("/ 2", "/ 0"),
        ("/ 2", "/ 1"),
    ):
        assert base.count(old) == 1, old
        path.write_text(base.replace(old, new))
        check(path, "E0700")

    # Bounds proved against one slice cannot authorize another.
    path.write_text(base.split("i32 main()")[0].replace(
        "i32 key)", "i32 key, slice<i32> other)").replace("values[mid]", "other[mid]") +
        "i32 main(){return 0;}")
    check(path, "E0700")
    for decl, code in (
        ("void f(u32 n){while(n>0)#decreases(n){n=n;}}", "E0701"),
        ("void f(i32 n){while(n>0)#decreases(n){n=n-1;}}", "E0400"),
        ("void f(bool b){while(b)#decreases(b){}}", "E0400"),
        ("void f(u32 n){while(n>0)#decreases(n)#decreases(n){n=n-1;}}", "E0100"),
        ("#terminates void f(u32 n){while(n>=0)#decreases(n){n=n-1;}}", "E0700"),
        ("#terminates void f(u32 n){while(n>0)#decreases(n){n=n-1;#check(n>0);}}", "E0700"),
    ):
        path.write_text("module loops;" + decl + "i32 main(){return 0;}")
        check(path, code)

    # Break exits without learning a false loop test or a new invariant.
    path.write_text("module loops;#terminates void f(u32 n){while(n>0)#decreases(n){break;}}")
    check(path)
    path.write_text("module loops;#terminates void f(u32 n){while(n>0)#decreases(n){break;}"
                    "#check(n==0);}")
    check(path, "E0700")

    # A subtraction guard gives an upper bound on this same-width sum.
    # Swapping operands is harmless. A changed addend needs another proof.
    for ty in ("u8", "u16", "u32", "u64", "usize"):
        for expression in ("x+y", "y+x", "x+x", "y+y"):
            path.write_text(f"""module loops;
#terminates {ty} sum({ty} x, {ty} y, {ty} cap) {{
    u8 i=1;
    while(i>0) #decreases(i) {{
        if (x>cap || y>cap-x) {{return cap;}}
        return {expression};
    }}
    return 0;
}}
""")
            check(path, None if expression in ("x+y", "y+x") else "E0700")
    # A u32 proof of 254+2 cannot justify performing that addition in u8.
    path.write_text("""module loops;
#terminates u8 bad(u32 cap) {
    u8 i=1;
    u8 a=254;
    u8 b=2;
    while (i>0) #decreases(i) {
        if (cap<254 || 2>cap-254) {return 0;}
        return a+b;
    }
    return 0;
}
""")
    check(path, "E0700")

    # Inner and outer variants are checked on their respective backedges.
    loop = ("module loops;#terminates void f(u32 n){while(n>0)#decreases(n){"
            "while(n>0)#decreases(n){n=n-1;}}}i32 main(){f(17);return 42;}")
    path.write_text(loop)
    compare(path, out, 42)
    path.write_text(loop.replace("n=n-1;", "n=n-1;continue;"))
    compare(path, out, 42)
    # No progress on the first edge, a bypass of the false condition, a
    # nonzero exit, and an outer reassignment can all prevent termination.
    for bad in (loop.replace("n=n-1;", "continue;"),
                loop.replace("n=n-1;", "break;"),
                loop.replace("decreases(n){while(n>0)", "decreases(n){while(n>1)"),
                loop.replace("n=n-1;}", "n=n-1;}n=1;")):
        path.write_text(bad)
        check(path, "E0700")
    out.write_bytes(b"previous")
    run(STAGES[2], "build", path, "-o", out, status=1)
    assert out.read_bytes() == b"previous"

print("Seed unsigned loop variants, slice bounds, invariant preservation and progress checks passed")
