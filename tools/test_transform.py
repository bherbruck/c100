"""Exercise the freestanding data output ABI, rollback and bounded gzip decoding."""
import ctypes as ct
import gzip
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from test_compress import long_cases

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG", "clang")
EXAMPLE = ROOT / "examples/gunzip.c100"
ARM = "aarch64-linux-gnu"

# Write before both normal returns and nested traps. A negative program
# result is a normal return, distinct from a trap number in the C status.
SOURCE = """
module transform;
i32 update(slice_mut<u8> dest, u8 code) #ensures(result != -5) {
    dest[0] = dest[0] + 1;
    #check(code != 3);
    if (code == 5) { return -5; }
    if (code == 6) { dest[dest.len] = 1; }
    if (code == 9) { return cast<i32>(cast<u8>(cast<u32>(code) + 256)); }
    if (code == 255) { return -7; }
    return cast<i32>(code);
}
i32 transform_main(slice<u8> input, slice_mut<u8> output) {
    if (input.len < 1) { return -1; }
    if (output.len < 1) { return -2; }
    return update(output, input[0]);
}
"""

# The AArch64 test links the same harnesses without a C library.
PREAMBLE = r"""
#include "runtime/core.h"
#if C100_CORE_ABI != 2
#error Unexpected freestanding ABI
#endif
#define CHECK(expr) do { if (!(expr)) return __LINE__; } while (0)
#define CELLS 65536
static uint64_t scratch[CELLS];
#ifdef __aarch64__
int checked_run(uint64_t *, size_t, const uint8_t *, size_t, uint8_t *, size_t, int32_t *);
#else
#define checked_run c100_transform
#endif
"""

CHECK_TRANSFORM = r"""
int test_runner(void) {
    int32_t result[3] = {41, 42, 43};
    uint8_t input[] = {17, 5};
    uint8_t out[] = {13, 20, 30, 40};
    const uint8_t traps[] = {3, 5, 6, 9};
    for (unsigned i = 0; i < sizeof traps; ++i) {
        input[0] = traps[i];
        result[1] = 42;
        uint8_t previous = out[1];
        for (unsigned repeat = 0; repeat < 2; ++repeat) {
            CHECK(checked_run(scratch, CELLS, input, 2, out+1, 2, result+1) == traps[i]);
            CHECK(result[1] == 42 && out[1] == previous && input[0] == traps[i]);
        }
        input[0] = 17;
        CHECK(checked_run(scratch, CELLS, input, 2, out+1, 2, result+1) == 0);
        CHECK(result[1] == 17 && out[1] == previous + 1);
        CHECK(result[0] == 41 && result[2] == 43 && input[1] == 5);
        CHECK(out[0] == 13 && out[2] == 30 && out[3] == 40);
    }
    input[0] = 255;
    CHECK(checked_run(scratch, CELLS, input, 1, out+1, 2, result+1) == 0);
    CHECK(result[1] == -7 && out[1] == 25 && out[2] == 30);
    CHECK(checked_run(scratch, CELLS, NULL, 0, NULL, 0, result+1) == 0);
    CHECK(result[1] == -1);
    CHECK(checked_run(scratch, CELLS, input, 1, NULL, 0, result+1) == 0);
    CHECK(result[1] == -2);
    CHECK(checked_run(scratch, CELLS, input, 1, NULL, 1, result+1) == 7);
    CHECK(result[1] == -2);
    return 0;
}
"""

CHECK_GUNZIP = r"""
int test_runner(void) {
    const uint8_t data[] = {
        31,139,8,0,0,0,0,0,4,3,51,52,50,54,49,53,51,183,176,4,0,38,57,244,203,9,0,0,0
    };
    uint8_t out[] = {55, 0, 0, 0, 0, 0, 0, 0, 0, 0, 19, 77};
    int32_t result = 42;
    CHECK(checked_run(scratch, CELLS, data, sizeof data, out+1, 10, &result) == 0);
    CHECK(result == 9 && out[0] == 55 && out[10] == 19 && out[11] == 77);
    for (int i = 1; i <= 9; ++i) CHECK(out[i] == 48 + i);
    CHECK(checked_run(scratch, CELLS, data, sizeof data, out+1, 8, &result) == 0);
    CHECK(result == -2 && out[0] == 55 && out[11] == 77);
    return 0;
}
"""


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=90)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:800])
    return p.stdout


