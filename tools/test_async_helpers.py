"""Check timer planning, ready queue order and cancellation at the last yield."""
import argparse
import json
from pathlib import Path
import random
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = ROOT / "build/c100"
STANDALONE = False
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
    cmd = ["eval", path, "example"] if STANDALONE else ["run", path, *flags]
    p = subprocess.run([CC, *cmd, "--trace"], capture_output=True, timeout=20)
    assert p.returncode == 0, (path, p.stderr, p.stdout[:300])
    result = json.loads(p.stdout)
    assert result["clock"] == clock and result["value"] == answer
    assert result["schedule"][-1]["cancel"] == cancels
    assert sum(row["event"] == "yield" for row in result["schedule"]) == yields
    for opt in ("0", "2"):
        subprocess.run([CC, "build", path, *flags, "--opt", opt, "-o", out], check=True)
        assert subprocess.run([out], timeout=10).returncode == answer
    return p.stdout


def cases():
    rng = random.Random(0xA51C)
    top = 2**32 - 1
    values = [(initial, retries, cap)
              for initial in (0, 1, 2, top//2, top//2+1, top)
              for retries in (0, 1, 31, 32, top) for cap in (0, 100, top)]
    values += [(rng.getrandbits(32), rng.randrange(33), rng.getrandbits(32)) for _ in range(110)]
    return values


def retry_checks():
    checks = []
    for initial, retries, cap in cases():
        value = min(initial << min(retries, 32), cap)
        checks.append(f"#check(math.backoff({initial},{retries},{cap})=={value});")
    return checks


def retry_program(checks):
    return ("module run;import std.math;async i32 example(){\n"
            + "\n".join(checks) + "\nreturn 42;}")


def peak_call(prefix):
    return ("module peak;bool ready(i32 a,i32 b,i32 c){return a+b==c;}"
            "async i32 example(){" + "#check(true);" * prefix
            + "#check(ready(19,23,42));return 42;}")


def verify(path):
    if STANDALONE:
        # std is an installed namespace. Prove the library as a dependency
        # instead of asking the checked user root to declare a std module.
        path.write_text("module probe; import std.async;")
    else:
        path = ROOT / "std/async.c100"
    result = json.loads(subprocess.check_output([CC, "prove", path, "--strict", "--json"]))
    assert result["ok"] and result["progress"]["status"] == "unknown"
    assert all(r["status"] == "proved" for r in result["obligations"])
    if STANDALONE:
        assert {r["module"] for r in result["obligations"]} == {"std.async"}
        assert result["progress"]["asyncFunctions"] == 2
    info = json.loads(subprocess.check_output([CC, "describe", "std.async.yield_turns", "--json"]))
    assert info["kind"] == "async" and info["examples"] == ["examples/retry.c100"]


def main():
    with tempfile.TemporaryDirectory() as tmp:
        path, out = Path(tmp) / "run.c100", Path(tmp) / "test"
        verify(path)
        exercise(EXAMPLE, out, 6, 0, 1, 0)
        for turns, pause in [(0, ""), (1, "await yield_now();"), (4294967295, "await yield_now();")]:
            path.write_text(CANCEL.replace("TURNS", str(turns)).replace("PAUSE", pause))
            exercise(path, out, 0, 1, 2 if pause else 0)
        checks = retry_checks()
        path.write_text(retry_program(checks))
        trace = exercise(path, out, 0, 0, 0)
        if STANDALONE:
            witness = Path(tmp) / "retry.trace"
            witness.write_bytes(trace)
            replay = json.loads(subprocess.check_output(
                [CC, "schedule", path, "example", "--replay", witness], timeout=20))
            assert replay["reproduced"] and replay["trace"] == json.loads(trace), replay
            # The call reserves its result and all three argument copies
            # together. With 1,020 slots already in use, the call fills
            # the budget, then frees the copies before the final return.
            path.write_text(peak_call(1020))
            subprocess.run([CC, "check", path], check=True, timeout=20)
            path.write_text(peak_call(1021))
            rejected = subprocess.run([CC, "check", path, "--json"], capture_output=True, timeout=20)
            assert rejected.returncode == 1, rejected
            issue = json.loads(rejected.stdout)["diagnostics"][0]
            assert issue["code"] == "E0200" and issue["resource"] == "temporary-slots-per-function", issue
            assert issue["limit"] == 1024 and issue["requested"] == 1025, issue
            # Keep exercising the separate helper bodies as well.
            groups = [checks[i:i+50] for i in range(0, len(checks), 50)]
            helpers = [f"void block{i}(){{" + "\n".join(group) + "}" for i, group in enumerate(groups)]
            calls = [f"block{i}();" for i in range(len(groups))]
            path.write_text("module run;import std.math;\n" + "\n".join(helpers)
                            + "\nasync i32 example(){" + "".join(calls) + "return 42;}")
            exercise(path, out, 0, 0, 0)
    print("Async helpers passed 200 retry delays, virtual deadlines, yields and cancellation")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", nargs="?", type=Path)
    parser.add_argument("--standalone", action="store_true")
    args = parser.parse_args()
    STANDALONE = args.standalone
    default = ROOT / "build/c100-ir-linux-x86_64/bin/c100" if STANDALONE else CC
    CC = (args.compiler or default).resolve()
    main()
