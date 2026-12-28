"""HTTP/1.1 chunk framing, strict proofs and differential wire tests."""
import ctypes as ct
import json
from pathlib import Path
import random
import re
import struct
import tempfile

from test_http import CC, CLANG, HEADER, LIB, ROOT, TOKEN, oracle, prove, run

EXAMPLE = ROOT / "examples/chunked.c100"
HEAD, FRAME, BODY, COPY = range(4)
ERRORS = ("InvalidOffset", "NeedMore", "Truncated", "InvalidLineEnd", "InvalidHeaderName",
          "InvalidHeaderValue", "ObsoleteFold", "HeaderLimit", "InvalidTransferEncoding",
          "ConflictingLength", "ChunkLineTooLong", "InvalidChunkSize", "InvalidChunkExtension",
          "TooManyChunks", "BodyTooLarge", "UnsupportedTrailer", "OutputTooSmall")
MAX = (1 << 64) - 1
FIELD = b"Transfer-Encoding: chunked\r\n"
END = b"0\r\n\r\n"
WIKI = b"4;part=1\r\nWiki\r\n5\r\npedia\r\n" + END
QUOTED = rb'"(?:[\t !#-\[\]-~\x80-\xff]|\\[\t\x20-\x7e\x80-\xff])*"'
EXT = re.compile(rb"[ \t]*;[ \t]*" + TOKEN.pattern +
                 rb"(?:[ \t]*=[ \t]*(?:" + TOKEN.pattern + b"|" + QUOTED + rb"))?")


def headers(data, offset, final):
    capped = len(data) - offset >= 16384
    data = data[:offset + 16384]
    fields = 0
    seen = False
    while True:
        field = oracle(HEADER, data, offset, final and not capped)
        if isinstance(field, str):
            return "HeaderLimit" if field == "NeedMore" and capped else field
        a, b, c, d, offset, done = field
        if done:
            return (fields, 0, offset) if seen else "InvalidTransferEncoding"
        name = data[a:b].lower()
        if name == b"content-length":
            return "ConflictingLength"
        if name == b"transfer-encoding":
            if seen or data[c:d].lower() != b"chunked":
                return "InvalidTransferEncoding"
            seen = True
        fields += 1


def frame(data, offset, final, budget, count):
    incomplete = "Truncated" if final else "NeedMore"
    delim = re.search(rb"[\r\n]", data[offset:])
    if (delim.start() if delim else len(data)-offset) > 1024:
        return "ChunkLineTooLong"
    if not delim:
        return incomplete
    cr = offset + delim.start()
    if data[cr:] == b"\r":
        return incomplete
    if not data.startswith(b"\r\n", cr):
        return "InvalidLineEnd"
    line = data[offset:cr]
    digits = re.match(rb"[A-Fa-f0-9]+", line)
    if not digits:
        return "InvalidChunkSize"
    size = int(digits.group(), 16)
    if size > MAX:
        return "BodyTooLarge"
    i = digits.end()
    if i < len(line) and line[i] not in b"; \t":
        return "InvalidChunkSize"
    while i < len(line):
        ext = EXT.match(line, i)
        if not ext:
            return "InvalidChunkExtension"
        i = ext.end()
    if size > budget:
        return "BodyTooLarge"
    if size and not count:
        return "TooManyChunks"
    start, end = cr + 2, cr + 2 + size
    if end + 2 > MAX:
        return "BodyTooLarge"
    if end >= len(data) or data[end:] == b"\r":
        return incomplete
    if not data.startswith(b"\r\n", end):
        if not size and data[end] not in b"\r\n":
            return "UnsupportedTrailer"
        return "InvalidLineEnd"
    return start, end, end + 2


def expected(op, data, offset, final, budget, count, capacity):
    if offset > len(data):
        return "InvalidOffset"
    if op == HEAD:
        return headers(data, offset, final)
    if op == FRAME:
        return frame(data, offset, final, budget, count)
    result = bytearray()
    chunks = 0
    while True:
        part = frame(data, offset, final, budget - len(result), count - chunks)
        if isinstance(part, str):
            return part
        a, b, offset = part
        if a == b:
            if op == COPY and len(result) > capacity:
                return "OutputTooSmall"
            return len(result), chunks, offset, result
        result += data[a:b]
        chunks += 1


