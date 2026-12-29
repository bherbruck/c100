"""Offline check-only project mode, isolated tool install and adversarial inputs."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("compiler", nargs="?", type=Path, default=ROOT / "build/c100")
parser.add_argument("--standalone", action="store_true")
opts = parser.parse_args()
CC = opts.compiler.resolve(strict=True)


def run(*args, status=0):
    env = offline
    if opts.standalone and args[0] == "lock":
        env = dict(offline, PATH=str(utilities))
    p = subprocess.run([driver, *args], env=env, cwd=work, capture_output=True,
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
    if opts.standalone:
        driver = install / "bin" / "c100"
        driver.parent.mkdir(parents=True)
        for name in ("c100", "c100-plan", "c100-ir"):
            shutil.copy2(CC.parent / name, driver.parent)
        shutil.copytree(CC.parent.parent / "std", install / "std")
        utilities = work / "lock tools"
        utilities.mkdir()
        for name in ("mkdir", "mktemp", "cp", "cmp", "mv", "rm"):
            (utilities / name).symlink_to(shutil.which(name))
    else:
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
    if opts.standalone:
        assert "check --project DIR [--entry" in run("--help").stdout
    else:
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
        cmd = ("check", p.relative_to(work), "--root", root.name)
        if opts.standalone:
            diagnostic = json.loads(run(*cmd, "--json", status=1).stdout)["diagnostics"][0]
            assert diagnostic["code"] == code, diagnostic
            msg = (f'{diagnostic["file"]}: {code} at [{diagnostic["start"]},{diagnostic["end"]}) '
                   f'{diagnostic["message"]}\n')
        else:
            msg = run(*cmd, status=1).stderr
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

    if not opts.standalone:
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
        f.truncate((4 if opts.standalone else 16) * 1024 * 1024 + 1)
    limit = "source limit 4 MiB" if opts.standalone else "source exceeds 16 MiB"
    assert limit in run(*args, status=2).stderr
    oversized.unlink()

    # A broken planner cannot skip, reorder or report success on rejection.
    if opts.standalone:
        planner = driver.with_name("c100-plan")
        for raw in (b"\0C2\0000a.c100\0\0", b"\0C1\0000a.c100\0",
                    b"\0C1\0002a.c100\0\0", b"\0C2\0000a.c100\0000a.c100\0\0",
                    b"\0C2\0000z.c100\0000a.c100\0\0", b"\0C1\0000../a.c100\0\0",
                    b"\0C1\0000a.c100\0\0garbage"):
            bad = subprocess.run([planner, "--interpret"], env=offline, input=raw,
                                 capture_output=True, timeout=5)
            assert bad.returncode == 2 and not bad.stdout, (bad, raw)
        # The worker also accepts the two old diagnostic-only modes.
        # A successful frame must identify its exact root and lock mode,
        # contain a complete check, and agree with the observed exit.
        worker = driver.with_name("c100-ir")
        def raw(kind, body, status):
            sample = root/"a.c100"
            sample.write_bytes(body)
            command = 'exec "$1" --check-json "$2" "$5" "$3" "$4" < "$5" 3< "$3" 4< "$4"'
            result = subprocess.run(["/bin/sh","-c",command,"raw",worker,kind,root,install,sample],
                                    env=offline,capture_output=True,timeout=5)
            assert result.returncode==status and not result.stderr,result
            return result.stdout
        valid = b"module a; i32 value(){return 42;}"
        invalid = valid.replace(b"42",b"false")
        success = raw(",",valid,0)
        failure = raw(",",invalid,1)
        assert raw(".",valid,0)==b""
        assert success==b",a.c100\1"+raw("0",valid,0)
        assert failure==b",a.c100\2"+raw(".",invalid,1)

        def verify(data,status=2,expected=b""):
            result = subprocess.run([planner,"--interpret"],input=data,env=offline,
                                    capture_output=True,timeout=5)
            assert (result.returncode,result.stdout,result.stderr)==(status,expected,b""),result
        request = b"\0Q,a.c100\0"
        ok = request+success+b"\0000\0"
        bad = request+failure+b"\0001\0"
        verify(ok,0,b"ok\n")
        verify(bad,1,raw(".",invalid,1)+b"FAIL tests/a.c100: source rejected\n")
        for broken in (ok[:-1],ok+b"x",bad[:-1],ok.replace(b"a.c100",b"b.c100",1),
                       ok.replace(b",",b"-",1),request+b"\0000\0",request+success+b"\0001\0",
                       request+failure+b"\0000\0",request+success*2+b"\0000\0",
                       ok.replace(b'"ok":true',b'"ok":false'),bad.replace(b"E0400",b"T0400"),
                       bad.replace(b" at [",b" @ ["),bad.replace(b"\n",b"\nmore\n")):
            verify(broken)
        rows = b"\0C2\0000a.c100\0001b.c100\0\0"
        final = b"a.c100\nb.c100\n\0"
        verify(rows+final,1,b"OK tests/a.c100\nChecked 2 project roots, 1 failure\n")
        for listing in (final[:-1],b"a.c100\n\0",b"a.c100\nc.c100\n\0",b"b.c100\na.c100\n\0"):
            verify(rows+listing)

        # A late compiler failure or change to the inventory must not
        # display a successful prefix, even when the first roots passed.
        real = worker.with_suffix(".real")
        worker.rename(real)
        late = cases/"late.c100"
        try:
            worker.write_text(r"""#!/bin/sh
set -eu
real=${0%/*}/c100-ir.real
if [ "${3##*/}" != z.c100 ]; then exec "$real" "$@"; fi
case $FAULT in
    silent) exit 0 ;;
    swap) exec "$real" "$1" "$2" "wrong.c100" "$4" "$5" ;;
esac
"$real" "$@"
case $FAULT in
    append) printf '\000' ;;
    add) printf 'module late;' > "$LATE" ;;
    replace) "$MOVE" "$DIR" "$OLD"; "$COPY" -a "$OLD" "$DIR" ;;
esac
""")
            worker.chmod(0o700)
            for fault in ("silent","swap","append","add"):
                offline.update(FAULT=fault,LATE=str(late))
                assert not run(*args,status=2).stdout
            assert late.exists()
            late.unlink()
            for directory in (cases,locks):
                saved_dir = work/"saved dir"
                offline.update(FAULT="replace",MOVE=shutil.which("mv"),COPY=shutil.which("cp"),
                               DIR=str(directory),OLD=str(saved_dir))
                assert not run(*pinned,status=2).stdout
                assert saved_dir.exists()
                shutil.rmtree(directory)
                saved_dir.rename(directory)
        finally:
            real.replace(worker)
        assert run(*pinned).stdout.splitlines()==good
        driver.with_name("c100-ir").unlink()
        assert not run(*args, status=2).stdout
    else:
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
