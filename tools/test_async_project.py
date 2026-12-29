"""Scripted async project tests with offline and native stage parity."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("compiler", nargs="?", type=Path)
parser.add_argument("--standalone", action="store_true")
options = parser.parse_args()
STANDALONE = options.standalone
default = ROOT / ("build/c100-ir-linux-x86_64/bin/c100" if STANDALONE else "build/c100")
DRIVER = (options.compiler or default).resolve(strict=True)
OFFLINE = dict(os.environ, PATH="", C100_CLANG="/absent/backend")
if STANDALONE:
    OFFLINE.update(C100_LLC="/absent/backend", C100_LD="/absent/linker", C100_OPT="/absent/optimizer")
TASK = ("--async", "verify")
SCRIPT = ("--input-hex", "0200fF")
ALL = ("--stage", "all")


def run(*args, status=0, env=OFFLINE, compiler=DRIVER):
    p = subprocess.run([compiler, *args], cwd=work, env=env, capture_output=True, text=True, timeout=90)
    assert p.returncode == status, (compiler, args[:7], p.returncode, p.stdout[:1024], p.stderr[:1024])
    if status == 2:
        assert "Ran " not in p.stdout, p
    return p


def summary(p, expected):
    assert p.stdout.splitlines()[-1] == expected, p
    return p


with tempfile.TemporaryDirectory(prefix='async "tests" ') as folder:
    work = Path(folder)
    if STANDALONE:
        native = dict(os.environ)
        modes = [((), OFFLINE), (("--opt", "0"), native), (("--opt", "2"), native)]
    else:
        linker = work / "commands"
        linker.mkdir()
        for name in ("as", "ld"):
            (linker / name).symlink_to(shutil.which(name))
        clang = shutil.which(os.environ.get("C100_CLANG") or "clang")
        assert clang
        native = dict(os.environ, C100_CLANG=str(Path(clang).absolute()), PATH=str(linker))
    project = work / "project $(touch invoked)"
    locks = work / "reviewed pins"
    locks.mkdir()
    cases = project / "tests"
    cases.mkdir(parents=True)
    args = ("test", "--project", project)
    pinned = (*args, "--locked", locks, *TASK, *SCRIPT)
    dep = project / "support.c100"
    dep.write_text("""module support;
pub async u32 first() {
    await yield_now();
    match (await read_byte()) {
        Some(value) => { return cast<u32>(value); }
        None => { return 256; }
    }
}
""")
    local = cases / "first byte.c100"
    local.write_text("""module tests.local;
