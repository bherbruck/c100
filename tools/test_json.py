"""Strict proofs and JSON token checks against Python's independent decoders."""
import itertools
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
LIB = ROOT / "std/json.c100"
EXAMPLE = ROOT / "examples/json_tokens.c100"
KINDS = ("End", "ObjectStart", "ObjectEnd", "ArrayStart", "ArrayEnd", "Colon",
         "Comma", "String", "Number", "True", "False", "Null")
ERRORS = ("InvalidOffset", "UnexpectedByte", "InvalidLiteral", "InvalidNumber",
          "UnterminatedString", "UnescapedControl", "InvalidEscape",
          "InvalidSurrogate", "InvalidUtf8")


def expect(kind, start=0, end=0):
    if kind in ERRORS:
        return -1 - ERRORS.index(kind)
    assert 0 <= start <= end <= 999
    return (1 + KINDS.index(kind)) * 1000000 + start * 1000 + end


# Encode both bounds and the enum in the i32 returned by the freestanding ABI.
def probe():
    lines = ["module probe;", "import std.json;",
             "#pure #terminates i32 pack(u8 kind, u16 a, u16 b) {",
             "u32 span = cast<u32>(a) * 1000 + cast<u32>(b);",
             "return cast<i32>(cast<u32>(kind) * 1000000 + span); }",
             "#pure #terminates i32 token(slice<u8> data, usize offset) {",
             "match (json.next(data, offset)) {", "Err(e) => {"]
    for name in ERRORS:
        lines.append(f"if (e == json.JsonError.{name}) {{ return {expect(name)}; }}")
    lines += ["return -99; }", "Ok(t) => {",
              "usize a = t.start; usize b = t.end;",
              "if (a > b || a > 999 || b > 999) { return -100; }",
              "u16 start = cast<u16>(a); u16 end = cast<u16>(b);"]
    for index, name in enumerate(KINDS, 1):
        lines.append(f"if (t.kind == json.Kind.{name}) {{ return pack({index}, start, end); }}")
    return "\n".join(lines + ["return -101; } } }"])


# These are individual token errors. Nesting and separator placement belong
# to a document parser and aren't errors at this layer.
INVALID = {
    "UnexpectedByte": [b"+1", b".5", b"\f", b"\x0b", b"\0", b"NaN", b"TRUE",
                       b"//comment", b"/*x*/", b"\xef\xbb\xbf{}"],
    "InvalidNumber": [b"-", b"-.1", b"01", b"-00", b"1.", b"1.e1", b"0e",
                      b"0E+", b"1e- ", b"1e+-3", b"1.0x", b"123false", b"1/2"],
    "InvalidLiteral": [b"fals", b"t", b"truE", b"nill", b"null0", b"truefalse", b"falsex"],
    "UnterminatedString": [b'"', b'"abc', b'"quoted\\"', b'"\\u0000'],
    "UnescapedControl": [b'"\x00"', b'"a\nb"', b'"\t"', b'"\x1f"'],
    "InvalidEscape": [b'"\\', b'"\\0"', b'"\\x00"', b'"\\U0000"', b'"\\u"',
                      b'"\\u12"', b'"\\u123z"', b'"\\uD800\\uDZZZ"'],
    "InvalidSurrogate": [b'"\\ud800"', b'"\\uDC00"', b'"\\udbff\\ud800"',
                         b'"\\ud800\\u0000"', b'"\\ud800abcdef"'],
    "InvalidUtf8": [b'"\x80"', b'"\xc0\x80"', b'"\xe2\x82', b'"\xed\xa0\x80"',
                    b'"\xf4\x90\x80\x80"', b'"\xff"'],
}


