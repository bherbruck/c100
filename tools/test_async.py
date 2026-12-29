"""Cold calls, cooperative scheduling, ownership and live generation pinning."""
import argparse
import json
import os
import shutil
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = ROOT / "build/c100"
STANDALONE = False
EXAMPLE = ROOT / "examples/async.c100"
ID = "async i32 id(i32 x){await yield_now(); return x;}\n"


def answer(text, declarations=ID):
    return declarations + "async i32 answer(){" + text + "}"


# The first call result stays live while later argument slots are reused.
# In the return it must also survive a suspension in the right operand.
SCALAR_CALLS = """
i32 diff(i32 a, i32 b){return a-b;}
i32 choose(bool yes, i32 a, i32 b){if(yes){return a;}return b;}
async i32 pause(i32 value){await yield_now();return value;}
i32 checked(i32 n) #requires(n>0){return n;}
i32 divide(i32 n){return 1/n;}
"""
SCOPED_CASES = [
    (42, answer("""
        i32 base=80;
        #check(diff(diff(63,7),diff(15,1))==42);
        return diff(choose(true,base,9),await pause(diff(42,4)));
        """, SCALAR_CALLS)),
    ("T0004", answer("return diff(checked(0),divide(0));", SCALAR_CALLS)),
    ("T0002", answer("return diff(divide(0),checked(0));", SCALAR_CALLS)),
]


# A trap before await distinguishes eager creation checks from lazy body execution.
# Racing distinguishable traps exposes queue order without host effects.
CASES = [
    *SCOPED_CASES,
    (42, answer("auto cold=id(41); i32 x=1; await yield_now(); return x+await cold;")),
    (42, answer("Step f=id; async fn(i32)->i32 g=f; return await g(42);",
                "type Step=async fn(i32)->i32;" + ID)),
    (42, answer("auto a=id(20); scope {auto j=spawn a; return await j + await id(22);}")),
    (42, answer("i32 x=42; auto p=&x; i32 saved=*p; await yield_now(); return saved;")),
    (42, answer("i32 x=21; auto t=id(x); x=0; i32 v=await t; return v+await id(v);")),
    (42, answer("i32 x=0; while(x<42){await yield_now(); x=x+1;} return x;")),
    (42, answer("return await identity::<i32>(42);",
                "async T identity<T>(T value){await sleep_ticks(0); return value;}")),
    (42, """
        async Result<i32,u8> read(bool ok) {
            await yield_now();
            if(ok){return Ok(21);}
            return Err(7);
        }
        async Result<i32,u8> twice(bool ok) {
            i32 x = (await read(ok))?;
            return Ok(x + x);
        }
        async i32 answer() {
            match (await twice(false)) {
                Err(e) => { #check(e==7); }
                Ok(v) => { #check(false); }
            }
            match (await twice(true)) {
                Err(e) => { return 0; }
                Ok(v) => { return v; }
            }
        }"""),
    ("T0004", answer("auto t=guarded(0); #check(false); return await t;",
                     "async i32 guarded(i32 x) #requires(x>0){return x;}")),
    ("T0003", answer("auto t=delayed(); #check(false); return await t;",
                     "async i32 delayed(){return 1/0;}")),
    ("T0005", answer("return await bad();",
                     "async i32 bad() #ensures(false){await yield_now(); return 0;}")),
    ("T0005", """
        async Option<i32> none(){ return None; }
        async Option<i32> guarded() #ensures(false){ return Some((await none())?); }
        async i32 answer(){auto resultValue=await guarded(); return 0;}"""),
    ("T0003", answer("scope {auto a=spawn slow(); auto b=spawn fast(); return await a+await b;}",
                     "async i32 slow(){await yield_now(); return 1/0;}"
                     "async i32 fast(){#check(false); return 0;}")),
    ("T0003", answer("scope {auto a=spawn slow(); auto b=spawn fast(); return await a+await b;}",
                     "async i32 slow(){await sleep_ticks(9); return 1/0;}"
                     "async i32 fast(){await sleep_ticks(2); #check(false); return 0;}")),
]