def packet(op, data, offset=0, final=True, budget=MAX, count=MAX, capacity=32):
    result = expected(op, data, offset, final, budget, count, capacity)
    guard = bytearray([165] * 34) if op == COPY else b""
    if isinstance(result, str):
        a = b = end = 0
        error = ERRORS.index(result) + 1
    else:
        a, b, end = result[:3]
        error = 0
        if op == COPY:
            guard[1:1+a] = result[3]
    # The 16-bit fields are limited to this test protocol. 65535 represents
    # a full-width usize maximum for the initial offset and both budgets.
    words = [65535 if n == MAX else n for n in (offset, budget, count, a, b, end)]
    return struct.pack("<BBBB6H", op, final, error, capacity, *words) + guard + data


def head_cases():
    for fields in (
        FIELD, b"X: y\r\ntRansFer-EncOding:\tCHUNKED \t\r\nZ:\xff\r\n",
        b"", b"Content-Length: 3\r\n" + FIELD, FIELD + b"content-length:\t0\r\n",
        FIELD + FIELD, b"Transfer-Encoding: gzip, chunked\r\n",
        b"Transfer-Encoding: chunked, chunked\r\n", b"Transfer-Encoding:\r\n",
        b"Transfer-Encoding: chunked;x\r\n", b"Transfer-Encoding: xchunked\r\n",
        b"Transfer-Encoding : chunked\r\n", b"Transfer-Encoding:\vchunked\r\n",
        b" Transfer-Encoding: chunked\r\n", b"Transfer-Encoding:\r\n chunked\r\n",
        FIELD + b"X: bad\0\r\n", FIELD + b" Fold\r\n", FIELD + b"Bad\n",
    ):
        yield packet(HEAD, b"!!" + fields + b"\r\n" + WIKI, 2)
    yield packet(HEAD, FIELD, final=False)
    yield packet(HEAD, FIELD, final=True)
    yield packet(HEAD, FIELD, offset=MAX)


def body_cases(op):
    yield packet(op, WIKI + b"GET /next HTTP/1.1\r\n", budget=9, count=2)
    yield packet(op, WIKI, budget=8)
    yield packet(op, WIKI, count=1)
    yield packet(op, END, count=0, budget=0, capacity=0)
    yield packet(op, b"1\r\n", count=0, final=False)
    yield packet(op, b"ff\r\n", budget=254, final=False)
    yield packet(op, END, offset=MAX)
    yield packet(op, b"!000A\r\n\x00\r\n0\r\n\r\n\xff!\r\n000;last\r\n\r\nextra", 1)
    for raw in (
        b"", b"\r\n", b"0\r", b"0\r\n", b"0\r\n\r", b"0\n\n", b"0\rX", b"0\r\n\n",
        b"0\r\nX-Trailer: x\r\n\r\n", b"0\r\nContent-Length: 1\r\n\r\nx",
        b"1\r\n", b"1\r\nx", b"1\r\nx\r", b"1\r\nx\rY", b"1\r\nx\n", b"2\r\nx\r\n",
        b"1\r\nx\r\n0\r\n\rX", b"1\r\nx\r\n1\r\nz\r\n0\r\nX",
        b"1\r\nx\r\n0x0\r\n\r\n", b"1\r\nx\r\n1\r\nz\n0\r\n\r\n",
        b"ffffffffffffffff\r\n", b"10000000000000000\r\n", b"8000000000000000\r\n",
    ):
        yield packet(op, raw, final=True)
        yield packet(op, raw, final=False)
    for line in (b"0", b"000", b"0;flag", b'0;foo = "";bar', b'0 \t; a\t= \t"\\\t\xff\\\";\\\\";x=1',
                 b"+0", b"-0", b" 0", b"0x0", b"0 ", b"0\t", b"0 ; ", b"0;", b"0;=", b"0;;a",
                 b"0;a=", b"0;foo=", b"0;a=b ", b"0;a = ;b", b"0;a=b,c", b"0;\xff",
                 b'0;a="unterminated', b'0;a="bad\\', b'0;a="a"b', b'0;a="\x7f"', b'0;a="\\\x00"'):
        yield packet(op, line + b"\r\n\r\n")


