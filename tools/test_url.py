"""Differential tests for strict byte-oriented URI component escaping."""
import ctypes as ct
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
from urllib.parse import quote_from_bytes, unquote_to_bytes

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG", "clang")
LIB = ROOT / "std/url.c100"
EXAMPLE = ROOT / "examples/url.c100"
BAD_ESCAPE = re.compile(br"%(?![0-9a-fA-F]{2})")
ENCODE, DECODE = 0, 1
SHORT, TRUNCATED, INVALID = 1, 2, 3


def vector(mode, raw, capacity):
    assert len(raw) <= 24 and 0 <= capacity <= 72
    error = 0
    if mode == ENCODE:
        expected = quote_from_bytes(raw, safe="").encode("ascii")
    elif bad := BAD_ESCAPE.search(raw):
        # urllib leaves malformed escapes as-is. This API rejects them.
        error = TRUNCATED if len(raw) - bad.start() < 3 else INVALID
        expected = b""
    else:
        expected = unquote_to_bytes(raw)
    if len(expected) > capacity:
        error, expected = SHORT, b""
    header = bytes([mode, len(raw), capacity, error, len(expected)])
    return header + raw.ljust(24, b"\0") + expected.ljust(72, b"\0")


def edges():
    for mode in (ENCODE, DECODE):
        yield vector(mode, b"", 0)
        yield vector(mode, b"abc", 2)
        yield vector(mode, b"a+b", 72)
        yield vector(mode, b"\x00\xff", 72)
    for data in (b"~abc.A-Z_019", b"%", b"/:?#[]@!$&'()*+,;=", b"\xff" * 24):
        n = len(quote_from_bytes(data, safe=""))
        yield vector(ENCODE, data, n)
        yield vector(ENCODE, data, n - 1)
    for data in (b"%00%FF%ff", b"%41%2b%2F", b"%252F", b"a%20b+c", b"%E2%82%AC"):
        n = len(unquote_to_bytes(data))
        yield vector(DECODE, data, n)
        yield vector(DECODE, data, n - 1)
    for data in (b"%", b"prefix%2", b"x%G", b"abc%xx", b"%00%7!", b"x%%A", b"%\xff\x00"):
        yield vector(DECODE, data, 0)
        yield vector(DECODE, data, 72)


def randomized(count):
    rng = random.Random(3986)
    for _ in range(count):
        mode = rng.randrange(2)
        data = rng.randbytes(rng.randrange(25))
        if mode == DECODE and rng.randrange(2):
            data = quote_from_bytes(data[:8], safe="").encode("ascii")
        yield vector(mode, data, rng.choice((0, 72, rng.randrange(1, 72))))


def corpus():
    yield from edges()
    yield from randomized(3000)
    for value in range(256):
        data = bytes([value])
        yield vector(ENCODE, data, 3)
        yield vector(DECODE, data, 1)
        yield vector(DECODE, b"%" + data, 1)
    for pair in range(65536):
        yield vector(DECODE, b"%" + pair.to_bytes(2, "big"), 1)


# Metadata, input bytes and expected output all live in the probe packet.
# The actual destination has guard bytes on each side. Check every byte
# beyond the written prefix, including all 74 bytes after a rejected call.
PROBE = """
module probe;
import std.url;

#terminates
i32 test(slice<u8> packet) {
    if (packet.len < 101) { return 1; }
    usize size = cast<usize>(packet[1]);
    usize capacity = cast<usize>(packet[2]);
    if (size > 24 || capacity > 72) { return 2; }
    u8[74] data = SENTINELS;
    auto src = view(packet, 5, 5 + size);
    auto dst = view_mut(data, 1, 1 + capacity);
    Result<usize, url.UrlError> outcome = Ok(0);
    if (packet[0] == 0) {
        outcome = url.percent_encode(src, dst);
    } else {
        outcome = url.percent_decode(src, dst);
    }

    if (packet.len < 101) { return 3; }
    u8 status = packet[3];
    usize wanted = cast<usize>(packet[4]);
    match (outcome) {
        Ok(n) => { if (status != 0 || n != wanted) { return 4; } }
        Err(e) => {
            if (status == 0 || wanted != 0) { return 5; }
            if (status == 1 && e != url.UrlError.OutputTooSmall) { return 6; }
            if (status == 2 && e != url.UrlError.TruncatedEscape) { return 7; }
            if (status == 3 && e != url.UrlError.InvalidEscape) { return 8; }
        }
    }
    if (data[0] != 173 || data[73] != 173) { return 9; }
    usize i = 0;
    while (i < 72) #invariant(i <= 72) #decreases(72 - i) {
        if (i < wanted) {
            if (data[i + 1] != packet[29 + i]) { return 10; }
        } else {
            if (data[i + 1] != 173) { return 11; }
        }
        i = i + 1;
    }
    return 0;
}
""".replace("SENTINELS", str([173] * 74))


