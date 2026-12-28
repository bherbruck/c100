"""Independent test of the command planner from a trusted local release."""
from itertools import permutations, product
from pathlib import Path
import os
import subprocess
import tarfile
import tempfile

BUILD = Path(__file__).resolve().parents[1] / "build"
NAME = "c100-ir-linux-x86_64"


def invoke(planner, data, expected):
    result = subprocess.run([planner], input=data, capture_output=True,
                            env={"PATH": ""}, timeout=10)
    assert result.returncode == expected and not result.stderr, (data, result)
    return result.stdout


def verify(planner):
    runs = 0
    for command in ("check", "lock", "build", "run"):
        for root, pin, debug, printing in product((False, True), repeat=4):
            if command == "lock" and pin:
                continue
            if command in ("check", "lock") and (debug or printing):
                continue
            flags = []
            if root:
                flags.append(["--root", "root"])
            if pin:
                flags.append(["--locked", "pin"])
            if command in ("build", "lock"):
                flags.append(["-o", "out"])
            if command in ("run", "build"):
                flags.append(["--opt", "0" if debug else "2"])
            if printing:
                flags.append(["--print-result"])
            for order in permutations(flags):
                args = [command, "source"] + [arg for pair in order for arg in pair]
                expected = [len(args)]
                for value in ("root", "pin", "out"):
                    expected.append(args.index(value) + 1 if value in args else 0)
                if command == "check":
                    expected.append(2 if pin else 1)
                elif command == "lock":
                    expected.extend([3, 11])
                else:
                    expected.extend([4 + int(pin) + 2 * int(printing), 8 if debug else 9,
                                     10, 12 if command == "run" else 11])
                data = ("\0".join(args) + "\0\0").encode()
                actual = invoke(planner, data, 0)
                assert list(map(int, actual.split())) == expected, (args, actual)
                runs += 1
    # Truncated and surplus data, prefixes, noncanonical levels, empty
    # paths and repeated selectors must never produce usable actions.
    for invalid in (
        b"", b"\0", b"build", b"check\0x\0", b"check\0x\0\0trailer",
        b"check\0x\0\0\0", b"run\0x\0--print-resultz\0\0",
        b"run\0x\0--opt\x0002\0\0", b"build\0x\0-o\0\0\0",
        b"lock\0x\0-o\0out\0--root\0dir\0--root\0other\0\0",
    ):
        assert invoke(planner, invalid, 2) == b"", invalid
    # A complete decimal return value is required. Neither malformed
    # program output nor an out-of-range value can certify a test.
    for raw, code in (
        (b"0\n", 0), (b"256\n", 3), (b"2147483647\n", 3), (b"-2147483648\n", 3),
        (b"", 2), (b"0", 2), (b"-0\n", 2), (b"0\n0\n", 2), (b"0\0\n", 2),
        (b"2147483648\n", 2), (b"-2147483649\n", 2),
    ):
        p = subprocess.run([planner, "--check"], input=raw, capture_output=True,
                           env={"PATH": ""}, timeout=10)
        assert p.returncode == code and not p.stdout and not p.stderr, (raw, p)
    full = invoke(planner, b"test\0" + b"case\0" * 256 + b"\0", 0)
    assert list(map(int, full.split())) == [257, 0, 0, 0, 13, 6, 8, 10, 14, 0, *range(2, 258)]
    print(f"Direct command planner passed {runs} valid orders and invalid framing checks")


