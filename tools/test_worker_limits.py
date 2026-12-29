"""Check worker budget decisions and observe the kernel workers they select."""
import argparse
import json
import os
import signal
from pathlib import Path
import re
import shutil
import subprocess
import struct
import sys
import tempfile

from test_seed_native import BUILD, ROOT, ZERO, run, tool_env
from test_seed_stream import command, compile_module

sys.path.insert(0, str(ROOT / "bench"))
import worker_limits as w


def policy_vectors():
    # Count, request, logical lanes, reason and changed observations.
    top = (1 << 64) - 1
    cases = [
        (0, 0, 0, "Invalid", dict(serial=True)),
        (0, 17, 0, "Invalid", {}),
        (65537, 16, 0, "Invalid", {}),
        (0, 16, 0, "Empty", dict(serial=True)),
        (1, 16, 1, "Length", {}),
        (3, 16, 3, "Length", {}),
        (17, 3, 3, "Requested", {}),
        (17, 16, 1, "Serial", dict(serial=True)),
        (17, 16, 8, "Online", dict(affinity=top)),
        (17, 16, 6, "Affinity", {}),
        (17, 16, 1, "Quota", dict(quota=1)),
        (17, 16, 3, "Quota", dict(quota=399999)),
        (17, 16, 4, "Quota", dict(quota=400000)),
        (17, 16, 2, "User", dict(user=2)),
        (17, 16, 2, "Shared", dict(user=5, callers=2)),
        (17, 16, 3, "Shared", dict(callers=2)),
        (17, 16, 1, "Shared", dict(callers=top)),
        (17, 4, 4, "Requested", dict(online=32, affinity=24, callers=3,
                                     quota=0, unlimited=True)),
        (65536, 16, 16, "Requested", dict(online=top, affinity=top, quota=top,
                                         period=1, user=top)),
        (65536, 16, 1, "Quota", dict(quota=top, period=top)),
    ]
    for name in ("online", "affinity", "user", "callers", "period", "quota"):
        cases.append((9, 3, 1, "Missing", {name: 0}))
    cases.append((9, 3, 1, "Missing", dict(unlimited=True)))
    lines = ["""module demo;import std.workers;
#pure #terminates i32 copy(i32 x){return x;}
void indexed(workers.Limits facts){
    i32[5] input=[1,2,3,4,5];
    i32[5] output=[0,0,0,0,0];
    auto choice=workers.plan_grain(input.len,8,facts,2);
    usize lanes=choice.width;
    #check(lanes==2 && choice.reason==workers.Reason.Grain);
    parallel for (k in input, lanes) { output[k]=copy(input[k]); }
    #check(output[0]==1 && output[1]==2 && output[2]==3 && output[3]==4 && output[4]==5);
}
void grains(workers.Limits facts){"""]
    for i, (n, request, minimum, width, active, reason) in enumerate((
            (0, 17, top, 17, 0, "Invalid"), (0, 3, top, 1, 0, "Empty"),
            (3, 3, 2, 1, 1, "Grain"), (4, 3, 2, 2, 2, "Grain"),
            (5, 3, 2, 2, 2, "Grain"), (6, 3, 2, 3, 3, "Requested"),
            (65536, 16, top, 1, 1, "Grain"), (65536, 1, 8, 1, 1, "Requested"),
            (65536, 16, 0, 9, 9, "Affinity"), (65536, 16, 1, 9, 9, "Affinity"))):
        lines.append(f"auto g{i}=workers.plan_grain({n},{request},facts,{minimum});"
                     f"#check(g{i}.width=={width} && g{i}.active=={active} && "
                     f"g{i}.reason==workers.Reason.{reason});")
    lines.append("} i32 main(){")
    lines.append("u8[5] cg=[48,58,58,47,10];u8[5] raw=[109,97,120,32,49];u8[2] bits=[255,1];"
                 "auto sampled=workers.linux_limits(view(cg,0,5),view(raw,0,5),view(bits,0,2),12,16,1,false);"
                 "indexed(sampled);grains(sampled);auto allowed=workers.plan(100,16,sampled);"
                 "#check(allowed.width==9 && allowed.reason==workers.Reason.Affinity);")
    for i, (count, request, active, reason, changes) in enumerate(cases):
        facts = dict(online=8, affinity=6, quota=800000, period=100000, unlimited=False,
                     user=16, callers=1, serial=False)
        facts.update(changes)
        width = request if reason == "Invalid" else active or 1
        lines.append(f"auto p{i}=workers.plan({count},{request},workers.{w.limits(**facts)});")
        lines.append(f"#check(p{i}.active=={active} && p{i}.width=={width} && "
                     f"p{i}.reason==workers.Reason.{reason});")
    return ("\n".join(lines) + "\nreturn 42;}").encode()


def linux_vectors():
    root = b"0::/\n"
    mask = [0, 2, 5, 7, 8, 63, 67]
    top = b"18446744073709551615"
    cases = [
        (root, mask, b"max 100000\n", 7),
        (root, mask, b"399999 100000", 3),
        (root, mask, b"400000 100000\n", 4),
        (root, mask, b"1 100000", 1),
        (root, mask, top + b" " + top + b"\n", 1),
        (root, mask, top + b" 1", 7),
        (root, list(range(16)), b"max 1", 8),
        (root, [], b"max 1", 1),
        (root, [65536], b"max 1", 1),
        (b"0::/child\n", mask, b"max 1", 1),
        (b"0::/", mask, b"max 1", 1),
        (b"", mask, b"max 1", 1),
    ]
    for raw in (b"", b" ", b"max", b"max 01", b"max 0", b"0 10", b"-1 4", b"20 2\n\n",
                b"max 2\nmax 1", b"10\t2", b"3 4 trailing", b" 4 1", b"02 1", b"2  1",
                b"18446744073709551616 1", b"1 18446744073709551616", b"max 1\0", b"\xff 3"):
        cases.append((root, mask, raw, 1))
    functions, calls = [], []
    for i, (group, cpus, raw, active) in enumerate(cases):
        setup, _ = w.snapshot_source((8, cpus, group, raw), 16, 1, False)
        functions.append(f"void observe{i}(){{{setup}\n"
                         "auto decision=plan(32,16,observed);\n"
                         f"#check(decision.active=={active} && decision.width=={active});}}")
        calls.append(f"observe{i}();")
    return w.stream_policy() + ("\n".join(functions) + "\ni32 main(){" +
                                    "".join(calls) + "return 42;}\n").encode()


