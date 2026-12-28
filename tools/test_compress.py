"""Check fixed/stored gzip against the C100 writer, Python gzip and zlib."""
import ctypes as ct
import gzip
import json
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG", "clang")
LIB = ROOT / "std/compress.c100"
EXAMPLE = ROOT / "examples/compress.c100"
HEADER = bytes.fromhex("1f 8b 08 00 00 00 00 00 00 ff")
ERRORS = ("Truncated", "InvalidHeader", "UnsupportedMethod", "UnsupportedFlags",
          "UnsupportedBlock", "InvalidBlock", "InvalidPadding", "InvalidLength",
          "InvalidDistance", "InputLimit", "OutputLimit", "OutputTooSmall",
          "SizeMismatch", "ChecksumMismatch", "TrailingData")


def run(*args):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=90)
    assert p.returncode == 0, (args, p.returncode, p.stderr[:800], p.stdout[:1000])
    return p.stdout


def prove(unit):
    report = json.loads(run(CC, "prove", unit, "--strict", "--json"))
    assert report["ok"] and report["strict"] and report["unknown"] == report["refuted"] == 0
    assert report["termination"]["proved"] == report["termination"]["functions"] >= 15
    assert {"index bounds", "decreases", "overflow"} <= {x["kind"] for x in report["obligations"]}


def writer(tmp, raw):
    src, dst = tmp / "input", tmp / "data.gz"
    src.write_bytes(raw)
    run(tmp / "gzip", src, dst)
    wire = dst.read_bytes()
    dst.unlink()
    assert wire.startswith(HEADER) and wire[10] & 7 == 3 and gzip.decompress(wire) == raw
    return wire


def encoded(raw, level=6):
    c = zlib.compressobj(level, zlib.DEFLATED, 31, 8, zlib.Z_FIXED)
    wire = c.compress(raw) + c.flush()
    assert wire[10] & 7 in (1, 3) and gzip.decompress(wire) == raw
    return wire


def bits(text):
    # Characters are in transmission order, with the first bit placed in
    # the least significant position. Prefix one final fixed block.
    text = "110" + text
    text += "0" * (-len(text) % 8)
    return bytes(int(text[i:i+8][::-1], 2) for i in range(0, len(text), 8))


def literal(c):
    return f"{c+48:08b}" if c < 144 else f"{c+256:09b}"


def member(deflate, raw=b""):
    return HEADER + deflate + struct.pack("<II", zlib.crc32(raw), len(raw))


def packet(wire, capacity=512, error=None):
    if error is None:
        raw = gzip.decompress(wire)
        if len(raw) > capacity:
            error = "OutputTooSmall"
    if error:
        raw = b""
    reason = 0 if error is None else 255 if error == "Reject" else ERRORS.index(error) + 1
    return struct.pack("<BHHI", reason, capacity, len(raw), zlib.crc32(raw)) + raw + wire


def changed(data, i):
    result = bytearray(data)
    result[i] ^= 1
    return result


def invalid():
    empty = encoded(b"")
    good = encoded(b"message")
    stored = encoded(b"data", 0)
    for pos, c in [(0, 0), (1, 0), (3, 32), (3, 128)]:
        yield packet(good[:pos] + bytes([c]) + good[pos+1:], error="InvalidHeader")
    yield packet(good[:2] + b"\x07" + good[3:], error="UnsupportedMethod")
    for flag in [2, 4, 8, 16, 31]:
        yield packet(good[:3] + bytes([flag]) + good[4:], error="UnsupportedFlags")
    for kind in (0, 2, 4, 5):
        yield packet(member(bytes([kind])), error="UnsupportedBlock")
    for kind in (6, 7):
        yield packet(member(bytes([kind])), error="InvalidBlock")
    yield packet(stored[:10] + b"\x09" + stored[11:], error="InvalidPadding")
    yield packet(empty[:11] + b"\x80" + empty[12:], error="InvalidPadding")
    yield packet(changed(stored, 13), error="InvalidLength")
    for bad in ("11000110", "11000111", "11000100" + "11111"):
        yield packet(member(bits(bad)), error="InvalidLength")
    for dist in ("00000", "11110", "11111"):
        yield packet(member(bits("0000001" + dist)), error="InvalidDistance")
    yield packet(member(bits(literal(65) + "0000001" + "00001")), error="InvalidDistance")
    yield packet(good + b"\x00", error="TrailingData")
    yield packet(good + empty, error="TrailingData")
    for original in [good, empty, stored]:
        for i in range(8):
            yield packet(changed(original, -8+i), error="ChecksumMismatch" if i < 4 else "SizeMismatch")
        for end in range(len(original)):
            yield packet(original[:end], error="Truncated")
    # An expansion bound is checked before a length/distance pair writes.
    yield packet(encoded(b"x"*4096), 258)
    yield packet(good, 0)


