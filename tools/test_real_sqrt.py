"""Cross-check the public binary64 root against exact squared rounding cuts."""
import argparse
import ctypes
from math import isqrt
from pathlib import Path
from random import Random
from struct import pack, unpack
from subprocess import run
from tempfile import TemporaryDirectory

UNIT = 1 << 52
SIGN = 1 << 63
INF = 2047 * UNIT
NAN = INF + UNIT // 2
ROOT = Path(__file__).resolve().parents[1]


def reference(bits):
    if bits in (0, SIGN, INF):
        return bits
    if bits > INF:
        return NAN
    numerator, denominator = unpack(">d", pack(">Q", bits))[0].as_integer_ratio()
    # The denominator is a power of two. Determine the result's binade,
    # then compare with the exact square of the midpoint of two floats.
    exponent = (numerator.bit_length() - denominator.bit_length()) // 2
    shift = 2 * (52 - exponent)
    numerator <<= max(shift, 0)
    denominator <<= max(-shift, 0)
    lo = isqrt(numerator // denominator)
    assert UNIT <= lo < 2 * UNIT
    gap = 4 * numerator - denominator * (2 * lo + 1) ** 2
    up = gap > 0 or (gap == 0 and lo % 2 == 1)
    return ((exponent + 1023) << 52) + lo - UNIT + up


def vectors(count):
    for exp in range(2048):
        for mantissa in (0, 1, 2, UNIT // 2 - 1, UNIT // 2, UNIT - 2, UNIT - 1):
            yield exp * UNIT + mantissa
    for bit in range(52):
        yield from ((1 << bit) - 1, 1 << bit, (1 << bit) + 1)
    for bits in (0, 1, 2 * UNIT, 1023 * UNIT, INF - 1, INF, INF + 1, NAN, NAN + 7):
        yield bits | SIGN
    rng = Random(0xC100)
    for _ in range(count):
        yield rng.getrandbits(63)


def verify(driver, level, folder, cases):
    # Keep all drivers in separate directories to avoid shared-library
    # loader reuse. Use only the published ABI and an ordinary import.
    folder.mkdir()
    source = folder / "probe.c100"
    source.write_text("""module probe;
import std.real;
pub u64 root(u64 bits) { return f64_bits(real.sqrt(f64_from_bits(bits))); }
""")
    library = folder / "out"
    run([driver, "build", source, "--c-api", "--opt", level, "-o", library],
        cwd=ROOT, check=True, timeout=60)
    fn = ctypes.CDLL(str(library / "libc100.so")).c100abi1_probe_root_LL
    fn.argtypes = [ctypes.c_uint64, ctypes.POINTER(ctypes.c_uint64)]
    fn.restype = ctypes.c_int
    output = ctypes.c_uint64()
    for bits, expected in cases:
        output.value = expected ^ 1
        status = fn(bits, ctypes.byref(output))
        assert status == 0 and output.value == expected, (
            driver, level, hex(bits), status, hex(output.value), hex(expected))
    print(driver, "O" + level, len(cases), "exact binary64 root comparisons passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("driver", nargs="+", type=Path)
    parser.add_argument("--random", type=int, default=16384)
    args = parser.parse_args()
    cases = [(bits, reference(bits)) for bits in dict.fromkeys(vectors(args.random))]
    with TemporaryDirectory() as directory:
        for i, driver in enumerate(args.driver):
            for level in ("0", "2"):
                verify(driver.resolve(), level, Path(directory) / f"{i}-{level}", cases)


if __name__ == "__main__":
    main()
