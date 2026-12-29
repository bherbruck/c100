"""Exercise the stand-alone LLVM task executor against the stage-zero scheduler."""
import argparse
import os
from pathlib import Path
import re
import resource
import shutil
import socket
import statistics
import struct
import subprocess
import tempfile
import time

from test_seed_stream import command, compile_module
import test_tcp
import test_task_fifo
import test_seed_async as tasks
import test_seed_async_callbacks as callbacks
import test_seed_async_expressions as expressions
from test_seed_native import BUILD, SEEDS, ZERO, run, tool_env


def fixtures(src):
    for name, entry, data, answer in (
        ("async", "answer", b"", 42), ("retry", "example", b"", 0),
        ("channels", "example", b"", 0), ("cancel", "race", b"*", 42),
        ("cancel", "race", b"", -1), ("stream", "packet", b"\x04C100", 4),
        ("packets", "example", b"\x03abc\x01\x00", 4),
    ):
        yield tasks.EXAMPLES / (name + ".c100"), entry, data, answer

    # Check 512 combinations of timer order, cancellation and join order
    # against the independent FIFO model, including a partial script.
    for n in (0, 277, 1024):
        data = bytes((113*i+5) % 256 for i in range(n))
        left, right, _ = test_task_fifo.model(data)
        src.write_text(test_task_fifo.body.replace("LEFT", str(left)).replace("RIGHT", str(right)))
        yield src, "probe", data, 42
    (src.parent / "workers.c100").write_text(callbacks.WORKERS)
    for source in (
        tasks.SNAPSHOT, tasks.FLOW, tasks.CHAIN, tasks.SHADOW, tasks.PROPAGATION,
        tasks.TIMER, callbacks.FORWARD, callbacks.TABLE, callbacks.GUARDS, callbacks.PURE,
        callbacks.LAMBDAS, callbacks.LOANS, callbacks.REPEAT, callbacks.INLINE, callbacks.MATRIX,
        callbacks.HIGHER, callbacks.RELAY,
        expressions.HANDLES, expressions.TYPED, expressions.FLOW, expressions.RELEASED,
    ):
        src.write_text(source)
        yield src, "answer", b"", 42
    for source, trap in [(callbacks.LAMBDA_TRAP, "T0002"), *callbacks.INLINE_TRAPS]:
        src.write_text(source)
        yield src, "answer", b"", trap
    for source, data in (
        (tasks.MESSAGE, b"\x02\x00\xff"), (callbacks.IO, b"*"), (expressions.INPUT, b"\x04\x02"),
    ):
        src.write_text(source)
        yield src, "answer", data, 42
    # The first table needs no separate spill. The constructed
    # record must contain both tables despite the intervening suspension.
    src.write_text("""module tables;
struct Wide { u8[3] first; i32 n; u64[2] last; };
async i32 slow(){await yield_now();return 39;}
async i32 answer(){
    auto item=Wide{first:[0,1,3],n:await slow(),last:[0,18446744073709551615]};
    #check(item.last[1]==18446744073709551615);
    return item.n+cast<i32>(item.first[2]);
}
""")
    yield src, "answer", b"", 42
    # A wide record uses a packed expression temporary. Both copies
    # must survive suspension at their independent logical offsets.
    src.write_text("""module packet;
struct Packet{u8[1024] bytes;};
async i32 carry(Packet x){
    auto copy=x;
    copy.bytes[1023]=40;
    await yield_now();
    return cast<i32>(copy.bytes[1023])+cast<i32>(x.bytes[1023]);
}
async i32 answer(){return await carry(Packet{bytes:[""" + "0,"*1023 + "2]});}")
    yield src, "answer", b"", 42
    # The first argument and the awaited result each occupy 1024
    # logical words in a full 8192-word frame. The two physical
    # buffers each use 129 words with a partial final byte row.
    values = "0," * 1022 + "2"
    src.write_text("module boundary;\n" + """
struct Packet{u8[1023] bytes;u64 tail;};
Packet make(){return Packet{bytes:[""" + values + """],tail:77};}
async Packet fetch(){await yield_now();return make();}
i32 combine(Packet a,Packet b){
    #check(a.tail==77 && b.tail==77);
    return cast<i32>(a.bytes[1022])+cast<i32>(b.bytes[1022]);
}
async i32 carry(Packet x){
    auto a0=x;auto a1=x;auto a2=x;auto a3=x;
    a0.bytes[1022]=40;
    return combine(a0,await fetch());
}
async i32 answer(){return await carry(make());}
""")
    yield src, "answer", b"", 42
    # A suspended task is outside the active synchronous call chain.
    for depth, expected in ((511, 42), (512, "T0011")):
        src.write_text("module depth;i32 recurse(i32 n){if(n==0){return 42;}return recurse(n-1);}"
                       f"async i32 answer(){{await yield_now();return recurse({depth});}}")
        yield src, "answer", b"", expected
    for source, expected in tasks.PROOF_CASES:
        src.write_text(source)
        yield src, "answer", b"", expected
    for trap, declarations, body in tasks.TRAPS:
        src.write_text("module traps;\n"+declarations+"\nasync i32 answer(){"+body+"}")
        yield src, "answer", b"", trap


def differential(folder, env):
    exe = folder / "binary"
    for src, entry, data, expected in fixtures(folder / "task.c100"):
        args = ["--async", entry, "--input-hex", data.hex()]
        status = 101 if isinstance(expected, str) else expected & 255
        oracle = run(ZERO, "run", src, *args, status=status)
        if isinstance(expected, str):
            assert oracle[1].startswith(expected.encode()), oracle
        units = {run(cc, "emit-llvm", src, *args, env=env)[0] for cc in SEEDS}
        assert len(units) == 1 and b"@task_switch" in units.pop()
        for level in ("0", "2"):
            run(SEEDS[-1], "build", src, "--native", *args, "--opt", level, "-o", exe, env=env)
            assert run(exe, status=status, env=env) == oracle, (src, level, oracle)


