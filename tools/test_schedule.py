"""Exercise deterministic async execution, perturbation and replay."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

CC = Path(sys.argv[1] if len(sys.argv)>1 else "build/c100").resolve()
ROOT = Path(__file__).resolve().parents[1]
RACE = ROOT / "examples/cancel.c100"
STREAM = ROOT / "examples/stream.c100"
TIMERS = ROOT / "examples/async.c100"


def run(*args, status=0):
    p = subprocess.run(args, text=True, capture_output=True, timeout=30)
    assert p.returncode == status, (args,status,p.returncode,p.stdout[:400],p.stderr)
    return p.stdout


def differential(unit, name, script, expected, out):
    args = [unit,"--async",name,"--input-hex",script.hex()]
    run(CC,"run",*args,status=expected & 255)
    trace = json.loads(run(CC,"run",*args,"--trace"))
    assert trace["status"] == "complete" and trace["value"] == expected
    for opt in ("0","2"):
        run(CC,"build",*args,"--opt",opt,"-o",out)
        run(out,status=expected & 255)
    return trace


def check(folder):
    exe = folder / "packet"
    for data, expected in [(b"",-1),(b"\x03xx",-1),(b"\x41",-2),(b"\x04C100",4),
                           (b"\x00\xff",0),(b"\x40"+bytes(range(64)),64)]:
        trace = differential(STREAM,"packet",data,expected,exe)
        if expected >= 0:
            assert trace["schedule"][-1]["read"] == expected + 1
    race = differential(RACE,"race",b"*",42,exe)
    assert race["schedule"][-1]["cancel"] == 1
    assert race["schedule"][-1]["read"] == 1
    witness = folder / "race.json"
    result = json.loads(run(CC,"schedule",RACE,"race","--input-hex","2a","--save",witness))
    assert race == result["trace"] == json.loads(witness.read_text())
    assert json.loads(run(CC,"schedule",RACE,"race","--replay",witness))["reproduced"]
    run(CC,"schedule",RACE,"race","--save",witness,status=2)
    for key, value in [("executor",0),("target","other"),("abi",0),("revision","stale"),
                       ("schedule",race["schedule"][:-1])]:
        witness.write_text(json.dumps({**race,key:value}))
        assert not json.loads(run(CC,"schedule",RACE,"race","--replay",witness,status=1))["reproduced"]
    for malformed in ("null","[]",'{"function":"race","seed":true}'):
        witness.write_text(malformed)
        run(CC,"schedule",RACE,"race","--replay",witness,status=2)
    for bad in ("f","x0","0-","00gg"):
        run(CC,"run",RACE,"--async","race","--input-hex",bad,status=2)

    src = folder / "timer.c100"
    src.write_text("""module timer;
    enum Reason { Cancelled };
    async Result<i32, Reason> delay() {
        await sleep_ticks(1000);
        if (cancelled()) { return Err(Reason.Cancelled); }
        return Ok(1);
    }
    async i32 run() {
        scope {
            auto child = spawn delay();
            await yield_now();
            request_cancel(child);
            match (await child) {
                Ok(code) => { return code; }
                Err(error) => { #check(error == Reason.Cancelled); }
            }
        }
        await sleep_ticks(1001);
        return 42;
    }""")
    trace = differential(src,"run",b"",42,exe)
    assert [i["clock"] for i in trace["schedule"]] == [0,0,0,0,0,1001]
    assert trace["schedule"][-1]["cancel"] == 1

    actual = json.loads(run(CC,"schedule",TIMERS,"answer","--runs","16","--seed","1"))
    assert actual["runs"] == 16 and actual["trace"]["value"] == 42
    assert any(step["choice"] for step in json.loads(run(
        CC,"schedule",TIMERS,"answer","--seed","1"))["trace"]["schedule"])
    limit = json.loads(run(CC,"schedule",TIMERS,"answer","--steps","2",status=1))
    assert limit["trace"]["status"] == "limit" and limit["trace"]["steps"] == 2
    src.write_text("""module faulty;
        async i32 run() {
            match (await read_byte()) {
                Some(x) => { #check(x != 42); }
                None => { return 0; }
            }
            return 1;
        }""")
    saved = folder / "failure.json"
    minimized = json.loads(run(CC,"schedule",src,"run","--input-hex","2a03616263","--seed","33",
                               "--shrink","--save",saved,status=1))
    assert minimized["reductions"] and minimized["trace"]["input"] == "2a"
    assert minimized["trace"]["status"] == "property" and minimized["trace"]["seed"] == 0
    assert json.loads(run(CC,"schedule",src,"run","--replay",saved))["reproduced"]
    src.write_text(src.read_text().replace("42","43"))
    assert not json.loads(run(CC,"schedule",src,"run","--replay",saved,status=1))["reproduced"]


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        check(Path(directory))
    print("Scripted streams, virtual timer cancellation, replay, perturbation and shrinking passed")
