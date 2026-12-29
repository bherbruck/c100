"""Project lock planning, offline verification, stale inputs and atomic publication."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("compiler", nargs="?", type=Path, default=ROOT / "build/c100")
parser.add_argument("--standalone", action="store_true")
opts = parser.parse_args()
CC = opts.compiler.resolve(strict=True)
OFFLINE = dict(os.environ, PATH="", C100_CLANG="/absent/backend")


def run(*args, status=0):
    p = subprocess.run([driver, *args], text=True, cwd=work, capture_output=True,
                       env=WRITER if "-o" in args else OFFLINE, timeout=60)
    assert p.returncode == status, (args, p.returncode, p.stdout, p.stderr)
    if status:
        assert not p.stdout, p
    return p


def image(folder):
    return {file.name: file.read_bytes() for file in folder.iterdir()}


def clean():
    pattern = ".c100.*" if opts.standalone else ".c100-locks-*"
    assert not list(work.rglob(pattern)), list(work.iterdir())


def paused_build(root, dest, mutate, *, changed_import=False):
    # The installed writer snapshots roots in order. Wait until the
    # first lock is complete. The hosted writer checks all graphs
    # before creating the temporary directory.
    cmd = [driver, "lock", "--project", root, "-o", dest]
    with subprocess.Popen(cmd, cwd=work, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=WRITER) as proc:
        try:
            deadline = time.monotonic() + 30
            pattern = ".c100.*/locks/001.c100.lock" if opts.standalone else ".c100-locks-*"
            while not list(work.glob(pattern)):
                assert proc.poll() is None and time.monotonic() < deadline
                time.sleep(.001)
            proc.send_signal(signal.SIGSTOP)
            _, state = os.waitpid(proc.pid, os.WUNTRACED)
            assert os.WIFSTOPPED(state) and not dest.exists()
            mutate()
            proc.send_signal(signal.SIGCONT)
            out, err = proc.communicate(timeout=60)
            # The standalone verifier diagnoses the stale graph itself.
            stale = opts.standalone and changed_import
            if stale:
                assert "E0304" in err, err
            assert proc.returncode == (1 if stale else 2) and not out, (proc.returncode, out, err)
        finally:
            if proc.poll() is None:
                proc.kill()
    clean()


with tempfile.TemporaryDirectory(prefix='locks "offline" ') as folder:
    work = Path(folder)
    install = work / "standalone"
    WRITER = OFFLINE
    if opts.standalone:
        driver = install / "bin/c100"
        driver.parent.mkdir(parents=True)
        for name in ("c100", "c100-plan", "c100-ir"):
            shutil.copy2(CC.parent / name, driver.parent)
        shutil.copytree(CC.parent.parent / "std", install / "std")
        utilities = work / "writer tools"
        utilities.mkdir()
        # Single-file lock publication checks the source and destination with stat.
        for name in ("mkdir", "mktemp", "cp", "cmp", "mv", "rm", "cat", "stat"):
            (utilities / name).symlink_to(shutil.which(name))
        WRITER = dict(OFFLINE, PATH=str(utilities))
    else:
        (install / "build").mkdir(parents=True)
        (install / "tools").mkdir()
        driver = Path(shutil.copy2(CC, install / "build/c100"))
        for name in ("accept.c100", "lock.c100"):
            shutil.copy2(ROOT / "tools" / name, install / "tools")
        shutil.copytree(ROOT / "std", install / "std")
    assert "lock --project" in run("--help").stdout
    root = work / "project $(touch invoked)"
    cases = root / "tests"
    cases.mkdir(parents=True)
    nested = cases / "nested"
    nested.mkdir()
    (nested / "skipped.c100").write_text("invalid")
    hook = cases / "setup.sh"
    hook.write_text("#!/bin/sh\n: > invoked\n")
    hook.chmod(0o755)
    dest = work / "reviewed $ pins"
    project = ("lock", "--project", root)
    create = (*project, "-o", dest)
    verify = (*project, "--verify", dest)
    for bad in [(), (root,), (root, "-o"), (root, "--verify", ""),
                (root, "-o", dest, "--verify", dest), (root, "--async", "run")]:
        run("lock", "--project", *bad, status=2)
    run(*create, status=2)  # empty directory
    assert not dest.exists()
    dep = root / "helper.c100"
    shared = "module helper;\r\n// π\r\npub i32 answer(){return 42;}".encode()
    dep.write_bytes(shared)
    a = cases / "a $(touch invoked).c100"
    b = cases / "b 'quoted'.c100"
    a.write_text("module tests.left;import helper;i32 main(){return helper.answer()-42;}")
    b.write_text("module tests.right;import helper;import std.math;"
                 "async i32 go(){await yield_now();return math.clamp(helper.answer(),0,42)-42;}")
    # A mixed suite has no required entry until a test command selects one.
    b_before = b.read_bytes()
    b.write_bytes(b_before.replace(b"helper.answer()", b"unknown()"))
    result = run(*create, status=1)
    assert "E0301" in result.stderr and b.name in result.stderr
    assert not dest.exists()
    b.write_bytes(b"module invalid;\xff")
    assert "E0001" in run(*create, status=1).stderr
    b.write_bytes(b_before)
    (root / "std").mkdir()
    shadow = root / "std/math.c100"
    assert "shadow" in run(*project, "-o", shadow, status=2).stderr
    assert not shadow.exists()
    for unsafe in (lambda name: name.symlink_to(a), lambda name: os.mkfifo(name)):
        extra = cases / "z.c100"
        unsafe(extra)
        run(*create, status=2)
        extra.unlink()
    run(*project, "-o", cases / "locks", status=2)
    assert not dest.exists()
    clean()

    # Publication must also fail if the installed runner skips a required
    # pass, or if the per-file writer fails after opening private storage.
    if opts.standalone:
        # Simulate a publisher missing verification or recheck, and a failed
        # snapshot command. Both must leave the destination untouched.
        planner = driver.with_name("c100-plan")
        planner.rename(work / "saved")
        for plan in ("5 3 0 5 67", "5 3 0 5 67 99", "5 3 0 5 67 69"):
            planner.write_text(f"#!/bin/sh\nprintf '%s' '{plan}'\n")
            planner.chmod(0o700)
            run(*create, status=2)
            assert not dest.exists()
        (work / "saved").replace(planner)
        copier = utilities / "cp"
        copier.rename(work / "saved")
        run(*create, status=2)
        (work / "saved").rename(copier)
    else:
        planner = install / "tools/accept.c100"
        source = planner.read_text()
        planner.write_text(source.replace("step <= CHECK_LOCKS", "step < CHECK_LOCKS"))
        run(*create, status=2)
        planner.write_text(source)
        writer = install / "tools/lock.c100"
        writer.rename(work / "saved")
        run(*create, status=2)
        (work / "saved").rename(writer)
    assert not dest.exists()
    clean()

    # Identical concurrent destinations have exactly one winner.
    def race(_):
        return subprocess.run([driver, *create], cwd=work, capture_output=True,
                              env=WRITER, timeout=60)
    with ThreadPoolExecutor(max_workers=4) as pool:
        reports = list(pool.map(race, range(4)))
    assert sorted(p.returncode for p in reports) == [0, 2, 2, 2], reports
    assert sum(b"Published 2 project locks" in p.stdout for p in reports) == 1
    pins = image(dest)
    assert sorted(pins) == [a.name + ".lock", b.name + ".lock"]
    for case in (a, b):
        single = work / "single.lock"
        run("lock", case, "--root", root, "-o", single)
        assert single.read_bytes() == pins[case.name + ".lock"]
        assert shared in single.read_bytes()
    assert "Verified 2 project locks" in run(*verify).stdout
    assert not (work / "invoked").exists()
    run(*create, status=2)
    for name in ("empty", "alias", "regular"):
        existing = work / name
        if name == "empty":
            existing.mkdir()
        elif name == "alias":
            existing.symlink_to(dest)
            run(*project, "--verify", existing, status=2)
        else:
            existing.write_text("existing")
        run(*project, "-o", existing, status=2)
    assert not list((work / "empty").iterdir()) and (work / "regular").read_text() == "existing"
    assert image(dest) == pins
    clean()

    # Repeated planning in a relocated checkout preserves exact bytes.
    moved = work / "moved"
    shutil.copytree(root, moved)
    second = work / "second"
    run("lock", "--project", moved, "-o", second)
    assert image(second) == pins
    a.write_text(a.read_text().replace("-42", "-41"))
    run(*verify)  # entry body changes remain permitted
    dep.write_bytes(shared + b" ")
    assert "E0304" in run(*verify, status=1).stderr
    dep.write_bytes(shared)
    assert image(dest) == pins
    entry = dest / (b.name + ".lock")
    original = entry.read_bytes()
    for bad in (b"", original[:-1], original + b"\0", original.replace(b"ABI=", b"ABI=0")):
        entry.write_bytes(bad)
        assert "E0304" in run(*verify, status=1).stderr
    entry.unlink()
    run(*verify, status=2)
    entry.symlink_to(second / entry.name)
    run(*verify, status=2)
    entry.unlink()
    os.mkfifo(entry)
    run(*verify, status=2)
    entry.unlink()
    entry.write_bytes(original)
    (dest / "unexpected").write_text("not a planned lock")
    run(*verify, status=2)
    (dest / "unexpected").unlink()
    run(*verify)
    assert image(dest) == pins

    # Recheck all inputs after writing and detect a concurrent empty
    # destination directory even when a plain rename could replace it.
    many = work / "many"
    tests = many / "tests"
    tests.mkdir(parents=True)
    lib = many / "helper.c100"
    lib.write_bytes(shared)
    for i in range(128):
        (tests / f"{i:03}.c100").write_text(a.read_text())
    target = work / "candidate"
    # Stopping the launcher can leave its current compiler child
    # running. Publish a complete new module atomically so this tests
    # stale locks, independent of a partial read during file truncation.
    replacement = work / "edited import"
    replacement.write_bytes(shared.replace(b"42", b"43"))
    paused_build(many, target, lambda: replacement.replace(lib), changed_import=True)
    assert not target.exists()
    paused_build(many, target, lambda: (tests / "000.c100").write_text(a.read_text() + " "))
    assert not target.exists()
    paused_build(many, target, lambda: (tests / "new.c100").write_text(a.read_text()))
    assert not target.exists()
    paused_build(many, target, target.mkdir)
    assert target.is_dir() and not list(target.iterdir())

    for fixture, args in [("project", ()), ("async_project", ("--async", "verify", "--input-hex", "0200ff"))]:
        example = ROOT / "examples" / fixture
        locks = work / f"{fixture}.locks"
        run("lock", "--project", example, "-o", locks)
        run("lock", "--project", example, "--verify", locks)
        summary = "0 failed, 0 errors" if opts.standalone else "0 failures"
        assert summary in run("test", "--project", example, "--locked", locks, *args).stdout
    clean()

print("Offline project lock planning, verification, atomic publication and concurrent edits passed")
