"""Experimental P3 arithmetic replay. No source certificate or floating-point backend."""

import ctypes as ct
from fractions import Fraction as Q
import os
from pathlib import Path
from random import Random
from runpy import run_path
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG") or "clang"
SOURCE = ROOT / "tools/rounding.c100"
Binary = run_path(str(ROOT / "tools/test_numerical_profile.py"))["Binary"]
FORMATS = (Binary(32, 23), Binary(64, 52))
MAX = 2**64 - 1
BOUND, PRODUCT, INCREMENT = "product_bound", "replay_product", "replay_increment"


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:400], p.stderr[:500])
    return p.stdout


def evaluate(op, args, root=ROOT):
    return int(run(CC, "eval", root / "tools/rounding.c100", op, "--root", root, *map(str, args)))


def increment(fmt, x):
    total = fmt.add(x, fmt.one)
    delta = fmt.add(total, x ^ fmt.sign)
    return (fmt.width, x, total, delta), int(delta != fmt.one)


def error(fmt, a, b, result):
    return abs(fmt.real(result) - fmt.real(a) * fmt.real(b))


def examples(fmt):
    w = fmt.width
    shift = fmt.f - 18
    x = fmt.decimal("768")
    y = x + 2
    r = fmt.mul(x, y)
    assert error(fmt, x, y, r) == Q(1, 2**shift)
    for denominator in (10**9, 2**shift, 2**shift + 1):
        ok = int(denominator <= 2**shift)
        yield BOUND, (w, 1, denominator, 19, 1-shift), ok
        yield PRODUCT, (w, 1, denominator, x, y, r), 1-ok
    first = fmt.rounded(2**(fmt.f + 1))
    for a in (first - 1, first, first + 1):
        yield INCREMENT, *increment(fmt, a)
    yield PRODUCT, (w, 0, 1, 1, 1, 0), 1
    yield PRODUCT, (w, 0, 1, 0, fmt.sign, fmt.sign), 0
    yield PRODUCT, (w, 0, 1, 0, fmt.sign, 0), -2
    yield INCREMENT, (w, first, first, fmt.sign), -2
    yield INCREMENT, (w, fmt.inf, fmt.inf, fmt.nan), -1


def corpus(fmt):
    yield from examples(fmt)
    w = fmt.width
    shift = fmt.f - 18
    spacing = 1 - shift
    half = Q(1, 2**shift)
    scale = MAX >> shift
    x = fmt.decimal("768")
    y = x + 2
    r = fmt.mul(x, y)
    # Cross products exceed 64 bits in several of these comparisons.
    for num, den in [(MAX, 1), (1, MAX), (MAX, MAX), (0, MAX), (scale+1, MAX),
                     (scale, MAX), *((scale, scale * 2**shift + i) for i in (-1, 0, 1))]:
        yield BOUND, (w, num, den, 19, spacing), int(half <= Q(num, den))
        yield PRODUCT, (w, num, den, x, y, r), int(half > Q(num, den))
    for top in (-2**31, -1, 18, 20, 2**31-1):
        yield BOUND, (w, 1, 1, top, spacing), -2
    for gap in (-2**31, spacing-1, spacing+1, 0, 2**31-1):
        yield BOUND, (w, 1, 1, 19, gap), -2
    yield BOUND, (w, 1, 0, 19, spacing), -1
    yield PRODUCT, (w, 1, 0, x, y, r), -1
    for bad in (0, 16, 33, 128, 2**32-1):
        yield BOUND, (bad, 1, 1, 19, spacing), -1
        yield PRODUCT, (bad, 1, 1, x, y, r), -1
        yield INCREMENT, (bad, 0, 0, 0), -1
    invalid = [fmt.nan, fmt.inf, fmt.sign | fmt.inf, fmt.inf + 1, fmt.sign | fmt.nan, MAX]
    if w == 32:
        invalid.extend([2**32, 2**32 + fmt.one, 2**48])
    for bits in invalid:
        for i in range(3):
            words = [x, y, r]
            words[i] = bits
            yield PRODUCT, (w, 0, 1, *words), -1
            words = [0, fmt.one, fmt.one]
            words[i] = bits
            yield INCREMENT, (w, *words), -1

    limit = fmt.decimal("1000")
    for bits in (limit+1, fmt.sign | (limit+1), fmt.inf-1):
        yield PRODUCT, (w, 0, 1, bits, 0, 0), -1
        yield PRODUCT, (w, 0, 1, 0, bits, 0), -1
    # Wrong parity at a midpoint, wrong sign and far-out finite candidates.
    for fake in (r-1, r+1, fmt.sign | r, fmt.inf-1, 0):
        yield PRODUCT, (w, 0, 1, x, y, fake), -2

    rng = Random(300 + w)
    anchors = (0, 1, 2, fmt.unit-1, fmt.unit, fmt.unit+1,
               fmt.one-1, fmt.one, fmt.one+1, limit-1, limit)
    pairs = [(a, b) for a in anchors for b in anchors]
    for _ in range(100):
        pairs.append((rng.randrange(limit+1), rng.randrange(limit+1)))
        pairs.append((limit-rng.randrange(10000), limit-rng.randrange(10000)))
    for a, b in pairs:
        a |= rng.choice((0, fmt.sign))
        b |= rng.choice((0, fmt.sign))
        rounded = fmt.mul(a, b)
        actual = error(fmt, a, b, rounded)
        assert actual <= half
        # Choose consecutive numerator values around the exact error.
        den = MAX - rng.randrange(1024)
        floor = int(actual * den)
        for num in (floor, floor+1):
            yield PRODUCT, (w, num, den, a, b, rounded), int(actual > Q(num, den))
        yield PRODUCT, (w, 0, 1, a, b, rounded ^ 1), -2
    for a in [*anchors, fmt.inf-1, *(rng.randrange(fmt.inf) for _ in range(160))]:
        for bits in (a, a | fmt.sign):
            args, status = increment(fmt, bits)
            yield INCREMENT, args, status
            _, _, total, delta = args
            yield INCREMENT, (w, bits, total ^ 1, delta), -2
            yield INCREMENT, (w, bits, total, delta ^ 1), -2


