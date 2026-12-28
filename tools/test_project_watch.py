"""Entry updates must preserve the last accepted generation and step state."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve(strict=True)
HERE = ROOT / "tools"
LLVM = Path(sys.argv[2]).resolve(strict=True) if len(sys.argv) > 2 else None
OFFLINE = dict(os.environ, PATH="", C100_CLANG="/absent/clang")
RULE = "ordered-quotient-v1"
NAMES = ("midpoint", "third")
FUN = """#pure u32 midpoint(u32 a,u32 b)
#requires(a<=b) #ensures(a<=result && result<=b){return a+(b-a)/2;}
"""
SOURCE = ("module demo; import lib;\n" + FUN + FUN.replace("midpoint", "third").replace("/2", "/3") +
          "i32 tick(i32 n){return lib.inc(n)+0;} i32 main(){#check(false);return 0;}")
LIB = "module lib; pub i32 inc(i32 n){return n+1;}"


def write(file, text):
    tmp = file.with_name("replacement")
    if isinstance(text, bytes):
        tmp.write_bytes(text)
    else:
        tmp.write_text(text)
    tmp.replace(file)


def link(file, target):
    tmp = file.with_name("replacement")
    tmp.symlink_to(target)
    tmp.replace(file)


def run(*args, status=0):
    p = subprocess.run([driver, *args], cwd=work, env=OFFLINE, timeout=30, capture_output=True)
    assert p.returncode == status, (args, p.returncode, p.stdout, p.stderr)
    return p


@contextmanager
def watching(*args, env=OFFLINE):
    with tempfile.TemporaryFile() as errors, subprocess.Popen(
            [driver, "watch", "--project", str(root) + "//", *args], cwd=work, env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors, bufsize=0) as p:
        def event(rev, ok=True, **want):
            line = p.stdout.readline() if select.select([p.stdout], [], [], 45)[0] else b""
            if not line:
                errors.seek(0)
                raise AssertionError((rev, want, p.poll(), errors.read()[-1000:]))
            item = json.loads(line)
            for key, value in dict(ok=ok, revision=rev, **want).items():
                assert item.get(key) == value, (key, value, item)
            return item

        def quiet():
            if select.select([p.stdout], [], [], .12)[0]:
                errors.seek(0)
                raise AssertionError(("unexpected action or extra publication",
                                      os.read(p.stdout.fileno(), 4096), p.poll(), errors.read()[-1000:]))

        try:
            yield event, quiet
        finally:
            p.terminate()
            p.wait(timeout=10)


def exercise(native, llvm=False):
    dest = work / "preparing"
    dest.mkdir()
    (dest / "main.c100").write_text(SOURCE)
    (dest / "lib.c100").write_text(LIB)
    (dest / "tests").mkdir()
    (dest / "tests/broken.c100").write_text("invalid")
    hook = dest / "build.sh"
    hook.write_text("#!/bin/sh\n: > invoked\n")
    hook.chmod(0o755)
    locks = work / "reviewed pins"
    evidence = [work / (name + " proof") for name in NAMES]
    flags = []
    for name, artifact in zip(NAMES, evidence):
        run("prove", dest / "main.c100", "--certify", name, "-o", artifact)
        flags += ["--require-cert", name + "@" + RULE, artifact]
    proofs = [path.read_bytes() for path in evidence]
    mode = []
    env = OFFLINE
    marker = work / "late proof"
    late_lock = work / "late lock"
    late_entry = work / "late entry"
    backend = work / "trusted clang"
    if llvm:
        mode = ["--native", "--llvm-lib", LLVM]
        env = dict(os.environ, C100_CLANG="/absent/clang")
    elif native:
        mode = ["--native"]
        backend.write_text('#!/bin/sh\n"$REAL_CLANG" "$@" || exit $?\n'
                           'if [ -f "$MARK" ]; then mv "$MARK" "$PROOF"; fi\n'
                           'if [ -f "$LATE_LOCK" ]; then mv "$LATE_LOCK" "$LOCK"; fi\n'
                           'if [ -L "$LATE_ENTRY" ]; then mv "$LATE_ENTRY" "$ENTRY"; fi\n')
        backend.chmod(0o755)
        env = dict(os.environ, REAL_CLANG=os.environ.get("C100_CLANG", "clang"),
                   C100_CLANG=str(backend), MARK=str(marker), PROOF=str(evidence[1]),
                   LATE_LOCK=str(late_lock), LOCK=str(locks / "main.c100.lock"),
                   LATE_ENTRY=str(late_entry), ENTRY=str(root / "main.c100"))
    rev, state = 0, 0
    src = root / "main.c100"
    lib = root / "lib.c100"
    pin = locks / "main.c100.lock"
    with watching("--locked", str(locks) + "/", *flags, *mode, "--step", "tick",
                  env=env) as (event, quiet):
        def selected(item):
            if not rev:
                assert "activeCertificates" not in item, item
                return
            assert item["activeCertificates"] == [
                dict(function=n, requiredRule=RULE, scope="typed-ast", status="checked", revision=rev)
                for n in NAMES], item

        def reject(error="tool failure", **want):
            result = event(rev, False, error=error, **want)
            selected(result)
            return result

        def step(delta):
            nonlocal rev, state
            rev += 1
            state += delta
            result = event(rev)
            selected(result)
            assert ("native_emitted" in result) == native
            if native:
                assert result["native_backend"] == ("llvm" if llvm else "clang"), result
            event(rev, value=state)
            return result

        reject()  # Missing project directory.
        dest.rename(root)
        reject()  # Missing lock directory.
        run("lock", "--project", root, "--entry", "-o", locks)
        step(1)
        (root / "tests/broken.c100").write_text("still invalid")
        (root / "unused.c100").write_text("invalid")
        quiet()
        changed = SOURCE.replace("+0", "+2")
        write(src, changed)
        edit = step(3)
        assert edit["semantic_checked"] == 1 and edit["semantic_reused"] >= 3, edit
        if native:
            assert edit["native_emitted"] == 1 and not edit["native_full"], edit
        write(src, "/*")
        assert reject("rejected")["diagnostics"]
        write(src, SOURCE.replace("i32 n", "i32 x").replace("inc(n)", "inc(x)"))
        reject("incompatible interface, restart required")
        write(src, changed)
        step(3)

        # An import edit and an editor replacement of the canonical lock.
        write(lib, LIB.replace("+1", "+4"))
        assert reject("rejected")["diagnostics"][0]["code"] == "E0304"
        run("lock", src, "--root", root, "-o", pin)
        step(6)
        canonical = pin.read_bytes()
        pin.unlink()
        reject()
        write(pin, "not a lock")
        assert reject("rejected")["diagnostics"][0]["code"] == "E0304"
        write(pin, canonical)
        step(6)

        # An unchanged artifact cannot justify a different function body.
        write(src, changed.replace("/2", "/4"))
        reject("certificate rejected", failedCertificate=NAMES[0])
        write(src, changed)
        step(6)
        write(evidence[1], proofs[0])
        reject("certificate rejected", failedCertificate=NAMES[1])
        evidence[1].unlink()
        reject("certificate tool failure", failedCertificate=NAMES[1])
        write(evidence[1], proofs[1])
        step(6)

        # A linked entry/lock with identical bytes still cannot be trusted.
        for file in (src, pin):
            copy = work / "copy"
            copy.write_bytes(file.read_bytes())
            link(file, copy)
            reject()
            write(file, copy.read_bytes())
            step(6)

        # Retire the old directory, then replace a bad symlink and recover.
        for folder in (root, locks):
            backup = work / "old"
            folder.rename(backup)
            reject()
            link(folder, backup)
            reject()
            folder.unlink()
            reject()
            backup.rename(folder)
            step(6)
        for tool in ("accept.c100", "lock.c100", "cert.c100"):
            path = install / "tools" / tool
            path.unlink()
            if tool == "cert.c100":
                reject("certificate tool failure", failedCertificate=NAMES[0])
            else:
                reject()
            write(path, (HERE / tool).read_bytes())
            step(6)
        if native and not llvm:
            # A valid link finishes after evidence has changed. Reject
            # both the stale image and the queued invalid candidate.
            marker.write_bytes(proofs[0])
            write(src, SOURCE)
            reject("stale inputs")
            reject("certificate rejected", failedCertificate=NAMES[1])
            write(evidence[1], proofs[1])
            step(4)
            late_lock.write_bytes(b"bad")
            write(src, changed)
            reject("stale inputs")
            assert reject("rejected")["diagnostics"][0]["code"] == "E0304"
            write(pin, canonical)
            step(6)
            copy = work / "entry copy"
            copy.write_text(SOURCE)
            late_entry.symlink_to(copy)
            write(src, SOURCE)
            reject("stale inputs")
            reject()
            write(src, SOURCE)
            step(4)
        quiet()
        assert not (work / "invoked").exists()
    shutil.rmtree(root)
    shutil.rmtree(locks)


with tempfile.TemporaryDirectory(prefix="watch project $ ") as tmp:
    work = Path(tmp)
    install = work / "installed"
    (install / "build").mkdir(parents=True)
    (install / "tools").mkdir()
    driver = Path(shutil.copy2(CC, install / "build/c100"))
    shutil.copy2(CC.parent / "shared.o", install / "build")
    for tool in ("accept.c100", "lock.c100", "cert.c100", "derive.c100"):
        shutil.copy2(HERE / tool, install / "tools")
    root = work / "app $(touch invoked)"
    for args in ((), ("",), (root, "--json"), (root, "--root", work), (root, "--entry"),
                 (root, "--locked", ""), (root, "--call", "main", "--locked", work),
                 (root, "--require-cert", "x@invalid", "proof"), (root, "--derive-cert", "main"),
                 (root, "--host", work), (root, "--call"), (root, "--step", "tick", "1")):
        run("watch", "--project", *args, status=2)
    for native in (False, True):
        exercise(native)
    if LLVM:
        exercise(True, llvm=True)

    root.mkdir()
    src = root / "main.c100"
    src.write_text("module demo; " + FUN + " i32 main(){return 0;}")
    with watching("--require-cert", "midpoint@branch-selection-v1", work / "midpoint proof",
                  "--call", "main") as (read, quiet):
        read(0, False, error="certificate rejected", failedCertificate="midpoint")
        quiet()
    src.write_text("module demo; i32 f(){return 7;}")
    with watching("--extend", "--call", "f") as (read, quiet):
        assert read(0, False, error="rejected")["diagnostics"]
        initial = "module demo; i32 f(){return 7;} i32 main(){return 0;}"
        write(src, initial)
        read(1)
        read(1, value=7)
        write(src, initial.replace("return 7;", "return helper();") + " i32 helper(){return 42;}")
        read(2)
        read(2, value=42)
        write(src, initial)
        read(2, False, error="incompatible interface, restart required")
        quiet()
print("Project watch passed entry recovery, locked imports, proof requirements and native rollback")