def exercise_programs(folder):
    cli = folder / "bin/c100"
    env = dict(os.environ, TMPDIR=str(folder))
    good = 'valid $entry.c100'
    (folder / good).write_text('module ok; i32 main(){return 0;}')
    (folder / '-return').write_text('module result_test; i32 main(){return 256;}')
    trap = 'module trap; i32 main(){#check(false);return 0;}'
    (folder / 'trap').write_text(trap)
    bad = 'module bad; i32 main(){return false;}'
    (folder / 'bad').write_text(bad)
    # Each root needs a separate import base unless --root overrides it.
    for name, answer in [('left', 41), ('right', 42)]:
        directory = folder / name
        directory.mkdir()
        (directory / 'helper.c100').write_text(
            f'module helper; pub i32 answer(){{return {answer};}}')
        (directory / 'test.c100').write_text(
            f'module entry; import helper; i32 main(){{return helper.answer()-{answer};}}')

    def batch(*args, status=0, **overrides):
        result = subprocess.run([cli, "test", *args], cwd=folder, capture_output=True,
                                env={**env, **overrides}, timeout=60)
        assert result.returncode == status, (args, result)
        assert not list(folder.glob('.c100.*')), args
        return result.stdout, result.stderr

    for level in ("0", "2"):
        out, err = batch('left/test.c100', '--opt', level, 'right/test.c100')
        assert out == b'2 passed, 0 failed, 0 errors\n'
        assert err.count(b'PASS ') == 2
        out, err = batch('left/test.c100', '--root', 'right', status=1)
        assert b'Returned 1\n' in err
        out, err = batch(good, '--opt', level, 'trap', 'bad', '--', '-return', good, status=1)
        assert out == b'2 passed, 3 failed, 0 errors\n'
        t = trap.index('#check')
        b = bad.index('false')
        assert err.decode() == (
            f'TEST {good}\nPASS {good}\n'
            f'TEST trap\nT0003 at [{t},{t+14})\nFAIL (trap) trap\n'
            f'TEST bad\nE0400 at [{b},{b+5})\nFAIL (source) bad\n'
            f'TEST -return\nReturned 256\nFAIL (result) -return\n'
            f'TEST {good}\nPASS {good}\n'
        ), err

    out, err = batch('trap', 'missing', good, status=2)
    assert out == b'1 passed, 1 failed, 1 errors\n'
    assert b'ERROR (tool or input) missing' in err
    for tool in ('C100_LLC', 'C100_LD'):
        out, err = batch(good, status=2, **{tool: 'false'})
        assert out == b'0 passed, 0 failed, 1 errors\n'
        assert b'ERROR (tool or input)' in err
    for args in ([], ['--'], [good, '--opt', '1'], [good, '--opt', '2', '--opt', '0'],
                 [good, '--locked', 'pin'], [good, '-o', 'out'], [good, '--root', ''],
                 [good, '--unknown'], [good] * 257):
        out, err = batch(*args, status=2)
        assert not out and b'TEST ' not in err and b'c100 test' in err
    print("Standalone tests passed case ordering, imports, full results, traps and cleanup")


def exercise_optimizer(folder):
    cli = folder / "bin/c100"
    source = folder / "opt.c100"
    source.write_text("module demo; i32 main(){return 42;}")
    output = folder / "saved"
    tools = folder / "tools with spaces"
    tools.mkdir()
    marker = folder / "optimizer.argv"
    lower = folder / "lowered"
    opt = tools / "opt"
    # Even valid IR on stdout is unpublished if the optimizer fails.
    opt.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > optimizer.argv\ncat\nexit 1\n')
    opt.chmod(0o700)
    llc = tools / "observe"
    llc.write_text('#!/bin/sh\n: > lowered\nexit 1\n')
    llc.chmod(0o700)
    env = dict(os.environ, TMPDIR=str(folder), PATH=str(tools) + os.pathsep + os.environ["PATH"])
    requested = env.pop("C100_OPT", None)

    def command(*args, status=0, **overrides):
        p = subprocess.run([cli, *args], cwd=folder, capture_output=True, timeout=20,
                           env={**env, **overrides})
        assert p.returncode == status and not list(folder.glob(".c100.*")), (args, p)
        return p

    build = ["build", source, "-o", output, "--opt", "2", "--print-result"]
    command(*build)
    command(*build, C100_OPT="")
    command("run", source, "--opt", "0", "--print-result", C100_OPT=str(opt))
    assert not marker.exists(), "unexpected optimizer discovery"
    inode, original = output.stat().st_ino, output.read_bytes()
    for value in (str(opt), str(tools / "missing"), "true"):
        command(*build, status=2, C100_OPT=value, C100_LLC=str(llc))
        assert not lower.exists() and output.stat().st_ino == inode
        assert output.read_bytes() == original
    assert marker.read_text().splitlines() == ["-passes=default<O2>", "-S", "-o", "-", "-"]
    assert subprocess.check_output([output], timeout=5) == b"42\n"

    if requested:
        for program, trap in (
            ("i32 add(i32 n){return n+1;} i32 main(){return add(2147483647);}", b"T0001"),
            ("i32 pos(i32 n) #requires(n>0){return n;} i32 main(){return pos(0);}", b"T0004"),
        ):
            source.write_text("module demo; " + program)
            run = ["run", source, "--opt", "2", "--print-result"]
            direct = command(*run, status=101)
            optimized = command(*run, status=101, C100_OPT=requested)
            assert not direct.stdout and not optimized.stdout
            assert direct.stderr.startswith(trap + b" at [") and direct.stderr == optimized.stderr
        print("Explicit LLVM O2 retained overflow and precondition trap intervals")
    print("Optimizer selection and atomic failure checks passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        folder = Path(tmp)
        (folder / 'bin').mkdir()
        with tarfile.open(BUILD / (NAME + ".tar"), "r:") as archive:
            for tool in ("c100", "c100-plan", "c100-ir"):
                path = folder / "bin" / tool
                entry = archive.getmember(NAME + "/bin/" + tool)
                assert entry.isfile() and entry.mode == 0o755
                path.write_bytes(archive.extractfile(entry).read())
                path.chmod(0o700)
        verify(folder / "bin/c100-plan")
        exercise_programs(folder)
        exercise_optimizer(folder)
