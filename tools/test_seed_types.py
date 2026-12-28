"""Compare scalar typing and checked operations across the bootstrap stages."""
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGE0 = BUILD / "c100"
SEEDS = tuple(BUILD / f"stage{n}" for n in range(1, 4))


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:400], p.stderr[:400])
    return p


def differential(src, out, program, expected, trap=None):
    src.write_text("module scalars;\n" + program)
    vm = run(STAGE0, "run", src, status=expected)
    if trap:
        assert vm.stderr.startswith(trap), vm
    translations = [run(cc, "emit-c", src).stdout for cc in SEEDS]
    assert len(set(translations)) == 1, program
    for opt in ("0", "2"):
        # Both host stages emit identical code. Exercise each binary at
        # a different optimization level to cover the two native paths.
        cc = SEEDS[1] if opt == "0" else SEEDS[2]
        run(cc, "build", src, "--opt", opt, "-o", out)
        native = run(out, status=expected)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (program, vm, native)


POSITIVE = """
const u32 MAX = 00004294967295;
const bool YES = true;
const bool NO = false;
const i32 MIN = -2147483648;
i32 main() {
    u32 n = MAX;
    bool pass = above(n, 4294967294);
    u32 r = choose(pass, n / 3 + 1, 0);
    #check(r == 1431655766);
    #check(2147483647 + 2147483648 == n);
    #check((4294967293 + 2) == n);
    #check(4294967295 == n && 4294967295 - n == 0);
    #check(YES && !(NO || (n < 42)));
    #check((false && n + 1 == 0) == false);
    #check(pass || n / 0 == 0);
    #check(MIN == -2147483648);
    #check(n == r * 2 + 1431655763);
    #check(n % 10 == 5 && 40 <= n);
    #check(even(12));
    while (pass) {
        pass = !pass;
        n = choose(NO, n, 000000000000000000000000008);
    }
    #check(n == 8 && n != 9 && n > 3);
    verify(pass, n, YES, MIN);
    return 42;
}
void verify(bool a, u32 b, bool c, i32 d) {
    #check(!a && b == 8 && c && d < 0);
}
u32 choose(bool flag, u32 x, u32 y) {
    if (flag) { return x; }
    return y;
}
bool above(u32 x, u32 y) { return x >= y; }
bool even(u32 x) {
    if (x == 0) { return YES; }
    return odd(x - 1);
}
bool odd(u32 x) {
    if (x == 0) { return NO; }
    return even(x - 1);
}
"""

REJECT = [
    "u32 main(){return 1;}",
    "bool main(){return true;}",
    "const bool X=1; i32 main(){return 0;}",
    "const u32 X=-1; i32 main(){return 0;}",
    "const u32 X=4294967296; i32 main(){return 0;}",
    "i32 main(){u32 x=999999999999999999999;return 0;}",
    "i32 main(){u32 x=-0;return 0;}",
    "i32 main(){bool x=true; x=1;return 0;}",
    "i32 main(){bool x=true;return x;}",
    "i32 main(){u32 x=1;return x;}",
    "i32 main(){u32 x=1;i32 y=1;#check(x==y);return 0;}",
    "i32 main(){u32 x=1;i32 y=1;x=x+y;return 0;}",
    "i32 main(){u32 x=1;#check(x);return 0;}",
    "i32 main(){bool x=true;#check(x<false);return 0;}",
    "i32 main(){bool x=false; x=x+true;return 0;}",
    "i32 main(){#check(4294967295==4294967295);return 0;}",
    "void f(u32 x){} i32 main(){i32 x=1;f(x);return 0;}",
    "bool f(bool x){if(x){return true;}} i32 main(){return 0;}",
    "u32 f(){return -1;} i32 main(){return 0;}",
    "bool f(){return 1;} i32 main(){return 0;}",
    "const bool X=true; i32 main(){X=false;return 0;}",
]


with tempfile.TemporaryDirectory(dir=BUILD) as folder:
    src, out = Path(folder) / "input scalars.c100", Path(folder) / "out"
    differential(src, out, POSITIVE, 42)
    for expr, trap in [
        ("x + 1", "T0001"), ("0 - x", "T0001"), ("-(x)", "T0001"),
        ("x * x", "T0001"), ("x / 0", "T0002"), ("x % 0", "T0002"),
        ("(x + 1) / (x - x)", "T0001"),
    ]:
        differential(src, out, "i32 main(){u32 x=4294967295;u32 y=" + expr + ";return 0;}", 101, trap)
    # Long left-associative expressions use an iterative emitter.
    differential(src, out, "i32 main(){u32 x=" + "1+" * 400 + "2;#check(x==402);return 0;}", 0)
    for program in REJECT:
        src.write_text("module bad; " + program)
        for cc in (STAGE0, *SEEDS):
            obj = json.loads(run(cc, "check", src, "--json", status=1).stdout)
            assert not obj["ok"] and obj["diagnostics"], (program, obj)
    # Host replacement stubs must still have exact signed i32 signatures.
    for stub in ("bool io_mode(){return true;}", "i32 io_read(u32 x){return 0;}"):
        src.write_text("module host; " + stub + " i32 main(){return 0;}")
        for cc in SEEDS:
            run(cc, "check", src, "--host", "bootstrap/host.c", status=1)
print("Seed scalar declarations, typed literal peers, calls, trap spans and rejections passed")
