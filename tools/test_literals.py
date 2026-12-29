"""Stage-zero decimal token boundaries and direct, exact IEEE conversion."""
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from test_decimal import DOUBLE, DOUBLE_ROUND, SINGLE, corpus, near

ROOT = Path(__file__).resolve().parents[1]
C100 = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT/"build/c100").resolve()
GRAMMAR = re.compile(rb"[0-9]+(?:[.][0-9]+)?(?:[eE]([+-]?[0-9]+))?")

# The probe supplies a delimited span with surrounding digits. Conversion
# must observe exactly the bytes in the span, even for embedded nulls.
PROBE = r"""
#include "decimal.h"
#include <assert.h>
#include <inttypes.h>

int main(void) {
    char data[1500];
    Context ctx = {0};
    Source s = {.data = data, .length = sizeof data};
    uint64_t bits = 17;
    data[0] = '3';
    assert(!decimal_bits(&ctx, (Span){&s, 0, 1}, 16, &bits));
    assert(!decimal_bits(&ctx, (Span){&s, 5, 3}, 32, &bits));
    assert(!decimal_bits(&ctx, (Span){&s, 0, UINT32_MAX}, 64, &bits));
    assert(!decimal_bits(&ctx, (Span){NULL, 0, 1}, 32, &bits));
    assert(!decimal_bits(&ctx, (Span){&s, 0, 1}, 32, NULL));
    assert(bits == 17);
    int hi;
    while ((hi = getchar()) != EOF) {
        int lo = getchar();
        assert(lo != EOF);
        size_t n = (size_t)(hi * 256 + lo);
        assert(n + 2 <= sizeof data);
        assert(fread(data + 1, 1, n, stdin) == n);
        data[n + 1] = '7';
        for (unsigned width = 32; width <= 64; width += 32) {
            bits = UINT64_MAX;
            if (decimal_bits(&ctx, (Span){&s, 1, n + 1}, width, &bits))
                printf("%" PRIu64 "\n", bits);
            else {
                assert(bits == UINT64_MAX);
                puts("-");
            }
        }
    }
    assert(!ctx.errors && !ctx.failed && !ferror(stdin));
    return 0;
}
"""


def numbers():
    # tools.decimal parses signed text and permits missing digits on
    # either side of a point. A source token is deliberately narrower.
    for text in corpus():
        yield text
        if text.startswith((b"-", b"+")):
            yield text[1:]
    for e in range(-126, 128):
        a = Fraction(2)**e
        yield from near(a + a / (2 * SINGLE.unit))
    for e in range(-1022, 1024, 13):
        a = Fraction(2)**e
        yield from near(a + 3 * a / (2 * DOUBLE.unit))
    for token in (b"0.0e+4096", b"0.0e-4097", b"1e4096", b"1e-4096", b"1.0e+4097",
                  b"1" * 1194 + b"e-1517", b"1" * 1195 + b"e-1517", b"1" * 1200,
                  b"0" * 1197 + b"1.0", b"1e-" + b"0" * 1196 + b"1"):
        yield token


def expected(text):
    match = GRAMMAR.fullmatch(text)
    if not match or len(text) > 1200 or abs(int(match[1] or b"0")) > 4096:
        return ("-", "-")
    q = Fraction(text.decode("ascii"))
    return (str(SINGLE.rounded(q)), str(DOUBLE.rounded(q)))


def run(*args, data=None, status=0):
    p = subprocess.run(args, input=data, capture_output=True, cwd=ROOT, timeout=45)
    assert p.returncode == status, (args, p.returncode, p.stdout[-256:], p.stderr[-1024:])
    return p.stdout


def oracle(work):
    cases = list(dict.fromkeys(numbers()))
    results = [expected(text) for text in cases]
    # Rounding first to binary64 loses the deciding bit for this witness.
    f, d = results[cases.index(DOUBLE_ROUND)]
    assert int(f) == SINGLE.one + 1 and SINGLE.rounded(DOUBLE.real(int(d))) == SINGLE.one
    data = b"".join(len(x).to_bytes(2, "big") + x for x in cases)
    probe, exe = work/"probe.c", work/"probe"
    probe.write_text(PROBE)
    flags = ["-std=c99", "-Wall", "-Wextra", "-Wpedantic", "-Werror", "-Ibootstrap"]
    if os.environ.get("C100_LITERAL_SANITIZE") == "1":
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-pie", "-no-pie"]
    for opt in ("-O0", "-O2"):
        run(os.environ.get("CC", "cc"), *flags, opt, probe, "bootstrap/decimal.c", "-o", exe)
        lines = run(exe, data=data).decode("ascii").splitlines()
        assert len(lines) == 2 * len(cases)
        for i, (text, want) in enumerate(zip(cases, results)):
            got = tuple(lines[2*i:2*i+2])
            assert got == want, (opt, text, want, got)
    return len(cases)


def lexer(src):
    for source, tokens in [
        ("1.field 1.e2 1.0.len", "1 . field 1 . e2 1.0 . len"),
        ("0.001 2e+10 00E-00 12.3E7 4e0", "0.001 2e+10 00E-00 12.3E7 4e0"),
        ("-0.0+3e-2*1.25E+3", "- 0.0 + 3e-2 * 1.25E+3"),
        ("2/* .0 */.x 7. .5 2..3", "2 . x 7 . . 5 2 . . 3"),
        ("f32 f64 f32x 12-34 0012[0]", "f32 f64 f32x 12 - 34 0012 [ 0 ]"),
    ]:
        src.write_text(source)
        spans = [map(int, line.split()) for line in run(C100, "tokens", src).splitlines()]
        assert [source[a:b] for a, b in spans] == tokens.split()
    prefix = "module demo; i32 main(){return "
    for bad in ("1e", "1E+", "1.5e-", "12Eword", "1.02e+f", "7.2E42abc", "1.2f",
                "99foo", "1_2", "0x10"):
        src.write_text(prefix + bad + ";}")
        result = json.loads(run(C100, "check", src, "--json", status=1))
        diagnostic, = result["diagnostics"]
        assert diagnostic["code"] == "E0001", result
        assert (diagnostic["start"], diagnostic["end"]) == (len(prefix), len(prefix)+len(bad))
    for bad in (".5", "1.", "1.2.3", "1e--2", "1.e2"):
        src.write_text(prefix + bad + ";}")
        run(C100, "check", src, status=1)
    for name in ("f32", "f64"):
        src.write_text(f"module demo; i32 {name}(){{return 0;}}")
        run(C100, "check", src)
        src.write_text(f"module demo; type {name}=i32;")
        result = json.loads(run(C100, "check", src, "--json", status=1))
        assert result["diagnostics"][0]["code"] == "E0302"


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization")
    with tempfile.TemporaryDirectory(prefix="decimal tokens ") as folder:
        lexer(Path(folder)/"source.c100")
        count = oracle(Path(folder))
    print(f"Decimal token boundaries and {count} inputs passed at both widths, -O0 and -O2.")
