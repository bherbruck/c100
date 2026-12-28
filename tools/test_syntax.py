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
        check(src, prefix + b"0; } #comptime i32 x() { return 0; }", "E0200")
        check(src, b"module demo; #pure #pure i32 f(){return 0;}", "E0100")
        check(src, b"module demo; i32 main(){fn()->void {}(); return 0;}")
        check(src, b"module demo; i32 main(){fn()->void f=fn()->void{}; f(); return 0;}")
        check(src, b"module demo; i32 main(){return - /* min */ 2147483648;}")
        check(src, b"module demo; i32 main(){return -(2147483648);}", "E0401")
        for chain in [b"!" * 50000 + b"true", b"1+" * 50000 + b"1",
                      b"x" + b".a" * 50000, b"(" * 50000 + b"1" + b")" * 50000]:
            check(src, prefix + chain + b"; }", "E0100")
        errors = check(src, b"module m; i32 f(){return ;+;} i32 g(){return (;}", "E0100")
        if len(errors) != 2 or errors[0]["start"] >= errors[1]["start"]:
            raise AssertionError(errors)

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
