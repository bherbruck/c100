"""Check one-frame WebSocket header parsing against an independent Python oracle."""
import ctypes as ct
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
LIB = ROOT / "std/ws.c100"
EXAMPLE = ROOT / "examples/ws.c100"
OPCODES = {0: "Continuation", 1: "Text", 2: "Binary", 8: "Close", 9: "Ping", 10: "Pong"}
ERRORS = ("InvalidOffset", "Truncated", "ReservedBits", "ReservedOpcode",
          "FragmentedControl", "ControlTooLarge", "InvalidCloseLength",
          "NonCanonicalLength", "LengthHighBit")


def oracle(data, at):
    if at > len(data):
        return "InvalidOffset"
    if len(data) - at < 2:
        return "Truncated"
    a, b = data[at:at + 2]
    fin, op, masked, length = a >> 7, a & 15, b >> 7, b & 127
    if a & 0x70:
        return "ReservedBits"
    if op not in OPCODES:
        return "ReservedOpcode"
    if op & 8:
        if not fin:
            return "FragmentedControl"
        if length > 125:
            return "ControlTooLarge"
        if op == 8 and length == 1:
            return "InvalidCloseLength"
    pos = at + 2
    if length >= 126:
        spec, minimum = (">H", 126) if length == 126 else (">Q", 65536)
        try:
            length, = struct.unpack_from(spec, data, pos)
        except struct.error:
            return "Truncated"
        pos += struct.calcsize(spec)
        if length >= (1 << 63):
            return "LengthHighBit"
        if length < minimum:
            return "NonCanonicalLength"
    payload = pos + 4 * masked
    if payload > len(data):
        return "Truncated"
    return fin, op, pos if masked else 0, payload, length


def packet(data, at):
    # 15 metadata bytes followed by up to 33 input bytes. Offset 255
    # exercises usize::MAX. Zero cannot be the start of a masking key.
    assert len(data) <= 33 and (0 <= at < 255 or at == 2**64 - 1)
    expected = oracle(data, at)
    head = bytes([len(data), min(at, 255)])
    if isinstance(expected, str):
        head += bytes([1 + ERRORS.index(expected)]) + bytes(12)
    else:
        head += struct.pack("<BBBBBQ", 0, *expected)
    return head + data.ljust(33, b"\0")


def edges():
    for at in (0, 1, 2**64 - 1):
        yield b"", at
    yield b"abc", 3
    for value in (0, 1, 125, 126, 65535, 65536, 2**32 - 1, 2**32, 2**63 - 1):
        size = bytes([value]) if value < 126 else (
            struct.pack(">BH", 126, value) if value < 65536 else struct.pack(">BQ", 127, value))
        yield b"\x02" + size, 0
        yield b"abc\x81" + bytes([128 | size[0]]) + size[1:] + b"maskPAY", 3
    for length in (0, 125):
        yield b"\x82\x7e" + struct.pack(">H", length), 0
    for length in (0, 65535, 2**63, 2**64 - 1):
        yield b"\x82\x7f" + struct.pack(">Q", length), 0
    for code in OPCODES:
        yield bytes([128 | code, 0]), 0
        yield bytes([code, 125]), 0
    for text in ("91 00", "a2 00", "c1 00", "8b 00", "83 00", "88 01",
                 "89 7e 00 7e", "8a ff", "88 02", "8a fd 00 00 00 00"):
        yield bytes.fromhex(text), 0
    for data in (bytes.fromhex("81 fe 00 7e 01 02 03 04"),
                 bytes.fromhex("82 ff 01 23 45 67 89 ab cd ef 01 02 03 04")):
        for cut in range(len(data) + 1):
            yield b"*" + data[:cut], 1


def random_cases(count):
    rng = random.Random(6455)
    for _ in range(count):
        prefix = rng.randbytes(rng.randrange(7))
        op = rng.choice(list(OPCODES)) | rng.choice((0, 128))
        tag = rng.choice((rng.randrange(126), 126, 127)) | rng.choice((0, 128))
        yield prefix + bytes([op, tag]) + rng.randbytes(rng.randrange(20)), len(prefix)


