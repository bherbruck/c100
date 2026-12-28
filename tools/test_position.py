"""Compare byte/UTF-16 coordinates with Python's strict Unicode codecs."""
import ctypes as ct
import itertools
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG", "clang")
LIB = ROOT / "std/position.c100"
EXAMPLE = ROOT / "examples/positions.c100"
INVALID, SPLIT_SCALAR, SPLIT_SURROGATE = 1, 2, 3
MAX = 255  # The C100 adapter expands this test sentinel to usize's maximum.


def packet(data, reverse, a, b, expected):
    if isinstance(expected, int):
        expected = (expected, 0, 0)
    return bytes([len(data), reverse, a, b, *expected]) + data


def positions(data):
    # Use only LSP's three line endings. str.splitlines() would also
    # treat vertical tab, next line and Unicode paragraph separators as EOL.
    try:
        text = data.decode("utf-8", "strict")
    except UnicodeDecodeError:
        for reverse in (False, True):
            for at in (0, 1, MAX):
                yield packet(data, reverse, at, at, INVALID)
        return
    pieces = re.split("(\\r\\n|\\r|\\n)", text)
    forward, lines, base = {}, [], 0
    for line, content in enumerate(pieces[::2]):
        reverse = {}
        for end in range(len(content) + 1):
            prefix = content[:end]
            offset = base + len(prefix.encode("utf-8"))
            units = len(prefix.encode("utf-16-le")) // 2
            forward[offset] = (0, line, units)
            reverse[units] = (0, offset, 0)
        lines.append(reverse)
        eol = pieces[2 * line + 1] if 2 * line + 1 < len(pieces) else ""
        if eol == "\r\n":
            forward[offset + 1] = forward[offset]
        base = offset + len(eol)
    assert base == len(data) < MAX - 1
    for at in (*range(base + 2), MAX):
        yield packet(data, False, at, 0, forward.get(min(at, base), SPLIT_SCALAR))
    for line, reverse in enumerate(lines):
        last = max(reverse)
        for column in (*range(last + 2), MAX):
            expected = reverse.get(min(column, last), SPLIT_SURROGATE)
            yield packet(data, True, line, column, expected)
    for line in (len(lines), MAX):
        for column in (0, MAX):
            yield packet(data, True, line, column, (0, base, 0))


def examples():
    for text in ("", "\r", "\n", "\r\n", "\r\r\n\n", "a\rb\nc\r\n", "A😀b\r\né",
                 "e\u0301\t😀", "\0\v\f\x85\u2028\u2029", "\ufeff漢\n🌊🌊",
                 "\x7f\x80\u07ff\u0800\uD7FF\uE000\uFFFF\U00010000\U0010FFFF"):
        yield text.encode()
    for bad in ("80", "ff", "c0 80", "e0 80 80", "ed a0 80", "f4 90 80 80",
                "df", "e2 82", "f0 9f 98", "c3 28"):
        yield "😀\r\n".encode() + bytes.fromhex(bad)


def random_text(count):
    rng = random.Random(1616)
    alphabet = ["a", "\r", "\n", "\r\n", "\t", "😀", "é", "中", "\u0301", "\u2028"]
    for _ in range(count):
        values = rng.choices(alphabet, k=rng.randrange(16))
        values.append(chr(rng.randrange(0x10000, 0x110000)))
        yield "".join(values).encode()


# Each packet holds a slice length, direction, two arguments, expected
# error and expected coordinates. The remaining bytes contain the document.
PROBE = """
module probe;
import std.position;

#pure #terminates
usize argument(u8 n) {
    if (n == 255) { return 18446744073709551615; }
    return cast<usize>(n);
}

#pure #terminates
i32 error(position.PositionError code, u8 expected) {
    if (expected == 1 && code == position.PositionError.InvalidUtf8) { return 0; }
    if (expected == 2 && code == position.PositionError.SplitScalar) { return 0; }
    if (expected == 3 && code == position.PositionError.SplitSurrogate) { return 0; }
    return 1;
}

#pure #terminates
i32 probe(slice<u8> packet) {
    if (packet.len < 7) { return 2; }
    usize end = 7 + cast<usize>(packet[0]);
    if (end > packet.len) { return 3; }
    auto text = view(packet, 7, end);
    usize at = argument(packet[2]);
    if (packet[1] == 0) {
        match (position.position_at(text, at)) {
            Err(code) => { return error(code, packet[4]); }
            Ok(p) => {
                if (packet[4] != 0 || p.line != cast<usize>(packet[5])) { return 4; }
                if (p.character != cast<usize>(packet[6])) { return 5; }
                return 0;
            }
        }
    }
    match (position.offset_at(text, at, argument(packet[3]))) {
        Err(code) => { return error(code, packet[4]); }
        Ok(byte) => {
            if (packet[4] != 0 || byte != cast<usize>(packet[5])) { return 6; }
            return 0;
        }
    }
}
"""


