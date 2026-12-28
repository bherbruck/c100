"""Verify JSON iteration, raw spans and UTF-8 decoding against Python."""
import ctypes as ct
import json
from pathlib import Path
import random
import struct
import tempfile

from test_json import CC, CLANG, ERRORS, LIB, ROOT, prove, run

EXAMPLE = ROOT / "examples/json_members.c100"
ERROR_NAMES = (*ERRORS, "UnexpectedToken", "UnexpectedEnd", "DepthLimit", "OutputTooSmall")
KINDS = ("End", "ObjectStart", "ArrayStart", "String", "Number", "True", "False", "Null")


def error_id(name):
    return ERROR_NAMES.index(name) + 1 if name else 0


def kind(value):
    if value is True:
        return "True"
    if value is False:
        return "False"
    return {dict: "ObjectStart", list: "ArrayStart", str: "String",
            float: "Number", int: "Number", type(None): "Null"}[type(value)]


def entry(obj, data, offset, error=None, key=(0, 0), item="End", span=(0, 0), boundary=0):
    return struct.pack("<BBB6H", obj, error_id(error), KINDS.index(item),
                       offset, *key, *span, boundary) + data


def container(obj, values, ascii_only):
    # Compute offsets while assembling independent JSON spellings, before
    # invoking C100. Preserve repeated keys and whitespace around delimiters.
    data = bytearray(b"prefix\n\t")
    offset = 6
    data += b"{" if obj else b"["
    entries = []
    keys = ["k", "a\0b", "a", "a", 'quote"', "😀", "", "e\u0301"]
    for n, value in enumerate(values):
        if n:
            data += b","
        data += b" \r\n "
        key = (0, 0)
        if obj:
            first = len(data)
            data += json.dumps(keys[n % len(keys)], ensure_ascii=ascii_only).encode()
            key = first, len(data)
            data += b"\t : "
        start = len(data)
        data += json.dumps(value, ensure_ascii=ascii_only, indent=1).encode()
        end = len(data)
        data += b"\t "
        entries.append((offset, key, kind(value), (start, end), len(data)))
        offset = len(data)
    close = len(data)
    data += b"}" if obj else b"]"
    json.loads(data[6:].decode())
    data += b" more input"
    for cursor, key, name, span, boundary in entries:
        yield entry(obj, data, cursor, key=key, item=name, span=span, boundary=boundary)
    yield entry(obj, data, offset, key=(close, close) if obj else (0, 0),
                span=(close, close), boundary=close+1)


def iteration_edges():
    for obj in (True, False):
        yield from container(obj, [], True)
        yield from container(obj, [{"b": [1, None]}, True, "😀", 0.5], False)
        yield entry(obj, b"", 0, "UnexpectedEnd")
        yield entry(obj, b"", 65535, "InvalidOffset")
        yield entry(obj, b"null", 0, "UnexpectedToken")
    for obj, raw, offset, reason in [
        (True, b'{"a":0,}', 6, "UnexpectedToken"),
        (False, b'[1,]', 2, "UnexpectedToken"),
        (True, b'{"k": [1,]}', 0, "UnexpectedToken"),
        (True, b'{"k" 0}', 0, "UnexpectedToken"),
        (True, b'{"k"', 0, "UnexpectedEnd"),
        (True, b'{"k":', 0, "UnexpectedEnd"),
        (True, b'{"k":2', 0, "UnexpectedEnd"),
        (True, b'{"k":2 "a":0}', 0, "UnexpectedToken"),
        (True, b'{"\\x":0}', 0, "InvalidEscape"),
        (True, b'{"\\ud800":0}', 0, "InvalidSurrogate"),
        (True, b'{"k":01}', 0, "InvalidNumber"),
        (True, b'{2:3}', 0, "UnexpectedToken"),
        (False, b'[true false]', 0, "UnexpectedToken"),
        (False, b'[{]', 0, "UnexpectedToken"),
        (False, b'[{}', 0, "UnexpectedEnd"),
        (False, b'[,]', 0, "UnexpectedToken"),
        (False, b'[1,', 2, "UnexpectedEnd"),
        (False, b'[1}', 0, "UnexpectedToken"),
        (False, b'["\xff"]', 0, "InvalidUtf8"),
    ]:
        yield entry(obj, raw, offset, reason)


def iterations():
    yield from iteration_edges()
    rng = random.Random(291)
    atoms = [0, -1.25e+28, False, True, None, "", "\0é😀", [1, 2, "a"], {"x": None}]
    for obj in (True, False):
        for ascii_only in (True, False):
            yield from container(obj, atoms, ascii_only)
            for _ in range(100):
                values = rng.choices(atoms, k=rng.randrange(1, 10))
                values.append({"a": rng.choices(atoms, k=5)})
                yield from container(obj, values, ascii_only)
        prefix, suffix = (b'{"x":', b'}') if obj else (b'[', b']')
        for depth in (63, 64):
            value = b"["*depth + b"0" + b"]"*depth
            data = prefix + value + suffix
            yield entry(obj, data, 0, "DepthLimit" if depth == 64 else None,
                        (1, 4) if obj else (0, 0), "ArrayStart",
                        (len(prefix), len(data)-1), len(data)-1)