def maps(invalid=False):
    src = w.stream_policy() + b"""
#pure #terminates u32 copy(u32 x){return x;}
#pure #terminates Option<u32> cancel(u32 x) #requires(x!=6) {
    if(x==2){return None;}
    return Some(x);
}
i32 main(){
    u8[5] group=[48,58,58,47,10];
    u8[1] affinity=[127];
    u32[7] input=[1,2,3,4,5,6,7];
    u32[7] output=[0,0,0,0,0,0,0];
"""
    # Width changes between calls, with the second map running locally.
    for i, quota in enumerate([399, 90, 400] if not invalid else [100]):
        n, requested = (0, 17) if invalid else (7, 7)
        data = f"{quota} 100\n".encode()
        cells = ",".join(map(str, data))
        src += f"""    u8[{len(data)}] raw{i}=[{cells}];
    auto limits{i}=linux_limits(view(group,0,5),view(raw{i},0,{len(data)}),view(affinity,0,1),8,8,1,{str(invalid).lower()});
    auto p{i}=plan_grain({n},{requested},limits{i},1);
    parallel_map(view(input,0,{n}),view_mut(output,0,{n}),copy,p{i}.width);
    #check(output[0]==1 && output[6]==7);
    output[0]=0;
""".encode()
    if not invalid:
        # An earlier cancellation must beat a later worker's precondition
        # failure, with no staged element committed.
        src += b"""
    auto local=plan_grain(7,7,limits2,4);
    auto pair=plan_grain(7,7,limits2,3);
    #check(local.width==1 && pair.width==2 && pair.reason==Reason.Grain);
    parallel_map(input,output,copy,local.width);
    #check(output[0]==1 && output[6]==7);
    output[0]=0;
    parallel_map(input,output,copy,pair.width);
    #check(output[0]==1 && output[6]==7);
    output[0]=0;
    // Reuse two quota observations and the minimum-work cap. The
    // isolated backend must launch exactly 3 + 0 + 2 additional jobs.
    usize lanes=p0.width;
    #check(lanes==3 && p1.width==1);
    parallel for (k in input,lanes){output[k]=copy(input[k]);}
    #check(output[0]==1);
    output[0]=0;
    lanes=p1.width;
    parallel for (k in input,lanes){output[k]=copy(input[k]);}
    #check(output[0]==1);
    output[0]=0;
    lanes=pair.width;
    parallel for (k in input,lanes){output[k]=copy(input[k]);}
    #check(output[0]==1);
    output[0]=0;
    match(parallel_try_map(view(input,0,7),view_mut(output,0,7),cancel,p2.width)){
        Ok(count)=>{return 1;}
        Err(index)=>{#check(index==1);}
    }
    #check(output[0]==0 && output[6]==7);
"""
    return src + b"return 42;}\n"


def trace_workers(folder, exe, backend, expected, output):
    trace = folder / "workers.log"
    p = subprocess.run(["strace", "-qq", "-e", "trace=clone,clone3,fork,wait4,open,openat,sched_getaffinity",
                        "-o", trace, exe], capture_output=True, timeout=30)
    assert (p.returncode, p.stdout, p.stderr) == (0, output, b""), p
    calls = trace.read_text()
    assert not re.search(r"^(open|openat|sched_getaffinity)\(", calls, re.M), calls
    threads = re.findall(r"^clone\(.*CLONE_VM.*CLONE_THREAD.* = [0-9]+$", calls, re.M)
    forks = re.findall(r"^fork\(\)\s+= [0-9]+$", calls, re.M)
    assert (len(threads), len(forks)) == ((expected, 0) if backend == "threads"
                                          else (0, expected)), calls[:1000]
    assert "clone3(" not in calls and calls.count("clone(") == len(threads)


def bind_pair(unit, start, end):
    # Accept exactly the checked two-store, non-cancellable i32 pair.
    calls = re.findall(rb"^%x\d+ = call i64 @batch\(i32 %next, ptr @job\d+,.+$", unit, re.M)
    call, = [c for c in calls if c.endswith(f", i32 {start}, i32 {end})".encode())]
    args = call.split(b"@batch(")[1][:-1].split(b", ")
    assert args[6:9] == [b"i1 false"] * 3 and args[-2:] == [f"i32 {start}".encode(), f"i32 {end}".encode()]
    branch = b"%commit = call i1 @cpuBatch(" + b", ".join(args[:3] + args[4:5] + args[6:8] + args[-2:]) + b")"
    body = unit.split(call)[1].split(b" = call i1 @cancelled()", 1)[0].rsplit(b"\n", 1)[0]
    assert body.count(b"store i32 ") == 2 and b"call " not in body and b"br " not in body
    return unit.replace(call + body, branch + b"\nbr i1 %commit, label %publish, label %joined\npublish:"
                        + body + b"\nbr label %joined\njoined:")


def bind_events(unit, mode):
    poll = b"define internal i1 @task_poll(i32 %depth, i64 %item) {"
    drive = b"%result = call i32 @drive(ptr %root)"
    for old, new in (
        (poll, poll + b"\n  %lastTurn = load i64, ptr @turn\n  %nextTurn = add i64 %lastTurn, 1"
                      b"\n  store i64 %nextTurn, ptr @turn"),
        (drive, drive + b"\n  call void @" + mode + b"Done()"),
        (b"ptr @input_poll,", b"ptr @" + mode + b"Input,"),
        (b"ptr @input_receive,", b"ptr @" + mode + b"Receive,"),
        (b"ptr @cpuProbe,", b"ptr @" + mode + b"Jobs,"),
    ):
        assert unit.count(old) == 1
        unit = unit.replace(old, new)
    return unit


