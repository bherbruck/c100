"""Compare field boundaries, quotes, delimiters and chunk splits with Python CSV."""
import csv
import ctypes as ct
import io
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG", "clang")
LIB = ROOT / "std/csv.c100"
EXAMPLE = ROOT / "examples/csv_fields.c100"
INVALID, MORE, TRUNCATED, QUOTE, TRAILING, LINE = range(-1, -7, -1)
COMMA, RECORD, END = range(3)

# Both runners return all five metadata fields in one i32 for short test inputs.
ADAPTER = """
import std.csv;

#pure #terminates
i32 pack(u8 start, u8 end, u8 next, u8 flags) {
    i32 range = cast<i32>(start) * 256 + cast<i32>(end);
    return (range * 256 + cast<i32>(next)) * 8 + cast<i32>(flags);
}

#pure #terminates
i32 observe(slice<u8> bytes, usize at, bool final) {
    match (csv.read_field(bytes, at, final)) {
        Err(e) => {
            if (e == csv.CsvError.InvalidOffset) { return -1; }
            if (e == csv.CsvError.NeedMore) { return -2; }
            if (e == csv.CsvError.Truncated) { return -3; }
            if (e == csv.CsvError.UnexpectedQuote) { return -4; }
            if (e == csv.CsvError.TrailingData) { return -5; }
            if (e == csv.CsvError.InvalidLineEnd) { return -6; }
            return -7;
        }
        Ok(f) => {
            usize start = f.start;
            usize end = f.end;
            usize next = f.next;
            if (start > 255 || end > 255 || next > 255) { return -8; }
            u8 flags = 0;
            if (f.separator == csv.Separator.Record) { flags = 1; }
            if (f.separator == csv.Separator.End) { flags = 2; }
            if (f.quoted) { flags = 4 + flags % 4; }
            return pack(cast<u8>(start), cast<u8>(end), cast<u8>(next), flags);
        }
    }
}
"""
ENTRY = """
#pure #terminates
i32 bytes_main(slice<u8> packet) {
    if (packet.len < 2) { return -9; }
    return observe(view(packet, 2, packet.len), cast<usize>(packet[0]), packet[1] != 0);
}
"""


def pack(start, end, quoted, next_at, sep):
    return ((start * 256 + end) * 256 + next_at) * 8 + 4 * quoted + sep


