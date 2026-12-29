"""Compare the direct formatter with the installed stage-zero C100 tool."""
import argparse
import os
from pathlib import Path
import random
import shutil
import subprocess
import tempfile

from test_seed_stream import ROOT, command, compile_module, tool_env

SOURCE = ROOT / "tools/format.c100"


def cases():
    from test_seed_parallel_map import INDEXED, PAIR
    yield PAIR.replace("{ left =", "{\nleft =").replace("; right =", ";\nright =").replace("job(b); }", "job(b);\n}").encode()
    yield INDEXED.replace("{ output[position]", "{\noutput[position]").replace(
        "input[position]); }", "input[position]);\n}").encode()
    yield from (
        b"", b" \t ", b"\r\n", b" \t\n\r\n  ", b"module m;\t",
        b"module m;\r\ni32 main(){  \n\treturn 0;\t\r\n}\r\n",
        b"} }\n{\n\t x { y }\n}\n}\n",
        b"module m;\n\t// {{\n/* } */\n i32 main(){\n\t/* } \n } {\n*/return 0;\t\n}",
        b"module m;\ni32 main(){\n\t\t\n /* } */ } // {\n",
        b"module m;\ni32 f(){\nif(true){\n1.23e-5;\n} else {\n  #check(false);\n}}",
        "module m; // 🌙 {{\r\ni32 main(){\n// café\n\treturn 0; // 漢字 }\n}".encode(),
        b"{" * 512 + b"\r\n// body\r\n" + b"}" * 512,
        b"/*" + b"}{" * 1024 + b"*/\n",
    )
    rng = random.Random(1481)
    for _ in range(12):
        parts = [b"{", b"}", b"/* { \n} */", b"// } {", b"42", b"\t", b" ", b"foo();"]
        yield b"".join(b" ".join(rng.choices(parts, k=6)) + rng.choice([b"\r\n", b"\n"])
                       for _ in range(20))
    for path in (SOURCE, ROOT / "compiler/seed.c100", *sorted((ROOT / "examples").glob("*.c100")),
                 *sorted((ROOT / "std").glob("*.c100"))):
        yield path.read_bytes()


def trace(folder, args, source):
    log = folder / "trace"
    result = command([shutil.which("strace"), "-f", "-qq", "-o", log, "-e",
                      "trace=execve,execveat,open,openat,openat2,creat", *args], source)
    calls = log.read_text().splitlines()
    assert len(calls) == 1 and "execve(" in calls[0] and calls[0].endswith("= 0"), calls
    return result


def limits(stream, formatter):
    # No full token table is needed, so formatting may exceed the
    # ordinary compiler's 524285 token cap while retaining lexer limits.
    tokens = b";" * 999999
    mapped = command([stream, "--format-map"], tokens)
    assert mapped == tokens and command([formatter], mapped) == tokens + b"\n"
    error = command([stream, "--format-map"], tokens + b";", status=1)
    assert error.startswith(b"E0100"), error
    size = b" " * 4194304
    assert command([stream, "--format-map"], size) == size
    command([stream, "--format-map"], size + b" ", status=2)
    command([formatter], size + b" ", status=2)
    expanded = command([stream, "--format-map"], b"{" * 512 + b"\n" + b"x\n" * 32769)
    command([formatter], expanded, status=2)
    command([formatter, "--check"], expanded, status=2)