def replay_events(folder, unit, events, turns, level, tools, threads=False):
    """Offline scheduler, real checked workers, no physical launch or stdin."""
    assert 0 < len(events) <= 512
    unit = bind_events(unit, b"script")
    batch, = [line for line in unit.splitlines() if line.startswith(b"  %done = call i64 @batch(")]
    serial = batch.replace(b"i64 2, i32 %a", b"i64 1, i32 %a")
    assert batch != serial
    park = b"@scriptTeam()" if threads else b"@cpuWait(i32 0)"
    unit = unit.replace(batch, b"  call void " + park + b"\n" + serial)
    # The explicit await in the thread profile shifts the fixture's
    # checked policy by one token. Never select an arbitrary unary job.
    policy = b"@f354" if threads else b"@f353"
    checked = unit.split(b"define internal i32 " + policy + b"(", 1)[1].split(b"\n}", 1)[0]
    assert b"or i32 0, 8192" in checked
    unit += (ROOT / "tests/parallel/cpu_replay.ll").read_bytes().replace(
        b"COUNT", str(len(events)).encode()).replace(b"STEPS", str(turns).encode()).replace(b"@f353", policy)

    def compile_events(sequence):
        rows = [f"[4 x i64] [i64 {s}, i64 {t}, i64 {f}, i64 {v}]" for s, t, f, v in sequence]
        table = f"@events = private constant [{len(rows)} x [4 x i64]] [{', '.join(rows)}]\n"
        return compile_module(folder, "offline", unit + table.encode(), level, tools)[1]

    exe = compile_events(events)
    run(exe, status=42)
    if shutil.which("strace"):
        _, calls = run("strace", "-qq", "-e", "trace=poll,read,clone,clone3,fork,socketpair,futex", exe, status=42)
        assert not calls, calls
    # An impossible wake mask must not unpark the owner or reader.
    bad = list(events)
    i = next(i for i, e in enumerate(bad) if e[2] & 1)
    bad[i] = (*bad[i][:3], 4)
    assert run(compile_events(bad), status=101)[1] == b"T0012 at [0,0)\n"
    if threads:
        # Reusing a completion at another virtual tick is invalid even
        # if its owner, mask and place in the sequence still agree.
        stale = list(events)
        last = max(i for i, e in enumerate(events) if e[2] & 1 and e[3] & 1)
        step, tick, flags, ready = stale[last]
        stale[last] = (step, tick+1, flags, ready)
        assert run(compile_events(stale), status=101)[1] == b"T0012 at [0,0)\n"


def capture_team(folder, live, offline, ports, level, tools):
    """Record actual thread launches, reader wakes and cancellation drain."""
    live = bind_events(live, b"capture") + (ROOT / "tests/parallel/cpu_capture.ll").read_bytes()
    _, exe = compile_module(folder, "capture", live, level, tools)
    p = subprocess.run([exe], stdin=ports[0], stdout=ports[1], pass_fds=ports[2:],
                       stderr=subprocess.PIPE, timeout=30)
    assert p.returncode == 42, p.stderr[:200]
    events = list(struct.iter_unpack("<4Q", p.stderr))
    steps, tick, kind, status = events.pop()
    assert (tick, kind, status) == (14, 0, 0)
    assert [e[3] for e in events if e[2] == 8] == [65] * 4
    assert sum(e[3] & 1 for e in events if e[2] != 8) == 6
    replay_events(folder, offline, events, steps, level, tools, threads=True)


