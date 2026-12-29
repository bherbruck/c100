"""Compare the freestanding LP64 range gate against exact integer intervals."""
import ctypes as ct
from itertools import product
import os
from pathlib import Path
from random import Random
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MAX = (1 << 64) - 1
LIMIT = ((1 << 63) - 1) // 8
SOURCE = """
#define C100_CORE_TRANSFORM
#include "core.c"

void c100_core_entry(Machine *m, uint64_t *out, const uint64_t *args) {}
int check(uintptr_t s, size_t cells, uintptr_t i, size_t count,
          uintptr_t o, size_t capacity, uintptr_t r) {
    return valid_buffers((uint64_t*)s, cells, (const uint8_t*)i, count,
                         (uint8_t*)o, capacity, (int32_t*)r);
}
"""


def valid(s, cells, i, count, o, capacity, r):
    if s % 8 or r % 4 or not count + capacity < cells <= LIMIT:
        return False
    ranges = sorted((p, p+n) for p, n in ((s, cells*8), (i, count), (o, capacity), (r, 4)) if n)
    return (all(0 < p and end <= MAX for p, end in ranges)
            and all(x[1] <= y[0] for x, y in zip(ranges, ranges[1:])))


def vectors():
    # Touching half-open intervals at the top of the address space.
    # Move each by one byte (one word for scratch) into overflow.
    yield 8, 8, MAX-3, 3, MAX-7, 4, 72
    yield 8, 8, MAX-2, 3, MAX-7, 4, 72
    yield 8, 8, MAX-7, 4, MAX-3, 3, 72
    yield 8, 8, MAX-7, 4, MAX-2, 3, 72
    yield MAX-71, 8, MAX, 0, MAX, 0, 4
    yield MAX-63, 8, MAX, 0, MAX, 0, 4
    yield 8, LIMIT, MAX, 0, MAX, 0, 4
    addresses = (0, 1, 7, 8, 16, 24, 28, 29, 30, 31, 32, 92, 95, 96, 99, 100,
                 MAX-63, MAX-7, MAX-4, MAX-3, MAX)
    for i, o, r in product(addresses, repeat=3):
        yield 32, 8, i, 3, o, 4, r
    sizes = (0, 1, 2, 3, 4, 7, 8, 9, LIMIT-1, LIMIT, LIMIT+1, MAX)
    for s, cells, count, capacity in product(addresses, sizes, sizes, sizes):
        yield s, cells, 128, count, 256, capacity, 112
    for i, o, count, capacity in product(addresses, addresses, (0, 1), (0, 1)):
        yield 32, 8, i, count, o, capacity, 112
    rng = Random(40)
    for _ in range(4096):
        s, i, o, r = (rng.getrandbits(64) for _ in range(4))
        yield s & ~7, rng.getrandbits(61), i, rng.getrandbits(59), o, rng.getrandbits(59), r & ~3


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        for opt in ("0", "2"):
            # No synthetic address is ever dereferenced.
            lib = Path(tmp) / ("check" + opt + ".so")
            subprocess.run([os.environ.get("C100_CLANG") or "clang", "-std=c99", "-O"+opt,
                            "-fPIC", "-shared", "-ffreestanding", "-iquote", ROOT/"runtime",
                            "-x", "c", "-", "-o", lib], input=SOURCE, text=True, check=True)
            check = ct.CDLL(str(lib)).check
            check.argtypes = [ct.c_uint64]*7
            for n, args in enumerate(vectors(), 1):
                assert check(*args) == valid(*args), args
            print(f"LP64 buffer checks matched {n} exact interval comparisons at -O{opt}")
