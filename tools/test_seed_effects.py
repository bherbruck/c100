"""Compare scalar effect promises and host propagation across all four stages."""
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]
HOST = ("--host", "bootstrap/host.c")
FLAGS = ("#pure", "#noalloc", "#noblock")
MODE = "i32 io_mode(){return 0;} "


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=20)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def compare(path, out, status):
    vm = run(STAGES[0], "run", path, status=status)
    translations = {run(cc, "emit-c", path).stdout for cc in STAGES[1:]}
    assert len(translations) == 1, path
    for cc in STAGES[2:]:
        for opt in ("0", "2"):
            run(cc, "build", path, "--opt", opt, "-o", out)
            native = run(out, status=status)
            assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (path, native, vm)


def reject(path, out, source, code="E0600"):
    path.write_text("module effect; " + source)
    marker = b"previous output"
    out.write_bytes(marker)
    diagnostics = []
    for cc in STAGES:
        p = run(cc, "build", path, *HOST, "-o", out, status=1)
        assert out.read_bytes() == marker, cc
        diagnostic = re.search(r":(\d+)-(\d+): (E\d{4})", p.stderr)
        assert diagnostic and diagnostic[3] == code, (cc, source, p.stderr[:500])
        diagnostics.append(diagnostic.groups())
    assert len(set(diagnostics)) == 1, (source, diagnostics)


EVEN_ODD = """
#pure #noalloc #noblock bool even(u32 n) {
    if(n==0) { return true; }
    return odd(n-1);
}
#noblock bool odd(u32 n) {
    if(n==0) { return false; }
    return even(n-1);
}
#pure i32 main(){#check(even(12));return 42;}
"""

# Each invalid program has one offender, so the first diagnostic and
# its byte span should agree even when graph traversal order differs.
TRANSITIVE = """
i32 first(i32 n) {return second(n);}
i32 second(i32 n) {
    if (n > 0) { return first(n-1); }
    return io_mode();
}
"""
with tempfile.TemporaryDirectory(dir=BUILD) as directory:
    path = Path(directory) / "seed effects.c100"
    out = path.with_suffix(".out")
    compare(ROOT / "examples/midpoint.c100", out, 0)
    for source, status in [
        (EVEN_ODD, 42),
        ("#pure i32 io_mode(){return 42;} #pure i32 main(){return io_mode();}", 42),
        ("#pure i32 main(){return 1/0;}", 101),
    ]:
        path.write_text("module effect; " + source)
        compare(path, out, status)

    # The disconnected recursive group can reach a host stub. Never
    # propagate its effects to unrelated declarations.
    path.write_text("module effect; " + MODE + TRANSITIVE + EVEN_ODD)
    for cc in STAGES:
        run(cc, "build", path, *HOST, "-o", out)
    for bound in ("", "alloc,external,block,suspend,spawn,io,clock,random,foreign"):
        reject(path, out, "#effects(" + bound + ") " + MODE + "i32 main(){return 0;}")
    for flag in FLAGS:
        reject(path, out, flag + " " + MODE + "i32 main(){return 0;}")
        reject(path, out, MODE + flag + " i32 main(){return io_mode();}")
        reject(path, out, flag + " i32 main(){return first(2);}" + TRANSITIVE + MODE)
        reject(path, out, flag + " #noalloc " + flag + " i32 main(){return 0;}", "E0100")

    reject(path, out, MODE + "#pure i32 main(){if(false){return io_mode();} return 0;}")
    reject(path, out, MODE + "#noblock i32 main(){#check(false && io_mode()>0);return 0;}")
    reject(path, out, MODE + "i32 id(i32 x){return x;} #noalloc i32 main(){return id(io_mode());}")
    reject(path, out, MODE + "i32 io_read(i32 n){return 0;} "
           "#pure #noalloc i32 main(){return io_mode()+io_read(0)+io_mode();}")
    # A long chain of forward edges exercises iterative propagation.
    chain = "".join(f"i32 f{i}(){{return f{i+1}();}}" for i in range(256))
    reject(path, out, "#pure i32 main(){return f0();}" + chain +
           "i32 f256(){return io_mode();}" + MODE)
print("Seed midpoint builds, scalar effects, host edges, recursion and diagnostics passed")