def records(rows, endings, mode):
    """Construct spans independently and check both Python writer and reader."""
    data = bytearray()
    expected = []
    for row, ending in zip(rows, endings, strict=True):
        output = io.StringIO(newline="")
        csv.writer(output, quoting=mode).writerow(row)
        before = len(data)
        for n, field in enumerate(row):
            quote = mode == csv.QUOTE_ALL or any(c in field for c in ',"\r\n') or row == [""]
            at = len(data)
            mark = b'"' if quote else b""
            body = field.encode("latin1").replace(b'"', b'""')
            delim = b"," if n + 1 < len(row) else ending
            data.extend(mark + body + mark + delim)
            start = at + len(mark)
            sep = COMMA if delim == b"," else RECORD if delim else END
            expected.append((at, pack(start, start + len(body), quote, len(data), sep)))
        assert data[before:] == output.getvalue()[:-2].encode("latin1") + ending
    assert len(data) <= 255
    stream = io.StringIO(data.decode("latin1"), newline="")
    assert list(csv.reader(stream, strict=True)) == rows
    for at, result in expected:
        yield bytes(data), at, True, result
        # Until the full delimiter arrives, every prefix could still grow.
        limit = (result // 8) % 256
        for cut in range(at, limit):
            yield bytes(data[:cut]), at, False, MORE
        yield bytes(data[:limit]), at, False, MORE if result % 4 == END else result


def edges():
    yield b"", 0, True, pack(0, 0, False, 0, END)
    yield b"", 0, False, MORE
    yield b"", 1, True, INVALID
    yield b"A", 2, False, INVALID
    yield b"\n", 0, True, pack(0, 0, False, 1, RECORD)
    yield b"\r\n", 0, False, pack(0, 0, False, 2, RECORD)
    for data in (b'"', b'"a', b'"""', b'"a""', b'abc\r', b'"x"\r'):
        yield data, 0, False, MORE
        yield data, 0, True, TRUNCATED
    for data, reason in ((b'a"', QUOTE), (b' "a"', QUOTE), (b'"x"x', TRAILING),
                         (b'"x" ,', TRAILING), (b'x\r,', LINE), (b'"a"\rx', LINE)):
        for final in (True, False):
            yield b"a," + data, 2, final, reason
    yield from records([["", "a,b", 'x"y'], ["\r\n", "", ""]], [b"\r\n", b""], csv.QUOTE_MINIMAL)
    yield from records([[""], ['"', "a"]], [b"\n", b"\n"], csv.QUOTE_ALL)


def corpus():
    yield from edges()
    yield from records([["x" * 255]], [b""], csv.QUOTE_MINIMAL)
    yield from records([['"' * 126, ""]], [b""], csv.QUOTE_MINIMAL)
    for byte in range(256):
        yield from records([[chr(byte), ""]], [b""], csv.QUOTE_MINIMAL)
    rng = random.Random(100)
    for _ in range(180):
        rows = [["".join(rng.choices('a, "b\n\r\x00ÿ', k=rng.randrange(7)))
                 for _ in range(rng.randrange(1, 5))] for _ in range(rng.randrange(1, 4))]
        endings = [rng.choice((b"\n", b"\r\n")) for _ in rows]
        if rng.randrange(2):
            endings[-1] = b""
        yield from records(rows, endings, rng.choice((csv.QUOTE_ALL, csv.QUOTE_MINIMAL)))


def hosted():
    code = ["module hosted;", ADAPTER, "#terminates i32 main() {"]
    cases = [c for c in edges() if c[2]]
    cases.extend([(b"abc", 0, False, MORE), (b"a", (1 << 64) - 1, True, INVALID)])
    for n, (data, at, final, expected) in enumerate(cases, 1):
        call = f"observe(view(x, 0, {len(data)}), {at}, {str(final).lower()})"
        code.append(f"{{ u8[{max(1, len(data))}] x = {list(data) or [0]}; if ({call} != {expected}) {{ return {n}; }} }}")
    return "\n".join(code + ["return 0; }"])


def run(*args):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, (args, p.returncode, p.stderr[:500], p.stdout[:500])
    return p.stdout


def prove(src):
    report = json.loads(run(CC, "prove", src, "--json", "--strict"))
    assert report["ok"] and report["strict"] and report["unknown"] == report["refuted"] == 0
    assert report["termination"]["proved"] == report["termination"]["functions"] >= 2


def freestanding(tmp, src, opt):
    obj, lib = tmp / "csv.o", tmp / f"csv{opt}.so"
    run(CC, "build", src, "--freestanding", "--opt", opt, "-o", obj)
    assert not run("nm", "-u", obj).strip()
    run(CLANG, "-shared", obj, "-o", lib)
    probe = ct.CDLL(str(lib)).c100_run
    probe.argtypes = (ct.POINTER(ct.c_uint64), ct.c_size_t, ct.c_char_p, ct.c_size_t, ct.POINTER(ct.c_int32))
    scratch = (ct.c_uint64 * 4096)()
    out = ct.c_int32()
    count = 0
    for data, at, final, expected in corpus():
        packet = bytes([at, final]) + data
        trap = probe(scratch, len(scratch), packet, len(packet), ct.byref(out))
        assert trap == 0 and out.value == expected, (data, at, final, trap, out.value, expected)
        count += 1
    return count


def main():
    prove(LIB)
    api = [a for a in json.loads(run(CC, "index", LIB))["api"] if a["public"]]
    assert len(api) == 1 and api[0]["id"] == "std.csv.read_field"
    assert api[0]["capabilities"] == ["core"] and api[0]["allocation"] == "none"
    assert api[0]["effects"] == [] and api[0]["verification"] == "verified"
    with tempfile.TemporaryDirectory(prefix="c100 csv ") as folder:
        tmp = Path(folder)
        src, probe, binary = tmp / "checks.c100", tmp / "probe.c100", tmp / "run"
        src.write_text(hosted())
        probe.write_text("module probe;" + ADAPTER + ENTRY)
        prove(probe)
        for unit in (EXAMPLE, src):
            prove(unit)
            run(CC, "run", unit)
            for opt in ("0", "2"):
                run(CC, "build", unit, "--opt", opt, "-o", binary)
                run(binary)
        for opt in ("0", "2"):
            count = freestanding(tmp, probe, opt)
    print(f"CSV strict proofs, field boundaries, typed errors and {count} freestanding samples passed")


if __name__ == "__main__":
    main()