def awaited_pairs(folder, stream, tools, observe):
    """No test bridge, IR rewriting, injected scheduler or host calls."""
    source = (ROOT / "tests/parallel/cpu_await.c100").read_bytes()
    args = [stream, "--threads", "--async", "run"]
    site = source[source.index(b"await parallel"):source.index(b"}", source.index(b"await parallel")) + 1]

    def reject(text, code, marker=None, cli=args):
        error = command(cli, text, 1)
        if marker is None:
            assert error.startswith(code + b" at ["), error
        else:
            at = text.index(marker)
            assert error.startswith(code + f" at [{at},{at + len(marker)})\n".encode()), error
        return error

    reject(source, b"E0600", site, [stream, "--async", "run"])
    reject(source.replace(b"async i32 solve", b"i32 solve"), b"E0400", site)
    reject(source.replace(b", suspend", b""), b"E0600")
    for bound in (b"#noblock", b"#noalloc"):
        reject(source.replace(b"#effects", bound + b" #effects"), b"E0600")
    reject(source.replace(b"right = add_ten", b"left = add_ten"), b"E0400")
    reject(source.replace(b"left = next_value", b"b = next_value"), b"E0400")
    reject(source.replace(b"#pure ", b"", 1), b"E0400")
    reject(source.replace(b"next_value(a)", b"next_value(a+1)"), b"E0100")
    for before, after in (
        (b"auto p=alloc(9);", b"free(p);"),
        (b"arena region {", b"}"),
        (b"auto p=&a;", b"#check(*p==21);"),
        (b"i32[1] data=[1];auto p=view(data,0,1);", b"#check(p[0]==1);"),
        (b"i32[1] data=[1];auto p=view_mut(data,0,1);", b"p[0]=2;"),
        (b"i32[1] data=[1];auto p=view(data,0,1);while(a>0){#check(p[0]==1);", b"a=a-1;}"),
    ):
        reject(source.replace(site, before + site + after), b"E0500", site)
    reject(source.replace(site, b"auto p=&left;" + site + b"#check(*p==96);"), b"E0500")
    # Fifteen parameters of 256 cells and one of 252, counted twice.
    # Four locals and four private pair cells fill the 8192-cell frame.
    params = b",".join(f"u8[256] z{i}".encode() for i in range(15))
    wide = (source.split(b"#effects")[0] + b"async void wide(" + params + b",u8[252] last){"
            b"i32 left=1;i32 right=2;i32 a=1;i32 b=2;" + site + b"}async i32 run(){return 0;}")
    assert b"call i1 @cpuBatch(" in command(args, wide)
    assert b"requested 8194" in reject(wide.replace(b"[252]", b"[253]"), b"E0200", site)

    # A sibling's existing task handle can cross a CPU suspension, and
    # must still be consumed exactly once on this return path.
    handles = source.split(b"#effects")[0] + b"""
async i32 clock(){await sleep_ticks(2);return 3;}
async i32 run(){
    scope {
        auto timer=spawn clock();
        i32 a=21;i32 b=7;
        i32 left=1;i32 right=2;
        await parallel { left=next_value(a); right=add_ten(b); }
        i32 now=await timer;
        return left+right+now;
    }
}
"""
    reject(handles.replace(b"await timer", b"3"), b"E0500", b"return left+right+now;")
    reject(handles.replace(b"return left", b"i32 again=await timer;return left"), b"E0500")
    sibling = command(args, handles)
    live = command(args, source)
    failed = command(args, source.replace(b"spawn solve(21, 10)", b"spawn solve(100, 99)"))
    first = source.index(b"#requires")
    trap = f"T0004 at [{first},{first+len(b'#requires(n < 100)')})\n".encode()
    packed = command(args, b"""module packed;
#pure #terminates u8 scale(bool b){if(b){return 255;}return 42;}
#pure #terminates bool flip(u8 b){return b==42;}
async i32 run(){
    bool a=true;bool b=false;u8 x=0;u8 y=0;
    auto p=&a;#check(*p);
    await parallel { x=scale(a); y=scale(b); }
    #check(x==255 && y==42);
    await parallel { a=flip(x); b=flip(y); }
    #check(!a && b);
    return 42;
}
""")
    for level in (0, 2):
        for program, count in ((live, 2), (packed, 2), (sibling, 1)):
            _, exe = compile_module(folder, "joined", program, level, tools)
            observe(exe, 42, 0, threads=2, cpu=True, pairs=count)
        # Cancellation suppresses successful publication only. The
        # lower-index worker's checked trap must still win after drain.
        _, exe = compile_module(folder, "cancelled-failure", failed, level, tools)
        observe(exe, 101, 0, threads=2, cpu=True, diagnostic=trap)


def scheduler_replay(folder, stream, tools, observe):
    """Compile a real cancellation and reuse run in both trace profiles."""
    source = (ROOT / "tests/parallel/cpu_await.c100").read_bytes()
    pair = source.index(b"await parallel")
    end = source.index(b"}",pair)+1
    record = [stream,"--threads-record","--async","run"]
    replay = [stream,"--threads-replay","--async","run"]
    ordinary = command([stream,"--threads","--async","run"],source)
    assert b"@traceStep(" not in ordinary
    for args in (record,replay):
        for extra in (["--stdin"],["--input-file"],["--print-result"],["--input-hex","00"]):
            assert not command([*args,*extra],source,2)
        assert command(args,source.replace(b"await parallel",b"parallel"),1).startswith(b"E0600 at ")
        assert command(args,b"module empty;async i32 run(){return 0;}",1).startswith(b"E0600 at ")
    live = command(record,source)
    offline = command(replay,source)
    trap = b"T0012 at [0,0)\n"
    magic = int.from_bytes(b"C10JOBS1","little")
    for level in (0,2):
        _, capture = compile_module(folder,"capture-jobs",live,level,tools)
        _, script = compile_module(folder,f"replay-jobs-{level}",offline,level,tools)
        calls = folder/"timeline.trace"

        def traced(exe, data=b"", fault=None):
            cmd = ["strace","-qq","-o",calls,"-e","trace=clone,clone3,fork,futex,poll,read,write,munmap"]
            if fault:
                cmd += ["-e","inject="+fault]
            proc = subprocess.run([*cmd,exe],input=data,capture_output=True,timeout=30)
            assert (proc.returncode,proc.stderr)==(42,b""),proc
            return proc.stdout, calls.read_text()

        raw, log = traced(capture)
        assert log.count("CLONE_THREAD")==2 and "fork(" not in log and "read(" not in log,log
        assert log.rindex("munmap(") < log.index("write(1,"),log
        events = list(struct.iter_unpack("<7Q",raw))
        assert len(events)<=4096 and [e[0] for e in events]==list(range(len(events)))
        assert events[0][1:4]==(0,0,0) and events[0][6]==magic
        assert events[-1][1:]==(8,0,7,3,6,42)
        assert [e[2] for e in events if e[1]==1]==[1,2,3]
        assert [e[2:5] for e in events if e[1]==4]==[(2,7,1)]
        assert [e[4] for e in events if e[1]==6 and e[6]==1]==[1,2,3,4,5,6]
        assert [e[2:] for e in events if e[1]==7]==[(2,7,pair,end,1),(3,7,pair,end,0)]
        # Replay re-enters the same checked task bodies, including the
        # sentinel and cancellation assertions in the source. No worker
        # syscall or application input can be used to repair a mismatch.
        output, log = traced(script,raw,"read:error=EINTR:when=1")
        assert not output and "(INJECTED)" in log and "read(0," in log,log
        assert not re.search(r"clone3?\(|fork\(|poll\(|futex\(|write\(",log),log
        if level==0:
            first_trace, first_script = raw, script
        else:
            # A logical event never depends on physical code addresses.
            assert not command([script],first_trace,42)
            assert not command([first_script],raw,42)
        blocked = next(e for e in events if e[1]==6 and e[5])
        deferred = bytearray(raw)
        deferred[56*blocked[0]+48] = 0
        for bad in (b"",raw[:-1],raw[:-56],raw+raw[-56:],raw+b"X",b"x"*229377,deferred):
            assert command([script],bad,101)==trap
        for kind,field in ((0,4),(0,5),(0,6),(1,2),(2,3),(2,4),(3,5),(4,4),
                           (5,4),(6,0),(6,4),(6,6),(7,6),(8,6)):
            row = next(e for e in events if e[1]==kind)
            bad = bytearray(raw)
            bad[56*row[0]+8*field] ^= 2 if kind==6 and field==6 else 1
            assert command([script],bad,101)==trap,(kind,field)
        # Failure during pool growth must retire the worker and produce
        # no prefix that a subsequent run could mistake for a trace.
        observe(capture,101,0,"clone:error=EAGAIN:when=2",
                f"T0007 at [{pair},{end})\n".encode(),threads=1,cpu=True)
    failed = source.replace(b"spawn solve(21, 10)",b"spawn solve(100, 99)")
    clause = source.index(b"#requires")
    error = f"T0004 at [{clause},{clause+len(b'#requires(n < 100)')})\n".encode()
    _, exe = compile_module(folder,"trace-worker-failure",command(record,failed),0,tools)
    observe(exe,101,0,diagnostic=error,threads=2,cpu=True)
    # Exceed the event limit after a cancelled pair. The still-live
    # thread pool must drain even though recording cannot commit.
    many = source.replace(b"return await solve",b"i32 i=0;while(i<2100){await yield_now();i=i+1;}return await solve")
    _, exe = compile_module(folder,"trace-overflow",command(record,many),0,tools)
    observe(exe,101,0,diagnostic=trap,threads=2,cpu=True)
    # Same source layout and behavior, but a different source revision.
    _, stale = compile_module(folder,"trace-stale",command(replay,source+b" "),0,tools)
    assert command([stale],raw,101)==trap


