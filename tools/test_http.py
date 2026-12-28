"""Compare HTTP line readers with an independent byte-regex oracle."""
import ctypes as ct
import itertools
import json
import os
from pathlib import Path
import random
import re
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG", "clang")
LIB = ROOT / "std/http.c100"
EXAMPLE = ROOT / "examples/http.c100"
REQUEST, STATUS, HEADER, HEADERS = range(4)
ERRORS = ("InvalidOffset", "NeedMore", "Truncated", "InvalidLineEnd",
          "InvalidMethod", "InvalidTarget", "UnsupportedTarget", "InvalidVersion",
          "UnsupportedVersion", "InvalidStatus", "InvalidReason", "InvalidHeaderName",
          "InvalidHeaderValue", "ObsoleteFold")
TOKEN = re.compile(rb"[a-zA-Z0-9!#$%&'*+.^_\x60|~-]+")
ORIGIN = re.compile(rb"/(?:[a-zA-Z0-9._~!$&'()*+,;=:@/?-]|%[a-fA-F0-9]{2})*")
VERSION = re.compile(rb"HTTP/[0-9]\.[0-9]")
CODE = re.compile(rb" ([1-5][0-9]{2}) (.*)")
TEXT = re.compile(rb"[\t\x20-\x7e\x80-\xff]*")


def oracle(op, data, offset, final):
    """Return an error name or the expected metadata in declaration order."""
    if offset > len(data):
        return "InvalidOffset"
    if op == HEADERS:
        count = 0
        while True:
            answer = oracle(HEADER, data, offset, final)
            if isinstance(answer, str):
                return answer
            offset, done = answer[-2:]
            if done:
                return count, offset
            count += 1
    tail = data[offset:]
    boundary = re.search(rb"[\r\n]", tail)
    if not boundary or tail[boundary.start():] == b"\r":
        return "Truncated" if final else "NeedMore"
    if not tail.startswith(b"\r\n", boundary.start()):
        return "InvalidLineEnd"
    line = tail[:boundary.start()]
    end = offset + len(line)
    after = end + 2
    if op == HEADER:
        if not line:
            return offset, offset, offset, offset, after, True
        if line.startswith((b" ", b"\t")):
            return "ObsoleteFold"
        name, colon, raw = line.partition(b":")
        if not colon or not TOKEN.fullmatch(name):
            return "InvalidHeaderName"
        if not TEXT.fullmatch(raw):
            return "InvalidHeaderValue"
        start = end - len(raw.lstrip(b" \t"))
        return offset, offset + len(name), start, start + len(raw.strip(b" \t")), after, False
    if op == REQUEST:
        method, space, rest = line.partition(b" ")
        if not space or not TOKEN.fullmatch(method):
            return "InvalidMethod"
        target, space, version = rest.partition(b" ")
        if not target or not space:
            return "InvalidTarget"
        if method == b"CONNECT" or not target.startswith((b"/", b"*")):
            return "UnsupportedTarget"
        if not ORIGIN.fullmatch(target) and (method, target) != (b"OPTIONS", b"*"):
            return "InvalidTarget"
    else:
        version = line[:8]
    if not VERSION.fullmatch(version[:8]):
        return "InvalidVersion"
    if version[:8] != b"HTTP/1.1":
        return "UnsupportedVersion"
    if op == REQUEST:
        if version != b"HTTP/1.1":
            return "InvalidVersion"
        a = offset + len(method)
        return offset, a, a + 1, a + 1 + len(target), after
    status = CODE.fullmatch(line[8:])
    if not status:
        return "InvalidStatus"
    if not TEXT.fullmatch(status[2]):
        return "InvalidReason"
    return int(status[1]), offset + 13, end, after


def packet(case):
    op, data, offset, final = case
    fields = oracle(*case)
    failed = isinstance(fields, str)
    code = ERRORS.index(fields) + 1 if failed else 0
    done = bool(not failed and op == HEADER and fields[-1])
    spans = [0]*5 if failed else [*fields[:5], 0, 0, 0][:5]
    # Reserve 65535 for a full-width out-of-range offset test.
    return struct.pack("<4B6H", op, final, code, done, min(offset, 65535), *spans) + data


