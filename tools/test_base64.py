"""Strict RFC 4648 vectors, length boundaries and independent Python byte oracles."""
import base64
import binascii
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
LIB = ROOT / "std/base64.c100"
EXAMPLE = ROOT / "examples/base64.c100"
ERRORS = ("LengthOverflow", "InvalidLength", "InvalidByte", "InvalidPadding",
          "NonCanonical", "OutputTooSmall")
ALPHABET = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
RFC = [(b"", b""), (b"f", b"Zg=="), (b"fo", b"Zm8="), (b"foo", b"Zm9v"),
       (b"foob", b"Zm9vYg=="), (b"fooba", b"Zm9vYmE="), (b"foobar", b"Zm9vYmFy")]


def packet(decode, data, capacity=96):
    error = None
    output = b""
    if decode:
        try:
            output = base64.b64decode(data, validate=True)
        except binascii.Error:
            if len(data) % 4:
                error = "InvalidLength"
            elif any(c not in ALPHABET + b"=" for c in data):
                error = "InvalidByte"
            else:
                error = "InvalidPadding"
        else:
            # Python admits nonzero unused bits and some extra padding.
            if len(data) % 4:
                error = "InvalidLength"
            elif base64.b64encode(output) != data:
                error = "InvalidPadding" if data.endswith(b"===") else "NonCanonical"
    else:
        output = base64.b64encode(data)
    size = 0 if error else len(output)
    if not error and size > capacity:
        error = "OutputTooSmall"
    code = ERRORS.index(error) + 1 if error else 0
    expected = b"" if error else output
    assert 0 <= capacity <= 96 and len(expected) <= capacity
    return struct.pack("<BBBHB", decode, capacity, code, size, len(expected)) + expected + data


def edges():
    for raw, text in RFC:
        assert base64.b64encode(raw) == text and base64.b64decode(text, validate=True) == raw
        yield packet(False, raw, len(text))
        yield packet(True, text, len(raw))
    yield packet(False, b"\xfb\xff\x00AB")
    yield packet(True, b"+/8AQUI=")
    yield packet(False, b"1234", 7)
    yield packet(True, b"QUJDRA==", 3)
    for raw in (b"A", b"Zg", b"Zm8", b"AAA==", b"A AA", b"AA\nA", b"AA-A", b"AAA_",
                b"=AAA", b"A===", b"AA=A", b"AA==AAAA", b"Zh==", b"Zm9=",
                b"QUJD\xffAAA", b"QUJD=AAA", b"QUJDAR=="):
        yield packet(True, raw)
    yield packet(True, b"QUJDAR==", 0)


def corpus():
    yield from edges()
    for width in (1, 2):
        for value in range(1 << (width * 8)):
            raw = value.to_bytes(width, "big")
            yield packet(False, raw, 4)
            yield packet(True, base64.b64encode(raw), width)
    # Every byte in every position, both at the beginning and after valid data.
    for prefix in (b"", b"QUJD"):
        for pos in range(4):
            for byte in range(256):
                raw = prefix + b"A"*pos + bytes([byte]) + b"A"*(3-pos)
                yield packet(True, raw)
        for symbol in ALPHABET:
            yield packet(True, prefix + b"Q" + bytes([symbol]) + b"==")
            yield packet(True, prefix + b"Qz" + bytes([symbol]) + b"=")
    rng = random.Random(4648)
    for _ in range(768):
        data = rng.randbytes(rng.randrange(3, 73))
        text = base64.b64encode(data)
        yield packet(False, data)
        yield packet(True, text)
        yield packet(False, data, rng.randrange(len(text)))
        yield packet(True, text, rng.randrange(len(data)))
    yield packet(False, bytes(range(256))*8, 0)
    yield packet(True, b"QUJD"*1024, 0)
    yield packet(True, b"QUJD"*1024 + b"AB==", 0)


ADAPTER = """
import std.base64;
import std.mem;

#pure #terminates
u8 error_id(base64.Base64Error e) {
""" + "".join(f"if (e == base64.Base64Error.{name}) {{ return {i}; }}\n"
             for i, name in enumerate(ERRORS, 1)) + """
    return 255;
}

// Every byte outside the expected prefix must retain its original sentinel.
#pure #terminates
bool contents(slice<u8> buffer, slice<u8> expected) {
    if (buffer.len != 98 || expected.len > 96) { return false; }
    if (buffer[0] != 165) { return false; }
    usize i = expected.len + 1;
    if (!mem.equal(view(buffer, 1, i), expected)) { return false; }
    while (i < buffer.len)
        #invariant(i <= buffer.len)
        #decreases(buffer.len - i)
    {
        if (buffer[i] != 165) { return false; }
        i = i + 1;
    }
    return true;
}

#noalloc #noblock #terminates
bool check_case(slice<u8> packet) {
    if (packet.len < 6) { return false; }
    bool decode = packet[0] == 1;
    usize capacity = cast<usize>(packet[1]);
    if (capacity > 96) { return false; }
    u8 error = packet[2];
    usize size = cast<usize>(packet[3]) + cast<usize>(packet[4]) * 256;
    usize split = 6 + cast<usize>(packet[5]);
    if (split < 6 || split > packet.len) { return false; }
    auto expected = view(packet, 6, split);
    auto data = view(packet, split, packet.len);
    u8[98] buffer = """ + str([165]*98) + """;
    if (decode) {
        match (base64.decoded_length(data)) {
            Ok(n) => {
                if (n != size || (n <= capacity && error != 0)) { return false; }
            }
            Err(e) => {
                if (error_id(e) != error || e == base64.Base64Error.OutputTooSmall) { return false; }
            }
        }
        match (base64.decode(data, view_mut(buffer, 1, capacity + 1))) {
            Ok(n) => { if (error != 0 || n != size) { return false; } }
            Err(e) => { if (error_id(e) != error) { return false; } }
        }
    } else {
        match (base64.encoded_length(data.len)) {
            Ok(n) => { if (n != size) { return false; } }
            Err(e) => { return false; }
        }
        match (base64.encode(data, view_mut(buffer, 1, capacity + 1))) {
            Ok(n) => { if (error != 0 || n != size) { return false; } }
            Err(e) => { if (error_id(e) != error) { return false; } }
        }
    }
    return contents(view(buffer, 0, buffer.len), expected);
}
"""

