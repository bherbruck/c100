"""Exercise deterministic archive generation, failure isolation and bounded inputs."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
ENV = dict(os.environ, PATH="/nonexistent", C100_CLANG="/nonexistent/clang")


def package(expected=0):
    p = subprocess.run([CC, "package"], cwd=work, env=ENV, capture_output=True, timeout=10)
    assert p.returncode == expected, (p.returncode, p.stderr)
    return p.stdout


with tempfile.TemporaryDirectory(prefix="package $1 ") as temp:
    work = Path(temp)
    build = work / "build"
    build.mkdir()
    tools = work / "tools"
    tools.mkdir()
    manifest = tools / "distribution.txt"
    names = ["build/" + name for name in
             ("c100", "stage1", "stage2", "stage3", "host.o", "runtime.o", "shared.o", "task.o")]
    names.extend(["tools/space here", "tools/zero"])
    rows = []
    for name in sorted(names):
        path = work / name
        path.write_bytes(b"" if name.endswith("zero") else bytes(range(255)) * 65)
        executable = path.parent == build and not path.suffix
        if executable:
            path.chmod(0o755)
        rows.append(("+ " if executable else "- ") + name + "\n")
    valid = "".join(rows)
    manifest.write_text(valid)
    out = work / package().decode().strip()
    saved = out.read_bytes()
    assert saved.endswith(bytes(1024)) and len(saved) % 512 == 0
    with tarfile.open(out, "r:") as tar:
        actual = tar.getmembers()
        assert len(actual) == len(names)
        for member, name in zip(actual, sorted(names)):
            assert member.name == out.stem + "/" + name
            assert member.isfile() and member.mtime == member.uid == member.gid == 0
            assert tar.extractfile(member).read() == (work / name).read_bytes()
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(pool.map(package, [0]*8))
    assert out.read_bytes() == saved

    def reject():
        package(2)
        assert out.read_bytes() == saved and not list(build.glob(".package-*"))

    for bad in ["", "bad\n", valid[:-1], valid + rows[-1], "".join(rows[1:]),
                "".join(reversed(rows)), valid+"- z/../a\n", valid+"- z//a\n",
                valid+"- z\x00a\n", valid+"- z\n", valid+"- "+("z"*110)+"\n", "x"*65536]:
        manifest.write_text(bad)
        reject()
    manifest.write_text(valid)
    zero = tools / "zero"
    zero.unlink()
    zero.symlink_to(build / "c100")
    reject()
    zero.unlink()
    os.mkfifo(zero)
    reject()
    zero.unlink()
    zero.touch()
    stage = build / "stage3"
    stage.write_bytes(stage.read_bytes()[:-1] + b"X")
    reject()
    stage.unlink()
    reject()
    manifest.rename(tools / "other")
    manifest.symlink_to(tools / "other")
    reject()
print("Deterministic C100 tar, concurrent publication, fixed point and failure isolation passed")
