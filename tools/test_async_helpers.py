"""Check timer planning, ready queue order and cancellation at the last yield."""
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
EXAMPLE = ROOT / "examples/retry.c100"
CANCEL = """module turns;
import std.async;
async i32 example() {
    scope {
        auto child = spawn async.yield_turns(TURNS);
        PAUSE
        request_cancel(child);
        match (await child) {
            Ok(done) => { return 1; }
            Err(reason) => { #check(reason == async.WaitError.Cancelled); return 42; }
        }
    }
}
"""


def exercise(path, out, clock, cancels, yields, answer=42):
    flags = ["--async", "example"]
    p = subprocess.run([CC, "run", path, *flags, "--trace"], capture_output=True, timeout=20)
    assert p.returncode == 0, (path, p.stderr, p.stdout[:300])
    result = json.loads(p.stdout)
    assert result["clock"] == clock and result["value"] == answer
    assert result["schedule"][-1]["cancel"] == cancels
    assert sum(row["event"] == "yield" for row in result["schedule"]) == yields
    for opt in ("0", "2"):
        subprocess.run([CC, "build", path, *flags, "--opt", opt, "-o", out], check=True)
        assert subprocess.run([out], timeout=10).returncode == answer


def cases():
    rng = random.Random(0xA51C)
    top = 2**32 - 1
    values = [(initial, retries, cap)
              for initial in (0, 1, 2, top//2, top//2+1, top)
              for retries in (0, 1, 31, 32, top) for cap in (0, 100, top)]
    values += [(rng.getrandbits(32), rng.randrange(33), rng.getrandbits(32)) for _ in range(110)]
    return values


def main():
    result = json.loads(subprocess.check_output(
        [CC, "prove", ROOT / "std/async.c100", "--strict", "--json"]))
    assert result["ok"] and result["progress"]["status"] == "unknown"
    assert all(r["status"] == "proved" for r in result["obligations"])
    info = json.loads(subprocess.check_output([CC, "describe", "std.async.yield_turns", "--json"]))
    assert info["kind"] == "async" and info["examples"] == ["examples/retry.c100"]
    with tempfile.TemporaryDirectory() as tmp:
        path, out = Path(tmp) / "run.c100", Path(tmp) / "test"
        exercise(EXAMPLE, out, 6, 0, 1, 0)
        for turns, pause in [(0, ""), (1, "await yield_now();"), (4294967295, "await yield_now();")]:
            path.write_text(CANCEL.replace("TURNS", str(turns)).replace("PAUSE", pause))
            exercise(path, out, 0, 1, 2 if pause else 0)
        checks = []
        for initial, retries, cap in cases():
            value = min(initial << min(retries, 32), cap)
            checks.append(f"#check(math.backoff({initial},{retries},{cap})=={value});")
        path.write_text("module run;import std.math;async i32 example(){\n"
                        + "\n".join(checks) + "\nreturn 42;}")
        exercise(path, out, 0, 0, 0)
    print("Async helpers passed 200 retry delays, virtual deadlines, yields and cancellation")


if __name__ == "__main__":
    main()
