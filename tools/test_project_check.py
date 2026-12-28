"""Offline check-only project mode, isolated tool install and adversarial inputs."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve(strict=True)


def run(*args, status=0):
    p = subprocess.run([driver, *args], env=offline, cwd=work, capture_output=True,
                       text=True, timeout=30)
    assert p.returncode == status, (args, p.returncode, p.stdout, p.stderr)
    if status == 2:
        assert "Checked " not in p.stdout, p
    if not status:
        assert not p.stderr, p
    return p


def image(folder):
    return {p.relative_to(folder): p.read_bytes() if p.is_file() else None
            for p in folder.rglob("*")}


with tempfile.TemporaryDirectory(prefix="project check ") as tmp:
    work = Path(tmp)
    install = work / "toolchain"
    (install / "build").mkdir(parents=True)
    (install / "tools").mkdir()
    driver = Path(shutil.copy2(CC, install / "build/c100"))
    planner = Path(shutil.copy2(ROOT / "tools/accept.c100", install / "tools"))
    shutil.copytree(ROOT / "std", install / "std")
    sentinel = work / "invoked"
    hook = work / "clang"
    hook.write_text("#!/bin/sh\n: > invoked\nexit 2\n")
    hook.chmod(0o755)
    offline = dict(os.environ, PATH="", C100_CLANG=str(hook), TMPDIR="/unavailable")
    assert "check --project DIR [--locked LOCKDIR]" in run("--help").stdout
    for project in ("project", "async_project"):
        output = run("check", "--project", ROOT / "examples" / project)
        assert "Checked 1 project root, 0 failures" in output.stdout

    root = work / "tree $(touch invoked)"
    cases = root / "tests"
    locks = work / "test pins"
    args = ("check", "--project", root.name)
    pinned = (*args, "--locked", locks.name)
    for bad in (args[:2], (*args[:2], ""), args, (*args, "--locked"), (*args, "--locked", ""),
                (*args, "--json"), (*args, "--stage", "0"), (*args, "--async", "test"),
                (*args, "--root", root), (*pinned, "--locked", locks)):
        assert not run(*bad, status=2).stdout
    cases.mkdir(parents=True)
    (cases / "nested").mkdir()
    (cases / "nested/ignored.c100").write_text("invalid")
    (cases / "manifest.json").write_text("ignored")
    (root / "unused.c100").write_text("invalid")
    shutil.copy2(hook, cases / "build.sh")
    assert "no .c100" in run(*args, status=2).stderr

    first = cases / "A 'quoted' $(touch invoked).c100"
    middle = cases / "b.c100"
    last = cases / "z.c100"
    leaf = root / "leaf.c100"
    original = "module leaf; pub i32 get(){return 42;}"
    leaf.write_text(original)
    (root / "lib.c100").write_text("module lib; import leaf; pub i32 get(){return leaf.get();}")
    last.write_text("module app; async i32 task_test(){await yield_now();return 101;}")
    middle.write_text("module app; import std.math; i32 f(){return math.clamp(42,0,10);}")
    first.write_text("module app; import lib; i32 main(){#check(false);return lib.get();}")
    inputs = [first, middle, last]
    good = [f"OK tests/{p.name}" for p in inputs] + ["Checked 3 project roots, 0 failures"]
    before = image(work)
    assert run(*args).stdout.splitlines() == good
    assert image(work) == before  # no invocation, cache or lock
    initial = [p.read_bytes() for p in inputs]

    # Compare unabridged source diagnostics with ordinary per-file checking.
    # Every source rejection must be reported, even across repeated names.
    unknown = "missing_" + "x" * 600
    leaf.write_text("module leaf; pub i32 get(){return " + unknown + ";}")
    middle.write_bytes(b"module bad;\xff")
    last.write_text("module app; #terminates i32 wrong() #ensures(result==1){return 0;}")
    rejected = run(*args, status=1)
    assert rejected.stdout == "Checked 3 project roots, 3 failures\n", rejected
    expected = ""
    for p, code in zip(inputs, ("E0301", "E0001", "E0700")):
        msg = run("check", p.relative_to(work), "--root", root.name, status=1).stderr
        assert code in msg, msg
        expected += msg + f"FAIL tests/{p.name}: source rejected\n"
    assert rejected.stderr == expected, rejected
    assert "leaf.c100:" in expected and unknown in expected
    for p, content in zip(inputs, initial):
        p.write_bytes(content)
    leaf.write_text(original)
    outside = work / "outside.c100"
    leaf.rename(outside)
    leaf.symlink_to(outside)
    assert "E0301" in run(*args, status=1).stderr
    leaf.unlink()
    outside.rename(leaf)
    (root / "std").mkdir()
    shadow = root / "std/math.c100"
    shadow.write_text("module std.math;")
    assert "E0302" in run(*args, status=1).stderr
    shadow.unlink()

    writer = Path(shutil.copy2(ROOT / "tools/lock.c100", install / "tools"))
    run("lock", "--project", root, "-o", locks)
    (locks / "unrelated").write_text("other pins may share this directory")
    before = image(work)
    assert run(*pinned).stdout.splitlines() == good
    assert image(work) == before
    first.write_text(first.read_text().replace("false", "true"))
    assert run(*pinned).stdout.splitlines() == good
    leaf.write_text(original + " ")
    stale = run(*pinned, status=1)
    assert stale.stdout.splitlines() == [*good[1:3], "Checked 3 project roots, 1 failure"]
    assert "E0304" in stale.stderr and first.name in stale.stderr
    assert run(*args).stdout.splitlines() == good
    leaf.write_text(original)
    lock = locks / (last.name + ".lock")
    saved = lock.read_bytes()
    lock.write_bytes(saved[:-1])
    assert "E0304" in run(*pinned, status=1).stderr
    lock.unlink()
    assert not run(*pinned, status=2).stdout
    os.mkfifo(lock)
    assert not run(*pinned, status=2).stdout
    lock.unlink()
    lock.write_bytes(saved)

    # Trailing separators must not turn a final symlink into an
    # apparently safe directory while resolving the project or pins.
    for target in (root, locks):
        alias = work / "alias"
        alias.symlink_to(target)
        for suffix in ("", "/", "//"):
            name = alias.name + suffix
            bad = ("check", "--project", name) if target == root else (*args, "--locked", name)
            assert not run(*bad, status=2).stdout
        alias.unlink()
    assert run("check", "--project", root.name + "/", "--locked", locks.name + "/").stdout.splitlines() == good

    # Invalid late rows fail preflight before the first compile.
    for target in (cases, last, locks, lock):
        backup = work / "saved"
        target.rename(backup)
        target.symlink_to(backup)
        assert not run(*pinned, status=2).stdout
        target.unlink()
        backup.rename(target)
    fifo = cases / "zz.c100"
    os.mkfifo(fifo)
    assert not run(*args, status=2).stdout
    fifo.unlink()
    for name in (".c100", "z\nunsafe.c100", "π.c100"):
        malformed = cases / name
        malformed.write_bytes(initial[1])
        assert not run(*args, status=2).stdout
        malformed.unlink()
    oversized = cases / "oversized.c100"
    with oversized.open("wb") as f:
        f.truncate(16 * 1024 * 1024 + 1)
    assert "source exceeds 16 MiB" in run(*args, status=2).stderr
    oversized.unlink()

    # A broken planner cannot skip, reorder or report success on rejection.
    source = planner.read_text()
    for replacement in ("0", "io_check(id + 1)"):
        planner.write_text(source.replace("auto status = io_check(id);",
                                          f"auto status = {replacement};"))
        assert not run(*args, status=2).stdout
    leaf.write_text(original + " ")
    planner.write_text(source.replace("return verdict;", "return 0;"))
    assert "E0304" in run(*pinned, status=2).stderr
    planner.write_text(source)
    leaf.write_text(original)
    writer.unlink()
    assert not run(*pinned, status=2).stdout
    assert run(*args).stdout.splitlines() == good
    assert not sentinel.exists()

print("Offline project checks, full diagnostics, import boundaries, locks and planner guards passed")
