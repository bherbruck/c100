"""Read-only single-file and reachable project formatting under an empty PATH."""
import argparse
import os
from pathlib import Path
import select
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
    p = subprocess.run([driver, *args], cwd=work, env=env, timeout=30, capture_output=True)
    assert p.returncode == status, (args, p.returncode, p.stdout[:300], p.stderr[:500])
    if not status:
        assert not p.stderr, p
    if status == 2:
        assert not p.stdout, p
    return p


def image():
    return {f.relative_to(work): (f.stat().st_mtime_ns, f.read_bytes()) if f.is_file() else None
            for f in work.rglob("*")}


def project_reports():
    def check(mode, data, status=2, output=b""):
        p = subprocess.run([driver.with_name("c100-plan"), "--format-project", mode],
                           cwd=work, env=offline, input=data, timeout=30, capture_output=True)
        assert (p.returncode, p.stdout, p.stderr) == (status, output, b""), (
            mode, data[:100], p.returncode, p.stdout[:100], p.stderr[:100])

    trailer = b"\0000\000+"
    clean = b"=1 0\n"
    name = b"tests/a b.c100\n"
    dirty = name + b"=1 1\n"
    check("P", b"\0001\000+", 1)
    check("P", clean + trailer, 0, clean + b"+")
    check("P", dirty + trailer, 3, dirty + b"+")
    check("D", b"$app\0" + dirty + b"+", 0, b"c100 fmt: would reformat $app/" + name)
    check("S", clean + b"+", 0, b"Checked 1 project file, 0 formatting failures\n")
    check("S", dirty + b"+\0" + dirty + trailer, 1, b"Checked 1 project file, 1 formatting failure\n")
    for bad in (b"", b"=0 0\n", b"=01 0\n", b"=16385 0\n", clean[:-1], clean + b"\n",
                clean + clean, clean + b"\0", name + clean, name * 2 + b"=2 2\n",
                name + b"=1 2\n", b"/" + dirty, b"./" + dirty, b"tests/../" + dirty,
                b"tests//" + dirty, b"a\t" + dirty, b"bad.txt\n=1 1\n"):
        check("P", bad + trailer)
    for bad in (b"", trailer[:-1], trailer + b"+", b"\0001\000+", b"\0002\000+"):
        check("P", dirty + bad)
        check("S", dirty + b"+\0" + dirty + bad)
    check("D", b"root\0" + dirty + b"++")
    check("S", dirty + b"+")
    check("S", dirty + b"+\0" + dirty.replace(b"a b", b"b a") + trailer)
    # Two valid reports may exceed the ordinary 4 MiB input limit.
    many = b"".join(f"tests/{i:05d}".encode() + b"x" * 130 + b".c100\n"
                    for i in range(16384)) + b"=16384 16384\n"
    check("S", many + b"+\0" + many + trailer, 1,
          b"Checked 16384 project files, 16384 formatting failures\n")