def copy_cases():
    yield packet(COPY, WIKI, capacity=9)
    yield packet(COPY, WIKI, capacity=8)
    yield packet(COPY, WIKI[:-1], final=False, capacity=1)
    yield packet(COPY, WIKI[:-1])
    yield packet(COPY, b"1\r\na\r\n0\r\nX: x\r\n\r\n", capacity=0)
    yield packet(COPY, b"1\r\nx\r\n2\r\nyy\r\n" + END, budget=2)
    yield packet(COPY, b"!2\r\n\0\xff\r\n" + END + b"after", 1, capacity=3)
    yield packet(COPY, END, count=0, budget=0, capacity=0)


def corpus():
    yield from head_cases()
    for op in (FRAME, BODY, COPY):
        yield from body_cases(op)
    yield from copy_cases()
    # Every cut including between CR and LF, with both EOF modes.
    wire = b'3;x="a\\"b"\r\n\r\0\xff\r\n1\r\n!\r\n0;end\r\n\r\n'
    for op in (HEAD, FRAME, BODY, COPY):
        raw = FIELD + b"\r\n" if op == HEAD else wire
        for i in range(len(raw)+1):
            for final in (False, True):
                yield packet(op, raw[:i], final=final)
    # Exact and adjacent bounds, including leading zeroes and long extensions.
    for width in (1023, 1024, 1025):
        yield packet(BODY, b"0"*width + b"\r\n\r\n")
        yield packet(BODY, b"0;" + b"a"*(width-2) + b"\r\n\r\n")
        yield packet(BODY, b"0"*width, final=False)
    for size in (16383, 16384, 16385):
        raw = b"!" + FIELD + b"X:" + b"v"*(size-len(FIELD)-6) + b"\r\n\r\n"
        yield packet(HEAD, raw + END, offset=1)
        yield packet(HEAD, raw[:-1], offset=1, final=False)
    for n in (1023, 1024, 1025):
        yield packet(BODY, b"1\r\nx\r\n"*n + END, count=1024)
    for n in range(256):
        byte = bytes([n])
        yield packet(BODY, byte + b"\r\n\r\n")
        yield packet(BODY, b"0;" + byte + b"\r\n\r\n")
        yield packet(BODY, b'0;x="' + byte + b'"\r\n\r\n')
        yield packet(BODY, b'0;x="\\' + byte + b'"\r\n\r\n')
        yield packet(COPY, b"1\r\n" + byte + b"\r\n" + END, capacity=1)
        yield packet(COPY, b"1\r\nX" + byte + b"\n" + END)
    rng = random.Random(9112)
    for n in range(500):
        prefix = rng.randbytes(rng.randrange(4))
        parts = []
        for _ in range(rng.randrange(1, 6)):
            payload = rng.randbytes(rng.randrange(1, 18))
            size = format(len(payload), rng.choice(("x", "X", "02x"))).encode()
            ext = rng.choice([b"", b";a", b";a=1", b' ; a = "\\\\";q', b";a=b\t;C"])
            parts.append(size + ext + b"\r\n" + payload + b"\r\n")
        wire = b"".join(parts) + END
        at = rng.randrange(len(wire))
        mutated = wire[:at] + rng.randbytes(1) + wire[at+1:]
        for op in (FRAME, BODY, COPY):
            yield packet(op, prefix + wire + b"\xff", len(prefix))
            yield packet(op, prefix + mutated, len(prefix), bool(n % 2))
            yield packet(op, prefix + wire[:at], len(prefix), bool(n % 3),
                         rng.randrange(50), rng.randrange(6), rng.randrange(33))