def cpu_jobs(folder, stream, tools, observe, threads=False):
    """Exercise source-level thread joins and the private process adapter."""
    root = ROOT / "tests/parallel"
    fixture = root / "cpu_pair.c100"
    sample = fixture.read_bytes()
    start = sample.index(b"parallel {")
    end = sample.index(b"}", start) + 1
    prefix = b"await " if threads else b""
    end += len(prefix)
    failed = f"T0007 at [{start},{end})\n".encode()

    flags = ["--threads"] if threads else []

    def bind(entry, data=sample, gated=False):
        data = data[:start] + prefix + data[start:]
        unit = command([stream, *flags, "--async", entry, *(["--stdin"] if gated else [])], data)
        if threads:
            assert unit.count(b"call i1 @cpuBatch(") == 1
            return unit
        return bind_pair(unit, start, end)

    witness = folder / "pair.trace"
    witness.write_bytes(command([ZERO, "run", fixture, "--async", "pair", "--trace"]))
    replay = json.loads(command([ZERO, "schedule", fixture, "pair", "--replay", witness]))
    assert replay["reproduced"] and replay["trace"] == json.loads(witness.read_bytes())
    assert replay["trace"]["value"] == 42
    borrowed = sample.replace(b"await yield_now();", b"i32[1] x=[1]; auto loan=view(x,0,1); await yield_now();"
                              b" #check(loan[0]==1);")
    site = borrowed.index(b"await yield_now()")
    error = f"E0500 at [{site},{site+len(b'await yield_now()')})\n".encode()
    assert command([stream, *flags, "--async", "pair"], borrowed, 1) == error
    raw = command([stream, *flags, "--async", "pair"], sample)
    assert b"call i1 @cpuBatch(" not in raw
    if threads:
        raw_input = command([stream, "--threads", "--async", "observed", "--stdin"], sample)
        assert b"@twait203" in raw and b"@cpuTicketWait" in raw
        for bad in (["--threads", "--async"], ["--threads", "--async", ""],
                    ["--threads", "--async", "--stdin"], ["--async", "pair", "--threads"],
                    ["--threads", "--async", "pair", "--input-file"],
                    ["--threads", "--async", "pair", "--input-hex", "41"],
                    ["--threads", "--async", "pair", "--stdin", "--stdin"],
                    ["--threads", "--async", "pair", "--print-result"],
                    ["--threads-project-result", "--async", "pair"],
                    ["--threads-lock-project", "--async", "pair", "--stdin"],
                    ["--threads-once", "--async", "pair"]):
            assert not command([stream, *bad], sample, 2)
    pair = bind("pair")
    busy = bind("busy")
    overlap = sample.replace(b"auto b = spawn pair();", b"auto b = spawn other();") + b"""
async i32 other(){
    await yield_now();
    i32[2] src=[1,2];
    i32[2] dst=[0,0];
    parallel_map(src,dst,first,2);
    return dst[0];
}
"""
    ordinary = bind("busy", overlap)
    overlap = overlap[:start] + prefix + overlap[start:]
    other = overlap.index(b"parallel_map(")
    refused = f"T0007 at [{other},{overlap.index(b';',other)})\n".encode()
    both = bind("pair", sample.replace(b"a = 21", b"a =100").replace(b"b = 10", b"b = 99"))
    requirement = sample.index(b"#requires")
    trap = f"T0004 at [{requirement},{requirement+len(b'#requires(n < 100)')})\n".encode()
    gated = bind("gated", gated=True)
    release, = re.findall(rb"^define internal void (@f\d+)\(i32 %depth\)", gated, re.M)
    job, = re.findall(rb"^define internal i1 @job\d+\(.+?\) \{$", gated, re.M)
    # There are no physical gates in the single-worker replay.
    offline = gated.replace(b"call void " + release + b"(", b"call void @noGate(")
    offline += b"\ndefine internal void @noGate(i32 %depth) { ret void }\n"
    gated = gated.replace(job, job + b"\n  call void @holdJob()")
    gated = gated.replace(b"call void " + release + b"(", b"call void @releaseJobs(")
    if threads:
        # A successful invocation must suspend on both launches and each
        # completion. Count only actual resumes on the owner fiber.
        park = b"  call void @cpuWait(i32 0)"
        drive = b"%result = call i32 @drive(ptr %root)"
        assert gated.count(park) == gated.count(drive) == 1
        gated = gated.replace(park, park + b"""
  %lastCount = load i64, ptr @parksSeen
  %nextCount = add i64 %lastCount, 1
  store i64 %nextCount, ptr @parksSeen""").replace(drive, drive + b"""
  %count = load i64, ptr @parksSeen
  %observed = icmp eq i64 %count, 6
  call void @require(i1 %observed)""") + b"\n@parksSeen = private global i64 0\n"

    def lose(marker):
        assert pair.count(marker) == 1
        return pair.replace(marker, marker + b"""
  %victim = call ptr @threadTicket(i64 1)
  %lost = icmp eq ptr %ticket, %victim
  br i1 %lost, label %broken, label %resume
broken:
  call void @exit(i32 2)
  unreachable
resume:""")

    def check(exe, status, width, fault="", diagnostic=b"", ports=()):
        observe(exe, status, 0 if threads else width, fault, diagnostic,
                threads=width if threads else 0, cpu=True, ports=ports, pairs=2 if ports else 1)

    for level in (0, 2):
        if threads:
            _, exe = compile_module(folder, "cpu-ordinary", raw, level, tools)
            check(exe, 42, 2)
            _, exe = compile_module(folder, "cpu-stdin", raw_input, level, tools)
            assert not command([exe], b"AA", 42)
            for marker in (b"define internal void @threadStart(ptr %ticket) noinline noreturn {",
                           b"ptr %staged, i64 %n, ptr %shared, ptr %record, i1 false)"):
                _, exe = compile_module(folder, "cpu-lost", lose(marker), level, tools)
                check(exe, 101, 2, diagnostic=failed)
        _, exe = compile_module(folder, "cpu-pair", pair, level, tools)
        check(exe, 42, 2)
        if threads:
            check(exe, 42, 2, "futex:error=EINTR:when=1")
            check(exe, 101, (1, 2), "futex:error=EIO:when=1", failed)
            check(exe, 101, 1, "clone:error=EAGAIN:when=2", failed)
        else:
            check(exe, 42, 2, "poll:error=EINTR:when=3")
            check(exe, 101, 2, "poll:error=EIO:when=3", failed)
            check(exe, 101, 1, "fork:error=EAGAIN:when=2", failed)
        _, exe = compile_module(folder, "cpu-busy", busy, level, tools)
        check(exe, 101, 1, diagnostic=failed)
        _, exe = compile_module(folder, "cpu-overlap", ordinary, level, tools)
        check(exe, 101, 1, diagnostic=refused)
        _, exe = compile_module(folder, "cpu-fail", both, level, tools)
        check(exe, 101, 2, diagnostic=trap)
        ports = (*os.pipe(), *os.pipe())
        try:
            gate = (root / "cpu_barrier.ll").read_bytes().replace(b"GATE_READ", str(ports[2]).encode())
            gate = gate.replace(b"GATE_WRITE", str(ports[3]).encode())
            _, exe = compile_module(folder, "cpu-gated", gated + gate, level, tools)
            check(exe, 42, 2, ports=ports)
            if threads:
                check(exe, 42, 2, "poll:error=EINTR:when=2", ports=ports)
                capture_team(folder, gated + gate, offline, ports, level, tools)
                # A permanent reader-probe failure while both slots are
                # active must drain before arena release. Open the artificial
                # test gates on the trap path so even late claims can finish.
                hook = b"ptr @threadPhaseWait, ptr @input_poll)"
                drain = b"define internal i1 @trapDrain(i32 %depth) {"
                assert gated.count(hook) == gated.count(drain) == 1
                bad = gated.replace(hook, b"ptr @threadPhaseWait, ptr @failProbe)")
                bad = bad.replace(drain, drain + b"\n  call void @releaseJobs(i32 0)")
                bad += b"""
define internal i64 @failProbe(i32 %depth, i64 %timeout) {
  %p = load i64, ptr @cpuPhase
  %busy = icmp eq i64 %p, 1
  %result = select i1 %busy, i64 -5, i64 0
  ret i64 %result
}
"""
                _, exe = compile_module(folder, "cpu-failed-probe", bad + gate, level, tools)
                check(exe, 101, 2, diagnostic=failed, ports=ports)
        finally:
            for fd in ports:
                os.close(fd)