def build(tmp, unit, level, harness):
    obj = tmp / "transform.o"
    run(CC, "build", unit, "--freestanding", "--opt", level, "-o", obj)
    assert not run("nm", "-u", obj).strip()
    exports = {line.split()[-1] for line in run("nm", "-g", "--defined-only", obj).splitlines()}
    assert "c100_transform" in exports and "c100_run" not in exports
    host, exe = tmp / "embed.c", tmp / "embed"
    host.write_text(PREAMBLE + harness + "\nint main(void) { return test_runner(); }\n")
    run(CLANG, "-std=c99", "-Wall", "-Werror", "-I", ROOT, host, obj, "-o", exe)
    run(exe)
    lib = tmp / f"{unit.stem}-{level}.so"
    run(CLANG, "-shared", obj, "-o", lib)
    fn = ct.CDLL(str(lib)).c100_transform
    ptr = ct.c_void_p
    fn.argtypes = [ptr, ct.c_size_t, ptr, ct.c_size_t, ptr, ct.c_size_t, ptr]
    fn.restype = ct.c_int
    return fn


def invalid_buffers(fn):
    scratch = (ct.c_uint64 * 2048)()
    source = ct.create_string_buffer(b"abcdefgh")
    output = ct.create_string_buffer(b"12345678")
    result = ct.c_int32(42)
    s, a, b, r = map(ct.addressof, (scratch, source, output, result))
    maximum = (1 << 64) - 1
    base = [s, len(scratch), a, 8, b, 8, r]
    for index, bad in (
        (0, 0), (0, s+1), (1, maximum), (1, 0), (1, 15), (2, 0), (2, maximum-3),
        (3, maximum), (4, 0), (4, maximum-3), (5, maximum), (6, 0), (6, b+1),
        (2, s+8), (4, s+8), (6, s+8), (2, b), (4, a+3), (6, a+4), (6, b+4)
    ):
        args = base.copy()
        args[index] = bad
        assert fn(*args) == 7, (index, bad)
        assert not any(scratch) and result.value == 42
        assert source.raw == b"abcdefgh\0" and output.raw == b"12345678\0"

    # The caller ranges may be adjacent. Find the first successful scratch
    # size and require guard preservation for every smaller one.
    data = ct.create_string_buffer(b"abcABCD")
    address = ct.addressof(data)
    for cells in range(len(scratch)):
        scratch[cells] = 123456
        status = fn(scratch, cells, address, 3, address+3, 4, r)
        assert scratch[cells] == 123456
        if status == 0:
            assert result.value == 97 and data.raw == b"abcBBCD\0"
            break
        assert status == 7 and result.value == 42 and data.raw == b"abcABCD\0"
    else:
        raise AssertionError("no successful invocation")
    assert cells > 7


def decode(fn, wire, expected, capacity, result):
    cells = len(wire) + capacity + 65536
    scratch = (ct.c_uint64 * (cells + 2))()
    scratch[0] = scratch[cells+1] = 123456
    value = ct.c_int32(-99)
    out = ct.create_string_buffer(b"\xa5" * (capacity+2), capacity+2)
    data = ct.create_string_buffer(wire, len(wire))
    trap = fn(ct.byref(scratch, 8), cells, data, len(wire), ct.byref(out, 1), capacity, ct.byref(value))
    assert trap == 0 and value.value == result, (trap, value.value, result, len(wire), capacity)
    assert scratch[0] == scratch[cells+1] == 123456 and data.raw == wire
    assert out[0] == out[-1] == b"\xa5"
    if result >= 0:
        assert out.raw[1:1+result] == expected
        assert out.raw[1+result:] == b"\xa5" * (capacity+1-result)