def hosted_cases(tmp):
    good = writer(tmp, b"123456789")
    yield packet(good, 9)
    yield packet(good, 8)
    yield packet(changed(good, -8), error="ChecksumMismatch")
    yield packet(good[:-1], error="Truncated")
    yield packet(writer(tmp, b"abcabcabc"), 9)
    yield packet(encoded(b"stored", 0))
    yield packet(encoded(b""), 0)
    yield packet(member(bits("0000001" + "00000")), error="InvalidDistance")


def corpus(tmp):
    yield from hosted_cases(tmp)
    yield from invalid()
    yield packet(encoded(b"example")[:3] + b"\x01" + encoded(b"example")[4:])
    for n in range(256):
        yield packet(encoded(bytes([n])), 1)
    rng = random.Random(1952)
    for raw in [b"", b"123456789", bytes(range(256)), b"aaaa", b"0"*512,
                bytes(range(255, -1, -1))*2, rng.randbytes(512)]:
        yield packet(writer(tmp, raw), len(raw))
        yield packet(encoded(raw, 0), len(raw))
        yield packet(encoded(raw), len(raw))
    for n in range(3, 259):
        # One literal, followed by a distance-one overlapping copy.
        yield packet(writer(tmp, b"z" * (n + 1)))
    for _ in range(160):
        prefix = rng.randbytes(rng.randrange(1, 80))
        raw = (prefix * 512)[:rng.randrange(1, 513)]
        wire = encoded(raw)
        yield packet(wire)
        yield packet(wire, len(raw)-1)
        yield packet(wire[:rng.randrange(len(wire))], error="Reject")
        corrupt = changed(wire, rng.randrange(10, len(wire)-8))
        try:
            gzip.decompress(corrupt)
        except (OSError, EOFError, zlib.error):
            yield packet(corrupt, error="Reject")


