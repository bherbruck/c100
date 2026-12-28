"""Virtual clock observations, proof invalidation and generated execution."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
DRIVERS = [CC]
if "--stages" in sys.argv:
    DRIVERS += [ROOT / f"build/stage{i}" for i in range(1, 4)]


def run(*args, status=0):
    p = subprocess.run(args, capture_output=True, text=True, timeout=40)
    assert p.returncode == status, (args, p.returncode, p.stdout[:300], p.stderr[:500])
    return p.stdout


def exercise(src, binary, clock, answer):
    args = ["--async", "example"]
    result = json.loads(run(CC, "run", src, *args, "--trace"))
    assert result["clock"] == clock and result["value"] == answer, result
    for driver in DRIVERS:
        for level in ("0", "2"):
            run(driver, "build", src, *args, "--opt", level, "-o", binary)
            run(binary, status=answer)


with tempfile.TemporaryDirectory() as tmp:
    out = Path(tmp)
    src, binary = out / "test.c100", out / "app"
    example = ROOT / "examples/clock.c100"
    exercise(example, binary, 4294967337, 0)
    run(CC, "schedule", example, "example", "--save", out / "schedule")
    run(CC, "schedule", example, "example", "--replay", out / "schedule")
    src.write_text("""module demo;
import std.async;
pub #effects(clock) async u64 read() { return now_ticks(); }
async i32 example() {
    scope {
        auto t = spawn async.delay(1000);
        await sleep_ticks(7);
        request_cancel(t);
        match (await t) {
            Ok(n) => { return 1; }
            Err(e) => { #check(e == async.DelayError.Cancelled); }
        }
    }
    #check(now_ticks() == 7);
    await yield_now();
    u64 a = await read();
    return cast<i32>(a);
}
""")
    exercise(src, binary, 7, 7)
    data = json.loads(run(CC, "index", src))
    read = next(x for x in data["api"] if x["id"] == "demo.read")
    assert read["pollEffects"] == ["clock"]
    events = [e for e in data["taskEvents"] if e["operation"] == "now_ticks"]
    assert len(events) == 2 and all(e["operationEffects"] == ["clock"] for e in events)
    src.write_text("module demo; u64 now_ticks(){return 42;} async i32 example(){return cast<i32>(now_ticks());}")
    exercise(src, binary, 0, 42)
    for body in ["u64 f(){return now_ticks();}", "#pure async u64 f(){return now_ticks();}",
                 "async u64 f(){return now_ticks(1);}", "async u32 f(){return now_ticks();}"]:
        src.write_text("module demo;" + body)
        for driver in DRIVERS:
            assert not json.loads(run(driver, "check", src, "--json", status=1))["ok"]

    # Reject an earlier observation as proof of a later timer's safety.
    before = """module demo;
async bool child() { await yield_now(); return true; }
async i32 check_time(bool yes, Option<u32> opt, u32 delay) {
    u64 observed = now_ticks();
    if (observed > 18446744073709551615 - cast<u64>(delay)) { return 0; }
"""
    after = """await sleep_ticks(delay); return 1; }"""
    for between in ("", "await yield_now();", "await sleep_ticks(0);", "auto b = await read_byte();",
                    "if (yes) { await yield_now(); }",
                    "if (yes) { await yield_now(); } else { await yield_now(); }",
                    "while (yes) { await yield_now(); }",
                    "match (opt) { Some(x) => { await yield_now(); } None => { await yield_now(); } }",
                    "bool b = yes && await child();"):
        src.write_text(before + between + after)
        report = json.loads(run(CC, "prove", src, "--strict", "--json", status=int(bool(between))))
        deadlines = [x for x in report["obligations"] if x["kind"] == "timer deadline"]
        assert deadlines and deadlines[-1]["status"] == ("unknown" if between else "proved"), (between, report)
    run(CC, "prove", ROOT / "std/async.c100", "--strict")
print("Virtual ticks passed wide time, cancellation, schedule replay, shadowing and suspension invalidation")
