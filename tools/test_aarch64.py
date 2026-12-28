"""Execute static, libc-free C100 harnesses on Linux x86-64 and QEMU AArch64."""
import os
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

import test_transform as transform
import test_reduction as reduction

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG", "clang")
QEMU = os.environ.get("QEMU_AARCH64", "qemu-aarch64")
ARM = "aarch64-linux-gnu"

# Exercise large by-value argument and return copies without libc.
AGGREGATE = """
module aggregate;
struct Record {
    u64 tag;
    u8[96] bytes;
};
Record update(Record item, usize index) {
    item.bytes[index] = 255;
    return item;
}
i32 main() {
    Record item = Record{tag: 18446744073709551615, bytes: """ + str(list(range(96))) + """};
    Record next = update(item, 95);
    #check(item.bytes[95] == 95 && next.bytes[95] == 255);
    #check(next.tag == item.tag && next.bytes[64] == 64);
    return cast<i32>(next.bytes[95]);
}
"""

TRAPS = """
module arm_traps;
i32 descend(i32 n) {
    if (n <= 0) { return 1; }
    return descend(n - 1);
}
i32 contract(i32 n) #requires(n != 4) #ensures(result != 5) { return n; }
i32 choose(slice<u8> input) {
    i32 n = cast<i32>(input[0]);
    if (n == 1) { return 2147483647 + n; }
    if (n == 2) { return 7 / (n - 2); }
    #check(n != 3);
    if (n == 4 || n == 5) { return contract(n); }
    if (n == 6) { return cast<i32>(input[1]); }
    if (n == 8) {
        while (n > 0) #invariant(n < 8) { n = n - 1; }
    }
    if (n == 9) { return cast<i32>(cast<u8>(n + 256)); }
    if (n == 11) { return descend(530); }
    if (n == 12) {
        i64 wide = -9223372036854775808;
        return cast<i32>(wide / -1);
    }
    if (n == 13) {
        u64 wide = 18446744073709551615;
        return cast<i32>(wide * 2);
    }
    return -2147483648 + n;
}
i32 bytes_main(slice<u8> input) { return choose(input); }
"""

HARNESS = r"""
#include "runtime/core.h"

#ifdef __aarch64__
int checked_run(uint64_t *, size_t, const uint8_t *, size_t, int32_t *);
#else
#define checked_run c100_run
#endif

#define CELLS 65536
#define GUARD UINT64_C(0x513D4AA59B7CE611)
#define CHECK(expr) do { if (!(expr)) return __LINE__; } while (0)
static uint64_t scratch[CELLS + 2];

/* Check the boundaries of each individual invocation, including failed
   calls that have already opened frames or started copying input. */
static int check(const uint8_t *data, size_t n, size_t cells, int trap, int32_t expected) {
    int32_t result[3] = {0x11111111, 0x23456789, 0x33333333};
    uint8_t before[80];
    if (n > sizeof before || cells > CELLS) return 0;
    if (data) for (size_t i = 0; i < n; ++i) before[i] = data[i];
    scratch[0] = scratch[cells + 1] = GUARD;
    int status = checked_run(scratch + 1, cells, data, n, result + 1);
    if (status != trap || result[1] != (trap ? 0x23456789 : expected)) return 0;
    if (result[0] != 0x11111111 || result[2] != 0x33333333) return 0;
    if (scratch[0] != GUARD || scratch[cells + 1] != GUARD) return 0;
    if (data) for (size_t i = 0; i < n; ++i) if (before[i] != data[i]) return 0;
    return 1;
}
"""

PACKET = r"""
int test_runner(void) {
    uint8_t p[80] = {4, 'C', '1', '0', '0'};
    for (size_t n = 0; n <= 5; ++n) {
        CHECK(check(p, n, CELLS, 0, n == 5 ? 4 : -1));
    }
    CHECK(check(NULL, 0, CELLS, 0, -1));
    CHECK(check(NULL, 1, CELLS, 7, 0));
    int32_t out = 42;
    CHECK(checked_run(NULL, 0, p, 5, &out) == 7 && out == 42);
    CHECK(checked_run(scratch, CELLS, p, 5, NULL) == 7);
    CHECK(checked_run(scratch, SIZE_MAX, p, 5, &out) == 7 && out == 42);
    /* Discover the exact scratch threshold, including all nested frames. */
    size_t needed = 0;
    for (; needed <= CELLS; ++needed) {
        if (check(p, 5, needed, 0, 4)) break;
        CHECK(check(p, 5, needed, 7, 0));
        CHECK(check(p, 5, CELLS, 0, 4));
    }
    CHECK(needed > 6 && needed <= CELLS);
    CHECK(check(p, 5, needed - 1, 7, 0));
    CHECK(check(p, 5, needed, 0, 4));
    for (size_t i = 1; i < sizeof p; ++i) p[i] = (uint8_t)i;
    for (unsigned k = 0; k <= 255; ++k) {
        p[0] = (uint8_t)k;
        for (size_t n = 1; n <= sizeof p; ++n) {
            CHECK(check(p, n, CELLS, 0, k > 64 ? -2 : n <= k ? -1 : (int)k));
        }
    }
    return 0;
}
"""

