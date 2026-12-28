"""Loop-head guards, evaluation order and rejected predicates across seed stages."""
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=20)
    assert p.returncode == status, (cmd, p.returncode, p.stderr[:500], p.stdout[:500])
    return p


def compare(path, out, body, result):
    path.write_text("module loops;\n" + body)
    status = 101 if isinstance(result, str) else result
    vm = run(STAGES[0], "run", path, status=status)
    if status == 101:
        assert vm.stderr.startswith(result), (body, vm.stderr)
    assert len({run(cc, "emit-c", path).stdout for cc in STAGES[1:]}) == 1
    for opt in ("0", "2"):
        run(STAGES[3], "build", path, "--opt", opt, "-o", out)
        native = run(out, status=status)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (body, native, vm)


NESTED = """
i32 sum(i32 n) #ensures(result == n * 7) {
    i32 total = 0;
    while (n > 0) #invariant(n >= 0) #invariant(n == 0 || 42 / n >= 1) {
        i32 i = 0;
        while (true) #invariant(i < 7) {
            i = i + 1;
            if (i == 7) { break; }
            continue;
        }
        total = total + i;
        n = n - 1;
    }
    return total;
}
i32 main(){return sum(6);}
"""

LENGTH = """
i32 inspect(slice<u8> data){
    usize i = 0;
    while (i < data.len) #invariant(i <= data.len) { i = i + 1; }
    return cast<i32>(i);
}
i32 main(){u8[2] data=[3,4]; return inspect(view(data,0,2));}
"""

with tempfile.TemporaryDirectory(dir=BUILD) as directory:
    path = Path(directory) / "loops.c100"
    out = path.with_suffix(".out")
    compare(path, out, NESTED, 42)
    compare(path, out, LENGTH, 2)
    for loop, trap in [
        ("(false) #invariant(false) {}", "T0008"),
        ("(1/n > 0) #invariant(true) #invariant(false) {}", "T0008"),
        ("(n < 1) #invariant(n==0) {n=n+1; continue;}", "T0008"),
        ("(n < 1) #invariant(n==0) {n=n+1;}", "T0008"),
        ("(false) #invariant(1/n > 0) #invariant(false) {}", "T0002"),
        ("(1/n > 0) #invariant(true) {}", "T0002"),
    ]:
        compare(path, out, "i32 main(){i32 n=0; while" + loop + " return 0;}", trap)
    for predicate in ("42", "result==0", "f()", "cast<i32>(1)==0", "x", "missing"):
        path.write_text("module loops; bool f(){return true;} i32 main(){i32 x=1;"
                        "while(false)#invariant(" + predicate + "){ }return 0;}")
        errors = []
        for cc in STAGES:
            d = json.loads(run(cc, "check", path, "--json", status=1).stdout)["diagnostics"][0]
            errors.append((d["code"], d["start"], d["end"]))
        assert len(set(errors)) == 1, (predicate, errors)
    # The increasing variant must fail the strict progress check.
    path.write_text("module loops; i32 main(){i32 x=0;while(x<1)#invariant(x>=0)"
                    "#decreases(x){x=x+1;}return 0;}")
    for cc in STAGES[1:]:
        run(cc, "check", path, status=1)
print("Seed invariant guards, loop control, evaluation order and diagnostics passed")