ADAPTER = """
import std.http;
import std.mem;

#pure #terminates
usize word(u8 lo, u8 hi) {
    usize upper = cast<usize>(hi) * 256;
    return upper + cast<usize>(lo);
}

#pure #terminates
usize limit(u8 lo, u8 hi) {
    if (lo == 255 && hi == 255) { return 18446744073709551615; }
    return word(lo, hi);
}

#pure #terminates
u8 error_id(http.HttpError e) {
""" + "".join(f"if (e == http.HttpError.{name}) {{ return {i}; }}\n"
             for i, name in enumerate(ERRORS, 1)) + """
    return 255;
}

#pure #terminates
bool read_case(slice<u8> data) {
    if (data.len < 16) { return false; }
    u8 op = data[0];
    bool final = data[1] != 0;
    u8 failure = data[2];
    usize offset = limit(data[4], data[5]);
    http.ChunkLimits limits = http.ChunkLimits{
        max_bytes: limit(data[6], data[7]), max_chunks: limit(data[8], data[9])};
    usize a = word(data[10], data[11]);
    usize b = word(data[12], data[13]);
    usize end = word(data[14], data[15]);
    auto bytes = view(data, 16, data.len);
    if (op == 0) {
        match (http.read_chunked_headers(bytes, offset, final)) {
            Err(e) => { return failure == error_id(e); }
            Ok(v) => { return failure == 0 && a == v.count && end == v.next; }
        }
    }
    if (op == 1) {
        match (http.read_chunk(bytes, offset, final, limits)) {
            Err(e) => { return failure == error_id(e); }
            Ok(v) => {
                return failure == 0 && a == v.start && b == v.end && end == v.next && v.done == (a == b);
            }
        }
    }
    match (http.read_chunked(bytes, offset, final, limits)) {
        Err(e) => { return failure == error_id(e); }
        Ok(v) => { return failure == 0 && a == v.size && b == v.count && end == v.next; }
    }
}

#noalloc #noblock #terminates
bool copy_case(slice<u8> data) {
    if (data.len < 50) { return false; }
    bool final = data[1] != 0;
    u8 failure = data[2];
    usize capacity = cast<usize>(data[3]);
    if (capacity > 32) { return false; }
    usize offset = limit(data[4], data[5]);
    http.ChunkLimits limits = http.ChunkLimits{
        max_bytes: limit(data[6], data[7]), max_chunks: limit(data[8], data[9])};
    usize a = word(data[10], data[11]);
    usize b = word(data[12], data[13]);
    usize end = word(data[14], data[15]);
    auto expected = view(data, 16, 50);
    auto bytes = view(data, 50, data.len);
    u8[34] guard = """ + str([165]*34) + """;
    match (http.decode_chunked(bytes, offset, final, limits, view_mut(guard, 1, 1 + capacity))) {
        Err(e) => { if (failure != error_id(e)) { return false; } }
        Ok(v) => {
            if (failure != 0 || a != v.size || b != v.count || end != v.next) { return false; }
        }
    }
    return mem.equal(view(guard, 0, guard.len), expected);
}
"""

ENTRY = """
#noalloc #noblock #terminates
i32 bytes_main(slice<u8> data) {
    if (data.len < 1) { return 1; }
    if (data[0] == 3) {
        if (copy_case(data)) { return 0; }
        return 1;
    }
    if (read_case(data)) { return 0; }
    return 1;
}
"""


# No cancellation hook is necessary for the synchronous decoder. Drop the
# first partial input and use the very same output buffer on a new message.
ABANDON = """
module abandon;
import std.http;

#noalloc #noblock #terminates
i32 main() {
    http.ChunkLimits limits = http.ChunkLimits{max_bytes: 5, max_chunks: 2};
    u8[3] out = [33, 34, 35];
    u8[11] partial = [50, 13, 10, 97, 98, 13, 10, 51, 13, 10, 99];
    match (http.decode_chunked(view(partial, 0, 11), 0, false, limits, view_mut(out, 0, 3))) {
        Ok(early) => { return 1; }
        Err(e) => { if (e != http.HttpError.NeedMore) { return 2; } }
    }
    if (out[0] != 33 || out[1] != 34 || out[2] != 35) { return 3; }
    u8[11] fresh = [49, 13, 10, 120, 13, 10, 48, 13, 10, 13, 10];
    match (http.decode_chunked(view(fresh, 0, 11), 0, true, limits, view_mut(out, 0, 3))) {
        Err(e) => { return 4; }
        Ok(body) => { if (body.count != 1 || body.size != 1 || body.next != 11) { return 5; } }
    }
    if (out[0] != 120 || out[1] != 34 || out[2] != 35) { return 6; }
    return 0;
}
"""


