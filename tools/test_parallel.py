"""Link the experimental POSIX adapter against two real core objects."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = os.environ.get("CC", "cc")
C100 = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
SANITIZE = os.environ.get("C100_PARALLEL_SANITIZE", "0")
if SANITIZE not in {"0", "1", "thread"}:
    raise SystemExit("C100_PARALLEL_SANITIZE must be 0, 1 or thread")
PROGRAM = """\
module worker;
#pure i32 down(i32 n) {
    if (n == 0) { return 1; }
    return 1 + down(n - 1);
}
#pure i32 positive(i32 n) #requires(n > 0) { return n; }
#pure i32 bytes_main(slice<u8> data) {
    if (data.len == 0) { return -2; }
    i32 op = cast<i32>(data[0]);
    if (op == 1) { return 2147483647 + op; }
    if (op == 2) { return 42 / (op - 2); }
    if (op == 3) { #check(false); }
    if (op == 4) { return positive(-1); }
    if (op == 5) { return cast<i32>(data[data.len]); }
    if (op == 6) { return down(512); }
    if (op == 7) { return down(510); }
    if (op == 8) { return -2147483648; }
    if (op == 9) { return 101; }
    i32 acc = 0;
    usize i = 0;
    while (i < data.len) {
        acc = acc + cast<i32>(data[i]);
        i = i + 1;
    }
    return acc;
}
"""


def run(*args):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=45)
    assert p.returncode == 0, (args, p.returncode, p.stdout[-1024:], p.stderr[-2048:])
    return p.stdout


with tempfile.TemporaryDirectory(prefix="parallel host ") as folder:
    src, obj, exe = (Path(folder)/f"batch{s}" for s in (".c100", ".o", ""))
    src.write_text(PROGRAM)
    flags = ["-std=c99", "-Wall", "-Wextra", "-Wpedantic", "-Werror", "-pthread", "-Iruntime"]
    if SANITIZE != "0":
        kinds = "thread" if SANITIZE == "thread" else "address,undefined"
        flags += [f"-fsanitize={kinds}", "-fno-sanitize-recover=all",
                  "-fno-pie", "-no-pie", "-fno-omit-frame-pointer"]
    hooks = ["c100_run", "malloc", "pthread_create", "pthread_join"]
    for opt in ("0", "2"):
        run(C100, "build", src, "--freestanding", "--opt", opt, "-o", obj)
        run(CC, *flags, "-O"+opt, "runtime/parallel.c", "tools/test_parallel.c", obj,
            *(f"-Wl,--wrap={name}" for name in hooks), "-o", exe)
        assert run(exe) == b"ok\n"
print("Parallel worker overlap, ordered values and traps, resource limits and cleanup passed")