def distance_cases():
    # Select the largest extra-bit spelling for each legal distance code.
    # The last case reads at exactly 32 KiB and expands a 258-byte match.
    for code in range(30):
        width = max(0, code // 2 - 1)
        distance = code + 1 if code < 4 else (3 + code % 2) << width
        prefix = (bytes(range(251))*131)[:distance]
        raw = prefix + (prefix * 258)[:258]
        stream = "".join(map(literal, prefix)) + "11000101" + f"{code:05b}" + "1"*width + "0000000"
        wire = member(bits(stream), raw)
        assert gzip.decompress(wire) == raw
        yield packet(wire, len(raw))


def long_cases(tmp):
    yield from distance_cases()
    raw = b"ABC" + b"z"*32765 + b"ABC" + b"z"*255
    yield packet(writer(tmp, raw), len(raw))
    yield packet(writer(tmp, raw), len(raw)-1)


def adapter(size):
    return """
import std.compress;
import std.io;
import std.mem;

#pure #terminates
usize word(u8 a, u8 b) {
    return cast<usize>(a) + cast<usize>(b) * 256;
}

#pure #terminates
u8 reason(compress.GzipError code) {
""" + "".join(f"if (code == compress.GzipError.{name}) {{ return {i}; }}\n"
             for i, name in enumerate(ERRORS, 1)) + """
    return 255;
}

#pure #terminates
bool untouched(slice<u8> bytes, usize start) {
    if (start > bytes.len) { return false; }
    while (start < bytes.len)
        #invariant(start <= bytes.len)
        #decreases(bytes.len - start)
    {
        if (bytes[start] != 165) { return false; }
        start = start + 1;
    }
    return true;
}

#noalloc #noblock #terminates
bool check_case(slice<u8> data) {
    if (data.len < 9) { return false; }
    u8 failure = data[0];
    usize capacity = word(data[1], data[2]);
    usize length = word(data[3], data[4]);
    if (length > data.len - 9) { return false; }
    usize end = 9 + length;
    auto expected = view(data, 9, end);
    auto wire = view(data, end, data.len);
    match (io.read_u32_le(data, 5)) {
        Err(code) => { return false; }
        Ok(crc) => { if (compress.crc32(expected) != crc) { return false; } }
    }
""" + f"    u8[{size + 2}] output = {str([165] * (size + 2))};" + """
    if (capacity > output.len - 2) { return false; }
    match (compress.gunzip(wire, view_mut(output, 1, 1 + capacity))) {
        Err(code) => {
            if (failure != 255 && reason(code) != failure) { return false; }
            if (capacity > output.len - 2) { return false; }
            return output[0] == 165 && untouched(view(output, 0, output.len), 1 + capacity);
        }
        Ok(n) => {
            if (failure != 0 || n != length || n > capacity || n > output.len - 2) { return false; }
            usize stop = 1 + n;
            return output[0] == 165 && mem.equal(expected, view(output, 1, stop))
                && untouched(view(output, 0, output.len), stop);
        }
    }
}
"""


def freestanding(tmp, size, level, packets):
    source = tmp / f"probe{size}.c100"
    source.write_text("module probe;\n" + adapter(size) + """
#noalloc #terminates
i32 bytes_main(slice<u8> data) {
    if (check_case(data)) { return 0; }
    return 1;
}
""")
    prove(source)
    obj, lib = tmp / "probe.o", tmp / f"core{size}_{level}.so"
    run(CC, "build", source, "--freestanding", "--opt", level, "-o", obj)
    assert not run("nm", "-u", obj).strip()
    run(CLANG, "-shared", obj, "-o", lib)
    probe = ct.CDLL(str(lib)).c100_run
    probe.argtypes = (ct.POINTER(ct.c_uint64), ct.c_size_t, ct.c_char_p, ct.c_size_t, ct.POINTER(ct.c_int32))
    scratch = (ct.c_uint64 * 524288)()
    result = ct.c_int32()
    for n, packet in enumerate(packets, 1):
        trap = probe(scratch, len(scratch), packet, len(packet), ct.byref(result))
        assert trap == result.value == 0, (size, level, n, packet[:200], trap, result.value)
    return n


def hosted(tmp):
    yield EXAMPLE
    cases = list(hosted_cases(tmp))
    for start in range(0, len(cases), 4):
        parts = ["module hosted;", adapter(512), "#noalloc #terminates i32 main() {"]
        for n, row in enumerate(cases[start:start+4], start+1):
            parts += [f"{{ u8[{len(row)}] x = {list(row)};",
                      f"if (!check_case(view(x, 0, {len(row)}))) {{ return {n}; }} }}"]
        unit = tmp / f"hosted{start}.c100"
        unit.write_text("\n".join(parts + ["return 0; }"]))
        yield unit


def main():
    prove(LIB)
    api = {a["id"]: a for a in json.loads(run(CC, "index", LIB))["api"] if a["public"]}
    for name in ("crc32", "gunzip"):
        item = api["std.compress." + name]
        assert item["allocation"] == "none" and item["verification"] == "verified"
        assert item["capabilities"] == ["core"]
        if name == "gunzip":
            assert item["modes"] == ["shared", "exclusive"] and item["effects"] == ["external"]
            assert item["errorType"] == "std.compress.GzipError" and item["successType"] == "usize"
            assert {"std.compress.GzipError." + name for name in ERRORS} == set(item["errors"])
        else:
            assert item["modes"] == ["shared"] and not item["effects"]
    with tempfile.TemporaryDirectory(prefix="c100 gzip ") as folder:
        tmp = Path(folder)
        run(CC, "build", "tools/gzip.c100", "--host", "tools/gzip_host.c", "--opt", "2", "-o", tmp / "gzip")
        rows = list(corpus(tmp))
        for level in ("0", "2"):
            count = freestanding(tmp, 512, level, rows)
        print(f"gzip and CRC-32 passed {count} freestanding cases per optimization level")
        count = freestanding(tmp, 33026, "0", long_cases(tmp))
        print(f"gzip full-window O0 passed {count} distance and output limit cases")
        binary = tmp / "run"
        for src in hosted(tmp):
            prove(src)
            run(CC, "run", src)
            for level in ("0", "2"):
                run(CC, "build", src, "--opt", level, "-o", binary)
                run(binary)
    print("C100 writer, zlib, fixed and stored blocks, typed errors and strict proofs passed")


if __name__ == "__main__":
    main()