def project_checks(folder, cli, zero, trace_calls):
    offline = {"PATH": "", "LC_ALL": "C", "TMPDIR": "/unavailable"}

    def run(tool, *args, status=0, env=offline):
        p = subprocess.run([tool, *args], cwd=folder, capture_output=True, env=env, timeout=30)
        assert p.returncode == status, (args, p.returncode, p.stdout[:200], p.stderr[:300])
        return p.stdout, p.stderr

    for sample in ("project", "async_project"):
        args = ("fmt", "--project", ROOT / "examples" / sample, "--check")
        assert run(cli, *args) == run(zero, *args)
    project = folder / "project $(touch invoked)"
    tests = project / "tests"
    tests.mkdir(parents=True)
    pins = folder / "reviewed pins"
    args = ("fmt", "--project", project.name, "--check")
    locked = (*args, "--locked", pins)
    for bad in (args, args[:3], (*args, "--check"), (*args, "--write"), (*args, "--json"),
                (*args, "--entry"), (*args, "--locked"), (*locked, "--locked", pins)):
        assert not run(cli, *bad, status=2)[0]

    (project / "support").mkdir()
    (project / "unused.c100").write_text("invalid")
    (tests / "nested").mkdir()
    (tests / "nested/ignored.c100").write_text("invalid")
    first = tests / "a 'quoted'.c100"
    binding = project / "support/binding.c100"
    leaf = project / "support/leaf.c100"
    shared = tests / "shared.c100"
    last = tests / "z.c100"
    first.write_text("module app; import support.binding; import tests.shared;\n"
                     "i32 main(){#check(false);return binding.get()+shared.one();}")
    binding.write_text("module support.binding;import support.leaf;import std.math;\n"
                       "pub i32 get(){return math.clamp(leaf.get(),0,42);}")
    leaf.write_bytes(b"module support.leaf; pub i32 get(){\r\n/* { */\nreturn 1; // }\n}\n")
    shared.write_text("module tests.shared;pub i32 one(){return 1;}  \n")
    last.write_text("module app; import support.binding; import support.leaf;\n"
                    "async i32 go(){await yield_now();return binding.get()+leaf.get();}")
    os.link(shared, tests / "shared-copy.c100")
    order = (first, binding, leaf, shared, last)
    before = [p.read_bytes() for p in order]
    report = run(cli, *args, status=1)
    assert report == run(zero, *args, status=1)
    assert report[0] == b"Checked 5 project files, 5 formatting failures\n"
    assert report[1].decode().splitlines() == [
        f"c100 fmt: would reformat {p.relative_to(folder)}" for p in order]
    assert before == [p.read_bytes() for p in order]
    for path in order:
        path.write_bytes(run(zero, "fmt", path)[0])
    clean = (b"Checked 5 project files, 0 formatting failures\n", b"")
    assert run(cli, *args) == run(zero, *args) == clean
    run(cli, "lock", "--project", project, "-o", pins, env=os.environ)
    (pins / "extra").write_text("unrelated")
    assert run(cli, *locked) == run(cli, *args[:3], "--locked", pins, "--check") == clean
    if trace_calls:
        log = folder / "format-project.log"
        assert run(shutil.which("strace"), "-f", "-qq", "-o", log, "-e",
                   "trace=execve,execveat,socket,connect", cli, *locked) == clean
        calls = log.read_text().splitlines()
        actual = [s.split('"')[1] for s in calls if 'execve("' in s]
        assert set(actual) == {str(cli), *(str(cli.with_name("c100-" + n)) for n in ("plan", "ir", "fmt"))}
        assert not any(k in line for line in calls for k in ("socket(", "connect(", "execveat(")), calls

    first.write_bytes(first.read_bytes() + b"  ")
    assert run(cli, *locked, status=1) == run(zero, *args, status=1)
    for target, code in ((last, b"E0301"), (leaf, b"E0304")):
        saved = target.read_bytes()
        if target == last:
            target.write_text("module bad; i32 broken(){return missing;}")
        else:
            target.write_bytes(saved + b" ")
        out, err = run(cli, *(args if target == last else locked), status=1)
        assert not out and code in err and b"would reformat" not in err, err
        target.write_bytes(saved)
    for target in (last, pins / (last.name + ".lock")):
        backup = folder / "backup"
        target.rename(backup)
        target.symlink_to(backup)
        assert not run(cli, *locked, status=2)[0]
        target.unlink()
        os.mkfifo(target)
        assert not run(cli, *locked, status=2)[0]
        target.unlink()
        backup.rename(target)
    assert not (folder / "invoked").exists()

    # Incomplete joins and incomplete formatter records must not look clean.
    ir = cli.with_name("c100-ir")
    graph = b"\4\1" + bytes(16) + b"module x;\0tests/x.c100\0"
    for omitted in (b"\4" + graph, graph + b"\4"):
        command([ir, "--format-project", "J"], omitted * 2 + b"\2", status=2)
    fmt = cli.with_name("c100-fmt")
    record = b"\1tests/x.c100\0module x;\0"
    for data in (b"", record, record[:-1] + b"\2", record + b"\2trailing",
                 b"\1bad\nname\0x\0\2", b"\2"):
        command([fmt, "--format-project", "C"], data, status=2)
    command([fmt, "--format-project", "C"], b"\3", status=1)
    print("Standalone project formatting matched stage zero with ordered, locked and rejected graphs")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stream", type=Path, required=True)
    parser.add_argument("--zero", type=Path, required=True)
    parser.add_argument("--cli", type=Path, help="installed bin/c100 for project checks")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--large", action="store_true")
    args = parser.parse_args()
    stream = args.stream.resolve()
    zero = args.zero.resolve()
    module = command([stream, "--compiler"], SOURCE.read_bytes())
    tools = tool_env()
    with tempfile.TemporaryDirectory(prefix="C100 fmt $ ") as tmp:
        folder = Path(tmp)
        src = folder / "source '() file.c100"
        programs = [compile_module(folder, f"fmt{level}", module, level, tools)[1] for level in (0, 2)]
        for count, data in enumerate(cases(), 1):
            src.write_bytes(data)
            expected = command([zero, "fmt", src])
            assert src.read_bytes() == data
            mapped = command([stream, "--format-map"], data)
            assert mapped.replace(b"\xfe", b"{").replace(b"\xff", b"}") == data
            checked = command([stream, "--format-map"], expected)
            for formatter in programs:
                assert command([formatter], mapped) == expected, count
                assert command([formatter], checked) == expected, count
                command([formatter, "--check"], mapped, status=int(data != expected))
                command([formatter, "--check"], checked)

        for bad in (b"module m; /*", b"// \xfe", b"/*\xff*/", b"\xef\xbb\xbf", b"\0",
                    b"\r", b"0x4", b"module m;\n{ 1e+", b"//\xed\xa0\x80"):
            src.write_bytes(bad)
            command([zero, "fmt", src], status=1)
            error = command([stream, "--format-map"], bad, status=1)
            assert error.startswith(b"E0001"), (bad, error)
        deep = b"module m;\n" + b"{" * 513
        src.write_bytes(deep)
        command([zero, "fmt", src], status=1)
        mapped = command([stream, "--format-map"], deep)
        for formatter in programs:
            command([formatter], mapped, status=1)
            command([formatter, "--check"], mapped, status=1)
            command([formatter, "--tokens"], mapped, status=2)
        if args.trace:
            marker = trace(folder, [stream, "--format-map"], b"{\n/* } */\n}\n")
            assert marker == b"\xfe\n/* } */\n\xff\n"
            assert trace(folder, [programs[-1]], marker) == b"{\n    /* } */\n}\n"
        if args.cli:
            project_checks(folder, args.cli.resolve(), zero, args.trace)
        if args.large:
            limits(stream, programs[-1])
    print(f"Standalone formatter matched {count} inputs at O0 and O2, including exact checks and rejection")


if __name__ == "__main__":
    main()