import support;
i32 main() { return 99; }
async u32 verify() {
    auto first = await support.first();
    #check(first == 2);
    return 0;
}
""")
    message = cases / "message.c100"
    shutil.copy2(ROOT / "examples/async_project/tests/message.c100", message)
    # The first program consumes the prefix. The second must see its own
    # complete script. Both import graphs have independent locks.
    for case in (local, message):
        missing = run(*pinned, status=2)
        reason = "invalid project lock" if STANDALONE else "missing or unsafe lock"
        assert not missing.stdout and reason in missing.stderr and "TEST " not in missing.stderr, missing
        run("lock", case, "--root", project, "-o", locks / (case.name + ".lock"),
            env=native if STANDALONE else OFFLINE)
    passed = ["PASS tests/first byte.c100", "PASS tests/message.c100"]
    if STANDALONE:
        # Validate the exact sorted test set in single mode and across
        # the installed VM, native debug and native optimized matrix.
        expected = [line for case in (local, message)
                    for line in (f"TEST {case} --async verify", f"PASS {case}")]
        for extra, env in modes:
            passed_run = run(*pinned, *extra, env=env)
            assert passed_run.stdout == "2 passed, 0 failed, 0 errors\n", passed_run
            assert passed_run.stderr.splitlines() == expected, passed_run
        assert run(*args, *SCRIPT, *TASK).stderr.splitlines() == expected
        report = run(*pinned, "--all-backends", env=native)
        assert report.stdout == "6 passed, 0 failed, 0 errors\n", report
        assert report.stderr.splitlines() == [
            line for mode in ("VM", "O0", "O2") for case in (local, message)
            for line in (f"TEST [{mode}] {case} --async verify", f"PASS [{mode}] {case}")]
        assert not run(*pinned, *ALL, status=2).stdout
    else:
        assert run(*pinned).stdout.splitlines() == [*passed, "Ran 2 project tests, 0 failures"]
        with ThreadPoolExecutor(max_workers=3) as pool:
            matrix = pool.submit(run, *pinned, *ALL, env=native)
            single = pool.submit(run, *pinned, "--stage", "3", env=native)
            offline = pool.submit(run, *args, *SCRIPT, *TASK)
            report = summary(matrix.result(), "Ran 2 project tests on 4 stages (16 results), 0 failures")
            last = summary(single.result(), "Ran 2 project tests on 1 stage (4 results), 0 failures")
            assert offline.result().stdout.splitlines()[:-1] == passed
        assert report.stdout.splitlines()[:-1] == [
            f"Stage {stage} O{opt}: {line}" for stage in range(4) for line in passed for opt in (0, 2)]
        assert last.stdout.splitlines()[:-1] == report.stdout.splitlines()[-5:-1]
    assert not (work / "invoked").exists()
    # No tool accepts interactive or filesystem input for a project test.
    for bad in [("--async",), ("--async", ""), ("--async", "3task"), ("--async", "verify;exit"),
                ("--async", "lib.task"), (*TASK, *TASK), SCRIPT, (*TASK, "--stdin"),
                (*TASK, "--input-file", dep), (*TASK, "--trace"), (*TASK, "--input-hex"),
                (*TASK, *SCRIPT, "--input-hex", ""), (*TASK, "--input-hex", "00" * 32769),
                (*TASK, "--input-hex", "123"), (*TASK, "--input-hex", "0x")]:
        invalid = run(*args, *bad, status=2)
        assert not invalid.stdout and "FAIL tests/" not in invalid.stderr, invalid
        assert "TEST " not in invalid.stderr, invalid
    if STANDALONE:
        broken = run(*pinned, "--opt", "0", env=dict(native, C100_LLC="/absent/backend"), status=2)
        assert broken.stdout == "0 passed, 0 failed, 2 errors\n", broken
        assert broken.stderr.count("ERROR (tool or input)") == 2, broken
    else:
        broken = run(*pinned, "--stage", "1", status=2)
        assert "tool failure" in broken.stderr, broken
    dep.write_text(dep.read_text() + " ")
    if STANDALONE:
        rejected = run(*pinned, "--all-backends", env=native, status=1)
        assert not rejected.stdout and "TEST " not in rejected.stderr and "E0304" in rejected.stderr, rejected
        for extra, env in modes:
            stale = run(*pinned, *extra, env=env, status=1)
            assert stale.stdout == "1 passed, 1 failed, 0 errors\n", stale
            assert stale.stderr.count("E0304") == 1 and f"FAIL (source) {local}" in stale.stderr, stale
            assert f"PASS {message}" in stale.stderr, stale
    else:
        for extra, env, count in [((), OFFLINE, 1), (ALL, native, 8)]:
            stale = run(*pinned, *extra, env=env, status=1)
            assert stale.stderr.count("E0304") == stale.stderr.count("source rejected") == count, stale
            assert stale.stdout.count("PASS tests/message.c100") == count, stale
    local.unlink()
    message.unlink()
    # Empty scripts are valid. The project runner never borrows process stdin.
    eof = cases / "end.c100"
    eof.write_text("""module empty; async i32 verify() {
    match (await read_byte()) {
        Some(value) => { return cast<i32>(value) - 42; }
        None => { return 0; }
    }
}""")
    if STANDALONE:
        for opt, env in modes:
            for extra in ((), ("--input-hex", ""), ("--input-hex", "2a" * 32768)):
                summary(run(*args, *TASK, *opt, *extra, env=env), "1 passed, 0 failed, 0 errors")
    else:
        for extra in ((), ("--input-hex", ""), ("--input-hex", "2a" * 32768)):
            summary(run(*args, *TASK, *extra), "Ran 1 project test, 0 failures")
        summary(run(*args, *TASK, "--stage", "0", env=native),
                "Ran 1 project test on 1 stage (2 results), 0 failures")

    # A returned 101 is not a trap. Results congruent to zero modulo 256
    # still fail and signed and unsigned bounds render as declared.
    values = [-2147483648, 2, 101, 256, 4294967040, 4294967295]
    for value in values:
        typ = "i32" if value <= 2147483647 else "u32"
        (cases / f"return {value}.c100").write_text(
            f"module m; async {typ} verify() {{ await yield_now(); return {value}; }}")
    (cases / "trap.c100").write_text("module m;async i32 verify(){await yield_now();return 1/0;}")
    (cases / "absent.c100").write_text("module m;i32 main(){return 0;}")
    (cases / "type.c100").write_text("module m;async bool verify(){return true;}")
    if STANDALONE:
        for extra, env in modes:
            diff = summary(run(*args, *TASK, *extra, env=env, status=1), "1 passed, 9 failed, 0 errors")
            assert diff.stderr.count("T0002") == diff.stderr.count("FAIL (trap)") == 1, diff
            assert diff.stderr.count("E0400") == diff.stderr.count("FAIL (source)") == 2, diff
            assert diff.stderr.count("FAIL (result)") == len(values), diff
            for value in values:
                assert diff.stderr.splitlines().count(f"Returned {value}") == 1, diff
    else:
        for extra, env, count, expected in [
            ((), OFFLINE, 1, "Ran 10 project tests, 9 failures"),
            (ALL, native, 8, "Ran 10 project tests on 4 stages (80 results), 72 failures"),
        ]:
            diff = summary(run(*args, *TASK, *extra, env=env, status=1), expected)
            assert diff.stderr.count("T0002") == diff.stderr.count("program trapped") == count, diff
            assert diff.stderr.count("E0400") == diff.stderr.count("source rejected") == 2 * count, diff
            for value in values:
                assert diff.stderr.count(f"verify returned {value}\n") == count, diff
    compilers = [DRIVER]
    if not STANDALONE:
        compilers.extend(DRIVER.with_name(f"stage{i}") for i in range(1, 4))
    for cc in compilers:
        out = work / "app"
        run("build", cases / "return 256.c100", *TASK, "-o", out, compiler=cc, env=native)
        result = subprocess.run([out], env=OFFLINE, capture_output=True, timeout=10)
        assert (result.returncode, result.stdout, result.stderr) == (0, b"", b""), result
        before = out.read_bytes()
        for bad in ("--stdin", "--input-file"):
            run("build", eof, *TASK, "--print-result", bad, "-o", out, compiler=cc, env=native, status=2)
            assert out.read_bytes() == before
    run("run", eof, *TASK, "--print-result", "--trace", status=2)

    if STANDALONE:
        # A controlled linker substitutes a fresh child for the sole valid
        # program. Exercise the actual product/result path including the
        # c100-plan task prefix and validate the parent error classification.
        for case in cases.iterdir():
            if case != eof:
                case.unlink()
        stub = work / "test linker"
        stub.write_text("""#!/bin/sh