def edges():
    for op in range(4):
        yield op, b"", 0, True
        yield op, b"x\r", 1, False
        yield op, b"x\r\n", 2**64-1, True
        yield op, b"x\n", 1, True
        yield op, b"abc\rY", 0, False
    cases = (
        (REQUEST, (b"GET / HTTP/1.1", b"OPTIONS * HTTP/1.1", b"GET * HTTP/1.1",
                   b"POST /a%2fb?q=? HTTP/1.1", b"GET /a%2 HTTP/1.1", b"G?T / HTTP/1.1",
                   b"GET /#x HTTP/1.1", b"GET http://e/ HTTP/1.1", b"CONNECT e:80 HTTP/1.1",
                   b"GET  / HTTP/1.1", b"GET / HTTP/2.0", b"GET / HTTP/1.1 ",
                   b"GET / hTTP/1.1", b"GET /\xff HTTP/1.1", b"GET /%00 HTTP/1.1")),
        (STATUS, (b"HTTP/1.1 200 OK", b"HTTP/1.1 599 ", b"HTTP/1.1 100 \t\xff",
                  b"HTTP/1.1 200", b"HTTP/1.1 099 ", b"HTTP/1.1 600 ",
                  b"HTTP/1.1 2a3 ", b"HTTP/1.0 200 OK", b"HTTP/1.1 500 a\x00")),
        (HEADER, (b"", b"A:", b"X:  \t ", b"X: v\t\n", b"X:\t a:\xff\tz \t",
                  b"Bad Name:x", b"x : y", b"NoColon", b":v", b"\told", b" A:x", b"A:\x7f")),
        (HEADERS, (b"", b"a:1\r\na:2\r\n", b"a:1\r\n\tx", b"a:1\r\nb:2", b"X:\x01")),
    )
    for op, lines in cases:
        for line in lines:
            yield op, b"xx" + line + b"\r\n", 2, True


def generated():
    rng = random.Random(100)
    token = b"azAZ019-!#$%&'*+.^_\x60|~"
    segments = [b"%00", b"%2F", b"%af"]
    segments.extend(bytes([c]) for c in b"ab/.09~_:;?+&=@")
    text = b"\t !:ab09\x80\xff"
    for n in range(640):
        op = n % 4
        if op == REQUEST:
            method = bytes(rng.choices(token, k=rng.randrange(1, 15)))
            target = b"/" + b"".join(rng.choices(segments, k=rng.randrange(50)))
            raw = method + b" " + target + b" HTTP/1.1\r\n"
        elif op == STATUS:
            raw = b"HTTP/1.1 %03d " % rng.randrange(100, 600)
            raw += bytes(rng.choices(text, k=rng.randrange(25))) + b"\r\n"
        else:
            raw = b""
            for _ in range(1 if op == HEADER else rng.randrange(8)):
                raw += bytes(rng.choices(token, k=rng.randrange(1, 15))) + b":"
                raw += bytes(rng.choices(text, k=rng.randrange(30))) + b"\r\n"
            if op == HEADERS:
                raw += b"\r\n"
        prefix = rng.randbytes(rng.randrange(9))
        assert not isinstance(oracle(op, raw, 0, True), str)
        yield op, prefix + raw + rng.randbytes(6), len(prefix), False
        change = rng.randrange(len(raw))
        altered = raw[:change] + rng.randbytes(1) + raw[change+1:]
        yield op, prefix + altered, len(prefix), bool(n % 3)
        yield op, prefix + raw[:change], len(prefix), bool(n % 5)


def corpus():
    yield from edges()
    yield from generated()
    # Every split of a complete line or section, including the final CR.
    for op, raw in enumerate((b"GET /?a=%f0 HTTP/1.1\r\n", b"HTTP/1.1 404 Gone\r\n",
                              b"Content-Type:\ttext/plain  \r\n", b"A: x\r\nB: y\r\n\r\n")):
        for n in range(len(raw)+1):
            for final in (True, False):
                yield op, raw[:n], 0, final
    for c in range(256):
        symbol = bytes([c])
        yield REQUEST, b"X" + symbol + b" / HTTP/1.1\r\n", 0, True
        yield REQUEST, b"GET /" + symbol + b" HTTP/1.1\r\n", 0, True
        yield REQUEST, b"GET /%0" + symbol + b" HTTP/1.1\r\n", 0, True
        yield STATUS, b"HTTP/1.1 200 " + symbol + b"\r\n", 0, True
        yield HEADER, b"X" + symbol + b": y\r\n", 0, True
        yield HEADER, b"X: " + symbol + b"\r\n", 0, True
    for code in range(1000):
        yield STATUS, b"HTTP/1.1 %03d \r\n" % code, 0, True
    yield HEADER, b"Long: " + b"x"*4096 + b" \r\n", 0, True
    yield HEADERS, b"X: 1\r\n"*512 + b"\r\n\x00\n", 0, True


