"""Exercise the installed C100 acceptance runner independently of tools/test.py."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve(strict=True)
CASES = [
    {"file": "cases/precedence.c100", "expect": 42},
    {"file": "cases/unknown.c100", "expect": "E0301"},
    {"file": "cases/zero_div.c100", "expect": "T0002"},
]

# POSIX shell builtins and one explicit chmod suffice to stand in for stage 1.
# The log distinguishes an actual check and two builds from a runner which
# reports success without exercising both optimization levels.
STUB = r'''#!/bin/sh
case "$1" in
    check)
        printf '%s\n' check >> "$LOG"
        if [ "$MODE" = bad-utf8 ]; then
            printf '{"schema":1,"revision":"\377","ok":true,"diagnostics":[]}\n'
            exit 0
        fi
        if [ "$MODE" = oversized ]; then
            printf '%1048577s' x
            exit 1
        fi
        printf '%s\n' "$REPORT"
        exit "$CHECK_STATUS" ;;
    build)
        shift 2
        while [ "$#" -ge 2 ]; do
            case "$1" in
                --opt) opt=$2 ;;
                -o) out=$2 ;;
                *) exit 2 ;;
            esac
            shift 2
        done
        printf '%s\n' "build $opt" >> "$LOG"
        if [ "$CHECK_STATUS" = 1 ]; then
            case "$MODE" in
                wrong-build-status) exit 0 ;;
                unexpected-artifact) printf unexpected > "$out" ;;
            esac
            exit 1
        fi
        if [ "$MODE" = wrong-optimized-exit ] && [ "$opt" = 2 ]; then
            PROGRAM='exit 0'
        fi
        printf '%s\n' '#!/bin/sh' "$PROGRAM" > "$out" || exit 2
        "$CHMOD" +x "$out" ;;
    *) exit 2 ;;
esac
'''


def invoke(root, env, *args, status=0, summary=None):
    # Run outside the installed tree. The working directory has no tests.
    run = subprocess.run([root / "build/c100", "test", *args], env=env,
                         cwd=root.parent, text=True, capture_output=True, timeout=5 if "--lint" in args else 120 if "--project" in args else 30)
    assert run.returncode == status, (args, status, run.returncode, run.stdout, run.stderr)
    if summary:
        assert summary in run.stdout.splitlines(), (args, run.stdout, run.stderr)
    return run


def manifest(root, entries):
    data = entries if isinstance(entries, bytes) else json.dumps(entries, indent=2).encode()
    (root / "tests/manifest.json").write_bytes(data)


def invalid(root, env):
    path = root / "tests/manifest.json"
    path.unlink()
    invoke(root, env, "--lint", status=2)
    full = json.dumps(CASES).encode()
    for data in (b"[", b"[]", b"{}", b"\xff", full + b" trailing", full[:-1] + b",]",
                 full + b" " * (1024*1024),
                 full.replace(b'"expect": 42', b'"expect": 42, "expect": 42'),
                 CASES[:-1], [CASES[0], CASES[0], CASES[2]], CASES + [CASES[0]]):
        manifest(root, data)
        invoke(root, env, "--lint", status=2)
    for entry in [
        {"file": CASES[0]["file"]}, {"expect": 42},
        *(dict(CASES[0], expect=x) for x in (-1, 256, True, 42.5, "42", "T002", "E123x")),
        *(dict(CASES[0], file=name) for name in (
            "cases/../cases/precedence.c100", "../tests/cases/precedence.c100",
            str(root / "tests" / CASES[0]["file"]), "cases/missing.c100")),
    ]:
        manifest(root, [entry, *CASES[1:]])
        invoke(root, env, "--lint", status=2)
    manifest(root, CASES)
    first = root / "tests" / CASES[0]["file"]
    # Symlinks at any level of the inventory must fail even if they lead
    # to otherwise valid input. A named pipe must never block registration.
    outside = root.parent / "outside"
    for item in (root / "tests", first.parent, first, path):
        item.rename(outside)
        item.symlink_to(outside, target_is_directory=outside.is_dir())
        invoke(root, env, "--lint", status=2)
        item.unlink()
        if outside.is_file():
            os.mkfifo(item)
            invoke(root, env, "--lint", status=2)
            item.unlink()
        outside.rename(item)
    first.rename(outside)
    invoke(root, env, "--lint", status=2)
    for data in (b"", b" \r\n\t", b"\xff"):
        first.write_bytes(data)
        invoke(root, env, "--lint", status=2)
    outside.replace(first)
    manifest(root, json.dumps(CASES, indent=2).replace("\n", "\r").encode())
    invoke(root, env, "--lint", summary="Linted 3 cases, 0 failures")


def mock_stage(root, env):
    stage = root / "build/stage1"
    stage.write_text(STUB)
    stage.chmod(0o755)
    log = root / "calls"
    # The entire inventory must be valid before any compiler process runs.
    manifest(root, [*CASES[:2], dict(CASES[2], expect=False)])
    invoke(root, dict(env, LOG=str(log)), "--stage", "1", status=2)
    assert not log.exists(), "stage launched before validating the final case"

    source = root / "tests" / CASES[1]["file"]
    (root / "tests" / CASES[0]["file"]).unlink()
    (root / "tests" / CASES[2]["file"]).unlink()
    manifest(root, [CASES[1]])

    def trial(payload, status, program=None, mode=""):
        log.write_text("")
        report = payload if isinstance(payload, str) else json.dumps(payload, separators=(",", ":"))
        config = dict(env, MODE=mode, REPORT=report, LOG=str(log), CHECK_STATUS=str(int(program is None)),
                      PROGRAM=program or "", CHMOD=shutil.which("chmod"))
        result = invoke(root, config, "--stage", "1", status=status)
        if mode == "oversized":
            assert "output exceeded" in result.stderr, result
        if status == 0:
            assert sorted(log.read_text().splitlines()) == ["build 0", "build 2", "check"]

    diagnostic = dict(code="E0301", severity="error", file=str(source),
                      start=33, end=34, message="Expected diagnostic E0301")
    reject = dict(schema=1, revision="r0000000000000001", ok=False, diagnostics=[diagnostic])
    trial(reject, 0)
    trial(dict(reject, diagnostics=[diagnostic, dict(diagnostic, start=35)]), 1)
    trial(reject, 1, mode="wrong-build-status")
    trial(reject, 1, mode="unexpected-artifact")
    trial(reject, 2, mode="oversized")
    for change in (dict(code="E0400"), dict(severity="warning"), dict(file="other.c100"),
                   dict(start=35), dict(end=source.stat().st_size + 1), dict(message="")):
        trial(dict(reject, diagnostics=[dict(diagnostic, **change)]), 1)
    for bad in (dict(reject, schema=2), dict(reject, ok=True), dict(reject, revision=""),
                '{"schema":1,"revision":"v","ok":false,"diagnostics":["E0301"',
                json.dumps(reject, separators=(",", ":")) + " trailing"):
        trial(bad, 1)

    source.unlink()
    source = root / "tests" / CASES[2]["file"]
    shutil.copy2(ROOT / "tests" / CASES[2]["file"], source)
    manifest(root, [CASES[2]])
    valid = dict(schema=1, revision="r0000000000000001", ok=True, diagnostics=[])
    trial(valid, 0, "echo T0002 >&2; exit 101")
    trial(valid, 1, "echo T0002 >&2; exit 101", "bad-utf8")
    trial(valid, 1, "echo T0002 >&2; exit 101", "wrong-optimized-exit")
    for program in ("echo T0003 >&2; exit 101", "echo T0002 >&2; exit 0",
                    "echo T0002; exit 101", "echo T0002 T0002 >&2; exit 101", "exit 101"):
        trial(valid, 1, program)
    # Exit 101 without a trap is a valid integer result. Tool statuses
    # also have their ordinary meanings when returned by a user program.
    for code in (2, 101, 255):
        manifest(root, [dict(CASES[2], expect=code)])
        trial(valid, 0, f"exit {code}")


def all_stages(root, env):
    # Log the selected compiler and actual operations. Delegating to the
    # installed stage zero lets this test run before bootstrap in a clean tree.
    log = root / "matrix.log"
    env = dict(env, LOG=str(log), DRIVER=str(root / "build/c100"), MODE="")
    stages = [root / f"build/stage{i}" for i in range(1, 4)]
    manifest(root, CASES)
    for i, stage in enumerate(stages, 1):
        # Preflight the complete selection before starting any earlier stage.
        missing = invoke(root, env, "--stage", "all", status=2)
        assert f"stage {i}" in missing.stderr and not log.exists(), missing
        stage.write_text(r'''#!/bin/sh
stage=${0##*/stage}
printf '%s %s%s\n' "$stage" "$1" "$6" >> "$LOG"
if [ "$stage" = 2 ]; then
    case "$MODE:$1:$2" in
        unexpected:check:*/unknown.c100) exit 0 ;;
        failure:build:*) exit 2 ;;
    esac
fi
exec "$DRIVER" "$@"
''')
        stage.chmod(0o755)
    stages[2].chmod(0o644)
    assert "stage 3" in invoke(root, env, "--stage", "all", status=2).stderr
    stages[2].chmod(0o755)
    manifest(root, [*CASES[:2], dict(CASES[2], expect=False)])
    invoke(root, env, "--stage", "all", status=2)
    assert not log.exists()

    manifest(root, CASES)
    # Exercise isolated build artifacts and verdicts in two overlapping runs.
    other_log = root / "unexpected.log"
    other = dict(env, MODE="unexpected", LOG=str(other_log))
    with ThreadPoolExecutor(max_workers=2) as pool:
        success = pool.submit(invoke, root, env, "--stage", "all")
        mismatch = invoke(root, other, "--stage", "all", status=1,
                          summary="Ran 3 cases on 4 stages (12 results), 1 failure")
        passed = success.result()
    assert passed.stdout.splitlines() == [
        *(f"Stage {i}: 3 cases, 0 failures" for i in range(4)),
        "Ran 3 cases on 4 stages (12 results), 0 failures",
    ], passed
    assert log.read_text().splitlines() == [
        f"{i} {action}" for i in range(1, 4) for _ in CASES
        for action in ("check", "build0", "build2")
    ]

    # A false acceptance is a conformance failure. Run the later stage too.
    assert "Stage 2: FAIL cases/unknown.c100: check status" in mismatch.stderr, mismatch
    assert "Stage 2: 3 cases, 1 failure" in mismatch.stdout
    assert other_log.read_text().splitlines()[-1] == "3 build2"

    # Tool failures invalidate the whole run. Never print success for a
    # partial matrix, even when the installed coordinator skips a stage.
    log.unlink()
    failed = invoke(root, dict(env, MODE="failure"), "--stage", "all", status=2)
    assert "Stage 2: FAIL cases/precedence.c100: tool failure" in failed.stderr, failed
    assert not failed.stdout and log.read_text().splitlines()[-1] == "2 build0"
    tool = root / "tools/accept.c100"
    original = tool.read_text()
    tool.write_text(original.replace("while (stage < ALL_STAGES)", "while (stage < 3)"))
    incomplete = invoke(root, env, "--stage", "all", status=2)
    assert not incomplete.stdout and "incomplete stage 3" in incomplete.stderr, incomplete
    tool.write_text(original)


def project_tests(root, env):
    # Empty PATH, no native backend, no installed acceptance corpus.
    project = root.parent / 'checkout "space" $(false)'
    tests = project / "tests"
    locks = root.parent / "test pins"
    locks.mkdir()
    shutil.copy2(ROOT / "tools/lock.c100", root / "tools")
    args = ("--project", project.name)
    pinned = (*args, "--locked", locks.name)
    for invalid in (("--project",), ("--project", ""), args, pinned, (*args, "--locked"),
                    (*args, "--locked", ""), (*args, "--stage", "0"), (*args, "--lint")):
        invoke(root, env, *invalid, status=2)
    tests.mkdir(parents=True)
    (tests / "nested").mkdir()
    (tests / "nested/bad.c100").write_text("invalid")
    (tests / "manifest.json").write_text("invalid")
    for hook in (project / "build.sh", tests / "test.sh"):
        hook.write_text("#!/bin/sh\n: > invoked\n")
        hook.chmod(0o755)
    assert "no .c100" in invoke(root, env, *args, status=2).stderr

    last = tests / "z.c100"
    last.write_text("module independent; i32 main() { return 0; }")
    # Identical module and function names are local to each test program.
    first = tests / "a $(touch invoked) 'quoted'.c100"
    first.write_text("module independent; import lib; i32 main() { return lib.run(); }")
    dep = project / "lib.c100"
    dep.write_text("module lib; pub i32 run() { return 0; }")
    passed = [f"PASS tests/{f.name}" for f in (first, last)] + ["Ran 2 project tests, 0 failures"]
    assert invoke(root, env, *args).stdout.splitlines() == passed
    for case in (first, last):
        missing = invoke(root, env, *pinned, status=2)
        assert not missing.stdout and "missing or unsafe lock" in missing.stderr, missing
        subprocess.run([root / "build/c100", "lock", case, "--root", project,
                        "-o", locks / (case.name + ".lock")], env=env, check=True, timeout=10)
    with ThreadPoolExecutor(max_workers=4) as pool:
        reports = list(pool.map(lambda opts: invoke(root, env, *opts), [pinned, args] * 2))
    assert all(report.stdout.splitlines() == passed for report in reports)
    assert not any(root.parent.rglob("invoked"))

    # Even a broken installed coordinator cannot count unexecuted tests
    # as passing, or misreport a child tool failure as a test failure.
    tool = root / "tools/accept.c100"
    source = tool.read_text()
    tool.write_text(source.replace("reason = projectVerdict(id);", "reason = 0;"))
    assert not invoke(root, env, *args, status=2).stdout
    tool.write_text(source)
    writer = root / "tools/lock.c100"
    writer.rename(root / "saved")
    failed = invoke(root, env, *pinned, status=2)
    assert not failed.stdout and "tool failure" in failed.stderr
    (root / "saved").rename(writer)

    dep.write_text(dep.read_text() + "\n")
    stale = invoke(root, env, *pinned, status=1, summary="Ran 2 project tests, 1 failure")
    assert "E0304" in stale.stderr and "PASS tests/z.c100" in stale.stdout, stale
    assert invoke(root, env, *args).stdout.splitlines() == passed
    first.write_text("module independent; import lib; i32 main() { return lib.run() + 256; }")
    for name, body in (("b", "return 2;"), ("c", "return 101;"), ("d", "return -2147483648;"),
                       ("e", "return 1 / 0;"), ("f", "return unknown;")):
        (tests / f"{name}.c100").write_text(f"module independent; i32 main() {{ {body} }}")
    (tests / "g.c100").write_text("module library;")
    bad = invoke(root, env, *args, status=1, summary="Ran 8 project tests, 7 failures")
    assert "PASS tests/z.c100" in bad.stdout, bad
    for number in (256, 2, 101, -2147483648):
        assert f"main returned {number}\n" in bad.stderr, bad
    assert "T0002" in bad.stderr and "E0301" in bad.stderr and "Missing i32 main" in bad.stderr, bad
    assert "program trapped" in bad.stderr and bad.stderr.count("source rejected") == 2, bad

    # No test may run until the final inventory row passes preflight.
    unsafe = tests / "zz.c100"
    for make in (lambda: unsafe.symlink_to(last), lambda: os.mkfifo(unsafe)):
        make()
        fail = invoke(root, env, *args, status=2)
        assert not fail.stdout and "unsafe test" in fail.stderr and "FAIL" not in fail.stderr, fail
        unsafe.unlink()
    unsafe = tests / "z\nunsafe.c100"
    unsafe.write_text(last.read_text())
    assert not invoke(root, env, *args, status=2).stdout
    unsafe.unlink()
    for item in (tests, locks, locks / (last.name + ".lock")):
        saved = root.parent / "saved"
        item.rename(saved)
        item.symlink_to(saved)
        assert not invoke(root, env, *pinned, status=2).stdout
        item.unlink()
        saved.rename(item)


def native_project(root, env):
    # Before bootstrap, the stand-ins use the real stage-zero compiler.
    # --stages requires all installed seed binaries and runs the same matrix
    # on their actual generated C and the installed runtime header.
    project = root.parent / "native tests 'quoted' $(false)"
    tests = project / "tests"
    locks = project / "locks"
    tests.mkdir(parents=True)
    locks.mkdir()
    a = tests / "A test.c100"
    b = tests / "b.c100"
    dep = project / "lib.c100"
    dep.write_text("module lib; pub i32 read() { return 0; }")
    a.write_text("module suite; import lib; i32 main() { return lib.read(); }")
    b.write_text("module suite; i32 main() { return 0; }")
    args = ("--project", project)
    all_stages = (*args, "--locked", locks, "--stage", "all")
    for f in (a, b):
        subprocess.run([root / "build/c100", "lock", f, "--root", project,
                        "-o", locks / (f.name + ".lock")], env=env, check=True, timeout=10)
    for extra in (("--stage",), ("--stage", "4"), ("--stage", "0", "--stage", "1"),
                  ("--stage", "ALL"), ("--locked", locks, "--locked", locks)):
        invoke(root, env, *args, *extra, status=2)

    stages = [root / f"build/stage{i}" for i in range(1, 4)]
    for stage in stages:
        stage.unlink()
    missing = invoke(root, env, *all_stages, status=2)
    assert "stage 1" in missing.stderr and not missing.stdout, missing
    if "--stages" in sys.argv:
        (root / "compiler").mkdir()
        shutil.copy2(ROOT / "compiler/seed_rt.h", root / "compiler")
        for stage in stages:
            shutil.copy2(CC.parent / stage.name, stage)
    else:
        for stage in stages:
            stage.write_text('#!/bin/sh\nexec "$DRIVER" "$@"\n')
            stage.chmod(0o755)
        env = dict(env, DRIVER=str(root / "build/c100"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        full = pool.submit(invoke, root, env, *all_stages)
        one = invoke(root, env, *args, "--stage", "3", "--locked", locks)
        report = full.result()
    assert report.stdout.splitlines() == [
        *(f"Stage {stage} O{opt}: PASS tests/{file.name}" for stage in range(4)
          for file in (a, b) for opt in (0, 2)),
        "Ran 2 project tests on 4 stages (16 results), 0 failures",
    ], report
    assert one.stdout.splitlines() == [
        *report.stdout.splitlines()[-5:-1], "Ran 2 project tests on 1 stage (4 results), 0 failures"
    ], one
    # Every stage must reject a stale dependency. A mismatching seed
    # snapshot cannot become a successful build under a matching lock.
    dep.write_text(dep.read_text() + "\n")
    stale = invoke(root, env, *all_stages, status=1,
                   summary="Ran 2 project tests on 4 stages (16 results), 8 failures")
    assert stale.stderr.count("E0304") == 8 and stale.stderr.count("source rejected") == 8, stale
    dep.write_text(dep.read_text().rstrip())
    inputs = a.read_bytes() + b"\0" + dep.read_bytes() + b"\0"
    compare = [root / "build/c100", "check", a, "--root", project, "--locked",
               locks / (a.name + ".lock"), "--test-inputs"]
    for stream in (inputs, inputs + b"x", inputs[:-1], inputs.replace(b"0", b"1")):
        result = subprocess.run(compare, input=stream, env=env, capture_output=True, timeout=10)
        assert result.returncode == (0 if stream == inputs else 1), result
        if stream != inputs:
            assert b"E0304" in result.stderr, result

    # Every failure must have the same cause on all native backends and
    # the interpreter. Failures at O0 must not prevent the O2 attempt.
    for n in (-2147483648, 2, 101, 256, 2147483647):
        (tests / f"{n}.c100").write_text(f"module suite; i32 main() {{ return {n}; }}")
    (tests / "div.c100").write_text("module suite; i32 main() { return 1 / 0; }")
    (tests / "bad.c100").write_text("module suite; i32 main() { return invalid; }")
    offline = invoke(root, env, *args, status=1, summary="Ran 9 project tests, 7 failures")
    if "--stages" in sys.argv:
        diff = invoke(root, env, *args, "--stage", "all", status=1,
                      summary="Ran 9 project tests on 4 stages (72 results), 56 failures")
        results = 8
    else:
        diff = invoke(root, env, *args, "--stage", "0", status=1,
                      summary="Ran 9 project tests on 1 stage (18 results), 14 failures")
        results = 2
    for result, count in ((offline, 1), (diff, results)):
        assert result.stderr.count("program trapped") == result.stderr.count("T0002") == count, result
        assert result.stderr.count("source rejected") == result.stderr.count("E0301") == count, result
        for n in (-2147483648, 2, 101, 256, 2147483647):
            assert result.stderr.count(f"main returned {n}\n") == count, result
    assert not list(tests.glob("*.out"))
    # No output, malformed traps, bad compiler exits and incomplete runs
    # invalidate the suite, even if the other optimization succeeds.
    stub = stages[1]
    stub.unlink()
    stub.write_text(r'''#!/bin/sh
if [ "$6" = 0 ]; then exec "$DRIVER" "$@"; fi
case "$BROKEN" in
    missing) exit 0 ;;
    failed) exit 2 ;;
    optimized) body='echo 256' ;;
    trap) body='exit 101' ;;
    silent) body='exit 0' ;;
    invalid) body='echo 2147483648' ;;
    rejected) exit 1 ;;
esac
printf '%s\n' '#!/bin/sh' "$body" > "$4"
"$CHMOD" +x "$4"
''')
    stub.chmod(0o755)
    for f in tests.glob("*.c100"):
        if f != b:
            f.unlink()
    single = (*args, "--stage", "2")
    env = dict(env, DRIVER=str(root / "build/c100"), CHMOD=shutil.which("chmod"))
    for broken in ("missing", "failed", "trap", "silent", "invalid", "rejected"):
        failed = invoke(root, dict(env, BROKEN=broken), *single, status=2)
        assert "Stage 2 O2: FAIL" in failed.stderr and "Ran " not in failed.stdout, failed
    optimized = invoke(root, dict(env, BROKEN="optimized"), *single, status=1)
    assert "Stage 2 O2: FAIL tests/b.c100: main returned 256" in optimized.stderr, optimized
    tool = root / "tools/accept.c100"
    source = tool.read_text()
    tool.write_text(source.replace("count = count * 2;", "count = count * 1;"))
    incomplete = invoke(root, env, *single, status=2)
    assert "incomplete stage 2" in incomplete.stderr and "Ran " not in incomplete.stdout, incomplete
    tool.write_text(source)


def main():
    with tempfile.TemporaryDirectory(prefix="c100 accept ") as temp:
        root = Path(temp) / '''installation "quoted" 'single' $1 $(false)'''
        for folder in ("build", "tools", "tests/cases", "commands"):
            (root / folder).mkdir(parents=True)
        shutil.copy2(CC, root / "build/c100")
        shutil.copy2(CC.parent / "runtime.o", root / "build")
        tool = root / "tools/accept.c100"
        shutil.copy2(ROOT / "tools/accept.c100", tool)
        for entry in CASES:
            shutil.copy2(ROOT / "tests" / entry["file"], root / "tests/cases")
        manifest(root, CASES)

        restricted = dict(os.environ, PATH=str(root / "commands"), C100_CLANG="/missing/clang")
        (root / "tests").rename(root / "frozen")
        project_tests(root, restricted)
        (root / "frozen").rename(root / "tests")
        invoke(root, restricted, "--lint", summary="Linted 3 cases, 0 failures")
        invoke(root, restricted, root / "tests" / CASES[0]["file"], status=42)
        for args in (("--stage",), ("--stage", "4"), ("--stage", "-1"),
                     ("--stage", "all", "1"), ("--stage", "ALL"), ("--stage", "1", "all"),
                     ("--lint", "--stage", "0"), ("--stage", "1"), ("--stage", "3"), ()):
            invoke(root, restricted, *args, status=2)
        invalid(root, restricted)

        for name in ("as", "ld"):
            (root / "commands" / name).symlink_to(shutil.which(name))
        clang = shutil.which(os.environ.get("C100_CLANG") or "clang")
        assert clang, "Clang required for stage-zero native test"
        native = dict(restricted, C100_CLANG=str(Path(clang).resolve()))
        invoke(root, native, "--stage", "0", summary="Ran 3 cases, 0 failures")
        manifest(root, [dict(CASES[0], expect=43), *CASES[1:]])
        invoke(root, native, status=1, summary="Ran 3 cases, 1 failures")

        all_stages(root, native)
        native_project(root, native)
        mock_stage(root, restricted)
        tool.unlink()
        invoke(root, restricted, "--lint", status=2)
    print("Installed acceptance runner passed project tests, stage selection, manifest, diagnostics and trap checks")


if __name__ == "__main__":
    main()
