"""Exercise the installed example suite away from the compiler and project."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
DIRECT = "--standalone" in sys.argv[2:]
ENV = dict(os.environ, PATH="", C100_CLANG="/missing-clang")
SYNC = """module demo; import std.sample;
i32 main(){ #check(sample.one() == 1); return sample.two() - 2; }
"""
ASYNC = """module other; import std.sample;
async i32 example(){ await yield_now(); return sample.one() - 1; }
"""
API = """module std.sample;
pub i32 one(){return 1;}
pub i32 two(){return 2;}
"""


def run(compiler, status=0, *extra):
    p = subprocess.run([compiler, "test", "--examples", *extra], cwd=project, env=ENV,
                       text=True, capture_output=True, timeout=30)
    assert p.returncode == status, (compiler, p.returncode, p.stdout[-500:], p.stderr[:500])
    return p.stdout, p.stderr


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp) / "installed with spaces"
    project = Path(tmp) / "project"
    for path in [project / "examples", root / "std", root / "examples", root / "tools", root / "build"]:
        path.mkdir(parents=True)
    (project / "examples/invalid.c100").write_text("unrelated invalid source")
    out, err = run(CC)
    if DIRECT:
        assert "PASS examples/partial.c100" in out and "PASS examples/wire.c100" in out
        assert out == run(ROOT/"build/c100")[0]
    assert "PASS examples/channels.c100" in out and "PASS examples/retry.c100" in out
    assert "PASS examples/radical.c100" in out
    assert out.endswith("Ran 29 examples covering 77 library functions, 0 failures\n") and not err
    for options in (("--stage", "all"), ("--json",), ("--project", str(project))):
        run(CC, 2, *options)

    driver = root / "build/c100"
    shutil.copy2(CC, driver)
    if DIRECT:
        for name in ("c100-plan", "c100-ir"):
            shutil.copy2(CC.parent/name, driver.parent/name)
        assert run(driver, 2)[0] == ""  # No library or applications yet.
    tool = root / "tools/discover.c100"
    shutil.copyfile(ROOT / "tools/discover.c100", tool)
    lib = root / "std/sample.c100"
    lib.write_text(API)
    main = root / "examples/demo.c100"
    async_entry = root / "examples/other.c100"
    main.write_text(SYNC)
    async_entry.write_text(ASYNC)
    # This unreferenced source must never execute.
    (root / "examples/ignored.c100").write_text("module ignored;i32 main(){#check(false);return 0;}")
    expected = ("PASS examples/demo.c100\nPASS examples/other.c100\n"
                "Ran 2 examples covering 2 library functions, 0 failures\n")
    assert run(driver) == (expected, "")

    # A coverage failure must stop before the first program, even a failing one.
    main.write_text(SYNC.replace("1);", "0);"))
    lib.write_text(API + "pub i32 missing(){return 3;}")
    out, err = run(driver, 1)
    assert not out and "no published example for std.sample.missing" in err and "T0003" not in err
    lib.write_text(API)
    out, err = run(driver, 1)
    assert "T0003 at [" in err and "PASS examples/other.c100" in out and "1 failure" in out
    async_entry.write_text(ASYNC.replace("await yield_now();", "await yield_now(); #check(false);"))
    out, err = run(driver, 1)
    assert err.count("T0003 at [") == 2 and "2 failures" in out
    main.write_text(SYNC.replace(" - 2;", " + 254;"))
    async_entry.write_text(ASYNC.replace(" - 1;", " - 257;"))
    out, err = run(driver, 1)
    assert "2 failures" in out and "returned 256" in err and "returned -256" in err

    main.write_text(SYNC)
    async_entry.write_text(ASYNC.replace("await yield_now();", "while(true){await yield_now();}"))
    out, err = run(driver, 2)
    assert "execution limits" in err and "0 failures" not in out
    async_entry.write_text(ASYNC)
    main.write_text(SYNC.replace("== 1);", "== 1); while(true){}"))
    out, err = run(driver, 2)
    assert "execution limits" in err and "0 failures" not in out
    main.write_text("module demo; import std.sample; i32 main(){return missing;}")
    out, err = run(driver, 2)
    assert "E0301" in err and not out
    main.write_text(SYNC)
    if DIRECT:
        # Mutate the graph after discovery and before the first instruction.
        stream = driver.parent/"c100-ir"
        stream.rename(driver.parent/"compiler")
        stream.write_text(r"""#!/bin/sh
dir=${0%/*}
if [ "$1" = --test-case ] && [ "$2" = --eval-project ]; then
    printf '\n' >> "$dir/../std/sample.c100"
fi
exec "$dir/compiler" "$@"
""")
        stream.chmod(0o700)
        out, err = run(driver, 2)
        assert not out and "E0304" in err, (out, err)
        # A malformed producer cannot simulate success or a program trap.
        lib.write_text(API)
        for text, code in [(r"0", 0), (r"0\n\n", 0), (r"0\000\n", 0),
                           (r"0\n1\n", 0), (r"2147483648\n", 0), (r"-0\n", 0),
                           (r"0\n", 101), (r"T0003 at [2,1)\n", 101),
                           (r"T9999 at [1,2)\n", 101), (r"T0001 at [0,8388609)\n", 101),
                           (r"T0003 at [1,2)\n\n", 101), (r"", 142)]:
            stream.write_text(f"""#!/bin/sh
if [ "$1" = --test-case ] && [ "$2" = --eval-project ]; then
    printf '{text}'
    exit {code}
fi
exec "{stream.parent}/compiler" "$@"
""")
            out, err = run(driver, 2)
            assert not out and "invalid example" in err, (text, code, out, err)

        def summary(frame, expected):
            result = subprocess.run([driver.parent/"c100-plan", "--interpret"],
                                    input=b"\0Y"+frame, env=ENV, capture_output=True, timeout=5)
            assert result.returncode == expected, (frame, result)
            return result.stdout

        for frame in (b"2 1 0\0", b"1 1 00\0", b"1 1 2\0", b"1 1 0\0x",
                      b"1 0 0\0", b"01 2 1\0", b"1 1 0"):
            assert not summary(frame, 2)
        assert summary(b"2 3 01\0", 1) == b"Ran 2 examples covering 3 library functions, 1 failures\n"
        stream.unlink()
        (driver.parent/"compiler").rename(stream)
        lib.write_text(API)
        main.unlink()
        main.symlink_to(async_entry)
        assert not run(driver, 2)[0]
        main.unlink()
        main.write_text(SYNC)
        assert run(driver) == (expected, "")
    else:
        tool.write_text(tool.read_text().replace("return testExamples(count, samples);", "return 0;"))
        assert not run(driver, 2)[0]

print("Installed library example coverage, full results, async tasks, traps and execution limits passed")
