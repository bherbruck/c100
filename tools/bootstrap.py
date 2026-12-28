"""Build C100's finite self-hosting profile and compare the fixed point."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
SEED = "compiler/seed.c100"
HOST = ["--host", "bootstrap/host.c"]
FLAGS = ["-std=c99", "-D_XOPEN_SOURCE=700", "-DC100_HOST", "-O2",
         "-include", "compiler/seed_rt.h"]
CLANG = os.environ.get("C100_CLANG") or "clang"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]


def run(*cmd, data=None, status=0, env=None):
    result = subprocess.run(cmd, cwd=ROOT, input=data, capture_output=True,
                            env=env, timeout=300 if "bootstrap" in cmd else 90)
    if result.returncode != status:
        raise RuntimeError(f"{cmd} returned {result.returncode}, expected {status}\n"
                           f"{result.stdout[:500]!r}\n{result.stderr[:1000]!r}")
    return result.stdout


def same(label, a, b):
    if a != b:
        first = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
        raise RuntimeError(f"{label} mismatch at byte {first}")


def negative_tests(cc, src, out):
    for text in [
        b"module m; /* invalid \xc0\x80 */ i32 main() { return 1; }",
        b"module m; /* unterminated",
        b"module m; i32 main() { return 123a; }",
        b"module m; i32 main() { return 1 < 2 < 3; }",
        b"module m; i32 main() { return " + b"!" * 300 + b"0; }",
        b"module m; i32 main() { return true; }",
        b"module m; i32 main() { i32 x = x; return x; }",
        b"module m; i32 main() { i32 x = 0; { i32 x = 1; } return x; }",
        b"module m; i32 main() { return f(1); } i32 f() { return 1; }",
        b"module m; i32 main() { return f(); } void f() {}",
        b"module m; i32 main() { return 0; return 1; }",
        b"module m; i32 main() { if (false) { return 0; } }",
        b"module m; i32 main() { return -2147483649; }",
        b"module m; i32 main() { i32 u8 = 0; return u8; }",
        b"module m; i32 main() { i32 continue = 0; return continue; }",
        b"module m; i32 main() { return " + b"1+" * 600 + b"1; }",
    ]:
        src.write_bytes(text)
        run(cc, "build", src, "-o", out, status=1,
            env=dict(os.environ, C100_CLANG="/nonexistent/c100-clang"))
        if out.exists():
            raise RuntimeError(f"{cc} published rejected source")


def profile_tests(cc):
    with tempfile.TemporaryDirectory(dir=BUILD) as folder:
        src = Path(folder) / 'seed "test".c100'
        out = Path(folder) / "out $(false)"
        negative_tests(cc, src, out)
        for stub in ("i32 io_read(){return 0;}", "i32 io_missing(){return 0;}",
                     "i32 io_host(){return foo();}"):
            src.write_text(f"module demo; {stub} i32 main() {{return 1;}}")
            run(cc, "check", src, *HOST, status=1)
        src.write_text("module demo; i32 main(){return main();}")
        run(cc, "build", src, "-o", src, status=2)
        run(cc, "build", src, "-o", out)
        trapped = subprocess.run([out], capture_output=True, timeout=5)
        if trapped.returncode != 101 or b"T0011" not in trapped.stderr:
            raise RuntimeError("missing recursion guard")
        src.write_text("""
module test;
const i32 N = 6;
i32 main() {
    i32 answer = 0;
    i32 i = N;
    while (i > 0) {
        answer = answer + twice(i);
        i = i - 1;
    }
    verify(answer);
    return answer;
}
void verify(i32 n) { #check(n == 42); }
i32 twice(i32 n) { return add(n, add(n, 0)); }
i32 add(i32 a, i32 b) { if (b == 0) { return a; } else { return add(a + 1, b - 1); } }
""")
        unavailable = dict(os.environ, C100_CLANG="/nonexistent/c100-clang")
        run(cc, "check", src, "--json", env=unavailable)
        before = out.read_bytes()
        run(cc, "build", src, "-o", out, status=2, env=unavailable)
        same("unchanged output on tool failure", before, out.read_bytes())
        for opt in ("0", "2"):
            run(cc, "build", src, "-o", out, "--opt", opt)
            run(out, status=42)


def main():
    os.environ.update(LC_ALL="C", TZ="UTC", SOURCE_DATE_EPOCH="0")
    version = run(CLANG, "--version")
    print(version.decode().splitlines()[0], run(CLANG, "-dumpmachine").decode().strip())
    print(" ".join(FLAGS))
    print(run(STAGES[0], "bootstrap").decode().strip())
    same("Clang version", version, run(CLANG, "--version"))

    for src in [SEED, "examples/midpoint.c100", "examples/callback.c100"]:
        expected = run(STAGES[0], "tokens", src)
        for stage in STAGES[1:]:
            same(f"tokens for {src}", expected, run(stage, "tokens", src))

    translations = []
    for stage in STAGES[1:]:
        c = run(stage, "emit-c", SEED, *HOST)
        ir = run(CLANG, *FLAGS, "-x", "c", "-", "-S", "-emit-llvm", "-o", "-", data=c)
        stage.with_suffix(".c").write_bytes(c)
        stage.with_suffix(".ll").write_bytes(ir)
        translations.append((c, ir))
    for c, ir in translations[1:]:
        same("generated C", translations[0][0], c)
        same("LLVM IR", translations[0][1], ir)
    same("stage 2/3 executable", STAGES[2].read_bytes(), STAGES[3].read_bytes())
    print("Token boundaries, generated C, LLVM IR and stage 2/3 binaries match")
    tools = sorted((ROOT / "tools").glob("*.c100"))
    for path in [*tools, ROOT / "compiler/build.c100"]:
        tool = path.relative_to(ROOT)
        translations = []
        for cc in STAGES[1:]:
            run(cc, "check", tool, "--root", ".", "--json")
            # These reference libraries have no executable entry point.
            if path.name not in {"decimal.c100", "ieee.c100", "rounding.c100"}:
                translations.append(run(cc, "emit-c", tool, "--root", "."))
        for translation in translations[1:]:
            same(f"generated C for {tool}", translations[0], translation)
    print(f"Self-hosted stages checked {len(tools)} tool sources and the build coordinator, with identical C for executable roots")
    for cc in STAGES[2:]:
        profile_tests(cc)
        result = run(sys.executable, "tools/test.py", "--compiler", cc)
        print(f"{cc.name} passed seed tests. {result.decode().strip()}")


if __name__ == "__main__":
    main()
