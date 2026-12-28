"""Byte offsets, maximal munch, parser recovery and nesting limits."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

CC = Path(sys.argv[1] if len(sys.argv) > 1 else "build/c100").resolve()
BAD = [
    b"\xc0\xaf", b"\xf4\x90\x80\x80", b"\xe0\x80\x80", b"\xed\xa0\x80",
    b"\xf0\x80\x80\x80", b"\xff", b"\x00", b"\r", b"\xe2\x82",
]


def check(src, data, code=None):
    src.write_bytes(data)
    p = subprocess.run([CC, "check", src, "--json"], timeout=5, capture_output=True)
    if p.returncode != int(code is not None):
        raise AssertionError((data[:100], p.returncode, p.stdout[:500], p.stderr))
    obj = json.loads(p.stdout)
    errors = obj["diagnostics"]
    if code and not any(d["code"] == code for d in errors):
        raise AssertionError((data[:100], code, errors))
    for d in errors:
        if d["file"] != str(src) or not 0 <= d["start"] <= d["end"] <= len(data):
            raise AssertionError(d)
    return errors


def main():
    with tempfile.TemporaryDirectory() as folder:
        src = Path(folder) / 'λ"\\\t\n.c100'
        for bad in BAD:
            check(src, b"module m; /*" + bad + b"*/", "E0001")
        for data in [b"\xef\xbb\xbfmodule m;", b"module m; /*", b"module m; #",
                     b"module m; 012a", b"module m; |", b"module m; 1_"]:
            check(src, data, "E0001")

        # Comments can contain non-ASCII scalars and CRLF is two bytes.
        prefix = "module m; // α🌊\r\ni32 main() { return ".encode()
        d = check(src, prefix + b"unknown; }", "E0301")[0]
        if d["start"] != len(prefix) or d["end"] != len(prefix) + 7:
            raise AssertionError(d)
        check(src, prefix + b"10 < 20 < 30; }", "E0100")
        check(src, prefix + b"true == false != true; }", "E0100")
        misplaced = prefix + b"0; } #comptime i32 x() { return 0; }"
        directive, = check(src, misplaced, "E0200")
        assert misplaced[directive["start"]:directive["end"]] == b"#comptime"
        for marker in (b"Option<>", b"Result<i32,>"):
            bad = b"module m; " + marker + b" f(){return None;}"
            err, = check(src, bad, "E0100")
            assert err["start"] == bad.index(b">") and err["end"] == err["start"] + 1
        deep = b"module m; " + b"Option<" * 2000 + b"i32" + b">" * 2000 + b" f(){return None;}"
        err, = check(src, deep, "E0100")
        assert err["start"] == len(b"module m; ") + 128 * len(b"Option<")
        check(src, b"module demo; #pure #pure i32 f(){return 0;}", "E0100")
        check(src, b"module demo; i32 main(){fn()->void {}(); return 0;}")
        check(src, b"module demo; i32 main(){fn()->void f=fn()->void{}; f(); return 0;}")
        check(src, b"module demo; i32 main(){return - /* min */ 2147483648;}")
        check(src, b"module demo; i32 main(){return -(2147483648);}", "E0401")
        for chain in [b"!" * 50000 + b"true", b"1+" * 50000 + b"1",
                      b"x" + b".a" * 50000, b"(" * 50000 + b"1" + b")" * 50000]:
            err, = check(src, prefix + chain + b"; }", "E0100")
            offset = 127 if chain.startswith((b"!", b"(")) else 1025
            assert err["start"] == len(prefix) + offset and err["end"] == err["start"] + 1, err
        # The statement, block and function also contribute to tree height.
        for ops in range(508, 513):
            value = prefix + b"1+" * ops + b"1; }"
            if ops == 508:
                check(src, value)
            else:
                d, = check(src, value, "E0100")
                assert d["start"] == {509: len(value), 510: len(value), 511: value.index(b"}"),
                                      512: value.rindex(b";")}[ops]
        errors = check(src, b"module m; i32 f(){return ;+;} i32 g(){return (;}", "E0100")
        if len(errors) != 2 or errors[0]["start"] >= errors[1]["start"]:
            raise AssertionError(errors)

        # Recovery must stay within each declaration, even across a nested
        # block, a valid lambda, a second deep parse or the error ceiling.
        first = b"module m; i32 f(){return ;+;} "
        valid = b"void ok(){fn()->void f=fn()->void{}; f();} "
        second = b"i32 g(){if(true){return (;}return 1;}"
        body = first + valid + second
        errors = check(src, body, "E0100")
        assert [d["start"] for d in errors] == [body.index(b"+"), body.index(b"(;")+1]
        nested = first + b"i32 g(){return "
        errors = check(src, nested + b"("*2000 + b"1" + b")"*2000 + b";}", "E0100")
        assert [d["start"] for d in errors] == [first.index(b"+"), len(nested)+127]
        repeated = b"module m; " + b"".join(b"void f%d(){#check();}" % i for i in range(105))
        errors = check(src, repeated, "E0100")
        assert len(errors) == 100 and all(d["code"] == "E0100" for d in errors)
        assert [d["start"] for d in errors] == [i for i in range(len(repeated)) if repeated.startswith(b");", i)][:100]

        tokens = b"<> <= >= == != -> && || % ! - #requires 0001 _b".split()
        src.write_bytes(b" /*comment*/ ".join(tokens))
        raw = subprocess.check_output([CC, "tokens", src], timeout=5)
        data = src.read_bytes()
        pairs = [map(int, line.split()) for line in raw.splitlines()]
        if [data[start:end] for start, end in pairs] != [b"<", b">", *tokens[1:]]:
            raise AssertionError(raw)
    print("Syntax, token boundaries, recovery and resource limits passed")


if __name__ == "__main__":
    main()
