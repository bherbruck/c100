"""Linux file notifications must publish the same snapshots as an explicit reload."""
from contextlib import contextmanager
import json
from pathlib import Path
import select
import subprocess
import sys
import tempfile

CC = Path(sys.argv[1] if len(sys.argv) > 1 else "build/c100").resolve()
SEED = Path("compiler/seed.c100").read_text()


@contextmanager
def watching(src, *args):
    with subprocess.Popen([CC, "watch", src, *args], stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, bufsize=0) as proc:
        def read(revision, ok=True, **fields):
            assert select.select([proc.stdout], [], [], 15)[0], (args, revision, fields)
            record = json.loads(proc.stdout.readline())
            for key, val in dict(fields, ok=ok, revision=revision).items():
                assert record.get(key) == val, (key, val, record)
            return record
        try:
            yield read, lambda: not select.select([proc.stdout], [], [], 0.08)[0]
        finally:
            proc.terminate()
            proc.wait(timeout=10)


def replace(path, text):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def lexer(src):
    src.write_text(SEED)
    with watching(src, "--call", "digit", "48") as (read, quiet):
        total = read(1)["semantic_checked"]
        read(1, value=1)
        src.with_suffix(".bak").write_text("unrelated")
        assert quiet()
        replace(src, SEED.replace("48 <= c", "49 <= c"))
        update = read(2, semantic_checked=1, semantic_reused=total-1, reused=total-1)
        assert update["syntax_reused"]
        read(2, value=0)
        src.write_text("/*")
        assert read(2, False)["diagnostics"]
        replace(src, SEED)
        read(3, semantic_checked=1, semantic_reused=total-1)
        read(3, value=1)
        assert quiet()


def imports(src, native):
    root = src.parent / ("native" if native else "vm")
    root.mkdir()
    src.write_text("module sample; import sub.math; i32 tick(i32 n){return math.inc(n);}")
    dep = root / "sub/math.c100"
    body = "module sub.math; pub i32 inc(i32 n){return n+1;}"
    args = ["--native"] if native else []
    with watching(src, "--root", root, *args, "--step", "tick") as (read, quiet):
        assert read(0, False)["diagnostics"][0]["code"] == "E0301"
        dep.parent.mkdir()
        read(0, False)
        dep.write_text(body)
        total = read(1)["semantic_checked"]
        read(1, value=1)
        replace(dep, body.replace("+1", "+4"))
        read(2)
        read(2, value=5)
        dep.write_text(body.replace("i32 n", "i32 x").replace("n+1", "x+1"))
        read(2, False, error="incompatible interface, restart required")
        dep.unlink()
        read(2, False)
        dep.write_text(body)
        read(3)
        read(3, value=6)
        assert quiet()


def standard(src):
    src.write_text("module sample; import std.math; i32 main(){return math.clamp(2,0,1);}")
    with watching(src) as (read, quiet):
        read(1)
        shadow = src.parent / "std"
        shadow.mkdir()
        read(2)
        (shadow / "math.c100").write_text("module std.math;")
        assert read(2, False)["diagnostics"][0]["code"] == "E0302"
        (shadow / "math.c100").unlink()
        read(3)
        assert quiet()


with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "editor file.c100"
    lexer(path)
    imports(path, False)
    imports(path, True)
    standard(path)
    for options in [["--call"], ["--step", "tick", "1"], ["--call", "f 1"]]:
        assert subprocess.run([CC, "watch", path, *options], capture_output=True,
                              timeout=3).returncode == 2
print("Watch passed seed edits, import recovery, standard shadowing and state in both engines")