def hosted(tmp):
    yield EXAMPLE
    abandon = tmp / "abandon.c100"
    abandon.write_text(ABANDON)
    yield abandon
    cases = [*head_cases(), *body_cases(FRAME), *body_cases(BODY)]
    data = b"".join(struct.pack("<H", len(row)) + row for row in cases)
    readers = tmp / "readers.c100"
    readers.write_text("module readers;\n" + ADAPTER + """
#pure #terminates
bool check_all(slice<u8> data) {
    usize i = 0;
    while (i < data.len)
        #invariant(i <= data.len)
        #decreases(data.len - i)
    {
        if (data.len - i < 2) { return false; }
        usize n = word(data[i], data[i + 1]);
        usize start = i + 2;
        if (n > data.len - start) { return false; }
        usize end = start + n;
        if (!read_case(view(data, start, end))) { return false; }
        i = end;
    }
    return true;
}
#pure #terminates i32 main() {
""" + f"u8[{len(data)}] data = {list(data)};" + """
    if (check_all(view(data, 0, data.len))) { return 0; }
    return 1;
}
""")
    yield readers
    # Keep the verifier's call graph bounded when checking output writes.
    copies = list(copy_cases())
    for start in range(0, len(copies), 4):
        parts = ["module copy;", ADAPTER, "#noalloc #terminates i32 main() {"]
        for n, row in enumerate(copies[start:start+4], start+1):
            parts += [f"{{ u8[{len(row)}] x = {list(row)};",
                      f"if (!copy_case(view(x, 0, {len(row)}))) {{ return {n}; }} }}"]
        unit = tmp / f"decode{start}.c100"
        unit.write_text("\n".join(parts + ["return 0; }"]))
        yield unit


def freestanding(tmp, source, level):
    obj, lib = tmp / "body.o", tmp / f"body{level}.so"
    run(CC, "build", source, "--freestanding", "--opt", level, "-o", obj)
    assert not run("nm", "-u", obj).strip()
    run(CLANG, "-shared", obj, "-o", lib)
    probe = ct.CDLL(str(lib)).c100_run
    probe.argtypes = (ct.POINTER(ct.c_uint64), ct.c_size_t, ct.c_char_p, ct.c_size_t, ct.POINTER(ct.c_int32))
    scratch = (ct.c_uint64 * 32768)()
    out = ct.c_int32()
    errors = set()
    for n, data in enumerate(corpus(), 1):
        if data[2]:
            errors.add(ERRORS[data[2]-1])
        trap = probe(scratch, len(scratch), data, len(data), ct.byref(out))
        assert trap == out.value == 0, (level, n, data[:200], trap, out.value)
    assert set(ERRORS) == errors
    return n


def main():
    prove(LIB)
    api = {x["id"]: x for x in json.loads(run(CC, "index", LIB))["api"] if x["public"]}
    for name, result in (("read_chunked_headers", "HeaderBlock"), ("read_chunk", "Chunk"),
                         ("read_chunked", "ChunkBody"), ("decode_chunked", "ChunkBody")):
        item = api["std.http." + name]
        assert item["verification"] == "verified" and item["capabilities"] == ["core"]
        assert item["allocation"] == "none" and item["errorType"] == "std.http.HttpError"
        assert item["successType"] == "std.http." + result
        modes = ["shared", "value", "value"]
        if name != "read_chunked_headers":
            modes.append("value")
        if name == "decode_chunked":
            modes.append("exclusive")
        assert item["modes"] == modes
        assert item["effects"] == (["external"] if name == "decode_chunked" else [])
    with tempfile.TemporaryDirectory(prefix="chunked http ") as folder:
        tmp = Path(folder)
        source = tmp / "probe.c100"
        source.write_text("module probe;\n" + ADAPTER + ENTRY)
        prove(source)
        for level in ("0", "2"):
            count = freestanding(tmp, source, level)
        print(f"HTTP chunked coding passed {count} freestanding cases per optimization level")
        binary = tmp / "run"
        for unit in hosted(tmp):
            prove(unit)
            run(CC, "run", unit)
            for level in ("0", "2"):
                run(CC, "build", unit, "--opt", level, "-o", binary)
                run(binary)
    print("Chunk framing, header conflicts, partial input, limits and guard bytes passed")


if __name__ == "__main__":
    main()