PROBE = """
#noalloc #noblock #terminates
i32 bytes_main(slice<u8> packet) {
    if (check_case(packet)) { return 0; }
    return 1;
}
"""


def lengths():
    limit = 2**64 - 1
    last = (limit // 4) * 3
    code = ["module sizes;", "import std.base64;", "#terminates i32 main() {"]
    for length in [*range(9), 2**32, 2**63, *range(last-4, last+5), limit-1, limit]:
        size = (length+2) // 3 * 4
        code.append(f"match (base64.encoded_length({length})) {{")
        if size <= limit:
            code.append(f"Ok(n) => {{ if (n != {size}) {{ return 1; }} }} Err(e) => {{ return 2; }}")
        else:
            code.append("Ok(n) => { return 3; } Err(e) => {"
                        "if (e != base64.Base64Error.LengthOverflow) { return 4; } }")
        code.append("}")
    return "\n".join([*code, "return 0; }"])


def hosted():
    # Bound the verifier's inlined call graph for each independently checked program.
    cases = list(edges())
    for start in range(0, len(cases), 12):
        code = ["module hosted;", ADAPTER, "#noalloc #noblock #terminates i32 main() {"]
        for i, data in enumerate(cases[start:start+12], start+1):
            code += [f"{{ u8[{len(data)}] x = {list(data)};",
                     f"if (!check_case(view(x, 0, {len(data)}))) {{ return {i}; }} }}"]
        yield "\n".join([*code, "return 0; }"])


def run(*args):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, (args, p.returncode, p.stderr[:600], p.stdout[:900])
    return p.stdout


def prove(source):
    report = json.loads(run(CC, "prove", source, "--strict", "--json"))
    assert report["ok"] and report["strict"] and report["unknown"] == report["refuted"] == 0
    assert report["termination"]["proved"] == report["termination"]["functions"] >= 11
    assert {"index bounds", "overflow", "decreases"} <= {x["kind"] for x in report["obligations"]}


def freestanding(tmp, source, level):
    obj, lib = tmp / "probe.o", tmp / f"probe{level}.so"
    run(CC, "build", source, "--freestanding", "--opt", level, "-o", obj)
    assert not run("nm", "-u", obj).strip()
    run(CLANG, "-shared", obj, "-o", lib)
    probe = ct.CDLL(str(lib)).c100_run
    probe.argtypes = (ct.POINTER(ct.c_uint64), ct.c_size_t, ct.c_char_p, ct.c_size_t, ct.POINTER(ct.c_int32))
    scratch = (ct.c_uint64 * 16384)()
    out = ct.c_int32()
    for count, data in enumerate(corpus(), 1):
        trap = probe(scratch, len(scratch), data, len(data), ct.byref(out))
        assert trap == out.value == 0, (count, data[:100], trap, out.value)
    return count


def main():
    prove(LIB)
    api = {a["id"]: a for a in json.loads(run(CC, "index", LIB))["api"] if a["public"]}
    assert set(api) == {"std.base64." + s for s in ("encode", "decode", "encoded_length", "decoded_length")}
    refs = json.loads(run(CC, "index", EXAMPLE))["symbols"]
    assert set(api) <= {s.get("id") for s in refs if not s["declaration"]}
    for name, item in api.items():
        assert item["verification"] == "verified" and item["allocation"] == "none"
        assert item["capabilities"] == ["core"]
        assert item["errorType"] == "std.base64.Base64Error" and item["successType"] == "usize"
        assert item["errors"] == ["std.base64.Base64Error." + e for e in ERRORS]
        if name.endswith("_length"):
            assert not item["effects"]
        else:
            assert item["modes"] == ["shared", "exclusive"] and item["effects"] == ["external"]
    with tempfile.TemporaryDirectory(prefix="c100 base64 ") as folder:
        tmp = Path(folder)
        generated, binary = tmp / "checks.c100", tmp / "run"
        for program in (None, lengths(), *hosted()):
            src = EXAMPLE
            if program is not None:
                generated.write_text(program)
                src = generated
            prove(src)
            run(CC, "run", src)
            for level in ("0", "2"):
                run(CC, "build", src, "--opt", level, "-o", binary)
                run(binary)
        probe = tmp / "probe.c100"
        probe.write_text("module probe;\n" + ADAPTER + PROBE)
        prove(probe)
        for level in ("0", "2"):
            count = freestanding(tmp, probe, level)
    print(f"Base64 RFC vectors, strict proofs, guarded buffers and {count} freestanding samples passed")


if __name__ == "__main__":
    main()
