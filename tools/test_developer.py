"""Independent checks for exact rational order and test-output comparisons."""
import ctypes as ct
from fractions import Fraction
from itertools import product
import json
import os
from pathlib import Path
from random import Random
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG", "clang")
MAX = 2**64 - 1
PROBE = """
module probe;
import std.proof;
import std.test;

u64 word(slice<u8> s, usize at) {
    u64 n=0;
    usize i=8;
    while(i>0) {
        i=i-1;
        n=n*256+cast<u64>(s[at+i]);
    }
    return n;
}

i32 bytes_main(slice<u8> s) {
    if (s[0]==0) {
        return proof.compare(word(s,1),word(s,9),word(s,17),word(s,25));
    }
    usize n=2+cast<usize>(s[1]);
    match (test.first_mismatch(view(s,2,n),view(s,n,s.len))) {
        Some(i) => { return cast<i32>(i); }
        None => { return -1; }
    }
}
"""


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def ratios():
    # Exercise every parity of the Euclidean steps, including the longest
    # consecutive Fibonacci pair that fits in two 64-bit words.
    a, b = 1, 1
    while a + b <= MAX:
        yield a, b, b, a + b
        yield b, a + b, a, b
        yield a, b, a, b
        a, b = b, a + b
    edge = [0, 1, 2, 31, 32, 33, 2**34-1, 2**34, 2**34+1, 2**63, MAX-2, MAX-1, MAX]
    yield from product(edge, edge[1:], edge, edge[1:])
    rng = Random(10043)
    for _ in range(4096):
        yield rng.getrandbits(64), rng.randint(1, MAX), rng.getrandbits(64), rng.randint(1, MAX)
        n = rng.randint(2, MAX)
        yield n - 1, n, n - 2, n - 1


def compare_bytes():
    rng = Random(43100)
    for size in (0, 1, 2, 15, 16, 17, 64, 127, 255):
        s = rng.randbytes(size)
        yield s, s, -1
        for pos in range(size):
            yield s, s[:pos], pos
            yield s[:pos], s, pos
            yield s, s[:pos] + bytes([s[pos] ^ 255]) + s[pos+1:], pos


def main():
    for name, module in (("compare", "proof"), ("first_mismatch", "test")):
        src = ROOT / "std" / (module + ".c100")
        run(CC, "prove", src, "--strict")
        for target in ("x86_64-pc-linux-gnu", "aarch64-linux-gnu"):
            item = json.loads(run(CC, "describe", f"std.{module}.{name}", "--target", target, "--json").stdout)
            assert item["verification"] == "verified" and item["capabilities"] == ["core"], item
            assert "examples/ratios.c100" in item["examples"]
    run(CC, "run", "examples/ratios.c100")
    for args in ((0, 0, 1, 1), (0, 1, 1, 0), (0, 0, 1, 0)):
        p = run(CC, "eval", "std/proof.c100", "compare", *map(str, args), status=101)
        assert "T0004" in p.stderr
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        source = work / "probe.c100"
        source.write_text(PROBE)
        for opt in ("0", "2"):
            obj, so = work / "probe.o", work / ("probe" + opt + ".so")
            run(CC, "build", source, "--freestanding", "--opt", opt, "-o", obj)
            assert not run("nm", "-u", obj).stdout.strip()
            run(CLANG, "-shared", obj, "-o", so)
            invoke = ct.CDLL(str(so)).c100_run
            invoke.argtypes = (ct.POINTER(ct.c_uint64), ct.c_size_t, ct.c_char_p, ct.c_size_t,
                               ct.POINTER(ct.c_int32))
            invoke.restype = ct.c_int
            scratch = (ct.c_uint64 * 4096)()

            def check(packet, expected, trap=0):
                out = ct.c_int32(123456)
                actual = invoke(scratch, len(scratch), packet, len(packet), ct.byref(out))
                assert (actual, out.value) == (trap, expected), (packet, actual, out.value, expected)

            for args in ((0, 0, 1, 1), (0, 1, 1, 0), (0, 0, 1, 0)):
                check(struct.pack("<BQQQQ", 0, *args), 123456, 4)
            for i, (a, b, c, d) in enumerate(ratios(), 1):
                x, y = Fraction(a, b), Fraction(c, d)
                check(struct.pack("<BQQQQ", 0, a, b, c, d), (x > y) - (x < y))
            for j, (actual, expected, offset) in enumerate(compare_bytes(), 1):
                check(bytes([1, len(actual)]) + actual + expected, offset)
            print(f"Exact rational order passed {i} pairs and first mismatch passed {j} cases at O{opt}")


if __name__ == "__main__":
    main()
