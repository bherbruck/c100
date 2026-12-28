"""Exercise the opt-in persistent cache through independent driver processes."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = shutil.which(os.environ.get("C100_CLANG", "clang"))
assert CLANG
WRAPPER = r'''
import os, pathlib, subprocess, sys
root = pathlib.Path(__file__).parent
with (root / "log").open("a") as log:
    print("called", file=log)
action = (root / "action").read_text()
args = sys.argv[1:]
out = pathlib.Path(args[args.index("-o") + 1])
if action == "fail":
    out.write_bytes(b"partial")
    sys.exit(42)
if action == "bad":
    out.write_bytes(b"not a native executable")
    out.chmod(0o700)
    sys.exit(0)
if action == "link":
    out.symlink_to(root / "driver")
    sys.exit(0)
result = subprocess.run([os.environ["REAL_CLANG"], *args], timeout=20)
if action == "change":
    with (root / "runtime.o").open("ab") as f:
        f.write(b"changed")
sys.exit(result.returncode)
# version 1
'''


def run(*args, status=0, env=None):
    p = subprocess.run(args, cwd=work, env=env, timeout=45, capture_output=True, text=True)
    assert p.returncode == status, (args, p.returncode, p.stderr[:500], p.stdout[:500])
    return p


def build(target, *, opt="0", status=0, directory=None, source=None, extra=(), **settings):
    return run(driver, "build", source or src, "-o", target, "--opt", opt,
               "--cache", cache if directory is None else directory, *extra,
               status=status, env=dict(env, **settings))


def calls():
    return log.read_text().count("called") if log.exists() else 0


def entries():
    return set(space.glob("*.bin"))


def cached(target, want=42, **kwargs):
    before = calls()
    build(target, **kwargs)
    assert calls() == before
    run(target, status=want)


def cold(target, want=42, **kwargs):
    before = calls()
    build(target, **kwargs)
    assert calls() == before + 1
    run(target, status=want)


def replace_same_time(path, data):
    old = path.stat()
    path.write_bytes(data)
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))


def identity():
    cold(out)
    assert len(entries()) == 1
    first, = entries()
    pristine = out.read_bytes()
    assert b"private-env-marker" not in first.read_bytes()
    assert not (first.stat().st_mode & 0o177)
    # A hit launches no process, even a version probe. No output aliases the cache.
    action.write_text("fail")
    out.write_bytes(b"edited by another build")
    cached(out)
    assert out.read_bytes() == pristine
    cached(other, UNRELATED="unrelated")
    assert not out.samefile(other)
    action.write_text("")
    cached(out, directory=str(cache) + "/")
    cold(out, opt="2")
    cached(other, opt="2")
    original = dep.read_bytes()
    known = entries()
    replace_same_time(dep, original.replace(b"42", b"37"))
    cold(out, want=37)
    changed, = entries() - known
    cached(other, want=37)
    replace_same_time(dep, original)
    cached(out)
    # Appending a comment does not move any trap spans in the generated IR.
    src.write_text(src.read_text() + " // same IR")
    cached(out)
    # Simulate a candidate-index collision with another valid record.
    first.write_bytes(changed.read_bytes())
    cold(out)
    assert out.read_bytes() == pristine
    original = runtime.read_bytes()
    for suffix in (b"A", b"B"):
        replace_same_time(runtime, original + suffix)
        cold(out)
        cached(other)
    replace_same_time(runtime, original)
    cached(out)
    cold(out, C100_CACHE_TOOLCHAIN="sysroot 2")
    cached(other, C100_CACHE_TOOLCHAIN="sysroot 2")
    cold(out, PATH=str(work) + os.pathsep + env["PATH"])
    cold(out, C100_CLANG=backend.name)
    cached(other, C100_CLANG=backend.name)
    known = entries()
    replace_same_time(backend, backend.read_bytes().replace(b"version 1", b"version 2"))
    cold(out)
    cached(other)
    selected, = entries() - known
    return selected


def corruption(slot):
    image = slot.read_bytes()
    for broken in (image[:17], image[:-1], image + b"x",
                   bytes([image[0] ^ 1]) + image[1:], image[:-1] + bytes([image[-1] ^ 1])):
        slot.write_bytes(broken)
        cold(out)
        cached(other)
    original = slot.read_bytes()
    slot.unlink()
    sentinel = work / "sentinel"
    sentinel.write_bytes(b"unrelated")
    slot.symlink_to(sentinel)
    build(out, status=2)
    assert sentinel.read_bytes() == b"unrelated" and slot.is_symlink()
    slot.unlink()
    os.mkfifo(slot)
    build(out, status=2)
    slot.unlink()
    slot.write_bytes(original)
    slot.chmod(0o600)
    cached(out)
    build(slot, status=2)
    assert slot.read_bytes() == original


def failures():
    keep = out.read_bytes()
    prior = {p: p.read_bytes() for p in entries()}
    previous = src.read_text()
    src.write_text("module app; i32 main() { return unknown; }")
    before = calls()
    build(out, status=1)
    assert calls() == before
    src.write_text(previous)
    build(dep, status=2)
    for reserved in (runtime, driver, backend):
        build(reserved, status=2)
    build(out, CCC_OVERRIDE_OPTIONS="+-O1", status=2)
    build(out, C100_CLANG="/no/such/clang", status=2)
    for extra in (("--shared",), ("--freestanding",), ("--host", "host.c"),
                  ("--async", "entry"), ("--cache", str(cache))):
        build(out, extra=extra, status=2)
    build(out, directory="", status=2)
    conflict = work / "conflict"
    build(conflict, directory=conflict, status=2)
    assert not conflict.exists()
    run(driver, "build", src, "-o", out, "--cache", status=2)
    run(driver, "check", src, "--cache", cache, status=2)
    task = work / "task.c100"
    task.write_text("module tasks; async i32 later(){return 1;} i32 main(){return 0;}")
    build(out, source=task, status=2)
    alias = work / "alias"
    alias.symlink_to(cache)
    build(out, directory=alias, status=2)
    build(out, directory=src, status=2)
    unsafe = work / "writable"
    unsafe.mkdir()
    unsafe.chmod(0o777)
    build(out, directory=unsafe, status=2)
    assert calls() == before
    # Clang may fail, claim success with a bogus file, or race a runtime update.
    old_runtime = runtime.read_bytes()
    for mode in ("fail", "bad", "link", "change"):
        action.write_text(mode)
        build(out, status=2, C100_CACHE_TOOLCHAIN="broken")
        assert out.read_bytes() == keep
        runtime.write_bytes(old_runtime)
    action.write_text("")
    # A failed destination rename must not install a candidate.
    target = work / "directory"
    target.mkdir()
    build(target, status=2, C100_CACHE_TOOLCHAIN="new")
    build(target, status=2)
    assert prior == {p: p.read_bytes() for p in entries()}
    assert out.read_bytes() == keep and target.is_dir()
    assert not list(space.glob(".pending-*")) and not list(work.glob(".c100-*"))
    cached(out)


def simultaneous():
    directory = work / "concurrent"
    targets = [work / f"parallel-{i % 4}" for i in range(12)]
    before = calls()
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda p: build(p, directory=directory), targets))
    assert calls() == before + 1
    for target in set(targets):
        run(target, status=42)
    assert len(list(directory.rglob("*.bin"))) == 1
    assert not list(directory.rglob(".pending-*"))
    assert not list(work.glob(".c100-*"))


with tempfile.TemporaryDirectory(prefix="cache ; $() ") as folder:
    work = Path(folder)
    driver = work / "driver"
    runtime = work / "runtime.o"
    shutil.copy2(CC, driver)
    shutil.copy2(CC.parent / "runtime.o", runtime)
    backend = work / "compiler with spaces"
    backend.write_text("#!" + sys.executable + "\n" + WRAPPER)
    backend.chmod(0o700)
    cache = work / 'cache "$1" ☀'
    space = cache / "c100-native-v1"
    action, log = work / "action", work / "log"
    action.write_text("")
    env = dict(os.environ, C100_CLANG=str(backend), REAL_CLANG=str(Path(CLANG).absolute()),
               UNRELATED="private-env-marker", PATH=str(work) + os.pathsep + os.environ["PATH"])
    out, other = work / 'result "$;"', work / "alternate"
    src, dep = work / "app.c100", work / "dep.c100"
    dep.write_text("module dep; pub i32 value(){return 42;}")
    src.write_text("module app; import dep; i32 main(){return dep.value();}")
    corruption(identity())
    failures()
    simultaneous()
    before = calls()
    run(driver, "build", src, "-o", other, env=env)
    assert calls() == before + 1
    run(other, status=42)
print("Persistent native cache identity, corruption, concurrency and transaction checks passed")
