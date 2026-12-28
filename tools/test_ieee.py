"""Optional Addendum 003 integer evaluator differential, independent of host FP.

Run python3 tools/test_ieee.py [build/c100]. Compare hosted smoke vectors
and a larger freestanding corpus against the exact-fraction Python oracle.
This tests C100 integer code. It does not certify a floating-point backend.
"""
import ctypes as ct
from itertools import product
import os
from pathlib import Path
from random import Random
from runpy import run_path
import struct
import subprocess
import sys
import tempfile

oracle = run_path(str(Path(__file__).with_name("test_numerical_profile.py")))
Binary, pow2 = oracle["Binary"], oracle["pow2"]

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG") or "clang"
FORMATS = (Binary(32, 23), Binary(64, 52))
OPS = ("add", "sub", "mul", "div", "fma", "equal", "less")


def less(fmt, a, b):
    if max(fmt.mag(a), fmt.mag(b)) > fmt.inf or fmt.equal(a, b):
        return False
    if a == fmt.sign + fmt.inf or b == fmt.inf:
        return True
    if a == fmt.inf or b == fmt.sign + fmt.inf:
        return False
    return fmt.real(a) < fmt.real(b)


def answers(fmt, a, b, c):
    return (fmt.add(a, b), fmt.add(a, b ^ fmt.sign), fmt.mul(a, b),
            fmt.div(a, b), fmt.fma(a, b, c), fmt.equal(a, b), less(fmt, a, b))


def witnesses(fmt):
    one, sign, inf = fmt.one, fmt.sign, fmt.inf
    half = fmt.decimal("0.5")
    two = fmt.decimal("2")
    eps = pow2(-13 if fmt.width == 32 else -27)
    x = fmt.rounded(pow2(fmt.f + 1))
    a = fmt.decimal("768")
    yield x, one, sign | x
    yield x + 1, one, sign | x
    yield fmt.rounded(1 + eps), fmt.rounded(1 - eps), sign | one
    yield inf - 1, two, sign | (inf - 1)
    yield inf - 1, two, sign | inf
    yield fmt.unit, fmt.decimal("3"), sign | fmt.unit
    yield 1, half, 1
    yield 3, two, sign | 6
    yield a, a + 2, sign | fmt.decimal("589824")
    yield one + 1, one - 2, sign | one
    # A 60-bit unnormalized binary64 product fills exactly one limb.
    yield 128, one, sign | 127
    yield fmt.unit - 1, 1, fmt.unit
    yield one, fmt.decimal("3"), sign | one
    yield 0, sign, sign
    yield inf, sign | inf, one
    yield 0, inf, inf
    yield sign | fmt.nan | 123, one, 0
    yield one, one, inf + 1
    yield 2 * sign - 1, sign, one


def corpus(fmt):
    yield from witnesses(fmt)
    one, sign, inf, unit = fmt.one, fmt.sign, fmt.inf, fmt.unit
    rng = Random(0xC100000 + fmt.width)
    special = (0, sign, one, sign | one, inf, sign | inf, inf + 1, sign | fmt.nan | 7)
    yield from product(special, repeat=3)
    magnitudes = (0, 1, 2, 3, 127, 128, 129, unit - 1, unit, unit + 1,
                  one - 1, one, one + 1, inf - 2, inf - 1, inf, inf + 1, fmt.nan)
    edges = [s | x for s in (0, sign) for x in magnitudes]
    for x, y in product(edges, repeat=2):
        yield x, y, rng.choice(edges)

    # Exactly halfway and close cancellation across every normal binade.
    for edge in range(unit, inf, unit):
        half_step = fmt.rounded((fmt.real(edge + 1) - fmt.real(edge)) / 2)
        if half_step:
            yield edge, half_step, sign | edge
            yield edge + 1, half_step, sign | (edge + 1)
            if edge in (one, inf - unit, 2 * unit):
                for side in (-1, 1):
                    yield edge, half_step + side, sign | edge
                    yield edge + 1, half_step + side, sign | (edge + 1)
        yield edge + 1, one - 2, sign | edge
    for i in range(1, 512, 2):
        yield i, fmt.decimal("2"), sign | (2 * i)
        yield sign | i, fmt.decimal("0.5"), (i + 1) // 2

    # Cases on which a discarded low bit changes the final rounding.
    # Offset the exact halfway product by one minimum subnormal.
    a = fmt.decimal("768")
    for c in (0, 1, sign | 1):
        yield a, a + 2, c
        yield a, a + 6, c
    for _ in range(2048):
        x, y = rng.getrandbits(fmt.width), rng.getrandbits(fmt.width)
        yield x, y, rng.getrandbits(fmt.width)
        # Keep both inputs near one and almost cancel the product. Ordinary
        # multiply-then-add would always lose the exact residual here.
        x = one + rng.randrange(unit)
        y = one + rng.randrange(unit)
        yield x, y, fmt.mul(x, y) | sign


