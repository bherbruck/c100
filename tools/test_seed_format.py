"""Compare the direct formatter with the installed stage-zero C100 tool."""
import argparse
from pathlib import Path
import random
import shutil
import tempfile

from test_seed_stream import ROOT, command, compile_module, tool_env

SOURCE = ROOT / "tools/format.c100"


def cases():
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
    # ordinary compiler's 262142 token cap while retaining lexer limits.
    tokens = b";" * 999999
    mapped = command([stream, "--format-map"], tokens)
    assert mapped == tokens and command([formatter], mapped) == tokens + b"\n"
    error = command([stream, "--format-map"], tokens + b";", status=1)
    assert error.startswith(b"E0100"), error
    size = b" " * 2097152
    assert command([stream, "--format-map"], size) == size
    command([stream, "--format-map"], size + b" ", status=2)
    command([formatter], size + b" ", status=2)
    expanded = command([stream, "--format-map"], b"{" * 512 + b"\n" + b"x\n" * 32769)
    command([formatter], expanded, status=2)
    command([formatter, "--check"], expanded, status=2)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stream", type=Path, required=True)
    parser.add_argument("--zero", type=Path, required=True)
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
        if args.large:
            limits(stream, programs[-1])
    print(f"Standalone formatter matched {count} inputs at O0 and O2, including exact checks and rejection")


if __name__ == "__main__":
    main()
