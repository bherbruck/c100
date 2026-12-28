"""Extended P2 differential over the runtime's raw words and actual trap codes."""
import ctypes as ct
import os
from pathlib import Path
import subprocess
import tempfile

from test_ieee import FORMATS, answers, corpus, less

ROOT = Path(__file__).resolve().parents[1]
OPS = ("ADD", "SUB", "MUL", "DIV", "FP_FUSED", "EQ", "NE", "LT", "LE",
       "GT", "GE", "FP_NEG", "FP_FINITE")
INTS = [(width, signed) for width in (8, 16, 32, 64) for signed in (False, True)]

# Numeric types in this test table are indices, independent of runtime
# codes. A static machine keeps all trap data valid across longjmp.
HARNESS = """
#include "runtime.h"
#include <string.h>
static const unsigned ops[] = { OP_CODES };
static const unsigned types[] = { FLOATING|32, FLOATING|64, INTEGER_CODES };
int inspect(unsigned op, unsigned index, uint64_t a, uint64_t b, uint64_t c, uint64_t *out) {
    static Machine machine;
    memset(&machine, 0, sizeof machine);
    if (setjmp(machine.unwind)) return machine.trap;
    rt_float_env(&machine, 0, 0);
    if (op < sizeof ops / sizeof *ops) {
        *out = rt_float(&machine, ops[op], index, a, b, c, 0, 0);
    } else {
        if (index >= sizeof types / sizeof *types || b >= sizeof types / sizeof *types)
            return -1;
        *out = rt_float_cast(&machine, types[index], types[b], a, 0, 0);
    }
    return 0;
}
"""


def compile_probe(tmp):
    source, shared = tmp / "probe.c", tmp / "probe.so"
    codes = [f"SIGNED|{w}" if signed else str(w) for w, signed in INTS]
    source.write_text(HARNESS.replace("OP_CODES", ", ".join(OPS))
                      .replace("INTEGER_CODES", ", ".join(codes)))
    subprocess.run([os.environ.get("CC", "cc"), "-std=c99", "-DC100_INTERPRETER",
                    "-O2", "-fPIC", "-shared", "-I", ROOT / "runtime", source,
                    ROOT / "runtime/trap.c", "-o", shared, "-lm"], check=True, timeout=45)
    inspect = ct.CDLL(str(shared)).inspect
    word = ct.c_uint64
    inspect.argtypes = (ct.c_uint, ct.c_uint, word, word, word, ct.POINTER(word))
    inspect.restype = ct.c_int
    out = word()

    def check(op, index, a, b, c, expected):
        trap = inspect(op, index, a, b, c, ct.byref(out))
        actual = (trap, None if trap else out.value)
        want = (9, None) if expected is None else (0, expected)
        if actual != want:
            operation = OPS[op] if op < len(OPS) else "cast"
            raise AssertionError((operation, index, hex(a), hex(b), hex(c), actual, want))
    return check


def exercise_format(check, src):
    fmt, target = FORMATS[src], FORMATS[1 - src]
    cast = len(OPS)
    for count, (a, b, c) in enumerate(corpus(fmt), 1):
        add, sub, mul, div, fma, eq, lt = answers(fmt, a, b, c)
        gt, finite = less(fmt, b, a), fmt.mag(a) < fmt.inf
        expected = (add, sub, mul, div, fma, eq, not eq, lt, lt or eq,
                    gt, gt or eq, a ^ fmt.sign, finite)
        assert len(expected) == len(OPS)
        for op, want in enumerate(expected):
            check(op, fmt.width, a, b, c, want)

        # A copy keeps even a signaling NaN intact. A format conversion
        # canonicalizes NaNs, preserves signed zero and rounds once.
        check(cast, src, a, src, 0, a)
        sign = target.sign if a & fmt.sign else 0
        if finite:
            converted = target.rounded(fmt.real(a), sign)
        elif fmt.mag(a) == fmt.inf:
            converted = target.inf | sign
        else:
            converted = target.nan
        check(cast, src, a, 1 - src, 0, converted)
        truncated = int(fmt.real(a)) if finite else None
        for index, (width, signed) in enumerate(INTS, 2):
            limit = 1 << (width - int(signed))
            lower = -limit if signed else 0
            mask = (1 << width) - 1
            result = None
            if finite and lower <= truncated < limit:
                result = truncated & mask
            check(cast, src, a, index, 0, result)
            # Reinterpret the low bits as a separate integer input.
            value = a & mask
            if signed and value >= limit:
                value -= 2 * limit
            check(cast, index, a & mask, src, 0, fmt.rounded(value))
    print(f"binary{fmt.width} runtime: {count} triples, 13 operations and 18 cast checks per triple")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization")
    with tempfile.TemporaryDirectory(dir=ROOT / "build", prefix="strict runtime ") as folder:
        check = compile_probe(Path(folder))
        for src in range(2):
            exercise_format(check, src)