def descriptors(folder, env):
    def native(src, args, exe):
        for level in ("0", "2"):
            run(SEEDS[-1], "build", src, "--native", *args, "--opt", level, "-o", exe, env=env)
            yield SEEDS[-1], level

    exe = folder / "input"
    tasks.hosted(folder, exe, builds=native)
    src = folder / "reader.c100"
    src.write_text(test_tcp.SOURCE)
    for _ in native(src, ["--async", "test", "--input-tcp"], exe):
        test_tcp.exercise([exe], src)


# Test-only instrumentation in the private adapters. Give each allocation
# a serial number in the final unused metadata word. The 33 metadata pages
# have 16896 words. The header, arguments and result use at most 16393.
def observe(module):
    create = b"  ret ptr %t\n"
    cancel = b"  store i1 true, ptr %flag\n"
    step = b"  call void @task_switch(ptr @driver, ptr %t)\n"
    assert all(module.count(point) == 1 for point in (create, cancel, step))
    module = module.replace(create, b"""  %counter = load i64, ptr @serial
  %number = add i64 %counter, 1
  store i64 %number, ptr @serial
  %tag = getelementptr i64, ptr %t, i64 16895
  store i64 %number, ptr %tag
""" + create)
    module = module.replace(cancel, cancel + b"""  %counter = load i64, ptr @requests
  %number = add i64 %counter, 1
  store i64 %number, ptr @requests
""")
    return module.replace(step, step + b"  call void @record_turn(ptr %t)\n") + b"""
@serial = internal global i64 0
@requests = internal global i64 0
define internal void @record_turn(ptr %t) {
  %tag = getelementptr i64, ptr %t, i64 16895
  %id = load i64, ptr %tag
  %field = getelementptr i64, ptr %t, i64 3
  %state = load i32, ptr %field
  %s = zext i32 %state to i64
  %time = load i64, ptr @now
  %bytes = load i64, ptr @cursor
  %count = load i64, ptr @requests
  %record = alloca [5 x i64]
  %a = insertvalue [5 x i64] poison, i64 %id, 0
  %b = insertvalue [5 x i64] %a, i64 %s, 1
  %c = insertvalue [5 x i64] %b, i64 %time, 2
  %d = insertvalue [5 x i64] %c, i64 %bytes, 3
  %e = insertvalue [5 x i64] %d, i64 %count, 4
  store [5 x i64] %e, ptr %record
  %w = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},{rsi},{rdx},~{rcx},~{r11},~{memory}"(i64 1, i64 1, ptr %record, i64 40)
  ret void
}
"""


def ordered_turns(folder, env):
    src = folder / "order.c100"
    states = {"sleep": 3, "await": 4, "read": 1, "yield": 1, "complete": 5}
    for n in (0, 277, 1024):
        data = bytes((113*i+5) % 256 for i in range(n))
        left, right, turns = test_task_fifo.model(data)
        expected = [(task, states[event], now, reads, requests)
                    for task, event, now, reads, requests in turns]
        src.write_text(test_task_fifo.body.replace("LEFT", str(left)).replace("RIGHT", str(right)))
        unit, _ = run(SEEDS[-1], "emit-llvm", src, "--async", "probe", "--input-hex", data.hex(), env=env)
        for level in (0, 2):
            module = observe(unit)
            if level and env.get("C100_OPT"):
                module = command([env["C100_OPT"], "-passes=default<O2>", "-S", "-"], module)
            _, exe = compile_module(folder, "turns", module, level, env)
            output, errors = run(exe, status=42, env=env)
            assert not errors
            actual = list(struct.iter_unpack("<5Q", output))
            assert len(actual) == len(expected), (level, n, len(actual), len(expected))
            for index, (got, want) in enumerate(zip(actual, expected)):
                assert got == want, (level, n, index, got, want)


