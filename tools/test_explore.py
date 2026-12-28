"""Compare the checked coordinator to the independent subprocess-based runner."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
SCRIPT = ROOT / "tools/schedule.c100"
ORACLE = ROOT / "tools/schedule.py"
RACE = ROOT / "examples/cancel.c100"
TIMER = ROOT / "examples/async.c100"
STREAM = ROOT / "examples/stream.c100"
MAX = str(2**64 - 1)
FAULT = """module faulty;
async i32 run() {
    match (await read_byte()) {
        Some(x) => { #check(x != 42); }
        None => { return 0; }
    }
    return 1;
}
async u32 overflow() { u32 x = 4294967295; return x + 1; }
async u32 answer() { return 4294967295; }
async i32 forever() { while (true) { await yield_now(); } return 0; }
async i32 spin() { while (true) {} return 0; }
"""


def execute(command, folder):
    # Both use the same PATH. The oracle runs via an explicit Python executable.
    return subprocess.run(command, cwd=folder, capture_output=True, timeout=60,
                          env=dict(os.environ, PATH=str(folder / "empty path"),
                                   C100_CLANG=str(folder / "no backend")))


def compare(*args, status=0, save=False):
    native = [CC, "schedule", *args]
    python = [sys.executable, ORACLE, "--compiler", CC, "schedule", *args]
    if save:
        native += ["--save", test_file]
        python += ["--save", oracle_file]
    a, b = execute(native, tmp), execute(python, tmp)
    assert a.returncode == b.returncode == status, (args, status, a.returncode, b.returncode,
                                                   a.stderr[:700], b.stderr[:700])
    assert a.stdout == b.stdout, (args, a.stdout[:800], b.stdout[:800])
    if save:
        assert test_file.read_bytes() == oracle_file.read_bytes()
    if not a.stdout:
        assert status and a.stderr
        return None
    return json.loads(a.stdout)


def exercise():
    source = tmp / "faulty $1.c100"
    source.write_text(FAULT)
    assert execute([CC, "check", SCRIPT], tmp).returncode == 0
    assert execute([CC, "schedule", "--help"], tmp).returncode == 0
    assert compare(TIMER, "answer", "--seed", MAX, "--runs", "3")["trace"]["seed"] == 1
    assert compare(source, "answer")["trace"]["value"] == 2**32-1
    assert compare(source, "answer", "--seed", "+1_002", "--steps", "10_000")["trace"]["seed"] == 1002
    many = execute([CC, "schedule", TIMER, "answer", "--runs", "1000"], tmp)
    assert many.returncode == 0 and json.loads(many.stdout)["trace"]["seed"] == 999
    assert compare(source, "spin", status=1)["trace"]["status"] == "limit"
    assert compare(STREAM, "packet", "--input-hex=02ABff")["trace"]["value"] == 2
    assert compare(TIMER, "answer", "--steps", "1", "--runs", "8", "--shrink",
                   status=1)["runs"] == 1

    # Import resolution must come from the target's --root, never the tool's.
    imports = tmp / "import path"
    imports.mkdir()
    (imports / "dep.c100").write_text("module dep; pub i32 value(){return 42;}")
    entry = tmp / "entry.c100"
    entry.write_text("module entry; import dep; async i32 get(){return dep.value();}")
    assert compare("--root", imports, entry, "get")["trace"]["value"] == 42

    # Full-width seed clearing and suffix shrinking preserve the same failure.
    shrunk = compare(source, "run", "--input-hex", "2A00beefff", "--seed", MAX,
                     "--runs", "4", "--shrink", status=1, save=True)
    assert shrunk["runs"] == 1 and shrunk["reductions"] == 65
    assert shrunk["trace"]["input"] == "2a" and shrunk["trace"]["seed"] == 0
    assert compare(source, "run", "--replay", test_file)["reproduced"]
    original = test_file.read_bytes()
    compare(source, "run", "--save", test_file, status=2)
    assert test_file.read_bytes() == original
    source.write_text(FAULT.replace("!= 42", "!= 43"))
    assert not compare(source, "run", "--replay", test_file, status=1)["reproduced"]
    trap = compare(source, "overflow", "--seed", "1023", "--input-hex", "012345",
                   "--shrink", status=1)
    assert trap["trace"]["status"] == "trap" and trap["trace"]["input"] == ""

    # Matching is independent of whitespace, ordering and equivalent escapes,
    # but covers every key, numeric type, event and array position.
    witness = tmp / "reordered.json"
    trace = compare(RACE, "race", "--seed", MAX, "--input-hex", "2A")["trace"]
    replay = (RACE, "race", "--replay", witness)
    text = json.dumps(trace, sort_keys=True, indent=4)
    witness.write_text(text.replace('"input"', '"\\u0069nput"').replace('"race"', '"r\\u0061ce"'))
    assert compare(*replay)["reproduced"]
    witness.write_bytes(text.encode("utf-8-sig"))
    assert compare(*replay)["reproduced"]
    events = trace["schedule"]
    for patch in ({"schema": True}, {"abi": float(trace["abi"])}, {"clock": None},
                  {"fuel": "10000000"}, {"extra": [1, {"nested": 2}]},
                  {"input": "2A"}, {"schedule": events[::-1]}, {"schedule": [*events, {}]},
                  {"schedule": [{**events[0], "choice": False}, *events[1:]]},
                  {"schedule": [{**events[0], "event": "other"}, *events[1:]]},
                  {"schedule": [{**events[0], "extra": 0}, *events[1:]]},
                  {"schedule": [*events[:-1], None]}, {"schedule": {}}, {"schedule": []}):
        witness.write_text(json.dumps({**trace, **patch}))
        assert not compare(*replay, status=1)["reproduced"]
    witness.write_text(json.dumps({k: v for k, v in trace.items() if k != "clock"}))
    assert not compare(*replay, status=1)["reproduced"]
    for patch in ({"function": "wrong"}, {"seed": -1}, {"seed": True}, {"seed": 2**64},
                  {"seed": "1"}, {"budget": 0}, {"budget": 2.0}, {"budget": 10001},
                  {"input": 42}, {"input": "xyz"}, {"input": "11" * 32769}):
        witness.write_text(json.dumps({**trace, **patch}))
        compare(*replay, status=2)
    for invalid in (b"", b"[]", b"{}", b'{"seed":1,}', b'"\xff"', b'{', b" " * 2000001):
        witness.write_bytes(invalid)
        compare(*replay, status=2)
    witness.write_text(text)
    for flags in (("--runs", "1"), ("--steps", "5"), ("--shrink",),
                  ("--seed", "0"), ("--save", test_file), ("--input-hex", "")):
        compare(*replay, *flags, status=2)

    # Exercise the full dispatch and byte bounds. The exact 2 MB witness is
    # passed through the bound interpreter slice, including trailing space.
    reached = compare(source, "forever", "--steps", "10000", "--input-hex", "ab"*32768,
                      status=1)
    assert reached["trace"]["steps"] == 10000
    witness.write_bytes(json.dumps(reached["trace"]).encode().ljust(2000000))
    assert compare(source, "forever", "--replay", witness)["reproduced"]

    for flags in (("--seed", str(2**64)), ("--seed", "-1"), ("--runs", "1001"),
                  ("--runs", "0"), ("--steps", "0"), ("--steps", "10001"),
                  ("--input-hex", "aa" * 32769), ("--input-hex", "a"), ("--input-hex", "fg"),
                  ("--stdin",), ("--replay", tmp / "no file")):
        compare(TIMER, "answer", *flags, status=2)
    compare(TIMER, "missing", status=1)
    compare(tmp / "no file", "answer", status=2)
    bad = tmp / "bad.c100"
    bad.write_text("module bad; async i32 fn() { !!! }")
    compare(bad, "fn", status=1)

    # Two writers to the same new path must never truncate the first result.
    dest = tmp / "shared.json"
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(execute, [CC, "schedule", TIMER, "answer", "--save", dest], tmp)
                for _ in range(2)]
        results = [job.result() for job in jobs]
    assert sorted(p.returncode for p in results) == [0, 2]
    assert json.loads(dest.read_bytes()) == json.loads(next(p.stdout for p in results if not p.returncode))["trace"]

    # The private byte adapter must reject an installed function whose declared
    # input is mutable, even when a read-only view would type check in its body.
    private = tmp / "build"
    private.mkdir()
    tool = tmp / "tools"
    tool.mkdir()
    shutil.copytree(ROOT / "std", tmp / "std")
    compiler = private / "c100"
    shutil.copy2(CC, compiler)
    inspected = tool / "schedule.c100"
    inspected.write_text(SCRIPT.read_text())
    args = [compiler, "schedule", TIMER, "answer", "--replay", dest]
    assert execute(args, tmp).returncode == 0
    inspected.write_text(inspected.read_text().replace("inspect(slice<u8> data) {",
                          "inspect(slice_mut<u8> raw) { auto data = view(raw, 0, raw.len);"))
    assert execute([compiler, "check", inspected], tmp).returncode == 0
    assert execute(args, tmp).returncode == 2


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="c100 schedule ") as folder:
        tmp = Path(folder)
        test_file, oracle_file = tmp / "saved.json", tmp / "oracle.json"
        exercise()
    print("C100 exploration, replay, shrinking, bounds and Python parity passed with an empty PATH")
