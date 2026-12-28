"""Check standalone seed locks against stage zero, without a driver in the installation."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
ZERO = BUILD / "c100"
OFFLINE = dict(os.environ, PATH="", C100_CLANG="/missing/clang")
APP = """module demo . main;
import lib /* comment */ . left;
import lib.right;
import std.math;
i32 main() { return math.clamp(left.value() + right.value(), 0, 99); }
"""
SHARED = (" // α 🚀\r\nmodule shared; pub i32 answer() { return 21; }\r\n" + " " * 10000).encode()


def run(*args, status=0, env=OFFLINE):
    p = subprocess.run(args, cwd=work, capture_output=True, env=env, timeout=20)
    assert p.returncode == status, (args, p.returncode, p.stdout[:512], p.stderr[:512])
    return p


def compare(status):
    args = ("check", src, *locked, "--json")
    ref = run(ZERO, *args, status=status)
    info = json.loads(ref.stdout)
    if status == 1:
        assert info["diagnostics"][0]["code"] == "E0304", info
    for stage in stages:
        check = run(stage, *args, status=status)
        assert (json.loads(check.stdout), check.stderr) == (info, ref.stderr), (stage, check, ref)


with tempfile.TemporaryDirectory(dir=BUILD, prefix='seed "locks" ') as td:
    work = Path(td)
    install = work / "standalone"
    (install / "build").mkdir(parents=True)
    (install / "compiler").mkdir()
    shutil.copy2(ROOT / "compiler/seed_rt.h", install / "compiler")
    shutil.copytree(ROOT / "std", install / "std")
    stages = [Path(shutil.copy2(BUILD / f"stage{i}", install / "build")) for i in range(1, 4)]
    assert not (install / "build/c100").exists()
    path = work / "linker"
    path.mkdir()
    for tool in ("ld", "as"):
        (path / tool).symlink_to(shutil.which(tool))
    clang = shutil.which(os.environ.get("C100_CLANG", "clang"))
    assert clang
    native = dict(os.environ, PATH=str(path), C100_CLANG=str(Path(clang).absolute()))

    project = work / "project"
    (project / "lib").mkdir(parents=True)
    src = work / "main file.c100"
    src.write_text(APP)
    dep = project / "shared.c100"
    dep.write_bytes(SHARED)
    for side in ("left", "right"):
        (project / f"lib/{side}.c100").write_text(
            f"module lib.{side}; import shared; pub i32 value() {{ return shared.answer(); }}")
    pin = work / "app.lock"
    out = work / "app"
    root = ("--root", project)
    locked = (*root, "--locked", pin)
    run(ZERO, "lock", src, *root, "-o", pin)
    ref = pin.read_bytes()
    assert ref.count(SHARED) == 1
    compare(0)
    for stage in stages:
        pin.unlink()
        run(stage, "lock", src, *root, "-o", pin)
        assert pin.read_bytes() == ref
        assert run(stage, "emit-c", src, *locked).stdout == run(stage, "emit-c", src, *root).stdout
        for opt in ("0", "2"):
            run(stage, "build", src, *locked, "--opt", opt, "-o", out, env=native)
            run(out, status=42)
        # Never allow the output to replace the very lock it just checked.
        run(stage, "build", src, *locked, "-o", pin, env=native, status=2)
        assert pin.read_bytes() == ref
        for invalid in [("tokens", src, *locked), ("check", src, *locked, "--locked", pin),
                        ("build", src, *locked, "--host", "bootstrap/host.c", "-o", out),
                        ("lock", src, *locked, "-o", pin), ("lock", src), ("check", src, "--locked", "")]:
            run(stage, *invalid, status=2)

    src.write_text(APP.replace("99", "98").replace(" /* comment */ . ", "."))
    compare(0)
    src.write_text(APP.replace("lib /* comment */ . left;\nimport lib.right;", "lib.right;\nimport lib.left;"))
    compare(1)
    src.write_text(APP.replace("demo . main", "changed"))
    compare(1)
    src.write_text(APP.replace("import lib.right;", "").replace("right.value()", "21"))
    compare(1)
    src.write_text(APP)
    dep.write_bytes(SHARED[:-1] + b"\n")
    compare(1)
    old = out.read_bytes()
    diagnostic = run(ZERO, "check", src, *locked, status=1).stderr
    for stage in stages:
        assert run(stage, "check", src, *locked, status=1).stderr == diagnostic
        assert not run(stage, "emit-c", src, *locked, status=1).stdout
        run(stage, "build", src, *locked, "-o", out, status=1)
        assert out.read_bytes() == old
    dep.write_bytes(SHARED)
    math = install / "std/math.c100"
    math.write_bytes(math.read_bytes() + b"\n")
    for stage in stages:
        assert b"E0304" in run(stage, "check", src, *locked, status=1).stderr
    shutil.copy2(ROOT / "std/math.c100", math)

    for bad in (b"", ref[:-1], ref + b"\0", b"X" + ref[1:], ref.replace(b"ABI=", b"ABI=9"),
                ref.replace(b"effects=", b"effects=9"), ref.replace(b"x86_64", b"aarch64")):
        pin.write_bytes(bad)
        compare(1)
    pin.unlink()
    compare(2)
    os.mkfifo(pin)
    compare(2)
    pin.unlink()
    pin.symlink_to(out)
    compare(2)
    alias = work / "dep alias"
    os.link(dep, alias)
    for stage in stages:
        for unsafe in (src, dep, pin, alias, project):
            run(stage, "lock", src, *root, "-o", unsafe, status=2)
    assert pin.is_symlink() and out.read_bytes() == old
    assert dep.read_bytes() == SHARED and src.read_text() == APP
    pin.unlink()
    pin.write_bytes(ref)
    src.write_text(APP.replace("math.clamp", "invalid"))
    for stage in stages:
        run(stage, "lock", src, *root, "-o", pin, status=1)
        assert pin.read_bytes() == ref
    src.write_text(APP)

    # A library need not have main. Competing writers must leave one complete lock.
    library = work / "library.lock"
    run(ZERO, "lock", dep, "-o", library)
    for stage in stages:
        run(stage, "check", dep, "--locked", library)
        run(stage, "lock", dep, "-o", pin)
        assert pin.read_bytes() == library.read_bytes()
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [pool.submit(run, stage, "lock", entry, *root, "-o", pin)
                for stage in stages for entry in (src, dep)]
        for job in jobs:
            job.result()
            assert pin.read_bytes() in (ref, library.read_bytes())
    assert not list(work.glob("*.tmp.*"))

print("Standalone stage locks, exact graph parity, publication and offline native builds passed")