def edges():
    yield b"", 0, expect("End")
    yield b"  \t\n\r", 0, expect("End", 5, 5)
    yield b" ", 1, expect("End", 1, 1)
    yield b"0", 2, expect("InvalidOffset")
    yield b"", 2**64 - 1, expect("InvalidOffset")
    words = [("ObjectStart", b"{"), ("String", b'"a"'), ("Colon", b":"),
             ("ArrayStart", b"["), ("True", b"true"), ("Comma", b","),
             ("False", b"false"), ("Comma", b","), ("Null", b"null"),
             ("Comma", b","), ("String", b'"\\uD83d\\uDe00"'), ("Comma", b","),
             ("String", '"¢€😀"'.encode()), ("Comma", b","),
             ("Number", b"-1.23e-4"), ("ArrayEnd", b"]"), ("ObjectEnd", b"}")]
    data = b"".join(b" \t" + value for _, value in words)
    pos = 0
    for name, word in words:
        end = pos + 2 + len(word)
        yield data, pos, expect(name, pos + 2, end)
        pos = end
    yield data, pos, expect("End", pos, pos)
    for name, samples in INVALID.items():
        for data in samples:
            yield b"x " + data, 1, expect(name)
    for word in (b'""', b'"\\b\\f\\n\\r\\t\\/\\\\\\""', b'"\\u0000"', b'"\\uFFFF"'):
        yield word, 0, expect("String", 0, len(word))


def hosted():
    # Check batches independently to stay within the verifier's call graph budget.
    cases = list(edges())
    for first in range(0, len(cases), 12):
        code = [probe(), "#terminates i32 main() {"]
        for n, (data, offset, expected) in enumerate(cases[first:first+12], first+1):
            # Guard bytes sit outside the subview, including at a truncated escape.
            buf = [65, *data, 34]
            code += [f"{{ u8[{len(buf)}] x = {buf};",
                     f"if (token(view(x, 1, {len(data)+1}), {offset}) != {expected}) "
                     f"{{ return {n}; }} }}"]
        yield "\n".join(code + ["return 0; }"])


def strings():
    # Validate every UTF-16 code unit. Python permits lone surrogate escapes,
    # so require its decoded text to encode to a sequence of Unicode scalars.
    for unit in range(65536):
        raw = f'"\\u{unit:04X}"'.encode()
        try:
            json.loads(raw).encode("utf-8")
            yield raw, expect("String", 0, len(raw))
        except UnicodeEncodeError:
            yield raw, expect("InvalidSurrogate")
    for value in range(1024):
        for hi, lo in ((0xD800 + value, 0xDFFF), (0xD800, 0xDC00 + value)):
            raw = f'"\\u{hi:04x}\\u{lo:04X}"'.encode()
            assert len(json.loads(raw).encode("utf-8")) == 4
            yield raw, expect("String", 0, len(raw))
    for c in range(256):
        raw = b'"' + bytes([c]) + b'"'
        if c < 32:
            yield raw, expect("UnescapedControl")
        elif c == 34:
            yield raw, expect("String", 0, 2)
        elif c == 92:
            yield raw, expect("UnterminatedString")
        elif c >= 128:
            yield raw, expect("InvalidUtf8")
        else:
            yield raw, expect("String", 0, 3)
    rng = random.Random(1024)
    for _ in range(2048):
        body = bytes(rng.randrange(128, 256) for _ in range(rng.randrange(1, 9)))
        raw = b'"' + body + b'"'
        try:
            json.loads(raw.decode("utf-8"))
            yield raw, expect("String", 0, len(raw))
        except UnicodeDecodeError:
            yield raw, expect("InvalidUtf8")
    for ascii_only in (True, False):
        for text in ('\\\b\f\n\r\t"/', "A😀¢☃", "\0", "\u2028", "\U0010ffff", "x" * 900):
            raw = json.dumps(text, ensure_ascii=ascii_only).encode()
            yield raw, expect("String", 0, len(raw))


def numbers():
    digits = b"012-+.eE"
    for n in range(1, 5):
        for symbols in itertools.product(digits, repeat=n):
            raw = bytes(symbols)
            if raw[0] not in b"012-":
                yield raw, expect("UnexpectedByte")
                continue
            try:
                # Accept the exact spelling, independent of machine number range.
                assert json.loads(raw, parse_int=str, parse_float=str) == raw.decode()
            except json.JSONDecodeError:
                yield raw, expect("InvalidNumber")
            else:
                yield raw, expect("Number", 0, len(raw))
    for raw in (b"-0", b"10", b"-0.00", b"6.022E+23", b"-1e-009", b"0E0",
                b"9" * 900, b"0." + b"0" * 890 + b"1e99999"):
        for delimiter in b" \t\r\n{}:,[]":
            yield b" " + raw + bytes([delimiter]), expect("Number", 1, len(raw)+1)