def join_checks(folder, env):
    # The result occupies three physical cells, ten logical ones.
    # Both spawned children finish before the parent resumes from
    # awaiting the cold void task. Reuse the scalar slot twice.
    src = folder / "join.c100"
    src.write_text("""module joins;
struct Packet{u8[9] bytes; i32 x;};
async Packet packet(){await yield_now();return Packet{bytes:[9,8,7,6,5,4,3,2,1],x:39};}
async i32 step(i32 n){return n+1;}
async void done(){await sleep_ticks(1);}
async i32 answer(){
    scope {
        auto p=spawn packet();
        auto first=spawn step(0);
        await done();
        auto data=await p;
        #check(data.bytes[8]==1 && data.bytes[0]==9);
        return data.x+await first+await step(1);
    }
}
""")
    args = ["--async", "answer", "--print-result"]
    oracle = run(ZERO, "run", src, *args)
    assert oracle == (b"42\n", b"")
    unit, _ = run(SEEDS[-1], "emit-llvm", src, *args, env=env)
    assert re.findall(rb"call void @await\(ptr [^\n]+, i64 (\d+)\)", unit) == [b"0", b"3", b"1", b"1"]
    for level in (0, 2):
        module = unit
        if level and env.get("C100_OPT"):
            module = command([env["C100_OPT"], "-passes=default<O2>", "-S", "-"], module)
        _, exe = compile_module(folder, "join", module, level, env)
        assert run(exe, env=env) == oracle

    # Check invariant failures that ordinary source cannot express.
    # The first join must trap without delivering a result or trying
    # to unmap either task. The process exit reclaims both mappings.
    src.write_text("module corrupt; async i32 child(){return 42;}"
                   "async i32 answer(){return await child();}")
    unit, _ = run(SEEDS[-1], "emit-llvm", src, *args, env=env)
    caller = b"  %caller = load i64, ptr @current"
    handoff = b"define internal void @task_handoff(i32 %depth, i64 %item) {\n"
    take = b"  call void @consume(i64 %item, i64 %caller, ptr %dst, i64 %words)"
    observer = shutil.which("strace")
    assert observer
    for name, before, after in (
        ("self", caller, b"  %caller = ptrtoint ptr %child to i64"),
        ("claimed", caller, caller+b"\n  call void @task_claim(i32 0, i64 %item, i64 %caller)"),
        # A descriptor wait is a valid suspension but cannot claim a child.
        ("not-waiting", handoff, handoff+b"  call void @task_mark(i32 0, i64 %item, i64 6)\n"),
        ("wrong-caller", b"ptr @task_suspend, ptr @task_current", b"ptr @task_suspend, ptr @task_timers"),
        ("lost-claim", take, b"  call void @task_claim(i32 0, i64 %item, i64 0)\n"+take),
        ("unfinished", take, b"  call void @task_mark(i32 0, i64 %item, i64 1)\n"+take),
        ("consumed", take, b"  call void @task_mark(i32 0, i64 %item, i64 7)\n"+take),
        ("wrong-width", take, take.replace(b"i64 %words", b"i64 2")),
        ("missing-output", take, take.replace(b"ptr %dst", b"ptr null")),
    ):
        assert unit.count(before) == 1, name
        for level in (0, 2):
            _, exe = compile_module(folder, "join-fault", unit.replace(before, after), level, env)
            log = folder / "release"
            result = run(observer, "-qq", "-e", "trace=munmap", "-o", log, exe, env=env, status=101)
            assert result == (b"", b"T0012 at [0,0)\n") and not log.read_bytes(), (name, level, result)


def scheduler_faults(folder, env):
    # Test invalid internal states independently of the source checker.
    # The scheduler must issue its original T0012, never wrapping time or
    # polling a task after a broken timer unlink.
    src = folder / "broken.c100"
    src.write_text("""module broken;
async i32 child(){await sleep_ticks(2);return 42;}
async i32 answer(){
    scope {
        auto job=spawn child();
        await yield_now();
        request_cancel(job);
        return await job;
    }
}
""")
    ir, _ = run(SEEDS[-1], "emit-llvm", src, "--async", "answer", env=env)
    for before, after in (
        (b"@now = internal global i64 0", b"@now = internal global i64 -1"),
        (b"%sleep = load i64, ptr @timers", b"%sleep = add i64 0, 0"),
        (b"  call void @spawn(ptr %root)", b"  ; lost root"),
    ):
        assert ir.count(before) == 1
        for level in (0, 2):
            _, exe = compile_module(folder, "fault", ir.replace(before, after), level, env)
            assert run(exe, status=101, env=env) == (b"", b"T0012 at [0,0)\n")


def clock_faults(folder, env):
    src = folder / "clock.c100"
    src.write_text("""module jump;
async i32 answer(){
    u64 start=now_ticks();
    await sleep_ticks(7);
    #check(now_ticks()==start+7);
    return 42;
}
""")
    args = ["--async", "answer", "--print-result"]
    assert run(ZERO, "run", src, *args) == (b"42\n", b"")
    unit, _ = run(SEEDS[-1], "emit-llvm", src, *args, env=env)
    initial = b"@now = internal global i64 0"
    write = b"  store i64 %value, ptr @now\n"
    arm = b"  store i64 %wake, ptr %due\n"
    link = b"  store i64 %value, ptr @timers\n"
    resume = b"  call void @task_switch(ptr @driver, ptr %t)\n"
    status = b"i64 %status, i64 %before, i64 %after"
    assert unit.count(initial) == unit.count(write) == 1

    def check(text, expected, code):
        for level in (0, 2):
            module = text
            if level and env.get("C100_OPT"):
                module = command([env["C100_OPT"], "-passes=default<O2>", "-S", "-"], module)
            _, exe = compile_module(folder, "clock", module, level, env)
            assert run(exe, status=code, env=env) == expected, level

    # The final representable instant is valid. One more tick must trap.
    check(unit.replace(initial, b"@now = internal global i64 -8"), (b"42\n", b""), 0)
    trap = b"", b"T0012 at [0,0)\n"
    check(unit.replace(initial, b"@now = internal global i64 -7"), trap, 101)

    # Every corrupt turn must fail before publishing time. A sentinel
    # T0003 catches even a transient write followed by a later rejection.
    damaged = unit.replace(initial, b"@now = internal global i64 3")
    damaged = damaged.replace(write, write+b"  call void @guard(i1 false, i32 3, i32 0, i32 0)\n")
    for before, after in (
        (arm, b"  store i64 2, ptr %due\n"),
        (arm, b"  store i64 3, ptr %due\n"),
        (arm, b"  store i64 4294967299, ptr %due\n"),
        (link, link+b"  call void @task_set_link(i32 0, i64 %value, i64 %value)\n"),
        (resume, resume+b"  store i64 4, ptr @now\n"),
        (resume, resume+b"  store ptr %t, ptr @tail\n"),
        (status, status.replace(b"%status", b"2")),
        (status, status.replace(b"%status", b"-1")),
    ):
        assert damaged.count(before) == 1
        check(damaged.replace(before, after), trap, 101)


READER = """module bytes;
async i32 one(){
    match(await read_byte()){
        Some(b)=>{return cast<i32>(b);}
        None=>{return -1;}
    }
}
async i32 probe(){BODY}
"""


