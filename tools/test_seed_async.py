"""Self-hosted async parity, lifetime checks and hosted input boundaries."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from test_async import SCOPED_CASES
from test_async_helpers import peak_call, retry_checks, retry_program
from test_async_sema import CASES
from test_async_metadata import PROOF_CASES, PROOF_REFUSALS
from test_seed_borrowed import BUILD, NO_TOOLS, ROOT, STAGES, check, run

ZERO, *SEEDS = STAGES
EXAMPLES = ROOT / "examples"
PACKETS = EXAMPLES / "packets.c100"

# Change both the source buffer and a parameter after creation. The result
# guard must use the entry value, even after the frame is suspended twice.
SNAPSHOT = """module snapshot;
#effects(suspend,clock)
async i32 worker(i32[2] data, i32 x) #requires(x>0) #ensures(result==x+2) {
    x=x+1;
    await yield_now();
    #check(data[0]==1);
    await sleep_ticks(0);
    return x+data[1];
}
async i32 answer() {
    i32[2] data=[1,1];
    auto cold=worker(data,40);
    data[0]=0;
    data[1]=0;
    scope {
        auto child=spawn cold;
        await sleep_ticks(3);
        return await child;
    }
}
"""

FLOW = """module flow;
#effects(suspend) #noblock #noalloc
async void tick(){await yield_now();}
async i32 value(i32 x){await tick(); return x;}
async i32 branch(bool first){
    auto t=value(21);
    if(first){return await t;}
    scope {auto j=spawn t; return await j;}
}
async i32 answer(){
    i32 n=0;
    while(n<4) #invariant(n<=4) {
        scope {
            auto j=spawn tick();
            await j;
            n=n+1;
            if(n<4){continue;}
            break;
        }
    }
    #check(n==4);
    auto left=branch(true);
    auto right=branch(false);
    i32 a=await right;
    i32 b=await left;
    return a+b;
}
"""

# A cancelled read must leave the input byte untouched. The sibling
# arm can still call through the closure, and each loop iteration
# creates a fresh loan before yielding.
RESUME_LOANS = """module resume;
i32 apply(fn_ref()->i32 op){return op();}
async i32 reader(){
    auto item=await read_byte();
    match(item){
        Some(value)=>{return 1;}
        None=>{#check(cancelled());return 7;}
    }
}
async i32 choose(bool flag){
    auto a=[35];
    auto s=view(a,0,1);
    auto f=fn[s]()->i32{return s[0];};
    auto g=f;
    if(flag){
        scope{
            auto token=spawn reader();
            request_cancel(token);
            return await token;
        }
    }
    return apply(borrow_fn(g));
}
async i32 answer(){
    i32 a=await choose(true);
    i32 b=await choose(false);
    i32 n=0;
    while(n<2){
        i32 x=n;
        auto p=&x;
        n=*p+1;
        await yield_now();
    }
    #check(n==2);
    match(await read_byte()){
        Some(value)=>{#check(value==42);return a+b;}
        None=>{return 0;}
    }
}
"""

# A single task can hold values across suspension once the owner has
# been discharged. A waiting chain retains a distinct n in every frame.
CHAIN = """module chain;
async i32 step(i32 n){
    await yield_now();
    if(n==0){return 0;}
    i32 prior=await step(n-1);
    #check(prior==n-1);
    return prior+1;
}
async i32 answer(){
    auto p=alloc(42);
    auto n=*p;
    free(p);
    return await step(n);
}
"""

CONTEXT = """module async;
type async = i32;
async await(async x){return x+1;}
async spawn<T>(T x){return x;}
async scope(async x){return await(x);}
i32 yield_now(){return 41;}
i32 main(){return scope(spawn::<i32>(yield_now()));}
async i32 answer(){return 21;}
"""

# A same-named declaration wins over an intrinsic. Resolving read_byte
# as scripted input would change both its type and the answer.
SHADOW = """module names;
async i32 read_byte(){await yield_now();return 41;}
i32 cancelled(){return 1;}
void request_cancel(i32 n){#check(n==41);}
async i32 answer(){auto n=await read_byte();request_cancel(n);return n+cancelled();}
"""

# A failed child returns a typed error to the parent. Both paths first
# consume the join so that propagation cannot abandon it.
PROPAGATION = """module propagated;
enum Fault { Missing };
async T identity<T>(T x){await yield_now();return x;}
async Result<i32, Fault> lookup(bool present){
    await sleep_ticks(1);
    if(present){return Ok(21);}
    return Err(Fault.Missing);
}
async Result<i32, Fault> use(bool present){
    scope {
        auto child=spawn lookup(present);
        i32 value=(await child)?;
        return Ok(value+value);
    }
}
async i32 answer(){
    match(await use(false)){
        Ok(n)=>{return 1;}
        Err(e)=>{#check(e==Fault.Missing);}
    }
    match(await use(true)){
        Ok(n)=>{
            auto a=await identity::<i32>(n);
            u8 b=await identity::<u8>(42);
            #check(n==cast<i32>(b));
            return a;
        }
        Err(e)=>{return 2;}
    }
}
"""

# The cancelled timer wakes promptly. A sibling that was not cancelled
# still waits for its deadline. Both return normally through their joins.
TIMER = """module timer;
async i32 done(){return 42;}
async i32 wait(u32 delay){
    await sleep_ticks(delay);
    if(cancelled()){return 40;}
    return 2;
}
async i32 answer(){
    scope {
        auto complete=spawn done();
        auto child=spawn wait(1000);
        auto other=spawn wait(5);
        await yield_now();
        request_cancel(complete);
        request_cancel(child);
        request_cancel(child);
        auto c=await complete;
        #check(c==42);
        auto a=await child;
        #check(a==40);
        auto b=await other;
        #check(b==2);
        return a+b;
    }
}
"""

# A cancelled child leaves the script untouched. Inspect the inline array
# within a result returned by an imported function, including zero padding.
MESSAGE = """module messages;
import std.stream;
async i32 answer(){
    scope {
        auto reader=spawn stream.read_message();
        await yield_now();
        request_cancel(reader);
        match(await reader){
            Err(e)=>{#check(e==stream.ReadError.Cancelled);}
            Ok(m)=>{return 1;}
        }
    }
    match(await stream.read_message()){
        Ok(data)=>{
            #check(data.size==2);
            #check(data.bytes[0]==2 && data.bytes[1]==0 && data.bytes[2]==255);
            #check(data.bytes[64]==0);
        }
        Err(e)=>{return 2;}
    }
    match(await stream.read_message()){
        Ok(data)=>{return 3;}
        Err(e)=>{#check(e==stream.ReadError.End);}
    }
    return 42;
}
"""

# Use different traps to distinguish eager argument/guard checks, deferred
# body execution and ready-queue order. Require identical trap byte spans.
TRAPS = [
    ("T0004", "async i32 f(i32 n) #requires(n>0){return n;}",
     "auto t=f(0); #check(false); return await t;"),
    ("T0003", "async i32 f(){return 1/0;}",
     "auto t=f(); #check(false); return await t;"),
    ("T0002", "async i32 f(i32 n){return n;}",
     "auto t=f(1/0); #check(false); return await t;"),
    ("T0005", "async i32 f() #ensures(result==1){await yield_now(); return 0;}",
     "return await f();"),
    ("T0005", "async Option<i32> none(){return None;}"
     "async Option<i32> bad() #ensures(false){auto n=(await none())?;return Some(n);}",
     "auto x=await bad();return 1;"),
    ("T0001", "", "i32 n=2147483647; await yield_now(); return n+1;"),
    ("T0006", "", "auto a=[1,2]; await yield_now(); return a[2];"),
    ("T0008", "", "i32 n=0; while(n<2) #invariant(n==0) {await yield_now(); n=n+1;} return n;"),
    ("T0003", "async i32 slow(){await sleep_ticks(4);return 1/0;}"
     "async i32 fast(){await sleep_ticks(1);#check(false);return 1;}",
     "scope {auto x=spawn slow();auto y=spawn fast();auto a=await x;auto b=await y;return a+b;}"),
    ("T0002", "async i32 first(){await sleep_ticks(3);return 1/0;}"
     "async i32 second(){await sleep_ticks(3);#check(false);return 1;}",
     "scope {auto x=spawn first();auto y=spawn second();auto a=await y;auto b=await x;return a+b;}"),
]

ID = "async i32 id(i32 n){return n;}"
UNJOINED = ID+"async i32 test(){scope {auto j=spawn id(1);request_cancel(j);return 0;}}"
BAD = [
    ("E0400", "async Option<u8> f(){auto v=await read_byte()?;return Some(v);}"),
    ("E0500", UNJOINED),
    ("E0500", "async usize idx(){return 0;}async i32 test(){auto a=[1,2];return a[await idx()];}"),
    ("E0500", ID+"async i32 test(){scope {auto t=id(1);auto j=spawn t;"
     "auto n=await j;return await t;}}"),
    ("E0500", ID+"async i32 test(){auto t=id(1);{auto f=fn[t]()->i32{return 0;};}return await t;}"),
    ("E0500", ID+"async i32 test(){auto t=id(1);while(true){auto n=await t;continue;}return 0;}"),
    ("E0500", ID+"async i32 test(){auto t=id(1);match(await read_byte()){"
     "Some(x)=>{return await t;}None=>{return 0;}}}"),
    ("E0500", ID+"async i32 test(){auto t=id(1); auto a=[t];return await t;}"),
    ("E0500", "async i32 test(){auto a=[1,2]; auto m=view_mut(a,0,2);"
     "await yield_now(); m[1]=0;return m[1];}"),
    ("E0500", "async i32 test(){auto a=[1];auto s=view(a,0,1);"
     "while(s[0]==1){await yield_now();}return 0;}"),
    ("E0600", "#effects(alloc,suspend) async i32 test(){auto t=sleeper();return await t;}"
     "async i32 sleeper(){await sleep_ticks(1);return 42;}"),
    ("E0600", "#effects(alloc,suspend,spawn) async i32 test(){scope {"
     "auto j=spawn reader();return await j;}}async i32 reader(){auto x=await read_byte();return 1;}"),
]


def callback_frame(extra):
    args = ",".join(f"i32[256] a{i}" for i in range(15))
    return (f"async void f({args}){{"
            "auto read=fn[a0]()->i32{return a0[0];};auto copy=read;"
            + extra + "await yield_now();#check(copy()==a0[0]);}")


def builds(src, args, exe):
    units = {run(cc, "emit-c", src, *args, env=NO_TOOLS)[0] for cc in SEEDS}
    assert len(units) == 1 and b"" not in units, (src, args)
    for cc in STAGES:
        for opt in ("0", "2"):
            run(cc, "build", src, *args, "-o", exe, "--opt", opt)
            yield cc, opt


def execute(src, exe, entry, value, data=None, *, clock=None, cancellations=None):
    check(src)
    args = ["--async", entry]
    if data is not None:
        args.extend(["--input-hex", data.hex()])
    trap = isinstance(value, str)
    status = 101 if trap else value & 255
    expected = run(ZERO, "run", src, *args, status=status)
    trace = json.loads(run(ZERO, "run", src, *args, "--trace")[0])
    if trap:
        assert trace["trap"] == value and expected[1].startswith(value.encode()), trace
    else:
        assert trace["status"] == "complete" and trace["value"] == value, trace
    if clock is not None:
        assert trace["clock"] == clock, trace
    if cancellations is not None:
        assert trace["schedule"][-1]["cancel"] == cancellations, trace
    for cc, opt in builds(src, args, exe):
        got = run(exe, status=status, env=NO_TOOLS)
        assert got == expected, (cc, opt, src.read_text(), got, expected)


def scoped_calls(src, exe):
    # All seed stages must agree on emitted C and both optimized and
    # unoptimized executables must preserve task results and trap spans.
    src.write_text(retry_program(retry_checks()))
    execute(src, exe, "example", 42)
    for value, body in SCOPED_CASES:
        src.write_text("module scoped;\n" + body)
        execute(src, exe, "answer", value)
    src.write_text(peak_call(1020))
    check(src)
    for cc in SEEDS:
        unit, _ = run(cc, "emit-c", src, "--async", "example", env=NO_TOOLS)
        # The first argument and subsequent return share a slot. The
        # third argument still reaches the last allowed slot at the call.
        assert unit.count(b"int t1022=") == 2 and b"int t1024=42;" in unit, unit[-600:]
    src.write_text(peak_call(1021))
    check(src, "E0200", SEEDS)


def close_stdin():
    os.close(0)


def hosted(folder, exe, builds=builds):
    path = folder / "data $ raw"
    pin = folder / "packets.lock"
    run(ZERO, "lock", PACKETS, "-o", pin)
    # A failed read traps at the await span inside imported std.stream.
    failure = subprocess.run([ZERO, "run", PACKETS, "--async", "example", "--stdin"],
                             preexec_fn=close_stdin, capture_output=True, timeout=15)
    assert failure.returncode == 101 and failure.stderr.startswith(b"T0013"), failure
    for mode in ("--stdin", "--input-file"):
        args = ["--async", "example", mode, "--locked", pin]
        for cc, opt in builds(PACKETS, args, exe):
            for data, code in [(b"", 0), (b"\xff", 254), (b"\x02x", 255), (b"\x03a\x00b\x01\xff", 4),
                               (b"\x40"+bytes(range(64)), 64)]:
                path.write_bytes(data)
                params = [path] if mode == "--input-file" else []
                p = subprocess.run([exe, *params], input=b"" if params else data,
                                   capture_output=True, timeout=15, env=NO_TOOLS)
                assert (p.returncode, p.stdout, p.stderr) == (code, b"", b""), (cc, opt, p)
                assert path.read_bytes() == data
            if mode == "--input-file":
                for bad in ([], [folder], [folder / "absent"], [path, path]):
                    assert run(exe, *bad, status=2)[1]
            else:
                p = subprocess.run([exe], preexec_fn=close_stdin, capture_output=True, timeout=15)
                assert (p.returncode, p.stderr) == (101, failure.stderr), (cc, opt, p)


def standalone(folder, exe):
    # No stage zero or checkout-relative runtime in the installation.
    install = folder / "standalone"
    for subdir in ("build", "compiler", "runtime"):
        (install / subdir).mkdir(parents=True)
    stage = shutil.copy2(STAGES[-1], install / "build")
    for rel in ("compiler/seed_rt.h", "runtime/runtime.h", "runtime/codes.h", "build/runtime.o"):
        shutil.copy2(ROOT / rel, install / rel)
    header = install / "runtime/task.h"
    header.symlink_to(ROOT / "runtime/task.h")
    task = install / "build/task.o"
    args = [stage, "build", EXAMPLES / "async.c100", "--async", "answer", "-o", exe]
    exe.write_bytes(b"previous")
    run(*args, status=2)  # task.o missing
    assert exe.read_bytes() == b"previous"
    shutil.copy2(BUILD / "task.o", task)
    run(*args, status=2)  # symlinked runtime header
    assert exe.read_bytes() == b"previous"
    header.unlink()
    shutil.copy2(ROOT / "runtime/task.h", header)
    run(*args)
    run(exe, status=42, env=NO_TOOLS)
    for original in (task, header):
        before = original.read_bytes()
        run(*args[:-1], original, status=2)
        assert original.read_bytes() == before


def diagnostics(src):
    # Every invalid stage-zero case must also fail on every independent seed
    # stage, including syntax beyond its profile. Require the same rejection
    # and location across seeds even where stage zero gets further.
    for expected, text in CASES:
        if not expected:
            continue
        src.write_text("module demo;\n" + text + "\n")
        raw, _ = run(ZERO, "check", src, "--json", env=NO_TOOLS, status=1)
        report = json.loads(raw)
        assert expected in [d["code"] for d in report["diagnostics"]], (text, report)
        errors = set()
        for cc in SEEDS:
            raw, _ = run(cc, "check", src, "--json", env=NO_TOOLS, status=1)
            reply = json.loads(raw)
            d = reply["diagnostics"][0]
            assert not reply["ok"] and reply["revision"] == report["revision"], (text, reply)
            assert d["file"] == str(src) and 0 <= d["start"] <= d["end"] <= src.stat().st_size
            errors.add((d["code"], d["start"], d["end"]))
        assert len(errors) == 1, (text, errors)
        code, _, _ = errors.pop()
        # Unsupported callback syntax and an escaping handle may fail
        # before the general type mismatch found by stage zero.
        allowed = {expected, "E0200"}
        if "fn(i32)->i32 f=id;" in text:
            allowed.add("E0100")
        if "return id(2);" in text or "id(t);" in text:
            allowed.add("E0500")
        assert code in allowed, (text, expected, code)
    for code, text in BAD:
        src.write_text("module demo;\n" + text)
        if "continue;" in text or "return await t;" in text:
            # Stage zero can diagnose at a different edge in the flow graph.
            check(src, code, [ZERO])
            check(src, code, SEEDS)
        else:
            check(src, code)


def limits(src):
    # A task's declaration slot remains reserved until the lexical block
    # ends. Independent blocks can reuse all slots.
    for count in (30, 31):
        body = "".join(f"auto job{i}=id({i});" for i in range(count))
        body += "".join(f"auto value{i}=await job{i};" for i in range(count))
        scope = "{" + body + "}"
        src.write_text("module limit;" + ID + "async void test(){" + scope*2 + "}")
        check(src, stages=[ZERO])
        check(src, "E0200" if count > 30 else None, SEEDS)
    # At a yield, the frame holds the original and current parameters.
    # Sixteen 256-cell arrays fill the 8192-cell frame exactly.
    for count in (16, 17):
        args = ",".join(f"u8[256] a{i}" for i in range(count))
        src.write_text(f"module large;async void f({args}){{await yield_now();}}")
        check(src, stages=[ZERO])
        check(src, "E0200" if count > 16 else None, SEEDS)
    # Two 256-word environments plus two copies of 15 array parameters
    # also fill the frame. A third environment cannot fit as a thin pointer.
    for extra in ("", "auto another=read;"):
        src.write_text("module large;" + callback_frame(extra))
        check(src, stages=[ZERO])
        check(src, "E0200" if extra else None, SEEDS)
    for expr in ("await id(20)+await id(22)", "await id(await id(42))"):
        src.write_text("module nested;"+ID+"async i32 test(){return "+expr+";}")
        check(src)
    src.write_text("module demo;" + ID + "async i32 test(){async fn(i32)->i32 f=id;return await f(42);}")
    check(src)


def rejected_builds(src, exe):
    # An imported task cannot replace a missing root entry point.
    (src.parent/"foreign.c100").write_text("module foreign;pub async i32 entry(){return 2;}")
    src.write_text("module demo;import foreign;i32 main(){return 0;}"
                   "async bool flag(){return true;}")
    check(src)
    exe.write_bytes(b"previous")
    for cc in STAGES:
        _, err = run(cc, "build", src, "--host", "bootstrap/host.c", "-o", exe,
                     env=NO_TOOLS, status=1)
        assert b":0-0: E0600" in err and exe.read_bytes() == b"previous", (cc, err)
        for name in ("entry", "flag", "main"):
            _, err = run(cc, "build", src, "--async", name, "-o", exe, env=NO_TOOLS, status=1)
            assert b"E0400" in err and exe.read_bytes() == b"previous"
    src.write_text("module demo;"+UNJOINED)
    for cc in STAGES:
        _, err = run(cc, "build", src, "--async", "test", "-o", exe, env=NO_TOOLS, status=1)
        assert b"E0500" in err and exe.read_bytes() == b"previous"
        for entry in ("absent", "identity"):
            _, err = run(cc, "build", EXAMPLES/"async.c100", "--async", entry,
                         "-o", exe, env=NO_TOOLS, status=1)
            assert b"E0400" in err and exe.read_bytes() == b"previous"
        for bad in [("--input-hex", "a"), ("--input-hex", "0x"), ("--input-hex", "00"*32769),
                    ("--input-hex", "00", "--stdin"), ("--stdin", "--input-file")]:
            run(cc, "build", EXAMPLES/"cancel.c100", "--async", "race", *bad,
                "-o", exe, env=NO_TOOLS, status=2)
            assert exe.read_bytes() == b"previous"


def proofs(src, exe):
    for source, expected in PROOF_CASES:
        src.write_text(source)
        execute(src, exe, "answer", expected)
    for source, code in PROOF_REFUSALS:
        src.write_text(source)
        check(src, code)


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed async ") as tmp:
        folder = Path(tmp)
        src, exe = folder / "tasks.c100", folder / "test binary"
        scoped_calls(src, exe)
        proofs(src, exe)
        diagnostics(src)
        limits(src)
        rejected_builds(src, exe)
        execute(EXAMPLES/"async.c100", exe, "answer", 42, clock=3)
        execute(EXAMPLES/"retry.c100", exe, "example", 0, clock=6)
        src.write_text("""module turn;
import std.async;
async i32 example() {
    scope {
        auto child = spawn async.yield_turns(1);
        await yield_now();
        request_cancel(child);
        match (await child) {
            Ok(done) => { return 1; }
            Err(reason) => { #check(reason == async.WaitError.Cancelled); return 42; }
        }
    }
}
""")
        execute(src, exe, "example", 42, clock=0, cancellations=1)
        execute(EXAMPLES/"channels.c100", exe, "example", 0, clock=2)
        execute(EXAMPLES/"cancel.c100", exe, "race", 42, b"*", cancellations=1)
        execute(EXAMPLES/"cancel.c100", exe, "race", -1, b"", cancellations=1)
        execute(EXAMPLES/"stream.c100", exe, "packet", 4, b"\x04C100")
        execute(PACKETS, exe, "example", 4, b"\x03abc\x01\x00")
        hosted(folder, exe)
        standalone(folder, exe)
        src.write_text(CONTEXT)
        execute(src, exe, "answer", 21)
        for cc, opt in builds(src, [], exe):
            assert run(exe, status=42) == (b"", b""), (cc, opt)
        for source in (SNAPSHOT, FLOW, CHAIN, SHADOW, PROPAGATION):
            src.write_text(source)
            execute(src, exe, "answer", 42)
        src.write_text(RESUME_LOANS)
        execute(src, exe, "answer", 42, b"*", clock=0, cancellations=1)
        src.write_text(TIMER)
        execute(src, exe, "answer", 42, clock=5, cancellations=1)
        src.write_text(MESSAGE)
        execute(src, exe, "answer", 42, b"\x02\x00\xff", cancellations=1)
        for trap, declarations, body in TRAPS:
            src.write_text("module traps;\n"+declarations+"\nasync i32 answer(){"+body+"}")
            execute(src, exe, "answer", trap)
    print("Seed async fixtures, input, cancellation, scheduling, guards and rejections passed")


if __name__ == "__main__":
    main()