RECOVERY = r"""
#ifdef CLOBBER_ON_TRAP
extern volatile int wrapped;
#endif
int test_runner(void) {
    const uint8_t modes[] = {1, 2, 3, 4, 5, 6, 8, 9, 11, 12, 13};
    const uint8_t good = 42;
    for (unsigned round = 0; round < 3; ++round) {
        CHECK(check(NULL, 0, CELLS, 6, 0));
        for (size_t i = 0; i < sizeof modes; ++i) {
            uint8_t op = modes[i];
            int trap = op >= 12 ? 1 : op;
            CHECK(check(&op, 1, CELLS, trap, 0));
            CHECK(check(&op, 1, CELLS, trap, 0));
            CHECK(check(&good, 1, CELLS, 0, INT32_MIN + 42));
        }
    }
#ifdef CLOBBER_ON_TRAP
    CHECK(wrapped == 1);
#endif
    return 0;
}
"""

MAIN = r"""
int test_runner(void) {
    CHECK(check(NULL, 0, CELLS, 0, EXPECTED));
    CHECK(check(NULL, 0, 0, 7, 0));
    CHECK(check(NULL, 0, CELLS, 0, EXPECTED));
    return 0;
}
"""

X86_ENTRY = """
.text
.globl _start
_start:
    call test_runner
    movl %eax, %edi
    movl $60, %eax
    syscall
"""


def arm_entry(symbol):
    # Seed every callee-saved integer and the low 64 bits of v8..v15.
    # Check them in assembly immediately after the C entry, before C code
    # could mask an ABI violation by restoring registers from its own frame.
    regs = [f"x{i}" for i in range(19, 31)] + [f"d{i}" for i in range(8, 16)]
    code = [".text", ".globl _start", "_start:", "bl test_runner", "mov x8, #93",
            "svc #0", ".globl checked_run", "checked_run:", "sub sp, sp, #160"]
    for i in range(0, len(regs), 2):
        code.append(f"stp {regs[i]}, {regs[i+1]}, [sp, #{i*8}]")
    code.append("mov x29, sp")
    preserved = [reg for reg in regs if reg not in ("x29", "x30")]

    def seed(i):
        return [f"mov x9, #{1000+i}", f"movk x9, #{50000+i}, lsl #48"]

    for i, reg in enumerate(preserved):
        op = "fmov" if reg.startswith("d") else "mov"
        code += seed(i) + [f"{op} {reg}, x9"]
    code += [f"bl {symbol}", "cmp sp, x29", "b.ne broken"]
    for i, reg in enumerate(preserved):
        op = "fmov" if reg.startswith("d") else "mov"
        code += seed(i) + [f"{op} x10, {reg}", "cmp x9, x10", "b.ne broken"]
    for i in range(0, len(regs), 2):
        code.append(f"ldp {regs[i]}, {regs[i+1]}, [sp, #{i*8}]")
    code += ["add sp, sp, #160", "ret", "broken:", "mov x0, #240", "mov x8, #93", "svc #0"]
    return "\n".join(code) + "\n"


def clobber_on_trap():
    # Generated integer code may not touch the FP register bank. Wrap the
    # non-returning trap entry to model a nested frame that used these
    # registers and never reached its epilogue. Keep x0..x3 intact.
    code = [".bss", ".balign 4", ".globl wrapped", "wrapped: .zero 4",
            ".text", ".globl __wrap_rt_fail", "__wrap_rt_fail:",
            "adrp x9, wrapped", "mov w10, #1", "str w10, [x9, :lo12:wrapped]"]
    code += [f"mov x{i}, xzr" for i in range(19, 29)]
    code += [f"fmov d{i}, xzr" for i in range(8, 16)]
    return "\n".join(code + ["b __real_rt_fail"]) + "\n"


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, timeout=45, text=True, capture_output=True)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:800], p.stderr[:1200])
    return p


def elf(path, arm, kind):
    raw = path.read_bytes()[:20]
    assert raw[:6] == b"\x7fELF\x02\x01", (path, raw)
    assert struct.unpack_from("<HH", raw, 16) == (kind, 183 if arm else 62), (path, raw)
    assert not run("nm", "-u", path).stdout.strip(), path


