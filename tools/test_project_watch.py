"""Entry updates must preserve the last accepted generation and step state."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("compiler", nargs="?", type=Path)
parser.add_argument("llvm", nargs="?", type=Path)
parser.add_argument("--standalone", action="store_true")
options = parser.parse_args()
STANDALONE = options.standalone
default = ROOT / ("build/c100-ir-linux-x86_64/bin/c100" if STANDALONE else "build/c100")
CC = (options.compiler or default).resolve(strict=True)
HERE = ROOT / "tools"
LLVM = options.llvm.resolve(strict=True) if options.llvm else None
if LLVM and STANDALONE:
    parser.error("LLVM libraries apply to hosted watches only")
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
    env = os.environ if STANDALONE and args[0] in ("prove", "lock") else OFFLINE
    p = subprocess.run([driver, *args], cwd=work, env=env, timeout=30, capture_output=True)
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


def test_linker(swaps):
    # The installed backend executes pinned ELF files with no environment,
    # so a script cannot interpose. Assemble a Linux x86-64 test shim using
    # the same LLVM tools. Its only jobs are rename(2) (absent markers
    # are harmless) and execve(2) of ld with the original arguments.
    from test_seed_native import tool_env
    env = tool_env()
    ld = env["C100_LD"]
    paths = [ld]
    code = [".text", ".globl _start", "_start:"]
    for marker, dest in swaps:
        i = len(paths)
        paths.extend((marker, dest))
        code += [f"lea path{i}(%rip), %rdi", f"lea path{i+1}(%rip), %rsi", "mov $82, %eax", "syscall"]
    code += ["lea path0(%rip), %rdi", "lea 8(%rsp), %rsi", "xor %edx, %edx", "mov $59, %eax",
             "syscall", "ud2", ".section .rodata"]
    for i, path in enumerate(paths):
        code.append(f"path{i}: .byte " + ",".join(map(str, os.fsencode(path))) + ",0")
    shim = work / "test linker"
    obj = work / "test linker.o"
    ir = '\n'.join(f'module asm "{line}"' for line in code) + '\n'
    subprocess.run([env["C100_LLC"], "-filetype=obj", "-o", obj, "-"], check=True,
                   input=ir.encode(), env=env, timeout=15)
    subprocess.run([ld, "-static", "-o", shim, obj], env=env, check=True, timeout=15)
    return ["--native", env["C100_LLC"], shim]


def installed_watch(native):
    locks = work / "reviewed pins"
    next_locks = work / "new pins"
    pin = locks / "main.c100.lock"
    src, lib = root / "main.c100", root / "lib.c100"
    root.mkdir()
    # Directory grants are mandatory at startup. Their contents can arrive
    # later, without opening a different directory or granting write access.
    run("watch", "--project", root, "--locked", locks, status=2)
    locks.mkdir()
    (root / "tests").mkdir()
    (root / "tests/broken.c100").write_text("invalid")
    hook = root / "build.sh"
    hook.write_text("#!/bin/sh\n: > invoked\n")
    hook.chmod(0o755)
    lib.write_text(LIB)
    src.write_text(SOURCE)
    proofs = [work / (name + " proof") for name in NAMES]
    flags = []
    for name, proof in zip(NAMES, proofs):
        run("prove", src, "--certify", name, "-o", proof)
        flags += ["--require-cert", name + "@" + RULE, proof]
    # One required proof per installed watch. Test both exact selections,
    # and ensure a second request is never ignored.
    run("watch", "--project", root, *flags, status=2)
    policy = flags[3:] if native else flags[:3]
    evidence = policy[-1]
    valid = evidence.read_bytes()
    invalid = (proofs[0] if native else proofs[1]).read_bytes()
    src.unlink()
    targets = [evidence, pin, src, lib]
    markers = [work / ("late " + target.name) for target in targets]
    mode = test_linker(zip(markers, targets)) if native else []
    rev = state = 0
    with watching("--locked", locks, *policy, *mode, "--step", "tick") as (event, quiet):
        def step(delta):
            nonlocal rev, state
            rev += 1
            state += delta
            result = event(rev, diagnostics=[], semantic_checked=5, semantic_reused=0, proof_reused=0)
            assert ("native_emitted" in result) == native, result
            if native:
                assert result["native"] and result["native_emitted"] + result["native_reused"] == 5, result
            event(rev, value=state)
            return result

        def reject(code):
            result = event(rev, False)
            assert result["diagnostics"][0]["code"] == code, result

        def relock():
            run("lock", "--project", root, "--entry", "-o", next_locks)
            (next_locks / pin.name).replace(pin)
            next_locks.rmdir()

        event(0, False, error="source unavailable")
        write(src, SOURCE)
        reject("E0304")
        relock()
        step(1)
        write(root / "tests/broken.c100", "still invalid")
        write(root / "unused.c100", "invalid")
        quiet()
        changed = SOURCE.replace("+0", "+2")
        write(src, changed)
        edit = step(3)
        if native:
            assert edit["native_emitted"] == 1, edit
        write(src, "/*")
        assert event(rev, False)["diagnostics"]
        write(src, SOURCE.replace("i32 n", "i32 x").replace("inc(n)", "inc(x)"))
        event(rev, False, error="incompatible interface")
        write(src, changed)
        step(3)
        write(lib, LIB.replace("+1", "+4"))
        reject("E0304")
        relock()
        step(6)
        canonical = pin.read_bytes()
        pin.unlink()
        reject("E0304")
        write(pin, "not a lock")
        reject("E0304")
        write(pin, canonical)
        step(6)
        write(src, changed.replace("/3" if native else "/2", "/4"))
        reject("E0700")
        write(src, changed)
        step(6)
        write(evidence, invalid)
        reject("E0700")
        evidence.unlink()
        reject("E0700")
        write(evidence, valid)
        step(6)
        for file in (src, pin):
            copy = work / "copy"
            copy.write_bytes(file.read_bytes())
            link(file, copy)
            if file == src:
                event(rev, False, error="source unavailable")
            else:
                reject("E0304")
            write(file, copy.read_bytes())
            step(6)

        # Names can be rebound after launch. Continue observing only the
        # original directory descriptors, never the replacements.
        for folder, file in ((root, src), (locks, pin)):
            backup = work / "retired"
            folder.rename(backup)
            folder.mkdir()
            file.write_text("invalid")
            quiet()
            original = backup / file.name
            write(original, original.read_bytes())
            step(6)
            shutil.rmtree(folder)
            backup.rename(folder)

        if native:
            # A valid link finishes after a watched input was replaced.
            # No revision, executable or step state may be committed. The
            # queued edit must still be observed, including proof-only edits.
            for index, (marker, file) in enumerate(zip(markers, targets)):
                saved = file.read_bytes()
                if file == src:
                    copy = work / "entry copy"
                    copy.write_text(SOURCE)
                    marker.symlink_to(copy)
                elif file == lib:
                    marker.write_text(LIB.replace("+1", "+8"))
                else:
                    marker.write_bytes(invalid if file == evidence else b"bad")
                write(src, SOURCE if index % 2 == 0 else changed)
                event(rev, False, error="stale inputs")
                assert not marker.is_symlink() and not marker.exists()
                if file == src:
                    event(rev, False, error="source unavailable")
                    saved = SOURCE.encode()
                else:
                    reject("E0700" if file == evidence else "E0304")
                write(file, saved)
                step(4 if index % 2 == 0 else 6)
        quiet()
        assert not (work / "invoked").exists()
    shutil.rmtree(root)
    shutil.rmtree(locks)


with tempfile.TemporaryDirectory(prefix="watch project $ ") as tmp:
    work = Path(tmp)
    install = work / "installed"
    if STANDALONE:
        driver = CC
    else:
        (install / "build").mkdir(parents=True)
        (install / "tools").mkdir()
        driver = Path(shutil.copy2(CC, install / "build/c100"))
        shutil.copy2(CC.parent / "shared.o", install / "build")
        for tool in ("accept.c100", "lock.c100", "cert.c100", "derive.c100"):
            shutil.copy2(HERE / tool, install / "tools")
    root = work / "app $(touch invoked)"
    if STANDALONE:
        run("watch", "--project", root, status=2)
        root.mkdir()
    for args in ((), ("",), (root, "--json"), (root, "--root", work), (root, "--entry"),
                 (root, "--locked", ""), (root, "--call", "main", "--locked", work),
                 (root, "--require-cert", "x@invalid", "proof"), (root, "--derive-cert", "main@invalid"),
                 (root, "--host", work), (root, "--call"), (root, "--step", "tick", "1")):
        run("watch", "--project", *args, status=2)
    if STANDALONE:
        root.rmdir()
    else:
        # The hosted watcher only accepts supplied artifacts.
        run("watch", "--project", root, "--derive-cert", "main", status=2)
    for native in (False, True):
        if STANDALONE:
            installed_watch(native)
        else:
            exercise(native)
    if LLVM:
        exercise(True, llvm=True)

    root.mkdir()
    src = root / "main.c100"
    if STANDALONE:
        # A bare selector is valid. The installed watcher must stay up
        # for a repair, then keep its last proof if a later edit fails.
        program = "module demo; " + FUN + " i32 main(){return 0;}"
        bad = program.replace("a+(b-a)/2", "a")
        src.write_text(bad)
        with watching("--derive-cert", "midpoint", "--call", "midpoint", "40", "48") as (read, quiet):
            initial = read(0, False, failedCertificate="midpoint")
            assert "activeCertificate" not in initial and initial["diagnostics"][0]["code"] == "E0700"
            write(src, program)
            cert = read(1)["activeCertificate"]
            assert cert["function"] == "midpoint" and cert["evidence"] == "derived"
            read(1, value=44)
            write(src, bad)
            read(1, False, failedCertificate="midpoint", activeCertificate=cert)
            quiet()
            write(src, program.replace("/2", "/4"))
            read(2)
            read(2, value=42)
            quiet()
    src.write_text("module demo; " + FUN + " i32 main(){return 0;}")
    with watching("--require-cert", "midpoint@branch-selection-v1", work / "midpoint proof",
                  "--call", "main") as (read, quiet):
        if STANDALONE:
            assert read(0, False)["diagnostics"][0]["code"] == "E0700"
        else:
            read(0, False, error="certificate rejected", failedCertificate="midpoint")
        quiet()
    src.write_text("module demo; i32 f(){return 7;}")
    with watching("--extend", "--call", "f") as (read, quiet):
        if STANDALONE:
            assert read(0, False)["diagnostics"][0]["code"] == "E0301"
        else:
            assert read(0, False, error="rejected")["diagnostics"]
        initial = "module demo; i32 f(){return 7;} i32 main(){return 0;}"
        write(src, initial)
        read(1)
        read(1, value=7)
        write(src, initial.replace("return 7;", "return helper();") + " i32 helper(){return 42;}")
        read(2)
        read(2, value=42)
        write(src, initial)
        read(2, False, error="incompatible interface" if STANDALONE else "incompatible interface, restart required")
        quiet()
print("Project watch passed entry recovery, locked imports, proof requirements and native rollback")
