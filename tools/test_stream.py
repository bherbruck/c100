"""Exercise the C100 standard async reader over real hosted and scripted inputs."""
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv)>1 else ROOT / "build/c100").resolve()
EXAMPLE = ROOT / "examples/packets.c100"
LIB = ROOT / "std/stream.c100"


def run(*args, status=0, data=b""):
    proc = subprocess.run(args, capture_output=True, input=data, timeout=20)
    assert proc.returncode == status, (args, proc.returncode, proc.stderr, proc.stdout[:400])
    return proc.stdout


def expected(data):
    pos = total = 0
    while pos < len(data):
        count = data[pos]
        pos += 1
        if count > 64:
            return 254
        if len(data)-pos < count:
            return 255
        total += count
        pos += count
    return total % 256


run(CC, "prove", LIB, "--strict")
api = json.loads(run(CC, "describe", "std.stream.read_message", "--json"))
assert api["kind"] == "async" and api["errors"] == [
    "std.stream.ReadError." + error for error in ("End", "Cancelled", "Truncated", "Oversize")]
assert api["capabilities"] == ["core", "alloc", "async", "io"]
assert api["effects"] == ["external", "suspend", "io"] and api["verification"] == "unknown"
assert json.loads(run(CC, "examples", "std.stream", "--json"))["examples"][0]["asyncEntry"] == "example"
rng = random.Random(82041)
cases = [b"", b"\x00", b"\xff", b"\x03ab", b"\x00\x01x\x00", b"\x41"+b"x"*65]
for length in range(65):
    first = bytes([length])+rng.randbytes(length)
    cases.append(first+b"\x02yz")
    if length:
        cases.append(first[:-1])
with tempfile.TemporaryDirectory(prefix="c100 packets ") as name:
    work = Path(name)
    path = work/"input"
    readers = []
    for opt in ("0", "2"):
        for flag in ("--stdin", "--input-file"):
            binary = work/(flag+opt)
            run(CC, "build", EXAMPLE, "--async", "example", "--opt", opt, flag, "-o", binary)
            readers.append((binary, flag))
    for data in cases:
        path.write_bytes(data)
        status = expected(data)
        run(CC, "run", EXAMPLE, "--async", "example", "--input-hex", data.hex(), status=status)
        for binary, flag in readers:
            if flag == "--stdin":
                run(binary, status=status, data=data)
            else:
                run(binary, path, status=status)
    src = work/"test.c100"
    src.write_text("""module check_stream;
import std.stream;
async i32 check() {
    scope {
        auto waiting = spawn stream.read_message();
        await yield_now();
        request_cancel(waiting);
        match (await waiting) {
            Err(e) => { #check(e == stream.ReadError.Cancelled); }
            Ok(wrong) => { return 1; }
        }
    }
    match (await stream.read_message()) {
        Ok(got) => {
            #check(got.size == 2);
            #check(got.bytes[0] == 2 && got.bytes[1] == 0 && got.bytes[2] == 255);
            #check(got.bytes[64] == 0);
        }
        Err(e) => { return 2; }
    }
    match (await stream.read_message()) {
        Err(e) => { #check(e == stream.ReadError.End); }
        Ok(another) => { return 3; }
    }
    return 42;
}
async i32 external() {
    own i32* p = alloc(1);
    free(p);
    if (cancelled()) { return 1; }
    return 0;
}
""")
    record = json.loads(run(CC, "index", src))
    assert record["api"][-1]["capabilities"] is None
    args = (src, "--async", "check", "--input-hex", "0200ff")
    run(CC, "run", *args, status=42)
    for opt in ("0", "2"):
        run(CC, "build", *args, "--opt", opt, "-o", work/"inspect")
        run(work/"inspect", status=42)
    trace = work / "trace.json"
    run(CC, "schedule", EXAMPLE, "example", "--input-hex", "03000102", "--save", trace)
    assert json.loads(run(CC, "schedule", EXAMPLE, "example", "--replay", trace))["reproduced"]
print(f"C100 async reader passed {len(cases)} streams, typed EOF, cancellation and replay")