def lifecycle_faults(folder, env):
    src = folder/"turn.c100"
    src.write_text(READER.replace("BODY", """
    i32 a=await one();
    i32 b=await one();
    i32 end=await one();
    #check(a==0 && b==255 && end==-1);
    return 42;
"""))
    args = ["--async", "probe", "--input-hex", "00ff", "--print-result"]
    oracle = run(ZERO, "run", src, *args)
    assert oracle == (b"42\n", b"")
    unit, _ = run(SEEDS[-1], "emit-llvm", src, *args, env=env)
    for level in (0, 2):
        module = unit
        if level and env.get("C100_OPT"):
            module = command([env["C100_OPT"], "-passes=default<O2>", "-S", "-"], module)
        _, exe = compile_module(folder, "turn", module, level, env)
        assert run(exe, env=env) == oracle

    # A malformed activation or a broken script must stop the driver.
    # The one root mapping remains live until the process exits.
    unit, _ = run(SEEDS[-1], "emit-llvm", src, "--async", "one", "--input-hex", "ff",
                  "--print-result", env=env)
    transfer = b"define internal void @task_transfer(i32 %depth, i64 %item, i64 %target, i64 %words) {\n"
    assert unit.count(transfer) == 1
    # No child is involved. The root must detach both pointers before
    # transferring its result, even when the user result is nonzero.
    detached = transfer + (b"  %selected = load ptr, ptr @current\n"
                           b"  %context = load ptr, ptr @driver\n"
                           b"  %empty = icmp eq ptr %selected, null\n"
                           b"  %idle = icmp eq ptr %context, null\n"
                           b"  %clear = and i1 %empty, %idle\n"
                           b"  call void @require(i1 %clear)\n")
    for level in (0, 2):
        module = unit.replace(transfer, detached)
        if level and env.get("C100_OPT"):
            module = command([env["C100_OPT"], "-passes=default<O2>", "-S", "-"], module)
        _, exe = compile_module(folder, "retired", module, level, env)
        assert run(exe, env=env) == (b"255\n", b"")

    # Distinguish rejecting stale state before transfer (T0012) from
    # copying even a single word into the destination (T0003).
    unit = unit.replace(transfer, transfer+b"  call void @guard(i1 false, i32 3, i32 0, i32 0)\n")
    drive = next(line for line in unit.splitlines(keepends=True) if line.startswith(b"  %ok = call i1 @tasks11("))
    enter = b"  %ok = call i1 @roots62("
    stale = [(f"left-{queue}", drive, drive+f"  store i64 %item, ptr @{queue}\n".encode())
             for queue in ("ready", "tail", "timers", "readers", "notified")]
    spawn = b"  call void @spawn(ptr %root)\n"
    back = b"  call void @task_switch(ptr @driver, ptr %t)\n"
    finish = b"  %ok = call i1 @turns39("
    observer = shutil.which("strace")
    assert observer
    for name, before, after in (
        *stale,
        ("busy", enter, b"  store i64 %item, ptr @current\n"+enter),
        ("foreign-root", drive, drive+b"  store i64 0, ptr @current\n"),
        ("failed-detach", b"  store ptr null, ptr @current\n", b""),
        ("duplicate", spawn, spawn+spawn),
        ("claimed", spawn, b"  %bad = ptrtoint ptr %root to i64\n"
                           b"  call void @task_claim(i32 0, i64 %bad, i64 %bad)\n"+spawn),
        ("not-ready", b"store i32 1, ptr %state", b"store i32 0, ptr %state"),
        ("lost-selection", b"store i64 %item, ptr @current", b"store i64 0, ptr @current"),
        ("wrong-return", back, back+b"  store i64 0, ptr @current\n"),
        ("still-running", back, back+b"  call void @task_mark(i32 0, i64 %item, i64 2)\n"),
        ("consumed", back, back+b"  call void @task_mark(i32 0, i64 %item, i64 7)\n"),
        ("foreign-finish", finish, b"  store i64 0, ptr @current\n"+finish),
        ("already-done", finish, b"  call void @task_mark(i32 0, i64 %item, i64 5)\n"+finish),
        ("bad-position", b"@cursor = internal global i64 0", b"@cursor = internal global i64 2"),
        ("bad-data", b"  ret i64 %byte\n", b"  ret i64 256\n"),
    ):
        assert unit.count(before) == 1, name
        for level in (0, 2):
            module = unit.replace(before, after)
            if level and env.get("C100_OPT"):
                module = command([env["C100_OPT"], "-passes=default<O2>", "-S", "-"], module)
            _, exe = compile_module(folder, "invalid-turn", module, level, env)
            log = folder/"retire"
            result = run(observer, "-qq", "-e", "trace=munmap", "-o", log, exe, env=env, status=101)
            assert result == (b"", b"T0012 at [0,0)\n") and not log.read_bytes(), (name, level, result)


