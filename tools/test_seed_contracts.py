"""Compare seed preconditions, entry snapshots and normal exits with stage zero."""
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]
HOST = ("--host", "bootstrap/host.c")


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=20)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def differential(path, out, source, expected):
    path.write_text("module contracts;\n" + source)
    status = 101 if isinstance(expected, str) else expected
    vm = run(STAGES[0], "run", path, status=status)
    if status == 101:
        assert vm.stderr.startswith(expected), (source, vm.stderr)
    translations = {run(cc, "emit-c", path).stdout for cc in STAGES[1:]}
    assert len(translations) == 1, source
    for opt in ("0", "2"):
        run(STAGES[2], "build", path, "--opt", opt, "-o", out)
        native = run(out, status=status)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (source, native, vm)


# Source order between clauses of the same kind matters. Each recursive
# invocation owns its entry parameters, including on nested block exits.
RECURSION = """
i32 count(i32 n, bool positive)
    #ensures(positive)
    #requires(n >= 0)
    #requires(positive)
    #ensures(result == n)
{
    if (n == 0) { return 0; }
    n=n-1;
    positive=false;
    while (n >= 0) {
        { return 1 + count(n, true); }
    }
    return -1;
}
i32 main() #ensures(result==42) { return count(42,true); }
"""

SCALARS = """
bool flip(bool enabled) #ensures(result != enabled) {
    enabled=!enabled;
    return enabled;
}
u32 last(u32 n)
    #requires(n < MAX)
    #ensures(result > n)
    #ensures(result == n+1)
{
    n=n+1;
    return n;
}
void sink(i32 n, bool quick) #ensures(n==42) #ensures(quick || !quick) {
    n=0;
    if (quick) { return; }
}
const u32 MAX=4294967295;
i32 main() #requires(true || 1/0==0) #ensures(result==42) {
    #check(flip(false));
    #check(last(4294967294)==MAX);
    sink(42,true);
    sink(42,false);
    return 42;
}
"""

TRAPS = [
    ("T0004", "i32 main() #requires(false) #requires(1/0==0) {#check(false);return 0;}"),
    ("T0004", "i32 main() #ensures(false) #requires /* gap */ (false && 1/0==0) {return 1/0;}"),
    ("T0005", "i32 main() #ensures(true) #ensures(false) #ensures(1/0==0){return 0;}"),
    ("T0003", "i32 main() #requires(true) #ensures(false){#check(false);return 0;}"),
    ("T0002", "i32 main() #ensures(false){return 1/0;}"),
    ("T0002", "i32 main() #requires(1/0==0){return 0;}"),
    ("T0002", "i32 main() #ensures(result/0==0){return 0;}"),
    ("T0002", "i32 f(i32 x) #requires(false){return x;} i32 main(){return f(1/0);}"),
    ("T0001", "i32 main() #ensures(result+1>0){return 2147483647;}"),
    ("T0001", "i32 f(u32 x) #requires(x+1>x){return 0;} i32 main(){return f(4294967295);}"),
    ("T0005", "void f() #ensures(false){} i32 main(){f();return 0;}"),
    ("T0005", "void f() #ensures(false){{return;}} i32 main(){f();return 0;}"),
    ("T0005", "i32 f(i32 n) #ensures(result==n){n=42;return n;} i32 main(){return f(0);}"),
    ("T0005", "bool f() #ensures(result){return false;} i32 main(){#check(f());return 0;}"),
]

# Compare primary diagnostic codes and byte spans. Stage zero may recover
# and continue reporting more diagnostics for malformed source.
INVALID = [
    "i32 main() #requires(result==0){return 0;}",
    "i32 main() #requires(not_here){return 0;}",
    "i32 main() #ensures(result==local){auto local=0;return 0;}",
    "i32 main() #ensures(result==true){return 0;}",
    "i32 main() #requires(1+1){return 0;}",
    "i32 main() #ensures(result && true){return 0;}",
    "i32 main() #requires(cast<u32>(0)==0){return 0;}",
    "i32 main() #ensures(result==cast<i32>(0)){return 0;}",
    "i32 main() #requires(unknown(1)==0){return 0;}",
    "bool f(){return true;} i32 main() #ensures(true || f()){return 0;}",
    "i32 main() #ensures(result==2147483648){return 0;}",
    "i32 main() #requires(){return 0;}",
    "i32 main() #requires(true; {return 0;}",
    "void f() #ensures(result==0){} i32 main(){return 0;}",
    "i32 main(){return result;}",
    "i32 main(){result=0;return 0;}",
    "i32 main(){auto result=0;return 0;}",
    "i32 f(i32 result){return 0;} i32 main(){return 0;}",
    "const i32 result=1; i32 main(){return 0;}",
    "i32 result(){return 0;} i32 main(){return 0;}",
]


def diagnostic(cc, path):
    data = json.loads(run(cc, "check", path, "--json", status=1).stdout)
    assert not data["ok"]
    d = data["diagnostics"][0]
    return d["code"], d["start"], d["end"]


with tempfile.TemporaryDirectory(dir=BUILD) as directory:
    path = Path(directory) / "seed contracts.c100"
    out = path.with_suffix(".out")
    for source in (RECURSION, SCALARS):
        differential(path, out, source, 42)
    for code, source in TRAPS:
        differential(path, out, source, code)
    for source in INVALID:
        path.write_text("module contracts; " + source)
        checks = [diagnostic(cc, path) for cc in STAGES]
        assert len(set(checks)) == 1, (source, checks)

    for clause in ("#requires(x>=0)", "#ensures(result==0)"):
        source = "i32 io_read(i32 x) " + clause + "{return 0;} i32 main(){return io_read(0);}"
        differential(path, out, source, 0)
        before = out.read_bytes()
        for cc in STAGES:
            p = run(cc, "build", path, *HOST, "-o", out, status=1)
            assert "E0700" in p.stderr and out.read_bytes() == before
    for flag in ("#effects()", "#terminates"):
        path.write_text("module contracts; " + flag + " i32 main(){return 0;}")
        for cc in STAGES[1:]:
            run(cc, "check", path, status=1)
print("Seed scalar contracts, snapshots, recursion, guard order, traps and diagnostics passed")