def hosted():
    # Sample both directions across each fixed and randomized fixture.
    rows = []
    for data in itertools.chain(examples(), random_text(15)):
        for reverse, group in itertools.groupby(positions(data), key=lambda p: p[1]):
            candidates = list(group)
            rows.extend((candidates[0], candidates[len(candidates) // 2]))
    raw = b"".join(p.ljust(64, b"\0") for p in rows)
    assert len(raw) == len(rows) * 64
    # Exercise offsets, lines and columns above 255 separately from the
    # compact reference packet used for exhaustive boundary checks.
    long_text = ("\r\n" * 260 + "x" * 260 + "😀\n").encode()
    return PROBE + "#terminates i32 main() {\n" + f"""
    u8[{len(long_text)}] document = {list(long_text)};
    u8[{len(raw)}] packets = {list(raw)};""" + """
    auto text = view(document, 0, document.len);
    match (position.position_at(text, 784)) {
        Ok(p) => { if (p.line != 260 || p.character != 262) { return 8; } }
        Err(e) => { return 9; }
    }
    match (position.offset_at(text, 260, 262)) {
        Ok(n) => { if (n != 784) { return 10; } }
        Err(e) => { return 11; }
    }
    usize i = 0;
    while (i < packets.len) #invariant(i <= packets.len) #decreases(packets.len - i) {
        if (packets.len - i < 64) { return 7; }
        i32 status = probe(view(packets, i, i + 64));
        if (status != 0) { return status; }
        i = i + 64;
    }
    return 0;
}
"""


def run(*args):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=45)
    assert p.returncode == 0, (args, p.returncode, p.stderr[:600], p.stdout[:600])
    return p.stdout


def prove(src):
    report = json.loads(run(CC, "prove", src, "--strict", "--json"))
    assert report["strict"] and report["ok"] and report["refuted"] == report["unknown"] == 0
    assert report["termination"]["proved"] == report["termination"]["functions"] >= 4


def corpus():
    yield from examples()
    yield from random_text(300)
    for byte in range(256):
        yield bytes([byte])
    for endings in itertools.product(("\n", "\r", "\r\n", "😀"), repeat=4):
        yield "".join(endings).encode()


def freestanding(tmp, src, opt):
    obj, lib = tmp / "probe.o", tmp / f"positions{opt}.so"
    run(CC, "build", src, "--freestanding", "--opt", opt, "-o", obj)
    assert not run("nm", "-u", obj).strip()
    run(CLANG, "-shared", obj, "-o", lib)
    probe = ct.CDLL(str(lib)).c100_run
    probe.argtypes = (ct.POINTER(ct.c_uint64), ct.c_size_t, ct.c_char_p, ct.c_size_t, ct.POINTER(ct.c_int32))
    scratch = (ct.c_uint64 * 4096)()
    out = ct.c_int32()
    count = 0
    for data in corpus():
        for p in positions(data):
            trap = probe(scratch, len(scratch), p, len(p), ct.byref(out))
            assert trap == 0 and out.value == 0, (data, p[:7], trap, out.value)
            count += 1
    return count


def main():
    prove(LIB)
    api = [a for a in json.loads(run(CC, "index", LIB))["api"] if a["public"]]
    assert {a["id"] for a in api} == {"std.position.offset_at", "std.position.position_at"}
    for entry in api:
        assert entry["allocation"] == "none" and entry["capabilities"] == ["core"]
        assert entry["effects"] == [] and entry["verification"] == "verified"
        assert entry["errorType"] == "std.position.PositionError"
    with tempfile.TemporaryDirectory(prefix="c100 position ") as folder:
        tmp = Path(folder)
        tests, core, binary = tmp / "tests.c100", tmp / "core.c100", tmp / "run"
        tests.write_text(hosted())
        core.write_text(PROBE + "#pure #terminates i32 bytes_main(slice<u8> p){return probe(p);}")
        prove(core)
        for src in (EXAMPLE, tests):
            prove(src)
            run(CC, "run", src)
            for opt in ("0", "2"):
                run(CC, "build", src, "--opt", opt, "-o", binary)
                run(binary)
        for opt in ("0", "2"):
            count = freestanding(tmp, core, opt)
    print(f"UTF-8 and LSP positions, clamping, malformed text and {count} freestanding cases passed")


if __name__ == "__main__":
    main()