def handoff_faults(folder, env):
    # A sentinel T0003 makes a late rejection distinguishable from
    # trapping before the switch or returning to the user with bad state.
    src = folder/"park.c100"
    src.write_text(READER.replace("BODY", "await sleep_ticks(2);return 42;"))
    sleeper, _ = run(SEEDS[-1], "emit-llvm", src, "--async", "probe", env=env)
    reader, _ = run(SEEDS[-1], "emit-llvm", src, "--async", "one", "--stdin", env=env)
    handoff = (b"define internal void @task_handoff(i32 %depth, i64 %item) {\n"
               b"  %t = inttoptr i64 %item to ptr\n"
               b"  call void @task_switch(ptr %t, ptr @driver)\n")
    leave = b"  call void @require(i1 %ok)\n  ret void\n}\ndefine internal void @task_suspend"
    stop = b"  call void @guard(i1 false, i32 3, i32 0, i32 0)\n"
    enter = b"  %ok = call i1 @parks42("
    for name, unit, before, after, resumed in (
        ("wrong-active", sleeper, enter, b"  store i64 0, ptr @current\n"+enter, False),
        ("not-running", sleeper, enter, b"  call void @task_mark(i32 0, i64 %item, i64 1)\n"+enter, False),
        ("not-sleeping", sleeper, b"store i32 3, ptr %state", b"store i32 1, ptr %state", False),
        ("bad-reader", reader, b"@task_park(i64 %item, i64 6, i64 0)",
         b"@task_park(i64 %item, i64 6, i64 1)", False),
        ("lost-active", sleeper, handoff, handoff+b"  store i64 0, ptr @current\n", True),
        ("stale-state", sleeper, handoff, handoff+b"  call void @task_mark(i32 0, i64 %item, i64 3)\n", True),
    ):
        assert unit.count(before) == unit.count(leave) == unit.count(handoff) == 1, name
        broken = unit.replace(before, after)
        if resumed:
            broken = broken.replace(leave, leave.replace(b"  ret void", stop+b"  ret void"))
        else:
            broken = broken.replace(handoff, handoff.replace(b"  call void", stop+b"  call void"))
        for level in (0, 2):
            module = broken
            if level and env.get("C100_OPT"):
                module = command([env["C100_OPT"], "-passes=default<O2>", "-S", "-"], module)
            _, exe = compile_module(folder, "bad-park", module, level, env)
            result = run(exe, env=env, status=101)
            assert result == (b"", b"T0012 at [0,0)\n"), (name, level, result)