set -eu
[ "$6" = -o ]
cat > "$7" <<'CHILD'
#!/bin/sh
printf '%s\\n' "$BAD"
CHILD
chmod +x "$7"
""")
        stub.chmod(0o755)
        for bad in ("4294967296", "-2147483649", "00", "-0", "+1", "1.0", "", "0\n0"):
            invalid = run(*args, *TASK, "--opt", "2", status=2, env=dict(native, BAD=bad, C100_LD=str(stub)))
            assert invalid.stdout == "0 passed, 0 failed, 1 errors\n", invalid
            assert "missing or invalid test result" in invalid.stderr, invalid
            assert f"ERROR (tool or input) {eof}" in invalid.stderr, invalid
    else:
        # Force malformed child replies from an isolated installation. A result
        # outside both entry types must invalidate the run, even at O2 alone.
        install = work / "isolated"
        (install / "build").mkdir(parents=True)
        (install / "tools").mkdir()
        runner = shutil.copy2(DRIVER, install / "build/c100")
        shutil.copy2(ROOT / "tools/accept.c100", install / "tools")
        stub = install / "build/stage1"
        stub.write_text("""#!/bin/sh
if [ "$6" = 0 ]; then BAD=0; fi
printf '%s\\n' '#!/bin/sh' "echo $BAD" > "$4"
"$CHMOD" +x "$4"
""")
        stub.chmod(0o755)
        for bad in ("4294967296", "-2147483649", "00", "-0", "+1", "1.0"):
            invalid = run(*args, *TASK, "--stage", "1", compiler=runner, status=2,
                          env=dict(OFFLINE, BAD=bad, CHMOD=shutil.which("chmod")))
            assert "Stage 1 O2: FAIL" in invalid.stderr and "tool failure" in invalid.stderr, invalid

profile = "installed VM and O0/O2" if STANDALONE else "all native stages"
print(f"Async project locks, isolated scripts, signed and unsigned results and {profile} passed")
