"""Check quoted JSON strings against Python and round-trip through std.json."""
import json
from pathlib import Path
import random
import struct
import tempfile

from test_json import CC, LIB, ROOT, prove, run
from test_json_members import BASE, PROBE, error_id, freestanding

EXAMPLE = ROOT / "examples/json_encode.c100"


def packet(raw, capacity=64):
    # Compare every byte of the backing array, including guards and unused space.
    expected = bytearray([165] * 66)
    try:
        quoted = json.dumps(raw.decode("utf-8"), ensure_ascii=False).encode("utf-8")
    except UnicodeDecodeError:
        size, error = 0, "InvalidUtf8"
    else:
        size = len(quoted)
        error = "OutputTooSmall" if size > capacity else None
        if not error:
            expected[1:1+size] = quoted
    return struct.pack("<BBH", capacity, error_id(error), size) + expected + raw


def edges():
    yield packet(b"", 0)
    yield packet(b"", 2)
    for raw in (b'"\\/\b\f\n\r\t', b"\x00\x01\x0b\x0f\x1a\x1f",
                "e\u0301é€😃".encode(), "</script>\u2028\u2029".encode(), b"a"*62):
        size = len(json.dumps(raw.decode(), ensure_ascii=False).encode())
        yield packet(raw, size)
        yield packet(raw, size-1)
    yield packet("\ufeff\u007f\u0080\u07ff\u0800\ud7ff\ue000\uffff\U00010000\U0010ffff".encode())
    yield packet(b"ok\xff", 0)
    for suffix in (b"\x80", b"\xc0\x80", b"\xe0\x80\x80", b"\xe2\x82",
                   b"\xed\xa0\x80", b"\xf4\x90\x80\x80", b"\xf0\x90\x80"):
        yield packet(b'prefix"\x00' + suffix)


def corpus():
    yield from edges()
    for n in range(256):
        yield packet(bytes([n]))
    for n in range(65536):
        yield packet(n.to_bytes(2, "big"))
    for capacity in range(65):
        yield packet(b"\0"*10 + b"ab", capacity)
    rng = random.Random(7141)
    for _ in range(1024):
        text = "".join(rng.choices('"\\/\n\0\x0c\x1fa😀e\u0301€', k=rng.randrange(24)))
        yield packet(text.encode(), rng.randrange(65))
        yield packet(rng.randbytes(rng.randrange(48)), rng.randrange(65))
        scalars = [rng.randrange(0x110000) for _ in range(15)]
        yield packet("".join(chr(c) for c in scalars if not 0xd800 <= c <= 0xdfff).encode())
    yield packet(b"\0"*4096)
    yield packet(b"a"*4096 + b"\xff", 1)


ENCODE = BASE + """
#noalloc #noblock #terminates
bool round_trip(slice<u8> data, slice<u8> quoted) {
    match (json.decoded_length(quoted, 0)) {
        Err(e) => { return false; }
        Ok(n) => { if (n != data.len) { return false; } }
    }
    u8[64] restored = """ + str([0] * 64) + """;
    match (json.decode_string(quoted, 0, view_mut(restored, 0, restored.len))) {
        Err(e) => { return false; }
        Ok(n) => {
            if (n > restored.len) { return false; }
            return mem.equal(data, view(restored, 0, n));
        }
    }
}

#noalloc #noblock #terminates
bool check_case(slice<u8> packet) {
    if (packet.len < 70) { return false; }
    usize capacity = cast<usize>(packet[0]);
    if (capacity > 64) { return false; }
    u8 error = packet[1];
    usize size = word(packet[2], packet[3]);
    auto expected = view(packet, 4, 70);
    auto data = view(packet, 70, packet.len);
    match (json.encoded_length(data)) {
        Err(e) => {
            if (e != json.JsonError.InvalidUtf8 || error_id(e) != error) { return false; }
        }
        Ok(n) => { if (n != size || n < 2) { return false; } }
    }
    u8[66] guard = """ + str([165] * 66) + """;
    match (json.encode_string(data, view_mut(guard, 1, capacity + 1))) {
        Err(e) => { if (error_id(e) != error) { return false; } }
        Ok(n) => {
            if (error != 0 || n != size || n > 64) { return false; }
            if (!round_trip(data, view(guard, 1, n + 1))) { return false; }
        }
    }
    return mem.equal(view(guard, 0, guard.len), expected);
}
"""


def hosted(tmp):
    yield EXAMPLE
    # Keep each verifier call graph small, with no loop over external writes.
    cases = list(edges())
    for start in range(0, len(cases), 4):
        parts = ["module hosted;", ENCODE, "#noalloc #terminates i32 main() {"]
        for n, row in enumerate(cases[start:start+4], start+1):
            parts += [f"{{ u8[{len(row)}] x = {list(row)};",
                      f"if (!check_case(view(x, 0, {len(row)}))) {{ return {n}; }} }}"]
        unit = tmp / f"encode{start}.c100"
        unit.write_text("\n".join(parts + ["return 0; }"]))
        yield unit


def main():
    prove(LIB)
    api = {a["id"]: a for a in json.loads(run(CC, "index", LIB))["api"] if a["public"]}
    for name in ("encoded_length", "encode_string"):
        item = api["std.json." + name]
        assert item["allocation"] == "none" and item["verification"] == "verified"
        assert item["capabilities"] == ["core"]
        assert item["errorType"] == "std.json.JsonError" and item["successType"] == "usize"
        assert "std.json.JsonError.LengthOverflow" in item["errors"]
        if name == "encode_string":
            assert item["modes"] == ["shared", "exclusive"] and item["effects"] == ["external"]
        else:
            assert item["modes"] == ["shared"] and not item["effects"]
    with tempfile.TemporaryDirectory(prefix="json encode ") as folder:
        tmp = Path(folder)
        probe = tmp / "encode_core.c100"
        probe.write_text("module probe;\n" + ENCODE + PROBE)
        prove(probe)
        count = freestanding(tmp, probe, corpus)
        print(f"JSON encoding passed {count} freestanding samples per optimization level")
        binary = tmp / "run"
        for source in hosted(tmp):
            prove(source)
            run(CC, "run", source)
            for level in ("0", "2"):
                run(CC, "build", source, "--opt", level, "-o", binary)
                run(binary)
    print("JSON escaping, preflight, round trips, guard bytes and strict proofs passed")


if __name__ == "__main__":
    main()