def run(*args):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=90)
    assert not p.returncode, (args, p.returncode, p.stdout[:500], p.stderr[:700])
    return p.stdout


def hosted(work):
    source, exe = work / "smoke.c100", work / "smoke"
    code = ["module smoke;", "import tools.ieee;", "i32 main() {"]
    for fmt in FORMATS:
        for a, b, c in witnesses(fmt):
            for op, expected in zip(OPS, answers(fmt, a, b, c)):
                args = f"{a}, {b}, {c}" if op == "fma" else f"{a}, {b}"
                code.append(f"    #check(ieee.{op}{fmt.width}({args}) == {str(expected).lower()});")
    source.write_text("\n".join(code + ["    return 0;", "}"]))
    run(CC, "run", source, "--root", ROOT)
    for opt in ("0", "2"):
        run(CC, "build", source, "--root", ROOT, "--opt", opt, "-o", exe)
        run(exe)


# The probe transports raw bits through C100's existing integer transform
# ABI. One call tests all seven operations, returning five little-endian
# u64s followed by two boolean bytes. Narrow operands are zero-extended.
PROBE = """
module probe;
import tools.ieee;

u64 read_word(slice<u8> bytes, usize pos) {
    u64 word = 0;
    usize i = 8;
    while (i > 0) {
        i = i - 1;
        word = word * 256 + cast<u64>(bytes[pos + i]);
    }
    return word;
}

void write_word(slice_mut<u8> dst, usize pos, u64 word) {
    usize i = 0;
    while (i < 8) {
        dst[pos + i] = cast<u8>(word % 256);
        word = word / 256;
        i = i + 1;
    }
}

i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    if (src.len != 25 || dst.len < 42) { return -1; }
"""


def adapter():
    code = [PROBE]
    for width in (32, 64):
        code.append(f"    if (src[0] == {width}) {{")
        for i, name in enumerate("abc"):
            code.append(f"        auto {name} = cast<u{width}>(read_word(src, {1+8*i}));")
        for i, op in enumerate(OPS):
            args = "a,b,c" if op == "fma" else "a,b"
            call = f"ieee.{op}{width}({args})"
            if i < 5:
                code.append(f"        write_word(dst, {i*8}, cast<u64>({call}));")
            else:
                code.append(f"        dst[{35+i}] = 0;")
                code.append(f"        if ({call}) {{ dst[{35+i}] = 1; }}")
        code.extend(["        return 42;", "    }"])
    return "\n".join(code + ["    return -2;", "}"])


def native(work, source, opt):
    obj, lib = work / f"probe{opt}.o", work / f"probe{opt}.so"
    run(CC, "build", source, "--root", ROOT, "--freestanding", "--opt", opt, "-o", obj)
    assert not run("nm", "-u", obj).strip()
    run(CLANG, "-shared", obj, "-o", lib)
    transform = ct.CDLL(str(lib)).c100_transform
    transform.argtypes = (ct.POINTER(ct.c_uint64), ct.c_size_t, ct.c_char_p, ct.c_size_t,
                          ct.POINTER(ct.c_ubyte), ct.c_size_t, ct.POINTER(ct.c_int32))
    transform.restype = ct.c_int
    scratch = (ct.c_uint64 * 16384)()
    output = (ct.c_ubyte * 42)()
    size = ct.c_int32()

    def apply(fmt, a, b, c):
        data = struct.pack("<BQQQ", fmt.width, a, b, c)
        trap = transform(scratch, len(scratch), data, len(data), output, len(output), ct.byref(size))
        assert trap == 0 and size.value == 42, (opt, fmt.width, a, b, c, trap, size.value)
        return struct.unpack("<QQQQQBB", output)
    return apply


def main():
    if not __debug__:
        raise SystemExit("Run without Python optimization")
    run(CC, "check", ROOT / "tools/ieee.c100")
    with tempfile.TemporaryDirectory(dir=ROOT / "build", prefix="ieee tests ") as tmp:
        work = Path(tmp)
        hosted(work)
        probe = work / "probe.c100"
        probe.write_text(adapter())
        targets = {opt: native(work, probe, opt) for opt in ("0", "2")}
        for fmt in FORMATS:
            for count, args in enumerate(corpus(fmt), 1):
                expected = answers(fmt, *args)
                for opt, apply in targets.items():
                    actual = apply(fmt, *args)
                    for op, got, want in zip(OPS, actual, expected):
                        assert got == want, (fmt.width, op, opt, tuple(map(hex, args)), hex(got), hex(want))
            print(f"binary{fmt.width} passed {count} triples at O0 and O2 across {len(OPS)} operations")
    print("Integer reference comparison passed, without certification or native floating-point checks.")


if __name__ == "__main__":
    main()
