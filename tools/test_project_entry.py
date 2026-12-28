"""Offline entry planning, pinned project runs and guarded native publication."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve(strict=True)


def run(*args, status=0, env=None):
    p = subprocess.run([driver, *args], cwd=work, env=offline if env is None else env,
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == status, (args, p.returncode, p.stdout, p.stderr)
    if status in (1, 2):
        assert not p.stdout and p.stderr, p
    if status == 0:
        assert not p.stderr, p
    return p


def execute(code):
    p = subprocess.run([output], cwd=work, env=offline, capture_output=True, text=True, timeout=15)
    assert p.returncode == code and not p.stdout, p
    return p.stderr


with tempfile.TemporaryDirectory(prefix='entry "$ offline" ') as tmp:
    work = Path(tmp)
    install = work / "toolchain"
    (install / "build").mkdir(parents=True)
    (install / "tools").mkdir()
    driver = Path(shutil.copy2(CC, install / "build/c100"))
    planner = Path(shutil.copy2(ROOT / "tools/accept.c100", install / "tools"))
    shutil.copy2(ROOT / "tools/lock.c100", install / "tools")
    shutil.copy2(CC.parent / "runtime.o", install / "build")
    shutil.copytree(ROOT / "std", install / "std")
    sentinel = work / "invoked"
    hook = work / "clang"
    hook.write_text("#!/bin/sh\n: > invoked\nexit 2\n")
    hook.chmod(0o755)
    offline = dict(os.environ, PATH="", C100_CLANG=str(hook), TMPDIR="/unavailable")
    help_text = run("--help").stdout
    assert "run --project DIR" in help_text and "build --project DIR" in help_text
    run("run", "--project", ROOT / "examples/project")

    root = work / "tree $(touch invoked)"
    root.mkdir()
    entry = root / "main.c100"
    leaf = root / "leaf.c100"
    pins = root / "entry locks"
    lock = pins / "main.c100.lock"
    output = root / "-out $(touch invoked)"
    create = ("lock", "--project", root.name, "--entry", "-o", pins)
    verify = ("lock", "--project", root.name, "--verify", pins, "--entry")
    command = ("run", "--project", root.name)
    build = ("build", "--project", root.name)
    locked = ("--locked", pins)
    for bad in [command[:2], (*command[:2], ""), command, (*command, "--print-result", "--print-result"),
                (*command, "--opt", "2"), (*command, "--root", root), (*command, "--locked", ""),
                (*command, "--async", "task"), (*command, *locked, *locked),
                build, (*build, "-o"), (*build, "-o", ""), (*build, "-o", output, "-o", output),
                (*build, "-o", output, "--opt", "1"), (*build, "-o", output, "--opt", "2", "--opt", "0"),
                (*build, "-o", output, "--host", hook), (*build, "-o", output, "--shared"),
                (*create, "--entry"), create, (*build, "-o", output)]:
        run(*bad, status=2)
    assert not pins.exists() and not output.exists()
    for item in (root, entry):
        alias = work / "linked"
        alias.symlink_to(item)
        run("run", "--project", str(alias) + "///", status=2)
        alias.unlink()
    for prepare in (entry.mkdir, lambda: os.mkfifo(entry), lambda: entry.symlink_to(hook)):
        prepare()
        run(*command, status=2)
        run(*create, status=2)
        run(*build, "-o", output, status=2)
        entry.rmdir() if entry.is_dir() else entry.unlink()
    for invalid in (b"module x;", b"module x; i32 main(i32 a){return a;}", b"module app;\xff",
                    b"module app; #terminates i32 main() #ensures(result==1){return 0;}"):
        entry.write_bytes(invalid)
        ordinary = run("run", Path(root.name) / entry.name, "--root", root.name, status=1)
        assert run(*command, status=1).stderr == ordinary.stderr
        run(*build, "-o", output, status=1)
        run(*create, status=1)
        assert not pins.exists() and not output.exists()

    main = "module demo; import lib; import std.math; i32 main(){return math.clamp(lib.get(),0,1000);}"
    value = "module leaf; pub i32 get(){return 298;}"
    entry.write_text(main)
    leaf.write_text(value)
    lib = root / "lib.c100"
    lib.write_text("module lib; import leaf; pub i32 get(){return leaf.get();}")
    (root / "unrelated.c100").write_text("invalid")
    shutil.copy2(hook, root / "build.sh")
    run(*command, status=42)
    assert "Published 1" in run(*create).stdout
    assert "Verified 1" in run(*verify).stdout
    assert list(pins.iterdir()) == [lock]
    run("lock", entry, "--root", root, "-o", "reference.lock")
    canonical = lock.read_bytes()
    assert canonical == (work / "reference.lock").read_bytes()
    run(*create, status=2)
    assert run(*command, "--print-result", *locked).stdout == "298\n"
    native = dict(os.environ)
    for opt in ("0", "2"):
        run(*build, *locked, "--opt", opt, "-o", output, env=native)
        assert not execute(42)
    original = output.read_bytes()

    # A broken test inventory cannot change entry selection or the lock set.
    (root / "tests").mkdir()
    (root / "tests/main.c100").write_text("invalid")
    run(*verify)
    run(*command, *locked, status=42)
    run("lock", "--project", root, "-o", work / "tests", status=1)
    extra = pins / "extra"
    extra.touch()
    run(*verify, status=2)
    extra.unlink()
    leaf.write_text(value + "\n")
    for args in (verify, (*command, *locked), (*build, *locked, "-o", output)):
        assert "E0304" in run(*args, status=1).stderr
    leaf.write_text(value)
    lock.unlink()
    run(*command, *locked, status=2)
    lock.symlink_to(work / "reference.lock")
    run(*command, *locked, status=2)
    lock.unlink()
    lock.write_bytes(canonical)
    linked = work / "linked"
    linked.symlink_to(pins)
    run(*command, "--locked", str(linked) + "/", status=2)
    linked.unlink()

    # Outputs cannot overwrite graph or lock inputs, shadow std.* or
    # invalidate the lock directory. A backend must never be reached here.
    (root / "std").mkdir()
    shadow = root / "std/math.c100"
    for path in (entry, leaf, lib, lock, install / "std/math.c100", driver, planner,
                 install / "tools/lock.c100", install / "build/runtime.o"):
        for dest in (path, linked):
            if dest == linked:
                os.link(path, dest)
            run(*build, *locked, "-o", dest, status=2)
            if dest == linked:
                linked.unlink()
    linked.symlink_to(output)
    for dest in (linked, root, shadow, extra, work / "absent/bin", str(work / "dir") + "/"):
        run(*build, *locked, "-o", dest, status=2)
    linked.unlink()
    os.mkfifo(linked)
    run(*build, "-o", linked, status=2)
    linked.unlink()
    assert not sentinel.exists() and not shadow.exists() and output.read_bytes() == original

    # Simulate concurrent edits after IR generation. Produce an executable
    # in the private staging directory so the driver reaches publication.
    fake = work / "backend"
    fake.write_text('#!/bin/sh\ncp /bin/true "$3" || exit 1\nprintf " " >> "$EDIT"\n')
    fake.chmod(0o755)
    for path in (entry, leaf, lock, output):
        before = path.read_bytes()
        changed = dict(native, C100_CLANG=str(fake), EDIT=str(path))
        run(*build, *locked, "-o", output, env=changed, status=2)
        assert path.read_bytes() == before + b" "
        path.write_bytes(before)
        assert output.read_bytes() == original and not list(root.glob(".c100-*"))

    # Entry bodies are intentionally editable under the ordinary lock.
    entry.write_text(main.replace("math.clamp(lib.get(),0,1000)", "-1"))
    assert run(*command, *locked, "--print-result").stdout == "-1\n"
    entry.write_text(main.replace("return math", "#check(false);return math"))
    run(*verify)
    trap = run(*command, *locked, status=101).stderr
    assert trap.startswith("T") and " at [" in trap
    run(*build, *locked, "-o", output, env=native)
    assert execute(101) == trap

    # A damaged planner cannot claim success without selecting the entry.
    planner.write_text(planner.read_text().replace("return io_case(0, 9, 0) == 0;", "return true;"))
    run(*command, status=2)
    run(*verify, status=2)
    run(*build, "-o", output, status=2)
    assert not sentinel.exists()
print("Project entry planning, offline locks, checked runs and guarded native builds passed")