def decoded(raw, capacity=16, error=None, prefix=b"xx\t", offset=2):
    # Compare the entire guarded output, including any unwritten tail.
    expected = bytearray([165]*18)
    length = 0
    if error is None:
        text = json.loads(raw.decode("utf-8")).encode("utf-8")
        length = len(text)
        if length > capacity:
            error = "OutputTooSmall"
        else:
            expected[1:1+length] = text
    return struct.pack("<HBBH", offset, capacity, error_id(error), length) + expected + prefix + raw


def string_edges():
    for raw in (b'""', b'"\\u0000"', b'"\\b\\f\\n\\r\\t\\/\\\\\\""',
                b'"\\uD83d\\uDE03"', b'"\\ud800\\udc00"', b'"\\udBfF\\udFFF"',
                '"e\u0301é"'.encode(), '"¢€😀"'.encode()):
        size = len(json.loads(raw.decode()).encode("utf-8"))
        yield decoded(raw, size)
        if size:
            yield decoded(raw, size-1)
    for raw, reason in [
        (b"", "UnexpectedEnd"), (b"false", "UnexpectedToken"),
        (b'"abc', "UnterminatedString"), (b'"a\x00"', "UnescapedControl"),
        (b'"a\\x"', "InvalidEscape"), (b'"a\\u123X"', "InvalidEscape"),
        (b'"a\\ud800\\u12y9"', "InvalidEscape"),
        (b'"a\\ud800"', "InvalidSurrogate"), (b'"\\udfff"', "InvalidSurrogate"),
        (b'"a\\ud800\\u0000"', "InvalidSurrogate"), (b'"a\xed\xa0\x80"', "InvalidUtf8"),
        (b'"a\xe2\x82"', "InvalidUtf8"), (b'"a\xc0\x80"', "InvalidUtf8"),
    ]:
        # Malformed strings must leave output untouched, even after valid bytes.
        yield decoded(raw, error=reason)
    yield decoded(b'"a\\x"', 0, "InvalidEscape")
    yield decoded(b'""', error="InvalidOffset", offset=65535)


def strings():
    yield from string_edges()
    for unit in range(65536):
        raw = f'"\\u{unit:04X}"'.encode()
        try:
            yield decoded(raw)
        except UnicodeEncodeError:
            yield decoded(raw, error="InvalidSurrogate")
    for n in range(1024):
        yield decoded(f'"\\u{0xD800+n:04x}\\u{0xDFFF-n:04X}"'.encode(), 4)
    rng = random.Random(96)
    for _ in range(768):
        text = "".join(rng.choices("a😀e\u0301\0é\n\\€", k=rng.randrange(12)))
        yield decoded(json.dumps(text, ensure_ascii=rng.choice([False, True])).encode(),
                      capacity=rng.randrange(17))
    yield decoded(b'"' + b'a'*4096 + b'"')


BASE = """
import std.json;
import std.mem;

#pure #terminates
usize word(u8 lo, u8 hi) {
    usize upper = cast<usize>(hi) * 256;
    return upper + cast<usize>(lo);
}

#pure #terminates
usize position(u8 lo, u8 hi) {
    if (lo == 255 && hi == 255) { return 18446744073709551615; }
    return word(lo, hi);
}

#pure #terminates
u8 error_id(json.JsonError e) {
""" + "".join(f"if (e == json.JsonError.{name}) {{ return {error_id(name)}; }}\n"
             for name in ERROR_NAMES) + "return 255; }\n"

ITERATE = BASE + """
#pure #terminates
u8 tag(json.Kind k) {
""" + "".join(f"if (k == json.Kind.{name}) {{ return {i}; }}\n"
             for i, name in enumerate(KINDS)) + """
    return 255;
}

#pure #terminates
bool check_case(slice<u8> packet) {
    if (packet.len < 15) { return false; }
    u8 error = packet[1];
    u8 kind = packet[2];
    usize offset = position(packet[3], packet[4]);
    usize a = word(packet[5], packet[6]);
    usize b = word(packet[7], packet[8]);
    usize start = word(packet[9], packet[10]);
    usize end = word(packet[11], packet[12]);
    usize boundary = word(packet[13], packet[14]);
    auto data = view(packet, 15, packet.len);
    if (packet[0] == 1) {
        match (json.member(data, offset)) {
            Err(e) => { return error_id(e) == error; }
            Ok(m) => {
                return error == 0 && m.key_start == a && m.key_end == b && m.start == start
                    && m.end == end && tag(m.kind) == kind && m.next == boundary && m.done == (kind == 0);
            }
        }
    }
    match (json.element(data, offset)) {
        Err(e) => { return error_id(e) == error; }
        Ok(v) => {
            return error == 0 && v.start == start && v.end == end && tag(v.kind) == kind
                && v.next == boundary && v.done == (kind == 0);
        }
    }
}
"""

