"""Compare unchanged gzip sources and reject near misses for seed proofs."""
import gzip
import json
from pathlib import Path
import subprocess
import tempfile
import zlib

from test_compress import bits, changed, encoded, member

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]
LIB = ROOT / "std/compress.c100"


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=45)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p.stdout, p.stderr


def check(src, reject=False):
    answers = set()
    for cc in STAGES:
        report = json.loads(run(cc, "check", src, "--json", status=int(reject))[0])
        assert report["ok"] != reject, report
        if reject:
            d = report["diagnostics"][0]
            assert d["code"] == "E0700", (cc, d)
            answers.add((report["revision"], d["file"], d["start"], d["end"]))
        else:
            answers.add(report["revision"])
    assert len(answers) == 1, answers


def compare(src):
    check(src)
    expected = run(STAGES[0], "run", src)
    assert len({run(cc, "emit-c", src) for cc in STAGES[1:]}) == 1
    for cc in STAGES:
        for opt in ("0", "2"):
            run(cc, "build", src, "--opt", opt, "-o", out)
            assert run(out) == expected


def cases():
    # Include literal, stored, empty and overlapping back-reference streams.
    for data in (b"", bytes(range(128)), b"abc" * 70, b"z" * 256):
        for level in (0, 6):
            wire = encoded(data, level)
            if len(wire) <= 256:
                yield wire, len(data), None
    good = encoded(b"message")
    yield good, 6, "OutputTooSmall"
    yield good[:-1], 7, "Truncated"
    yield changed(good, -8), 7, "ChecksumMismatch"
    yield changed(good, -4), 7, "SizeMismatch"
    yield good + b"x", 7, "TrailingData"
    yield member(bits("0000001" + "00000")), 7, "InvalidDistance"


def program():
    yield "module samples; import std.compress;"
    calls = []
    for i, (wire, capacity, error) in enumerate(cases()):
        calls.append(f"sample{i}();")
        yield f"void sample{i}() {{"
        yield f"u8[{len(wire)}] input = {list(wire)};"
        size = max(1, capacity)
        yield f"u8[{size}] data = {[0] * size};"
        yield "match (compress.gunzip(view(input,0,input.len),view_mut(data,0," + str(capacity) + "))) {"
        if error:
            yield "Ok(n) => { #check(false); }"
            yield f"Err(e) => {{ #check(e == compress.GzipError.{error}); }}"
        else:
            raw = gzip.decompress(wire)
            yield "Err(e) => { #check(false); }"
            yield f"Ok(n) => {{ #check(n == {len(raw)});"
            yield f"#check(compress.crc32(view(data,0,n)) == {zlib.crc32(raw)});"
            if raw:
                yield f"u8[{len(raw)}] expected = {list(raw)};"
                yield "usize i=0; while(i<n){#check(data[i]==expected[i]); i=i+1;}"
            yield "}"
        yield "} }"
    yield "i32 main() {" + "".join(calls) + "return 0;}"


with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed compress ") as tmp:
    src, out = Path(tmp) / "test.c100", Path(tmp) / "app"
    check(LIB)
    compare(ROOT / "examples/compress.c100")
    src.write_text("\n".join(program()))
    compare(src)
    source = LIB.read_text().replace("module std.compress;", "module mutation;")
    for old, new in (
        # Neither a weak guard, a partial disjunction nor a stale read
        # establishes a strictly positive unsigned divisor.
        ("divisor < 1", "divisor < 0"),
        ("modulus < 1", "modulus < 0"),
        ("divisor < 1 || modulus", "divisor < 1 && modulus"),
        ("u32 value = little(bytes", "modulus=0; u32 value = little(bytes"),
        # Index upper bounds, checked narrowing and subtraction.
        ("reverse[cast<usize>(raw % 8)]", "reverse[cast<usize>(raw % 9)]"),
        ("table[high]", "table[high + 1]"),
        ("8 - shift", "6 - shift"),
        # A view's length is independent of the base's extent.
        ("view(nibbles, 0, 256)", "view(nibbles, 0, 255)"),
        ("view(nibbles, 0, 256)", "view(nibbles, 1, 256)"),
        ("view(nibbles, 0, 256)", "view(nibbles, 0, 257)"),
        ("u32 row = remainders[index];", "index=256; u32 row=remainders[index];"),
        # An endpoint may equal the length, an index may not. Check the
        # actual invariant at both entry and the backedge.
        ("bytes[i + 15]", "bytes[i + 16]"),
        ("bytes[i + 15]", "bytes[size + 15]"),
        ("size <= bytes.len - 15", "size < bytes.len - 15"),
        ("size <= bytes.len - 15", "size <= bytes.len - 16"),
        ("out[n - distance]", "out[n - distance + 2]"),
        ("distance > n", "distance > n+1"),
        ("count > out.len - n", "count > out.len"),
        ("count > MAX_OUTPUT - n", "count > MAX_OUTPUT"),
        ("n = n + 1;", "n = n + 2;"),
        ("pos = next;", "pos = pos;"),
    ):
        assert old in source, old
        src.write_text(source.replace(old, new, 1))
        check(src, True)

    # A nonzero unsigned count implies room for one byte only when a
    # corresponding remaining-size guard also holds.
    tiny = """module one;
    #terminates void write(slice_mut<u8> dest, usize n) {
        usize i=0;
        while(i<n) #invariant(i<=n) #decreases(n-i) {
            if(n > dest.len){return;}
            if(n != 0){dest[0]=42;}
            i=i+1;
        }
    }"""
    src.write_text(tiny)
    check(src)
    src.write_text(tiny.replace("if(n > dest.len){return;}", ""))
    check(src, True)
    # With a separate cursor bound, equality to zero cannot establish
    # the positive count needed for the subtraction.
    bad = tiny.replace("i<n", "i<dest.len").replace("i<=n", "i<=dest.len")
    bad = bad.replace("n-i", "dest.len-i").replace("n != 0", "n == 0")
    src.write_text(bad.replace("dest[0]", "dest[n-1]"))
    check(src, True)

print("Seed gzip decoding, CRC tables, view extents, guarded divisors and copy bounds passed")