def adapter():
    lines = ["module probe;", "import std.ws;",
             "#pure #terminates u8 error(ws.FrameError code) {"]
    for n, name in enumerate(ERRORS, 1):
        lines.append(f"if (code == ws.FrameError.{name}) {{ return {n}; }}")
    lines.extend(["return 255; }", "#pure #terminates u8 opcode(ws.Opcode code) {"])
    for n, name in OPCODES.items():
        lines.append(f"if (code == ws.Opcode.{name}) {{ return {n}; }}")
    return "\n".join(lines) + """
    return 255;
}

#pure #terminates
i32 probe(slice<u8> packet) {
    if (packet.len < 48) { return 1; }
    usize size = cast<usize>(packet[0]);
    if (size > 33) { return 2; }
    usize at = cast<usize>(packet[1]);
    if (at == 255) { at = 18446744073709551615; }
    match (ws.parse_header(view(packet, 15, 15 + size), at)) {
        Err(code) => {
            if (error(code) != packet[2]) { return 3; }
            return 0;
        }
        Ok(h) => {
            if (packet[2] != 0) { return 4; }
            if (h.fin != (packet[3] != 0) || opcode(h.opcode) != packet[4]) { return 5; }
            match (h.mask_offset) {
                Some(start) => {
                    if (packet[5] == 0 || start != cast<usize>(packet[5])) { return 6; }
                }
                None => { if (packet[5] != 0) { return 7; } }
            }
            if (h.payload_offset != cast<usize>(packet[6])) { return 8; }
            u64 length = h.payload_length;
            usize i = 7;
            while (i < 15) #invariant(i <= 15) #decreases(15 - i) {
                if (length % 256 != cast<u64>(packet[i])) { return 9; }
                length = length / 256;
                i = i + 1;
            }
            return 0;
        }
    }
}
"""


def hosted():
    cases = [*edges(), *random_cases(32)]
    data = b"".join(packet(b, at) for b, at in cases)
    return adapter() + "#terminates i32 main() {\n" + f"u8[{len(data)}] data = {list(data)};" + """
    usize i = 0;
    while (i < data.len) #invariant(i <= data.len) #decreases(data.len - i) {
        if (data.len - i < 48) { return 10; }
        i32 status = probe(view(data, i, i + 48));
        if (status != 0) { return status; }
        i = i + 48;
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
    yield from edges()
    yield from random_cases(5000)
    # Every combination of the two fixed header bytes, with enough bytes
    # left for the longest extended length and a complete masking key.
    tail = bytes.fromhex("01 23 45 67 89 ab cd ef 12 34 56 78")
    for word in range(65536):
        yield word.to_bytes(2, "big") + tail, 0


def freestanding(tmp, src, opt):
    obj, lib = tmp / "probe.o", tmp / f"ws{opt}.so"
    run(CC, "build", src, "--freestanding", "--opt", opt, "-o", obj)
    assert not run("nm", "-u", obj).strip()
    run(CLANG, "-shared", obj, "-o", lib)
    probe = ct.CDLL(str(lib)).c100_run
    probe.argtypes = (ct.POINTER(ct.c_uint64), ct.c_size_t, ct.c_char_p, ct.c_size_t, ct.POINTER(ct.c_int32))
    scratch = (ct.c_uint64 * 4096)()
    out = ct.c_int32()
    count = 0
    for data, at in corpus():
        encoded = packet(data, at)
        trap = probe(scratch, len(scratch), encoded, len(encoded), ct.byref(out))
        assert trap == 0 and out.value == 0, (data, at, oracle(data, at), trap, out.value)
        count += 1
    return count


def main():
    prove(LIB)
    public = [fn for fn in json.loads(run(CC, "index", LIB))["api"] if fn["public"]]
    assert len(public) == 1 and public[0]["id"] == "std.ws.parse_header"
    entry = public[0]
    assert entry["capabilities"] == ["core"] and entry["verification"] == "verified"
    assert entry["effects"] == [] and entry["allocation"] == "none"
    assert entry["errors"] == [f"std.ws.FrameError.{name}" for name in ERRORS]
    with tempfile.TemporaryDirectory(prefix="c100 ws ") as folder:
        tmp = Path(folder)
        tests, core, binary = tmp / "tests.c100", tmp / "core.c100", tmp / "run"
        tests.write_text(hosted())
        core.write_text(adapter() + "#pure #terminates i32 bytes_main(slice<u8> data){return probe(data);}")
        prove(core)
        for src in (EXAMPLE, tests):
            prove(src)
            run(CC, "run", src)
            for opt in ("0", "2"):
                run(CC, "build", src, "--opt", opt, "-o", binary)
                run(binary)
        for opt in ("0", "2"):
            count = freestanding(tmp, core, opt)
    print(f"WebSocket header strict proofs and {count} freestanding samples passed")


if __name__ == "__main__":
    main()
