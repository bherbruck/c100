"""Differential tests for the C100 Markdown generator and its checked inputs."""
import difflib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
# Only the independent oracle may use Python. The compiler and lexer live
# beside the tool's source and do not need an installed external command.
ISOLATED = dict(os.environ, PATH="/nonexistent", C100_CLANG="/nonexistent/clang")
COMMENTS = """module examples.docs;
type Number = i32;
enum Problem { small, large };
type Checked = Result<Number,Problem>;

// detached

// First line 🌙  \t
    //\t
  // Second line with //, quotes " and braces { }.
  \tpub #pure
Checked checked(Number n)
    #requires(n >= 0)
{
    if(n == 0){return Err(Problem.small);}
    return Ok(n);
}

// skip this one
/* Block comments interrupt adjacent line comments. */
i32 private() {return 42;}

// This comment is separated by an empty line.
 \t
Option<Number> empty() {return None;}

// A tab\tinside, café, and a closing brace }.
async Checked delayed(Number n) {
    await yield_now();
    return checked(n);
}

type Unary = fn(i32)->i32;
i32 invoke(Unary f, i32 n) {return f(n);}
"""
TEMPLATES = """module mixed;
i32 first() { return 1; }
// This template has no uses.
T unused<T, E>(T x, E ignored) {return x;}
// No blank between the comment and the next declaration.
T id<T>(T x) { return x; }
i32 last() {
    u8 a=id::<u8>(40);
    return cast<i32>(a) + id::<i32>(2);
}
"""
INLINE = """module typography;
i32 value() // comment before the body\u00a0\u3000 \t
{return 42;} i32 second(){return value();}
/// A third slash belongs to the text.
//\t\N{EM SPACE}Keep Unicode spaces in comment bodies\N{EM SPACE}
i32 third(){return second();}"""


def doc(path, status=0):
    p = subprocess.run([CC, "doc", path], env=ISOLATED, capture_output=True, timeout=20)
    assert p.returncode == status, (path, p.returncode, p.stderr)
    return p.stdout


def compare(path):
    before = path.read_bytes()
    expected = subprocess.check_output(
        [sys.executable, ROOT / "tools/service.py", "--compiler", CC, "doc", path], timeout=20)
    actual = doc(path)
    assert actual == expected, (path, "".join(difflib.unified_diff(
        expected.decode().splitlines(True), actual.decode().splitlines(True),
        fromfile="reference", tofile="C100"))[:2000])
    assert path.read_bytes() == before, path
    return actual


def main():
    files = [*sorted((ROOT / "examples").glob("*.c100")),
             *sorted((ROOT / "std").glob("*.c100")), ROOT / "tools/doc.c100",
             ROOT / "compiler/seed.c100"]
    for path in files:
        compare(path)
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory) / "documented module.c100"
        src.write_bytes(b"module empty;")
        assert compare(src) == b"# empty\n"
        for newline in ("\n", "\r\n"):
            for text in (COMMENTS, TEMPLATES, INLINE):
                src.write_bytes(text.replace("\n", newline).encode())
                output = compare(src)
                if text == COMMENTS:
                    assert b"detached" not in output and b"skip this" not in output
                    assert b"Error alternatives examples.docs.Problem.small, examples.docs.Problem.large" in output
                    assert b"Inferred effects unknown" in output
                elif text == TEMPLATES:
                    assert output.count(b"## id\n") == 1 and b"Generic type parameters T, E" in output
        src.write_bytes(b"module invalid; i32 value(){return missing;}")
        error = json.loads(doc(src, 1))
        assert not error["ok"] and error["diagnostics"][0]["code"] == "E0301", error
        missing = json.loads(doc(src.with_name("missing.c100"), 2))
        assert not missing["ok"] and missing["diagnostics"] == [], missing
    print(f"C100 docs matched Python on {len(files)+7} inputs including CRLF and generic templates")


if __name__ == "__main__":
    main()