def smoke():
    code = ["module smoke;", "import tools.rounding;"]
    for fmt in FORMATS:
        code.append(f"void sample{fmt.width}() {{")
        for op, args, status in examples(fmt):
            params = ",".join(map(str, args))
            code.append(f"#check(rounding.{op}({params}) == {status});")
        code.append("}")
    code.append("i32 main(){sample32();sample64();return 0;}")
    return "\n".join(code)


PROBE = """
module probe;
import tools.rounding;
u64 word(slice<u8> data, usize pos, usize size) {
    u64 n=0;
    while(size>0){
        size=size-1;
        n=n*256+cast<u64>(data[pos+size]);
    }
    return n;
}
i32 signed_word(slice<u8> data, usize pos) {
    return cast<i32>(cast<i64>(word(data,pos,4))-2147483648);
}
i32 bytes_main(slice<u8> data){
    if(data.len!=53){return -9;}
    u32 width=cast<u32>(word(data,1,4));
    u64 n=word(data,5,8);
    u64 d=word(data,13,8);
    u64 x=word(data,21,8);
    u64 y=word(data,29,8);
    u64 r=word(data,37,8);
    if(data[0]==0){return rounding.product_bound(width,n,d,signed_word(data,45),signed_word(data,49));}
    if(data[0]==1){return rounding.replay_product(width,n,d,x,y,r);}
    if(data[0]==2){return rounding.replay_increment(width,x,y,r);}
    return -9;
}
"""


def packet(op, args):
    width = args[0]
    n = d = x = y = r = top = gap = 0
    if op == BOUND:
        n, d, top, gap = args[1:]
    elif op == PRODUCT:
        n, d, x, y, r = args[1:]
    else:
        x, y, r = args[1:]
    return struct.pack("<BIQQQQQII", (BOUND, PRODUCT, INCREMENT).index(op), width,
                       n, d, x, y, r, top + 2**31, gap + 2**31)


def bulk(work, source, level):
    obj, lib = work / f"cases{level}.o", work / f"cases{level}.so"
    run(CC, "build", source, "--root", ROOT, "--freestanding", "--opt", level, "-o", obj)
    assert not run("nm", "-u", obj).strip()
    run(CLANG, "-shared", obj, "-o", lib)
    invoke = ct.CDLL(str(lib)).c100_run
    invoke.argtypes = (ct.POINTER(ct.c_uint64), ct.c_size_t, ct.c_char_p, ct.c_size_t,
                       ct.POINTER(ct.c_int32))
    invoke.restype = ct.c_int
    scratch = (ct.c_uint64 * 16384)()
    result = ct.c_int32()
    count = 0
    for fmt in FORMATS:
        for op, args, status in corpus(fmt):
            data = packet(op, args)
            trap = invoke(scratch, len(scratch), data, len(data), ct.byref(result))
            assert trap == 0 and result.value == status, (level, op, args, status, trap, result.value)
            count += 1
    return count


def altered_evaluator(work):
    # Change only a private copy of the evaluator. Even if it agrees with
    # forged evidence, the integer check must reject the forgery.
    tools = work / "tools"
    tools.mkdir()
    (tools / "rounding.c100").write_bytes(SOURCE.read_bytes())
    original = (ROOT / "tools/ieee.c100").read_text()
    altered = original.replace("return multiplication(double_width(), a, b);", "return 0;")
    assert altered != original
    (tools / "ieee.c100").write_text(altered)
    x = FORMATS[1].decimal("768")
    y = x + 2
    args = (64, 0, 1, x, y)
    assert evaluate(PRODUCT, (*args, 0), work) == -2
    assert evaluate(PRODUCT, (*args, FORMATS[1].mul(x, y)), work) == -3
    assert evaluate(BOUND, (64, 1, 10**9, 19, -33), work) == -3


def main():
    if not __debug__:
        raise SystemExit("Run without Python optimization")
    run(CC, "check", SOURCE, "--root", ROOT)
    for fmt in FORMATS:
        for op, args, status in examples(fmt):
            assert evaluate(op, args) == status, (op, args)
    for bad in ("-1", "18446744073709551616", "12x"):
        run(CC, "eval", SOURCE, PRODUCT, "--root", ROOT, "64", bad, "1", "0", "0", "0", status=2)
    with tempfile.TemporaryDirectory(dir=ROOT / "build", prefix="rounding replay ") as tmp:
        work = Path(tmp)
        app, probe, exe = work / "smoke.c100", work / "probe.c100", work / "app"
        app.write_text(smoke())
        probe.write_text(PROBE)
        run(CC, "run", app, "--root", ROOT)
        for level in ("0", "2"):
            run(CC, "build", app, "--root", ROOT, "--opt", level, "-o", exe)
            run(exe)
            count = bulk(work, probe, level)
        altered_evaluator(work)
    print(f"Experimental rounding replay passed {count} cases per optimization level. No source certification.")


if __name__ == "__main__":
    main()