def async_jobs(folder, stream, tools):
    """Bind only the private fixture to the real pool and task descriptor paths."""
    root = ROOT / "tests/parallel"
    fixture = root / "async_jobs.c100"
    sample = fixture.read_bytes()

    def module(entry, src=fixture, status=0):
        return command(["/bin/sh", "-c", 'exec "$1" --project --async "$2" --stdin 3< "$3" 4< "$4" < "$5"',
                        "jobs", stream.resolve(), entry, root, ROOT, src], status=status)

    threads_ir = command(["/bin/sh", "-c", 'exec "$1" --threads-project 3< "$2" 4< "$3" < "$4"',
                          "jobs", stream.resolve(), root, ROOT, fixture])

    def threaded(unit):
        # Both entry modes compile the same project. Keep the thread
        # emitter's generated scheduler, map ABI, task bodies and shutdown.
        # Only this test redirects the synchronous entry to its async root.
        threads = threads_ir
        task, = re.findall(rb"^%root = call ptr (@f\d+)\(i32 0\)", unit, re.M)
        assert b"define internal ptr " + task + b"(i32 %depth)" in threads
        start, = re.findall(rb"^%result = call i32 @f\d+\(i32 0\)", threads, re.M)
        wake = b"ptr @threadPost, ptr @threadNotify, ptr @threadWait"
        drain = b"define internal i1 @trapDrain(i32 %depth) {"
        assert threads.count(wake) == threads.count(drain) == 1
        threads = threads.replace(wake, wake.replace(b"@threadNotify", b"@notifyOwner"))
        threads = threads.replace(drain, drain + b"\n  call void @openGates()")
        return threads.replace(start, b"%root = call ptr " + task + b"(i32 0)\n%result = call i32 @drive(ptr %root)")

    def bind(unit, threads=False):
        if threads:
            unit = threaded(unit)
        # Refuse signature drift or more than one candidate. No user input.
        adapter, = re.findall(rb"^define internal i64 (@f\d+)\(i32 %depth, (?:i64 %p\d+, ){2}i64 %p\d+\)", unit, re.M)
        job, = re.findall(rb"^define internal i1 (@job\d+)\(", unit, re.M)
        stub = unit.split(b"define internal i64 " + adapter + b"(", 1)[1].split(b"\n}", 1)[0]
        guard = sample.index(b"#check(false);")
        assert f"@guard(i1 false, i32 3, i32 {guard}, i32 {guard+14})".encode() in stub
        unit = unit.replace(b"call i64 " + adapter + b"(", b"call i64 @fixture(")
        header = next(line for line in unit.splitlines() if line.startswith(b"define internal i1 " + job + b"("))
        unit = unit.replace(header, header + b"\n  call void @claimed()")
        driver = b"%result = call i32 @drive(ptr %root)"
        assert unit.count(driver) == 1
        unit = unit.replace(driver, b"call void @prewarm()\n" + driver)
        platform = "async_threads.ll" if threads else "async_process.ll"
        binding = (root / "async_jobs.ll").read_bytes().replace(b"@JOB", job)
        return unit + b"\n" + binding + (root / platform).read_bytes()

    def observe(exe, status, forks, fault="", diagnostic=b"", threads=0, cpu=False, ports=(), pairs=1):
        trace = folder / "drain.trace"
        args = ["strace", "-qq", "-o", trace, "-e", "trace=fork,wait4,poll,read,sendto,shutdown,clone,clone3,futex,mmap,munmap"]
        if fault:
            args += ["-e", "inject=" + fault]
        src, dst = ports[:2] if ports else (subprocess.DEVNULL, subprocess.PIPE)
        with subprocess.Popen([*args, exe], stdin=src, stdout=dst, pass_fds=ports[2:],
                              stderr=subprocess.PIPE, start_new_session=True) as p:
            try:
                out, err = p.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                raise
        assert (p.returncode, out or b"") == (status, b""), (status, p.returncode, out, err)
        if diagnostic.endswith(b" "):
            assert err.startswith(diagnostic), err
        else:
            assert err == diagnostic, err
        calls = trace.read_bytes()
        launched = re.findall(rb"^fork\(\)\s+= (\d+)", calls, re.M)
        joined = re.findall(rb"^wait4\((\d+),.* = \1$", calls, re.M)
        assert len(launched) == forks and launched == joined, calls
        assert bool(fault) == (b"(INJECTED)" in calls)
        if cpu and not threads:
            shared, = re.findall(rb"^mmap\(NULL, 1048928, .* = (0x[a-f0-9]+)$", calls, re.M)
            release = b"munmap(" + shared + b", 1048928)"
            assert calls.count(release) == 1 and calls.index(release) > calls.rindex(b"wait4("), calls
            if status == 42:
                # The work itself can complete in either order. Both
                # handshakes and each join consume slot 0 then slot 1.
                received = re.findall(rb"^read\(([1-9][0-9]*), .* = 1$", calls, re.M)
                assert len(set(received)) == 2 and received == received[:2] * (3 if ports else 2), calls
            if ports:
                assert b"fd=0, events=POLLIN" in calls and calls.count(b"read(0, ") == 4, calls
        if status == 42 and forks:
            sends = (4 if ports else 2) if cpu else 20
            assert b"poll(" in calls and calls.count(b"sendto(") == sends, calls
        workers = re.findall(rb"^clone\(.*CLONE_VM.*CLONE_THREAD.*CLONE_CHILD_CLEARTID.* = (\d+)$", calls, re.M)
        allowed = threads if isinstance(threads, tuple) else (threads,)
        assert len(workers) in allowed and b"clone3(" not in calls, calls
        if threads:
            assert b"sendto(" not in calls
            if ports and status == 42:
                assert b"fd=0, events=POLLIN" in calls and calls.count(b"read(0, ") == 4, calls
            elif not ports:
                assert b"poll(" not in calls
            released = []
            for size in (268435456, 1048928):
                length = str(size).encode()
                base, = re.findall(rb"^mmap\(NULL, " + length + rb", .* = (0x[a-f0-9]+)$", calls, re.M)
                release = b"munmap(" + base + b", " + length + b")"
                assert calls.count(release) == 1
                released.append(calls.index(release))
            assert calls.rindex(b"clone(") < released[0] < released[1]
            if status == 42:
                # Two activations per pair and two final stop requests.
                # The older five-pair fixture also wakes two gates each.
                # Worker notifications run on untraced threads.
                wakes = (2 * pairs + 2) if cpu else 22
                assert calls.count(b"FUTEX_WAKE_PRIVATE") == wakes, calls

    cpu_jobs(folder, stream, tools, observe)
    cpu_jobs(folder, stream, tools, observe, threads=True)
    awaited_pairs(folder, stream, tools, observe)
    scheduler_replay(folder, stream, tools, observe)
    for old, new in (
        (b"bool complete = await replies;", b"bool complete = false;"),
        (b"bool complete = await replies;", b"bool complete = await replies; bool again = await replies;"),
        (b"u64 elapsed = await clock;", b"u64[2] pair = [1,2]; auto borrowed = view(pair,0,2);"
         b"u64 elapsed = await clock; #check(borrowed[1]==2);"),
    ):
        broken = sample.replace(old, new)
        path = folder / "bad.c100"
        path.write_bytes(broken)
        p = subprocess.run([ZERO, "check", path, "--json"], capture_output=True, timeout=30)
        assert p.returncode == 1
        issue = json.loads(p.stdout)["diagnostics"][0]
        assert issue["code"] == "E0500"
        assert module("probe", path, 1) == f"E0500 at [{issue['start']},{issue['end']})\n".encode()

    assert command([ZERO, "run", fixture, "--async", "baseline", "--print-result"]) == b"42\n"
    serial, program, failed = module("baseline"), module("probe"), module("fail_pair")
    success, failure = bind(program), bind(failed)
    team, trapped = bind(program, threads=True), bind(failed, threads=True)
    # Simulate a worker exiting without publishing an acknowledgment.
    branch = b"br i1 %valid, label %claim, label %failed"
    assert team.count(branch) == 1
    dead = team.replace(branch, branch.replace(b"%valid", b"%one"))
    clause = b"#requires(ticket != 7)"
    start = sample.index(clause)
    trap = f"T0004 at [{start},{start+len(clause)})\n".encode()
    for opt in (0, 2):
        _, exe = compile_module(folder, "one", serial, opt, tools)
        observe(exe, 42, 0)
        _, exe = compile_module(folder, "join", success, opt, tools)
        observe(exe, 42, 2)
        observe(exe, 42, 2, "read:error=EINTR:when=4")
        observe(exe, 101, 1, "fork:error=EAGAIN:when=2", b"T0007 ")
        observe(exe, 101, 2, "read:error=EIO:when=3", b"T0007 ")
        _, exe = compile_module(folder, "failure", failure, opt, tools)
        observe(exe, 101, 2, diagnostic=trap)
        _, exe = compile_module(folder, "shared", team, opt, tools)
        observe(exe, 42, 0, threads=2)
        observe(exe, 42, 0, "futex:error=EINTR:when=1", threads=2)
        observe(exe, 101, 0, "clone:error=EAGAIN:when=2", b"T0007 ", threads=1)
        # The first owner futex may wait for either startup or signal
        # activation if both threads are already ready.
        observe(exe, 101, 0, "futex:error=EIO:when=1", b"T0007 ", threads=(1, 2))
        _, exe = compile_module(folder, "trapped", trapped, opt, tools)
        observe(exe, 101, 0, diagnostic=trap, threads=2)
        _, exe = compile_module(folder, "dead", dead, opt, tools)
        observe(exe, 101, 0, diagnostic=b"T0007 ", threads=2)


