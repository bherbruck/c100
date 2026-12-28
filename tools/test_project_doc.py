"""Installed project API generation, checked declarations and atomic output."""
import ctypes
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve(strict=True)


def run(*args, status=0):
    proc = subprocess.run([driver, *args], capture_output=True, text=True,
                          timeout=45, cwd=work, env=offline)
    assert proc.returncode == status, (args, proc.returncode, proc.stdout[:300], proc.stderr[:500])
    if status:
        assert proc.stderr and not proc.stdout, proc
    else:
        assert not proc.stderr, proc
    return proc.stdout if not status else proc.stderr


def image():
    return {f.relative_to(work): (f.stat().st_mtime_ns, f.read_bytes()) if f.is_file() else None
            for f in work.rglob("*")}


def change_during_check(late, change):
    # IN_OPEN on the last root is a barrier after earlier roots have been
    # processed. A long final signature comment leaves time to stop safely
    # while the child is still staging its private document.
    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.inotify_init1(os.O_CLOEXEC)
    assert fd >= 0
    try:
        assert libc.inotify_add_watch(fd, os.fsencode(late), 0x20) >= 0
        with subprocess.Popen([driver, *locked], cwd=work, env=offline, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as proc:
            try:
                assert select.select([fd], [], [], 30)[0]
                proc.send_signal(signal.SIGSTOP)
                _, state = os.waitpid(proc.pid, os.WUNTRACED)
                assert os.WIFSTOPPED(state)
                before = change.read_bytes() if change.exists() else None
                change.write_bytes(b"module changed;\n")
                proc.send_signal(signal.SIGCONT)
                out, err = proc.communicate(timeout=45)
                assert proc.returncode == 2 and not out and b"incomplete" in err, (
                    proc.returncode, out[:100], err[:300])
                if before is None:
                    change.unlink()
                else:
                    change.write_bytes(before)
            finally:
                if proc.poll() is None:
                    proc.kill()
    finally:
        os.close(fd)


with tempfile.TemporaryDirectory(prefix='doc "checked" ') as tmp:
    work = Path(tmp)
    install = work / "installed"
    (install / "build").mkdir(parents=True)
    (install / "tools").mkdir()
    driver = Path(shutil.copy2(CC, install / "build/c100"))
    planner = Path(shutil.copy2(ROOT / "tools/accept.c100", install / "tools"))
    renderer = Path(shutil.copy2(ROOT / "tools/doc.c100", install / "tools"))
    shutil.copytree(ROOT / "std", install / "std")
    hook = work / "clang"
    hook.write_text("#!/bin/sh\n: > invoked\nexit 2\n")
    hook.chmod(0o755)
    offline = dict(os.environ, PATH="", C100_CLANG=str(hook), TMPDIR="/unavailable")
    assert "doc --project DIR [--locked LOCKDIR]" in run("--help")
    example = run("doc", "--project", ROOT / "examples/project")
    assert example.startswith("# Project API\n\n## tests.range_boundary\n")
    assert example.count("\n## ") == 3 and example.count("\n### ") == 1, example
    assert "### remaining\n" in example and "### distance" not in example
    assert "## support.limits\n" in example and "tests/range.c100" in example
    assert "No public functions." in run("doc", "--project", ROOT / "examples/async_project")

    root = work / "project $(touch invoked)"
    tests = root / "tests"
    pins = work / "test pins"
    args = ("doc", "--project", root.name)
    locked = (*args, "--locked", pins.name)
    for bad in (args[:2], (*args[:2], ""), args, (*args, "--locked"), (*args, "--locked", ""),
                (*args, "--json"), (*args, "--stage", "1"), (*locked, "--locked", pins)):
        run(*bad, status=2)
    tests.mkdir(parents=True)
    (tests / "nested").mkdir()
    (tests / "nested/ignored.c100").write_text("invalid")
    (root / "unused.c100").write_text("invalid")
    shutil.copy2(hook, tests / "doc.sh")
    assert "no .c100" in run(*args, status=2)
    first = tests / "a `$(touch invoked)`.c100"
    first.write_text("module suite;")
    empty = f"# Project API\n\n## suite\n\n    tests/{first.name}\n\nNo public functions.\n"
    assert run(*args) == empty
    first.write_text("module suite;\n// private comment\ni32 hidden(){return 1;}\n")
    assert run(*args) == empty
    assert "## hidden" in run("doc", first)  # single-file behavior

    # Identical module names from different roots retain distinct paths.
    # One imported file is itself a root, also under a hard link.
    shared = tests / "shared.c100"
    shared.write_text("module tests.shared;\n// Shared function.\npub i32 one(){return 1;}\n")
    os.link(shared, tests / "copy.c100")
    dep = root / "dep.c100"
    dep.write_text("""module dep;
import std.math;

enum Trouble { small, large };
// A private detail.
i32 hidden(){return 3;}
// Template π.
pub T identity<T>(T value){return value;}
// Checked operation.
pub Result<i32,Trouble> checked(i32 x){
    if (x < 0) { return Err(Trouble.small); }
    return Ok(math.clamp(x,0,100));
}
// Asynchronous operation.
pub async i32 delayed(){
    await yield_now();
    return hidden();
}
""")
    first.write_text("""module suite;
import dep;
import tests.shared;
// Public example.
pub i32 example(){return dep.identity::<i32>(shared.one());}
i32 main(){#check(false);return 1;}
""")
    second = tests / "b.c100"
    second.write_text("module suite;import tests.shared;import dep;\n"
                      "pub u8 inspect(){return dep.identity::<u8>(5);}\n")
    before = image()
    text = run(*args)
    assert image() == before
    assert text == run("doc", "--project", str(root) + "/")
    assert [s for s in text.splitlines() if s.startswith("## ")] == [
        "## suite", "## dep", "## tests.shared", "## suite"], text
    assert [s for s in text.splitlines() if s.startswith("### ")] == [
        "### example", "### identity", "### checked", "### delayed", "### one", "### inspect"], text
    assert text.count("# Project API") == 1
    for word in ("tests/shared.c100", "tests/b.c100", "Template π.", "Generic type parameters T",
                 "Error alternatives dep.Trouble.small, dep.Trouble.large", "Creation effects",
                 "Inferred poll effects", "Shared function.", "pub async i32 delayed()"):
        assert text.count(word) == 1, word
    for word in ("std.math", "hidden", "A private detail.", "main()", "copy.c100", str(root)):
        assert word not in text, word
    moved = work / "moved"
    shutil.copytree(root, moved)
    (moved / "tests/copy.c100").unlink()
    assert run("doc", "--project", moved) == text

    # No earlier Markdown may escape when a later source or lock fails.
    writer = Path(shutil.copy2(ROOT / "tools/lock.c100", install / "tools"))
    run("lock", "--project", root, "-o", pins)
    (pins / "extra").write_text("unrelated")
    assert run(*locked) == text
    pin = pins / (second.name + ".lock")
    original = pin.read_bytes()
    pin.write_bytes(original[:-1])
    assert "E0304" in run(*locked, status=1)
    pin.unlink()
    run(*locked, status=2)
    os.mkfifo(pin)
    run(*locked, status=2)
    pin.unlink()
    pin.write_bytes(original)
    late = tests / "z.c100"
    late.write_text("module broken; i32 fail(){return missing;}")
    assert "E0301" in run(*args, status=1)
    late.write_bytes(b"module bad;\xff")
    assert "E0001" in run(*args, status=1)
    late.unlink()
    late.symlink_to(first)
    run(*args, status=2)
    late.unlink()
    late.write_text("module late;\n// " + "a" * 65536 + "\npub i32 f(){return 0;}\n")
    run("lock", late, "--root", root, "-o", pins / (late.name + ".lock"))
    for target in [tests / "new.c100", dep, pin, first]:
        change_during_check(late, target)
    late.unlink()
    assert run(*locked) == text

    # A missing tool, skipped root or skipped public declaration never
    # produces a plausible-looking prefix or an incomplete success.
    original = planner.read_text()
    planner.write_text(original.replace("auto status = io_check(id);", "auto status = 0;"))
    run(*args, status=2)
    planner.write_text(original)
    original = renderer.read_text()
    renderer.write_text(original.replace("while (id < count)", "while (id + 1 < count)"))
    run(*args, status=2)
    renderer.write_text(original)
    writer.unlink()
    run(*locked, status=2)
    assert run(*args) == text
    renderer.unlink()
    run(*args, status=2)
    assert not (work / "invoked").exists()

print("Offline project API, checked public metadata, physical deduplication and atomic output passed")
