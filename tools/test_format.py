"""Compare the C100 formatter to the Python implementation on the same token stream."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
import service

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
service.CC = CC
FORMATTER = ROOT / "tools/format.c100"


def fmt(path, status=0):
    # The CLI formatter runs in the interpreter even without Python or Clang.
    env = dict(os.environ, PATH="/nonexistent", C100_CLANG="/nonexistent/clang")
    p = subprocess.run([CC, "fmt", path], env=env, capture_output=True, timeout=20)
    assert p.returncode == status, (path, p.returncode, p.stderr)
    if status:
        assert not p.stdout and p.stderr, (path, p)
    else:
        assert not p.stderr, p.stderr
    return p.stdout


def compare(src, data):
    src.write_bytes(data)
    expected = service.format_text(src).encode("utf-8")
    actual = fmt(src)
    assert src.read_bytes() == data, "fmt overwrote the source"
    assert actual == expected, (data[:100], actual[:200], expected[:200])
    src.write_bytes(actual)
    assert fmt(src) == actual, "formatting twice changed the result"


def main():
    cases = [
        b"", b" \t ", b"\n", b"\r\n \t\r\n\n", b"module m;\t",
        b"module m;\r\ni32 main(){  \n\t\treturn 0;\t\r\n}\r\n",
        b"i32 main(){\nif(true){\n   return 1;\n} else {\nreturn 2;\n}}",
        b"module m;\n\t// {{\n/* } */\n i32 main(){\n\t/* } \n } {\n*/return 0;\t\n}",
        b"module m;\ni32 main(){\n\t\t\n /* } */ } // {\n",
        "module m; // 🌙 {{\r\ni32 main(){\n// café\n\treturn 0; // 漢字 }\n}".encode(),
        # The token-based formatter can also process unfinished edits.
        b"} }\n{\n\t x { y }\n}\n}\n",
        b"{" * 512 + b"\r\n// body\r\n" + b"}" * 512,
        b"/*" + b"}{" * 1024 + b"*/\n",
    ]
    files = [FORMATTER, ROOT / "compiler/seed.c100", *sorted((ROOT / "examples").glob("*.c100")),
             *sorted((ROOT / "std").glob("*.c100"))]
    subprocess.run([CC, "check", FORMATTER], check=True, timeout=20)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "edited source.c100"
        for data in cases:
            compare(src, data)
        for path in files:
            compare(src, path.read_bytes())
        assert fmt(FORMATTER) == FORMATTER.read_bytes()
        for bad in (b"module m;\n" + b"{" * 513, b"module m; /*", b"\xff", b"\r"):
            src.write_bytes(bad)
            fmt(src, status=1)
        fmt(src.with_name("missing.c100"), status=2)
    print(f"Formatter matched {len(cases)+len(files)} inputs and passed depth and failure checks")


if __name__ == "__main__":
    main()