def corpus(path):
    data = [(raw, want) for raw, offset, want in edges() if offset == 0]
    for name, samples in INVALID.items():
        data.extend((raw, expect(name)) for raw in samples)
    for raw, name in ((b"true", "True"), (b"false", "False"), (b"null", "Null")):
        for delimiter in b" \t\r\n{}:,[]":
            data.append((raw + bytes([delimiter]), expect(name, 0, len(raw))))
    for byte, name in zip(b"{}[]:,", KINDS[1:7]):
        data.append((bytes([byte]) + b"}", expect(name, 0, 1)))
    with path.open("wb") as stream:
        for count, (raw, expected) in enumerate(itertools.chain(data, strings(), numbers()), 1):
            assert len(raw) <= 999
            stream.write(struct.pack("=iH", expected, len(raw)))
            stream.write(raw)
    return count


HOST = r"""
#include "runtime/core.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
int main(int argc, char **argv) {
    static uint64_t scratch[8192];
    uint8_t data[999];
    int32_t expected, actual;
    assert(argc == 2);
    unsigned total = (unsigned)strtoul(argv[1], NULL, 10);
    for (unsigned n = 0; n < total; ++n) {
        assert(fread(&expected, sizeof expected, 1, stdin) == 1);
        uint16_t len;
        assert(fread(&len, sizeof len, 1, stdin) == 1 && len <= sizeof data);
        assert(fread(data, 1, len, stdin) == len);
        assert(c100_run(scratch, 8192, data, len, &actual) == 0);
        if (actual != expected) {
            fprintf(stderr, "expected %d but got %d for", expected, actual);
            for (unsigned i = 0; i < len; ++i) fprintf(stderr, " %02x", data[i]);
            return 1;
        }
    }
    assert(getchar() == EOF && !ferror(stdin));
}
"""


def run(*args, stdin=None):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=60, stdin=stdin)
    assert p.returncode == 0, (args, p.returncode, p.stderr[:800], p.stdout[:1000])
    return p.stdout


def prove(source):
    result = json.loads(run(CC, "prove", source, "--strict", "--json"))
    assert result["ok"] and result["strict"] and result["proved"] > 0
    assert result["unknown"] == result["refuted"] == 0
    assert result["termination"]["functions"] == result["termination"]["proved"] >= 15
    assert {"index bounds", "decreases", "overflow"} <= {x["kind"] for x in result["obligations"]}


def main():
    prove(LIB)
    entries = json.loads(run(CC, "index", LIB))["api"]
    api, = (entry for entry in entries if entry["id"] == "std.json.next" and entry["public"])
    assert api["id"] == "std.json.next" and api["modes"] == ["shared", "value"]
    assert api["effects"] == [] and api["allocation"] == "none" and api["capabilities"] == ["core"]
    assert api["verification"] == "verified" and api["successType"] == "std.json.Token"
    assert api["errorType"] == "std.json.JsonError"
    assert {"std.json.JsonError." + name for name in ERRORS} <= set(api["errors"])
    with tempfile.TemporaryDirectory(prefix="c100 json ") as folder:
        tmp = Path(folder)
        checks, core = tmp / "checks.c100", tmp / "probe.c100"
        binary, obj, host = tmp / "run", tmp / "probe.o", tmp / "host.c"
        core.write_text(probe() + "\n#pure #terminates i32 bytes_main(slice<u8> data) { return token(data, 0); }")
        host.write_text(HOST)
        prove(core)
        for program in (None, *hosted()):
            source = EXAMPLE if program is None else checks
            if program is not None:
                source.write_text(program)
            prove(source)
            run(CC, "run", source)
            for level in ("0", "2"):
                run(CC, "build", source, "--opt", level, "-o", binary)
                run(binary)
        samples = tmp / "samples"
        count = corpus(samples)
        for level in ("0", "2"):
            run(CC, "build", core, "--freestanding", "--opt", level, "-o", obj)
            assert not run("nm", "-u", obj).strip()
            run(CLANG, "-std=c99", "-Wall", "-Werror", "-I", ROOT, host, obj, "-o", binary)
            with samples.open("rb") as stream:
                run(binary, str(count), stdin=stream)
    print(f"JSON strict proofs, {len(list(edges()))} hosted and {count} freestanding samples passed")


if __name__ == "__main__":
    main()