def exercise_limits(folder, stream, tools):
    async_jobs(folder, stream, tools)
    assert w.cpu_max(b"max 100000\n") == (0, 100000, True)
    assert w.cpu_max(b"1234 1000") == (1234, 1000, False)
    for malformed in (b"max 0", b"0 1", b"-1 100", b"max 2\nmax 1", b"3 4 trailing",
                      b"18446744073709551616 1", b"1 18446744073709551616"):
        assert w.cpu_max(malformed) == (0, 0, False)
    probe = folder / "demo.c100"
    probe.write_bytes(policy_vectors())
    assert command([ZERO, "run", probe, "--print-result"]) == b"42\n"
    vectors = command(["/bin/sh", "-c", 'exec "$1" --project-print-result < "$4" 3< "$2" 4< "$3"',
                       "worker", stream.resolve(), folder, ROOT, probe])
    linux = linux_vectors()
    local = folder / "linux.c100"
    local.write_bytes(linux)
    assert command([ZERO, "run", local, "--print-result"]) == b"42\n"
    assert command([stream, "--interpret"], linux) == b"42\n"
    snapshot = command([stream, "--print-result"], linux)
    # Equal source spans must yield identical complete modules for
    # the paired benchmark, including a policy-selected serial width.
    setup, _ = w.snapshot_source((8, [1, 2, 5], b"0::/\n", b"max 100\n"), 16, 1, False)
    for case in w.pool.CASES:
        direct, indexed = (w.program(case, 8, setup, 96, form) for form in ("map", "loop"))
        assert direct != indexed and b"parallel for (" in indexed
        assert command([stream, "--threads-result"], direct) == command([stream, "--threads-result"], indexed)
    # Exercise the hosted variant of the portable example and verify
    # the native pool really starts both lanes for its two distinct jobs.
    sample = (ROOT / "examples/lanes.c100").read_bytes().split(b"import std.workers;")[1]
    jobs = w.stream_policy() + sample.replace(b"workers.", b"").replace(
        b"[dispatch(jobs[0]), dispatch(jobs[1])];", b"[0, 0]; parallel_map(jobs, replies, dispatch, pair.width);")
    assert b"parallel_map(jobs," in jobs and command([stream, "--interpret"], jobs) == b"0\n"
    invalid = maps(True)
    start = invalid.index(b"parallel_map(")
    trap = f"T0006 at [{start},{invalid.index(b';',start)})\n".encode()
    for opt in (0, 2):
        _, exe = compile_module(folder, "linux", snapshot, opt, tools)
        assert command([exe]) == b"42\n"
        _, exe = compile_module(folder, "vectors", vectors, opt, tools)
        assert command([exe]) == b"42\n"
        for backend, expected in (("serial", 0), ("pool", 4), ("isolated", 18), ("threads", 4)):
            mode = w.MODES[backend]
            module = command([stream, mode], maps())
            _, exe = compile_module(folder, "limited", module, opt, tools)
            trace_workers(folder, exe, backend, expected, b"42\n")
            _, exe = compile_module(folder, "jobs", command([stream, mode], jobs), opt, tools)
            trace_workers(folder, exe, backend, 0 if backend == "serial" else 2, b"0\n")
            _, exe = compile_module(folder, "invalid", command([stream, mode], invalid), opt, tools)
            assert command([exe], status=101) == trap


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--stream", required=True, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        exercise_limits(Path(tmp), args.stream, tool_env())
    print("Checked worker counts, changing quotas, isolation, replay, invalid requests and async join prototype passed")
