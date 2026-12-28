"""Optional exact differential for the experimental integer decimal reader.

Run python3 tools/test_decimal.py [build/c100]. The oracle reads the text
as a rational and rounds directly to each requested width. A passing run
does not certify a compiler, literal grammar or floating-point backend.
"""
import ctypes as ct
from fractions import Fraction as Q
import os
from pathlib import Path
from random import Random
import re
from runpy import run_path
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG") or "clang"
oracle = run_path(str(Path(__file__).with_name("test_numerical_profile.py")))
SINGLE, DOUBLE = oracle["Binary"](32, 23), oracle["Binary"](64, 52)
SYNTAX = re.compile(rb"[+-]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[eE]([+-]?[0-9]+))?")
ERRORS = (None, "InvalidSyntax", "TooLong", "ExponentRange")
DOUBLE_ROUND = b"1.0000000596046448"


def expected(text):
    if len(text) > 1200:
        return 2, None
    match = SYNTAX.fullmatch(text)
    if not match:
        return 1, None
    if abs(int(match[1] or b"0")) > 4096:
        return 3, None
    number = Q(text.decode("ascii"))
    return 0, tuple(fmt.rounded(number, fmt.sign if text.startswith(b"-") else 0)
                    for fmt in (SINGLE, DOUBLE))


def near(dyadic, extra=3):
    """Exact decimal expansion of a positive dyadic and its decimal neighbors."""
    k = dyadic.denominator.bit_length() - 1
    assert dyadic.denominator == 2**k
    coefficient = dyadic.numerator * 5**k * 10**extra
    places = k + extra
    for delta in (-1, 0, 1):
        digits = str(coefficient + delta).zfill(places + 1)
        text = (digits[:-places] + "." + digits[-places:]).encode("ascii")
        assert len(text) <= 1200
        yield text


def rounding_cases(fmt):
    # Exercise both tie parities at zero, the normal crossover, powers
    # of two, the last finite pair and deterministic ordinary binades.
    ranks = {0, 1, 2, fmt.unit - 2, fmt.unit - 1, fmt.unit, fmt.unit + 1,
             fmt.one - 2, fmt.one - 1, fmt.one, fmt.one + 1, fmt.inf - 2}
    rng = Random(fmt.width)
    ranks.update(rng.randrange(fmt.inf - 1) for _ in range(48))
    for lo in sorted(ranks):
        midpoint = (fmt.real(lo) + fmt.real(lo + 1)) / 2
        cases = list(near(midpoint))
        assert [fmt.decimal(s.decode()) for s in cases] == [lo, lo + lo % 2, lo + 1]
        for text in cases:
            yield text
            yield b"-" + text

    # The upper midpoint is between the last finite value and the
    # next binade, which cannot be represented at this width.
    largest = fmt.real(fmt.inf - 1)
    overflow = largest + (largest - fmt.real(fmt.inf - 2)) / 2
    for text in near(overflow):
        yield text
        yield b"-" + text
    # Put the deciding digit at byte 1200. A fixed significant-digit
    # prefix cannot resolve a tie without also retaining the tail.
    for k in (fmt.f + 1, fmt.bias + fmt.f):
        midpoint = Q(1, 2**k)
        if k == fmt.f + 1:
            midpoint += 1
        yield from near(midpoint, 1198 - k)


SMOKE = (b"0", b"-0.0e+30", b"+42", b"0.1", b"-.125", b"1.e2", DOUBLE_ROUND,
         b"1.00000000000000011102230246251565404236316680908203125",
         b"16777217", b"9007199254740995", b"1e-45", b"5e-324", b"-1e-324",
         b"1.7976931348623157e308", b"-1e309", b"2e-4097", b"1e", b"1_0",
         *near(Q(1, 2**150)))


def corpus():
    yield from SMOKE
    yield from rounding_cases(SINGLE)
    yield from rounding_cases(DOUBLE)
    yield from (b"", b"+", b"-", b".", b"+.", b"-.e1", b"e1", b"1..", b"..2",
                b"1e+", b"1E--2", b"1e2.3", b" 0", b"0 ", b"NaN", b"-Inf",
                b"+Infinity", b"0x1p-24", b"4.2f", b"1\0", b"1\n", b".1e-3",
                b"-1e4096", b"+1E-4096", b"0e+4097", b"-0e-4096", b"1e4097.",
                b"1e" + b"9"*1198, b"1e" + b"0"*1198, b"0"*1200, b"1"*1201,
                b"0"*1195 + b"1e308", b"9"*1194 + b"e-1517", b"\xff"*1201,
                b"0." + b"0"*1191 + b"1e1192", b"1e" + b"0"*1195 + b"308")
    for byte in range(256):
        yield b"1" + bytes([byte]) + b"2"
    rng = Random(0xDEC1A1)
    for i in range(600):
        size = rng.randrange(1, 70) if i % 12 else rng.randrange(300, 1180)
        digits = bytes(rng.randrange(48, 58) for _ in range(size))
        point = rng.randrange(size + 1)
        power = rng.choice((-325, -324, -323, -47, -46, -45, 0, 38, 39, 308, 309,
                            rng.randrange(-324, 309))) - point + 1
        yield (rng.choice((b"", b"-", b"+")) + digits[:point] + b"." + digits[point:]
               + rng.choice((b"e", b"E")) + str(power).encode("ascii"))