def gunzip(fn, cases):
    for row in cases:
        error, capacity, n = struct.unpack_from("<BHH", row)
        raw, wire = row[9:9+n], row[9+n:]
        decode(fn, wire, raw, capacity, -2 if error else n)
    # A normal return after an application error is different from a trap.
    raw = b"123456789"
    wire = bytearray(gzip.compress(raw, mtime=0))
    wire[-8] ^= 1
    decode(fn, bytes(wire), None, len(raw), -1)


def reject(tmp):
    obj, bad = tmp / "transform.o", tmp / "wrong.c100"
    before = obj.read_bytes()
    entry = "i32 transform_main(slice<u8> x, slice_mut<u8> y) {return 0;}"
    for source in (
        entry + "i32 main() {return 0;}",
        entry + "i32 bytes_main(slice<u8> z) {return 0;}",
        entry + "i32 bytes_main<T>(T z) {return 0;}",
        "i32 bytes_main<T>(T z) {return 0;}",
        entry.replace("slice_mut", "slice"),
        entry.replace("slice<u8>", "slice_mut<u8>"),
        entry.replace("<u8>", "<i8>"),
        entry.replace("i32", "u32"),
        entry.replace(", slice_mut<u8> y", ""),
        entry.replace(" y)", " y, u8 z)"),
        entry.replace("_main(", "_main<T>("),
        "async " + entry,
        entry + "async i32 task() {return 0;}",
        entry + "i32 unused() {auto p = alloc(1); free(p); return 1;}",
    ):
        bad.write_text("module wrong;\n" + source)
        report = json.loads(run(CC, "check", bad, "--freestanding", "--json", status=1))
        code = "E0500" if source.startswith("async") else "E0600" if source.startswith(entry) and (
            "alloc(" in source or "async " in source) else "E0400"
        assert not report["ok"] and report["diagnostics"][0]["code"] == code, (source, report)
        run(CC, "build", bad, "--freestanding", "-o", obj, status=1)
        assert obj.read_bytes() == before


def discovery():
    profile = json.loads(run(CC, "examples", "std.compress.gunzip", "--target", ARM, "--json"))
    assert profile["coreABI"] == 2 and profile["profile"] == "freestanding"
    samples = {x["id"]: x["entry"] for x in profile["examples"]}
    assert samples["examples/gunzip.c100"] == "transform_main"
    assert samples["examples/compress.c100"] == "main"
    hosted = json.loads(run(CC, "examples", "std.compress.gunzip", "--json"))
    assert "examples/gunzip.c100" not in {x["id"] for x in hosted["examples"]}


def main():
    discovery()
    proof = json.loads(run(CC, "prove", EXAMPLE, "--strict", "--json"))
    assert proof["ok"] and not proof["unknown"] and not proof["refuted"]
    with tempfile.TemporaryDirectory(prefix="c100 transform ") as folder:
        tmp = Path(folder)
        fixture = tmp / "rewrite.c100"
        fixture.write_text(SOURCE)
        run(CC, "build", "tools/gzip.c100", "--host", "tools/gzip_host.c", "--opt", "2", "-o", tmp / "gzip")
        cases = list(long_cases(tmp))
        for level in ("0", "2"):
            invalid_buffers(build(tmp, fixture, level, CHECK_TRANSFORM))
            fn = build(tmp, EXAMPLE, level, CHECK_GUNZIP)
            gunzip(fn, cases)
            if len(sys.argv) > 2:
                wire = Path(sys.argv[2]).read_bytes()
                raw = gzip.decompress(wire)
                decode(fn, wire, raw, len(raw)+1, len(raw))
                print(f"O{level} expanded {len(wire)} distribution bytes to {len(raw)} checked bytes")
        reject(tmp)
    print("Freestanding transform guards, trap rollback, output preservation and gzip passed")


if __name__ == "__main__":
    main()