with tempfile.TemporaryDirectory(prefix='fmt "check" ') as tmp:
    work = Path(tmp)
    install = work / "tools installed"
    if opts.standalone:
        driver = install / "bin/c100"
        driver.parent.mkdir(parents=True)
        for name in ("c100", "c100-plan", "c100-ir", "c100-fmt"):
            shutil.copy2(CC.parent / name, driver.parent)
        formatter = driver.with_name("c100-fmt")
        utilities = work / "lock tools"
        utilities.mkdir()
        for name in ("mkdir", "mktemp", "cp", "cmp", "mv", "rm"):
            (utilities / name).symlink_to(shutil.which(name))
    else:
        (install / "build").mkdir(parents=True)
        (install / "tools").mkdir()
        driver = Path(shutil.copy2(CC, install / "build/c100"))
        formatter = Path(shutil.copy2(ROOT / "tools/format.c100", install / "tools"))
    hook = work / "clang"
    hook.write_text("#!/bin/sh\n: > invoked\nexit 2\n")
    hook.chmod(0o755)
    offline = dict(os.environ, PATH="", C100_CLANG=str(hook), TMPDIR="/unavailable")
    assert b"fmt --project DIR --check" in run("--help").stdout

    # Compare exact bytes, including comments, CRLF and an absent final newline.
    # As in ordinary fmt, tokenizable but unfinished edits are fine.
    src = work / "file ' $(touch invoked).c100"
    for data in (b"", b"module m;\n", b"module m;", b" \t\r\n",
                 b"module m;\r\ni32 f(){\n// }\n return 0; \r\n}\n",
                 "module m; // {{ π\r\n\t/* } */\n".encode(), b"{\n    x\n"):
        src.write_bytes(data)
        before = image()
        canonical = run("fmt", src).stdout
        assert run("fmt", src, "--json").stdout == canonical
        assert run("fmt", "--json", src).stdout == canonical
        p = run("fmt", src, "--check", status=int(data != canonical))
        assert not p.stdout and (b"would reformat" in p.stderr) == (data != canonical)
        assert image() == before
        src.write_bytes(canonical)
        assert not run("fmt", src, "--check").stdout
    if opts.standalone:
        # Framing must not take two bytes away from the source limit.
        src.write_bytes(b" " * (4194304 - 1) + b"\n")
        assert run("fmt", src).stdout == b"\n"
        run("fmt", src, "--check", status=1)
        src.write_bytes(b" " * 4194305)
        run("fmt", src, status=2)
    for data in (b"\xff", b"/*", b"\r", b"{" * 513):
        src.write_bytes(data)
        p = run("fmt", src, "--check", status=1)
        assert p.stderr == run("fmt", src, status=1).stderr and not p.stdout
    alias = work / "alias"
    alias.symlink_to(src)
    run("fmt", alias, "--check", status=2)
    alias.unlink()
    os.mkfifo(alias)
    run("fmt", alias, "--check", status=2)
    alias.unlink()
    run("fmt", alias, "--check", status=2)

    if not opts.standalone:
        planner = Path(shutil.copy2(ROOT / "tools/accept.c100", install / "tools"))
    shutil.copytree(ROOT / "std", install / "std")
    for project, count in [("project", 3), ("async_project", 1)]:
        report = run("fmt", "--project", ROOT / "examples" / project, "--check")
        assert f"Checked {count} project file".encode() in report.stdout

    root = work / "project $(touch invoked)"
    tests = root / "tests"
    pins = work / "reviewed pins"
    tests.mkdir(parents=True)
    (root / "support").mkdir()
    args = ("fmt", "--project", root.name, "--check")
    locked = (*args, "--locked", pins.name)
    for bad in (args[:2], args[:3], args, (*args, "--check"), (*args, "--locked"),
                (*args, "--locked", ""), (*args, "--json"), (*args, "--write"),
                (*locked, "--locked", pins), ("fmt", src, "--check", "--locked", pins)):
        run(*bad, status=2)
    (root / "unused.c100").write_text("invalid")
    (tests / "nested").mkdir()
    (tests / "nested/ignored.c100").write_text("invalid")
    shutil.copy2(hook, tests / "check.sh")
    # Toolchain imports participate in semantics and locking, never formatting.
    std = install / "std/math.c100"
    std.write_bytes(std.read_bytes() + b"  \r\n")
    assert b"would reformat" in run("fmt", std, "--check", status=1).stderr
    first = tests / "a 'quoted'.c100"
    binding = root / "support/binding.c100"
    leaf = root / "support/leaf.c100"
    shared = tests / "shared.c100"
    last = tests / "z.c100"
    first.write_text("module app; import support.binding; import tests.shared;\n"
                     "i32 main(){#check(false);return binding.get()+shared.one();}")
    binding.write_text("module support.binding;import support.leaf;import std.math;\n"
                       "pub i32 get(){return math.clamp(leaf.get(),0,42);}")
    leaf.write_text("module support.leaf; pub i32 get(){return 1;}")
    shared.write_text("module tests.shared;pub i32 one(){return 1;}")
    last.write_text("module app; import support.binding; import support.leaf;\n"
                    "async i32 go(){await yield_now();return binding.get()+leaf.get();}")
    os.link(shared, tests / "shared-copy.c100")
    order = [first, binding, leaf, shared, last]
    before = image()
    result = run(*args, status=1)
    assert result.stdout == b"Checked 5 project files, 5 formatting failures\n", result
    expected = [f"c100 fmt: would reformat {p.relative_to(work)}" for p in order]
    assert result.stderr.decode().splitlines() == expected, result
    assert image() == before
    for p in order:
        p.write_bytes(run("fmt", p).stdout)
    good = b"Checked 5 project files, 0 formatting failures\n"
    assert run(*args).stdout == good
    assert run("fmt", "--project", root.name + "/", "--check").stdout == good

    if not opts.standalone:
        writer = Path(shutil.copy2(ROOT / "tools/lock.c100", install / "tools"))
    run("lock", "--project", root, "-o", pins)
    (pins / "extra").write_text("unrelated")
    before = image()
    assert run(*locked).stdout == good
    assert run(*args[:3], "--locked", pins, "--check").stdout == good
    assert image() == before
    saved = first.read_bytes()
    first.write_bytes(saved + b"  ")
    ordinary = run(*locked, status=1)
    assert ordinary.stderr.decode().splitlines() == expected[:1]
    assert ordinary.stdout == b"Checked 5 project files, 1 formatting failure\n"

    # Even a final bad input stops formatting before the first mismatch.
    old = last.read_bytes()
    last.write_text("module bad; i32 broken(){return missing;}")
    bad = run(*args, status=1)
    assert not bad.stdout and b"E0301" in bad.stderr and b"would reformat" not in bad.stderr
    last.write_bytes(old)
    for p in (leaf, std):
        old = p.read_bytes()
        p.write_bytes(old + b" ")
        stale = run(*locked, status=1)
        assert not stale.stdout and b"E0304" in stale.stderr and b"would reformat" not in stale.stderr
        p.write_bytes(old)
    for p in (last, pins / (last.name + ".lock")):
        backup = work / "backup"
        p.rename(backup)
        p.symlink_to(backup)
        assert b"would reformat" not in run(*locked, status=2).stderr
        p.unlink()
        backup.rename(p)
    first.write_bytes(saved)

    # Do not rely on a timer. More than a 4 KiB pipe of reports forces
    # the child to wait after preflight and before its final inventory check.
    many = work / "many"
    suite = many / "tests"
    suite.mkdir(parents=True)
    dep = many / "dep.c100"
    dep.write_text("module dep; pub i32 one(){return 1;}\n")
    for i in range(32):
        case = suite / (str(i) + "x" * 200 + ".c100")
        case.write_text("module app; import dep; i32 f(){return dep.one();}")
    reviewed = work / "many-pins"
    run("lock", "--project", many, "-o", reviewed)
    for changed in (suite / "new.c100", dep, reviewed / (case.name + ".lock")):
        cmd = [driver, "fmt", "--project", many, "--check", "--locked", reviewed]
        with subprocess.Popen(cmd, cwd=work, env=offline, pipesize=4096,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                assert select.select([proc.stderr], [], [], 30)[0]
                before = changed.read_bytes() if changed.exists() else None
                changed.write_bytes(b"module late;\n")
                out, err = proc.communicate(timeout=30)
                assert proc.returncode == 2 and not out and b"would reformat" in err, (out, err[-300:])
                if before is None:
                    changed.unlink()
                else:
                    changed.write_bytes(before)
            finally:
                if proc.poll() is None:
                    proc.kill()

    # Reject a coordinator that skips a file, changes order or hides a mismatch.
    if opts.standalone:
        # The same lexer and compiler supply the file and project maps.
        # In particular a partial map cannot be a well-formed empty file.
        for flag in ("R", "K"):
            for raw in (b"", b"x", b"x\0", b"x\0\2more", b"\0\2\0\2",
                        b"x" * (4194304 + 1) + b"\0\2"):
                bad = subprocess.run([formatter, "--format-project", flag], input=raw,
                                     capture_output=True, env=offline, timeout=10)
                assert bad.returncode == 2 and not bad.stdout, (bad.returncode, raw[:40])
        engine = driver.with_name("c100-ir")
        engine.rename(work / "saved")
        engine.write_text("#!/bin/sh\nprintf 'module incomplete;'\nexit 2\n")
        engine.chmod(0o700)
        run("fmt", first, status=2)
        run(*locked, status=2)
        (work / "saved").replace(engine)
        project_reports()
        # Keep the real graph and formatter. Corrupt only their final report.
        saved_fmt = formatter.with_name("saved-fmt")
        formatter.rename(saved_fmt)
        prefix = '#!/bin/sh\n"${0%/*}/saved-fmt" "$@" >/dev/null || exit 2\n'
        for response in (r"tests/z.c100\n=5 0\n", r"=5 \0000\n", r"=5 0", r"=5 0\n\n"):
            formatter.write_text(prefix + f"printf '{response}'\n")
            formatter.chmod(0o700)
            assert b"would reformat" not in run(*locked, status=2).stderr
        # Shell command substitution would lose an extra LF on the second pass.
        formatter.write_text(prefix + "printf 'tests/z.c100\\n=5 1\\n'\n"
                             "if [ -e seen ]; then printf '\\n'; else : > seen; fi\n")
        assert b"would reformat" in run(*locked, status=2).stderr
        saved_fmt.replace(formatter)
    else:
        original = planner.read_text()
        for expr in ("0", "io_format(id + 1)"):
            planner.write_text(original.replace("auto status = io_format(id);", f"auto status = {expr};"))
            run(*args, status=2)
        planner.write_text(original.replace("return outcome;", "return 0;"))
        first.write_bytes(saved + b" ")
        run(*args, status=2)
        planner.write_text(original)
        first.write_bytes(saved)
        writer.unlink()
        run(*locked, status=2)
    assert run(*args).stdout == good
    formatter.unlink()
    run(*args, status=2)
    run("fmt", first, "--check", status=2)
    assert not (work / "invoked").exists()

print("Read-only formatting, project deduplication, locks and incomplete-plan guards passed")