def run(*cmd):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=90)
    assert p.returncode == 0, (cmd, p.returncode, p.stdout[:400], p.stderr[:500])
    return p.stdout


def program():
    code = ["module smoke;", "import tools.decimal;"]
    for i, text in enumerate(SMOKE):
        error, words = expected(text)
        code.extend([f"void sample{i}() {{", f"u8[{len(text)}] data = {list(text)};"])
        for index, width in enumerate((32, 64)):
            code.append(f"match (decimal.parse{width}(view(data,0,data.len))) {{")
            if error:
                code.append("Ok(x) => { #check(false); }")
                code.append(f"Err(e) => {{ #check(e == decimal.DecimalError.{ERRORS[error]}); }}")
            else:
                code.append(f"Ok(x) => {{ #check(x == {words[index]}); }}")
                code.append("Err(e) => { #check(false); }")
            code.append("}")
        code.append("}")
    code.append("i32 main(){")
    code.extend(f"sample{i}();" for i in range(len(SMOKE)))
    code.append("return 0;}")
    return "\n".join(code)


PROBE = """
module probe;
import tools.decimal;

i32 transform_main(slice<u8> src, slice_mut<u8> output) {
    if (output.len < 12) { return -1; }
    auto narrow = decimal.parse32(src);
    auto wide = decimal.parse64(src);
    match (narrow) {
        Err(a) => {
            match (wide) {
                Ok(x) => { return -2; }
                Err(b) => {
                    if (a != b) { return -3; }
                    if (a == decimal.DecimalError.InvalidSyntax) { return 1; }
                    if (a == decimal.DecimalError.TooLong) { return 2; }
                    if (a == decimal.DecimalError.ExponentRange) { return 3; }
                    return -4;
                }
            }
        }
        Ok(a) => {
            match (wide) {
                Err(e) => { return -5; }
                Ok(b) => {
                    u32 x = a;
                    u64 y = b;
                    usize i = 0;
                    while (i < 4) {
                        output[i] = cast<u8>(x % 256);
                        x = x / 256;
                        i = i + 1;
                    }
                    while (i < 12) {
                        output[i] = cast<u8>(y % 256);
                        y = y / 256;
                        i = i + 1;
                    }
                    return 0;
                }
            }
        }
    }
}
"""


def freestanding(work, source, opt):
    obj, lib = work / f"probe{opt}.o", work / f"probe{opt}.so"
    run(CC, "build", source, "--root", ROOT, "--freestanding", "--opt", opt, "-o", obj)
    assert not run("nm", "-u", obj).strip()
    run(CLANG, "-shared", obj, "-o", lib)
    transform = ct.CDLL(str(lib)).c100_transform
    transform.argtypes = (ct.POINTER(ct.c_uint64), ct.c_size_t, ct.c_char_p, ct.c_size_t,
                          ct.POINTER(ct.c_ubyte), ct.c_size_t, ct.POINTER(ct.c_int32))
    transform.restype = ct.c_int
    scratch = (ct.c_uint64 * 16384)()
    output = (ct.c_ubyte * 13)()
    status = ct.c_int32()
    for count, text in enumerate(corpus(), 1):
        code, words = expected(text)
        ct.memset(output, 165, len(output))
        trap = transform(scratch, len(scratch), text, len(text), output, len(output), ct.byref(status))
        assert trap == 0 and status.value == code, (opt, count, text, trap, status.value, code)
        data = b"\xa5" * 12 if code else struct.pack("<IQ", *words)
        assert bytes(output) == data + b"\xa5", (opt, count, text, bytes(output), data)
    return count


def main():
    if not __debug__:
        raise SystemExit("Run without Python optimization")
    assert SINGLE.decimal(DOUBLE_ROUND.decode()) == SINGLE.one + 1
    assert SINGLE.rounded(DOUBLE.real(DOUBLE.decimal(DOUBLE_ROUND.decode()))) == SINGLE.one
    run(CC, "check", ROOT / "tools/decimal.c100")
    with tempfile.TemporaryDirectory(dir=ROOT / "build", prefix="decimal tests ") as tmp:
        work = Path(tmp)
        smoke, probe, exe = work / "smoke.c100", work / "probe.c100", work / "run"
        smoke.write_text(program())
        probe.write_text(PROBE)
        run(CC, "run", smoke, "--root", ROOT)
        for level in ("0", "2"):
            run(CC, "build", smoke, "--root", ROOT, "--opt", level, "-o", exe)
            run(exe)
            count = freestanding(work, probe, level)
    print(f"Experimental decimal conversion passed {count} inputs at both widths and optimization levels.")


if __name__ == "__main__":
    main()
