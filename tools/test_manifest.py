"""Exercise the native package inventory without external runtime tools."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
ENV = dict(os.environ, PATH="", C100_CLANG="/nonexistent/clang")
ROOTS = ("bootstrap", "compiler", "runtime", "tools", "spec", "std",
         "docs", "bench", "examples", "tests")
BINS = ("c100", "stage1", "stage2", "stage3", "runtime.o", "host.o", "shared.o", "task.o")
SUFFIXES = (".c", ".h", ".sh", ".c100", ".py", ".md", ".json", ".rs", ".cpp", ".ll")
GENERATE, CHECK = "--manifest", "--check-manifest"


def expected(root):
    # Independent oracle for the release file set and modes in tools/package.py.
    files = ["Makefile", "README.md", "tools/distribution.txt"]
    files.extend("build/" + name for name in BINS)
    for name in ROOTS:
        files.extend(p.relative_to(root).as_posix() for p in (root / name).rglob("*")
                     if {"build", ".git", ".c100-cache", ".pytest_cache", "__pycache__"}.isdisjoint(
                         p.relative_to(root).parts[:-1]) and p.is_file() and p.suffix in SUFFIXES)
    plus = {"bootstrap/stage0.sh", *("build/" + name for name in BINS[:4])}
    return "".join(("+ " if name in plus else "- ") + name + "\n"
                   for name in sorted(files)).encode()


def run(root, *options, status=0):
    p = subprocess.run([CC, "package", *options], cwd=root, capture_output=True, env=ENV,
                       timeout=15)
    assert p.returncode == status, (options, p.returncode, p.stdout[:300], p.stderr[:500])
    if status or options != (GENERATE,):
        assert not p.stdout, p.stdout[:300]
    if status:
        assert p.stderr
    return p.stderr if status else p.stdout


def snapshot():
    return {p.relative_to(work): (p.stat().st_mtime_ns, p.stat().st_size)
            for p in work.rglob("*")}


def roundtrip():
    assert not (work / "build").exists()
    before = snapshot()
    wanted = expected(work)
    assert run(work, GENERATE) == wanted
    assert b"missing tools/distribution.txt" in run(work, CHECK, status=1)
    assert snapshot() == before
    disk.write_bytes(wanted)
    before = snapshot()
    run(work, CHECK)
    with ThreadPoolExecutor(4) as pool:
        for data in pool.map(lambda _: run(work, GENERATE), range(8)):
            assert data == wanted
    assert snapshot() == before
    return wanted


def differences(wanted):
    add = work / "spec/C100-Addendum-003.md"
    remove = work / "tools/old.py"
    add.touch()
    remove.unlink()
    diff = run(work, CHECK, status=1)
    assert b"missing in tools/distribution.txt: - spec/C100-Addendum-003.md" in diff, diff
    assert b"unexpected in tools/distribution.txt: - tools/old.py" in diff, diff
    assert disk.read_bytes() == wanted and run(work, GENERATE) == expected(work)
    remove.touch()
    add.unlink()
    disk.write_bytes(wanted.replace(b"+ bootstrap/stage0.sh", b"- bootstrap/stage0.sh"))
    diff = run(work, CHECK, status=1)
    assert b"+ bootstrap/stage0.sh" in diff and b"- bootstrap/stage0.sh" in diff
    rows = wanted.splitlines(keepends=True)
    for data in (b"", wanted[:-1], wanted + rows[-1], b"".join(reversed(rows)),
                 b"? file\n", wanted.replace(b"README", b"BAD\x00NAME"), wanted + b"\n",
                 b"- ../unsafe\n", b"- bad\x1b[0m\n", b"- bad\\name\n", b"- foo\r\n"):
        disk.write_bytes(data)
        error = run(work, CHECK, status=1)
        assert b"\x1b" not in error and disk.read_bytes() == data
    disk.write_bytes(b"x" * 65536)
    run(work, CHECK, status=2)
    assert run(work, GENERATE) == wanted
    disk.write_bytes(wanted)
    run(work, CHECK)


def safety(wanted):
    for name in ("build", ".git", "docs/__pycache__", "tools/.c100-cache", "tools/build"):
        skip = work / name
        skip.mkdir()
        (skip / "ignored.c100").touch()
    assert expected(work) == wanted
    (work / "build/unrelated").symlink_to(work)
    assert run(work, GENERATE) == wanted
    run(work, CHECK)
    # Reject linked sources, a linked release binary and a linked source root.
    for name in ("bench/link.py", "build/stage3", "tests/cases/linked", "docs"):
        link = work / name
        old = work / "saved"
        if link.exists():
            link.rename(old)
        link.symlink_to(work / ("README.md" if name.endswith(".py") else "spec"))
        run(work, GENERATE, status=2)
        run(work, CHECK, status=2)
        link.unlink()
        if old.exists():
            old.rename(link)
    disk.unlink()
    disk.symlink_to(work / "README.md")
    run(work, GENERATE, status=2)
    run(work, CHECK, status=2)
    disk.unlink()
    disk.write_bytes(wanted)
    fifo = work / "docs/bad.md"
    os.mkfifo(fifo)
    run(work, GENERATE, status=2)
    fifo.unlink()
    for name in ("back\\slash.md", " leading.md", "é.md", ".hidden.md",
                 "control\nline.md", "x" * 90 + ".md"):
        p = work / "docs" / name
        p.touch()
        error = run(work, GENERATE, status=2)
        assert b"control\nline" not in error
        p.unlink()
    run(work, CHECK)
    assert disk.read_bytes() == wanted
    run(work, GENERATE, CHECK, status=2)
    run(work, CHECK, "extra", status=2)
    # Even on overflow, stdout must not contain a partial list.
    for i in range(1100):
        (work / "bench" / (str(i) + "a" * 50 + ".py")).touch()
    run(work, GENERATE, status=2)
    run(work, CHECK, status=2)
    assert disk.read_bytes() == wanted


assert run(ROOT, GENERATE) == expected(ROOT)
with tempfile.TemporaryDirectory(prefix="manifest $() ") as tmp:
    work = Path(tmp)
    for directory in ROOTS:
        (work / directory).mkdir()
    (work / "tests/cases").mkdir()
    disk = work / "tools/distribution.txt"
    for name in ("README.md", "Makefile", "bootstrap/stage0.sh", "tools/old.py", "bench/x.sh",
                 "tests/cases/a b.c100", "tests/cases/a b.c", "notes.md", "docs/a.a.md"):
        (work / name).touch()
    rng = random.Random(771)
    for i in range(200):
        suffix = rng.choice(SUFFIXES + (".C", ".h.tmp", ".c100~", ".json5", ".pyc", ".txt"))
        name = f"unit {rng.randrange(100000)}-{i}{suffix}"
        (work / rng.choice(ROOTS) / name).touch()
    wanted = roundtrip()
    differences(wanted)
    safety(wanted)

print("C100 manifest matched the release set and detected missing, unexpected and unsafe paths")