def hosted():
    lines = [PROBE, "#terminates i32 main() {"]
    for n, packet in enumerate([*edges(), *randomized(12)], 1):
        lines.append(f"{{ u8[101] x = {list(packet)}; if (test(view(x,0,x.len)) != 0) {{return {n};}} }}")
    return "\n".join(lines + ["return 0; }"])


def run(*args, status=0):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=45)
    assert p.returncode == status, (args, p.returncode, p.stderr[:600], p.stdout[:600])
    return p.stdout


def prove(src):
    report = json.loads(run(CC, "prove", src, "--strict", "--json"))
    assert report["strict"] and report["ok"] and report["refuted"] == report["unknown"] == 0
    assert report["termination"]["proved"] == report["termination"]["functions"] >= 2


def freestanding(tmp, src, opt):
    obj, lib = tmp / "probe.o", tmp / f"url{opt}.so"
    run(CC, "build", src, "--freestanding", "--opt", opt, "-o", obj)
    assert not run("nm", "-u", obj).strip()
    run(CLANG, "-shared", obj, "-o", lib)
    probe = ct.CDLL(str(lib)).c100_run
    probe.argtypes = (ct.POINTER(ct.c_uint64), ct.c_size_t, ct.c_char_p, ct.c_size_t, ct.POINTER(ct.c_int32))
    scratch = (ct.c_uint64 * 4096)()
    out = ct.c_int32()
    count = 0
    for packet in corpus():
        trap = probe(scratch, len(scratch), packet, len(packet), ct.byref(out))
        assert trap == 0 and out.value == 0, (packet, trap, out.value)
        count += 1
    return count


def main():
    prove(LIB)
    public = [fn for fn in json.loads(run(CC, "index", LIB))["api"] if fn["public"]]
    assert {fn["id"] for fn in public} == {"std.url.percent_encode", "std.url.percent_decode"}
    for fn in public:
        assert fn["capabilities"] == ["core"] and fn["verification"] == "verified"
        assert fn["effects"] == ["external"] and fn["allocation"] == "none"
        assert fn["modes"] == ["shared", "exclusive"] and fn["errorType"] == "std.url.UrlError"
    with tempfile.TemporaryDirectory(prefix="c100 url ") as folder:
        tmp = Path(folder)
        tests, core, binary = tmp / "tests.c100", tmp / "core.c100", tmp / "run"
        tests.write_text(hosted())
        core.write_text(PROBE + "#terminates i32 bytes_main(slice<u8> data){return test(data);}")
        prove(core)
        for src in (EXAMPLE, tests):
            prove(src)
            run(CC, "run", src)
            for opt in ("0", "2"):
                run(CC, "build", src, "--opt", opt, "-o", binary)
                run(binary)
        for opt in ("0", "2"):
            count = freestanding(tmp, core, opt)
        for op in ("percent_encode", "percent_decode"):
            tests.write_text("module alias; import std.url; i32 main(){ u8[3] x=[37,52,49];"
                             f"auto n=url.{op}(view(x,0,3),view_mut(x,0,3));return 0;}}")
            report = json.loads(run(CC, "check", tests, "--json", status=1))
            assert report["diagnostics"][0]["code"] == "E0500", report
    print(f"Percent encoding, strict decoding, untouched buffers and {count} freestanding cases passed")


if __name__ == "__main__":
    main()