BAD = [
    ("E0100", answer("scope return 1;")),
    ("E0100", answer("return " + "await " * 500 + "id(0);")),
    ("E0400", "async i32 main(){return 0;}"),
    ("E0400", "#terminates async i32 answer(){return 42;}"),
    ("E0400", ID + "i32 sync(){return await id(42);}"),
    ("E0400", ID + "i32 sync(){auto t=id(42); return 0;}"),
    ("E0400", "i32 sync(){scope {return 0;}}"),
    ("E0400", answer("fn(i32)->i32 f=id; return 0;")),
    ("E0400", answer("async fn(i32)->i32 f=sync; return 0;", "i32 sync(i32 x){return x;}")),
    ("E0400", answer("return await 1;")),
    ("E0400", answer("await yield_now(1); return 0;")),
    ("E0400", answer("await sleep_ticks(); return 0;")),
    ("E0400", answer("auto j=spawn id(1); return await j;")),
    ("E0400", answer("scope {auto j=spawn spawn id(1); return await j;}")),
    ("E0400", "async Option<i32> f(){return None;}"
              "async Option<i32> g(){return Some(await f()?);}"),
    ("E0500", "async i32 borrowed(i32* x){return *x;}"),
    ("E0500", "async i32 callback(fn_ref(i32)->i32 f){return f(1);}"),
    ("E0500", answer("auto t=id(0); return 0;")),
    ("E0500", answer("auto t=id(0); return await t + await t;")),
    ("E0500", answer("auto t=id(0); auto other=t; return await other;")),
    ("E0500", answer("i32 x=42; auto p=&x; await yield_now(); return *p;")),
    ("E0500", answer("auto p=alloc(42); await yield_now(); free(p); return 0;")),
    ("E0500", answer("arena region {await yield_now();} return 0;")),
    ("E0500", answer("scope {auto j=spawn id(0); return 0;}")),
    ("E0500", answer("scope {auto j=spawn id(0); return await j+await j;}")),
    ("E0500", answer("scope {auto j=spawn id(0); if(true){return 1;} return await j;}")),
    ("E0500", answer("while(true){scope {auto j=spawn id(0); break;}} return 0;")),
    ("E0500", answer("while(true){scope {auto j=spawn id(0); continue;}} return 0;")),
    ("E0500", ID + "async Option<i32> g(Option<i32> x){scope {auto j=spawn id(0);"
              "i32 v=x?; return Some(v+await j);}}"),
    ("E0600", ID + "#noalloc async i32 answer(){return await id(0);}"),
    ("E0600", "#effects(suspend) async i32 answer(){await sleep_ticks(1); return 0;}"),
    ("E0600", "#pure async i32 answer(){await yield_now(); return 0;}"),
]

# These names must retain their prior synchronous meanings.
LEGACY = """module async;
type async = i32;
async await(async x){return x+1;}
async spawn<T>(T x){return x;}
async scope(async x){return await(x);}
i32 yield_now(){return 41;}
i32 main(){return scope(spawn::<i32>(yield_now()));}
"""


def run(*cmd, status=0):
    p = subprocess.run(cmd, timeout=20, text=True, capture_output=True)
    assert p.returncode == status, (cmd, p.returncode, p.stdout, p.stderr)
    return p


def execute(src, exe, expected=42, flags=("--async", "answer")):
    run(CC, "check", src)
    status = 101 if isinstance(expected, str) else expected
    if STANDALONE:
        cmd = ("eval", src, flags[1]) if flags else ("interpret", src)
        interpreted = run(CC, *cmd, status=101 if status == 101 else 0)
        assert interpreted.stdout == ("" if status == 101 else f"{expected}\n"), interpreted
    else:
        interpreted = run(CC, "run", src, *flags, status=status)
    if status == 101:
        assert expected in interpreted.stderr, interpreted
    for opt in ("0", "2"):
        run(CC, "build", src, *flags, "--opt", opt, "-o", exe)
        native = run(exe, status=status)
        assert native.stderr == interpreted.stderr, (native, interpreted)