# Only the test harness uses fixed-width packet fields. The HTTP API takes
# arbitrary borrowed slices and returns full usize offsets.
ADAPTER = """
import std.http;

#pure #terminates
usize word(u8 lo, u8 hi) {
    usize upper = cast<usize>(hi) * 256;
    return upper + cast<usize>(lo);
}

#pure #terminates
u8 error_id(http.HttpError e) {
""" + "".join(f"if (e == http.HttpError.{name}) {{ return {i}; }}\n"
             for i, name in enumerate(ERRORS, 1)) + """
    return 255;
}

#pure #terminates
bool check_case(slice<u8> packet) {
    if (packet.len < 16) { return false; }
    u8 op = packet[0];
    bool final = packet[1] != 0;
    u8 failure = packet[2];
    bool done = packet[3] != 0;
    usize offset = word(packet[4], packet[5]);
    if (offset == 65535) { offset = 18446744073709551615; }
    usize a = word(packet[6], packet[7]);
    usize b = word(packet[8], packet[9]);
    usize c = word(packet[10], packet[11]);
    usize d = word(packet[12], packet[13]);
    usize end = word(packet[14], packet[15]);
    auto bytes = view(packet, 16, packet.len);
    if (op == 0) {
        match (http.read_request(bytes, offset, final)) {
            Err(e) => { return failure == error_id(e); }
            Ok(v) => { return failure == 0 && a == v.method_start && b == v.method_end
                && c == v.target_start && d == v.target_end && end == v.next; }
        }
    }
    if (op == 1) {
        match (http.read_status(bytes, offset, final)) {
            Err(e) => { return failure == error_id(e); }
            Ok(v) => { return failure == 0 && a == cast<usize>(v.code)
                && b == v.reason_start && c == v.reason_end && d == v.next; }
        }
    }
    if (op == 2) {
        match (http.read_header(bytes, offset, final)) {
            Err(e) => { return failure == error_id(e); }
            Ok(v) => { return failure == 0 && a == v.name_start && b == v.name_end
                && c == v.value_start && d == v.value_end && end == v.next && done == v.done; }
        }
    }
    match (http.read_headers(bytes, offset, final)) {
        Err(e) => { return failure == error_id(e); }
        Ok(v) => { return failure == 0 && a == v.count && b == v.next; }
    }
}
"""
ENTRY = """
#pure #terminates
i32 bytes_main(slice<u8> packet) {
    if (check_case(packet)) { return 0; }
    return 1;
}
"""


def hosted():
    # One vector loop avoids repeating the parser's call graph for every sample.
    rows = [*edges(), *itertools.islice(generated(), 48)]
    encoded = bytearray()
    for case in rows:
        data = packet(case)
        encoded.extend(struct.pack("<H", len(data)))
        encoded.extend(data)
    return ("module hosted;\n" + ADAPTER + """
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
        if (!check_case(view(data, start, end))) { return false; }
        i = end;
    }
    return true;
}

#terminates i32 main() {
""" + f"u8[{len(encoded)}] data = {list(encoded)};" + """
    if (!check_all(view(data, 0, data.len))) { return 1; }
    return 0;
}
""")


def run(*args):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=90)
    assert p.returncode == 0, (args, p.returncode, p.stderr[:600], p.stdout[:900])
    return p.stdout


def prove(source):
    report = json.loads(run(CC, "prove", source, "--strict", "--json"))
    assert report["ok"] and report["strict"] and report["unknown"] == report["refuted"] == 0
    assert report["termination"]["proved"] == report["termination"]["functions"] >= 16
    assert {"index bounds", "decreases", "overflow"} <= {x["kind"] for x in report["obligations"]}


def freestanding(tmp, source, opt):
    obj, lib = tmp / "http.o", tmp / f"http{opt}.so"
    run(CC, "build", source, "--freestanding", "--opt", opt, "-o", obj)
    assert not run("nm", "-u", obj).strip()
    run(CLANG, "-shared", obj, "-o", lib)
    probe = ct.CDLL(str(lib)).c100_run
    probe.argtypes = (ct.POINTER(ct.c_uint64), ct.c_size_t, ct.c_char_p, ct.c_size_t, ct.POINTER(ct.c_int32))
    scratch = (ct.c_uint64 * 16384)()
    out = ct.c_int32()
    for n, case in enumerate(corpus(), 1):
        data = packet(case)
        trap = probe(scratch, len(scratch), data, len(data), ct.byref(out))
        assert trap == out.value == 0, (case, oracle(*case), trap, out.value)
    return n


def main():
    prove(LIB)
    api = [a for a in json.loads(run(CC, "index", LIB))["api"] if a["public"]]
    line_api = {"std.http." + name for name in
                ("read_header", "read_headers", "read_request", "read_status")}
    chunk_api = {"std.http." + name for name in
                 ("read_chunked_headers", "read_chunk", "read_chunked", "decode_chunked")}
    assert {a["id"] for a in api} == line_api | chunk_api
    for a in api:
        assert a["capabilities"] == ["core"] and a["allocation"] == "none"
        assert a["verification"] == "verified" and a["errorType"] == "std.http.HttpError"
        if a["id"] in line_api:
            assert a["modes"] == ["shared", "value", "value"] and not a["effects"]
    assert set(ERRORS) <= {oracle(*case) for case in edges()}
    with tempfile.TemporaryDirectory(prefix="c100 http ") as folder:
        tmp = Path(folder)
        src, probe, binary = tmp / "checks.c100", tmp / "probe.c100", tmp / "run"
        src.write_text(hosted())
        probe.write_text("module probe;\n" + ADAPTER + ENTRY)
        prove(probe)
        for unit in (EXAMPLE, src):
            prove(unit)
            run(CC, "run", unit)
            for opt in ("0", "2"):
                run(CC, "build", unit, "--opt", opt, "-o", binary)
                run(binary)
        for opt in ("0", "2"):
            count = freestanding(tmp, probe, opt)
    print(f"HTTP/1.1 strict proofs, hosted spans, typed errors and {count} freestanding samples passed")


if __name__ == "__main__":
    main()
