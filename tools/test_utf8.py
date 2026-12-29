"""Check UTF-8 errors, all Unicode scalars and Python's strict decoder."""
import json
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG", "clang")
LIB = ROOT / "std/utf8.c100"
EXAMPLE = ROOT / "examples/unicode.c100"
EDGES = (0, 1, 127, 128, 2047, 2048, 0xD7FF, 0xE000, 0xFEFF, 0xFFFF, 0x10000, 0x10FFFF)
MALFORMED = {
    "Truncated": ["c2", "df", "e0", "e0 a0", "ed 9f", "f0", "f0 90", "f4 8f bf"],
    "InvalidLead": ["80", "bf", "f8", "ff"],
    "InvalidContinuation": ["c2 00", "df c0", "e1 80 7f", "e1 c2", "e0 a0 c0", "f0 90 7f",
                            "f0 90 80 7f", "f0 90 80 c0"],
    "Overlong": ["c0 80", "c1 bf", "e0 80", "e0 9f bf", "f0 80 80 80", "f0 8f bf bf"],
    "Surrogate": ["ed a0", "ed a0 80", "ed bf bf"],
    "OutOfRange": ["f4 90", "f4 90 80 80", "f5 80 80 80", "f7 bf bf bf"],
}
CHECKS = """
module checks;
import std.utf8;

#pure #terminates
bool good(slice<u8> data, u32 value, usize end) {
    match (utf8.validate(data)) {
        Ok(count) => { if (count != 3) { return false; } }
        Err(e) => { return false; }
    }
    match (utf8.decode(data, 1)) {
        Ok(s) => { return s.value == value && s.next == end; }
        Err(e) => { return false; }
    }
}

#pure #terminates
bool failed(slice<u8> data, usize offset, utf8.Utf8Error expected) {
    match (utf8.decode(data, offset)) {
        Ok(s) => { return false; }
        Err(e) => { return e == expected; }
    }
}

#pure #terminates
bool bad(slice<u8> data, utf8.Utf8Error expected) {
    if (!failed(data, 1, expected)) { return false; }
    match (utf8.validate(data)) {
        Ok(count) => { return false; }
        Err(e) => { return e == expected; }
    }
}

#terminates i32 main() {
    u8[1] buf = [65];
    auto empty = view(buf, 0, 0);
    match (utf8.validate(empty)) {
        Ok(count) => { if (count != 0) { return 1; } }
        Err(e) => { return 2; }
    }
    if (!failed(empty, 0, utf8.Utf8Error.Truncated)) { return 3; }
    if (!failed(empty, 1, utf8.Utf8Error.InvalidOffset)) { return 4; }
    auto one = view(buf, 0, 1);
    if (!failed(one, 1, utf8.Utf8Error.Truncated)) { return 5; }
    if (!failed(one, 18446744073709551615, utf8.Utf8Error.InvalidOffset)) { return 6; }
"""
# The freestanding probe returns -1 on invalid UTF-8 and -2 for zero or
# multiple scalars. For one scalar it must consume the exact byte sequence.
PROBE = """
module probe;
import std.utf8;
#pure #terminates
i32 bytes_main(slice<u8> data) {
    match (utf8.validate(data)) {
        Err(e) => { return -1; }
        Ok(count) => { if (count != 1) { return -2; } }
    }
    match (utf8.decode(data, 0)) {
        Err(e) => { return -3; }
        Ok(scalar) => {
            u32 value = scalar.value;
            if (scalar.next != data.len || value > 1114111) { return -4; }
            return cast<i32>(value);
        }
    }
}
"""
HOST = r"""
#include "runtime/core.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv) {
    static uint64_t scratch[4096];
    assert(argc == 2);
    unsigned total = (unsigned)strtoul(argv[1], NULL, 10);
    for (unsigned i = 0; i < total; ++i) {
        int32_t expected, result = -99;
        uint8_t data[64];
        assert(fread(&expected, sizeof expected, 1, stdin) == 1);
        int n = getchar();
        assert(n >= 0 && (size_t)n <= sizeof data);
        assert(fread(data, 1, (size_t)n, stdin) == (size_t)n);
        assert(c100_run(scratch, 4096, data, (size_t)n, &result) == 0);
        if (result != expected) {
            fprintf(stderr, "Expected %d, got %d for", expected, result);
            for (int j = 0; j < n; ++j) fprintf(stderr, " %02x", data[j]);
            return 1;
        }
    }
    assert(getchar() == EOF);
}
"""


def run(*args, stdin=None):
    p = subprocess.run(args, stdin=stdin, capture_output=True, text=True, timeout=30, cwd=ROOT)
    assert p.returncode == 0, (args, p.returncode, p.stderr[:800], p.stdout[:400])
    return p.stdout