def live(src, native):
    text = EXAMPLE.read_text() + """
i32 sync(){return 1;}
type Root = async fn()->u32;
Root factory(){ return answer; }
"""
    src.write_text(text)
    if STANDALONE and native:
        # The installed native live backend has no resumable task frames.
        tools = []
        for key in ("LLC", "LD"):
            tool = shutil.which(os.environ.get("C100_" + key) or key.lower())
            assert tool, f"Set C100_{key} to the installed {key.lower()} executable"
            tools.append(Path(tool).resolve())
        failure = json.loads(run(CC, "live", src, "--native", *tools, status=1).stdout)
        assert not failure["ok"] and failure["revision"] == 0, failure
        assert failure["diagnostics"][0]["code"] == "E0700", failure
        return None
    with subprocess.Popen([CC, "live", src] + (["--native"] if native else []),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        def request(cmd):
            print(cmd, file=proc.stdin, flush=True)
            reply = proc.stdout.readline()
            assert reply, cmd
            return json.loads(reply)

        try:
            assert json.loads(proc.stdout.readline())["ok"]
            handle = request("handle answer")["handle"]
            assert request("call factory")["handle"] == handle
            assert not request("call " + handle)["ok"]
            assert not request("step identity")["ok"]
            assert not request("start identity")["ok"]
            assert not request("start sync")["ok"]
            assert not request("poll")["ok"]
            assert request("start " + handle)["pending"]
            first = request("poll")
            assert first["ok"] and first["pending"] and first["task"], first
            # Pin all suspended frames and the executable image together.
            edited = text.replace("return a + b;", "return a + b + 1;")
            src.write_text(edited)
            for cmd in ("reload 1", "start answer", "reload 1"):
                busy = request(cmd)
                assert not busy["ok"] and busy["error"] == "busy", busy
                assert busy["generation"] == busy["revision"] == 1
                assert busy["function_id"] == int(handle[1:])
                assert busy["task"] == first["task"]
            assert request("call sync")["value"] == 1
            trace = [first]
            while trace[-1]["pending"]:
                assert len(trace) < 40
                trace.append(request("poll"))
            completed = trace[-1]
            assert completed["value"] == 42 and completed["clock"] == 3, trace
            # FIFO interleaves both children at tick zero. Each timer wakes
            # exactly once and requeues the waiting parent on completion.
            assert [(p["task"], p["clock"]) for p in trace] == [
                (1, 0), (2, 0), (3, 0), (2, 0), (3, 0),
                (2, 1), (1, 1), (3, 3), (1, 3),
            ], trace
            assert not request("drain")["ok"]
            accepted = request("reload 1")
            if STANDALONE:
                assert accepted["ok"] and accepted["semantic_checked"] == 4, accepted
                assert accepted["syntax_reused"] == accepted["semantic_reused"] == 0, accepted
                assert request("call factory")["handle"] == handle
            else:
                assert accepted["ok"] and accepted["syntax_reused"] == 4, accepted
            assert request("start " + handle)["pending"]
            assert request("drain")["value"] == 43
            # Preserve the old call kind even when no tasks are in flight.
            src.write_text(edited.replace("i32 sync()", "async i32 sync()"))
            incompatible = request("reload 2")
            refusal = "incompatible interface" if STANDALONE else "restart"
            assert not incompatible["ok"] and refusal in incompatible["error"], incompatible
            assert request("call sync")["value"] == 1
            src.write_text(edited.replace("a + b + 1", "a / 0"))
            assert request("reload 2")["ok"]
            assert request("start answer")["pending"]
            trap = request("drain")
            assert trap["trap"] == "T0002" and not trap["pending"], trap
            src.write_text(text)
            assert request("reload 3")["ok"]
            # Quitting with pending children must release the full generation.
            assert request("start answer")["pending"]
            assert request("poll")["pending"]
            return trace
        finally:
            if proc.poll() is None:
                print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0


def expression_depth(src):
    # Return and block nesting leave 127 expression slots. The diagnosed
    # byte must be the first token outside them, even on long inputs.
    prefix = ("module tasks;async i32 id(i32 x){return x;} i32 f(i32 n){return n;}"
              " async i32 answer(){return ")
    start = len(prefix)
    for head, tail in (("await ", ""), ("spawn ", ""), ("*", ""), ("move ", ""),
                       ("!", ""), ("f(", ")"), ("(", ")"), ("cast<i32>(", ")"), ("[", "]")):
        for n in (125, 126, 127, 128, 500):
            expr = head * n + "0" + tail * n
            src.write_text(prefix + expr + ";}")
            literal = start + n * len(head)
            stop = start + len(expr)
            if n >= 127:
                first = start + 127 * len(head)
                width = {"await ": 5, "spawn ": 5, "move ": 4, "cast<i32>(": 4}.get(head, 1) if n > 127 else 1
                expected = ("E0100", first, first + width)
            elif head == "await ":
                expected = ("E0400", start + len(head), stop)
            elif head in ("spawn ", "["):
                expected = ("E0400", start, stop)
            elif head in ("*", "!", "move "):
                expected = ("E0500" if head == "move " else "E0400", literal, literal + 1)
            else:
                run(CC, "check", src)
                continue
            report = json.loads(run(CC, "check", src, "--json", status=1).stdout)
            d = report["diagnostics"][0]
            assert (d["code"], d["start"], d["end"]) == expected, (head, n, expected, d)


def main():
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory) / "tasks.c100"
        exe = Path(directory) / "tasks"
        src.write_text(LEGACY)
        execute(src, exe, flags=())
        for path, entry in ((src, "main"), (EXAMPLE, "identity"), (EXAMPLE, "missing")):
            assert "E0400" in run(CC, "run", path, "--async", entry, status=1).stderr
        execute(EXAMPLE, exe)
        for expected, code in CASES:
            src.write_text("module tasks;\n" + code)
            execute(src, exe, expected)
        for expected, code in BAD:
            src.write_text("module tasks;\n" + code)
            report = json.loads(run(CC, "check", src, "--json", status=1).stdout)
            assert expected in [d["code"] for d in report["diagnostics"]], (code, report)
        expression_depth(src)
        trace = live(src, False)
        if STANDALONE:
            assert live(src, True) is None
        else:
            assert trace == live(src, True)
    modes = "live VM and native live refusal" if STANDALONE else "live parity"
    print(f"Async execution passed {len(CASES)+1} programs, {len(BAD)} rejections, 45 depth cases and {modes}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", nargs="?", type=Path)
    parser.add_argument("--standalone", action="store_true")
    args = parser.parse_args()
    STANDALONE = args.standalone
    default = ROOT / "build/c100-ir-linux-x86_64/bin/c100" if STANDALONE else CC
    CC = (args.compiler or default).resolve()
    main()
