"""Contextual generic, effect and typed error syntax, including live re-resolution."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("compiler", nargs="?", type=Path)
parser.add_argument("--standalone", action="store_true", help="test a standalone generic live snapshot")
options = parser.parse_args()
default = "build/c100-ir-linux-x86_64/bin/c100" if options.standalone else "build/c100"
CC = Path(options.compiler or default).resolve()
SOURCE = """module extension;
#effects() #noblock T identity<T>(T x) { return x; }
Result<i32,Option<i32>> ok(i32 x) { return Ok(x); }
Result<i32,Option<i32>> negate(i32 x) {
    Result<i32,Option<i32>> r = identity::<Result<i32,Option<i32>>>(ok(x));
    return Ok(-r?);
}
void match(i32 x) { #check(x == 0); }
i32 main() {
    match(0);
    fn(i32) -> Result<i32,Option<i32>> f = negate;
    match (f(-42)) { Ok(n) => { return n; } Err(e) => { return 0; } }
}
"""


def check(src, text, expected=None):
    src.write_text(text, encoding="utf-8")
    p = subprocess.run([CC, "check", src, "--json"], timeout=5, capture_output=True)
    assert p.returncode == int(expected is not None), (p, text[:100])
    result = json.loads(p.stdout)
    if expected:
        assert expected in [d["code"] for d in result["diagnostics"]], result
    return result


def test_reuse(src):
    # Parsed declarations retain their source order while semantic checking
    # moves templates and appends specialized instances to a separate list.
    src.write_text(SOURCE)
    with subprocess.Popen([CC, "live", src], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True) as proc:
        def request(cmd):
            print(cmd, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        try:
            assert json.loads(proc.stdout.readline())["ok"]
            src.write_text("// shift byte offsets\n" + SOURCE)
            edited = request("reload 1")
            if options.standalone:
                # The installed checker still rebuilds snapshots with templates.
                assert edited["ok"] and edited["syntax_reused"] == edited["semantic_reused"] == 0, edited
                assert edited["semantic_checked"] == 5, edited
            else:
                assert edited["ok"] and edited["syntax_reused"] == 5, edited
            assert request("call main")["value"] == 42
            # A newly visible ordinary function takes priority over a
            # contextual constructor, even in cached declaration syntax.
            conflict = SOURCE + "i32 Ok(i32 n) { return n; }\n"
            clean = check(src, conflict, "E0400")
            rejected = request("reload 2")
            assert not rejected["ok"] and rejected["revision"] == 2
            expected = clean["diagnostics"]
            if options.standalone:
                # Live diagnostics carry the code and source-relative byte range.
                expected = [{k: d[k] for k in ("code", "start", "end")} for d in expected]
            assert rejected["diagnostics"] == expected
            assert request("call main")["value"] == 42
        finally:
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=5) == 0


def main():
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory) / "extension.c100"
        check(src, SOURCE)
        lexed = subprocess.check_output([CC, "tokens", src], timeout=5)
        spans = [map(int, line.split()) for line in lexed.splitlines()]
        tokens = [SOURCE[start:end] for start, end in spans]
        assert "::" in tokens and "?" in tokens and tokens.count("=>") == 2
        for old, new in [
            ("identity<T>", "identity<>"),
            ("identity<T>", "identity<T,>"),
            ("::<Result<i32,Option<i32>>>", "::<i32,>"),
            ("::<Result<i32,Option<i32>>>", "::<>"),
            ("::<Result<i32,Option<i32>>>", "::"),
            ("#effects()", "#effects(alloc,)"),
            ("#noblock", "#noblock #noblock"),
            ("Ok(n) =>", "Ok(n)"),
            ("Ok(n) =>", "Ok(n,m) =>"),
            ("Option<i32>", "Option<>"),
            ("r?", "r" + "?" * 2000),
            ("Option<i32>", "Option<" * 2000 + "i32" + ">" * 2000),
        ]:
            check(src, SOURCE.replace(old, new, 1), "E0100")
        test_reuse(src)
    if options.standalone:
        print("Contextual syntax, depth limits, live template rebuild and rollback passed")
    else:
        print("Contextual syntax, nested type arguments, depth limits and live template reuse passed")


if __name__ == "__main__":
    main()