def execute(tmp, unit, code, opt, arm):
    obj = tmp / "program.o"
    target = ["--target", ARM] if arm else []
    run(CC, "build", unit, "--freestanding", *target, "--opt", opt, "-o", obj)
    elf(obj, arm, 1)
    harness(obj, unit, code, opt, arm)
    if arm and code == RECOVERY:
        harness(obj, unit, code, opt, arm, clobber=True)


def harness(obj, unit, code, opt, arm, clobber=False):
    tmp = obj.parent
    exe = tmp / "image"
    src, entry = tmp / "host.c", tmp / "start.S"
    writing = code in (transform.CHECK_TRANSFORM, transform.CHECK_GUNZIP, reduction.CHECK_REDUCTION)
    symbol = "c100_transform" if writing else "c100_run"
    preamble = transform.PREAMBLE if writing else HARNESS
    src.write_text(preamble + code)
    entry.write_text((arm_entry(symbol) if arm else X86_ENTRY) + (clobber_on_trap() if clobber else ""))
    wrap = ["-DCLOBBER_ON_TRAP", "-Wl,--wrap=rt_fail"] if clobber else []
    run(CLANG, *([f"--target={ARM}"] if arm else []), "-fuse-ld=lld",
        "-nostdlib", "-static", "-ffreestanding", "-fno-builtin",
        "-fno-stack-protector", "-std=c99", "-Wall", "-Werror", "-O2",
        "-I", ROOT, "-Wl,-e,_start", *wrap, entry, src, obj, "-o", exe)
    elf(exe, arm, 2)
    p = subprocess.run([QEMU, exe] if arm else [exe], timeout=45, capture_output=True)
    if p.returncode:
        lines = (preamble + code).splitlines()
        why = "ABI register corruption" if p.returncode == 240 else "execution failed"
        if 0 < p.returncode <= len(lines):
            why = lines[p.returncode-1].strip()
        raise AssertionError((unit, arm, opt, p.returncode, why, p.stderr[:800]))


def reject(tmp):
    obj = tmp / "program.o"
    before = obj.read_bytes()
    src = tmp / "invalid.c100"
    for body, error in [
        ("async i32 task() { return 1; } i32 main() { return 0; }", "E0600"),
        ("i32 main() { auto p = alloc(1); free(p); return 0; }", "E0600"),
        ("i32 bytes_main(slice_mut<u8> x) { return 0; }", "E0400"),
    ]:
        src.write_text("module invalid;\n" + body)
        p = run(CC, "build", src, "--freestanding", "--target", ARM, "-o", obj, status=1)
        assert error in p.stderr and obj.read_bytes() == before, p.stderr
    src.write_text("module ok; i32 main() { return 0; }")
    for flags in (["--target", ARM], ["--freestanding", "--target", "unknown"],
                  ["--freestanding", "--target", ARM, "--shared"]):
        run(CC, "build", src, *flags, "-o", obj, status=2)
        assert obj.read_bytes() == before


def main():
    with tempfile.TemporaryDirectory(prefix="c100 arm test ") as folder:
        tmp = Path(folder)
        traps = tmp / "traps.c100"
        traps.write_text(TRAPS)
        aggregate = tmp / "aggregate.c100"
        aggregate.write_text(AGGREGATE)
        cases = [(ROOT / "examples/packet.c100", PACKET), (traps, RECOVERY),
                 (aggregate, MAIN.replace("EXPECTED", "255"))]
        # Exercise every sample that the shipped cross profile advertises.
        listing = json.loads(run(CC, "search", "std", "--target", ARM, "--json").stdout)
        published = {path for row in listing["matches"] for path in row["examples"]}
        assert {"examples/packet.c100", "examples/binary.c100", "examples/chunked.c100"} <= published
        rewrite = tmp / "rewrite.c100"
        rewrite.write_text(transform.SOURCE)
        reduced = tmp / "reduce.c100"
        reduced.write_text(reduction.SOURCE)
        cases.append((reduced, reduction.CHECK_REDUCTION))
        assert "examples/gunzip.c100" in published
        cases += [(rewrite, transform.CHECK_TRANSFORM), (transform.EXAMPLE, transform.CHECK_GUNZIP)]
        for path in sorted(published - {"examples/packet.c100", "examples/gunzip.c100"}):
            cases.append((ROOT / path, MAIN.replace("EXPECTED", "0")))
        for name, value in (("callables", 0), ("borrowed", 42)):
            cases.append((ROOT / f"examples/{name}.c100", MAIN.replace("EXPECTED", str(value))))
        for opt in ("0", "2"):
            for unit, code in cases:
                for arm in (False, True):
                    execute(tmp, unit, code, opt, arm)
        reject(tmp)
    print(f"AArch64 QEMU and x86-64 freestanding O0/O2 passed {len(published)} examples, packet prefixes, ABI and trap recovery")


if __name__ == "__main__":
    main()