def descriptor_faults(folder, env):
    observer = shutil.which("strace")
    assert observer
    source, log, path = folder/"owner.c100", folder/"trace", folder/"file"
    path.write_bytes(b"*")
    failed = b"T0013 at [41,58)\n"
    bad_file = b"c100: expected a regular input file\n"
    bad_socket = b"c100: expected a connected TCP stream descriptor\n"

    def compile_reader(flag, body="return await one();", corrupt=None):
        source.write_text(READER.replace("BODY", body))
        ir, _ = run(SEEDS[-1], "emit-llvm", source, "--async", "probe", flag, env=env)
        if corrupt == "pending":
            # Simulate a wakeup without a matching notification token.
            point = b"  ret i64 %pending\n"
            assert ir.count(point) == 1
            ir = ir.replace(point, b"  ret i64 0\n")
        elif corrupt == "payload":
            # A malformed report cannot reach the result store, even
            # after a valid transfer. The sentinel must not execute.
            point = b"i64 %target, i64 %wide, ptr @input_deliver"
            entry = b"  %out = inttoptr i64 %destination to ptr\n"
            assert ir.count(point) == ir.count(entry) == 1
            ir = ir.replace(point, point.replace(b"%wide", b"256")).replace(
                entry, entry + b"  call void @guard(i1 false, i32 3, i32 0, i32 0)\n")
        elif corrupt == "repeat":
            point = b"  call void @finish_input()\n"
            assert ir.count(point) == 1
            ir = ir.replace(point, point * 2)
        else:
            assert corrupt is None
        if level and env.get("C100_OPT"):
            ir = command([env["C100_OPT"], "-passes=default<O2>", "-S", "-"], ir)
        return compile_module(folder, "owned", ir, level, env)[1]

    def trace(*args, data=b"", fds=(), faults=(), status=42, error=b""):
        calls = "open,fstat,fcntl,getsockopt,getpeername,close,poll,read,recvfrom,mmap"
        options = [observer, "-qq", "-o", log, "-e", "trace="+calls]
        for fault in faults:
            options.extend(["-e", f"inject={fault}:when=1"])
        # The exact number of polls assumes that stdin is already ready.
        # Preload these two-byte scripts before the first nonblocking poll.
        reader, writer = os.pipe()
        with os.fdopen(reader, "rb") as feed:
            with os.fdopen(writer, "wb") as script:
                script.write(data)
            result = subprocess.run([*options, *args], stdin=feed, pass_fds=fds,
                                    capture_output=True, timeout=15, env=env)
        text = log.read_text()
        assert (result.returncode, result.stdout, result.stderr) == (status, b"", error), (result, text)
        assert text.count("(INJECTED)") == len(faults), text
        # A failed open or duplicate owns nothing. Every successful one
        # must be released exactly once, even on an error during rollback.
        acquired = re.findall(r"^(?:open|fcntl)\(.*\) += (\d+)$", text, re.M)
        closed = re.findall(r"^close\((\d+)\)", text, re.M)
        assert closed == acquired and len(closed) <= 1, text
        assert all(str(fd) not in closed for fd in fds), text
        return text

    for level in (0, 2):
        app = compile_reader("--input-file")
        # Reject missing and excess positional arguments before opening a
        # path or scheduling any task. A flag-like single path is literal.
        for invalid in ((), (path, path)):
            text = trace(app, *invalid, status=2, error=bad_file)
            assert "open(" not in text and "mmap(" not in text
        (folder / "--input-file").write_bytes(b"*")
        result = subprocess.run([app, "--input-file"], cwd=folder, env=env,
                                capture_output=True, timeout=15)
        assert (result.returncode, result.stdout, result.stderr) == (42, b"", b"")
        # A file may occupy descriptor zero. Its ownership still comes
        # from open, while stdin below is borrowed.
        result = subprocess.run([app, path], preexec_fn=tasks.close_stdin,
                                capture_output=True, timeout=15, env=env)
        assert (result.returncode, result.stdout, result.stderr) == (42, b"", b"")
        for faults, status, error in (
            ((), 42, b""),
            (("open:error=EINTR",), 42, b""),
            (("open:error=EACCES",), 2, bad_file),
            (("fstat:error=EIO", "close:error=EINTR"), 2, bad_file),
            (("close:error=EIO",), 42, b""),
            (("mmap:error=ENOMEM",), 101, b"T0007 at [136,174)\n"),
            (("poll:error=EIO",), 101, failed),
            (("read:error=EIO", "close:error=EINTR"), 101, failed),
            (("read:retval=2",), 101, failed),
        ):
            text = trace(app, path, faults=faults, status=status, error=error)
            if status == 2:
                assert "mmap(" not in text and "read(" not in text
        trace(app, folder, status=2, error=bad_file)

        app = compile_reader("--input-file", corrupt="repeat")
        trace(app, path, faults=("close:error=EINTR",))
        app = compile_reader("--input-file", corrupt="payload")
        trace(app, path, faults=("close:error=EINTR",), status=101, error=failed)

        app = compile_reader("--input-tcp")
        # Even a prefix naming a valid socket must not reach fcntl
        # with a malformed pin, excess arguments, bad digits or overflow.
        with test_tcp.connection() as (reader, writer):
            fd = reader.fileno()
            token = str(fd)
            for malformed in ((), ("",), ("2",), ("0"+token,), ("+"+token,),
                              (token, "extra"), (token+"x",), (token+" ",),
                              (token.encode()+b"\xff",), ("2147483648",), ("9"*1024,)):
                text = trace(app, *malformed, fds=(fd,), status=2, error=bad_socket)
                assert "fcntl(" not in text and "mmap(" not in text
            pin = "4:7f000001:443"
            for malformed in ("", "4", "4:", "4:7f00001:443", "4:07f000001:443",
                              "4:7F000001:443", "5:7f000001:443", "6:7f000001:443",
                              "4:7f000001", "4:7f000001:", "4:7f000001:0443",
                              "4:7f000001:0", "4:7f000001:65536", "4:7f000001:111111",
                              "4:7f000001:+443", pin+" ", pin.encode()+b"\xff"):
                text = trace(app, token, malformed, fds=(fd,), status=2, error=bad_socket)
                assert "fcntl(" not in text and "mmap(" not in text
            for args in (("0"+token, pin), (token, pin, "extra")):
                text = trace(app, *args, fds=(fd,), status=2, error=bad_socket)
                assert "fcntl(" not in text and "mmap(" not in text

        for ip, address, other in (("127.0.0.1", "4:7f000001", "6:"+"0"*31+"1"),
                                   ("::1", "6:"+"0"*31+"1", "4:7f000001")):
            with test_tcp.connection(ip) as (reader, writer):
                fd = reader.fileno()
                port = writer.getsockname()[1]
                pin = f"{address}:{port}"
                writer.sendall(b"*!")
                reader.settimeout(5)
                # A failed pin must consume no bytes and release only the
                # duplicate, even for a close error. Check both halves of IPv6.
                for mismatch in (f"{address}:{port % 65535 + 1}", f"{other}:{port}",
                                 f"{address[:-1]}2:{port}", f"{address[:2]}f{address[3:]}:{port}"):
                    text = trace(app, str(fd), mismatch, fds=(fd,), status=2, error=bad_socket,
                                 faults=("close:error=EINTR",))
                    assert text.count("getpeername(") == 1 and "recvfrom(" not in text and "mmap(" not in text
                    assert reader.recv(1, socket.MSG_PEEK) == b"*"
                text = trace(app, str(fd), pin, fds=(fd,), status=2, error=bad_socket,
                             faults=("getpeername:error=ENOTCONN",))
                assert "recvfrom(" not in text and "mmap(" not in text
                text = trace(app, str(fd), pin, fds=(fd,))
                assert text.count("getpeername(") == 1 and "MSG_DONTWAIT" in text
                assert reader.recv(1) == b"!"

        for faults, status, error in (
            ((), 42, b""),
            (("fcntl:error=EMFILE",), 2, bad_socket),
            (("getsockopt:error=EIO",), 2, bad_socket),
            (("getpeername:error=ENOTCONN", "close:error=EINTR"), 2, bad_socket),
            (("poll:error=EINTR", "recvfrom:error=EAGAIN"), 42, b""),
            (("recvfrom:error=EIO",), 101, failed),
        ):
            with test_tcp.connection() as (reader, writer):
                fd = reader.fileno()
                writer.sendall(b"*!")
                text = trace(app, str(fd), fds=(fd,), faults=faults, status=status, error=error)
                reader.settimeout(5)
                assert reader.recv(1) == (b"!" if status == 42 else b"*")
                if status == 2:
                    assert "recvfrom(" not in text and "mmap(" not in text
                else:
                    assert "MSG_DONTWAIT" in text
                if "EAGAIN" in text:
                    assert text.count("poll(") == 3 and text.count("recvfrom(") == 2

        app = compile_reader("--stdin", """
    scope {
        auto first=spawn one();
        auto second=spawn one();
        i32 b=await second;
        i32 a=await first;
        #check(a==1 && b==2);
    }
    return 42;
""")
        # The second waiter must stay behind a reader that lost readiness.
        text = trace(app, data=b"\1\2", faults=("read:error=EAGAIN",))
        assert text.count("read(") == 3 and "close(" not in text
        text = trace(app, data=b"\1\2", faults=("read:error=EINTR",))
        assert text.count("read(") == 3 and text.count("poll(") == 2

        app = compile_reader("--stdin", """
    scope {
        auto first=spawn one();
        await yield_now();
        request_cancel(first);
        i32 a=await first;
        #check(a==-1);
    }
    return await one();
""")
        # Already notified but cancelled before dispatch. The next reader
        # still sees the first byte, and stdin remains borrowed.
        text = trace(app, data=b"*")
        assert text.count("read(") == 1 and text.count("poll(") == 2 and "close(" not in text
        app = compile_reader("--stdin", """
    i32 a=await one();
    i32 b=await one();
    #check(a==-1 && b==-1);
    return 42;
""")
        text = trace(app)
        assert text.count("read(") == 1 and text.count("poll(") == 1
        app = compile_reader("--stdin", corrupt="pending")
        text = trace(app, data=b"*", status=101, error=b"T0012 at [0,0)\n")
        assert "read(" not in text