DECODE = BASE + """
#noalloc #terminates
bool check_case(slice<u8> packet) {
    if (packet.len < 24 || packet[2] > 16) { return false; }
    usize offset = position(packet[0], packet[1]);
    usize capacity = cast<usize>(packet[2]);
    if (capacity > 16) { return false; }
    u8 error = packet[3];
    usize length = word(packet[4], packet[5]);
    auto data = view(packet, 24, packet.len);
    auto expected = view(packet, 6, 24);
    u8[18] guard = [165,165,165,165,165,165,165,165,165,165,165,165,165,165,165,165,165,165];
    match (json.decoded_length(data, offset)) {
        Ok(size) => {
            if (size != length) { return false; }
            if (size <= capacity && error != 0) { return false; }
        }
        Err(e) => { if (error_id(e) != error || e == json.JsonError.OutputTooSmall) { return false; } }
    }
    match (json.decode_string(data, offset, view_mut(guard, 1, 1 + capacity))) {
        Ok(written) => { if (error != 0 || written != length) { return false; } }
        Err(e) => { if (error_id(e) != error) { return false; } }
    }
    return mem.equal(view(guard, 0, guard.len), expected);
}
"""

PROBE = """
#noalloc #terminates
i32 bytes_main(slice<u8> packet) {
    if (check_case(packet)) { return 0; }
    return 1;
}
"""


def hosted_iteration():
    raw = b"".join(struct.pack("<H", len(row)) + row for row in iteration_edges())
    return """
#noalloc #terminates
bool check_all(slice<u8> data) {
    usize i = 0;
    while (i < data.len)
        #invariant(i <= data.len)
        #decreases(data.len - i)
    {
        if (data.len - i < 2) { return false; }
        usize n = word(data[i], data[i+1]);
        usize start = i + 2;
        if (n > data.len - start) { return false; }
        usize end = start + n;
        if (!check_case(view(data, start, end))) { return false; }
        i = end;
    }
    return true;
}
#noalloc #terminates i32 main() {
""" + f"u8[{len(raw)}] data = {list(raw)};" + """
    if (check_all(view(data, 0, data.len))) { return 0; }
    return 1;
}
"""


def hosted_decode():
    # Calls that may write invalidate loop facts. Keep the generated straight-line
    # checks within the verifier's bounded traversal of the call graph.
    rows = list(string_edges())
    for start in range(0, len(rows), 5):
        parts = ["#noalloc #terminates i32 main() {"]
        for n, packet in enumerate(rows[start:start+5], start+1):
            parts += [f"{{ u8[{len(packet)}] x = {list(packet)};",
                      f"if (!check_case(view(x, 0, {len(packet)}))) {{return {n};}} }}"]
        yield "\n".join(parts + ["return 0; }"])


def freestanding(tmp, src, corpus):
    for level in ("0", "2"):
        obj, lib = tmp / "probe.o", tmp / f"{src.stem}{level}.so"
        run(CC, "build", src, "--opt", level, "--freestanding", "-o", obj)
        assert not run("nm", "-u", obj).strip()
        run(CLANG, "-shared", obj, "-o", lib)
        probe = ct.CDLL(str(lib)).c100_run
        probe.argtypes = (ct.POINTER(ct.c_uint64), ct.c_size_t, ct.c_char_p, ct.c_size_t, ct.POINTER(ct.c_int32))
        scratch = (ct.c_uint64 * 24576)()
        result = ct.c_int32()
        for n, packet in enumerate(corpus(), 1):
            trap = probe(scratch, len(scratch), packet, len(packet), ct.byref(result))
            assert trap == result.value == 0, (level, n, packet[:300], trap, result.value)
    return n


def main():
    prove(LIB)
    api = {a["id"]: a for a in json.loads(run(CC, "index", LIB))["api"] if a["public"]}
    for name in ("member", "element", "decode_string", "decoded_length"):
        item = api["std.json." + name]
        assert item["allocation"] == "none" and item["verification"] == "verified"
        assert item["errorType"] == "std.json.JsonError"
        assert item["capabilities"] == ["core"]
        if name == "decode_string":
            assert item["modes"] == ["shared", "value", "exclusive"] and item["effects"] == ["external"]
        else:
            assert item["modes"] == ["shared", "value"] and not item["effects"]
    with tempfile.TemporaryDirectory(prefix="json members ") as path:
        tmp = Path(path)
        sources = [EXAMPLE]
        for name, body, checks, corpus in (("iterate", ITERATE, [hosted_iteration()], iterations),
                                            ("decode", DECODE, hosted_decode(), strings)):
            probe = tmp / (name + "_core.c100")
            probe.write_text("module probe;\n" + body + PROBE)
            prove(probe)
            count = freestanding(tmp, probe, corpus)
            print(f"JSON {name} passed {count} freestanding samples per optimization level")
            for n, code in enumerate(checks):
                unit = tmp / f"{name}{n}.c100"
                unit.write_text("module hosted;\n" + body + code)
                sources.append(unit)
        binary = tmp / "run"
        for source in sources:
            prove(source)
            run(CC, "run", source)
            for level in ("0", "2"):
                run(CC, "build", source, "--opt", level, "-o", binary)
                run(binary)
    print("JSON iteration, decoding, typed errors, guard bytes and strict proofs passed")


if __name__ == "__main__":
    main()
