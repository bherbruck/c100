"""Count calls in the six kernels. Instrument initial object linkage, never timed runs."""
import ctypes as ct
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
CC = Path(sys.argv[1] if len(sys.argv) > 1 else HERE.parent / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG", "clang")
# Pass the probe and --wrap to the original partial link. After that link the
# references have already been resolved and wrapping the finished object fails.
SHIM = """#!/bin/sh
if grep -q '@c100_reserve(' "$4"; then
    set -- "$@" -DSPARSE -Wl,--wrap=c100_reserve
fi
exec "$REAL_CLANG" "$@" "$COUNTERS" -Wl,--wrap=rt_enter,--wrap=rt_cast,--wrap=c100_move
"""
PROBE = """
#include <stdint.h>
typedef struct Machine Machine;
uint64_t counters[5];
uint64_t *__real_rt_enter(Machine *, unsigned, uint64_t, uint64_t);
uint64_t *__wrap_rt_enter(Machine *m, unsigned slots, uint64_t s, uint64_t e) {
    counters[0]++;
    counters[1] += slots;
    return __real_rt_enter(m,slots,s,e);
}
#ifdef SPARSE
uint64_t *__real_c100_reserve(Machine *, unsigned, uint64_t, uint64_t);
uint64_t *__wrap_c100_reserve(Machine *m, unsigned slots, uint64_t s, uint64_t e) {
    counters[0]++;
    counters[1] += slots;
    counters[4]++;
    return __real_c100_reserve(m,slots,s,e);
}
#endif
uint64_t __real_rt_cast(Machine *, unsigned, unsigned, uint64_t, uint64_t, uint64_t);
uint64_t __wrap_rt_cast(Machine *m, unsigned from, unsigned to, uint64_t a, uint64_t s, uint64_t e) {
    counters[2]++;
    return __real_rt_cast(m,from,to,a,s,e);
}
void __real_c100_move(void *, const void *, uint64_t, _Bool);
void __wrap_c100_move(void *d, const void *s, uint64_t n, _Bool unused) {
    counters[3]++;
    __real_c100_move(d,s,n,unused);
}
"""


def run(tmp):
    shim, probe = tmp / "probe.sh", tmp / "probe.c"
    shim.write_text(SHIM)
    shim.chmod(0o700)
    probe.write_text(PROBE)
    env = dict(os.environ, C100_CLANG=str(shim), REAL_CLANG=CLANG, COUNTERS=str(probe))
    obj, lib = tmp / "instrumented.o", tmp / "instrumented.so"
    subprocess.run([CC, "build", HERE/"kernels.c100", "--freestanding", "--opt", "2",
                    "-o", obj], check=True, env=env)
    subprocess.run([CLANG, "-shared", "-nostdlib", "-Wl,--no-undefined", obj, "-o", lib], check=True)
    kernel = ct.CDLL(str(lib))
    fn = kernel.c100_transform
    fn.argtypes = [ct.c_void_p, ct.c_size_t]*3 + [ct.c_void_p]
    counts = (ct.c_uint64*5).in_dll(kernel, "counters")
    scratch = (ct.c_uint64*262144)()
    result = ct.c_int32()
    rng = random.Random(3100)
    print("kernel frames slots_reserved rt_cast c100_move sparse_frames")
    for name, data, initial, expected in [
        ("fib28", bytes([0,28]), b"", 317811),
        ("sieve", b"\1", b"\xa5"*100000, 9592),
        ("insertion", b"\2", rng.randbytes(2048), 128),
        ("sum", b"\3"+rng.randbytes(100000), b"", 12739202),
        ("gcds", b"\4", b"", 1750000),
        ("square", b"\5"+rng.randbytes(96*96), b"", 301932295),
    ]:
        counts[:] = (0,0,0,0,0)
        out = ct.create_string_buffer(initial)
        trap = fn(scratch, len(scratch), data, len(data), out, len(initial), ct.byref(result))
        assert trap == 0 and result.value == expected and counts[0] and counts[1], (name, trap, result)
        print(name, *counts)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))