def mapping_faults(folder, env):
    # Distinct root and child spans. On an error the process exits at the
    # original guard. A failed child must never release the parent's stack.
    src, exe, log = folder / "frames.c100", folder / "frames", folder / "syscalls"
    src.write_text("module frames;\nasync i32 child(){await yield_now();return 42;}\n"
                   "async i32 answer(){return await child();}\n")
    observer = shutil.which("strace")
    assert observer
    root, child, release = b"T0007 at [63,104)\n", b"T0007 at [15,62)\n", b"T0007 at [0,0)\n"
    for level in ("0", "2"):
        run(SEEDS[-1], "build", src, "--native", "--async", "answer", "--print-result",
            "--opt", level, "-o", exe, env=env)
        for faults, trap, order in (
            ([], b"", "MPMPRR"),
            (["mmap:1"], root, "M"),
            # Zero is a successful mapping, but unusable as a handle.
            # Pair the synthetic address with a simulated unmap so we
            # never release the executable's own low address range.
            (["mmap:1:zero", "munmap:1:zero"], root, "MR"),
            (["mmap:1:zero", "munmap:1"], root, "MR"),
            (["mmap:2:zero", "munmap:1:zero"], child, "MPMR"),
            (["mmap:2:zero", "munmap:1"], child, "MPMR"),
            # Successful protection of a misaligned handle must not publish a
            # frame. Simulate every operation on the synthetic mapping.
            (["mmap:1:odd", "mprotect:1:zero", "munmap:1:zero"], root, "MPR"),
            (["mmap:2:odd", "mprotect:2:zero", "munmap:1"], child, "MPMPR"),
            (["mprotect:1"], root, "MPR"),
            (["mprotect:1", "munmap:1"], root, "MPR"),
            (["mmap:2"], child, "MPM"),
            (["mprotect:2"], child, "MPMPR"),
            (["mprotect:2", "munmap:1"], child, "MPMPR"),
            (["munmap:1"], release, "MPMPR"),
            (["munmap:2"], release, "MPMPRR"),
        ):
            args = [observer, "-qq", "-o", log, "-e", "trace=mmap,mprotect,munmap"]
            actions = {"": "error=ENOMEM", "zero": "retval=0", "odd": "retval=8193"}
            for fault in faults:
                call, when, *value = fault.split(":")
                action = actions[value[0] if value else ""]
                args.extend(["-e", f"inject={call}:{action}:when={when}"])
            result = run(*args, exe, status=101 if faults else 0, env=env)
            assert result == (b"" if faults else b"42\n", trap), (faults, result)
            trace = log.read_text()
            assert trace.count("(INJECTED)") == len(faults), trace
            lines = trace.splitlines()
            assert len(lines) == len(order), trace
            mappings = []
            for op, line in zip(order, lines):
                if op == "M":
                    assert line.startswith("mmap(NULL, 8527872, PROT_READ|PROT_WRITE, "), line
                    if "(INJECTED)" not in line:
                        addr = line.split(" = ")[-1]
                        assert re.fullmatch("0x[0-9a-f]+", addr) and addr not in mappings
                        mappings.append(addr)
                    elif re.search(r"= (?:NULL|0) \(INJECTED\)", line):
                        mappings.append("NULL")
                    elif "= 0x2001 (INJECTED)" in line:
                        mappings.append("0x2001")
                elif op == "P":
                    assert line.startswith(f"mprotect({mappings[-1]}, 4096, PROT_NONE)"), line
                else:
                    assert line.startswith(f"munmap({mappings.pop()}, 8527872)"), line

    # Corrupt only the retiring child handle. Reject it before computing a
    # release address. Simulate any unexpected munmap so a regression cannot
    # unmap process memory during this check.
    unit, _ = run(SEEDS[-1], "emit-llvm", src, "--async", "answer", "--print-result", env=env)
    call = b"@fiber174(i32 0, i64 %item,"
    assert unit.count(call) == 1
    for level in (0, 2):
        broken = unit.replace(call, b"@fiber174(i32 0, i64 8392704,")
        if level and env.get("C100_OPT"):
            broken = command([env["C100_OPT"], "-passes=default<O2>", "-S", "-"], broken)
        _, exe = compile_module(folder, "bad-retire", broken, level, env)
        result = run(observer, "-qq", "-o", log, "-e", "trace=munmap",
                     "-e", "inject=munmap:error=ENOMEM", exe, status=101, env=env)
        assert result == (b"", release) and not log.read_bytes(), (level, result, log.read_text())