def boundaries():
    cases = []
    for cp in EDGES:
        data = b"A" + chr(cp).encode("utf-8") + b"B"
        cases.append((data, f"good(view(x, 0, x.len), {cp}, {len(data)-1})"))
    for error, strings in MALFORMED.items():
        for text in strings:
            data = b"A" + bytes.fromhex(text)
            cases.append((data, f"bad(view(x, 0, x.len), utf8.Utf8Error.{error})"))
    code = [CHECKS]
    for n, (data, test) in enumerate(cases, 7):
        code.append(f"{{ u8[{len(data)}] x = {list(data)}; if (!{test}) {{ return {n}; }} }}")
    return "\n".join(code + ["return 0; }"])


def corpus(path):
    # Host-native int32, one byte of length, then an unmodified byte slice.
    header = struct.Struct("=iB")
    with path.open("wb") as stream:
        count = 0
        for cp in range(0x110000):
            if 0xD800 <= cp <= 0xDFFF:
                continue
            data = chr(cp).encode("utf-8")
            stream.write(header.pack(cp, len(data)) + data)
            count += 1
        assert count == 1112064
        rng = random.Random(100)
        samples = [b"", "A¢€😀".encode(), "e\u0301".encode()]
        samples.extend(bytes([x]) for x in range(256))
        samples.extend(x.to_bytes(2, "big") for x in range(65536))
        samples.extend(bytes.fromhex(s) for seq in MALFORMED.values() for s in seq)
        samples.extend(bytes(rng.randrange(256) for _ in range(rng.randrange(3, 25)))
                       for _ in range(4096))
        for data in samples:
            try:
                text = data.decode("utf-8", "strict")
                expected = ord(text) if len(text) == 1 else -2
            except UnicodeDecodeError:
                expected = -1
            stream.write(header.pack(expected, len(data)) + data)
            count += 1
        return count


def prove(source):
    proof = json.loads(run(CC, "prove", source, "--strict", "--json"))
    assert proof["strict"] and proof["ok"] and proof["proved"] > 0
    assert proof["unknown"] == proof["refuted"] == 0
    assert proof["termination"]["proved"] == proof["termination"]["functions"] >= 4


def check_inline_map(tmp):
    """Compare each inline continuation position with the certified byte map."""
    source = tmp / "inline.c100"
    source.write_text(LIB.read_text().replace("module std.utf8;", "module inline_map;") + """
bool agrees(slice<u8> bytes, u8 byte, u32 base) {
    match (continuation(byte)) {
        Ok(payload) => {
            match (decode(bytes,0)) {
                Ok(s) => { return s.next==bytes.len && s.value==base+cast<u32>(payload); }
                Err(e) => { return false; }
            }
        }
        Err(expected) => {
            match (decode(bytes,0)) {
                Ok(s) => { return false; }
                Err(e) => { return e==expected; }
            }
        }
    }
}
i32 main() {
    usize i=0;
    while (i<256) {
        u8 b=cast<u8>(i);
        u8[2] two=[194,b];
        u8[3] three=[225,128,b];
        u8[4] four=[241,128,128,b];
        #check(agrees(view(two,0,2),b,128));
        #check(agrees(view(three,0,3),b,4096));
        #check(agrees(view(four,0,4),b,262144));
        i=i+1;
    }
    return 0;
}
""")
    run(CC, "run", source)
    for level in ("0", "2"):
        run(CC, "build", source, "--opt", level, "-o", tmp / "inline-map")
        run(tmp / "inline-map")


def main():
    prove(LIB)
    api = [a for a in json.loads(run(CC, "index", LIB))["api"] if a["public"]]
    assert {a["id"] for a in api} == {"std.utf8.decode", "std.utf8.validate"}
    for a in api:
        assert a["effects"] == [] and a["capabilities"] == ["core"] and a["allocation"] == "none"
        assert a["verification"] == "verified" and a["errorType"] == "std.utf8.Utf8Error"
    with tempfile.TemporaryDirectory(prefix="c100 utf8 ") as folder:
        tmp = Path(folder)
        check_inline_map(tmp)
        checks, probe = tmp / "checks.c100", tmp / "probe.c100"
        binary, obj, host = tmp / "run", tmp / "probe.o", tmp / "host.c"
        checks.write_text(boundaries())
        probe.write_text(PROBE)
        host.write_text(HOST)
        prove(probe)
        for source in (EXAMPLE, checks):
            prove(source)
            run(CC, "run", source)
            for level in ("0", "2"):
                run(CC, "build", source, "--opt", level, "-o", binary)
                run(binary)
        samples = tmp / "samples"
        count = corpus(samples)
        for level in ("0", "2"):
            run(CC, "build", probe, "--freestanding", "--opt", level, "-o", obj)
            assert not run("nm", "-u", obj).strip()
            run(CLANG, "-std=c99", "-Wall", "-Werror", "-I", ROOT, host, obj, "-o", binary)
            with samples.open("rb") as stream:
                run(binary, str(count), stdin=stream)
    print(f"UTF-8 strict proofs, typed errors and {count} freestanding samples passed")


if __name__ == "__main__":
    main()
