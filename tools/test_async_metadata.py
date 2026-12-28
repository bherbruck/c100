"""Check compiler-derived task metadata and proof boundaries at suspension."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if __name__ == "__main__" and len(sys.argv) > 1 else ROOT / "build/c100").resolve()

PROGRAM = """module testing;
type Step = async fn(i32) -> i32 #effects(suspend);
pub #effects(suspend,clock) async i32 inc(i32 x) #requires(x==41) #ensures(result==x+1) {
    await yield_now();
    return x+1;
}
pub async i32 run_step(Step step) {
    return await step(40);
}
pub async i32 answer() {
    i32 x=41;
    auto cold=inc(x);
    x=0;
    scope {
        auto child=spawn cold;
        await sleep_ticks(4);
        i32 y=await child;
        #prove(x==0);
        #prove(y==42);
        return y;
    }
}
"""


# Keep these programs shared by stage-zero, seed and standalone tests.
PRIVATE = """module testing;
        async i32 f(i32 x) #requires(x>0) #ensures(result==x) {
            await sleep_ticks(0);
            #prove(x>0);
            return x;
        }
    """

FORWARD = """module testing;
async i32 answer(){
    i32 a=40; i32 b=2;
    auto job=sum(a,b); a=0; b=1;
    i32 y=await job;
    #prove(y==42);
    return y;
}
async i32 sum(i32 x,i32 y) #requires(x==40) #requires(y==2) #ensures(result==x+y) {
    await yield_now();
    return x+y;
}
"""

CANCELLED = """module testing;
async i32 f(i32 n) #ensures(result==n) {
    await yield_now(); return n;
}
async i32 answer() {
    auto t=f(42);
    scope {
        auto child=spawn t;
        request_cancel(child);
        i32 y=await child;
        #prove(y==42);
        return y;
    }
}
"""

PROOF_CASES = [
    (PROGRAM, 42),
    (PRIVATE+"async i32 answer(){return await f(42);}", 42),
    (FORWARD, 42),
    (CANCELLED, 42),
    (PROGRAM.replace("return x+1;", "x=x+1; return x;"), 42),
    # The worker violates the postcondition. No value reaches the caller.
    (PROGRAM.replace("return x+1;", "return x;"), "T0005"),
    # Creation must check the precondition ahead of the following guard.
    ("module testing;async i32 f(i32 x)#requires(x>0){return x;}"
     "async i32 answer(){auto job=f(0); #prove(true); #check(false); return await job;}", "T0004"),
]

PROOF_REFUSALS = [
    (PROGRAM.replace("y==42", "y==1"), "E0701"),
    (PROGRAM.replace("x==0", "x==41"), "E0701"),
    (PROGRAM.replace("result==x+1", "result==x+2"), "E0701"),
    (PROGRAM.replace(" #ensures(result==x+1)", ""), "E0700"),
    (PRIVATE.replace("#prove", "x=0; #prove"), "E0701"),
    (PRIVATE.replace("#prove", "auto m=&mut x; *m=0; #prove"), "E0700"),
    ("module testing;async i32 f(){bool b=cancelled();await yield_now();"
     "bool c=cancelled();#prove(b==c);return 0;}", "E0700"),
    ("module testing;async i32 f(bool p) #ensures(p){return 1;} "
     "async i32 g(bool p){auto t=f(p);#prove(p);return await t;}", "E0700"),
]


def run(*cmd, status=0):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    assert p.returncode == status, (cmd, p.returncode, p.stderr[:500], p.stdout[:500])
    return p.stdout


def execute(path, expected, *flags):
    exe = path.parent / "meta"
    opts = ("--async", "answer", *flags)
    run(CC, "run", path, *opts, status=expected)
    for opt in ("0", "2"):
        run(CC, "build", path, *opts, "--opt", opt, "-o", exe)
        run(exe, status=expected)


def prove(path, *flags, status=0):
    data = json.loads(run(CC, "prove", path, "--json", *flags, status=status))
    assert data["ok"] == (status == 0)
    return data


def metadata(path):
    path.write_text(PROGRAM)
    index = json.loads(run(CC, "index", path))
    entries = {a["id"]: a for a in index["api"]}
    inc = entries["testing.inc"]
    assert inc["kind"] == "async" and inc["representation"] == "thin"
    assert inc["requiresAt"] == "creation" and inc["ensuresAt"] == "completion"
    assert inc["creationEffects"] == ["alloc"] and inc["pollEffects"] == ["suspend", "clock"]
    assert inc["allocation"] == "required" and inc["pollAllocation"] == "none"
    assert inc["verification"] == inc["progress"] == "unknown" and inc["requiresExecutor"]
    assert inc["capabilities"] == ["core", "alloc", "async"]
    assert entries["testing.answer"]["pollEffects"] == ["alloc", "suspend", "spawn", "clock"]
    step = entries["testing.run_step"]["parameters"][0]["callable"]
    assert step["kind"] == "async" and step["pollEffects"] == ["suspend"]
    calls = {c["dispatch"]: c for c in index["calls"]}
    assert calls["indirect"]["consumed"] == "declared"
    assert calls["direct"]["consumed"] == "inferred"
    assert calls["direct"]["pollEffects"] == ["suspend"]
    assert calls["direct"]["creationEffects"] == ["alloc"]
    events = {e["operation"]: e for e in index["taskEvents"]}
    assert {k: e["operationEffects"] for k, e in events.items()} == {
        "yield_now": ["suspend"], "await": ["suspend"], "spawn": ["spawn"],
        "sleep_ticks": ["suspend", "clock"], "join": ["suspend"]}
    assert events["spawn"]["pollEffects"] == ["suspend"] and "pollEffects" not in events["join"]
    creation = events["join"]["creation"]
    assert creation == events["spawn"]["creation"]
    assert PROGRAM[creation["start"]:creation["end"]] == "inc(x)"
    handles = {s["name"]: s["type"] for s in index["symbols"] if s.get("linear")}
    assert handles == {"cold": "Task<i32>", "child": "Join<i32>"}
    caps = json.loads(run(CC, "capabilities", "--json"))
    assert caps["executor"] == index["executor"]
    assert caps["executor"]["queue"] == "fifo" and caps["executor"]["clock"] == "virtual"
    unsupported = json.loads(run(CC, "capabilities", "--target", "wasm32", "--json", status=1))
    assert unsupported["executor"] is None
    doc = run(CC, "doc", path)
    assert "Creation effects alloc" in doc and "Inferred poll effects suspend" in doc

    report = prove(path)
    assert report["progress"] == {"status": "unknown", "asyncFunctions": 3, "suspensionPoints": 4}
    assert report["termination"]["proved"] == 0
    checks = [c for c in report["obligations"] if c["function"] == "answer"]
    assert [c["expression"] for c in checks if c["kind"] == "requires"] == ["inc(x)"]
    assert [c["status"] for c in checks if c["kind"] == "prove"] == ["proved", "proved"]
    assert [c["kind"] for c in checks if c["enforcement"] == "guarded"] == [
        "task allocation", "timer deadline"]
    strict = prove(path, "--strict", status=1)
    assert {c["kind"] for c in strict["obligations"] if c["enforcement"] == "blocked"} == {
        "task allocation", "indirect call", "timer deadline"}
    execute(path, 42)


def safety(path):
    # A cold invocation cannot teach the caller a postcondition before
    # completion. A single return cannot be unfolded as a synchronous leaf.
    for source in [
        "async i32 f(bool p) #ensures(p){return 1;} "
        "async i32 g(bool p){auto t=f(p);#prove(p);return await t;}",
        "async i32 f(){return 1;} async i32 g(){i32 x=await f();#prove(x==1);return x;}",
        "async i32 f(){scope {await yield_now();#prove(false);return 0;}}",
        "async i32 f(){bool b=cancelled();await yield_now();bool c=cancelled();"
        "#prove(b==c);return 0;}",
        "async i32 f(){match(await read_byte()){Some(x)=>{return 1;}None=>{#prove(false);return 0;}}}",
        "async i32 f(){await sleep_ticks(1/0);#prove(false);return 0;}",
    ]:
        path.write_text("module testing; " + source)
        bad = prove(path, status=1)
        assert any(o["kind"] == "prove" and o["enforcement"] == "blocked"
                   for o in bad["obligations"]), source
    # Private locals can survive a resume. The ordinary safe proof does
    # not establish scheduler progress or permit an async termination claim.
    path.write_text(PRIVATE)
    report = prove(path, "--strict")
    assert report["progress"]["status"] == "unknown" and report["unknown"] == 0
    assert any(o["kind"] == "timer deadline" for o in report["obligations"])
    path.write_text(path.read_text().replace("async i32", "#terminates async i32"))
    assert "#terminates" in json.loads(run(CC, "check", path, "--json", status=1))["diagnostics"][0]["message"]


def observations(path):
    path.write_text("""module testing;
        async Option<u8> next(bool ok) #ensures(ok) {
            u8 x=(await read_byte())?;
            return Some(x);
        }
        async i32 answer() {
            scope {
                auto child=spawn next(true);
                request_cancel(child);
                bool current=cancelled();
                match(await child) {
                    Some(n)=>{return cast<i32>(n);}
                    None=>{return 0;}
                }
            }
        }""")
    index = json.loads(run(CC, "index", path))
    events = {e["operation"]: e for e in index["taskEvents"]}
    assert events["read_byte"]["operationEffects"] == ["suspend", "io"]
    for name in ("request_cancel", "cancelled"):
        assert events[name]["operationEffects"] == ["external"]
    assert events["request_cancel"]["creation"] == events["join"]["creation"]
    assert index["api"][0]["capabilities"] == ["core", "alloc", "async", "io"]
    checks = [o for o in prove(path)["obligations"] if o["kind"] == "ensures"]
    assert len(checks) == 2 and all(o["enforcement"] == "guarded" for o in checks)
    assert sorted(o["path"][0][2] for o in checks) == [False, True]
    # A cancelled read yields None without consuming the byte. Removing
    # the request lets the same worker see the script or ordinary EOF.
    execute(path, 0, "--input-hex", "2a")
    path.write_text(path.read_text().replace("request_cancel(child);", ""))
    execute(path, 42, "--input-hex", "2a")
    execute(path, 0)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory) / "test.c100"
        metadata(src)
        safety(src)
        observations(src)
    print("Async contracts, task summaries, resume proofs, scripted input and cancellation passed")