def rejection(folder, env):
    src, out = folder / "bad.c100", folder / "preserved"
    out.write_bytes(b"previous")
    blocked = dict(env, C100_LLC="/missing/llc", C100_LD="/missing/ld")
    for code, source in [
        ("E0500", "module bad;" + tasks.UNJOINED),
        ("E0500", "module bad;async i32 child(){return 1;}async i32 test(){scope{"
                  "auto j=spawn child();auto first=await j;return first+await j;}}"),
        ("E0400", "module bad;async bool test(){return true;}"),
        ("E0600", "module bad;#noalloc async i32 test(){return await test();}"),
        ("E0200", "module bad;async i32 test(){" +
         "".join(f"auto a{i}=test();" for i in range(31)) + "return 0;}"),
        *(("E0500", expressions.PREFIX+"async i32 test(){"+body+"}")
          for body in expressions.LIFETIMES),
    ]:
        src.write_text(source)
        for args in (("build", src, "--native", "-o", out), ("emit-llvm", src)):
            raw, errors = run(SEEDS[-1], *args, "--async", "test", env=blocked, status=1)
            assert not raw and code.encode() in errors, (source, errors)
            assert out.read_bytes() == b"previous"
    src.write_text(tasks.CONTEXT)
    for args in (("--input-hex", "xy"), ("--input-hex", "00"*32769),
                 ("--input-file", "--stdin"), ("--input-tcp", "--print-result")):
        run(SEEDS[-1], "build", src, "--native", "--async", "answer", *args,
            "-o", out, env=blocked, status=2)
        assert out.read_bytes() == b"previous"
    for entry, expected in (([], 42), (["--async", "answer"], 21)):
        run(SEEDS[-1], "build", src, "--native", *entry, "-o", out, env=env)
        run(out, status=expected, env=env)


def descriptor_cases():
    readers = """module pulse;
async i32 consume(i32 count,i32 expected){
    i32 i=0;
    while(i<count){
        match(await read_byte()){
            Some(x)=>{#check(cast<i32>(x)==expected);}
            None=>{return -1;}
        }
        i=i+1;
    }
    return i;
}
async i32 probe(){BODY}
"""
    yield "single", readers.replace("BODY", """
    i32 n=await consume(16384,42);
    #check(n==16384);
    return 42;
"""), b"*" * 16384, 16384
    yield "pair", readers.replace("BODY", """
    scope {
        auto first=spawn consume(8192,1);
        auto second=spawn consume(8192,2);
        i32 b=await second;
        i32 a=await first;
        #check(a==8192 && b==8192);
    }
    return 42;
"""), b"\1\2" * 8192, 16384
    yield "cancel", READER.replace("BODY", """
    i32 i=0;
    while(i<1024){
        scope {
            auto first=spawn one();
            await yield_now();
            request_cancel(first);
            i32 skipped=await first;
            #check(skipped==-1);
        }
        match(await read_byte()){
            Some(x)=>{#check(x==42);}
            None=>{return -1;}
        }
        i=i+1;
    }
    return 42;
"""), b"*" * 1024, 1024


def scheduler_cases():
    cases = []
    count = 2000000
    for name, action in (("yield", "yield_now()"), ("sleep", "sleep_ticks(3)")):
        program = f"""module pulse;
async i32 probe(){{
    i32 i=0;
    while(i<{count}){{await {action};i=i+1;}}
    #check(i=={count});
    return 42;
}}
"""
        cases.append((name, program, b"", count))
    data = bytes((113*i+5) % 256 for i in range(1024))
    left, right, _ = test_task_fifo.model(data)
    cases.append(("fifo", test_task_fifo.body.replace("LEFT", str(left)).replace("RIGHT", str(right)), data, 512))
    return cases


def benchmark(folder, env, compilers, *, descriptors=False):
    """Optional paired measurements, using uninstrumented standalone compilers."""
    def child_ns():
        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        return round((usage.ru_utime + usage.ru_stime) * 1e9)

    cases = descriptor_cases() if descriptors else scheduler_cases()
    for name, source, data, size in cases:
        pair, args = [], []
        if descriptors:
            path = folder/"bytes"
            path.write_bytes(data)
            args.append(path)
        for index, compiler in enumerate(compilers):
            flags = ["--async", "probe"]
            if descriptors:
                flags.append("--input-file")
            elif data:
                flags.extend(["--input-hex", data.hex()])
            unit = command([compiler.resolve(strict=True), *flags], source.encode())
            module = command([env["C100_OPT"], "-passes=default<O2>", "-S", "-"], unit)
            _, exe = compile_module(folder, f"{name}-{index}", module, 2, env)
            pair.append(exe)
        times, cpu = [[], []], [[], []]
        for trial in range(-2, 31):
            for index in (trial % 2, 1 - trial % 2):
                before = child_ns()
                start = time.perf_counter_ns()
                result = run(pair[index], *args, status=42, env=env)
                elapsed = time.perf_counter_ns() - start
                assert result == (b"", b"")
                if trial >= 0:
                    times[index].append(elapsed / size)
                    cpu[index].append((child_ns() - before) / size)
        for label, samples in (("wall", times), ("CPU", cpu)):
            print(name, label, "ns/op", samples, flush=True)
            print(name, label, "medians", [statistics.median(t) for t in samples],
                  "median paired ratio", statistics.median(b/a for a, b in zip(*samples)), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--benchmark-input", nargs=2, type=Path, metavar=("OLD", "NEW"))
    group.add_argument("--benchmark", nargs=2, type=Path, metavar=("OLD", "NEW"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="direct tasks ") as tmp:
        if args.benchmark_input:
            return benchmark(Path(tmp), tool_env(), args.benchmark_input, descriptors=True)
        if args.benchmark:
            return benchmark(Path(tmp), tool_env(), args.benchmark)
        ordered_turns(Path(tmp), tool_env())
        join_checks(Path(tmp), tool_env())
        lifecycle_faults(Path(tmp), tool_env())
        handoff_faults(Path(tmp), tool_env())
        scheduler_faults(Path(tmp), tool_env())
        clock_faults(Path(tmp), tool_env())
        descriptor_faults(Path(tmp), tool_env())
        mapping_faults(Path(tmp), tool_env())
        rejection(Path(tmp), tool_env())
        descriptors(Path(tmp), tool_env())
        differential(Path(tmp), tool_env())
    print("Direct LLVM task values, scheduling, cancellation and traps passed")


if __name__ == "__main__":
    main()
