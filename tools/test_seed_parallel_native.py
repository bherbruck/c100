"""Direct process and thread workers, ordered failures and publication boundaries."""
from pathlib import Path
import os
import re
import signal
import struct
import subprocess
import tempfile

from test_seed_native import BUILD, ROOT, SEEDS, ZERO, run, tool_env
from test_seed_parallel_map import BATCH, ORDERED, TRY, TRY_WORDS, TRY_WORKER, depth_cases, whole_cases
from test_seed_stream import adapter_probe, command, compile_module


TYPES = """module types;
#pure #terminates i8 copy(i8 x){ return x; }
#pure #terminates bool test(i8 x){ return x<0; }
#pure #terminates u64 choose(bool b){ if(b){return 18446744073709551615;} return 0; }
usize width(slice_mut<usize> n) {n[0]=n[0]+1; return n[0];}
i32 main(){
    i8[5] input = [0, -128, 0, 127, 0];
    i8[4] copied = [7,7,7,7];
    usize[1] calls=[1];
    auto a=view(input,1,4);
    auto b=view_mut(copied,1,4);
    (parallel_map)(a,b,copy,width(view_mut(calls,0,1)));
    #check(calls[0]==2 && copied[0]==7 && copied[1]==-128 && copied[2]==0 && copied[3]==127);
    bool[3] flags=[false,false,false];
    parallel_map(view(copied,1,4),view_mut(flags,0,3),test,1);
    u64[3] out=[0,1,1];
    parallel_map(view(flags,0,3),view_mut(out,0,3),choose,16);
    #check(out[0]==18446744073709551615 && out[1]==0 && out[2]==0);
    parallel_map(view(flags,3,3),view_mut(out,3,3),choose,16);
    return 42;
}
"""


PACKED = """module packed;
#pure #terminates u64 widen(u8 x){return cast<u64>(x);}
#pure #terminates Option<u8> narrow(u64 x){
    if(x==0){return None;}
    if(x>255){return None;}
    return Some(cast<u8>(x));
}
i32 main(){
    u8[11] input=[0,1,2,3,4,5,6,7,8,255,0];
    u64[9] words=[0,0,0,0,0,0,0,0,0];
    u8[11] output=[13,0,0,0,0,0,0,0,0,0,12];
    parallel_map(view(input,1,10),view_mut(words,0,9),widen,3);
    #check(words[0]==1 && words[7]==8 && words[8]==255);
    auto first=parallel_try_map(view(words,0,9),view_mut(output,1,10),narrow,3);
    match(first){Ok(n)=>{#check(n==9);} Err(i)=>{return 1;}}
    #check(output[0]==13 && output[1]==1 && output[8]==8 && output[9]==255 && output[10]==12);
    words[0]=55;
    words[8]=0;
    auto second=parallel_try_map(view(words,0,9),view_mut(output,1,10),narrow,3);
    match(second){Ok(n)=>{return 2;} Err(i)=>{#check(i==8);}}
    #check(output[0]==13 && output[1]==1 && output[8]==8 && output[9]==255 && output[10]==12);
    return 42;
}
"""


CANCEL = """module competing;
#pure #terminates
Option<u32> pick(u32 x) #requires(x!=99) #requires(x!=98) {
    if(x==0){return None;}
    return Some(x);
}
i32 main(){
    u32[5] data=[98,6,0,99,98];
    u32[5] out=[1,0,2,3,4];
    auto answer=parallel_try_map(view(data,1,4),view_mut(out,1,4),pick,3);
    match(answer){
        Ok(n)=>{return 1;}
        Err(i)=>{#check(i==1);}
    }
    #check(out[0]==1 && out[1]==0 && out[2]==2 && out[3]==3 && out[4]==4);
    return 0;
}
"""

# Replay the hosted scalar, empty batch and ? tests with the worker
# in the same stream. Pass a checked view to the effectful width
# expression because the direct path does not support raw pointers.
PAYLOADS = (TRY_WORDS
            .replace("import worker;", TRY_WORKER.split(";", 1)[1])
            .replace("worker.signed_copy", "signed_copy")
            .replace("usize width(mut usize* n){*n=*n+1;return *n;}",
                     "usize width(slice_mut<usize> n){n[0]=n[0]+1;return n[0];}")
            .replace("usize count=0;", "usize[1] count=[1];")
            .replace("width(&mut count)", "width(view_mut(count,0,1))")
            .replace("count==1", "count[0]==2"))


def force_reverse_completion(ir, count=3):
    # Delay the penultimate claim (arm zero for a two-worker pair).
    # In this separate instrumented run, delay the earlier job until
    # the later one actually sets the stop bit. Bound the test wait.
    # The checked policy calls the private invokeJob operation. Keep
    # the test-only batch length atomic when concurrent threads share it.
    local = b"  %context = alloca %BatchWorker"
    assert ir.count(local) == 1
    ir = ir.replace(local, b"  store atomic i64 %n, ptr @testCount monotonic, align 8\n"+local)
    ir += b"\n@testCount = internal global i64 0\n"
    entry = b"  store i32 %index, ptr %record"
    assert ir.count(entry) == 1
    delayed = b"""  %claims = extractvalue %BatchWorker %args, 4
  %n = load atomic i64, ptr @testCount monotonic, align 8
  %second = icmp eq i32 %index, 1
  %small = icmp eq i64 %n, 3
  %hold = and i1 %second, %small
  br i1 %hold, label %delay, label %invoke
delay:
  %poll = phi i64 [0, %entry], [%nextPoll, %more]
  %current = load atomic i32, ptr %claims acquire, align 4
  %stopped = icmp slt i32 %current, 0
  br i1 %stopped, label %invoke, label %more
more:
  %nextPoll = add i64 %poll, 1
  %timeout = icmp eq i64 %nextPoll, 1000000000
  br i1 %timeout, label %stuck, label %delay
stuck:
  call void @exit(i32 99)
  unreachable
invoke:
  store i32 %index, ptr %record"""
    delayed = delayed.replace(b"i32 %index, 1", b"i32 %index, " + str(count-2).encode())
    delayed = delayed.replace(b"i64 %n, 3", b"i64 %n, " + str(count).encode())
    return ir.replace(entry, delayed)


def repeated(rounds):
    # Each round grows, shrinks, cancels and changes the job and input.
    # The later trap is suppressed by the earlier None even on a race.
    return """module repeated;
#pure #terminates Option<u32> pick(u32 x) #requires(x!=99) {
    if(x==0){return None;}
    return Some(x);
}
#pure #terminates u32 identity(u32 x){return x;}
i32 main(){
    u32[4] input=[6,0,99,44];
    u32[4] output=[1,2,3,4];
    u32 i=0;
    while(i<ROUNDS){
        input[0]=i+100;
        output[0]=1;
        auto result0=parallel_try_map(view(input,0,3),view_mut(output,0,3),pick,3);
        match(result0){
            Ok(n)=>{return 1;}
            Err(k)=>{#check(k==1 && output[0]==1);}
        }
        parallel_map(view(input,0,4),view_mut(output,0,4),identity,16);
        #check(output[0]==i+100 && output[1]==0 && output[2]==99 && output[3]==44);
        parallel_map(view(input,2,4),view_mut(output,0,2),identity,2);
        #check(output[0]==99 && output[1]==44 && output[2]==99 && output[3]==44);
        i=i+1;
    }
    return 42;
}
""".replace("ROUNDS", str(rounds))


def cases():
    yield from depth_cases()
    yield from whole_cases()
    yield "packed", PACKED, 42
    yield "packed-serial", PACKED.replace(",3);", ",1);"), 42
    yield "example", TRY, 0
    yield "payloads", PAYLOADS, 0
    yield "cancel", CANCEL, 0
    yield "packed-cancel", CANCEL.replace("u32", "u8"), 0
    yield "packed-trap", CANCEL.replace("u32", "u8").replace("6,0,99", "6,99,0"), "T0004"
    serial = CANCEL.replace("pick,3", "pick,1")
    yield "serial-cancel", serial, 0
    yield "serial-first", serial.replace("6,0,99", "0,99,98").replace("i==1", "i==0"), 0
    yield "serial-last", serial.replace("6,0,99", "6,7,0").replace("i==1", "i==2"), 0
    yield "serial-late", serial.replace("6,0,99", "6,7,99"), "T0004"
    yield "mixed-claims", repeated(2).replace("pick,3", "pick,1"), 42
    yield "first", CANCEL.replace("6,0,99", "0,6,99").replace("i==1", "i==0"), 0
    yield "last", CANCEL.replace("6,0,99", "6,7,0").replace("i==1", "i==2"), 0
    yield "trap-first", CANCEL.replace("6,0,99", "6,99,0"), "T0004"
    yield "cancel-twice", CANCEL.replace("6,0,99", "6,0,0"), 0
    yield "trap-twice", CANCEL.replace("6,0,99", "6,98,99"), "T0004"
    yield "try-width", CANCEL.replace("pick,3", "pick,17"), "T0006"
    yield "try-length", CANCEL.replace("out,1,4", "out,1,3"), "T0006"
    yield "empty-width", CANCEL.replace(",1,4)", ",1,1)").replace("pick,3", "pick,0"), "T0006"
    yield "pool", BATCH, 0
    yield "serial", BATCH.replace("add_five, 3", "add_five, 1"), 0
    yield "types", TYPES, 42
    yield "ordered", ORDERED, "T0004"
    yield "one", ORDERED.replace("add_five, 3", "add_five, 1"), "T0004"
    yield "unequal", BATCH.replace("output, 0, 5", "output, 0, 4"), "T0006"
    for width in ("0", "17", "18446744073709551615"):
        source = BATCH.replace("add_five, 3", "add_five, " + width)
        yield "width", source, "T0006"
    empty = BATCH.replace("0, 5)", "0, 0)").replace("add_five, 3", "add_five, 0")
    yield "empty", empty, "T0006"


WAIT_FAULTS = ("wait4:error=EINTR:when=1", "wait4:error=EINTR:when=1+2",
               "wait4:error=ECHILD:when=1", "wait4:error=ECHILD:when=2",
               "wait4:retval=0:when=3")


def pool_links(trace):
    pairs = re.findall(r"^socketpair\(.*\[(\d+), (\d+)\]\) += 0$", trace, re.M)
    return [a for a, _ in pairs], [b for _, b in pairs]


def closed_fds(trace):
    return re.findall(r"^close\((\d+)\)", trace, re.M)


def inject(folder, exe, fault, workers, text, *, pooled=False, trap_span=None):
    # Observe just the parent, including repeated waits on the same PID.
    log = folder / "trace"
    # A sibling exiting can cause a kernel restart of wait4. strace
    # counts that re-entry against when=N even though the program never
    # saw a return. Keep SIGCHLD pending for numbered wait injections.
    blocked = {signal.SIGCHLD} if fault.startswith("wait4:") else set()
    saved = signal.pthread_sigmask(signal.SIG_BLOCK, blocked)
    try:
        attempt = subprocess.run(["strace", "-qq", "-o", log, "-e",
                                  "trace=mmap,munmap,pipe,close,fork,wait4,socketpair,read,sendto,shutdown", "-e", "inject="+fault,
                                  exe], capture_output=True, timeout=15)
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, saved)
    trace = log.read_text()
    assert "INJECTED" in trace, trace
    launched = re.findall(r"^fork\(\)\s+= (\d+)$", trace, re.M)
    reaped = re.findall(r"^wait4\((\d+),.* = \1$", trace, re.M)
    assert len(launched) == workers and launched == reaped, trace
    if pooled:
        assert trace.count("mmap(NULL, 1048928,") == 1, trace
        assert trace.count("shutdown(") == workers, trace
        owners, children = pool_links(trace)
        # On failed fork, close both ends of the new pair before
        # shutting down any registered worker. Never retry close.
        assert len(owners) == workers + int(fault.startswith("fork:")), trace
        assert closed_fds(trace) == children + owners[workers:] + owners[:workers], trace
        drops = re.findall(r"^munmap\(([^,]+), (\d+)\)", trace, re.M)
        if fault.startswith("mmap:error"):
            assert not drops, trace
        else:
            assert len(drops) == 1 and drops[0][1] == "1048928", trace
            assert trace.rfind("wait4(") < trace.index("munmap("), trace
            if fault != "mmap:retval=0":
                address = re.search(r"^mmap\(.*\) += (0x[0-9a-f]+)", trace, re.M)[1]
                assert drops[0][0] == address, trace
    if fault=="mmap:retval=0":
        # A successful mapping at zero cannot be represented as a handle.
        # Release exactly its requested length before reporting failure.
        size = re.search(r"^mmap\(NULL, (\d+),", trace, re.M)[1]
        assert re.findall(r"^munmap\(NULL, (\d+)\)", trace, re.M) == [size], trace
    if fault.startswith("wait4:"):
        waited = re.findall(r"^wait4\((\d+),", trace, re.M)
        if fault.endswith("1+2"):
            # Interrupt the first wait for each of the three children.
            expected = [pid for pid in launched for _ in range(2)]
        else:
            index = int(fault.split("when=")[1]) - 1
            expected = launched[:index] + [launched[index]] + launched[index:]
        assert waited == expected, trace
    if workers < 3:
        assert "sendto(" not in trace, trace  # no work during partial startup
    if "EINTR" in fault:
        assert (attempt.returncode, attempt.stdout, attempt.stderr) == (0, b"0\n", b"")
    else:
        if trap_span is None:
            start = text.index("parallel_")
            end = text.index(";", start)
        else:
            start, end = trap_span
        expected = f"T0007 at [{start},{end})\n".encode()
        assert (attempt.returncode, attempt.stdout, attempt.stderr) == (101, b"", expected), (
            fault, attempt, trace)


def child_faults(folder, exe, text):
    # The static program reads only in its three fresh children. Inject
    # a fault into each child's first read, then verify reader closure,
    # parent joins and the absence of publication on unsuccessful reads.
    trace = folder / "child.log"
    for fault in ("error=EINTR", "error=EIO", "retval=1"):
        p = subprocess.run(["strace", "-f", "-qq", "-o", trace, "-e", "trace=read,close,wait4",
                            "-e", f"inject=read:{fault}:when=1", exe], capture_output=True, timeout=15)
        log = trace.read_text()
        children = re.findall(r"^(\d+)\s+read\(.*INJECTED", log, re.M)
        # strace can split a blocking call at a context switch.
        children += re.findall(r"^(\d+)\s+<\.\.\. read resumed>.*INJECTED", log, re.M)
        assert len(set(children)) == 3, log
        for pid in children:
            assert len(re.findall(rf"^{pid}\s+close\(", log, re.M)) == 2, log
            assert re.search(rf"wait4\({pid},", log), log
        if fault=="error=EINTR":
            assert (p.returncode, p.stdout, p.stderr) == (0, b"0\n", b""), log
        else:
            start = text.index("parallel_")
            stop = text.index(";", start)
            assert (p.returncode, p.stdout, p.stderr) == (
                101, b"", f"T0007 at [{start},{stop})\n".encode()), log


def watch_claims(ir):
    # A persistent thread team retains @jobClaims between activations.
    # Identify the owner by stack even on serial calls with an idle pool.
    entry = b"  %context = alloca %BatchWorker"
    assert ir.count(entry) == 1
    shared = ir.split(b"define internal i64 @claimIndex(", 1)[1].split(b"\n}", 1)[0]
    assert b"atomicrmw add ptr %claims, i32 1 acq_rel" in shared
    assert b"ptr @claimIndex, ptr @invokeJob, ptr @cancelJob)" in ir
    owner = (b"  %ticket = call ptr @threadSelf()\n  %owner = icmp eq ptr %ticket, null\n"
             if b"@threadSelf" in ir else b"  %owner = icmp eq ptr %active, null\n")
    return ir.replace(entry, b"  %active = load ptr, ptr @jobClaims\n" + owner + b"""
  %is_shared = xor i1 %serial, true
  %registered = icmp eq ptr %claims, %active
  %valid = and i1 %is_shared, %registered
  %proper = select i1 %owner, i1 %serial, i1 %valid
  br i1 %proper, label %checked, label %bad
bad:
  call void @exit(i32 97)
  unreachable
checked:
""" + entry)


def watch_pair(ir):
    # Observe the *named scalar destinations*, not the map's private
    # return buffer. Each destination is zero before the failing join.
    call, = re.findall(rb"^%x[0-9]+ = call i64 @batch\(.*$", ir, re.M)
    slots = re.findall(rb"store i32 %x[0-9]+, ptr (%v[0-9]+)", ir.split(call)[1])[:2]
    assert len(set(slots)) == 2
    ir = ir.replace(call, b"store ptr "+slots[0]+b", ptr @firstSlot\nstore ptr "+
                    slots[1]+b", ptr @secondSlot\n"+call)
    report = b"trap:\n  %buf = alloca [36 x i8]"
    assert ir.count(report) == 1
    return ir.replace(report, b"""trap:
  %leftPtr = load ptr, ptr @firstSlot
  %rightPtr = load ptr, ptr @secondSlot
  %leftValue = load i32, ptr %leftPtr
  %rightValue = load i32, ptr %rightPtr
  %published = or i32 %leftValue, %rightValue
  %intact = icmp eq i32 %published, 0
  br i1 %intact, label %unchangedPair, label %lostPair
lostPair:
  call void @exit(i32 99)
  unreachable
unchangedPair:
  %buf = alloca [36 x i8]""") + b"""
@firstSlot = internal global ptr null
@secondSlot = internal global ptr null
"""


def watch_output(ir, packed=False, original=None):
    # The program exits on a failure. For a separate instrumented run,
    # examine the destination just before the parent reports the trap.
    # Ordinary maps check the first cell. In-place tests check every word.
    enter = b"i64 %request, i32 %a, i32 %b) {\nentry:\n"
    # Both the ordinary report and the resource-error override converge
    # here. Inspect the caller's output even after an abnormal child exit.
    report = b"trap:\n  %buf = alloca [36 x i8]"
    assert ir.count(enter) == ir.count(report) == 1
    ir = ir.replace(enter, enter+b"  store ptr %dst, ptr @watched\n")
    check = b"""trap:
  %watched = load ptr, ptr @watched
  %first = load i64, ptr %watched
  %unchanged = icmp eq i64 %first, 0
  br i1 %unchanged, label %continue, label %lost
lost:
  call void @exit(i32 99)
  unreachable
continue:
  %buf = alloca [36 x i8]"""
    if original:
        # In-place failure must preserve all five original words.
        rows = [f"%same0 = icmp eq i64 %first, {original[0]}"]
        for i, value in enumerate(original[1:], 1):
            rows.extend([f"%slot{i} = getelementptr i64, ptr %watched, i64 {i}",
                         f"%seen{i} = load i64, ptr %slot{i}",
                         f"%ok{i} = icmp eq i64 %seen{i}, {value}",
                         f"%same{i} = and i1 %same{i-1}, %ok{i}"])
        check = check.replace(b"%unchanged = icmp eq i64 %first, 0", "\n  ".join(rows).encode())
        check = check.replace(b"%unchanged", f"%same{len(original)-1}".encode())
    if packed:
        check = check.replace(b"i64", b"i8")
    return ir.replace(report, check) + b"\n@watched = internal global ptr null\n"


def counts(folder, exe, expected, wanted, isolated=False):
    log = folder / "startup.log"
    p = subprocess.run(["strace", "-qq", "-o", log, "-e",
                        "trace=socketpair,fork,wait4,shutdown,close,mmap,munmap,clone,clone3",
                        exe], capture_output=True, timeout=45)
    assert (p.returncode, p.stdout, p.stderr) == (0, expected, b""), p
    trace = log.read_text()
    launched = re.findall(r"^fork\(\)\s+= (\d+)$", trace, re.M)
    reaped = re.findall(r"^wait4\((\d+),.* = \1$", trace, re.M)
    assert "clone" not in trace and len(launched) == wanted and launched == reaped, trace
    if isolated:
        assert "socketpair" not in trace
    else:
        assert trace.count("socketpair(") == trace.count("shutdown(") == wanted, trace
        assert trace.count("close(") == 2 * wanted, trace
        assert trace.count("mmap(") == trace.count("munmap(") == int(wanted > 0), trace


def image_swap(folder, module, tools):
    """Keep a real checked image callable across rejected and failed replacements."""
    probe = adapter_probe(module, (
        b"exit", b"live_sys", b"live_select", b"session_fork", b"session_wait", b"session_abort",
        b"session_close", b"image91", b"image_create", b"image_resize", b"image_map", b"image_prepare",
        b"image_publish", b"image_release", b"live_spawn"))
    probe += next(s for s in module.splitlines(keepends=True) if s.startswith(b"@live_flag ="))
    probe += b"""
@live_active = internal global ptr null
@live_table = internal global ptr null
@live_text = internal global ptr null
@limit = internal global i32 0
define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {
  call void @exit(i32 98)
  unreachable
}
define internal i32 @attempt(i32 %length, i32 %code) {
  %status = call i32 @live_spawn(i32 1)
  %worker = icmp eq i32 %status, 0
  br i1 %worker, label %stage, label %return
stage:
  %cells = load ptr, ptr @live_table
  %base = getelementptr i8, ptr %cells, i64 -4096
  store i32 %length, ptr %base
  store i32 %length, ptr %cells
  %text = load ptr, ptr @live_text
  store i32 %length, ptr %text
  call void @exit(i32 %code)
  unreachable
return:
  ret i32 %status
}
define void @c100_start(ptr %stack) noreturn {
  %first = call i32 @attempt(i32 42, i32 0)
  %ok = icmp eq i32 %first, 1
  br i1 %ok, label %reject, label %bad
reject:
  %old = load ptr, ptr @live_active
  %second = call i32 @attempt(i32 43, i32 1)
  %reported = icmp eq i32 %second, 2
  %kept = load ptr, ptr @live_active
  %intact = icmp eq ptr %kept, %old
  %rolled = and i1 %reported, %intact
  br i1 %rolled, label %replace, label %bad
replace:
  %third = call i32 @attempt(i32 44, i32 0)
  %now = load ptr, ptr @live_active
  %changed = icmp ne ptr %now, %old
  %expected = select i1 %changed, i32 1, i32 -1
  %matched = icmp eq i32 %third, %expected
  br i1 %matched, label %run, label %bad
run:
  %status = call i32 @live_spawn(i32 0)
  %worker = icmp eq i32 %status, 0
  br i1 %worker, label %call, label %parent
call:
  %want = select i1 %changed, i32 44, i32 42
  %limit = load i32, ptr @limit
  %table = load ptr, ptr @live_table
  %value = load i32, ptr %table
  %same = icmp eq i32 %limit, %want
  %correct = icmp eq i32 %value, %want
  %image = and i1 %same, %correct
  %source = load ptr, ptr @live_text
  %word = load i32, ptr %source
  %matches = icmp eq i32 %word, %want
  %valid = and i1 %image, %matches
  %code = select i1 %valid, i32 0, i32 99
  call void @exit(i32 %code)
  unreachable
parent:
  %done = icmp eq i32 %status, 1
  br i1 %done, label %finish, label %bad
finish:
  %out = select i1 %changed, i32 0, i32 2
  call void @exit(i32 %out)
  unreachable
bad:
  call void @exit(i32 97)
  unreachable
}
"""
    log = folder / "swap.log"
    for level in (0, 2):
        _, exe = compile_module(folder, "swap", probe, level, tools)
        for fault in (None, "memfd_create:error=EMFILE:when=3", "ftruncate:error=EIO:when=3",
                      "fork:error=EAGAIN:when=3", "mmap:error=ENOMEM:when=2", "wait4:error=EINTR:when=3"):
            cmd = ["strace", "-qq", "-o", log, "-e", "trace=memfd_create,ftruncate,fork,wait4,mmap,munmap,close"]
            if fault:
                cmd += ["-e", "inject=" + fault]
            result = subprocess.run([*cmd, exe], capture_output=True, timeout=15)
            trace = log.read_text()
            replaced = not fault or fault.startswith("wait4")
            assert (result.returncode, result.stdout, result.stderr) == (0 if replaced else 2, b"", b""), (result, trace)
            assert trace.count("(INJECTED)") == int(bool(fault)), trace
            files = re.findall(r"^memfd_create\(.* = (\d+)$", trace, re.M)
            assert closed_fds(trace) == files and trace.count("memfd_create(") == 3, trace
            children = re.findall(r"^fork\(\)\s+= (\d+)$", trace, re.M)
            joined = re.findall(r"^wait4\((\d+),.* = \1$", trace, re.M)
            assert children == joined and len(joined) == (4 if replaced or fault.startswith("mmap") else 3), trace
            maps = re.findall(r"^mmap\(NULL, 59768832, .*MAP_PRIVATE.* = (0x[0-9a-f]+)$", trace, re.M)
            assert len(maps) == 1 + int(replaced), trace
            assert trace.count("munmap(") == int(replaced), trace
            if replaced:
                assert trace.rindex("mmap(") < trace.index(f"munmap({maps[0]}, 59768832)"), trace

        # A child's first shared map fails before any bytes can be staged.
        # Both processes release their own descriptor. No parent map follows.
        prefix = folder / f"swap-shared-{level}"
        result = subprocess.run(["strace", "-ff", "-qq", "-o", prefix, "-e",
                                 "trace=memfd_create,mmap,wait4,close", "-e", "inject=mmap:error=ENOMEM:when=1",
                                 exe], capture_output=True, timeout=15)
        traces = [path.read_text() for path in folder.glob(prefix.name + ".*")]
        assert len(traces) == 2 and result.returncode == 97, (result, traces)
        owner, = [t for t in traces if "memfd_create(" in t]
        worker, = [t for t in traces if "MAP_SHARED" in t]
        assert "WEXITSTATUS(s) == 99" in owner and "mmap(" not in owner, owner
        assert "(INJECTED)" in worker and closed_fds(worker) == closed_fds(owner), traces
        assert len(closed_fds(owner)) == 1, owner


def project_files(folder, stream, tools):
    """Observe the granted project and standard roots, bounds and reopen policy."""
    import shutil

    program = b"""module project_files;
i32 io_mode(){return 0;}
i32 io_read(i32 offset){return 0;}
i32 io_load(i32 action,i32 arg){return 0;}
i32 io_set(i32 bank,i32 index,i32 value){return 0;}
i32 main(){
    #check(io_load(0,0)==-301 && io_load(8,0)==-301);
    if(io_mode()==1){
        #check(io_load(1,3)==-301 && io_load(2,0)==-301 && io_load(3,0)==-301);
        return 0;
    }
    #check(io_load(2,-1)==-301 && io_load(2,30)==-301);
    if(io_mode()==131){
        #check(io_load(2,4)==0 && io_load(2,29)==0);
        return 0;
    }
    #check(io_load(2,3)==0 && io_load(2,4)==-301);
    #check(io_load(1,3)==16384 && io_load(1,4)==16384);
    #check(io_load(3,-1)==-301 && io_load(3,4096)==-301);
    i32 ignored=io_set(9,0,120);
    ignored=io_set(9,1,0);
    #check(io_load(3,2)==-301);
    ignored=io_set(9,1,256);
    #check(io_load(3,2)==-301);
    ignored=io_set(9,1,-1);
    #check(io_load(3,2)==-301);
    i32 fd=io_load(3,1);
    #check(fd>=5 && io_load(1,fd)==32768 && io_load(6,fd)==1);
    #check(io_read(1)==65 && io_load(5,fd)==0);
    fd=io_load(4,1);
    #check(fd>=5 && io_load(1,fd)==32768 && io_load(6,fd)==3);
    #check(io_read(3)==66 && io_load(5,fd)==0);
    ignored=io_set(9,0,121);
    #check(io_load(3,1)==-40);
    #check(io_load(4,1)==-2);
    return 0;
}
"""
    module = command([stream, "--compiler"], program)
    root, std = folder / "file-root", folder / "file-std"
    root.mkdir()
    std.mkdir()
    (root / "x").write_bytes(b"A")
    (std / "x").write_bytes(b"B")
    (root / "y").symlink_to("x")
    log = folder / "project-files.trace"
    for level in (0, 2):
        _, exe = compile_module(folder, "project-files", module, level, tools)
        assert not command([exe, "--check"])
        assert not command([exe, "--check-json", "main"])
        args = ["/bin/sh", "-c", 'exec 3< "$1" 4< "$2";shift 2;exec "$@"',
                "project", root, std, shutil.which("strace"), "-qq", "-o", log,
                "-e", "trace=openat2,close", exe, "--project"]
        assert not command(args)
        trace = log.read_text()
        # Invalid names must not even attempt a truncated open. The two
        # successes are closed, and no rejected open publishes a handle.
        attempts = [line for line in trace.splitlines() if line.startswith("openat2(")]
        assert len(attempts) == 4 and all("RESOLVE_BENEATH" in line and
                                          "RESOLVE_NO_SYMLINKS" in line for line in attempts), trace
        opened = re.findall(r"^openat2\(.*\) += (\d+)$", trace, re.M)
        assert len(opened) == 2 and opened == closed_fds(trace), trace


def project_windows(folder, stream, tools):
    """Exercise lock byte 4096 and the graph ceiling through the raw host."""
    import shutil

    program = b"""module project_windows;
i32 io_read(i32 offset){return 0;}
i32 io_load(i32 action,i32 arg){return 0;}
i32 main(){
    i32 kind=io_read(0);
    #check(io_read(-2)==1);
    if(kind==80 || kind==76){
        i32 i=0;
        while(i<4095){#check(io_load(7,0)==97);i=i+1;}
        #check(io_load(7,0)==255);
        if(kind==76){#check(io_load(7,0)==-301);}
        #check(io_load(7,0)==90);
        #check(io_load(7,0)==-1);
        return 0;
    }
    if(kind==65){
        #check(io_load(6,3)==2 && io_read(-2)==4194304);
        #check(io_read(1)==-1 && io_read(2)==65 && io_read(4194303)==90);
        #check(io_load(6,4)==-301 && io_read(-2)==4194304);
        return 0;
    }
    #check(io_load(6,3)==-301);
    #check(io_read(-2)==1 && io_read(0)==kind && io_read(1)==-1);
    #check(io_load(6,4)==2 && io_read(-2)==3 && io_read(2)==88);
    return 0;
}
"""
    module = command([stream, "--compiler"], program)
    imported = folder / "imported"
    recovery = folder / "recovery"
    lock = folder / "locked"
    log = folder / "project-window.trace"
    lock.write_bytes(b"a"*4095 + bytes([255, 90]))
    recovery.write_bytes(b"X")
    for level in (0, 2):
        _, exe = compile_module(folder, "project-windows", module, level, tools)

        def check(kind, fault=None):
            args = ["/bin/sh", "-c", 'exec 3< "$1" 4< "$2" 5< "$3";shift 3;exec "$@"',
                    "project", imported, recovery, lock]
            if fault:
                # Two stdin reads (one byte then EOF), one successful file
                # read, then a fault. A later explicit request must still work.
                args += [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=read",
                         "-e", f"inject=read:error={fault}:when=4"]
            assert not command([*args, exe, "--project"], kind)
            if fault:
                fd = 5 if kind == b"L" else 3
                assert any(line.startswith(f"read({fd},") and "(INJECTED)" in line
                           for line in log.read_text().splitlines())

        with imported.open("wb") as out:
            out.write(b"A")
            out.seek(4194304 - 3)
            out.write(b"Z")
        check(b"A")
        with imported.open("ab") as out:
            out.write(b"x")
        check(b"B")
        check(b"P")
        imported.write_bytes(b"partial")
        for fault in ("EIO", "EINTR"):
            check(b"L", fault)
            check(b"R", fault)


def task_queries(folder, stream, tools):
    """Probe the raw task ABI, including offsets at the end of each buffer."""
    program = b"""module queries;
i32 io_async(i32 begin,i32 end){return 0;}
i32 io_write(i32 byte){return 0;}
i32 io_finish(){return 0;}
i32 main(){
    #check(io_async(-14,-14)==0 && io_async(-14,-13)==0);
    #check(io_async(-2,-1)==0 && io_async(-2,32768)==0 && io_async(-2,2147483647)==0);
    #check(io_async(1,-1)==0 && io_async(1,2147483647)==0);
    #check(io_async(3,3)==0 && io_async(5,1)==0);
    i32 n=io_write(io_async(-9,-9));
    n=io_write(io_async(0,0));
    n=io_write(io_async(1,5));
    n=io_write(io_async(1,4));
    n=io_write(io_async(2,5));
    n=io_write(io_async(1,6));
    i32 source=io_async(-2,-2)+3;
    n=io_write(source%256);
    n=io_write(source/256);
    n=io_write(io_async(-2,0));
    n=io_write(io_async(-2,32767));
    return io_finish();
}
"""
    module = command([stream, "--compiler"], program)
    for level in (0, 2):
        _, exe = compile_module(folder, "task-queries", module, level, tools)

        def check(name, selected, *options, text=b"_task", printing=0, size=0, first=0, last=0):
            args = [exe, *([] if name is None else ["--async", name]), *options]
            expected = bytes([printing, int(name is not None), *selected,
                              (size+3) % 256, (size+3) // 256, first, last])
            assert command(args, text) == expected

        absent = (0, 0, 0, 0)
        exact = (1, 0, 0, 0)
        check(None, absent)
        check(None, absent, "--test-case", "--project-print-result", printing=2)
        for suffix in ("", "-locked"):
            check(None, absent, "--test-case", "--threads-project"+suffix+"-result", printing=6)
            check(None, absent, "--threads-project"+suffix+"-result", printing=5)
            check(None, absent, "--test-case", "--serial-project"+suffix+"-result", printing=9)
            check(None, absent, "--serial-project"+suffix+"-result", printing=8)
        check("task", exact)
        check("tas", (0, 1, 0, 0))
        check("ask", (0, 0, 1, 0))
        check("taskx", (0, 0, 0, 1), text=b"_taskx")
        check("taskx", absent)
        check("task", absent, text=b"_ta\0k")
        check("task", exact, "--print-result", printing=1)
        for size, flag in enumerate(("--stdin", "--input-file", "--input-tcp"), 1):
            check("task", exact, flag, size=-size)
        payload = "ff" + "00"*32766 + "ab"
        check("task", exact, "--input-hex", payload, size=32768, first=255, last=171)
        assert not command([exe, "--async", "task", "--input-hex", payload + "00"], b"", 2)


def source_input(folder, stream, tools):
    """Exercise ordinary and extended limits without parsing a large program."""
    import shutil

    program = b"""module reader;
i32 io_read(i32 offset){return 0;}
i32 main(){
    if(io_read(0)<0){return 0;}
    if(io_read(0)!=65){return 99;}
    if(io_read(1)<0){return 1;}
    if(io_read(4194303)==90 && io_read(4194304)<0){return 4;}
    if(io_read(8388607)==90 && io_read(8388608)<0){return 8;}
    if(io_read(12582911)==90 && io_read(12582912)<0){return 12;}
    return 98;
}
"""
    module = command([stream, "--compiler"], program)
    log = folder / "source.trace"
    for level in (0, 2):
        _, exe = compile_module(folder, "source-input", module, level, tools)
        assert not command([exe])
        assert not command([exe, "--check"], b"A", 1)
        for size, flags in ((4, ["--check"]), (8, ["--archive"]), (12, ["--bundle"])):
            # Make the boundary cases sparse. The final sentinel must be
            # readable only when EOF is exactly at the permitted length.
            with (folder / "input").open("w+b") as data:
                data.write(b"A")
                data.seek((size << 20)-1)
                data.write(b"Z")
                for status in (size, 2):
                    if status == 2:
                        data.seek(0, 2)
                        data.write(b"Z")
                    data.seek(0)
                    run = subprocess.run([exe, *flags], stdin=data, capture_output=True, timeout=20)
                    assert (run.returncode, run.stdout, run.stderr) == (status, b"", b"")
        # A short read is not EOF. Reject the entire stream if the first
        # or second syscall fails, even for EINTR after a successful byte.
        for when in (1, 2):
            for error in ("EINTR", "EIO"):
                inject = f"inject=read:error={error}:when={when}"
                args = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=read",
                        "-e", inject, exe, "--check"]
                assert not command(args, b"A", 2)
                trace = log.read_text()
                assert "(INJECTED)" in trace and trace.count("read(0,") == when, trace


def fixture_faults(folder, stream, tools):
    """Failures in either fixture route must stop before any user output."""
    import shutil
    source = b"module fixture; i32 main(){return 42;}"
    guarded = command([stream, "--test-print-result"], source)
    _, exe = compile_module(folder, "fixture-errors", guarded, 0, tools)
    calls = ["rt_sigaction", "rt_sigaction", "rt_sigprocmask", "getrlimit", "setrlimit", "alarm"]
    log = folder / "fixture.trace"
    for program in ([stream, "--test-interpret"], [exe]):
        for i, name in enumerate(calls):
            nth = calls[:i+1].count(name)
            args = [shutil.which("strace"), "-qq", "-o", log, "-e",
                    "trace=" + ",".join(dict.fromkeys(calls)), "-e",
                    f"inject={name}:error=EPERM:when={nth}", *program]
            assert command(args, source, 2) == b""
            trace = log.read_text()
            expected = calls[:4] if i < 4 else calls
            assert re.findall(r"^(\w+)\(", trace, re.M) == expected, trace
            assert "INJECTED" in trace.splitlines()[i], trace


def product_numbers(folder, stream, tools):
    """Exercise decimal widths, exact product boundaries and unchanged adjacent bytes."""
    numbers = [0, -(2**31), 2**31 - 1]
    for i in range(10):
        for n in (10**i - 1, 10**i, 10**i + 1):
            numbers.extend((n, -n))
    fields = "".join(f"    n=io_number({x});n=io_write(10);\n" for x in numbers)
    fields = fields.replace("-2147483648", "-2147483647-1")
    source = ("""module numbers;
i32 io_number(i32 value){return 0;}
i32 io_write(i32 c){return 0;}
i32 io_finish(){return 0;}
i32 main(){
    i32 n=0;
""" + fields + "    return io_finish();\n}\n").encode()
    expected = "".join(f"{n}\n" for n in numbers).encode()
    module = command([stream, "--compiler"], source)
    start = b"@size = internal global i32 0"
    assert module.count(start) == 1
    for level in (0, 2):
        _, exe = compile_module(folder, "number-width", module, level, tools)
        assert command([exe]) == expected
    # Even zero requires room for eleven bytes before admission.
    minimal = b"module minimal;i32 io_number(i32 n){return 0;}i32 main(){return io_number(0);}"
    module = command([stream, "--compiler"], minimal)
    assert module.count(start) == 1
    for used, status in ((67108853, 0), (67108854, 2)):
        limit = module.replace(start, f"@size = internal global i32 {used}".encode())
        _, exe = compile_module(folder, "number-limit", limit, 0, tools)
        assert command([exe], status=status) == b""


def diagnostic_failures(folder, stream, tools):
    """Observe the complete compiler reporting path, including note suppression."""
    source = b"""module reports;
i32 io_read(i32 offset){return -1;}
i32 io_set(i32 bank,i32 index,i32 value){return 0;}
i32 io_error(i32 code,i32 begin,i32 end){return 1;}
i32 main(){
    i32 code=io_read(0)*256+io_read(1);
    if(code>=32768){code=code-65536;}
    i32 count=io_read(2);
    if(count==255){count= -1;}
    i32 ignored=io_set(0,4096,count);
    i32 i=0;
    while(i<128){ignored=io_set(0,4097+i,256+i);i=i+1;}
    return io_error(code,-1,17);
}
"""
    module = command([stream, "--compiler"], source)
    for level in (0, 2):
        _, exe = compile_module(folder, "diagnostic-failure", module, level, tools)

        def check(code, count, expected, *args, status=1):
            result = command([exe, *args], struct.pack(">hB", code, count), status)
            assert result == expected, (code, count, args, result)

        note = bytes(range(128))
        for code in (100, 200, 301, 302, 400, 401, 500, 600, 700, 701):
            check(code, 128, f"E{code:04} at [4294967295,17)\n".encode() + note)
        for code in (99, 201, 300, 303, 399, 402, 501, 601, 699, 702):
            check(code, 1, f"E{code:04} at [4294967295,17)\n".encode())
        message = b"E0302 at [4294967295,17)\n"
        check(10302, 1, message + note[:1])
        for count in (0, 129, 255):
            check(302, count, message)
        check(302, 1, b"", "--check-json", "name")
        check(302, 1, message + note[:1], "--prove-entry", "abc")
        check(302, 1, b"", "--prove-entry", "abcd")
        check(-302, 1, b"T0302 at [4294967295,17)\n", "--check-json", "name", status=101)
        check(0, 1, b"c100: invalid scalar invocation\n", "--check-json", "name", status=2)
        check(-10000, 1, b"", status=2)

        # The detail handler's own depth guard must drop only the note.
        start = b"call i64 @extra142(i32 0,"
        assert module.count(start) == 1
        limited = module.replace(start, start.replace(b"i32 0", b"i32 512"))
        _, exe = compile_module(folder, "diagnostic-depth", limited, level, tools)
        check(302, 128, message)


def service_startup(folder, stream, tools):
    """Observe real bridge selection before any server starts listening."""
    import shutil
    program = b"""module service;
i32 io_mode(){return 0;}
i32 io_async(i32 a,i32 b){return 0;}
i32 io_lock(i32 action,i32 a,i32 b){return 0;}
i32 main(){
    i32 mode=io_mode();
    if(mode==57 || mode==70 || mode==80){return mode;}
    return mode+io_lock(23,0,0)*2+io_lock(20,0,0)*8+io_async(0,0)*16;
}
"""
    module = command([stream, "--compiler"], program)
    proof = ["--require-cert", "name", "artifact"]
    for level in (0, 2):
        _, exe = compile_module(folder, "service-modes", module, level, tools)

        def check(status, *args):
            assert not command([exe, *args], b"", status)

        check(57, "--stdio", stream)
        check(80, "--stdio", stream, folder)
        check(70, "--mcp", stream, folder)
        check(2, "--mcp", stream)
        check(2, "--stdio", stream, folder, "extra")
        check(56, "--live", "app")
        # Mailbox allocation failure is terminal, even with empty input.
        log = folder / "mailbox.trace"
        args = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=mmap",
                "-e", "inject=mmap:error=ENOMEM:when=1", exe, "--live", "app"]
        assert not command(args, b"", 2)
        trace = log.read_text()
        assert "mmap(NULL, 8192, PROT_READ|PROT_WRITE, MAP_SHARED|MAP_ANONYMOUS" in trace and "INJECTED" in trace, trace
        check(64, "--live", "app", *proof)
        check(72, "--live", "app", "--derive-cert", "name")
        check(2, "--live", "app", "--derive-cert", "")
        check(2, "--live", "app", "--derive-cert", "name", "artifact")
        check(2, "--live", "app", *proof[:-1])
        check(2, "--live", "app", "--require", "name", "artifact")
        check(60, "--client", "name", "stop")
        check(2, "--client", "name")
        check(2, "--client", "name", *(["x"]*65))
        for watch, bonus in (("", 2), ("-watch", 6)):
            check(56 + bonus, "--serve" + watch, "name", "app")
            check(56 + bonus + 8, "--serve" + watch, "name", "app", *proof)
            derived = ["--derive-cert","midpoint"]
            check(56 + bonus + 16, "--serve" + watch, "name", "app", *derived)
            check(2, "--serve" + watch, "name", "app", "--derive-cert", "")
            check(2, "--serve" + watch, "name", "app", *derived, "artifact")
            check(2, "--serve" + watch, "name", "app", "--async", "job")
            for lock, profile in (("", 90), ("-locked", 91)):
                mode = "--serve-project" + watch + lock
                check(profile + bonus, mode, "name")
                check(profile + bonus + 8, mode, "name", *proof)
                check(profile + bonus + 16, mode, "name", "--async", "job")
                check(profile + bonus + 32, mode, "name", "--async", "job", *derived)
                check(profile + bonus + 16, mode, "name", tools["C100_LLC"], tools["C100_LD"], *derived)
                check(2, mode, "name", *proof, *derived)
                check(profile + bonus, mode, "name", tools["C100_LLC"], tools["C100_LD"])
                check(2, mode, "name", "--async", "")
                check(2, mode, "name", *proof[:-1])
                mode = "--serve-file" + watch + lock
                names = ["source", "pin"] if lock else ["source"]
                check(profile + bonus, mode, *names, "name")
                check(profile + bonus + 8, mode, *names, "name", *proof)
                check(profile + bonus + 16, mode, *names, "name", *derived)
                check(profile + bonus, mode, *names, "name", tools["C100_LLC"], tools["C100_LD"])
                check(2, mode, *names)
                check(2, mode, *names, "name", "--async", "job")
                check(2, mode, *names, "name", *proof[:-1])
                for index in range(len(names)):
                    check(2, mode, *names[:index], "../outside", *names[index+1:], "name")


def reader_probe(stream, program):
    module = command([stream, "--compiler"], program)
    # io_mode exposes the service in preference to its reader. Include
    # the raw reader too so directory grants cannot accidentally widen.
    head = b"define internal i32 @io_mode(i32 %depth) {\n  %mode = load i32, ptr @mode"
    assert module.count(head) == 1
    return module.replace(head, head + b"\n  %reader = call i32 @io_write(i32 0, i32 %mode)")


def multi_options(folder, stream, tools):
    """Expose the reader, interface and staged bytes after real argument parsing."""
    source = b"""module multi;
i32 io_mode(){return 0;}
i32 io_async(i32 a,i32 b){return 0;}
i32 io_write(i32 a){return 0;}
i32 io_finish(){return 0;}
i32 main(){
    i32 n=io_write(io_mode());
    n=io_write(io_async(0,0));
    i32 size=io_async(-2,-2);
    i32 i=0;
    while(i<size){n=io_write(io_async(-2,i));i=i+1;}
    return io_finish();
}
"""
    module = reader_probe(stream, source)
    reports = {
        "--c-api": 31, "--c-api-header": 32, "--c-api-project-locked": 117,
        "--c-api-header-project-locked": 118, "--document": 89,
        "--format-project": 100, "--check-json": 131, "--scan-graph": 127,
        "--prove-entry": 128, "--bindings": 147, "--inventory-locked": 95,
        "--inventory-strict-locked": 96, "--inventory-expired-locked": 97,
    }
    for level in (0, 2):
        _, exe = compile_module(folder, "multi-options", module, level, tools)

        def check(mode, expected, *args, task=False):
            actual = command([exe, *args])
            reader = 8 if mode in (31, 32, 51) else 15
            assert actual == bytes([reader, mode, int(task)]) + expected, args[0]

        def denied(*args):
            assert not command([exe, *args], b"", 2)

        # Preserve the exact graph reader and task selection. Mode 17
        # writes a lock. CPU logs reserve standard streams for the runtime.
        for flag, mode in (("--threads-project",15), ("--threads-project-locked",18),
                           ("--threads-lock-project",17), ("--threads-project-locked-record",18),
                           ("--threads-project-locked-replay",18)):
            for suffix in ([], ["--stdin"]):
                args = [flag, "--async", "job", *suffix]
                if suffix and (mode == 17 or flag.endswith(("-record", "-replay"))):
                    denied(*args)
                else:
                    assert command([exe, *args]) == bytes([mode, mode, 1])
            for option in ("--print-result", "--input-file", "--input-tcp"):
                denied(flag, "--async", "job", option)
            denied(flag, "--async", "job", "--input-hex", "ff")
            denied(flag, "--async", "--stdin")
        words = ["a", "", "b c"]
        payload = b"a\0\0b c\0"
        for flag, mode in reports.items():
            check(mode, payload, flag, *words)
        for flag, mode in (("--eval", 51), ("--eval-project", 53), ("--eval-project-locked", 55)):
            check(mode, payload, flag, *words)
            check(mode, b"x\0"*67, flag, *(["x"]*67))
            denied(flag, *(["x"]*68))
            if mode != 51:
                check(mode, b"\0\xff", flag, "--async", "job", "--input-hex", "00ff", task=True)
                denied(flag, "--async", "job", "--input-hex", "0")
                denied(flag, "--async", "job", "--input-hex", "zz")
        check(89, b"x\0"*65, "--document", *(["x"]*65))
        denied("--document", *(["x"]*66))
        check(131, b"a"*32767+b"\0", "--check-json", "a"*32767)
        denied("--check-json", "a"*32768)
        for suffix, mode, names in (("", 90, ["app"]), ("-locked", 91, ["app", "pins"])):
            check(mode, b"", "--live-file" + suffix, *names)
            derived = ["--derive-cert", "proof"]
            check(mode, payload, "--watch-file" + suffix, *names, *words)
            check(mode, payload, "--watch-file" + suffix, *names, *derived, *words)
            check(mode, payload, "--watch-project" + suffix, "--async", "job", *derived, *words, task=True)
            denied("--watch-file" + suffix, *names, *derived)
            denied("--watch-project" + suffix, "--derive-cert", "", "status")
            check(mode, payload, "--watch-project" + suffix, *words)
            check(mode, b"go\0", "--watch-project" + suffix, "--async", "job", "go", task=True)
            denied("--live-file" + suffix, *names, "extra")
            denied("--watch-file" + suffix, *names, "--async", "job", "go")
            denied("--watch-project" + suffix, "--async", "job")
        guarded = ["--watch-file-locked", "app", "pins", "--native", tools["C100_LLC"],
                   tools["C100_LD"], "--require-cert", "fn", "proof"]
        check(91, b"x\0"*66, *guarded, *(["x"]*66))
        denied(*guarded, *(["x"]*67))
        fresh = [*guarded[:-3], "--derive-cert", "fn"]
        check(91, b"x\0"*66, *fresh, *(["x"]*66))
        denied(*fresh, *(["x"]*67))
        denied("--live-file", "a/b")
        denied("--watch-file-locked", "app", "..", "go")


def single_options(folder, stream, tools):
    """Exercise each production flag with the compiler's actual host callbacks."""
    program = b"""module singles;
i32 io_mode(){return 0;}
i32 io_host(){return 0;}
i32 io_async(i32 a,i32 b){return 0;}
i32 io_write(i32 a){return 0;}
i32 io_finish(){return 0;}
i32 main(){
    i32 n=io_write(io_mode());
    n=io_write(io_host());
    n=io_write(io_async(-9,-9));
    return io_finish();
}
"""
    module = reader_probe(stream, program)
    # Reader, reported mode, compiler privilege and printing were recorded
    # from the preceding raw adapter. Keep these independent of the packer.
    expected = {
        "--archive": (8, 66, 0, 0),
        "--bundle": (8, 155, 0, 0),
        "--inventory-locked": (15, 95, 0, 0),
        "--inventory-strict-locked": (15, 96, 0, 0),
        "--inventory-expired-locked": (15, 97, 0, 0),
        "--certificate-coverage": (8, 72, 0, 0),
        "--certificate-coverage-project": (15, 73, 0, 0),
        "--certificate-coverage-project-locked": (15, 74, 0, 0),
        "--isolated": (8, 142, 0, 0),
        "--isolated-result": (8, 143, 0, 1),
        "--serial": (8, 8, 0, 7),
        "--serial-result": (8, 8, 0, 8),
        "--serial-project": (15, 15, 0, 7),
        "--serial-project-result": (15, 15, 0, 8),
        "--serial-project-locked": (18, 18, 0, 7),
        "--serial-project-locked-result": (18, 18, 0, 8),
        "--threads-once": (8, 8, 0, 10),
        "--threads-once-result": (8, 8, 0, 11),
        "--threads": (8, 156, 0, 0),
        "--threads-result": (8, 157, 0, 1),
        "--threads-project": (15, 15, 0, 4),
        "--threads-project-result": (15, 15, 0, 5),
        "--threads-project-locked": (18, 18, 0, 4),
        "--threads-project-locked-result": (18, 18, 0, 5),
        "--compiler": (8, 8, 1, 0),
        "--emit-llvm": (8, 8, 0, 3),
        "--print-result": (8, 8, 0, 1),
        "--test-print-result": (8, 8, 0, 2),
        "--modules": (10, 10, 0, 0),
        "--modules-print-result": (10, 10, 0, 1),
        "--check": (1, 1, 0, 0),
        "--editor-buffer": (1, 149, 0, 0),
        "--tokens": (2, 2, 0, 0),
        "--check-modules": (11, 11, 0, 0),
        "--lock": (12, 12, 0, 0),
        "--check-locked": (13, 13, 0, 0),
        "--locked": (14, 14, 0, 0),
        "--locked-print-result": (14, 14, 0, 1),
        "--project": (15, 15, 0, 0),
        "--project-print-result": (15, 15, 0, 1),
        "--check-project": (16, 16, 0, 0),
        "--lock-project": (17, 17, 0, 0),
        "--project-emit-llvm": (15, 15, 0, 3),
        "--project-locked": (18, 18, 0, 0),
        "--project-locked-print-result": (18, 18, 0, 1),
        "--check-project-locked": (19, 19, 0, 0),
        "--project-locked-emit-llvm": (18, 18, 0, 3),
        "--c-api": (8, 31, 0, 0),
        "--c-api-header": (8, 32, 0, 0),
        "--c-imports": (10, 33, 0, 0),
        "--c-header": (10, 34, 0, 0),
        "--linux-loopback-tls": (10, 39, 0, 0),
        "--linux-loopback": (10, 35, 0, 0),
        "--linux-loopback-project": (15, 36, 0, 0),
        "--linux-loopback-project-locked": (15, 37, 0, 0),
        "--linux-loopback-lock": (15, 38, 0, 0),
        "--linux-loopback-tls-project": (15, 40, 0, 0),
        "--linux-loopback-tls-project-locked": (15, 41, 0, 0),
        "--linux-loopback-tls-lock": (15, 42, 0, 0),
        "--c-imports-project": (15, 108, 0, 0),
        "--c-imports-project-locked": (15, 109, 0, 0),
        "--c-header-project": (15, 110, 0, 0),
        "--c-header-project-locked": (15, 111, 0, 0),
        "--c-imports-lock": (15, 112, 0, 0),
        "--c-api-project-locked": (15, 117, 0, 0),
        "--c-api-header-project-locked": (15, 118, 0, 0),
        "--transform": (10, 45, 0, 0),
        "--transform-aarch64": (10, 46, 0, 0),
        "--transform-project": (15, 132, 0, 0),
        "--transform-project-locked": (15, 133, 0, 0),
        "--transform-aarch64-project": (15, 134, 0, 0),
        "--transform-aarch64-project-locked": (15, 135, 0, 0),
        "--transform-aarch64-lock-project": (15, 136, 0, 0),
        "--interpret": (8, 50, 0, 0),
        "--test-interpret": (8, 50, 0, 0),
        "--interpret-project": (15, 52, 0, 0),
        "--interpret-project-locked": (15, 54, 0, 0),
        "--editor-check": (15, 81, 0, 0),
        "--editor-symbols": (15, 82, 0, 0),
        "--project-navigation": (15, 86, 0, 0),
        "--navigation": (8, 85, 0, 0),
        "--version": (8, 148, 0, 0),
        "--symbols": (8, 71, 0, 0),
        "--format-map": (8, 87, 0, 0),
        "--live-project": (15, 90, 0, 0),
        "--live-project-locked": (15, 91, 0, 0),
    }
    for level in (0, 2):
        _, exe = compile_module(folder, "single-options", module, level, tools)
        for flag, result in expected.items():
            assert command([exe, flag]) == bytes(result), flag
        for flag in ("", "--test-case", "--extend", "--compilerx", "--inventory", "--ver"):
            assert not command([exe, flag], b"", 2)
        # Reporting the version must not wait for stdin to reach EOF.
        with subprocess.Popen([exe, "--version"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
            try:
                assert child.wait(timeout=8) == 0
                assert child.stdout.read() == bytes(expected["--version"]) and not child.stderr.read()
            finally:
                if child.poll() is None:
                    child.kill()


def pair_startup(folder, stream, tools):
    """Observe startup and the clocks without compiling benchmark guests."""
    import shutil

    source = b"""module pair;
i32 io_mode(){return 0;}
i32 io_lock(i32 action,i32 a,i32 b){return 0;}
i32 main(){
    i32 role=io_lock(23,0,0);
    i32 rooted=0;
    if(role==4){
        rooted=io_lock(40,5,0);
        if(io_lock(40,0,0)!=0 || io_lock(40,1,0)<0){return 99;}
        if(io_lock(40,2,0)<0 || io_lock(40,3,0)<0){return 99;}
    }
    return io_mode()+rooted+role*2+io_lock(30,0,0)*4+io_lock(20,0,0)*16;
}
"""
    module = command([stream, "--compiler"], source)
    compiler, linker = tools["C100_LLC"], tools["C100_LD"]
    proof = ["--require-cert", "fn", "artifact"]
    derive = ["--derive-cert", "fn"]
    for level in (0, 2):
        _, exe = compile_module(folder, "startup-pair", module, level, tools)

        def check(status, *args):
            assert not command([exe, *args], b"", status)

        for suffix, profile in (("", 90), ("-locked", 91)):
            check(profile + 16, "--live-project" + suffix, *proof)
            check(profile + 32, "--live-project" + suffix, *derive)
            check(2, "--live-project" + suffix, "--derive-cert", "")
            names = ["app", "pins"] if suffix else ["app"]
            for options in ([], ["--native", compiler, linker]):
                check(profile + 32 + (4 if options else 0), "--live-file" + suffix, *names, *options, *derive)
                check(2, "--live-file" + suffix, *names, *options, "--derive-cert", "")
            for bonus, proof_args in ((0, []), (16, proof), (32, derive)):
                check(profile + 4 + bonus, "--live-project-native" + suffix,
                      compiler, linker, *proof_args)
                check(56 + 4 + bonus, "--live-native", "file", compiler, linker, *proof_args)
        for backend, paths in (("", []), ("-native", [compiler, linker])):
            side = ["before", "after", *paths]
            cost = 8 + (4 if paths else 0)
            check(56 + cost, "--bench" + backend, *side)
            project = "--bench-project" + backend
            check(91 + cost, project, *side)
            check(91 + cost + 16, project, *side, *proof)
            check(91 + cost + 32, project, *side, *derive)
            root = "--bench-rooted" + backend
            check(91 + cost + 1, root, *side, "main.c100")
            check(91 + cost + 17, root, *side, *proof, "api.c100")
            check(91 + cost + 33, root, *side, *derive, "api.c100")
            for bad in (["--derive-cert", "", "api.c100"], [*derive, "a/b"],
                        [*proof, ".."], [*proof, *derive, "api.c100"],
                        ["--require-cert", "fn", "api.c100"]):
                check(2, root, *side, *bad)
            for name in ([], [""], [".."], ["a/b"], ["main", "extra"]):
                check(2, root, *side, *name)
            for option in (proof, derive):
                check(2, "--bench" + backend, *side, *option)
            for bad in (["--require-cert", "fn"], ["--derive-cert", "fn", "extra"],
                        ["wrong", "fn"], ["wrong", "fn", "path"]):
                check(2, project, *side, *bad)
        check(2, "--live-project", "--require-cert", "fn")
        check(2, "--live-project-native", compiler)
        check(2, "--live-native", "file", compiler, linker, "--derive-cert", "")
        check(2, "--bench-native", "before", "after", "relative", linker)
        check(2, "--bench-native", "before", "after", compiler, folder)
        # Failed start/stop samples and peak RSS queries must terminate
        # the benchmark before a partial timing report can be returned.
        for call in ("clock_gettime", "getrusage"):
            for when in (1, 2):
                log = folder / "timer.trace"
                args = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=" + call,
                        "-e", f"inject={call}:error=EIO:when={when}", exe, "--bench", "before", "after"]
                assert not command(args, b"", 2)
                assert "EIO" in log.read_text() and "INJECTED" in log.read_text()


def startup_prefix(folder, stream, tools):
    """Exercise the real raw argv table and observe the committed prefix effects."""
    source = b"module prefix;i32 main(){return 99;}"
    module = command([stream, "--compiler"], source)
    # Exit just after startup has consumed the prefix, before opening files,
    # starting any live sessions or needing an actual project.
    fixture = b"define internal void @startup_fixture(i32 %depth) {\n  call void @c100_fixture()"
    entry = b"define internal void @init(ptr %raw) {\nentry:"
    reader = b"define internal i64 @startup_dispatch(i32 %depth, i64 %base, i64 %argc) {"
    assert module.count(fixture) == module.count(entry) == module.count(reader) == 1
    module = module.replace(fixture, fixture + b"\n  store i32 2, ptr @extend_enabled")
    module = module.replace(entry, b"@test_stack = internal global ptr null\n" + entry +
                            b"\n  store ptr %raw, ptr @test_stack")
    module = module.replace(reader, reader + b"""
  %raw = load ptr, ptr @test_stack
  %total = load i64, ptr %raw
  %stack = inttoptr i64 %base to ptr
  %saved = load i64, ptr %stack
  %growth = load i32, ptr @extend_enabled
  %printing = load i1, ptr @test_native
  %print_bit = select i1 %printing, i32 4, i32 0
  %effect = or i32 %growth, %print_bit
  %consumed = icmp ne ptr %stack, %raw
  %expected = zext i1 %consumed to i64
  %removed = sub i64 %total, %argc
  %shift = getelementptr i64, ptr %raw, i64 %expected
  %exact = icmp eq ptr %stack, %shift
  %stored = icmp eq i64 %saved, %argc
  %paired = and i1 %exact, %stored
  %counted = icmp eq i64 %expected, %removed
  %consistent = and i1 %paired, %counted
  %distance = select i1 %consumed, i32 16, i32 8
  %observed = or i32 %distance, %effect
  %status = select i1 %consistent, i32 %observed, i32 99
  call void @exit(i32 %status)""")
    for level in (0, 2):
        _, exe = compile_module(folder, "test-prefix", module, level, tools)

        def check(status, *args):
            assert not command([exe, *args], b"", status)

        check(8)
        check(8, "--project", "--async", "task")
        for flag in ("--live", "--live-native", "--live-project", "--live-project-locked",
                     "--live-project-native", "--live-project-native-locked", "--serve",
                     "--serve-watch", "--serve-project", "--serve-project-locked",
                     "--serve-project-watch", "--serve-project-watch-locked", "--watch-file",
                     "--watch-file-locked", "--watch-project", "--watch-project-locked",
                     "--live-file", "--live-file-locked", "--serve-file", "--serve-file-locked",
                     "--serve-file-watch", "--serve-file-watch-locked"):
            check(17, "--extend", flag)
        for denied in ("--project", "--extend", "--test-case", "--live-project-watch", "--watch"):
            check(2, "--extend", denied)
        for suffix in ("", "-locked"):
            check(18, "--test-case", "--interpret-project" + suffix)
            check(20, "--test-case", "--project" + suffix + "-print-result")
            check(20, "--test-case", "--threads-project" + suffix + "-result")
            check(20, "--test-case", "--serial-project" + suffix + "-result")
            check(2, "--test-case", "--serial-project" + suffix)
            check(2, "--test-case", "--serial-project" + suffix + "-result", "--async", "run")
            check(2, "--test-case", "--threads-project" + suffix)
            check(2, "--test-case", "--threads-project" + suffix + "-result", "--async", "run")
            check(18, "--test-case", "--eval-project" + suffix, "--async", "run", "0", "1")
            for script in ([], ["--input-hex", "00"]):
                check(20, "--test-case", "--project" + suffix, "--async", "run",
                      *script, "--print-result")
        check(18, "--test-case", "--eval-project", "run", "--example", "0")
        for args in (["--interpret-project", "extra"],
                     ["--project", "--async", "run", "--stdin"],
                     ["--project", "--async", "run", "extra", "--print-result"],
                     ["--eval-project", "run", "--example"],
                     ["--eval-project-locked", "run", "--example", "0"],
                     ["--eval-project", "--async", "run", "1"],
                     ["--project", "--print-result"], ["--extend", "--live"]):
            check(2, "--test-case", *args)


def editor_routing(folder, stream, tools):
    """Test the real compiler-mode IO interface under all three server profiles."""
    program = b"""module route;
i32 io_lock(i32 action,i32 a,i32 b){return 0;}
i32 main(){
    i32 op=io_lock(10,0,0);
    if(op==1){
        #check(io_lock(21,0,255)==0);
        #check(io_lock(20,0,-1)==255);
        #check(io_lock(21,67108863,17)==0);
        #check(io_lock(20,67108863,256)==17);
        return 0;
    }
    if(op==2){return io_lock(20,-1,0);}
    if(op==3){return io_lock(20,67108864,0);}
    if(op==4){return io_lock(21,0,-1);}
    if(op==5){return io_lock(21,0,256);}
    if(op==6){return io_lock(21,67108864,0);}
    i32 response=io_lock(op,0,0);
    if(op==48){#check(response>0);return 0;}
    return 99;
}
"""
    module = command([stream, "--compiler"], program)
    for level in (0, 2):
        _, exe = compile_module(folder, "editor-routing", module, level, tools)
        for args in (["--stdio", stream], ["--stdio", stream, folder], ["--mcp", stream, folder]):
            launch = [exe, *args]
            assert not command(launch, b"\x01")
            for denied in (2, 3, 4, 5, 6, 17, 39):
                assert not command(launch, bytes([denied]), 2)
            # Only MCP exposes its compiler's minor release.
            assert not command(launch, bytes([48]), 0 if args[0] == "--mcp" else 2)


def editor_startup(folder, stream, tools):
    """Observe real startup and unwind with a compiler-mode program that immediately exits."""
    import shutil

    module = command([stream, "--compiler"], b"module startup;i32 main(){return 0;}")
    checker = folder / "pinned checker"
    checker.write_bytes(b"unused")
    alias = folder / "checker link"
    alias.symlink_to(checker)
    frame = folder / "launch frame"
    log = folder / "startup.trace"

    def launch(*args, acquired, reject=False, fault=None, library=None):
        trace = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=open,fstat,read,close"]
        if fault:
            trace.extend(["-e", "inject=" + fault])
        cmd = [*trace, exe, *args]
        if library is not None:
            frame.write_bytes(b"X"*library)
            cmd = ["/bin/sh", "-c", 'exec 9< "$1"; shift; exec "$@"', "startup", frame, *cmd]
        assert not command(cmd, status=2 if reject else 0)
        data = log.read_text()
        assert not fault or "(INJECTED)" in data, data
        opened = re.findall(r"^open\(.*\) += (\d+)$", data, re.M)
        assert len(opened) == acquired, (args, data)
        closed = ["9"] if library is not None else []
        if reject:
            closed += opened[::-1]
        assert closed_fds(data) == closed, (args, data)
        if library is not None and opened:
            assert data.index("close(9)") < data.index("open("), data
        if opened:
            assert data.count("O_NOFOLLOW") == data.count("open("), data

    for level in (0, 2):
        _, exe = compile_module(folder, "editor-start", module, level, tools)
        checker.chmod(0o600)
        launch("--stdio", checker, acquired=1, reject=True)
        checker.chmod(0o700)
        launch("--stdio", alias, acquired=1, reject=True)
        launch("--stdio", folder, acquired=1, reject=True)
        launch("--stdio", checker, acquired=1)
        launch("--stdio", checker, acquired=1, reject=True, fault="fstat:error=EIO:when=1")
        launch("--mcp", checker, acquired=0, reject=True)
        launch("--mcp", checker, folder, folder, "--graph", acquired=3, reject=True)
        launch("--stdio", checker, folder, folder, "--graph", acquired=3)
        args = ["--mcp", checker, folder, folder, "--entry", folder]
        launch(*args, acquired=4)
        for nth in range(1, 5):
            launch(*args, acquired=nth-1, reject=True, fault=f"open:error=EACCES:when={nth}")
        launch("--mcp-library", checker, folder, acquired=0, reject=True, library=1)
        launch("--lsp-library", checker, acquired=1, library=1)
        for n in (0, 400000, 400001):
            valid = n == 400000
            launch("--mcp-library", checker, folder, folder, acquired=3 if valid else 0,
                   reject=not valid, library=n)


def mcp_source(folder, module, tools):
    """Check identity and size stability, confinement and exact descriptor cleanup."""
    import shutil

    probe = adapter_probe(module, (
        b"exit", b"live_sys", b"entry_readonly", b"watch_info", b"snapshot_close",
        b"mcpin110", b"mcp_stat", b"mcp_bytes", b"mcp_read"))
    probe += b"".join(s for s in module.splitlines(keepends=True)
                      if s.startswith((b"@product =", b"@mcp_root =", b"@mcp_how =")))
    probe += b"""
define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {
  call void @exit(i32 98)
  unreachable
}
define void @c100_start(ptr %stack) noreturn {
  store i64 3, ptr @mcp_root
  %path = getelementptr i8, ptr @product, i64 30000000
  store i8 97, ptr %path
  %n = call i32 @mcp_read()
  %failed = icmp eq i32 %n, -1
  %full = icmp eq i32 %n, 4194304
  %small = select i1 %full, i32 4, i32 %n
  %result = select i1 %failed, i32 9, i32 %small
  call void @exit(i32 %result)
  unreachable
}
"""
    project = folder / "mcp sources"
    project.mkdir()
    source = project / "a"
    log = folder / "mcp-source.trace"

    def snapshot(status, *, fault=None, reads=1, opens=1, when=1):
        trace = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=openat2,fstat,read,close"]
        if fault:
            trace.extend(["-e", "inject=" + fault + f":when={when}"])
        args = ["/bin/sh", "-c", 'exec 3< "$1"; shift; exec "$@"', "mcp", project, *trace, exe]
        assert not command(args, status=status)
        data = log.read_text()
        assert not fault or "(INJECTED)" in data, data
        for flag in ("RESOLVE_BENEATH", "RESOLVE_NO_XDEV", "RESOLVE_NO_SYMLINKS"):
            assert flag in data, data
        opened = re.findall(r"^openat2\(3, .*\) += (\d+)$", data, re.M)
        assert len(opened) == opens and closed_fds(data) == opened[::-1], data
        assert data.count("read(") == reads, data

    for level in (0, 2):
        _, exe = compile_module(folder, "mcp-read", probe, level, tools)
        source.write_bytes(b"abc")
        snapshot(3, opens=2)
        snapshot(9, fault="openat2:error=ENOENT", when=2)
        snapshot(9, fault="fstat:error=EIO", when=2, opens=2)
        for index in (1, 2):
            snapshot(9, fault="close:error=EINTR", when=index, opens=2)
        snapshot(9, fault="openat2:error=EACCES", opens=0, reads=0)
        snapshot(9, fault="fstat:error=EIO", reads=0)
        for fault in ("read:error=EIO", "read:retval=2", "read:retval=4"):
            snapshot(9, fault=fault)
        for size, status in ((0, 0), (4194304, 4), (4194305, 9)):
            with source.open("wb") as f:
                f.truncate(size)
            snapshot(status, reads=int(size <= 4194304), opens=1 + int(size <= 4194304))
        source.unlink()
        os.mkfifo(source)
        snapshot(9, reads=0)
        source.unlink()
        source.symlink_to(".")
        snapshot(9, opens=0, reads=0)
        source.unlink()

        # Change the real entry right after the read, before the second
        # openat2. An identical replacement tests inode identity. Writing
        # through fd 4 with an old mtime tests a same-length in-place edit.
        finish = b"  ret i64 %count"
        assert probe.count(finish) == 1
        for action, syscall in (
            ("replace", b"i64 264, i64 3, i64 %b, i64 3, i64 %a, i64 0, i64 0"),
            ("rewrite", b"i64 18, i64 4, i64 %b, i64 1, i64 0, i64 0, i64 0"),
        ):
            source.write_bytes(b"abc")
            os.utime(source, (1, 1))
            (project / "b").write_bytes(b"abc")
            os.utime(project / "b", (1, 1))
            injected = probe.replace(finish, b"""
  %a = ptrtoint ptr @old_name to i64
  %b = ptrtoint ptr @new_name to i64
  %change = call i64 @live_sys(""" + syscall + b""")
  %changed = icmp sge i64 %change, 0
  br i1 %changed, label %done, label %bad
bad:
  call void @exit(i32 97)
  unreachable
done:
  ret i64 %count""") + br"""
@old_name = private constant [2 x i8] c"a\00"
@new_name = private constant [2 x i8] c"b\00"
"""
            _, mutant = compile_module(folder, "mcp-" + action, injected, level, tools)
            command(["/bin/sh", "-c", 'exec 3< "$1" 4<> "$1/a"; exec "$2"',
                     "edit", project, mutant], status=9)
            assert source.read_bytes() == (b"abc" if action == "replace" else b"bbc")
            assert (project / "b").exists() == (action == "rewrite")


def mcp_requests(folder, stream):
    """Check raw MCP child selection, staging and replay independently of the launcher."""
    import json
    import shutil

    project = folder / "mcp child"
    project.mkdir()
    entry = project / "main.c100"
    entry.write_bytes((ROOT / "examples/midpoint.c100").read_bytes())
    proof = project / "proof"
    proof.write_bytes(b"")
    log = folder / "mcp-child.trace"

    def child(mode, *args, status=0, fault=None):
        trace = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=openat2,dup2,read,close"]
        if fault:
            trace.extend(["-e", "inject=" + fault])
        cmd = ["/bin/sh", "-c", 'exec 3< "$1" 4< "$1" 5< "$1" 6< "$2"; shift 2; exec "$@"',
               "child", project, proof, *trace, stream, mode, *args]
        response = command(cmd, status=status)
        data = log.read_text()
        assert not fault or "(INJECTED)" in data, data
        return response, data

    for mode, args in (
            ("--mcp-file", ["--editor-check"]),
            ("--mcp-file", ["--editor-replay", "midpoint"]),
            ("--mcp-file", ["--editor-bindings", "--async", "task"]),
            ("--mcp-main", ["--editor-bindings", "--async", ""]),
            ("--mcp-main", ["--editor-bindings", "--entry", "task"]),
            ("--mcp-main", ["--editor-certify"]),
            ("--mcp-file", ["--editor-inventory-strict", "midpoint"]),
            ("--mcp-locked", ["--editor-inventory-strict", "--async", "task"]),
            ("--mcp-main", ["--editor-inventory-strict", "--locked"]),
            ("--mcp-locked", ["--editor-check", "extra"]),
            ("--mcp-locked", ["--unknown"])):
        error, data = child(mode, *args, status=2)
        assert not error and not data, (mode, args, data)

    verified, data = child("--mcp-main", "--editor-inventory-strict")
    inventory = json.loads(verified)
    assert inventory["strict"] and inventory["ok"] and "read(6," not in data

    replay = ("--mcp-main", "--editor-replay", "midpoint")
    certificate, data = child("--mcp-main", "--editor-certify", "midpoint")
    assert certificate.startswith(b"C100-CERT 1\n") and "read(6," not in data
    proof.write_bytes(certificate)
    report, data = child(*replay)
    assert json.loads(report)["certificate"] == "checked"
    assert data.index("dup2(") < data.index("read(6,") < data.index("close(6)") < data.index("read(0,"), data
    for fault in ("dup2:error=EBADF:when=1", "read:error=EIO:when=1", "close:error=EINTR:when=1"):
        error, data = child(*replay, status=2, fault=fault)
        assert not error and "read(0," not in data, data
        assert data.count("close(6)") == int(not fault.startswith("dup2")), data
    for invalid in (b"", b"x"*8193):
        proof.write_bytes(invalid)
        error, data = child(*replay, status=2)
        assert not error and data.count("close(6)") == 1 and "read(0," not in data, data

    entry.write_bytes(b"module jobs;async i32 work(){return 0;}")
    result, _ = child("--mcp-main", "--editor-bindings", "--async", "work")
    bindings = json.loads(result)
    assert bindings["ok"] and bindings["scope"] == "bindings"
    assert any(s["name"] == "work" for s in bindings["symbols"])


def editor_arguments(folder, module, tools):
    """Inspect the actual argv at execveat, without launching a checker."""
    import json
    import shutil

    probe = adapter_probe(module, (b"exit", b"live_sys", b"cmdls109", b"editor_invoke", b"editor_exec"))
    table = next(s for s in module.splitlines(keepends=True) if s.startswith(b"@editor_args ="))
    names = set(re.findall(rb"@\w+", table))
    names.update((b"@interface", b"@entry_kind", b"@editor_fd", b"@editor_path", b"@editor_name"))
    probe += b"".join(s for s in module.splitlines(keepends=True)
                      if s.startswith(b"@") and s.partition(b" ")[0] in names)
    probe += b"""
define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {
  call void @exit(i32 98)
  unreachable
}
define internal i64 @editor_fds(i32 %depth, i64 %fd, i64 %action, i64 %length) {
  ret i64 %fd
}
define void @c100_start(ptr %stack) noreturn {
entry:
  store i64 7, ptr @editor_fd
  br label %fill
fill:
  %i = phi i64 [30004096, %entry], [%next, %fill]
  %slot = getelementptr i8, ptr @product, i64 %i
  store i8 120, ptr %slot
  %next = add i64 %i, 1
  %more = icmp ult i64 %next, 30004224
  br i1 %more, label %fill, label %requests
requests:
"""
    name = "x"*127
    cases = [(57, 0, 22, ["--editor-buffer"]), (57, 0, 27, ["--navigation"])]
    for kind, scope in enumerate(([], ["--entry"], ["--locked"], ["--graph"])):
        for op, tool in ((22, "--editor-check"), (27, "--project-navigation")):
            cases.append((80, kind, op, [tool, *scope]))
        if kind:
            cases.append((80, kind, 46, ["--editor-snapshot", *scope]))
    for kind, scope in enumerate(("--mcp-file", "--mcp-main", "--mcp-locked")):
        for op, tool in ((22, "check"), (24, "symbols"), (25, "certify"), (26, "replay"),
                         (44, "inventory"), (45, "coverage"), (47, "bindings"), (49, "inventory-strict")):
            args = [scope] if kind or op >= 44 else []
            args.append("--editor-" + tool)
            if op in (25, 26):
                args.append(name)
            cases.append((70, kind, op, args))
    cases.extend([(57, 0, 25, None), (70, 0, 46, None), (80, 0, 49, None), (80, 4, 22, None)])
    expected = []
    for service, kind, op, args in cases:
        probe += (f"  store i32 {service}, ptr @interface\n  store i32 {kind}, ptr @entry_kind\n"
                  f"  call void @editor_invoke(i32 0, i64 {op}, i64 17)\n").encode()
        if args:
            expected.append(["c100-ir", *args])
    probe += b"  call void @exit(i32 0)\n  unreachable\n}\n"
    log = folder / "argv.trace"
    for level in (0, 2):
        _, exe = compile_module(folder, "editor-argv", probe, level, tools)
        assert not command([shutil.which("strace"), "-qq", "-s", "256", "-o", log, "-e",
                            "trace=execveat", "-e", "inject=execveat:error=EBADF", exe])
        lines = log.read_text().splitlines()
        assert len(lines) == len(expected), lines
        for line, args in zip(lines, expected):
            assert line.startswith(f'execveat(7, "", {json.dumps(args)}, NULL, AT_EMPTY_PATH)'), line
            assert "(INJECTED)" in line, line


def editor_descriptors(folder, module, tools):
    """Remap a pinned project and replay proof, failing closed at every step."""
    import shutil

    probe = adapter_probe(module, (
        b"exit", b"live_sys", b"efdes107", b"editor_alarm", b"editor_save", b"editor_duplicate",
        b"editor_create", b"editor_proof", b"editor_fds"))
    probe += b"".join(s for s in module.splitlines(keepends=True) if s.startswith((
        b"@interface =", b"@source =", b"@entry_kind =", b"@editor_flag =",
        b"@mcp_root =", b"@editor_std =", b"@overlay_dir =")))
    probe += b"""
define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {
  call void @exit(i32 98)
  unreachable
}
define void @c100_start(ptr %stack) noreturn {
  store i32 70, ptr @interface
  store i32 2, ptr @entry_kind
  store i64 4, ptr @mcp_root
  store i64 5, ptr @editor_std
  store i64 6, ptr @overlay_dir
  %last = getelementptr i8, ptr @source, i64 8191
  store i8 42, ptr %last
  %exe = call i64 @editor_fds(i32 0, i64 3, i64 26, i64 8192)
  %error = icmp eq i64 %exe, -1
  br i1 %error, label %denied, label %verify
denied:
  call void @exit(i32 2)
  unreachable
verify:
  %fd = icmp eq i64 %exe, 7
  %n = call i64 @live_sys(i64 17, i64 6, i64 ptrtoint(ptr @source to i64), i64 1, i64 8191, i64 0, i64 0)
  %byte = load i8, ptr @source
  %end = icmp eq i8 %byte, 42
  %ok = and i1 %fd, %end
  %status = select i1 %ok, i32 0, i32 99
  call void @exit(i32 %status)
  unreachable
}
"""
    steps = ["alarm", "fcntl", "dup2", "dup2", "dup2", "memfd_create", "pwrite64", "dup2"]
    log = folder / "grants.trace"
    for level in (0, 2):
        _, exe = compile_module(folder, "editor-fds", probe, level, tools)
        for i in range(len(steps) + 1):
            trace = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=alarm,fcntl,dup2,memfd_create,pwrite64"]
            if i:
                op = steps[i - 1]
                fault = "retval=8191" if op == "pwrite64" else "error=EIO"
                trace.extend(["-e", f"inject={op}:{fault}:when={steps[:i].count(op)}"])
            args = ["/bin/sh", "-c", 'exec 3< /dev/null 4< . 5< . 6< .; exec "$@"',
                    "grants", *trace, exe]
            assert not command(args, status=2 if i else 0)
            data = log.read_text()
            assert re.findall(r"^(\w+)\(", data, re.M) == (steps[:i] if i else steps), data
            assert data.count("(INJECTED)") == int(bool(i)), data
            if not i:
                assert "alarm(20)" in data and "fcntl(3, F_DUPFD_CLOEXEC, 7)" in data, data
                assert re.findall(r"^dup2\((\d+, \d+)\)", data, re.M) == ["4, 3", "5, 4", "6, 5", "8, 6"], data


def editor_child(folder, module, tools):
    """Exercise the real checker transport, replacing only the final exec."""
    probe = adapter_probe(module, (
        b"exit", b"live_sys", b"child105", b"reply106", b"editor_create", b"editor_store",
        b"editor_duplicate", b"editor_isolate", b"editor_capture", b"editor_limit", b"editor_check",
        b"editor_result", b"session_fork", b"session_abort", b"session_wait", b"session_close"))
    probe += b"".join(s for s in module.splitlines(keepends=True) if s.startswith(
        (b"@product =", b"@source =", b"@entry_kind =", b"@limit =", b"@editor_flag =")))
    probe += b"""
define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {
  call void @exit(i32 98)
  unreachable
}
define internal void @editor_invoke(i32 %depth, i64 %request, i64 %length) {
  %a = icmp eq i64 %request, 46
  %b = icmp eq i64 %length, 17
  %valid = and i1 %a, %b
  %addr = ptrtoint ptr @source to i64
  %n = call i64 @live_sys(i64 0, i64 0, i64 %addr, i64 1, i64 0, i64 0, i64 0)
  %w = call i64 @live_sys(i64 1, i64 1, i64 %addr, i64 7, i64 0, i64 0, i64 0)
  %rc = select i1 %valid, i32 0, i32 99
  call void @exit(i32 %rc)
  unreachable
}
define void @c100_start(ptr %stack) noreturn {
  store i32 17, ptr @limit
  store i32 2, ptr @entry_kind
  %base = getelementptr i8, ptr @product, i64 3
  store i8 42, ptr %base
  %rc = call i32 @editor_check(i32 46, i32 3, i32 1)
  %length = load i32, ptr @limit
  %unchanged = icmp eq i32 %length, 17
  %scratch = getelementptr i8, ptr @product, i64 57671680
  %byte = load i8, ptr %scratch
  %good = icmp eq i8 %byte, 42
  %error = icmp eq i32 %rc, 2
  %valid = or i1 %error, %good
  %ok = and i1 %valid, %unchanged
  %code = select i1 %ok, i32 %rc, i32 99
  call void @exit(i32 %code)
  unreachable
}
"""
    faults = ("", "memfd_create:error=EMFILE:when=1", "pwrite64:retval=0:when=1",
              "memfd_create:error=EMFILE:when=2", "fork:error=EAGAIN:when=1",
              "dup2:error=EIO:when=2", "close_range:error=EIO:when=1",
              "wait4:error=EINTR:when=1", "pread64:error=EIO:when=1")
    for level in (0, 2):
        _, exe = compile_module(folder, "checker", probe, level, tools)
        for i, fault in enumerate(faults):
            prefix = folder / f"checker-{level}-{i}"
            args = ["strace", "-ff", "-qq", "-o", prefix, "-e",
                    "trace=memfd_create,pwrite64,fork,dup2,close_range,wait4,pread64,close"]
            if fault:
                args.extend(["-e", "inject=" + fault])
            expected = 7 if not fault or fault.startswith("wait4") else 2
            result = subprocess.run([*args, exe], input=b"", capture_output=True, timeout=15)
            traces = [path.read_text() for path in folder.glob(prefix.name + ".*")]
            assert result.returncode == expected and not result.stdout and not result.stderr, (result, traces)
            assert sum(t.count("(INJECTED)") for t in traces) == int(bool(fault)), traces
            owner, = [t for t in traces if "memfd_create(" in t]
            files = re.findall(r"^memfd_create\(.* = (\d+)$", owner, re.M)
            assert closed_fds(owner) == files[::-1], traces
            children = re.findall(r"^fork\(\)\s+= (\d+)$", owner, re.M)
            joined = re.findall(r"^wait4\((\d+),.* = \1$", owner, re.M)
            assert children == joined and len(children) + 1 == len(traces), traces
            if children:
                child, = [t for t in traces if t != owner]
                assert child.count("dup2(") == 3 and "CLOSE_RANGE_CLOEXEC" in child, traces
                assert "8388609, 0)" in owner, traces


def directory_identity(folder, module, tools):
    """Only close the reopened descriptor, even when either stat fails."""
    import shutil

    probe = adapter_probe(module, (
        b"exit", b"live_sys", b"watch_info", b"editor_pin", b"snapshot_close",
        b"ident103", b"entry_reopen", b"entry_identity", b"entry_same"))
    probe += next(s for s in module.splitlines(keepends=True) if s.startswith(b"@entry_dirs ="))
    probe += rb"""
@cwd = private constant [2 x i8] c".\00"
@root_path = internal global ptr @cwd
@install_path = internal global ptr null
@pins_path = internal global ptr null
define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {
  call void @exit(i32 98)
  unreachable
}
define void @c100_start(ptr %stack) noreturn {
  %ok = call i1 @entry_same(i32 0, i64 0, i64 3)
  %status = select i1 %ok, i32 0, i32 2
  call void @exit(i32 %status)
  unreachable
}
"""
    other = folder / "other directory"
    other.mkdir()
    log = folder / "identity.trace"
    for level in (0, 2):
        _, exe = compile_module(folder, "dir-probe", probe, level, tools)
        for original, fault, status in (
                (folder, None, 0), (other, None, 2),
                (folder, "open:error=EACCES:when=1", 2),
                (folder, "fstat:error=EIO:when=1", 2),
                (folder, "fstat:error=EIO:when=2", 2),
                (folder, "close:error=EINTR:when=1", 2)):
            trace = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=open,fstat,close"]
            if fault:
                trace.extend(["-e", "inject=" + fault])
            args = ["/bin/sh", "-c", 'exec 3< "$1"; shift; exec "$@"',
                    "identity", original, *trace, exe]
            p = subprocess.run(args, cwd=folder, env={"PATH": ""}, input=b"", capture_output=True, timeout=10)
            data = log.read_text()
            assert p.returncode == status and not p.stdout and not p.stderr, (p, data)
            assert not fault or "(INJECTED)" in data, data
            opened = re.findall(r"^open\(.*\) += (\d+)$", data, re.M)
            assert len(opened) == (not fault or not fault.startswith("open:")), data
            assert closed_fds(data) == opened and "3" not in opened, data


def entry_snapshots(folder, stream):
    """Check the raw editor child with explicit root, installation and pin grants."""
    import shutil

    project = folder / "editor root"
    pins = folder / "editor pins"
    project.mkdir()
    pins.mkdir()
    entry = project / "main.c100"
    pin = pins / "main.c100.lock"
    source = b"module sample;i32 main(){return 42;}\n"
    entry.write_bytes(source)
    log = folder / "entry.trace"

    def snapshot(mode, rejected=None, fault=False):
        trace = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=openat2,fstat,close"]
        if fault:
            # The first stat records the attempted path. The second
            # must independently validate the descriptor before use.
            trace.extend(["-e", "inject=fstat:error=EIO:when=2"])
        args = ["/bin/sh", "-c", 'exec 3< "$1" 4< "$2" 5< "$3"; shift 3; exec "$@"',
                "snapshot", project, folder, pins, *trace, stream, "--editor-snapshot", mode]
        response = command(args, source, 0 if rejected is None else 2)
        data = log.read_text()
        assert "RESOLVE_NO_SYMLINKS" in data and "RESOLVE_BENEATH" in data, data
        if rejected is None:
            assert response.startswith(b"GRF\x01"), response
        else:
            assert not response and (not fault or "(INJECTED)" in data), data
            opened = re.findall(r"^openat2\(.*\) += (\d+)$", data, re.M)
            assert len(opened) == rejected and closed_fds(data) == opened[::-1], data

    # Reject malformed child requests before initiating graph observation
    # or reading a source. A failed graph allocation must stop here too.
    for op in ("--editor-check", "--project-navigation", "--editor-snapshot"):
        for args, inject in ((["--unknown"], False), (["--entry", "extra"], False),
                             (["--graph"], True)):
            trace = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=mmap,openat2,read"]
            if inject:
                trace.extend(["-e", "inject=mmap:error=ENOMEM:when=1"])
            assert not command([*trace, stream, op, *args], source, 2)
            data = log.read_text()
            if inject:
                assert "(INJECTED)" in data and "9437184" in data, data
                assert "openat2(" not in data and "read(" not in data, data
            else:
                assert not data, data

    snapshot("--entry")
    snapshot("--entry", 1, fault=True)
    snapshot("--locked", 1)
    pin.mkdir()
    snapshot("--locked", 2)
    pin.rmdir()
    pin.write_bytes(command(["/bin/sh", "-c", 'exec "$1" --lock-project < "$2/main.c100" 3< "$2" 4< "$3"',
                             "lock", stream, project, folder]))
    snapshot("--locked")
    entry.unlink()
    entry.symlink_to(pin)
    snapshot("--entry", 0)
    entry.unlink()
    entry.mkdir()
    snapshot("--entry", 1)


def watch_writer(folder, module, tools):
    """Inspect the shared count after both accepted and interrupted writes."""
    probe = adapter_probe(module, (
        b"exit", b"live_sys", b"watch_slot", b"watch_info", b"watch_count", b"task_fetch",
        b"track99", b"watch_begin", b"watch_byte", b"watch_commit", b"watch_record"))
    probe += b'@path = internal global [4097 x i8] c"' + b'x' * 4095 + b'\\00\\00"\n'
    probe += b"""
@rows = internal global [9437184 x i8] zeroinitializer, align 8
@watch_table = internal global ptr @rows
@aborted = internal global i64 0
define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {
  call void @exit(i32 98)
  unreachable
}
define internal void @session_abort(i32 %depth, i64 %code) {
  store i64 %code, ptr @aborted
  ret void
}
define void @c100_start(ptr %stack) noreturn {
  %argc = load i64, ptr %stack
  %valid = icmp eq i64 %argc, 1
  %long = icmp eq i64 %argc, 2
  %full = icmp eq i64 %argc, 3
  %n = select i1 %full, i32 2052, i32 2051
  store i32 %n, ptr @rows
  %last = getelementptr i8, ptr @path, i32 4095
  %end = select i1 %long, i8 120, i8 0
  store i8 %end, ptr %last
  %row = call ptr @watch_slot(ptr @rows, i32 2051)
  %code = getelementptr i8, ptr %row, i32 8
  %start = getelementptr i8, ptr %row, i32 160
  %suffix = getelementptr i8, ptr %start, i32 4094
  %nul = getelementptr i8, ptr %start, i32 4095
  %after = getelementptr i8, ptr %start, i32 4096
  store i8 55, ptr %nul
  store i8 88, ptr %after
  call void @watch_record(i64 5, ptr @path, i64 -2)
  %count = load i32, ptr @rows
  %expected = select i1 %valid, i32 2052, i32 %n
  %visible = icmp eq i32 %count, %expected
  %guard = load i8, ptr %after
  %bounded = icmp eq i8 %guard, 88
  %dir = load i64, ptr %row
  %right = icmp eq i64 %dir, 5
  %status = load i32, ptr %code
  %missing = icmp eq i32 %status, -2
  %a = load i8, ptr %start
  %b = load i8, ptr %suffix
  %c = load i8, ptr %nul
  %head = icmp eq i8 %a, 120
  %tail = icmp eq i8 %b, 120
  %term = icmp eq i8 %c, 0
  %meta = and i1 %right, %missing
  %both = and i1 %head, %tail
  %complete = and i1 %both, %term
  %published = and i1 %meta, %complete
  %required = select i1 %valid, i64 0, i64 2
  %observed = load i64, ptr @aborted
  %ok = icmp eq i64 %required, %observed
  %contents = select i1 %valid, i1 %published, i1 true
  %safe = and i1 %visible, %bounded
  %good = and i1 %ok, %contents
  %pass = and i1 %safe, %good
  %rc = select i1 %pass, i32 0, i32 99
  call void @exit(i32 %rc)
  unreachable
}
"""
    for level in (0, 2):
        _, exe = compile_module(folder, "watch-writer", probe, level, tools)
        for args in ([], ["too-long"], ["full", "table"]):
            assert command([exe, *args]) == b""


def watch_probe(folder, module, tools):
    """Fault the watch adapter and verify probe descriptor ownership."""
    probe = adapter_probe(module, (
        b"exit", b"live_sys", b"session_close", b"session_abort", b"watch_slot",
        b"watch_info", b"probe98", b"watch_control", b"watch_count", b"watch_clear",
        b"server_observe", b"watch_init",
        b"watch_wait", b"watch_previous", b"watch_open", b"watch_inspect",
        b"watch_saved", b"watch_current"))
    probe += b"".join(s for s in module.splitlines(keepends=True)
                      if s.startswith((b"@how =", b"@mcp_how =", b"@entry_dir =", b"@entry_kind =")))
    probe += b"""
@rows = internal global [4368 x i8] zeroinitializer, align 8
@watch_table = internal global ptr @rows
define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {
  call void @exit(i32 98)
  unreachable
}
define void @c100_start(ptr %stack) noreturn {
  store i32 1, ptr @rows
  %dir = getelementptr i8, ptr @rows, i32 16
  store i64 -100, ptr %dir
  %path = getelementptr i8, ptr @rows, i32 176
  store i8 112, ptr %path
  %argc = load i64, ptr %stack
  %bad = icmp ne i64 %argc, 1
  br i1 %bad, label %bounds, label %wait
bounds:
  %invalid = call i32 @watch_control(i32 0, i32 36)
  call void @exit(i32 99)
  unreachable
wait:
  %status = call i32 @watch_control(i32 -3, i32 0)
  %ready = icmp eq i32 %status, 0
  br i1 %ready, label %open, label %failed
failed:
  call void @exit(i32 4)
  unreachable
open:
  %changed = call i32 @watch_control(i32 0, i32 -1)
  %code = mul i32 %changed, 3
  call void @exit(i32 %code)
  unreachable
}
"""
    (folder / "p").write_bytes(b"")
    log = folder / "watch-probe.log"
    for level in (0, 2):
        _, exe = compile_module(folder, "watch-probe", probe, level, tools)
        assert command([exe, "bounds"], status=2) == b""
        for fault, status in ((None, 0), ("poll:error=EINTR", 0), ("poll:error=EIO", 4),
                              ("openat2:error=ENOENT", 3), ("fstat:error=EIO", 3)):
            cmd = ["strace", "-qq", "-o", log, "-e", "trace=poll,openat2,fstat,close"]
            if fault:
                cmd.extend(["-e", "inject=" + fault + ":when=1"])
            p = subprocess.run([*cmd, exe], cwd=folder, capture_output=True, timeout=10)
            trace = log.read_text()
            assert p.returncode == status and not p.stdout and not p.stderr, (p, trace)
            assert not fault or "(INJECTED)" in trace, trace
            assert ("openat2(" in trace) == (status != 4), trace
            opened = re.findall(r"^openat2\(.*\) += (\d+)$", trace, re.M)
            assert len(opened) == (fault not in ("poll:error=EIO", "openat2:error=ENOENT")), trace
            assert closed_fds(trace) == opened, trace


def certificate_reads(folder, stream, tools):
    """Guard selectors cannot replace a watch action or reveal stale evidence."""
    source = b"""module certread;
i32 io_mode(){return 0;}
i32 io_lock(i32 op,i32 a,i32 b){return 0;}
i32 io_async(i32 begin,i32 end){return 0;}
i32 main(){
    if(io_mode()==63){
        i32 count=io_lock(21,-2,0);
        #check(io_lock(21,-1,0)==-1 && io_lock(21,8192,0)==-1);
        if(count<0){#check(io_lock(21,0,0)==-1);return 3;}
        #check(count==8192 && io_lock(21,0,0)==0 && io_lock(21,8191,0)==255);
        return 4;
    }
    if(io_lock(23,0,0)==4){i32 denied=io_lock(20,1,0);return 99;}
    i32 mode=io_lock(20,0,0);
    #check(io_lock(20,3,0)==-1);
    #check(io_lock(20,2,0)==1);
    #check(io_lock(20,3,-1)==-1 && io_lock(20,3,3)==-1);
    #check(io_lock(20,3,0)==102 && io_lock(20,3,1)==110 && io_lock(20,3,2)==0);
    if(io_mode()==90){
        #check(io_async(-2,-2)==3 && io_async(-2,0)==103 && io_async(-2,1)==111);
    }else{
        #check(io_lock(20,1,0)==3);
        #check(io_async(-2,-2)==3 && io_async(-2,0)==102 && io_async(-2,1)==110);
    }
    return mode+10;
}
"""
    module = command([stream, "--compiler"], source)
    evidence = folder / "proof-bytes"
    evidence.write_bytes(bytes(range(256))*32)
    oversized = folder / "proof-overflow"
    oversized.write_bytes(b"x"*8193)
    for level in (0, 2):
        _, exe = compile_module(folder, "cert-read", module, level, tools)
        for mode, guard in ((1, ["--require-cert", "fn", evidence]), (2, ["--derive-cert", "fn"])):
            assert not command([exe, "--live", "app", *guard], b"", mode+10)
            assert not command([exe, "--serve-watch", "test", "app", *guard], b"", mode+10)
            assert not command([exe, "--watch-project", *guard, "go"], b"", mode+10)
            assert not command([exe, "--bench-project", "a", "b", *guard], b"", 2)
        assert not command([exe, "--live", "app"], b"", 2)
        replay = [exe, "--replay-proof-project", "fn"]
        assert not command(replay, b"", 3)
        # The oversized read fills the byte bank but reports a negative
        # length. Even byte zero must then be unavailable.
        for path, status in ((evidence, 4), (oversized, 3)):
            assert not command(["/bin/sh", "-c", 'exec 6< "$1";shift;exec "$@"',
                                "proof", path, *replay], b"", status)


def live_coordinates(folder, stream, tools):
    """Exercise raw generation offsets and volatile mail on both sides of every limit."""
    source = b"""module coords;
i32 io_mode(){return 0;}
i32 io_lock(i32 op,i32 a,i32 b){return 0;}
i32 main(){
    if(io_mode()!=56){return io_lock(14,-1,-1);}
    i32 op=io_lock(10,0,0);
    if(op==1){return io_lock(14,-1,0);}
    if(op==2){return io_lock(14,23,0);}
    if(op==3){return io_lock(14,0,-1);}
    if(op==4){return io_lock(14,0,524288);}
    if(op==5){return io_lock(15,-1,0);}
    if(op==6){return io_lock(15,4194304,0);}
    if(op==7){return io_lock(16,-1,0);}
    if(op==8){return io_lock(16,1024,0);}
    if(op==9){return io_lock(17,-1,7);}
    if(op==10){return io_lock(17,1024,7);}
    if(op==11){return io_lock(14,0,0);}
    if(op==12){return io_lock(15,0,0);}
    #check(io_lock(17,1023,-2147483647-1)==0);
    #check(io_lock(17,0,42)==0 && io_lock(16,0,-1)==42);
    #check(io_lock(16,1023,0)== -2147483647-1);
    if(op==0){
        #check(io_lock(14,0,0)== -4 && io_lock(14,22,524287)==77);
        #check(io_lock(15,0,0)==219 && io_lock(15,4194303,0)==255);
    }
    return 0;
}
"""
    module = command([stream, "--compiler"], source)
    active = b"@live_active = internal global ptr null"
    start = b"call void @select_banks()\n"
    assert module.count(active) == module.count(start) == 1
    prior = module.replace(active, b"""@previous_test = internal global [52432896 x i8] zeroinitializer
@live_active = internal global ptr @previous_test""").replace(start, start + b"""
  store i32 -4, ptr getelementptr (i8, ptr @previous_test, i64 4096)
  store i32 77, ptr getelementptr (i8, ptr @previous_test, i64 48238588)
  store i8 219, ptr getelementptr (i8, ptr @previous_test, i64 48238592)
  store i8 -1, ptr getelementptr (i8, ptr @previous_test, i64 52432895)
""")
    for level in (0, 2):
        _, exe = compile_module(folder, "coords-empty", module, level, tools)
        assert not command([exe])
        args = [exe, "--live", "app"]
        assert not command(args, b"\x0d")
        for op in (11, 12):
            assert not command(args, bytes([op]), 2)
        _, exe = compile_module(folder, "coords-active", prior, level, tools)
        args = [exe, "--live", "app"]
        assert not command(args, b"\0")
        for op in range(1, 11):
            assert not command(args, bytes([op]), 2)


def protocol_input(folder, stream, tools):
    """A read can end on either side of the shared page's last byte."""
    import shutil

    # Outside --compiler the stub represents an empty input. Returning
    # a byte forever would hang the independent stage-zero parity oracle.
    source = b"""module inputs;
i32 io_mode(){return 0;}
i32 io_async(i32 begin,i32 end){return 0;}
i32 io_lock(i32 op,i32 a,i32 b){return -1;}
i32 io_write(i32 byte){return 0;}
i32 io_finish(){return 0;}
i32 main(){
    if(io_mode()==56){
        i32 role=io_lock(23,0,0);
        if(role==1){i32 invalid=io_lock(11,42,32768);return 99;}
        if(role==2){i32 invalid=io_lock(11,256,0);return 99;}
        #check(io_lock(11,255,32767)==0);
        #check(io_async(-2,-2)==32768 && io_async(-2,32767)==255);
    }
    i32 count=0;
    i32 c=io_lock(10,0,0);
    while(c>=0){
        i32 sent=io_write(c);
        count=count+1;
        c=io_lock(10,0,0);
    }
    #check(c== -1);
    if(count==4088){
        // A failed second read must leave the next poll at byte 4088.
        #check(io_lock(10,0,0)==77);
    }
    #check(io_lock(10,0,0)== -1 && io_lock(10,0,0)== -1);
    return io_finish();
}
"""
    module = command([stream, "--compiler"], source)
    data = (bytes(range(256))*16)[:4088] + b"M"
    for level in (0, 2):
        _, exe = compile_module(folder, "protocol-input", module, level, tools)
        for args in ([exe, "--live", "app"], [exe, "--stdio", stream]):
            assert command(args, data) == data
            for fault, when in (("EINTR", 1), ("EINTR", 2), ("EIO", 2)):
                log = folder / "input.trace"
                trace = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=read",
                         "-e", f"inject=read:error={fault}:when={when}"]
                assert command([*trace, *args], data) == (data[:-1] if fault == "EIO" else data)
                assert "INJECTED" in log.read_text()
        assert not command([exe, "--serve", "probe", stream], b"", 2)
        assert not command([exe, "--client", "probe", "stop"], b"", 2)


def session_reports(folder, stream, tools):
    """Check the exact snapshot limit, replay direction and metadata limits."""
    program = b"""module reports;
i32 io_lock(i32 action,i32 a,i32 b){return 0;}
i32 io_write(i32 byte){return 0;}
i32 io_finish(){return 0;}
i32 main(){
    i32 role=io_lock(23,0,0);
    if(role==2){i32 invalid=io_lock(28,0,36);return 99;}
    #check(io_lock(28,0,-1)==0 && (io_lock(28,0,6)/4096)%16==8);
    #check(io_lock(28,1,-1)!=0);
    #check(io_lock(29,0,0)==0);
    i32 n=io_write(255);
    #check(io_lock(29,2,0)==1);
    i32 i=0;
    while(i<32767){n=io_write(i%256);i=i+1;}
    if(role==1){n=io_write(1);}
    if(role==3){
        #check(io_lock(29,2,0)==32767);
        n=io_write(99);
        #check(io_lock(29,0,0)==32767);
    }else{
        #check(io_lock(29,1,0)==32767);
    }
    return io_finish();
}
"""
    module = command([stream, "--compiler"], program)
    expected = bytes(range(256))*127 + bytes(range(255))
    for level in (0, 2):
        _, exe = compile_module(folder, "session-reports", module, level, tools)
        assert command([exe, "--live", stream]) == expected
        assert command([exe, "--serve-watch", "probe", stream]) == expected
        assert not command([exe, "--serve", "probe", stream], b"", 2)
        assert not command([exe, "--client", "probe", "stop"], b"", 2)


def server_modes(folder, stream):
    """Exercise the raw stack layout independently of the installed launcher."""
    import json
    import select
    import uuid

    name = "startup-" + uuid.uuid4().hex
    source = folder / "server file.c100"
    source.write_text("module sample;i32 main(){return 42;}")
    for args in (
        ("--serve", name),
        ("--serve-watch", name, source, "--async", "go"),
        ("--serve", name, source, stream),
        ("--serve", name, source, stream, "relative"),
        ("--serve", name, source, "--require", "main", source),
        ("--serve", name, source, stream, stream, "--require", "main", source),
        ("--serve-project", name, "--async", ""),
        ("--serve-project-locked", name, "--async"),
        ("--serve-project-watch", name, "--async", "go", "--require-cert", "go"),
        ("--serve-project-watch-locked", name, "relative", stream),
        ("--serve-project", name, "--async", "go", "--require-cert", "go", source, "extra"),
    ):
        proc = subprocess.run([stream, *args], input=b"", env={"PATH": ""},
                              capture_output=True, timeout=8)
        assert (proc.returncode, proc.stdout, proc.stderr) == (2, b"", b""), (args, proc)

    # The extend prefix shifts the raw stack before the file/server split.
    # A rejected startup must leave the name available immediately.
    with subprocess.Popen([stream, "--extend", "--serve-watch", name, source],
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env={"PATH": ""}) as proc:
        try:
            assert select.select([proc.stdout], [], [], 8)[0]
            assert json.loads(proc.stdout.readline())["revision"] == 1
            assert json.loads(command([stream, "--client", name, "call", "main"]))["value"] == 42
            assert json.loads(command([stream, "--client", name, "stop"]))["ok"]
            assert proc.wait(timeout=8) == 0
            assert not proc.stderr.read() and not proc.stdout.read()
        finally:
            if proc.poll() is None:
                proc.kill()


def session_setup(folder, module, tools):
    """Fault actual named endpoint setup and check descriptor ownership."""
    import socket
    import uuid

    name = (uuid.uuid4().hex * 2).encode()
    other = 1 if os.geteuid() == 0 else 0
    mismatch = f"geteuid:retval={other}"
    probe = adapter_probe(module, (
        b"exit", b"live_sys", b"local89", b"local90", b"session_credentials", b"session_trusted",
        b"session_user", b"session_set_user", b"session_name_byte", b"session_create", b"session_connect",
        b"session_bind", b"session_listen", b"session_close", b"session_publish", b"session_open"))
    probe += next(s for s in module.splitlines(keepends=True) if s.startswith(b"@session_addr ="))
    probe += b'@task_bytes = internal global [64 x i8] c"' + name + b'"\n'
    probe += b"""
@session_socket = internal global i64 -1
define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {
  call void @exit(i32 98)
  unreachable
}
define void @c100_start(ptr %stack) noreturn {
  %status = call i32 @session_open(i32 64, i32 MODE)
  %fd = load i64, ptr @session_socket
  %ok = icmp eq i32 %status, 1
  %published = icmp sge i64 %fd, 0
  %absent = icmp eq i64 %fd, -1
  %valid = select i1 %ok, i1 %published, i1 %absent
  %code = select i1 %ok, i32 0, i32 2
  %exit = select i1 %valid, i32 %code, i32 99
  call void @exit(i32 %exit)
  unreachable
}
"""
    log = folder / "session-setup.log"
    for level in (0, 2):
        for mode in (0, 1):
            _, exe = compile_module(folder, "session-setup", probe.replace(b"MODE", str(mode).encode()), level, tools)
            faults = [None, "socket:error=EMFILE"]
            if mode:
                # A peer with another UID, a failed query or apparent
                # success with no returned ucred must all fail closed.
                faults.extend(["connect:error=ECONNREFUSED", mismatch,
                               "getsockopt:error=EPERM", "getsockopt:retval=0"])
            else:
                faults.extend(["bind:error=EADDRINUSE", "listen:error=EIO"])
            for fault in faults:
                cmd = ["strace", "-qq", "-o", log, "-e", "trace=geteuid,socket,bind,listen,connect,getsockopt,close"]
                if fault:
                    cmd.extend(["-e", "inject=" + fault + ":when=1"])
                with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
                    if mode:
                        # Only the address uses the injected value. Kernel
                        # credentials still report this test process's UID.
                        uid = other if fault == mismatch else os.geteuid()
                        listener.bind(b"\0c100.vm1." + struct.pack("<I", uid) + name)
                        listener.listen(1)
                    result = subprocess.run([*cmd, exe], capture_output=True, timeout=15)
                trace = log.read_text()
                assert (result.returncode, result.stdout, result.stderr) == (2 if fault else 0, b"", b""), (result, trace)
                assert trace.count("(INJECTED)") == int(bool(fault)), trace
                created = re.findall(r"^socket\(.* = (\d+)$", trace, re.M)
                assert len(created) == int(fault != "socket:error=EMFILE"), trace
                assert closed_fds(trace) == (created if fault else []), trace
                if not fault:
                    assert ("SO_PEERCRED" if mode else "listen(") in trace, trace
                elif fault == mismatch:
                    assert "SO_PEERCRED" in trace and f"uid={os.geteuid()}," in trace, trace
                elif fault.startswith("connect"):
                    assert "getsockopt(" not in trace, trace
                elif fault.startswith("bind"):
                    assert "listen(" not in trace, trace


def session_exchange(folder, module, tools):
    """Exercise both sides of a private task channel, including setup and teardown."""
    probe = adapter_probe(module, (
        b"exit", b"live_sys", b"packet_send", b"packet_ready", b"session_pair", b"session_pid",
        b"session_fork", b"session_arm", b"session_parent", b"session_abort", b"session_close",
        b"session_store", b"session_wait", b"lives84", b"lives85",
        b"pause83", b"session_launch", b"session_endpoint", b"session_probe", b"session_signal",
        b"session_receive", b"session_message", b"session_collect", b"session_task"))
    probe += b"""
@session_socket = internal global i64 0
@session_connection = internal global i64 1
@session_channel = internal global i64 -1
@session_child = internal global i64 -1
define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {
  call void @exit(i32 98)
  unreachable
}
define void @c100_start(ptr %stack) noreturn {
  %start = call i32 @session_task(i32 2)
  %child = icmp eq i32 %start, 0
  br i1 %child, label %ack, label %parent
ack:
  %step = call i32 @session_task(i32 3)
  %resume = icmp eq i32 %step, 9
  br i1 %resume, label %again, label %bad
again:
  %end = call i32 @session_task(i32 3)
  %done = icmp eq i32 %end, 10
  br i1 %done, label %exit, label %bad
bad:
  call void @exit(i32 99)
  unreachable
parent:
  %pending = call i32 @session_task(i32 4)
  %turn = call i32 @session_task(i32 9)
  %drain = call i32 @session_task(i32 10)
  %result = alloca [4 x i32]
  %b = getelementptr i32, ptr %result, i64 1
  %c = getelementptr i32, ptr %result, i64 2
  %d = getelementptr i32, ptr %result, i64 3
  store i32 %start, ptr %result
  store i32 %pending, ptr %b
  store i32 %turn, ptr %c
  store i32 %drain, ptr %d
  %address = ptrtoint ptr %result to i64
  %wrote = call i64 @kernel(i64 1, i64 1, i64 %address, i64 16, i64 0, i64 0, i64 0)
  %pid = load i64, ptr @session_child
  %fd = load i64, ptr @session_channel
  %released = icmp eq i64 %fd, -1
  %reaped = icmp eq i64 %pid, -1
  %clean = and i1 %released, %reaped
  br i1 %clean, label %exit, label %bad
exit:
  call void @exit(i32 0)
  unreachable
}
"""
    normal = (3, 3, 3, 1)
    failed = (3, 3, -1, -1)
    absent = (-1, -1, -1, -1)
    log = folder / "task-channel.log"
    for level in (0, 2):
        _, exe = compile_module(folder, "task-channel", probe, level, tools)
        assert command([exe]) == struct.pack("<4i", *normal)
        for fault, expected in (
                ("socketpair:error=EMFILE:when=1", absent), ("socketpair:retval=0:when=1", absent),
                ("getpid:retval=0:when=1", absent), ("fork:error=EAGAIN:when=1", absent),
                ("poll:error=EINTR:when=1", normal), ("recvfrom:error=EINTR:when=1", normal),
                ("recvfrom:error=EINTR:when=2", normal), ("wait4:error=EINTR:when=1", normal),
                ("sendto:error=EINTR:when=1", failed), ("sendto:error=EIO:when=1", failed),
                ("recvfrom:error=EIO:when=2", failed),
                ("recvfrom:retval=2:when=2", failed), ("recvfrom:retval=5:when=2", failed)):
            result = subprocess.run(["strace", "-qq", "-o", log,
                                     "-e", "trace=socketpair,getpid,fork,sendto,poll,recvfrom,close,wait4",
                                     "-e", "inject="+fault, exe], capture_output=True, timeout=15)
            trace = log.read_text()
            assert trace.count("(INJECTED)") == 1, trace
            assert (result.returncode, result.stdout, result.stderr) == (
                0, struct.pack("<4i", *expected), b""), (result, trace)
            # Interrupted receives must not resend the last command.
            assert trace.count("sendto(") == (2 if expected == normal else int(expected == failed)), trace
            children = re.findall(r"^fork\(\)\s+= (\d+)$", trace, re.M)
            joined = re.findall(r"^wait4\((\d+),.* = \1$", trace, re.M)
            assert children == joined and len(joined) == int(expected != absent), trace
            assert len(closed_fds(trace)) == (0 if fault.startswith("socketpair") else 2), trace

        # Observe both sides when the worker dies before acknowledging.
        # Invalid parent identity must fail even after a successful prctl.
        for variant, fault in (("armed", None), ("denied", "prctl:error=EPERM:when=1"),
                               ("orphan", "getppid:retval=0:when=1"),
                               ("lost", "sendto:error=EIO:when=1")):
            prefix = folder / f"task-{level}-{variant}"
            cmd = ["strace", "-ff", "-qq", "-o", prefix, "-e",
                   "trace=socketpair,getpid,fork,prctl,getppid,close,sendto,wait4"]
            if fault:
                cmd += ["-e", "inject="+fault]
            result = subprocess.run([*cmd, exe], stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
            expected = absent if fault else normal
            assert (result.returncode, result.stdout, result.stderr) == (
                0, struct.pack("<4i", *expected), b""), result
            traces = [path.read_text() for path in folder.glob(prefix.name + ".*")]
            assert len(traces) == 2, traces
            owner, = [t for t in traces if "socketpair(" in t]
            child, = [t for t in traces if "prctl(" in t]
            left, right = re.search(r"socketpair\(.*\[(\d+), (\d+)\]", owner).groups()
            pid = re.search(r"^fork\(\)\s+= (\d+)$", owner, re.M)[1]
            assert closed_fds(owner) == [right, left], owner
            assert owner.rindex("close(") < owner.index("wait4(" + pid + ","), owner
            assert child.index("prctl(PR_SET_PDEATHSIG, SIGKILL)") < child.index("getppid("), child
            assert child.count("(INJECTED)") == int(bool(fault)), child
            assert child.count("sendto(") == {"armed": 2, "lost": 1}.get(variant, 0), child
            if variant in ("armed", "lost"):
                assert closed_fds(child) == ["0", "1", left], child
                assert child.index("getppid(") < child.index("close(") < child.index("sendto("), child
            else:
                assert not closed_fds(child), child


def trap_routing(folder, stream, tools):
    # With a single failing input, no other job can set the stop bit
    # on behalf of the failing worker. Observe it before publication.
    contract = "#requires(x != 1)"
    text = ORDERED.replace(" #requires(x != 4)", "")
    first = text.index(contract)
    last = first + len(contract)
    src = folder / "route.c100"
    src.write_text(text)
    expected = run(ZERO, "run", src, "--print-result", status=101)
    assert expected == (b"", f"T0004 at [{first},{last})\n".encode())
    publish = b"define internal void @trapPublish(i32 %depth, i64 %slot, i64 %tag, i64 %first, i64 %last) {\n"
    check = b"""  %counter = load ptr, ptr @jobClaims
  %claim = load atomic i32, ptr %counter acquire, align 4
  %stopped = icmp slt i32 %claim, 0
  br i1 %stopped, label %publish, label %premature
premature:
  call void @exit(i32 98)
  unreachable
publish:
"""
    for mode in ("--print-result", "--isolated-result", "--threads-result"):
        ir = watch_output(command([stream, mode], text.encode()))
        assert ir.count(publish) == 1
        ir = ir.replace(publish, publish + check)
        for level in (0, 2):
            _, exe = compile_module(folder, "worker-trap", ir, level, tools)
            assert run(exe, status=101) == expected
            if mode == "--print-result":
                # Cleanup failure wins over the worker's trap but keeps
                # its source span. Still close, reap and unmap everything.
                inject(folder, exe, "shutdown:error=EIO:when=2", 3, text,
                       pooled=True, trap_span=(first, last))

    # Force just the handler's own depth check on a serial failure.
    # It must return a resource error without calling @guard recursively.
    serial = text.replace("add_five, 3", "add_five, 1")
    ir = watch_output(command([stream, "--print-result"], serial.encode()))
    entry = b"call i64 @traps79(i32 0,"
    assert ir.count(entry) == 1
    broken = ir.replace(entry, entry.replace(b"i32 0", b"i32 512"))
    _, exe = compile_module(folder, "trap-depth", broken, 0, tools)
    assert run(exe, status=101) == (b"", expected[1].replace(b"T0004", b"T0007"))


def imported_outcome(folder, stream, tools):
    # The failing guard is beyond the end of the entry. Preserve the
    # public trap number on ordinary, serial and process worker paths.
    entry = ("module batch;import worker;\n" +
             BATCH[BATCH.index("i32 main"):].replace("add_five,", "worker.add_five,"))
    worker = ("module worker;" + " " * 500 +
              "pub #pure #terminates u32 add_five(u32 x) #requires(x<5){return x+5;}")
    src = folder / "main.c100"
    (folder / "worker.c100").write_text(worker)
    start = worker.index("#requires")
    end = worker.index("{", start)
    assert start > len(entry)
    direct = "module batch;import worker;i32 main(){return cast<i32>(worker.add_five(5));}"
    for main in (direct, entry.replace(", 3);", ", 1);"), entry):
        src.write_text(main)
        expected = run(ZERO, "run", src, "--print-result", status=101)
        assert expected == (b"", f"T0004 at [{start},{end})\n".encode())
        bundle = main.encode() + b"\0" + worker.encode()
        pin = command([stream, "--lock"], bundle)
        ir = command([stream, "--modules-print-result"], bundle)
        assert command([stream, "--locked-print-result"], bundle + b"\0\0" + pin) == ir
        for level in (0, 2):
            _, exe = compile_module(folder, "imported", ir, level, tools)
            assert run(exe, status=101) == expected

    # Depth 511 admits the worker but its call into a second imported
    # file exhausts the budget. The span belongs to the helper alone.
    entry = ("module depth;import worker;i32 descend(i32 n){if(n>0){return descend(n-1);}"
             "auto src=[42,7];auto dst=[0,0];parallel_map(view(src,0,2),view_mut(dst,0,2),worker.keep,2);"
             "return dst[0];}i32 main(){return descend(509);}")
    worker = ("module worker;import helper;"
              "pub #pure #terminates i32 keep(i32 x){return helper.keep(x);}")
    helper = "module helper;" + " " * 500 + "pub #pure #terminates i32 keep(i32 x){return x;}"
    src.write_text(entry)
    (folder / "worker.c100").write_text(worker)
    (folder / "helper.c100").write_text(helper)
    start = helper.index("pub")
    end = len(helper)
    assert start > max(len(entry), len(worker))
    expected = run(ZERO, "run", src, "--print-result", status=101)
    assert expected == (b"", f"T0011 at [{start},{end})\n".encode())
    bundle = b"\0".join(text.encode() for text in (entry, worker, helper))
    pin = command([stream, "--lock"], bundle)
    ir = command([stream, "--modules-print-result"], bundle)
    assert command([stream, "--locked-print-result"], bundle + b"\0\0" + pin) == ir
    assert command(["/bin/sh", "-c", 'exec "$1" --project-print-result < "$2" 3< "$3" 4< "$4"',
                    "nested", stream, src, folder, ROOT]) == ir
    for level in (0, 2):
        _, exe = compile_module(folder, "nested", ir, level, tools)
        assert run(exe, status=101) == expected

    # The old largest-file check would accept the same span with a
    # shorter module or unknown offset. Also check the helper's exact
    # upper bound, excluding framing and any following bytes.
    base = len(entry) + 1
    origin = base + len(worker) + 1

    def guard(module, stop=end):
        return f"@guard(i1 false, i32 {module * 256 + 11}, i32 {start}, i32 {stop})".encode()

    assert ir.count(guard(origin)) == 1
    first = entry.index("parallel_map")
    last = entry.index(";", first)
    for wrong in (guard(base), guard(origin + 1), guard(origin, end + 1)):
        fault = ir.replace(guard(origin), wrong)
        _, exe = compile_module(folder, "nested", watch_output(fault), 2, tools)
        assert run(exe, status=101) == (b"", f"T0007 at [{first},{last})\n".encode())


def range_claims(folder, stream, tools):
    # One static map, changing lengths around the threshold on the same
    # team. Inspect its counter only after the last acknowledgment.
    n = 2050
    source = f"""module ranges;
#pure #terminates u8 job(u8 x){{return x;}}
i32 main(){{
    u8[{n}] src=[{','.join(str(i%251+1) for i in range(n))}];
    u8[{n}] dst=[{','.join('0' for _ in range(n))}];
    usize count=2047;
    while(count<=2050){{
        parallel_map(view(src,0,count),view_mut(dst,0,count),job,3);
        usize i=0;
        while(i<{n}){{
            if(i<count){{#check(dst[i]==src[i]);}}
            else{{#check(dst[i]==0);}}
            dst[i]=0;
            i=i+1;
        }}
        count=count+1;
    }}
    return 42;
}}
"""
    counter = b"  %claims = zext i32 %counter to i64\n"
    probe = b"""  %useRanges = icmp uge i64 %n, 2048
  %rounded = add i64 %n, 7
  %ntickets = udiv i64 %rounded, 8
  %njobs = select i1 %useRanges, i64 %ntickets, i64 %n
  %expectedClaims = add i64 %njobs, 3
  %validCounter = icmp eq i64 %claims, %expectedClaims
  br i1 %validCounter, label %counterOK, label %counterError
counterError:
  call void @exit(i32 98)
  unreachable
counterOK:
"""
    for mode in ("--print-result", "--isolated-result", "--threads-result", "--threads-once-result"):
        ir = command([stream, mode], source.encode())
        assert ir.count(counter) == 1 and b"@grain = private constant i64 8\n" in ir
        for level in (0, 2):
            module = ir.replace(counter, counter + probe)
            _, exe = compile_module(folder, "ranges", module, level, tools)
            assert command([exe]) == b"42\n"
    # Do not group variable-cost jobs. Even a second worker with a
    # branch keeps this entire module on the ordinary single-job path.
    mixed = source.replace("i32 main()", "#pure #terminates u8 other(u8 x){if(x==1){return 1;}return x;}\ni32 main()")
    mixed = mixed.replace("return 42;", "parallel_map(src,dst,other,3); return 42;")
    ir = command([stream, "--threads-result"], mixed.encode())
    assert b"@grain = private constant i64 1\n" in ir
    _, exe = compile_module(folder, "mixed", ir, 2, tools)
    assert command([exe]) == b"42\n"


def malformed_outcomes(folder, stream, tools):
    # No checked job can supply the worker records. Overwrite the counter,
    # launch gate and three quiescent slots from one short test-only pipe
    # write immediately before the owner reads them. Even staging is illegal.
    inspect = b"  %counter = load atomic i32, ptr %shared acquire, align 4\n"
    stage = b"define internal void @batchStage(i32 %depth, i64 %token, i64 %addr) {\n"
    inject = b"""define internal void @testReadReports(ptr %shared) {
entry:
  %len = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},{rsi},{rdx},~{rcx},~{r11},~{memory}"(i64 0, i64 0, ptr %shared, i64 56)
  %ready = icmp eq i64 %len, 56
  br i1 %ready, label %scan, label %short
short:
  call void @exit(i32 98)
  unreachable
scan:
  ret void
}
"""
    start = BATCH.index("parallel_map")
    stop = BATCH.index(";", start)
    expected = (101, b"", f"T0007 at [{start},{stop})\n".encode())
    empty = (0, 0, 0, 0)
    trap = (0, 4, 1, 9)
    # Match the claim count to each malformed record so independent
    # status, span and origin checks still execute after reconciliation.
    stopped = 2**31 + 3
    reports = [
        (stopped, (65536, 4, 1, 9), empty),  # old success sentinel
        (stopped, (5, 4, 1, 9), empty),
        (stopped, (0, 15, 1, 9), empty),
        (stopped, (0, 256, 1, 9), empty),  # zero trap with a nonzero origin
        (stopped, (0, 260, 1, 9), empty),  # no such file
        (stopped, (0, 2**32 - 252, 1, 9), empty),
        (stopped, (0, 2**31, 1, 9), empty),
        (stopped, (0, 4, 9, 1), empty),
        (stopped, (0, 4, 0, 0), empty),
        (stopped, (0, 4, 1, len(BATCH) + 1), empty),
        (stopped, (0, 2**32 - 1, 0, 0), empty),  # plain map cannot cancel
        (2**31 + 5, trap, (3, 15, 1, 9)),  # losing slot still matters
        (stopped, empty, empty),
        (2**31 + 3, (3, 4, 1, 9), empty),  # index not claimed
        (8, trap, empty),
        (8, (0, 0, 8, 10), (4, 0, 0, 0)),
        (8, (5, 0, 0, 0), empty),
        (8, empty, empty),  # no worker reports the final job
        (8, (4, 0, 0, 0), (4, 0, 0, 0)),  # both successful slots claim job four
        (2**31 + 6, (3, 4, 1, 9), (3, 0, 0, 0)),  # same job succeeded and trapped
        (2**31 + 6, (3, 0, 0, 0), (3, 4, 1, 9)),  # reversed slot order
        (8, (3, 0, 0, 0), empty),  # one job missing despite a full counter
        (2**31 + 5, (3, 4, 1, 9), empty),  # two terminal claims leave three jobs
        (2**31 + 5, (3, 4, 1, 9), (3, 4, 2, 8)),  # duplicate failures, valid counter
        (2**31 + 8, (4, 4, 1, 9), empty),  # a failed claimant cannot drain
        (7, (3, 0, 0, 0), empty),  # incomplete claims
        (9, empty, empty),
    ]
    log = folder / "outcomes.log"
    for mode in ("--print-result", "--isolated-result", "--threads-result", "--threads-once-result"):
        ir = watch_output(command([stream, mode], BATCH.encode()))
        first = b"  %unchanged = icmp eq i64 %first, 0"
        assert ir.count(inspect) == ir.count(stage) == ir.count(first) == 1
        ir = ir.replace(first, b"  %all = load i320, ptr %watched, align 8\n  %unchanged = icmp eq i320 %all, 0")
        ir = ir.replace(inspect, b"  call void @testReadReports(ptr %shared)\n" + inspect)
        ir = ir.replace(stage, inject + stage + b"  call void @exit(i32 97)\n")
        for level in (0, 2):
            _, exe = compile_module(folder, "outcomes", ir, level, tools)
            for claims, a, b in reports:
                data = struct.pack("<14I", claims, 1, *a, *b, *empty)
                p = subprocess.run(["strace", "-qq", "-o", log, "-e",
                                    "trace=fork,wait4,shutdown,mmap,mprotect,clone,munmap", exe],
                                   input=data, capture_output=True, timeout=15)
                trace = log.read_text()
                assert (p.returncode, p.stdout, p.stderr) == expected, (mode, claims, a, b, p, trace)
                launched = re.findall(r"^fork\(\)\s+= (\d+)$", trace, re.M)
                reaped = re.findall(r"^wait4\((\d+),.* = \1$", trace, re.M)
                if mode.startswith("--threads"):
                    assert not launched and not reaped and "shutdown(" not in trace, trace
                    assert trace.count("clone(") == 3 and trace.count("munmap(") == 2, trace
                    thread_slots(trace)
                    continue
                assert len(launched) == 3 and launched == reaped, trace
                assert trace.count("shutdown(") == (3 if mode == "--print-result" else 0), trace
                assert trace.count("munmap(") == 1 and trace.rindex("wait4(") < trace.index("munmap("), trace


def publication_faults(folder, stream, tools):
    # Replace the owner's private descriptor after the workers and the
    # shared-record audit. Serial mode reaches this same publication point.
    detail = b"  %detail = load [4 x i32], ptr %failed"
    inject = b"""  %read = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},{rsi},{rdx},~{rcx},~{r11},~{memory}"(i64 0, i64 0, ptr %failed, i64 16)
  %full = icmp eq i64 %read, 16
  call void @guard(i1 %full, i32 9, i32 0, i32 0)
"""
    commit = b"define internal void @batchCommit(i32 %depth, i64 %output, i64 %staged, i64 %n, i64 %layout) {\ncommit:\n"
    start = BATCH.index("parallel_map")
    stop = BATCH.index(";", start)
    invalid = f"T0007 at [{start},{stop})\n".encode()
    bad = [(5, 0, 0, 0), (0, 0, 0, 1), (0, 0, 1, 0),  # success cannot carry a span
           (1, 2**32-1, 0, 0),  # ordinary map cannot cancel
           (2, 15, 1, 9), (2, 260, 1, 9),  # unknown or still tagged trap
           (2, 4, 8, 8), (2, 4, 9, 8), (2, 4, 1, 4194305)]
    for mode in ("--serial-result", "--print-result", "--isolated-result", "--threads-result", "--threads-once-result"):
        ir = watch_output(command([stream, mode], BATCH.encode()))
        assert ir.count(detail) == ir.count(commit) == 1
        ir = ir.replace(detail, inject + detail)
        ir = ir.replace(commit, commit + b"  call void @exit(i32 97)\n")
        for level in (0, 2):
            _, exe = compile_module(folder, "private-report", ir, level, tools)
            for record in bad + [(2, 4, 1, 9)]:
                expected = b"T0004 at [1,9)\n" if record == (2, 4, 1, 9) else invalid
                p = subprocess.run([exe], input=struct.pack("<4I", *record), capture_output=True, timeout=15)
                assert (p.returncode, p.stdout, p.stderr) == (101, b"", expected), (mode, level, record, p)


def pool_pressure(folder, stream, tools):
    short = repeated(3).encode()
    long = repeated(1024).encode()
    src = folder / "reuse.c100"
    src.write_bytes(short)
    assert run(ZERO, "run", src, "--print-result") == (b"42\n", b"")
    assert command([stream, "--interpret"], short) == b"42\n"
    pooled = command([stream, "--print-result"], long)
    isolated = command([stream, "--isolated-result"], short)
    assert b"@poolWorker" in pooled and b"@batchChild" not in pooled
    assert b"@poolWorker" not in isolated and b"@batchChild" in isolated
    # Hold job one only in the cancellable call. Force the losing trap
    # every round. Repeated recovery must reuse a clean stack and never
    # leak that failure into the next smaller or larger batch.
    reversed_ir = force_reverse_completion(pooled).replace(
        b"%hold = icmp eq i32 %index, 1",
        b"%later = icmp eq i32 %index, 1\n  %attempt = icmp eq i64 %n, 3\n"
        b"  %hold = and i1 %later, %attempt")
    serial = command([stream, "--print-result"], BATCH.replace("add_five, 3", "add_five, 1").encode())
    entry = BATCH.replace("i32 main", "async i32 go").encode()
    asynchronous = command([stream, "--async", "go", "--print-result"], entry)
    for level in (0, 2):
        for module, label in [(pooled, "reuse"), (reversed_ir, "recover")]:
            _, exe = compile_module(folder, label, module, level, tools)
            counts(folder, exe, b"42\n", 4)
        _, fresh = compile_module(folder, "fresh", isolated, level, tools)
        counts(folder, fresh, b"42\n", (3+4+2)*3, isolated=True)
        _, single = compile_module(folder, "single", serial, level, tools)
        counts(folder, single, b"0\n", 0)
        _, task = compile_module(folder, "task", asynchronous, level, tools)
        assert run(task) == (b"0\n", b"")
    raw = command([stream, "--isolated"], BATCH.encode())
    _, quiet = compile_module(folder, "quiet", raw, 0, tools)
    counts(folder, quiet, b"", 3, isolated=True)
    nested = BATCH.replace("return x + 5;", "u32[1] a=[x];u32[1] b=[0];"
                           "parallel_map(view(a,0,1),view_mut(b,0,1),add_five,1);return b[0];")
    for option in ("--isolated", "--print-result"):
        assert command([stream, option], nested.encode(), 1).startswith(b"E0600 at [")
    for option in ("--c-imports", "--compiler", "--linux-loopback"):
        assert command([stream, option], BATCH.encode(), 1).startswith(b"E0600 at [")


def inherited_links(folder, stream, tools):
    # Closing stdin forces fd zero to be a valid owner endpoint. Each
    # discarded child fd is then reused by the next socketpair, including
    # when the pool grows from three to four after the first dispatch.
    source = repeated(1)
    first = source.index("parallel_try_map(")
    last = source.index(";", first)
    ir = command([stream, "--print-result"], source.encode())
    for level in (0, 2):
        _, exe = compile_module(folder, "links", ir, level, tools)
        for broken in (False, True):
            path = folder / f"links-{level}-{int(broken)}"
            args = ["strace", "-ff", "-qq", "-o", path, "-e",
                    "trace=socketpair,fork,wait4,sendto,read,shutdown,close"]
            if broken:
                # The second owner close and the second child's first
                # inherited close both fail. That PID must still be reaped.
                args += ["-e", "inject=close:error=EIO:when=2"]
            p = subprocess.run([*args, exe], stdin=subprocess.DEVNULL, preexec_fn=lambda: os.close(0),
                               capture_output=True, timeout=15)
            logs = {f.suffix[1:]: f.read_text() for f in folder.glob(path.name+".*")}
            owner, = [log for log in logs.values() if "socketpair(" in log]
            pids = re.findall(r"^fork\(\) += (\d+)$", owner, re.M)
            owners, children = pool_links(owner)
            assert len(pids) == len(owners) == (2 if broken else 4), logs
            assert owners == ["0", *children[:-1]], owner
            assert closed_fds(owner) == children + owners, owner
            assert re.findall(r"^wait4\((\d+),.* = \1$", owner, re.M) == pids, owner
            for i, pid in enumerate(pids):
                log = logs[pid]
                assert closed_fds(log) == [owners[i], *owners[:i]], log
                if broken and i == 1:
                    assert "(INJECTED)" in log and "sendto(" not in log, log
                    assert f"wait4({pid}, [{{WIFEXITED(s) && WEXITSTATUS(s) == 2}}" in owner, owner
                else:
                    assert log.rindex("close(") < log.index(f"sendto({children[i]},"), log
            if broken:
                assert "sendto(" not in owner and owner.count("read(") == 1, owner
                assert (p.returncode, p.stdout, p.stderr) == (
                    101, b"", f"T0007 at [{first},{last})\n".encode()), p
            else:
                assert owner.index("sendto(") < owner.rindex("socketpair("), owner
                assert (p.returncode, p.stdout, p.stderr) == (0, b"42\n", b""), p


def pooled_faults(folder, ir, text, level, tools):
    _, raw = compile_module(folder, "pool", ir, level, tools)
    observed_ir = watch_output(ir)
    _, observed = compile_module(folder, "observed", observed_ir, level, tools)
    # Abrupt worker death before acknowledgment must cause T0007,
    # even when every index could have been computed by another worker.
    marker = b"  call void @batchWork(i32 %caller, ptr %job, ptr %src, ptr %staged"
    assert observed_ir.count(marker) == 1
    broken = observed_ir.replace(marker, b"  call void @exit(i32 2)\n" + marker)
    _, abnormal = compile_module(folder, "abnormal", broken, level, tools)
    first = text.index("parallel_")
    last = text.index(";", first)
    assert command([abnormal], status=101) == f"T0007 at [{first},{last})\n".encode()
    if text == BATCH:
        # Detach before any worker is stopped. A nested shutdown here
        # must observe an empty pool and do no work or unmapping.
        mark = b"define internal i1 @poolJoin(i32 %depth, i64 %n) {\n"
        assert observed_ir.count(mark) == 1
        checked = observed_ir.replace(mark, mark + b"""  %base = load ptr, ptr @poolBase
  %count = load i64, ptr @poolCount
  %empty = icmp eq ptr %base, null
  %zero = icmp eq i64 %count, 0
  %both = and i1 %empty, %zero
  br i1 %both, label %repeat, label %bad
repeat:
  %idle = call i1 @poolStop()
  br i1 %idle, label %continue, label %bad
bad:
  call void @exit(i32 99)
  unreachable
continue:
""")
        _, nested = compile_module(folder, "nested", checked, level, tools)
        counts(folder, nested, b"0\n", 3)
        inject(folder, nested, "fork:error=EAGAIN:when=2", 1, text, pooled=True)
        # A byte alone cannot grant work or let the owner inspect
        # staged output. Force the wrong release value on each side.
        publish = b"store atomic i32 %word, ptr %p release, align 4"
        assert observed_ir.count(publish) == 1
        for value in (b"1", b"2"):
            stale = observed_ir.replace(publish, publish.replace(b"%word", value))
            _, failed = compile_module(folder, "stale", stale, level, tools)
            assert command([failed], status=101) == f"T0007 at [{first},{last})\n".encode()
        # Interrupt the initial send and read in each of the three
        # children and the owner. Every exchange must recover in place.
        log = folder / "interrupts"
        calls = subprocess.run(["strace", "-f", "-qq", "-o", log, "-e", "trace=sendto,read",
                                "-e", "inject=sendto:error=EINTR:when=1",
                                "-e", "inject=read:error=EINTR:when=1", observed],
                               capture_output=True, timeout=15)
        assert (calls.returncode, calls.stdout, calls.stderr) == (0, b"0\n", b""), calls
        assert log.read_text().count("(INJECTED)") == 8, log.read_text()
    for fault, workers in (("mmap:error=ENOMEM", 0), ("mmap:retval=0", 0),
                           ("socketpair:error=EMFILE", 0), ("socketpair:error=EMFILE:when=2", 1),
                           ("socketpair:retval=0", 0), ("fork:error=EAGAIN:when=1", 0),
                           ("fork:error=EAGAIN:when=2", 1), ("close:error=EIO:when=2", 2),
                           ("read:error=EIO:when=2", 2), ("sendto:error=EIO:when=2", 3),
                           ("read:error=EIO:when=5", 3), ("read:error=EINTR:when=4", 3),
                           ("sendto:error=EINTR:when=2", 3), ("read:retval=2:when=2", 2),
                           ("sendto:retval=0:when=2", 3)):
        inject(folder, observed, fault, workers, text, pooled=True)
    # Shutdown follows the last committed batch. Failures here affect
    # process status and still require complete child reaping.
    for fault in ("shutdown:error=EIO:when=2", "close:error=EIO:when=4",
                  *WAIT_FAULTS, "munmap:error=ENOMEM"):
        inject(folder, raw, fault, 3, text, pooled=True)


def live_thread_ids(ir, start):
    assert ir.count(start)==1
    # Require all three workers to be live simultaneously before a
    # single job can run. Every worker reports its real (TGID,TID)
    # to the test in one atomic pipe write, without a libc runtime.
    inject = b'''
  %pid = call i64 asm sideeffect "syscall", "={rax},{rax},~{rcx},~{r11},~{memory}"(i64 39)
  %tid = call i64 asm sideeffect "syscall", "={rax},{rax},~{rcx},~{r11},~{memory}"(i64 186)
  %pair = alloca [2 x i64]
  %second = getelementptr i64, ptr %pair, i64 1
  store i64 %pid, ptr %pair
  store i64 %tid, ptr %second
  %out = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},{rsi},{rdx},~{rcx},~{r11},~{memory}"(i64 1, i64 2, ptr %pair, i64 16)
  %previous = atomicrmw add ptr @arrivals, i32 1 acq_rel
  br label %barrier
barrier:
  %arrived = load atomic i32, ptr @arrivals acquire, align 4
  %full = icmp eq i32 %arrived, 3
  br i1 %full, label %go, label %barrier
go:
'''
    return ir.replace(start, inject+start)+b"\n@arrivals = internal global i32 0\n"


def one_slot_only(module):
    # Report room for one valid slot while the real arena holds the team.
    # The second worker must be refused before mprotect or clone.
    launch, = [line for line in module.splitlines() if b"call i64 @birth170(" in line]
    assert launch.count(b"i64 %length") == 1
    return module.replace(launch,launch.replace(b"i64 %length",b"i64 16777216"))


def high_thread_image(obj, tools):
    # Place the image above the fabricated mapping at zero. Both unmaps
    # must reach the kernel without discarding the executable.
    high = obj.with_suffix(".high")
    command([tools["C100_LD"],"-static","-e","_start","--build-id=none",
             "--fatal-warnings","-Ttext=0x20000000","-o",high,obj])
    return high


def check_zero_stack(trace, slots):
    # Address zero is unusable but still owns a mapping.
    shared = re.search(r"^mmap\(NULL, (\d+), .*MAP_SHARED.* = (0x[0-9a-f]+)$",trace,re.M)
    assert shared and trace.count("INJECTED")==1,trace[:1200]
    length, address = shared.groups()
    assert re.findall(r"^munmap\(([^)]+)\)\s+= 0$",trace,re.M)==[
        f"NULL, {slots * 16777216}",f"{address}, {length}"],trace[:1200]
    assert trace.count("munmap(")==2,trace[:1200]


def thread_slots(trace):
    """Check each real stack range, including failed and partial teams."""
    arena = ticket = None
    stride = 16 * 1024 * 1024
    for line in trace.splitlines():
        mapped = re.match(r"mmap\(NULL, (\d+), PROT_NONE, .*MAP_STACK.* = (0x[0-9a-f]+)$", line)
        if mapped:
            assert arena is None and ticket is None, line
            size, arena = int(mapped[1]), int(mapped[2], 16)
            assert 0 < size <= 16 * stride and size % stride == 0, line
            offset = 0
        elif line.startswith("mprotect("):
            assert arena is not None and ticket is None and offset < size, line
            stack = arena + offset + stride // 2
            assert line.startswith(f"mprotect({stack:#x}, {stride // 2}, PROT_READ|PROT_WRITE)"), line
            if line.endswith(" = 0"):
                offset += stride
                ticket = arena + offset - 32
            else:
                offset = size  # No more launches after a failed protection.
        elif line.startswith("clone("):
            assert ticket is not None, line
            assert f"child_stack={ticket:#x}," in line and f"child_tidptr={ticket:#x})" in line, line
            ticket = None
            if " = -1 " in line:
                offset = size
        elif arena is not None and line.startswith(f"munmap({arena:#x},"):
            assert ticket is None and line.startswith(f"munmap({arena:#x}, {size})"), line
            arena = None
    assert arena is None and ticket is None, trace[-1024:]


def broken_ticket(unit):
    # Corrupt only worker-side lookup. The worker must leave without
    # acknowledging the job or reporting the failure as the owner.
    field = b"  %slot =" if b"@threadReadGate(" in unit else b"  %lane ="
    call = field + b" call i64 @threadRecord(ptr %ticket)"
    assert unit.count(call) == 1
    return unit.replace(call, b"  %wrong = getelementptr i8, ptr %ticket, i64 1\n" +
                        call.replace(b"ptr %ticket", b"ptr %wrong"))


def joined_threads(folder, stream, tools):
    """A real shared address space, a closed startup gate and synchronous teardown."""
    text = BATCH.encode()
    ir = command([stream,"--threads-once-result"],text)
    assert b"@threadSpawn" in ir and b"@poolWorker" not in ir and b"@batchChild" not in ir
    assert b"@jobRecord" not in ir and b"@threadSelf" in ir
    first = text.index(b"parallel_map")
    trap = f"T0007 at [{first},{text.index(b';',first)})\n".encode()
    start = b"work:\n  %frame = getelementptr %Ticket, ptr %ticket"
    assert ir.count(start)==1
    instrument = live_thread_ids(ir, b"  %context = load ptr, ptr %frame\n  %args = load %BatchFrame, ptr %context")
    # A trapping fresh worker locates its record from its own stack.
    # Force the later cancellation to publish first. The earlier trap
    # must retain its exact span and the output loan must remain untouched.
    race_source = CANCEL.replace("6,0,99", "6,99,0")
    source = folder / "fresh-trap.c100"
    source.write_text(race_source)
    race_error = run(ZERO,"run",source,"--print-result",status=101)
    assert race_error[1].startswith(b"T0004 at [")
    race = force_reverse_completion(watch_output(command([stream,"--threads-once-result"],race_source.encode())))
    # Hold the whole team until the owner has entered its first wait.
    # Even failed waits must drain the workers before returning.
    waiting = ir.replace(start,b'''work:
  %go = load atomic i32, ptr @joining acquire, align 4
  %open = icmp ne i32 %go, 0
  br i1 %open, label %run, label %work
run:
  %frame = getelementptr %Ticket, ptr %ticket''')
    wait = b'  %tid = trunc i64 %expected to i32\n  %rc = call i64 asm sideeffect "syscall"'
    assert waiting.count(wait)==1
    waiting = waiting.replace(wait,b'  store atomic i32 1, ptr @joining release, align 4\n'+wait)
    waiting += b"\n@joining = internal global i32 0\n"

    def trace(exe, workers, fault="", expected=b"0\n", truncated=False):
        path = folder/"thread.log"
        flags = ["-e","inject="+fault] if fault else []
        result = subprocess.run(["strace","-qq","-o",path,"-e",
                                 "trace=mmap,mprotect,munmap,clone,clone3,futex,fork,wait4",
                                 *flags,exe],capture_output=True,timeout=20)
        trace = path.read_text()
        assert not re.search(r"^(fork|wait4|clone3)\(",trace,re.M),trace
        thread_slots(trace)
        tids = re.findall(r"^clone\(.*CLONE_VM.*CLONE_THREAD.*CLONE_CHILD_CLEARTID.* = (\d+)$",trace,re.M)
        assert len(tids)==workers,trace
        if fault:
            assert "INJECTED" in trace,trace
        retry = fault.startswith(("futex:error=EINTR:", "futex:error=EAGAIN:", "futex:retval=0:"))
        if fault == "mmap:retval=0:when=2":
            check_zero_stack(trace,3)
        if truncated or (fault and not retry):
            assert (result.returncode,result.stdout,result.stderr)==(101,b"",trap),(result,trace)
        else:
            assert (result.returncode,result.stdout,result.stderr)==(0,expected,b""),(result,trace)
        if workers:
            assert trace.rfind("munmap(")>trace.rfind("clone("),trace
            assert trace.rfind("munmap(")>trace.rfind("futex("),trace
    for level in (0,2):
        _, raced = compile_module(folder,"fresh-race",race,level,tools)
        assert run(raced,status=101) == race_error
        obj, overlap = compile_module(folder,"overlap",watch_output(instrument),level,tools)
        trace(high_thread_image(obj,tools),0,"mmap:retval=0:when=2")
        with subprocess.Popen([overlap],stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
            try:
                output, ids = proc.communicate(timeout=15)
                assert (proc.returncode,output,len(ids))==(0,b"0\n",48),(proc.returncode,output,ids)
                pairs = list(struct.iter_unpack("<QQ",ids))
                assert all(group==proc.pid and tid!=group for group,tid in pairs),pairs
                assert len({tid for group,tid in pairs})==3,pairs
            finally:
                if proc.poll() is None:
                    proc.kill()
        # Any job starting on an incomplete team would write a TID
        # record before reporting failure, which the trace forbids.
        for syscall,count in (("mmap:error=ENOMEM:when=2",0),("clone:error=EAGAIN:when=1",0),
                              ("clone:error=EAGAIN:when=2",1),("mprotect:error=ENOMEM:when=3",2),
                              ("mprotect:retval=1:when=1",0)):
            trace(overlap,count,syscall)
        _, short = compile_module(folder,"short",watch_output(one_slot_only(instrument)),level,tools)
        trace(short,1,truncated=True)
        _, invalid = compile_module(folder,"bad-ticket",watch_output(broken_ticket(ir)),level,tools)
        trace(invalid,3,truncated=True)
        _, wait_exe = compile_module(folder,"join",watch_output(waiting),level,tools)
        trace(wait_exe,3)
        trace(wait_exe,3,"futex:error=EINTR:when=1")
        trace(wait_exe,3,"futex:error=EAGAIN:when=1")
        trace(wait_exe,3,"futex:retval=0:when=1")
        trace(wait_exe,3,"futex:error=ETIMEDOUT:when=1")
        trace(wait_exe,3,"futex:error=EIO:when=1")
        trace(wait_exe,3,"munmap:error=ENOMEM:when=1")
        trace(wait_exe,3,"munmap:error=ENOMEM:when=2")
        # Kernel exit alone is insufficient without an acknowledgment.
        ack = b"store atomic i32 1, ptr %ack release"
        assert ir.count(ack)==1
        _, lost = compile_module(folder,"lost",watch_output(ir.replace(ack,ack.replace(b"1",b"0"))),level,tools)
        assert command([lost],status=101)==trap
        plain = command([stream,"--threads-once"],text)
        _, quiet = compile_module(folder,"plain",plain,level,tools)
        trace(quiet,3,expected=b"")
        _, repeat = compile_module(folder,"repeat",command([stream,"--threads-once-result"],repeated(3).encode()),level,tools)
        trace(repeat,27,expected=b"42\n")
        serial = command([stream,"--threads-once-result"],text.replace(b"add_five, 3",b"add_five, 1"))
        _, direct = compile_module(folder,"direct",serial,level,tools)
        trace(direct,0)
        # Reproduce the very same source on one worker. Neither a
        # hidden one-child team nor a task pool is a serial backend.
        for flag, expected in (("--serial", b""), ("--serial-result", b"0\n")):
            solo = command([stream,flag],text)
            assert b"@solos70" in solo and b"@queue0" in solo and b"@works21" in solo
            for symbol in (b"@threadSpawn", b"@poolWorker", b"@batchChild", b"@batchLaunch", b"@jobClaims"):
                assert symbol not in solo, symbol
            _, exe = compile_module(folder,"solo",solo,level,tools)
            trace(exe,0,expected=expected)


def ticket_addresses(folder, module, tools):
    """Run the installed trap-path lookup without any @guard definition."""
    probe = module[:module.index(b"define internal void @exit(")]
    probe += b"".join(line for line in module.splitlines(keepends=True)
                      if line.startswith((b"declare ", b"@threadArena =", b"@threadLength =", b"@jobClaims =")))
    for name in (b"exit", b"taddr172", b"trecd177", b"threadSelf", b"threadTicket", b"threadLane", b"threadRecord"):
        line, = [s for s in module.splitlines() if s.startswith(b"define internal ") and b"@"+name+b"(" in s]
        start = module.index(line)
        probe += module[start:module.index(b"\n}", start)+3]
    assert b"@guard(" not in probe
    address = b"  %here = ptrtoint ptr %probe to i64"
    assert probe.count(address)==1
    probe = probe.replace(address,b"  %here = load volatile i64, ptr @stack_probe")
    probe += b"""
@stack_probe = internal global i64 0
define internal void @expect(ptr %ticket, i64 %expected) {
  %value = ptrtoint ptr %ticket to i64
  %ok = icmp eq i64 %value, %expected
  br i1 %ok, label %done, label %bad
bad:
  call void @exit(i32 93)
  unreachable
done:
  ret void
}
define void @c100_start() noreturn {
  store ptr inttoptr (i64 4096 to ptr), ptr @threadArena
  store i64 33554432, ptr @threadLength
  store volatile i64 4095, ptr @stack_probe
  %outside = call ptr @threadSelf()
  call void @expect(ptr %outside, i64 0)
  store volatile i64 16781311, ptr @stack_probe
  %first = call ptr @threadSelf()
  call void @expect(ptr %first, i64 16781280)
  store volatile i64 16781312, ptr @stack_probe
  %second = call ptr @threadSelf()
  call void @expect(ptr %second, i64 33558496)
  %owner = call ptr @threadTicket(i64 1)
  call void @expect(ptr %owner, i64 33558496)
  %past = call ptr @threadTicket(i64 2)
  call void @expect(ptr %past, i64 0)
  store volatile i64 33558528, ptr @stack_probe
  %edge = call ptr @threadSelf()
  call void @expect(ptr %edge, i64 0)
  %deep = call i64 @taddr172(i32 512, i64 4096, i64 33554432, i64 1, i64 1)
  %sentinel = inttoptr i64 %deep to ptr
  call void @expect(ptr %sentinel, i64 0)
  store ptr inttoptr (i64 33558528 to ptr), ptr @jobClaims
  %ownerLane = call i64 @threadRecord(ptr null)
  %origin = inttoptr i64 %ownerLane to ptr
  call void @expect(ptr %origin, i64 0)
  %a = call i64 @threadRecord(ptr %first)
  %lane0 = inttoptr i64 %a to ptr
  call void @expect(ptr %lane0, i64 33558536)
  %b = call i64 @threadRecord(ptr %second)
  %lane1 = inttoptr i64 %b to ptr
  call void @expect(ptr %lane1, i64 33558552)
  %bad = call i64 @threadLane(ptr inttoptr (i64 33558497 to ptr))
  %invalid = inttoptr i64 %bad to ptr
  call void @expect(ptr %invalid, i64 0)
  %refused = call i64 @trecd177(i32 512, i64 4096, i64 33554432, i64 33558496, i64 33558528)
  %noReport = inttoptr i64 %refused to ptr
  call void @expect(ptr %noReport, i64 0)
  call void @exit(i32 0)
  unreachable
}
"""
    for level in (0, 2):
        _, exe = compile_module(folder, "tickets", probe, level, tools)
        assert command([exe]) == b""


def reusable_threads(folder, stream, tools):
    """A lazy bounded team survives cancellation, traps and narrower batches."""
    text = BATCH.encode()
    module = command([stream,"--threads-result"],text)
    assert b"@threadStart" in module and b"@loops56" in module and b"@batch57" in module
    ticket_addresses(folder, module, tools)
    assert b"@poolWorker" not in module and b"@batchChild" not in module
    assert b"@jobRecord" not in module and b"@threadSelf" in module
    first = text.index(b"parallel_map")
    trap = f"T0007 at [{first},{text.index(b';',first)})\n".encode()
    dispatch = b"  %ticket = call ptr @threadSelf()\n  %lane = call i64 @threadRecord(ptr %ticket)"
    probe = live_thread_ids(module, dispatch)
    source = repeated(512).encode()
    many = command([stream,"--threads-result"],source)
    # A later precondition failure has to unwind the worker, publish
    # its own record and re-arm the stack for the next invocation.
    recover = force_reverse_completion(command([stream,"--threads-result"],repeated(4).encode()))

    # Kill only slot one before the readiness handshake, or after all
    # its claims but before publishing completion. The other slots can
    # finish their work. A complete counter cannot replace a join.
    def lose_slot(marker):
        assert module.count(marker)==1
        return module.replace(marker,marker+b"""
  %victim = call ptr @threadTicket(i64 1)
  %die = icmp eq ptr %ticket, %victim
  br i1 %die, label %broken, label %resume
broken:
  call void @exit(i32 2)
  unreachable
resume:""")

    early = lose_slot(b"define internal void @threadStart(ptr %ticket) noinline noreturn {")
    late = lose_slot(b"ptr %staged, i64 %n, ptr %shared, ptr %record, i1 false)")

    fixed = command([stream,"--threads-result"],text.replace(b"add_five, 3", b"add_five, 1"))
    ack = b"store atomic i32 1, ptr %ack release"
    assert module.count(ack)==1
    missing = module.replace(ack,ack.replace(b"1",b"0"))
    died = module.replace(dispatch,b"  call void @exit(i32 2)\n  unreachable\nunreached:\n"+dispatch)

    # Drop every private wake in both directions, including the request
    # to stop. Timeouts recheck the phase even when no hint gets through.
    wake, = [line for line in module.splitlines() if b"%wake = call" in line]
    # Drop only the owner's shutdown wake and report a permanent failure.
    # All workers must still consume the stop phase and join before unmap.
    def fail_wake(policy, send=False):
        call, = [line for line in module.splitlines() if policy in line and b"ptr @threadNotify" in line]
        changed = module.replace(call,call.replace(b"ptr @threadNotify",b"ptr @failedWake"))
        hint = b"  %hint = call i1 @threadNotify(i32 %d, i64 %h)\n" if send else b""
        return (changed + b"\ndefine internal i1 @failedWake(i32 %d, i64 %h) {\n" + hint +
                b"  ret i1 false\n}\n")

    no_stop_wake = fail_wake(b"@crews163(")
    # Worker publications are authoritative even when the wake fails.
    no_worker_wake = fail_wake(b"@posts166(")

    # Poison the individual worker's controls just before dispatch,
    # independently of the parent. The entry restore must repair them.
    # Poison after restore to check the ordinary FP guard still traps.
    fp = b"""module fp;
#pure #terminates f64 add(f64 x){return x+1.0;}
i32 main(){
 f64[3] input=[1.0,2.0,3.0];
 f64[3] output=[0.0,0.0,0.0];
 i32 i=0;
 while(i<4){
  parallel_map(view(input,0,3),view_mut(output,0,3),add,3);
  #check(output[0]==2.0 && output[1]==3.0 && output[2]==4.0);
  i=i+1;
 }
 return 0;
}
"""
    controls=command([stream,"--threads-result"],fp)
    restore, = [line+b"\n" for line in controls.splitlines() if b"fnclex" in line]
    poison=b"""  %dirty = alloca i32
  store i32 40832, ptr %dirty
  call void asm sideeffect "ldmxcsr ($0)", "r,~{memory}"(ptr %dirty)
  store i32 1919, ptr %dirty
  call void asm sideeffect "fldcw ($0)", "r,~{memory}"(ptr %dirty)
"""
    # Only the submitting thread writes this counter. Change one of
    # its controls on dispatch two, after the team has already run with
    # valid controls. Require the worker's exact span so a later trap in
    # a caller comparison cannot hide a stale copy of the clone state.
    def second_dispatch(op, normal, changed):
        entry = b"prepare:\n  %shared = inttoptr i64 %handle to ptr"
        assert controls.count(entry)==1
        change = f"""
  %turn = load i32, ptr @dispatchCount
  %increment = add i32 %turn, 1
  store i32 %increment, ptr @dispatchCount
  %second = icmp eq i32 %turn, 1
  %mode = select i1 %second, i32 {changed}, i32 {normal}
  %word = alloca i32
  store i32 %mode, ptr %word
  call void asm sideeffect "{op} ($0)", "r,~{{memory}}"(ptr %word)
""".encode()
        return controls.replace(entry,entry+change)+b"\n@dispatchCount = internal global i32 0\n"

    # Reject reentrant maps through the same effect rule at any width.
    nested=b"""module nested;
#pure #terminates u32 id(u32 x){return x;}
#pure #terminates u32 bad(u32 x){
 u32[2] input=[1,2];
 u32[2] output=[0,0];
 parallel_map(view(input,0,2),view_mut(output,0,2),id,2);
 return output[0];
}
i32 main(){
 u32[2] input=[1,2];
 u32[2] output=[0,0];
 parallel_map(view(input,0,2),view_mut(output,0,2),bad,2);
 return 0;
}
"""
    for mode in ("--threads", "--threads-once", "--serial"):
        for width in (b",id,2",b",id,1"):
            assert command([stream,mode],nested.replace(b",id,2",width),1).startswith(b"E0600 at [")
    # Fail after signaling a worker instead of waiting for the whole
    # team. Shutdown must drain the active subset before either unmap.
    partial=fail_wake(b"@posts167(",send=True)
    fp_start=fp.index(b"x+1.0")
    fp_error=f"T0014 at [{fp_start},{fp_start+5})\n".encode()

    def observed(exe, count, expected=b"0\n", fault="", failure=trap, transport_failed=False):
        path = folder/"persistent.log"
        flags = ["-e","inject="+fault] if fault else []
        calls = "mmap,mprotect,munmap,clone,clone3,fork,wait4"
        if "futex" in fault:
            calls+=",futex"
        result = subprocess.run(["strace","-qq","-o",path,"-e","trace="+calls,*flags,exe],
                                capture_output=True, timeout=60)
        trace = path.read_text()
        assert not re.search(r"^(fork|wait4|clone3)\(",trace,re.M),trace[:1000]
        thread_slots(trace)
        tids = re.findall(r"^clone\(.*CLONE_VM.*CLONE_THREAD.*CLONE_CHILD_CLEARTID.* = (\d+)$",trace,re.M)
        if count is not None:
            assert len(set(tids))==len(tids)==count,trace[:1200]
        if fault:
            assert "INJECTED" in trace,trace[:1200]
        if transport_failed or (fault and "EINTR" not in fault):
            assert (result.returncode,result.stdout,result.stderr)==(101,b"",failure),(result,trace[:1200])
        else:
            assert (result.returncode,result.stdout,result.stderr)==(0,expected,b""),(result,trace[:1200])
        if tids:
            assert trace.count("mmap(")==trace.count("munmap(")==2,trace[:1200]
            assert trace.index("munmap(")>trace.rfind("clone("),trace[:1200]
        elif fault == "mmap:retval=0:when=2":
            check_zero_stack(trace,16)
        elif not fault:
            assert "mmap(" not in trace and "munmap(" not in trace,trace[:1200]

    from test_seed_parallel_map import PAIR_DISTINCT
    mixed = command([stream, "--threads-result"], PAIR_DISTINCT.encode())
    begin = PAIR_DISTINCT.index("parallel {")
    end = PAIR_DISTINCT.index("}", begin)+1
    pair_failure = f"T0007 at [{begin},{end})\n".encode()
    for level in (0,2):
        _, pair = compile_module(folder, "pair", mixed, level, tools)
        observed(pair, 2)
        observed(pair, 1, fault="clone:error=EAGAIN:when=2", failure=pair_failure)
        _, restored=compile_module(folder,"restored",controls.replace(restore,poison+restore),level,tools)
        assert command([restored])==b"0\n"
        _, badfp=compile_module(folder,"badfp",controls.replace(restore,restore+poison),level,tools)
        assert command([badfp], status=101)==fp_error
        for op, normal, changed in (("fldcw",0x037f,0x077f),("ldmxcsr",0x1f80,0x3f80)):
            _, changed_fp = compile_module(folder,op,second_dispatch(op,normal,changed),level,tools)
            assert command([changed_fp],status=101)==fp_error
        # Sticky exception flags change no control. All four maps must succeed.
        flags = second_dispatch("ldmxcsr",0x1f80,0x1fbf)
        _, sticky = compile_module(folder,"sticky",flags,level,tools)
        observed(sticky,3)
        team_obj, shared = compile_module(folder,"team",watch_output(probe),level,tools)
        with subprocess.Popen([shared],stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
            try:
                output, ids = proc.communicate(timeout=20)
                assert (proc.returncode,output,len(ids))==(0,b"0\n",48),(proc.returncode,output,ids)
                pairs = list(struct.iter_unpack("<QQ",ids))
                assert all(group==proc.pid and tid!=group for group,tid in pairs)
                assert len({tid for group,tid in pairs})==3,pairs
            finally:
                if proc.poll() is None:
                    proc.kill()
        for fault,count in (("mmap:error=ENOMEM:when=1",0),("mmap:error=ENOMEM:when=2",0),
                            ("clone:error=EAGAIN:when=1",0),("clone:error=EAGAIN:when=2",1),
                            ("mprotect:error=ENOMEM:when=3",2),
                            ("mprotect:retval=1:when=1",0)):
            observed(shared,count,fault=fault)
        _, short = compile_module(folder,"team-short",watch_output(one_slot_only(probe)),level,tools)
        observed(short,1,transport_failed=True)
        _, invalid = compile_module(folder,"bad-ticket",watch_output(broken_ticket(module)),level,tools)
        observed(invalid,3,transport_failed=True)
        # A missing owner-side record must fail before clearing memory.
        # Idle workers are still stopped and both mappings released.
        clear = b"call i64 @threadLane(ptr %ticket)\n  %valid ="
        assert module.count(clear) == 1
        broken = module.replace(clear, clear.replace(b"ptr %ticket", b"ptr null"))
        _, lost = compile_module(folder,"bad-clear",watch_output(broken),level,tools)
        observed(lost,3,failure=b"T0007 at [0,0)\n",transport_failed=True)
        high = high_thread_image(team_obj,tools)
        observed(high,0,fault="mmap:retval=0:when=2")
        _, single = compile_module(folder,"no-team",fixed,level,tools)
        observed(single,0)
        _, loop = compile_module(folder,"long-team",many,level,tools)
        observed(loop,4,expected=b"42\n")
        # A later growth failure must reap the previously idle team.
        growth=source.index(b"parallel_map")
        fault=f"T0007 at [{growth},{source.index(b';',growth)})\n".encode()
        observed(loop,3,fault="clone:error=EAGAIN:when=4",failure=fault)
        _, aborted = compile_module(folder,"team-partial",watch_output(partial),level,tools)
        assert command([aborted],status=101)==trap
        _, recover_exe = compile_module(folder,"team-recover",recover,level,tools)
        observed(recover_exe,4,expected=b"42\n")
        _, dead = compile_module(folder,"team-dead",watch_output(died),level,tools)
        assert command([dead],status=101)==trap
        for name, ir, count in (("startup",early,2),("completion",late,3)):
            _, failed = compile_module(folder,name,watch_output(ir),level,tools)
            observed(failed,count,transport_failed=True)
        _, silent_stop = compile_module(folder,"team-stop",no_stop_wake,level,tools)
        observed(silent_stop,3,transport_failed=True)
        _, silent_worker = compile_module(folder,"team-worker",no_worker_wake,level,tools)
        observed(silent_worker,3)
        _, lost = compile_module(folder,"team-lost",missing,level,tools)
        assert command([lost],status=101)==trap
        _, ordinary = compile_module(folder,"team-errors",module,level,tools)
        for code in (b"-4",b"0",b"1",b"-5",b"2"):
            dropped = module.replace(wake,b"  %wake = add i64 "+code+b", 0")
            _, silent = compile_module(folder,"team-silent",dropped,level,tools)
            result = subprocess.run([silent],capture_output=True,timeout=10)
            expected = (101,b"",trap) if code in (b"-5",b"2") else (0,b"0\n",b"")
            assert (result.returncode,result.stdout,result.stderr)==expected,(code,result)
        observed(ordinary,3,fault="futex:error=EINTR:when=1")
        observed(ordinary,None,fault="futex:error=EIO:when=1")
        observed(ordinary,3,fault="munmap:error=ENOMEM:when=1")
        observed(ordinary,3,fault="munmap:error=ENOMEM:when=2")


def returning_frame(stream):
    """Five descriptor/width slots, one local identifier, and the packed result."""
    form = """module frame;
#pure #terminates i32 keep(i32 x){return x;}
void run(i32[5] input){auto output=parallel_map(input,keep);}
i32 main(){return 0;}
"""
    for ty, limit in (("i32", 1018), ("u8", 8144)):
        program = form.replace("i32 keep(i32 x)", f"{ty} keep({ty} x)").replace("i32[5]", f"{ty}[5]")
        # One fixed snapshot costs the same number of slots as a
        # returning map result. Packed bytes charge complete words.
        inplace = program.replace("auto output=parallel_map(input,keep);",
                                  "parallel for(i in input){input[i]=keep(input[i]);}")
        for sample in (program, inplace):
            assert command([stream,"--check"], sample.replace("[5]",f"[{limit}]").encode()) == b""
            large = sample.replace("[5]",f"[{limit+1}]").encode()
            rejected = command([stream,"--print-result"],large,1)
            assert rejected.startswith(b"E0200 at ["), rejected
            assert b"temporary slots per function (limit 1024, requested 1025)" in rejected, rejected


def exercise(folder, stream, tools):
    returning_frame(stream)
    src = folder / "map.c100"
    for name, text, expected in cases():
        src.write_text(text)
        status = 0 if isinstance(expected, int) else 101
        reference = run(ZERO, "run", src, "--print-result", status=status)
        if status:
            assert reference[1].startswith(expected.encode()+b" at ["), (name, reference)
        else:
            assert reference == (f"{expected}\n".encode(), b"")
        ir = command([stream, "--print-result"], text.encode())
        isolated = command([stream, "--isolated-result"], text.encode())
        threaded = command([stream, "--threads-result"], text.encode())
        forced_serial = command([stream, "--serial-result"], text.encode())
        if name == "indexed":
            # Align the call delimiters and following source spans. A
            # loop needs exactly the same IR, including trap sites, as
            # the whole-array map for each scheduling backend.
            from test_seed_parallel_map import INDEXED_CALL
            direct = "parallel_map(input, output, add_five, 3".ljust(len(INDEXED_CALL)-1) + ");"
            mapped = text.replace(INDEXED_CALL+"\n", direct)
            assert mapped != text and len(mapped) == len(text)
            for mode, module in (("--print-result", ir), ("--isolated-result", isolated),
                                 ("--threads-result", threaded), ("--serial-result", forced_serial)):
                assert command([stream, mode], mapped.encode()) == module, mode
        for cc in SEEDS:
            assert command([cc, "emit-llvm", src, "--print-result"]) == ir
        for level in (0, 2):
            _, exe = compile_module(folder, "map", ir, level, tools)
            for _ in range(12 if name == "ordered" else 1):
                assert run(exe, status=status) == reference, (name, level)
            if name in ("cancel", "trap-first", "cancel-twice", "trap-twice",
                        "packed-cancel", "packed-trap", "depth-cancel", "depth-trap"):
                for variant in (ir, isolated, threaded):
                    race = force_reverse_completion(watch_output(variant, name.startswith("packed-")))
                    _, reversed_order = compile_module(folder, "reverse", race, level, tools)
                    assert run(reversed_order, status=status) == reference, (name, level)
            if name == "pair-ordered":
                race = force_reverse_completion(threaded, 2)
                _, reversed_order = compile_module(folder, "reversed-pair", race, level, tools)
                assert run(reversed_order, status=status) == reference, (name, level)
            if name in ("pair-late", "pair-second"):
                for variant in (ir, isolated, threaded, forced_serial):
                    _, observed = compile_module(folder, "rollback", watch_pair(variant), level, tools)
                    assert run(observed, status=status) == reference, (name, level)
            if name in ("siblings-trap", "indexed-trap", "inplace-trap", "inplace-width"):
                original = {"inplace-trap": (0,4,1,2,3), "inplace-width": (5,4,1,2,3)}.get(name)
                for variant in (ir, isolated, threaded, forced_serial):
                    watched = watch_output(variant, packed=not original, original=original)
                    _, observed = compile_module(folder, "rollback", watched, level, tools)
                    assert run(observed, status=status) == reference, (name, level)
            if name == "mixed-claims":
                for variant in (ir, isolated, threaded):
                    _, observed = compile_module(folder, "claims", watch_claims(variant), level, tools)
                    assert run(observed, status=status) == reference
            if name in ("ordered", "one", "pool", "cancel", "serial-late"):
                _, observed = compile_module(folder, "watch", watch_output(ir), level, tools)
                assert run(observed, status=status) == reference
            _, fresh = compile_module(folder, "isolated", isolated, level, tools)
            assert run(fresh, status=status) == reference, ("isolated", name, level)
            _, joined = compile_module(folder, "threads", threaded, level, tools)
            assert run(joined, status=status) == reference, ("threads", name, level)
            solo=forced_serial
            if name in ("ordered", "trap-first", "trap-twice", "packed-trap", "depth-trap"):
                solo=watch_output(solo, name.startswith("packed-"))
            _, serial_exe = compile_module(folder, "serial", solo, level, tools)
            assert run(serial_exe, status=status) == reference, ("serial", name, level)
            if name in ("pool", "cancel"):
                pooled_faults(folder, ir, text, level, tools)
                # An abnormal worker exit invalidates all staged output
                # even when another worker has completed every job.
                observed_ir = watch_output(isolated)
                _, observed = compile_module(folder, "old-watch", observed_ir, level, tools)
                child_faults(folder, observed, text)
                marker = b"done:\n  call void @exit(i32 0)\n  unreachable\nerror:"
                assert observed_ir.count(marker) == 1
                abnormal = observed_ir.replace(marker, marker.replace(b"i32 0", b"i32 2"))
                _, failed = compile_module(folder, "abnormal", abnormal, level, tools)
                first = text.index("parallel_")
                last = text.index(";", first)
                assert command([failed], status=101) == f"T0007 at [{first},{last})\n".encode()
                for fault, workers in (("mmap:error=ENOMEM", 0), ("mmap:retval=0", 0),
                                       ("pipe:error=EMFILE", 0),
                                       ("fork:error=EAGAIN:when=1", 0),
                                       ("fork:error=EAGAIN:when=2", 1),
                                       ("fork:error=EAGAIN:when=3", 2),
                                       ("close:error=EIO:when=1", 3),
                                       ("close:error=EIO:when=2", 3),
                                       *((wait, 3) for wait in WAIT_FAULTS),
                                       ("munmap:error=ENOMEM", 3)):
                    inject(folder, observed, fault, workers, text)
    for code, text in [
        ("E0500", BATCH.replace("view_mut(output", "view_mut(input")),
        ("E0400", BATCH.replace("#pure ", "")),
        ("E0700", BATCH.replace("x + 5", "x + 6")),
        ("E0500", TRY.replace("view_mut(output", "view_mut(input")),
        ("E0400", TRY.replace("i32[4] output", "i64[4] output")),
        ("E0400", TRY.replace("auto batch", "Result<usize,u32> batch")),
        ("E0400", TRY.replace("parallel_try_map", "parallel_map")),
        ("E0600", TRY.replace("i32 main", "#pure i32 main")),
        ("E0700", TRY.replace("#requires(x < 1000)", "")),
    ]:
        err = command([stream], text.encode(), 1)
        assert err.startswith(code.encode()+b" at ["), (code, err)
        assert command([stream,"--threads"],text.encode(),1)==err
        assert command([stream,"--serial"],text.encode(),1)==err


# Run the identical policy definitions as ordinary C100 with test workers.
# An unexpected call traps. The second fixture checks that teardown still
# reaches the third slot after a failure in the first slot.
POLICY_CASE = """
bool never(usize i){#check(false);return false;}
bool all(usize i){#check(i<16);return true;}
bool extra(usize i){#check(i>=2 && i<4);return true;}
bool fail(usize i){#check(i<2);return i!=1;}
bool stopTwo(usize i){#check(i<2);return false;}
usize outcome(slice<u8> data,usize i){
    u8 index=data[16*i];
    if(index==0){return 65536;}
    return cast<usize>(index)-1;
}
isize testReserve(usize bytes){#check(bytes==8527872);return 8192;}
isize refused(usize bytes){return -12;}
isize nullMap(usize bytes){return 0;}
isize unexpected(isize handle,usize bytes){#check(false);return -1;}
isize testProtect(isize handle,usize bytes){#check(handle==8192 && bytes==4096);return 0;}
isize denied(isize handle,usize bytes){#check(handle==8192 && bytes==4096);return -1;}
isize testRelease(isize handle,usize bytes){#check(handle==8192 && bytes==8527872);return 0;}
isize broken(isize handle,usize bytes){#check(handle==8192 && bytes==8527872);return -1;}
void none(usize value){#check(false);}
void checkOne(usize value){#check(value==1);}
void checkTwo(usize value){#check(value==2);}
void checkThree(usize value){#check(value==3);}
void clearLink(usize item,usize value){#check(item==2 && value==0);}
void skipMiddle(usize item,usize value){#check(item==1 && value==3);}
void insertAfterTies(usize item,usize value){
    #check((item==4 && value==3) || (item==2 && value==4));
}
void armFourth(usize item,usize wake){#check(item==4 && wake==10);}
usize sequence(usize item){#check(item>=1 && item<=3);if(item==3){return 0;}return item+1;}
usize deadline(usize item){#check(item>=1 && item<=3);if(item==3){return 11;}return 10;}
usize forbidden(usize item){#check(false);return 0;}
void badLink(usize item,usize value){#check(false);}
usize noItems(){return 0;}
usize oneItem(){return 1;}
void idle(){}
void clearQueue(usize item){#check(item==0);}
bool finalPoll(usize item){#check(item==1);return true;}
usize noLink(usize item){#check(item==1);return 0;}
usize taskState(usize item){
    if(item==1){return 2;}
    if(item==2){return 5;}
    if(item==3){return 4;}
    if(item==4){return 0;}
    return 7;
}
usize noParent(usize item){return 0;}
usize taskClaimed(usize item){#check(item==2);return 1;}
usize oneWord(usize item){#check(item==2);return 1;}
void claimForOne(usize item,usize caller){#check((item==2 || item==4) && caller==1);}
void cold(usize item){#check(item==4);}
void consume(usize item,usize state){#check(item==2 && state==7);}
void copyResult(usize item,usize destination,usize words){#check(item==2 && destination==42 && words==1);}
void noCopy(usize item,usize destination,usize words){#check(false);}
usize previousRange(usize table,usize row,usize column){
    #check((table==8 || table==9) && row==0 && column<3);
    if(column==0){return 64;}
    if(column==1){return 96;}
    return table-8;
}
void keepRange(usize table,usize row,usize lo,usize hi,bool exclusive){
    #check(table==8 && row==1);
    #check((lo==64 && hi==96 && !exclusive) || (lo==96 && hi==128 && exclusive) ||
           (lo==0 && hi==0 && exclusive));
}
void noRange(usize table,usize row,usize lo,usize hi,bool exclusive){#check(false);}
void exportRanges(){
    #check(claimExport(8,1,8,64,4,8,7,2,false,previousRange,keepRange)==16);
    #check(claimExport(8,1,0,96,4,8,7,1,true,previousRange,keepRange)==4);
    #check(claimExport(8,1,1048576,1,0,8,7,1,true,previousRange,keepRange)==1048576);
    #check(claimExport(8,1,0,56,2,8,7,1,true,previousRange,noRange)==-4);
    #check(claimExport(9,1,0,88,2,8,7,1,false,previousRange,noRange)==-4);
    #check(claimExport(8,0,0,0,1,8,7,0,true,previousRange,noRange)==-1);
    #check(claimExport(8,0,0,18446744073709551608,1,8,7,0,true,previousRange,noRange)==-1);
    #check(claimExport(8,0,0,18446744073709551608,1,8,7,1,true,previousRange,noRange)==-3);
    #check(claimExport(8,0,0,4,1,8,7,1,true,previousRange,noRange)==-3);
    #check(claimExport(8,1,1,64,16384,512,7,64,true,previousRange,noRange)==-3);
    #check(claimExport(8,1,0,64,18446744073709551615,8,7,1,true,previousRange,noRange)==-3);
    #check(claimExport(8,65,0,64,1,8,7,1,true,previousRange,noRange)==-3);
    #check(claimExport(8,0,0,64,1,8,6,1,true,previousRange,noRange)==-3);
    #check(claimExport(8,0,0,64,1,8,7,65,true,previousRange,noRange)==-3);
    #check(claimExport(8,0,0,64,1,513,7,1,true,previousRange,noRange)==-3);
}
void taskJoins(){
    #check(validWaiter(2,0,forbidden) && validWaiter(2,3,taskState));
    #check(!validWaiter(2,2,forbidden) && !validWaiter(2,1,taskState));
    #check(awaitTask(2,1,taskState,noParent,claimForOne,none,none,noItems));
    #check(awaitTask(4,1,taskState,noParent,claimForOne,cold,checkOne,oneItem));
    #check(!awaitTask(4,1,taskState,noParent,claimForOne,cold,checkOne,noItems));
    #check(!awaitTask(1,1,forbidden,forbidden,badLink,none,none,noItems));
    #check(!awaitTask(0,1,forbidden,forbidden,badLink,none,none,noItems));
    #check(!awaitTask(2,1,forbidden,taskClaimed,badLink,none,none,noItems));
    #check(!awaitTask(5,1,taskState,noParent,badLink,none,none,noItems));
    #check(consumeTask(2,1,42,1,taskState,taskClaimed,oneWord,consume,copyResult,checkTwo));
    #check(consumeTask(2,0,42,1,taskState,noParent,oneWord,consume,copyResult,checkTwo));
    #check(consumeTask(2,1,0,0,taskState,taskClaimed,noParent,consume,noCopy,checkTwo));
    #check(!consumeTask(2,1,42,8193,taskState,taskClaimed,forbidden,badLink,noCopy,none));
    #check(!consumeTask(2,1,42,2,taskState,taskClaimed,oneWord,badLink,noCopy,none));
    #check(!consumeTask(2,1,0,1,taskState,taskClaimed,oneWord,badLink,noCopy,none));
    #check(!consumeTask(2,1,42,0,taskState,taskClaimed,noParent,badLink,noCopy,none));
    #check(!consumeTask(2,0,0,0,taskState,noParent,noParent,badLink,noCopy,none));
    #check(!consumeTask(2,1,42,1,taskState,noParent,forbidden,badLink,noCopy,none));
    #check(!consumeTask(5,1,42,1,taskState,forbidden,forbidden,badLink,noCopy,none));
}
void queues(){
    #check(appendReady(2,0,checkTwo,clearLink,checkTwo,checkTwo));
    #check(!appendReady(0,1,none,badLink,none,none));
    usize maximum=18446744073709551615;
    #check(!delayTask(1,maximum,1,true,0,forbidden,forbidden,badLink,badLink,none,none));
    #check(delayTask(1,maximum,0,false,0,forbidden,forbidden,badLink,badLink,none,checkOne));
    #check(delayTask(1,maximum-1,1,true,0,forbidden,forbidden,badLink,badLink,none,checkOne));
    #check(delayTask(4,8,2,false,1,sequence,deadline,armFourth,insertAfterTies,none,none));
    #check(cancelTask(2,5,false,0,0,none,forbidden,badLink,none,none,none));
    #check(cancelTask(2,6,true,0,0,none,forbidden,badLink,none,none,none));
    #check(cancelTask(2,4,false,0,0,checkTwo,forbidden,badLink,none,none,none));
    #check(cancelTask(2,3,false,1,0,checkTwo,sequence,skipMiddle,none,none,checkTwo));
    #check(cancelTask(2,6,false,0,2,checkTwo,sequence,badLink,none,checkThree,checkTwo));
    #check(!cancelTask(1,3,false,2,1,checkOne,sequence,badLink,none,none,none));
    #check(!driveTasks(1,noItems,noItems,none,none,forbidden,forbidden,none,idle,none,none,finalPoll,forbidden));
    #check(driveTasks(1,oneItem,noItems,none,none,noLink,forbidden,none,idle,clearQueue,clearQueue,finalPoll,forbidden));
}
bool yesInput(){return true;}
bool noInput(){return false;}
void badAction(){#check(false);}
void finishing(usize item,usize state){#check(item==1 && state==5);}
void activating(usize item,usize state){#check(item==2 && state==2);}
usize fetchMax(usize index){#check(index==1);return 255;}
usize badFetch(usize index){return 256;}
void noByte(usize destination,usize tag,usize value){#check(false);}
void noneByte(usize destination,usize tag,usize value){
    #check(destination==8 && tag==0 && value==0);
}
void lastByte(usize destination,usize tag,usize value){
    #check(destination==8 && tag==1 && value==255);
}
bool badInput(){#check(false);return false;}
void noDelay(usize item,usize ticks,bool stopped){#check(false);}
void checkSleep(usize item,usize ticks,bool stopped){#check(item==1 && ticks==3 && !stopped);}
void checkCancelled(usize item,usize ticks,bool stopped){#check(item==1 && ticks==3 && stopped);}
void checkJoin(usize item,usize state){#check(item==1 && state==4);}
void checkReader(usize item,usize state){#check(item==1 && state==6);}
void turns(){
    #check(!parkTask(0,4,0,oneItem,forbidden,badLink,badInput,noDelay,none));
    #check(!parkTask(1,4,0,noItems,forbidden,badLink,badInput,noDelay,none));
    #check(!parkTask(1,4,0,oneItem,noParent,badLink,badInput,noDelay,none));
    #check(!parkTask(1,4,1,oneItem,taskState,badLink,badInput,noDelay,none));
    #check(!parkTask(1,5,0,oneItem,taskState,badLink,badInput,noDelay,none));
    #check(!parkTask(1,1,4294967296,oneItem,taskState,badLink,badInput,noDelay,none));
    // These inert adapters verify the intended operation but leave
    // state at running. The policy must reject before a stack switch.
    #check(!parkTask(1,4,0,oneItem,taskState,checkJoin,badInput,noDelay,none));
    #check(!parkTask(1,6,0,oneItem,taskState,checkReader,badInput,noDelay,none));
    #check(!parkTask(1,1,3,oneItem,taskState,badLink,noInput,checkSleep,none));
    #check(!parkTask(1,1,3,oneItem,taskState,badLink,yesInput,checkCancelled,none));
    #check(spawnTask(4,taskState,noParent,cold));
    #check(!spawnTask(0,forbidden,forbidden,none));
    #check(!spawnTask(3,taskState,forbidden,none));
    #check(!spawnTask(2,noParent,taskClaimed,none));
    #check(completeTask(1,oneItem,taskState,finishing));
    #check(!completeTask(1,noItems,forbidden,badLink));
    #check(!completeTask(1,oneItem,noParent,badLink));
    #check(dispatchTask(0,forbidden,badLink,none,none,noItems)==-1);
    #check(dispatchTask(1,taskState,badLink,none,none,noItems)==-1);
    #check(dispatchTask(2,oneWord,activating,checkTwo,none,noItems)==-1);
    #check(readScript(8,32768,idle,noInput,noItems,fetchMax,checkOne,lastByte));
    #check(readScript(8,1,idle,yesInput,noItems,forbidden,none,noneByte));
    #check(readScript(8,1,idle,noInput,oneItem,forbidden,none,noneByte));
    #check(!readScript(8,0,idle,noInput,oneItem,forbidden,none,noByte));
    #check(!readScript(0,8,badAction,noInput,noItems,forbidden,none,noByte));
    #check(!readScript(8,32769,badAction,noInput,noItems,forbidden,none,noByte));
    #check(!readScript(8,1,idle,noInput,noItems,badFetch,none,noByte));
}
void noWaitFirst(usize item,usize following){#check(item==1 && following==0);}
usize resumedFirst(usize item){#check(item==1);return item;}
isize waitInput(isize amount){#check(amount==-1);return 1;}
isize pendingJob(isize timeout,usize input){#check(timeout==0 && input==0);return 0;}
isize readyJob(isize timeout,usize input){#check(timeout== -1 && input==1);return 3;}
isize badJob(isize timeout,usize input){#check(timeout== -1 && input==0);return 2;}
void takeJob(usize value){#check(value==1 || value==3);}
isize probeInput(isize amount){#check(amount==0);return 0;}
isize errorInput(isize amount){return -5;}
isize forbiddenInput(isize amount){#check(false);return -5;}
isize failedRead(usize address){#check(address==8);return -5;}
isize emptyRead(usize address){#check(address==8);return 0;}
isize goodRead(usize address){#check(address==8);return 1;}
isize badRead(usize address){#check(false);return -5;}
isize fakeOpen(usize address){#check(address==8);return 9;}
isize fileRegular(isize fd){#check(fd==9);return 32768;}
isize fakeRelease(isize fd){#check(fd==9);return -4;}
isize fakePeer(isize fd){#check(fd==9);return 10;}
bool tcpMatch(isize fd,isize key,i32 wanted){
    #check(fd==9);
    return (key==3 && wanted==1) || (key==38 && wanted==6) || (key==18 && wanted==1);
}
bool badLow(isize fd,isize key,i32 wanted){return key!=18;}
usize noArgument(usize stack,usize index){#check(false);return 0;}
usize socketDigits(usize stack,usize index){
    #check(stack==8 && index<=10);
    u8[11] text=[50,49,52,55,52,56,51,54,52,55,0];
    return cast<usize>(text[index]);
}
// 6:ffffffffffffffff0123456789abcdef:65535
usize pinDigits(usize stack,usize index){
    #check(stack==8 && index<=40);
    u8[41] text=[54,58,102,102,102,102,102,102,102,102,102,102,102,102,102,102,102,102,
                 48,49,50,51,52,53,54,55,56,57,97,98,99,100,101,102,58,54,53,53,51,53,0];
    return cast<usize>(text[index]);
}
isize pinnedOctet(usize index){
    if(index==128){return 28;}
    u8[28] peer=[10,0,255,255,0,0,0,0,255,255,255,255,255,255,255,255,
                 1,35,69,103,137,171,205,239,0,0,0,0];
    return cast<isize>(peer[index]);
}
isize scopedOctet(usize index){
    if(index==27){return 1;}
    return pinnedOctet(index);
}
isize shortPeer(usize index){#check(index==128);return 27;}
bool matchPin(usize width,usize high,usize low,usize port){
    #check(width==32 && high==18446744073709551615 && low==81985529216486895 && port==65535);
    #check(!matchesPeer(width,high,low,port,shortPeer));
    #check(!matchesPeer(width,high,low,port,scopedOctet));
    return matchesPeer(width,high,low,port,pinnedOctet);
}
bool noPin(usize width,usize high,usize low,usize port){#check(false);return false;}
bool denyPin(usize width,usize high,usize low,usize port){return false;}
isize highDescriptor(usize fd){#check(fd==2147483647);return 3;}
isize closeZero(isize fd){#check(fd==0);return -4;}
isize denyPacketFile(){#check(false);return -1;}
isize fixedPacketFile(){return 9;}
bool denyPacketRun(isize exe,isize input,isize output){#check(false);return false;}
isize snapshotRelease(isize fd){#check(fd==9);return 0;}
isize denyFetch(isize fd,usize address,usize used,usize available){#check(false);return 0;}
isize shortFetch(isize fd,usize address,usize used,usize available){
    #check(fd==9 && address==11 && used+available==5);
    if(used==0){return 3;}
    if(used==3){return 1;}
    #check(used==4);
    return 0;
}
isize brokenFetch(isize fd,usize address,usize used,usize available){
    if(used==0){return 1;}
    return -5;
}
isize overFetch(isize fd,usize address,usize used,usize available){return 6;}
isize fullFetch(isize fd,usize address,usize used,usize available){return 5;}
isize emptyFetch(isize fd,usize address,usize used,usize available){return 0;}
usize mixedDigits(usize text,usize index){
    #check(text==8 && index<=6);
    u8[7] chars=[48,48,65,97,102,70,0];
    return cast<usize>(chars[index]);
}
usize oddDigits(usize text,usize index){
    #check(text==8 && index<=1);
    if(index==0){return 65;}
    return 0;
}
void stagedByte(usize index,usize value){
    #check((index==0 && value==0) || (index==1 && value==170) || (index==2 && value==255));
}
bool taskFlag(usize argv,usize index,usize flag){
    #check(argv==9 && (index==1 || index==2 || index==4 || index==6) && flag<10);
    return (index==1 && flag==3) || (index==2 && flag==4) ||
           (index==4 && flag==9) || (index==6 && flag==5);
}
isize fullScript(usize argv,usize index){#check(argv==9 && index==5);return 32768;}
isize longScript(usize argv,usize index){return 32769;}
isize badScript(usize argv,usize index){return -1;}
void noSelection(usize argv,usize name,usize mode,isize source,bool printing){#check(false);}
void selectedScript(usize argv,usize name,usize mode,isize source,bool printing){
    #check(argv==9 && name==3 && mode==18 && source==32768 && printing);
}
usize sampleWord(usize argv,usize index){
    #check(argv==8 && index>=2 && index<=3);
    return index;
}
usize sampleChar(usize text,usize offset){
    if(text==2){#check(offset==0);return 0;}
    #check(text==3 && offset<2);
    if(offset==0){return 255;}
    return 0;
}
usize missingWord(usize argv,usize index){return 0;}
usize impossibleChar(usize text,usize offset){return 256;}
void sampleByte(usize index,usize value){
    #check((index==0 && value==0) || (index==1 && value==255) || (index==2 && value==0));
}
void argumentPolicy(){
    #check(!stageArguments(2,8,noArgument,noArgument,badLink,none));
    #check(!stageArguments(32771,8,noArgument,noArgument,badLink,none));
    #check(!stageArguments(3,0,noArgument,noArgument,badLink,none));
    #check(!stageArguments(3,8,missingWord,noArgument,badLink,none));
    #check(!stageArguments(3,8,sampleWord,impossibleChar,badLink,none));
    #check(stageArguments(4,8,sampleWord,sampleChar,sampleByte,checkThree));
}
void taskOptionPolicy(){
    argumentPolicy();
    #check(decodeTaskBytes(0,noArgument,badLink)==-1);
    #check(decodeTaskBytes(8,oddDigits,badLink)==-1);
    #check(decodeTaskBytes(8,mixedDigits,stagedByte)==3);
    #check(!taskOptions(2,9,taskFlag,fullScript,noSelection));
    #check(!taskOptions(8,9,taskFlag,fullScript,noSelection));
    #check(!taskOptions(7,0,taskFlag,fullScript,noSelection));
    #check(!taskOptions(7,9,taskFlag,badScript,noSelection));
    #check(!taskOptions(7,9,taskFlag,longScript,noSelection));
    #check(taskOptions(7,9,taskFlag,fullScript,selectedScript));
}
isize noTaskStatus(){#check(false);return -1;}
isize inWorker(){return 0;}
isize inOwner(){return 1;}
isize parentChannel(){return 8;}
isize cleanTask(){return 2;}
bool noProbe(isize channel){#check(false);return false;}
bool noSignal(isize channel,usize word){#check(false);return false;}
bool taskSignal(isize channel,usize word){#check(channel==8 && word==9);return true;}
isize noPacket(isize channel,usize word){#check(false);return -1;}
isize taskPacket(isize channel,usize word){#check(channel==8 && word==9);return 4;}
isize shortPacket(isize channel,usize word){return 3;}
isize nextTurn(usize word){#check(word==9);return 9;}
isize pausedTask(usize word){#check(word==9);return 3;}
isize taskPair(slice_mut<i32> endpoints){
    #check(endpoints.len==2 && endpoints[0]==-1 && endpoints[1]==-1);
    endpoints[0]=8;
    endpoints[1]=9;
    return 0;
}
isize partialPair(slice_mut<i32> endpoints){endpoints[1]=9;return 0;}
isize samePair(slice_mut<i32> endpoints){endpoints[0]=9;endpoints[1]=9;return 0;}
isize taskPid(){return 17;}
isize failedFork(){return -11;}
void noCloseTask(isize file){#check(false);}
void closeWorker(isize file){#check(file==9);}
void closeOwner(isize file){#check(file==8);}
void closeBoth(isize file){#check(file==8 || file==9);}
void detachTask(isize file){#check(file==6 || file==7 || file==8);}
void noStoreTask(isize pid,isize channel){#check(false);}
void storeOwner(isize pid,isize channel){#check(pid==17 && channel==8);}
void storeWorker(isize pid,isize channel){#check(pid==-1 && channel==9);}
void dropTask(isize pid,isize channel){#check(pid==-1 && channel==-1);}
void forbiddenTask(isize code){#check(false);}
void taskAbort(isize code){#check(code==99);}
void sessionLife(){
    #check(sessionLaunch(6,7,partialPair,noTaskStatus,noTaskStatus,noTaskStatus,noTaskStatus,closeWorker,noStoreTask,forbiddenTask)==-1);
    #check(sessionLaunch(6,7,samePair,noTaskStatus,noTaskStatus,noTaskStatus,noTaskStatus,closeWorker,noStoreTask,forbiddenTask)==-1);
    #check(sessionLaunch(6,7,taskPair,inWorker,noTaskStatus,noTaskStatus,noTaskStatus,closeBoth,noStoreTask,forbiddenTask)==-1);
    #check(sessionLaunch(6,7,taskPair,inOwner,failedFork,noTaskStatus,noTaskStatus,closeBoth,noStoreTask,forbiddenTask)==-1);
    #check(sessionLaunch(6,7,taskPair,inOwner,taskPid,noTaskStatus,noTaskStatus,closeWorker,storeOwner,forbiddenTask)==1);
    #check(sessionLaunch(6,7,taskPair,inOwner,inWorker,inWorker,inOwner,detachTask,storeWorker,forbiddenTask)==0);
    #check(sessionLaunch(6,7,taskPair,inOwner,inWorker,inOwner,inOwner,noCloseTask,noStoreTask,taskAbort)==-1);
    #check(sessionLaunch(6,7,taskPair,inOwner,inWorker,inWorker,taskPid,noCloseTask,noStoreTask,taskAbort)==-1);
    #check(sessionCollect(0,8,noStoreTask,noCloseTask,neverWait)==-1);
    #check(sessionCollect(2147483648,8,noStoreTask,noCloseTask,neverWait)==-1);
    #check(sessionCollect(17,8,dropTask,closeOwner,cleanExit)==1);
    #check(sessionCollect(17,8,dropTask,closeOwner,badExit)==2);
    #check(sessionCollect(17,8,dropTask,closeOwner,wrongPid)==-1);
    #check(sessionCollect(17,8,dropTask,closeOwner,noStatus)==-1);
}
isize shortOutput(isize fd,usize base,usize left){
    #check(fd==1 && base+left==18);
    if(base==8){return 3;}
    #check(base==11);
    return 7;
}
isize excessOutput(isize fd,usize base,usize left){return 11;}
isize emptyOutput(isize fd,usize base,usize left){return 0;}
isize failedOutput(isize fd,usize base,usize left){return -5;}
void outputPolicy(){
    #check(flushOutput(1,0,0,noTransfer));
    #check(!flushOutput(3,8,10,noTransfer));
    #check(!flushOutput(1,0,10,noTransfer));
    #check(!flushOutput(1,8,67108865,noTransfer));
    #check(!flushOutput(1,18446744073709551615,1,noTransfer));
    #check(flushOutput(1,8,10,shortOutput));
    #check(!flushOutput(1,8,10,excessOutput));
    #check(!flushOutput(1,8,10,emptyOutput));
    #check(!flushOutput(1,8,10,failedOutput));
    #check(flushOutput(2,8,10,failedOutput));
}
bool serverPoll(isize fd,isize ms){
    #check((fd==7 && ms==-1) || (fd==8 && ms==1000));
    return true;
}
bool timedPoll(isize fd,isize ms){#check(fd==7 && ms==100);return false;}
bool noServer(isize fd,isize ms){#check(fd==7 && ms==-1);return false;}
bool slowPeer(isize fd,isize ms){return fd==7;}
isize nextClient(isize fd){#check(fd==7);return 8;}
isize noClient(isize fd){#check(false);return -1;}
bool foreignClient(isize fd){#check(fd==8);return false;}
bool sameClient(isize fd){#check(fd==8);return true;}
isize fullMessage(isize fd){#check(fd==8);return 32768;}
isize longMessage(isize fd){#check(fd==8);return 32769;}
isize noResponse(isize fd){return -4;}
isize emptyMessage(isize fd){#check(fd==8);return 0;}
void checkedRequest(isize fd,isize count){#check(fd==8 && count==32768);}
bool noRequest(isize fd,isize start,isize size){#check(false);return false;}
bool lostRequest(isize fd,isize start,isize size){return false;}
bool oneRequest(isize fd,isize start,isize size){#check(fd==8 && start==5 && size==32763);return true;}
bool clientPoll(isize fd,isize ms){#check(fd==8 && ms==30000);return true;}
bool noClientPoll(isize fd,isize ms){#check(false);return false;}
void fullReply(isize n){#check(n==32768);}
void channelPolicy(){
    #check(sessionAccept(7,1,-1,noServer,noClient,noProbe,noClient,noStoreTask,noCloseTask)==-1);
    #check(sessionAccept(7,1,17,timedPoll,noClient,noProbe,noClient,noStoreTask,noCloseTask)==0);
    #check(sessionAccept(7,3,-1,timedPoll,noClient,noProbe,noClient,noStoreTask,noCloseTask)==0);
    #check(sessionAccept(7,1,-1,serverPoll,nextClient,foreignClient,noClient,noStoreTask,closeOwner)==0);
    #check(sessionAccept(7,1,-1,slowPeer,nextClient,sameClient,noClient,noStoreTask,closeOwner)==0);
    #check(sessionAccept(7,1,-1,serverPoll,nextClient,sameClient,emptyMessage,noStoreTask,closeOwner)==0);
    #check(sessionAccept(7,1,-1,serverPoll,nextClient,sameClient,longMessage,noStoreTask,closeOwner)==0);
    #check(sessionAccept(7,1,-1,serverPoll,nextClient,sameClient,fullMessage,checkedRequest,noCloseTask)==32768);
    #check(!sessionClient(8,-1,32768,noRequest,noClientPoll,noClient,noCloseTask));
    #check(!sessionClient(8,5,5,noRequest,noClientPoll,noClient,noCloseTask));
    #check(!sessionClient(8,5,32769,noRequest,noClientPoll,noClient,noCloseTask));
    #check(!sessionClient(8,5,32768,lostRequest,noClientPoll,noClient,noCloseTask));
    #check(!sessionClient(8,5,32768,oneRequest,slowPeer,noClient,noCloseTask));
    #check(!sessionClient(8,5,32768,oneRequest,clientPoll,noResponse,noCloseTask));
    #check(!sessionClient(8,5,32768,oneRequest,clientPoll,longMessage,noCloseTask));
    #check(sessionClient(8,5,32768,oneRequest,clientPoll,fullMessage,fullReply));
}
isize credentials(isize peer,slice_mut<isize> data){
    #check(peer==8 && data.len==2 && data[0]==-1 && data[1]==-1);
    data[0]=12;data[1]=4294967294;return 0;
}
isize shortCredentials(isize peer,slice_mut<isize> data){data[0]=8;data[1]=7;return 0;}
isize longCredentials(isize peer,slice_mut<isize> data){data[0]=16;data[1]=7;return 0;}
isize missingUser(isize peer,slice_mut<isize> data){data[0]=12;return 0;}
isize failedCredentials(isize peer,slice_mut<isize> data){data[0]=12;data[1]=7;return -1;}
isize noCredentials(isize peer,slice_mut<isize> data){#check(false);return -1;}
void sessionUid(isize uid){#check(uid==1);}
void copySessionName(isize pos){#check(pos>=0 && pos<64);}
void publishSession(isize fd){#check(fd==8);}
isize attachSession(isize fd,isize length){#check(fd==8 && length==80);return 0;}
isize denySession(isize fd,isize length){#check(fd==8);return -1;}
isize serveSession(isize fd,isize backlog){#check(fd==8 && backlog==32);return 0;}
isize noAttach(isize fd,isize length){#check(false);return -1;}
void credentialPolicy(){
    #check(!sessionPeer(-1,7,noCredentials));
    #check(!sessionPeer(8,4294967295,noCredentials));
    #check(!sessionPeer(8,7,credentials));
    #check(!sessionPeer(8,7,shortCredentials));
    #check(!sessionPeer(8,7,longCredentials));
    #check(!sessionPeer(8,7,missingUser));
    #check(!sessionPeer(8,7,failedCredentials));
    #check(sessionPeer(8,4294967294,credentials));
    #check(!sessionOpen(0,1,noTaskStatus,noCloseTask,noCloseTask,noTaskStatus,noAttach,noAttach,noAttach,noProbe,noCloseTask,noCloseTask));
    #check(!sessionOpen(65,1,noTaskStatus,noCloseTask,noCloseTask,noTaskStatus,noAttach,noAttach,noAttach,noProbe,noCloseTask,noCloseTask));
    #check(!sessionOpen(64,3,noTaskStatus,noCloseTask,noCloseTask,noTaskStatus,noAttach,noAttach,noAttach,noProbe,noCloseTask,noCloseTask));
    #check(!sessionOpen(64,1,failedFork,noCloseTask,noCloseTask,noTaskStatus,noAttach,noAttach,noAttach,noProbe,noCloseTask,noCloseTask));
    #check(!sessionOpen(64,1,inOwner,sessionUid,copySessionName,failedFork,noAttach,noAttach,noAttach,noProbe,noCloseTask,noCloseTask));
    #check(!sessionOpen(64,1,inOwner,sessionUid,copySessionName,parentChannel,denySession,noAttach,noAttach,noProbe,closeOwner,noCloseTask));
    #check(!sessionOpen(64,1,inOwner,sessionUid,copySessionName,parentChannel,attachSession,noAttach,noAttach,foreignClient,closeOwner,noCloseTask));
    #check(!sessionOpen(64,0,inOwner,sessionUid,copySessionName,parentChannel,noAttach,denySession,noAttach,noProbe,closeOwner,noCloseTask));
    #check(!sessionOpen(64,2,inOwner,sessionUid,copySessionName,parentChannel,noAttach,attachSession,denySession,noProbe,closeOwner,noCloseTask));
    #check(sessionOpen(64,0,inOwner,sessionUid,copySessionName,parentChannel,noAttach,attachSession,serveSession,noProbe,noCloseTask,publishSession));
    #check(sessionOpen(64,2,inOwner,sessionUid,copySessionName,parentChannel,noAttach,attachSession,serveSession,noProbe,noCloseTask,publishSession));
    #check(sessionOpen(64,1,inOwner,sessionUid,copySessionName,parentChannel,attachSession,noAttach,noAttach,sameClient,noCloseTask,publishSession));
}
isize sizeImage(isize fd,isize bytes){#check(fd==8 && bytes==59768832);return 0;}
isize oldImage(isize base,isize bytes){#check(base==30 && bytes==59768832);return 0;}
isize zeroImage(isize base,isize bytes){#check(base==0 && bytes==59768832);return 0;}
isize noImage(isize fd,isize bytes,isize mode){#check(false);return -1;}
isize privateMap(isize fd,isize bytes,isize mode){#check(fd==8 && bytes==59768832 && mode==2);return 40;}
isize sharedMap(isize fd,isize bytes,isize mode){#check(fd==8 && bytes==59768832 && mode==1);return 50;}
isize zeroMapImage(isize fd,isize bytes,isize mode){return 0;}
isize failMapImage(isize fd,isize bytes,isize mode){return -12;}
void prepareImage(isize base){#check(base==50);}
void publishImage(isize base){#check(base==40);}
void imagePolicy(){
    #check(liveSpawn(0,30,noTaskStatus,noAttach,inWorker,noImage,noCloseTask,forbiddenTask,neverWait,noCloseTask,noAttach,noCloseTask)==0);
    #check(liveSpawn(0,30,noTaskStatus,noAttach,taskPid,noImage,noCloseTask,forbiddenTask,cleanExit,noCloseTask,noAttach,noCloseTask)==1);
    #check(liveSpawn(1,30,failedFork,noAttach,noTaskStatus,noImage,noCloseTask,forbiddenTask,neverWait,noCloseTask,noAttach,noCloseTask)==-1);
    #check(liveSpawn(1,30,parentChannel,denySession,noTaskStatus,noImage,noCloseTask,forbiddenTask,neverWait,noCloseTask,noAttach,closeOwner)==-1);
    #check(liveSpawn(1,30,parentChannel,sizeImage,failedFork,noImage,noCloseTask,forbiddenTask,neverWait,noCloseTask,noAttach,closeOwner)==-1);
    #check(liveSpawn(1,30,parentChannel,sizeImage,inWorker,sharedMap,prepareImage,forbiddenTask,neverWait,noCloseTask,noAttach,closeOwner)==0);
    #check(liveSpawn(1,30,parentChannel,sizeImage,inWorker,zeroMapImage,noCloseTask,taskAbort,neverWait,noCloseTask,zeroImage,closeOwner)==-1);
    #check(liveSpawn(1,30,parentChannel,sizeImage,inWorker,failMapImage,noCloseTask,taskAbort,neverWait,noCloseTask,noAttach,closeOwner)==-1);
    #check(liveSpawn(1,30,parentChannel,sizeImage,taskPid,noImage,noCloseTask,forbiddenTask,wrongPid,noCloseTask,noAttach,closeOwner)==-1);
    #check(liveSpawn(1,30,parentChannel,sizeImage,taskPid,noImage,noCloseTask,forbiddenTask,noStatus,noCloseTask,noAttach,closeOwner)==-1);
    #check(liveSpawn(1,30,parentChannel,sizeImage,taskPid,noImage,noCloseTask,forbiddenTask,badExit,noCloseTask,noAttach,closeOwner)==2);
    #check(liveSpawn(1,30,parentChannel,sizeImage,taskPid,zeroMapImage,noCloseTask,forbiddenTask,cleanExit,noCloseTask,zeroImage,closeOwner)==-1);
    #check(liveSpawn(1,30,parentChannel,sizeImage,taskPid,failMapImage,noCloseTask,forbiddenTask,cleanExit,noCloseTask,noAttach,closeOwner)==-1);
    #check(liveSpawn(1,0,parentChannel,sizeImage,taskPid,privateMap,noCloseTask,forbiddenTask,cleanExit,publishImage,noAttach,closeOwner)==1);
    #check(liveSpawn(1,30,parentChannel,sizeImage,taskPid,privateMap,noCloseTask,forbiddenTask,cleanExit,publishImage,oldImage,closeOwner)==1);
}
isize keepEntry(isize fd){#check(fd==8);return 0;}
isize failEntry(isize fd){#check(fd==8);return -4;}
isize projectBytes(isize fd,isize capacity){#check(fd==8 && capacity==4194305);return 41;}
isize unreadableEntry(isize fd,isize capacity){return -1;}
isize plainBytes(isize capacity){#check(capacity==4194305);return 4194304;}
isize overflowBytes(isize capacity){return capacity;}
void publishEntry(isize length){#check(length==41);}
void publishPlain(isize length){#check(length==4194304);}
bool noSelector(){#check(false);return false;}
bool validSelector(){return true;}
bool badSelector(){return false;}
void proofLimit(isize capacity){#check(capacity==8193);}
void fetchPolicy(){
    #check(liveFetch(0,91,1,1,0,noTaskStatus,noClient,noCloseTask,noAttach,noClient,noTaskStatus,noCloseTask,noSelector,noCloseTask)==-1);
    #check(liveFetch(1,56,1,0,0,noTaskStatus,noClient,noCloseTask,noAttach,plainBytes,noTaskStatus,publishPlain,noSelector,noCloseTask)==0);
    #check(liveFetch(1,56,1,0,0,noTaskStatus,noClient,noCloseTask,noAttach,overflowBytes,noTaskStatus,noCloseTask,noSelector,noCloseTask)==-1);
    #check(liveFetch(1,90,1,0,0,failedFork,noClient,noCloseTask,noAttach,noClient,noTaskStatus,noCloseTask,noSelector,noCloseTask)==-1);
    #check(liveFetch(1,91,4,1,0,parentChannel,failEntry,closeOwner,noAttach,noClient,noTaskStatus,noCloseTask,noSelector,noCloseTask)==-1);
    #check(liveFetch(1,90,1,0,0,parentChannel,keepEntry,noCloseTask,projectBytes,noClient,noTaskStatus,publishEntry,noSelector,noCloseTask)==0);
    #check(liveFetch(1,91,3,0,0,parentChannel,keepEntry,noCloseTask,unreadableEntry,noClient,failedFork,noCloseTask,noSelector,noCloseTask)==-304);
    #check(liveFetch(1,91,3,0,0,parentChannel,keepEntry,noCloseTask,unreadableEntry,noClient,inOwner,noCloseTask,noSelector,noCloseTask)==-1);
    #check(liveFetch(1,91,4,1,1,parentChannel,keepEntry,closeOwner,noAttach,plainBytes,inOwner,publishPlain,validSelector,noCloseTask)==0);
    #check(liveFetch(1,91,4,1,0,parentChannel,keepEntry,closeOwner,noAttach,plainBytes,inOwner,publishPlain,validSelector,proofLimit)==0);
    #check(liveFetch(1,56,4,1,0,noTaskStatus,noClient,noCloseTask,noAttach,plainBytes,noTaskStatus,publishPlain,badSelector,proofLimit)==-1);
}
bool noServerSlot(usize stack,usize index){#check(false);return false;}
bool denySlot(usize stack,usize index){return false;}
bool thirdSlot(usize stack,usize index){#check(stack==9 && index==3);return true;}
bool fourthSlot(usize stack,usize index){#check(stack==9 && index==4);return true;}
bool fifthSlot(usize stack,usize index){#check(stack==9 && index==5);return true;}
bool sixthSlot(usize stack,usize index){#check(stack==9 && index==6);return true;}
bool noBackend(usize stack,usize index,usize flag){#check(false);return false;}
bool asyncBackend(usize stack,usize index,usize flag){
    if (flag==64) { return false; }
    #check(stack==9 && (index==4 || index==5) && flag==4);return true;
}
bool nativeBackend(usize stack,usize index,usize flag){return flag!=64 && !asyncBackend(stack,index,flag);}
usize serverName(usize stack,usize index){#check(stack==9 && index==5);return 8;}
void manualServer(usize role,usize name){#check(role==1 && name==0);}
void watchedServer(usize role,usize name){#check(role==3 && name==0);}
void watchedTask(usize role,usize name){#check(role==3 && name==8);}
void noDerivation(usize stack,usize offset){#check(false);}
void derivedSlot(usize stack,usize offset){#check(stack==9 && (offset==2 || offset==4));}
bool derivedBackend(usize stack,usize index,usize flag){
    if (flag==64) { return stack==9 && (index==4 || index==6); }
    return asyncBackend(stack,index,flag);
}
usize taskOrSelector(usize stack,usize index){#check(stack==9 && (index==5 || index==7));return 8;}
void serverPolicy(){
    #check(!startServer(0,3,0,0,noServerSlot,noBackend,noArgument,noArgument,noServerSlot,noServerSlot,noServerSlot,noSelector,badLink,noDerivation));
    #check(!startServer(9,3,2,0,noServerSlot,noBackend,noArgument,noArgument,noServerSlot,noServerSlot,noServerSlot,noSelector,badLink,noDerivation));
    #check(!startServer(9,5,0,2,noServerSlot,noBackend,noArgument,noArgument,noServerSlot,noServerSlot,noServerSlot,noSelector,badLink,noDerivation));
    #check(!startServer(9,0,0,1,noServerSlot,noBackend,noArgument,noArgument,noServerSlot,noServerSlot,noServerSlot,noSelector,badLink,noDerivation));
    #check(!startServer(9,18446744073709551615,0,0,noServerSlot,noBackend,noArgument,noArgument,noServerSlot,noServerSlot,noServerSlot,noSelector,badLink,noDerivation));
    #check(!startServer(9,4,0,0,noServerSlot,noBackend,noArgument,noArgument,noServerSlot,noServerSlot,noServerSlot,noSelector,badLink,noDerivation));
    #check(!startServer(9,8,0,1,noServerSlot,nativeBackend,noArgument,noArgument,noServerSlot,noServerSlot,noServerSlot,noSelector,badLink,noDerivation));
    #check(!startServer(9,8,1,0,denySlot,noBackend,noArgument,noArgument,noServerSlot,noServerSlot,noServerSlot,noSelector,badLink,noDerivation));
    #check(!startServer(9,6,0,1,noServerSlot,asyncBackend,noArgument,noArgument,noServerSlot,noServerSlot,noServerSlot,noSelector,badLink,noDerivation));
    #check(!startServer(9,5,0,0,noServerSlot,asyncBackend,missingWord,noArgument,noServerSlot,noServerSlot,noServerSlot,noSelector,badLink,noDerivation));
    #check(!startServer(9,5,1,0,noServerSlot,asyncBackend,serverName,missingWord,noServerSlot,noServerSlot,noServerSlot,noSelector,badLink,noDerivation));
    #check(!startServer(9,5,0,0,noServerSlot,nativeBackend,noArgument,noArgument,denySlot,noServerSlot,noServerSlot,noSelector,badLink,noDerivation));
    #check(!startServer(9,5,0,0,noServerSlot,nativeBackend,noArgument,noArgument,fourthSlot,denySlot,noServerSlot,noSelector,badLink,noDerivation));
    #check(!startServer(9,3,1,0,noServerSlot,noBackend,noArgument,noArgument,noServerSlot,noServerSlot,denySlot,noSelector,badLink,noDerivation));
    #check(!startServer(9,3,1,0,noServerSlot,noBackend,noArgument,noArgument,noServerSlot,noServerSlot,thirdSlot,badSelector,badLink,noDerivation));
    #check(startServer(9,3,0,0,noServerSlot,noBackend,noArgument,noArgument,noServerSlot,noServerSlot,thirdSlot,noSelector,manualServer,noDerivation));
    #check(startServer(9,7,1,1,thirdSlot,noBackend,noArgument,noArgument,noServerSlot,noServerSlot,thirdSlot,noSelector,watchedServer,noDerivation));
    #check(startServer(9,9,0,1,fifthSlot,nativeBackend,noArgument,noArgument,fifthSlot,sixthSlot,thirdSlot,noSelector,manualServer,noDerivation));
    #check(startServer(9,8,1,0,fourthSlot,asyncBackend,serverName,oddDigits,noServerSlot,noServerSlot,thirdSlot,validSelector,watchedTask,noDerivation));
    #check(!startServer(9,5,0,0,noServerSlot,derivedBackend,missingWord,noArgument,noServerSlot,noServerSlot,noServerSlot,noSelector,badLink,noDerivation));
    #check(!startServer(9,5,0,0,noServerSlot,derivedBackend,serverName,missingWord,noServerSlot,noServerSlot,noServerSlot,noSelector,badLink,noDerivation));
    #check(startServer(9,5,0,0,noServerSlot,derivedBackend,serverName,oddDigits,noServerSlot,noServerSlot,thirdSlot,noSelector,manualServer,derivedSlot));
    #check(startServer(9,7,1,0,noServerSlot,derivedBackend,taskOrSelector,oddDigits,noServerSlot,noServerSlot,thirdSlot,validSelector,watchedTask,derivedSlot));
}
usize watchChar(usize text,usize index){
    #check(index<=255);
    if(text==1){if(index==255){return 0;}return 97;}
    if(text==2){return 97;}
    if(text==3 || text==4){if(index==text){return 0;}return 46;}
    if(text==5){return 0;}
    if(text==6 || text==7){if(index==text-5){return 0;}return 46;}
    if(text==8){if(index==254){return 47;}return 97;}
    return 256;
}
usize watchWord(usize stack,usize index){
    #check(stack==9 && (index==3 || index==4));return index;
}
usize invalidPin(usize stack,usize index){
    if(index==4){return 7;}return watchWord(stack,index);
}
bool noWatchLeaf(usize text,ArgumentByte fetch){#check(false);return false;}
bool seventhSlot(usize stack,usize index){#check(stack==9 && index==7);return true;}
bool watchTools(usize stack,usize index,usize flag){
    #check(stack==9 && (index==5 || index==8));
    return (index==5 && flag==10) || (index==8 && flag==11);
}
bool watchTask(usize stack,usize index,usize flag){
    #check(stack==9 && (index==3 || index==5));
    return (index==3 && flag==4) || (index==5 && flag==11);
}
bool plainAction(usize stack,usize index,usize flag){#check(stack==9 && index==3);return false;}
bool noWatchAction(usize stack,usize offset,usize count){#check(false);return false;}
bool failWatchAction(usize stack,usize offset,usize count){#check(offset==0 && count==3);return false;}
bool fullAction(usize stack,usize offset,usize count){#check(stack==9 && offset==8 && count==68);return true;}
bool taskAction(usize stack,usize offset,usize count){#check(stack==9 && offset==5 && count==3);return true;}
void noWatch(usize entry,usize lock,usize task){#check(false);}
void watchSource(usize entry,usize lock,usize task){#check(entry==3 && lock==0 && task==0);}
void watchLocked(usize entry,usize lock,usize task){#check(entry==3 && lock==4 && task==0);}
void watchProjectTask(usize entry,usize lock,usize task){#check(entry==0 && lock==0 && task==4);}
void watchPolicy(){
    #check(!prepareWatch(9,6,3,0,noBackend,noServerSlot,noWatchAction,noSelector,noArgument,noArgument,noDerivation));
    #check(!prepareWatch(9,5,72,0,noBackend,noServerSlot,noWatchAction,noSelector,noArgument,noArgument,noDerivation));
    #check(!prepareWatch(9,5,1,1,noBackend,noServerSlot,noWatchAction,noSelector,noArgument,noArgument,noDerivation));
    #check(!watchLeaf(0,noArgument));
    #check(watchLeaf(1,watchChar) && !watchLeaf(2,watchChar));
    #check(watchLeaf(3,watchChar) && watchLeaf(4,watchChar));
    #check(!watchLeaf(5,watchChar) && !watchLeaf(6,watchChar) && !watchLeaf(7,watchChar));
    #check(!watchLeaf(8,watchChar) && !watchLeaf(9,watchChar));
    #check(!watchArgs(9,0,1,1,1,noArgument,noArgument,noWatchLeaf,noBackend,noServerSlot,noServerSlot,noServerSlot,noWatchAction,noSelector,prepareWatch,noWatch,noDerivation));
    #check(!watchArgs(9,77,1,1,0,noArgument,noArgument,noWatchLeaf,noBackend,noServerSlot,noServerSlot,noServerSlot,noWatchAction,noSelector,prepareWatch,noWatch,noDerivation));
    #check(!watchArgs(9,3,0,0,1,noArgument,noArgument,noWatchLeaf,noBackend,noServerSlot,noServerSlot,noServerSlot,noWatchAction,noSelector,prepareWatch,noWatch,noDerivation));
    #check(!watchArgs(9,4,1,1,1,invalidPin,watchChar,watchLeaf,noBackend,noServerSlot,noServerSlot,noServerSlot,noWatchAction,noSelector,prepareWatch,noWatch,noDerivation));
    #check(!watchArgs(9,6,1,0,0,watchWord,watchChar,watchLeaf,asyncBackend,noServerSlot,noServerSlot,noServerSlot,noWatchAction,noSelector,prepareWatch,noWatch,noDerivation));
    #check(!watchArgs(9,4,0,0,0,noArgument,noArgument,noWatchLeaf,watchTask,noServerSlot,noServerSlot,noServerSlot,noWatchAction,noSelector,prepareWatch,noWatch,noDerivation));
    #check(!watchArgs(9,7,1,1,0,watchWord,watchChar,watchLeaf,watchTools,noServerSlot,noServerSlot,noServerSlot,noWatchAction,noSelector,prepareWatch,noWatch,noDerivation));
    #check(!watchArgs(9,10,1,1,0,watchWord,watchChar,watchLeaf,watchTools,sixthSlot,seventhSlot,noServerSlot,noWatchAction,noSelector,prepareWatch,noWatch,noDerivation));
    #check(!watchArgs(9,11,1,1,1,watchWord,watchChar,watchLeaf,watchTools,sixthSlot,seventhSlot,noServerSlot,noWatchAction,noSelector,prepareWatch,noWatch,noDerivation));
    #check(!watchArgs(9,69,0,0,0,noArgument,noArgument,noWatchLeaf,plainAction,noServerSlot,noServerSlot,noServerSlot,noWatchAction,noSelector,prepareWatch,noWatch,noDerivation));
    #check(!watchArgs(9,3,0,0,0,noArgument,noArgument,noWatchLeaf,plainAction,noServerSlot,noServerSlot,noServerSlot,failWatchAction,noSelector,prepareWatch,noWatch,noDerivation));
    #check(!watchArgs(9,8,0,1,0,watchWord,watchChar,noWatchLeaf,watchTask,noServerSlot,noServerSlot,denySlot,noWatchAction,noSelector,prepareWatch,noWatch,noDerivation));
    #check(!watchArgs(9,8,0,1,0,watchWord,watchChar,noWatchLeaf,watchTask,noServerSlot,noServerSlot,thirdSlot,taskAction,badSelector,prepareWatch,noWatch,noDerivation));
    #check(watchArgs(9,3,1,0,1,watchWord,watchChar,watchLeaf,noBackend,noServerSlot,noServerSlot,noServerSlot,noWatchAction,noSelector,prepareWatch,watchSource,noDerivation));
    #check(watchArgs(9,10,1,1,1,watchWord,watchChar,watchLeaf,watchTools,sixthSlot,seventhSlot,sixthSlot,noWatchAction,noSelector,prepareWatch,watchLocked,noDerivation));
    #check(watchArgs(9,76,1,1,0,watchWord,watchChar,watchLeaf,watchTools,sixthSlot,seventhSlot,sixthSlot,fullAction,validSelector,prepareWatch,watchLocked,noDerivation));
    #check(watchArgs(9,8,0,1,0,watchWord,watchChar,noWatchLeaf,watchTask,noServerSlot,noServerSlot,thirdSlot,taskAction,validSelector,prepareWatch,watchProjectTask,noDerivation));
}
isize probeCount(isize table){#check(table==7);return 2052;}
isize corruptCount(isize table){return 2053;}
void clearRows(isize table){#check(table==7);}
void probeAbort(isize code){#check(code==2);}
isize probeTimeout(isize ms){#check(ms==100);return 0;}
isize probeInterrupted(isize ms){#check(ms==100);return -4;}
isize probeFailure(isize ms){#check(ms==100);return -5;}
isize probeMissing(isize table,isize row){#check(table==7 && row==2051);return -2;}
isize probeReady(isize table,isize row){#check(table==7 && row==0);return 0;}
isize noProbeOpen(isize table,isize row,bool editor){#check(false);return -1;}
isize missingProbe(isize table,isize row,bool editor){#check(table==7 && row==2051 && editor);return -2;}
isize availableProbe(isize table,isize row,bool editor){#check(table==7 && row==0 && !editor);return 0;}
isize statOk(isize fd){#check(fd==0);return 0;}
isize statFailed(isize fd){#check(fd==0);return -5;}
void closeProbe(isize fd){#check(fd==0);}
isize oldProbe(isize table,isize row,isize word){#check(table==7 && row==2051 && word==35);return -2147483648;}
isize newProbe(isize word){#check(word==35);return -2147483648;}
isize changedProbe(isize word){#check(word==35);return 1;}
void probePolicy(){
    #check(watchControl(0,-1,0,3,0,noClient,noCloseTask,noClient,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,noCloseTask,noSelector)==-1);
    #check(watchControl(0,-5,0,3,0,noClient,noCloseTask,noClient,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,noCloseTask,validSelector)==0);
    #check(watchControl(0,-5,0,6,0,noClient,noCloseTask,noClient,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,noCloseTask,badSelector)==-1);
    #check(watchControl(0,-5,0,3,1,noClient,noCloseTask,noClient,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,noCloseTask,noSelector)==-1);
    #check(watchControl(0,-5,1,3,0,noClient,noCloseTask,noClient,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,noCloseTask,noSelector)==-1);
    #check(watchControl(7,-1,0,3,0,corruptCount,noCloseTask,noClient,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,probeAbort,noSelector)==-1);
    #check(watchControl(7,-5,0,3,0,probeCount,noCloseTask,noClient,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,probeAbort,noSelector)==-1);
    #check(watchControl(7,2052,-1,3,0,probeCount,noCloseTask,noClient,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,probeAbort,noSelector)==-1);
    #check(watchControl(7,2051,36,3,0,probeCount,noCloseTask,noClient,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,probeAbort,noSelector)==-1);
    #check(watchControl(7,0,-2,3,0,probeCount,noCloseTask,noClient,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,probeAbort,noSelector)==-1);
    #check(watchControl(7,-1,0,3,0,probeCount,noCloseTask,noClient,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,noCloseTask,noSelector)==2052);
    #check(watchControl(7,-2,0,3,0,probeCount,clearRows,noClient,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,noCloseTask,noSelector)==0);
    #check(watchControl(7,-3,0,3,0,probeCount,noCloseTask,probeTimeout,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,noCloseTask,noSelector)==0);
    #check(watchControl(7,-3,0,3,0,probeCount,noCloseTask,probeInterrupted,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,noCloseTask,noSelector)==0);
    #check(watchControl(7,-3,0,3,0,probeCount,noCloseTask,probeFailure,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,noCloseTask,noSelector)==-1);
    #check(watchControl(7,-4,0,3,0,probeCount,noCloseTask,noClient,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,noCloseTask,noSelector)==0);
    #check(watchControl(7,-4,0,6,0,probeCount,noCloseTask,noClient,noAttach,noProbeOpen,noClient,noCloseTask,noImage,noClient,noCloseTask,noSelector)==1);
    #check(watchControl(7,2051,-1,3,1,probeCount,noCloseTask,noClient,probeMissing,missingProbe,noClient,noCloseTask,noImage,noClient,noCloseTask,noSelector)==-2);
    #check(watchControl(7,0,-1,3,0,probeCount,noCloseTask,noClient,probeReady,availableProbe,statOk,closeProbe,noImage,noClient,noCloseTask,noSelector)==0);
    #check(watchControl(7,0,-1,3,0,probeCount,noCloseTask,noClient,probeReady,availableProbe,statFailed,closeProbe,noImage,noClient,noCloseTask,noSelector)==1);
    #check(watchControl(7,2051,35,3,0,probeCount,noCloseTask,noClient,noAttach,noProbeOpen,noClient,noCloseTask,oldProbe,newProbe,noCloseTask,noSelector)==0);
    #check(watchControl(7,2051,35,3,0,probeCount,noCloseTask,noClient,noAttach,noProbeOpen,noClient,noCloseTask,oldProbe,changedProbe,noCloseTask,noSelector)==1);
}
isize lastWatchRow(isize table){#check(table==7);return 2051;}
isize negativeRows(isize table){return -1;}
void noWatchRow(isize table,isize row,isize dir,isize fd){#check(false);}
void beginRow(isize table,isize row,isize dir,isize fd){
    #check(table==7 && row==2051 && dir==5 && fd== -2);
}
usize nestedName(usize text,usize offset){
    #check(text==8 && offset<=3);
    if(offset==1){return 47;}
    if(offset==3){return 0;}
    return 255;
}
void noWatchByte(isize table,isize row,usize offset,usize value){#check(false);}
void saveWatchByte(isize table,isize row,usize offset,usize value){
    #check(table==7 && row==2051 && value==nestedName(8,offset));
}
void commitRow(isize table,isize count){#check(table==7 && count==2052);}
void ordinalPolicy(){
    #check(policyOrdinal(-1)==0 && policyOrdinal(1000)==0);
    #check(policyOrdinal(0)==48 && policyOrdinal(9)==57);
    #check(policyOrdinal(10)==49+256*48);
    #check(policyOrdinal(99)==57+256*57);
    #check(policyOrdinal(100)==49+256*(48+256*48));
    #check(policyOrdinal(101)==49+256*(48+256*49));
    #check(policyOrdinal(999)==57+256*(57+256*57));
}
void recordPolicy(){
    ordinalPolicy();
    #check(watchRecord(0,3,0,-1,noClient,noWatchRow,noArgument,noWatchByte,noStoreTask,noCloseTask));
    #check(!watchRecord(7,5,0,-2,noClient,noWatchRow,noArgument,noWatchByte,noStoreTask,probeAbort));
    #check(!watchRecord(7,5,8,-2,negativeRows,noWatchRow,noArgument,noWatchByte,noStoreTask,probeAbort));
    #check(!watchRecord(7,5,8,-2,probeCount,noWatchRow,noArgument,noWatchByte,noStoreTask,probeAbort));
    #check(!watchRecord(7,5,8,-2,lastWatchRow,beginRow,impossibleChar,noWatchByte,noStoreTask,probeAbort));
    #check(watchRecord(7,5,8,-2,lastWatchRow,beginRow,nestedName,saveWatchByte,commitRow,noCloseTask));
}
isize noEntryOpen(isize dir,usize name){#check(false);return -1;}
isize getGrantedEntry(isize dir,usize name){#check(dir==3 && name==7);return 8;}
isize readPairEntry(isize dir,usize name){
    if(dir==3){return getGrantedEntry(dir,name);}
    #check(dir==5 && name==9);return 10;
}
isize missingEntry(isize dir,usize name){return -2;}
isize missingPin(isize dir,usize name){
    if(dir==3){return getGrantedEntry(dir,name);}
    #check(dir==5 && name==9);return -1;
}
void noEntryNote(isize dir,usize name,isize fd){#check(false);}
void noteReady(isize dir,usize name,isize fd){#check(dir==3 && name==7 && fd==8);}
void noteMissing(isize dir,usize name,isize fd){#check(dir==3 && name==7 && fd== -2);}
isize regularMode(){return 33188;}
isize folderMode(){return 16877;}
isize pipeMode(){return 4480;}
void noEntryPublish(isize kind,isize fd,isize pin){#check(false);}
void plainEntry(isize kind,isize fd,isize pin){#check(kind==1 && fd==8 && pin==5);}
void lockedEntry(isize kind,isize fd,isize pin){#check(kind==2 && fd==8 && pin==10);}
void entryPolicy(){
    #check(entryOpen(3,0,noEntryOpen,noEntryNote,noClient,noTaskStatus,noCloseTask)==-1);
    #check(entryOpen(3,7,missingEntry,noteMissing,noClient,noTaskStatus,noCloseTask)==-1);
    #check(entryOpen(3,7,getGrantedEntry,noteReady,failEntry,noTaskStatus,closeOwner)==-1);
    #check(entryOpen(3,7,getGrantedEntry,noteReady,keepEntry,folderMode,closeOwner)==-1);
    #check(entryOpen(3,7,getGrantedEntry,noteReady,keepEntry,pipeMode,closeOwner)==-1);
    #check(entryOpen(3,7,getGrantedEntry,noteReady,keepEntry,regularMode,noCloseTask)==8);
    #check(!entryChild(2,7,9,noSelector,noEntryOpen,noCloseTask,noEntryPublish));
    #check(!entryChild(1,7,0,noSelector,noEntryOpen,noCloseTask,noEntryPublish));
    #check(!entryChild(0,7,0,badSelector,noEntryOpen,noCloseTask,noEntryPublish));
    #check(!entryChild(1,7,9,validSelector,missingEntry,noCloseTask,noEntryPublish));
    #check(!entryChild(1,7,9,validSelector,missingPin,closeOwner,noEntryPublish));
    #check(entryChild(0,7,0,validSelector,getGrantedEntry,noCloseTask,plainEntry));
    #check(entryChild(1,7,9,validSelector,readPairEntry,noCloseTask,lockedEntry));
}
bool entryOption(usize stack,usize index,usize flag){
    #check(stack==9 && index==6 && (flag==12 || flag==13));return flag==12;
}
bool graphOption(usize stack,usize index,usize flag){return !entryOption(stack,index,flag);}
bool unknownOption(usize stack,usize index,usize flag){return false;}
bool stageGrant(usize stack,usize offset,usize count){
    #check(stack==9 && offset==1 && count==4);return true;
}
bool denyStage(usize stack,usize offset,usize count){return false;}
usize grantWord(usize stack,usize index){
    #check(stack==9 && (index==4 || index==5 || index==7));return index;
}
usize noPinPath(usize stack,usize index){
    if(index==7){return 0;}
    return grantWord(stack,index);
}
bool acceptPin(usize path){#check(path==7);return true;}
bool rejectPin(usize path){#check(path==7);return false;}
void noGrantPublish(usize kind,usize root,usize install,usize pins){#check(false);}
void grantEntry(usize kind,usize root,usize install,usize pins){
    #check(kind==1 && root==4 && install==5 && pins==0);
}
void grantPinned(usize kind,usize root,usize install,usize pins){
    #check(kind==2 && root==4 && install==5 && pins==7);
}
void grantGraph(usize kind,usize root,usize install,usize pins){
    #check(kind==3 && root==4 && install==5 && pins==0);
}
void grantPolicy(){
    #check(!entryGrant(0,6,0,noBackend,noWatchAction,noArgument,never,noGrantPublish));
    #check(!entryGrant(9,4,1,noBackend,noWatchAction,noArgument,never,noGrantPublish));
    #check(!entryGrant(9,8,1,noBackend,noWatchAction,noArgument,never,noGrantPublish));
    #check(!entryGrant(9,6,2,noBackend,noWatchAction,noArgument,never,noGrantPublish));
    #check(entryGrant(9,5,0,noBackend,noWatchAction,noArgument,never,noGrantPublish));
    #check(!entryGrant(9,6,0,graphOption,noWatchAction,noArgument,never,noGrantPublish));
    #check(!entryGrant(9,7,1,graphOption,noWatchAction,noArgument,never,noGrantPublish));
    #check(!entryGrant(9,6,1,unknownOption,noWatchAction,noArgument,never,noGrantPublish));
    #check(!entryGrant(9,7,0,entryOption,denyStage,noArgument,never,noGrantPublish));
    #check(!entryGrant(9,7,0,entryOption,stageGrant,missingWord,never,noGrantPublish));
    #check(!entryGrant(9,7,1,entryOption,stageGrant,noPinPath,never,noGrantPublish));
    #check(!entryGrant(9,7,0,entryOption,stageGrant,grantWord,rejectPin,noGrantPublish));
    #check(entryGrant(9,6,1,graphOption,stageGrant,grantWord,never,grantGraph));
    #check(entryGrant(9,6,0,entryOption,stageGrant,grantWord,never,grantEntry));
    #check(entryGrant(9,7,1,entryOption,stageGrant,grantWord,acceptPin,grantPinned));
}
isize noReopen(usize path){#check(false);return -1;}
isize reopenGrant(usize path){#check(path==7);return 8;}
isize failReopen(usize path){return -2;}
isize shortReopen(usize path){return 0;}
isize noStat(isize fd,slice_mut<isize> fields){#check(false);return -1;}
isize dirStat(isize fd,slice_mut<isize> fields){
    #check(fd==3 || fd==8);
    fields[0]=11;
    fields[1]= -17;
    return 0;
}
isize changedDevice(isize fd,slice_mut<isize> fields){
    isize rc=dirStat(fd,fields);
    if(fd==8){fields[0]=12;}
    return rc;
}
isize changedInode(isize fd,slice_mut<isize> fields){
    isize rc=dirStat(fd,fields);
    if(fd==8){fields[1]= -18;}
    return rc;
}
isize originalStatError(isize fd,slice_mut<isize> fields){
    if(fd==3){return -5;}return 0;
}
isize reopenedStatError(isize fd,slice_mut<isize> fields){
    if(fd==8){return -5;}return 0;
}
void grantIdentityPolicy(){
    #check(!entrySame(0,3,noReopen,noStat,noClient));
    #check(!entrySame(7,-1,noReopen,noStat,noClient));
    #check(!entrySame(7,3,failReopen,noStat,noClient));
    #check(!entrySame(7,3,shortReopen,noStat,statOk));
    #check(!entrySame(7,3,reopenGrant,originalStatError,keepEntry));
    #check(!entrySame(7,3,reopenGrant,reopenedStatError,keepEntry));
    #check(!entrySame(7,3,reopenGrant,changedDevice,keepEntry));
    #check(!entrySame(7,3,reopenGrant,changedInode,keepEntry));
    #check(!entrySame(7,3,reopenGrant,dirStat,failEntry));
    #check(entrySame(7,3,reopenGrant,dirStat,keepEntry));
}
bool noDirectory(usize slot,isize dir){#check(false);return false;}
bool matchingDirectory(usize slot,isize dir){
    #check((slot==0 && dir==3) || (slot==1 && dir==4) || (slot==2 && dir==5));
    return true;
}
bool changedRoot(usize slot,isize dir){return matchingDirectory(slot,dir) && slot!=0;}
bool changedInstall(usize slot,isize dir){return matchingDirectory(slot,dir) && slot!=1;}
bool changedPins(usize slot,isize dir){return matchingDirectory(slot,dir) && slot!=2;}
isize closeCheckedPin(isize fd){#check(fd==10);return 0;}
isize badPinClose(isize fd){#check(fd==10);return -4;}
void infoPolicy(){
    grantIdentityPolicy();
    #check(entryInfo(0,2,81,12,13,1,1,3,4,5,7,9,noDirectory,noEntryOpen,noClient,noAttach)==2);
    #check(entryInfo(1,2,81,12,13,1,1,3,4,5,7,9,noDirectory,noEntryOpen,noClient,noAttach)==12);
    #check(entryInfo(4,2,81,12,13,1,1,3,4,5,7,9,noDirectory,noEntryOpen,noClient,noAttach)==13);
    #check(entryInfo(5,2,81,12,13,1,0,3,4,5,7,9,noDirectory,noEntryOpen,noClient,noAttach)==1);
    #check(entryInfo(6,2,81,12,13,0,1,3,4,5,7,9,noDirectory,noEntryOpen,noClient,noAttach)==1);
    #check(entryInfo(7,2,80,12,13,1,1,3,4,5,7,9,noDirectory,noEntryOpen,noClient,noAttach)==-1);
    #check(entryInfo(2,2,81,12,13,1,1,3,4,5,7,9,noDirectory,noEntryOpen,noClient,noAttach)==-1);
    #check(entryInfo(3,0,80,12,13,1,1,3,4,5,7,9,noDirectory,noEntryOpen,noClient,noAttach)==-1);
    #check(entryInfo(2,3,80,12,13,0,0,3,4,5,7,9,matchingDirectory,noEntryOpen,noClient,noAttach)==0);
    #check(entryInfo(2,2,70,12,13,0,0,3,4,5,7,9,matchingDirectory,noEntryOpen,noClient,noAttach)==0);
    #check(entryInfo(3,2,80,12,13,0,0,3,4,5,7,9,changedRoot,noEntryOpen,noClient,noAttach)==-1);
    #check(entryInfo(3,2,80,12,13,0,0,3,4,5,7,9,changedInstall,noEntryOpen,noClient,noAttach)==-1);
    #check(entryInfo(3,2,70,12,13,0,0,3,4,5,7,9,changedPins,noEntryOpen,noClient,noAttach)==-1);
    #check(entryInfo(3,2,70,12,13,0,0,3,4,5,7,9,matchingDirectory,missingPin,noClient,noAttach)==-1);
    #check(entryInfo(3,2,70,12,13,0,0,3,4,5,7,9,matchingDirectory,readPairEntry,badPinClose,noAttach)==-1);
    #check(entryInfo(3,1,80,12,13,0,0,3,4,5,7,9,matchingDirectory,missingEntry,noClient,noAttach)==-1);
    #check(entryInfo(3,1,80,12,13,0,0,3,4,5,7,9,matchingDirectory,getGrantedEntry,noClient,projectBytes)==41);
    #check(entryInfo(3,2,70,12,13,0,0,3,4,5,7,9,matchingDirectory,readPairEntry,closeCheckedPin,projectBytes)==41);
}
isize checkStore(isize fd,isize offset,isize n){
    #check(fd==8 && offset==62914560 && n==4194304);
    return n;
}
isize checkDup(isize fd,isize target){
    #check(fd==8 && target>=0 && target<=2);
    return target;
}
isize badDup(isize fd,isize target){if(target==2){return -1;}return target;}
void checkExec(isize action,isize evidence){#check(action==26 && evidence==17);}
void stopEditor(isize code){#check(code==2);}
isize plainCheck(isize fd,isize offset,isize cap){#check(fd==8 && offset==0 && cap==128);return 0;}
isize outputCheck(isize fd,isize offset,isize cap){#check(fd==8 && offset==0 && cap==2000001);return 7;}
isize navigationCheck(isize fd,isize offset,isize cap){#check(fd==8 && offset==0 && cap==8388609);return 7;}
isize graphCheck(isize fd,isize offset,isize cap){#check(fd==8 && offset==0 && cap==12582913);return 7;}
isize snapshotCheck(isize fd,isize offset,isize cap){#check(fd==8 && offset==57671680 && cap==8388609);return 7;}
isize fullCheck(isize fd,isize offset,isize cap){return cap;}
isize extraCheck(isize fd,isize offset,isize cap){return 1;}
void checkLimit(isize n){#check(n==0 || n==1 || n==7);}
isize noFinish(isize action,isize kind,isize pid,isize output){#check(false);return -1;}
isize failFinish(isize action,isize kind,isize pid,isize output){#check(pid<0 && output==8);return 2;}
void editorFailures(){
    #check(editorCheck(22,62914561,0,17,0,noTaskStatus,noImage,noTaskStatus,noAttach,noTaskStatus,noStoreTask,forbiddenTask,noFinish,checkLimit,noCloseTask)==2);
    #check(editorCheck(22,0,4194305,17,0,noTaskStatus,noImage,noTaskStatus,noAttach,noTaskStatus,noStoreTask,forbiddenTask,noFinish,checkLimit,noCloseTask)==2);
    #check(editorCheck(22,0,0,17,0,inWorker,noImage,noTaskStatus,noAttach,noTaskStatus,noStoreTask,forbiddenTask,noFinish,checkLimit,checkLimit)==2);
    #check(editorCheck(22,0,2,17,0,parentChannel,extraCheck,noTaskStatus,noAttach,noTaskStatus,noStoreTask,forbiddenTask,noFinish,checkLimit,closeOwner)==2);
    #check(editorCheck(22,62914560,4194304,17,0,parentChannel,checkStore,failedFork,noAttach,noTaskStatus,noStoreTask,forbiddenTask,failFinish,checkLimit,closeOwner)==2);
    #check(editorCheck(26,62914560,4194304,17,0,parentChannel,checkStore,inWorker,badDup,inWorker,noStoreTask,stopEditor,noFinish,checkLimit,noCloseTask)==2);
    #check(editorCheck(26,62914560,4194304,17,0,parentChannel,checkStore,inWorker,checkDup,failedFork,noStoreTask,stopEditor,noFinish,checkLimit,noCloseTask)==2);
    #check(editorCheck(26,62914560,4194304,17,0,parentChannel,checkStore,inWorker,checkDup,inWorker,checkExec,stopEditor,noFinish,checkLimit,noCloseTask)==2);
}
isize checkReply(isize action,isize kind,WaitChild wait,EditorIO read,SessionValue publish){
    return editorResult(action,kind,17,8,wait,read,publish);
}
void editorResults(){
    editorFailures();
    #check(checkReply(22,0,wrongPid,noImage,checkLimit)==2);
    #check(checkReply(22,0,noStatus,plainCheck,checkLimit)==2);
    #check(checkReply(22,0,badExit,plainCheck,checkLimit)==1);
    #check(checkReply(22,0,cleanExit,plainCheck,checkLimit)==0);
    #check(checkReply(22,0,cleanExit,extraCheck,checkLimit)==2);
    #check(checkReply(23,0,cleanExit,outputCheck,checkLimit)==0);
    #check(checkReply(27,0,cleanExit,navigationCheck,checkLimit)==0);
    #check(checkReply(27,3,cleanExit,graphCheck,checkLimit)==0);
    #check(checkReply(27,2,cleanExit,fullCheck,checkLimit)==2);
    #check(checkReply(27,1,cleanExit,failMapImage,checkLimit)==2);
    #check(checkReply(46,2,cleanExit,snapshotCheck,forbiddenTask)==7);
    #check(checkReply(46,2,badExit,snapshotCheck,forbiddenTask)==1);
    #check(checkReply(46,2,cleanExit,fullCheck,forbiddenTask)==2);
}
isize editorAlarm(isize seconds){#check(seconds==20);return 0;}
isize saveExe(isize exe){#check(exe==3);return 7;}
isize mapGrant(isize fd,isize target){
    #check((fd==4 && target==3) || (fd==5 && target==4) ||
           (fd==6 && target==5) || (fd==8 && target==6));
    return target;
}
isize noPins(isize fd,isize target){#check(target!=5);return mapGrant(fd,target);}
isize sendProof(isize fd,isize length){#check(fd==8 && length==8192);return length;}
isize shortProof(isize fd,isize length){#check(fd==8 && length==1);return 0;}
void editorGrantPolicy(){
    #check(editorGrants(57,3,22,0,0,-1,-1,-1,noClient,noClient,noAttach,noTaskStatus,noAttach)==3);
    #check(editorGrants(81,3,22,0,0,-1,-1,-1,noClient,noClient,noAttach,noTaskStatus,noAttach)==-1);
    #check(editorGrants(70,3,22,0,0,4,-1,-1,editorAlarm,saveExe,noPins,noTaskStatus,noAttach)==7);
    #check(editorGrants(80,3,27,0,1,4,5,-1,editorAlarm,saveExe,noPins,noTaskStatus,noAttach)==7);
    #check(editorGrants(80,3,27,0,3,4,5,-1,editorAlarm,saveExe,noPins,noTaskStatus,noAttach)==7);
    #check(editorGrants(80,3,27,0,2,4,5,6,editorAlarm,saveExe,mapGrant,noTaskStatus,noAttach)==7);
    #check(editorGrants(80,3,27,0,2,4,5,-1,editorAlarm,saveExe,noPins,noTaskStatus,noAttach)==-1);
    #check(editorGrants(80,3,27,0,2,4,-1,6,editorAlarm,saveExe,noPins,noTaskStatus,noAttach)==-1);
    #check(editorGrants(70,3,26,0,2,4,5,6,editorAlarm,saveExe,mapGrant,noTaskStatus,noAttach)==-1);
    #check(editorGrants(70,3,26,8193,2,4,5,6,editorAlarm,saveExe,mapGrant,noTaskStatus,noAttach)==-1);
    #check(editorGrants(70,3,26,1,2,4,5,6,editorAlarm,saveExe,mapGrant,parentChannel,shortProof)==-1);
    #check(editorGrants(70,3,26,8192,2,4,5,6,editorAlarm,saveExe,mapGrant,parentChannel,sendProof)==7);
}
bool mcpOption(usize stack,usize index,usize key){
    if(index==4){#check(stack==20 && key==4);return true;}
    #check(index==3 && ((key>=14 && key<=20) || key==97));
    return stack==key;
}
usize mcpTask(usize stack,usize index){#check(stack==20 && index==5);return 11;}
usize mcpLetter(usize task,usize index){#check(task==11 && index==0);return 97;}
usize emptyMcpTask(usize task,usize index){return 0;}
isize mcpPinned(isize locked){#check(locked==1);return 9;}
isize mcpEntry(isize locked){#check(locked==0);return 9;}
isize mcpInput(isize fd,isize target){#check(fd==9 && target==0);return 0;}
bool mcpProofName(usize stack,usize offset,usize count){
    #check((stack==16 || stack==17) && offset==1 && count==3);
    return true;
}
isize mcpProofBytes(isize fd,isize capacity){#check(fd==6 && capacity==8193);return 8192;}
isize badMcpProof(isize fd,isize capacity){return capacity;}
void noMcp(usize profile,usize mode,bool bindings,usize task,isize bytes){#check(false);}
void mcpReplay(usize profile,usize mode,bool bindings,usize task,isize bytes){
    #check(profile==84 && mode==15 && !bindings && task==0 && bytes==8192);
}
void mcpAsync(usize profile,usize mode,bool bindings,usize task,isize bytes){
    #check(profile==86 && mode==15 && bindings && task==11 && bytes==0);
}
void mcpCatalog(usize profile,usize mode,bool bindings,usize task,isize bytes){
    #check(profile==145 && mode==15 && !bindings && task==0 && bytes==0);
}
void mcpStrict(usize profile,usize mode,bool bindings,usize task,isize bytes){
    #check(profile==150 && mode==15 && !bindings && task==0 && bytes==0);
}
void mcpChildPolicy(){
    #check(mcpChild(97,3,1,0,mcpOption,noArgument,noArgument,noClient,noAttach,noWatchAction,noAttach,mcpStrict));
    #check(mcpChild(97,3,0,1,mcpOption,noArgument,noArgument,mcpPinned,mcpInput,noWatchAction,noAttach,mcpStrict));
    #check(!mcpChild(97,4,0,1,mcpOption,noArgument,noArgument,noClient,noAttach,noWatchAction,noAttach,noMcp));
    #check(!mcpChild(97,5,1,0,mcpOption,noArgument,noArgument,noClient,noAttach,noWatchAction,noAttach,noMcp));
    #check(!mcpChild(0,3,0,0,noBackend,noArgument,noArgument,noClient,noAttach,noWatchAction,noAttach,noMcp));
    #check(!mcpChild(14,2,0,0,noBackend,noArgument,noArgument,noClient,noAttach,noWatchAction,noAttach,noMcp));
    #check(!mcpChild(18,3,1,1,noBackend,noArgument,noArgument,noClient,noAttach,noWatchAction,noAttach,noMcp));
    #check(!mcpChild(14,3,1,0,mcpOption,noArgument,noArgument,noClient,noAttach,noWatchAction,noAttach,noMcp));
    #check(!mcpChild(21,3,0,0,mcpOption,noArgument,noArgument,noClient,noAttach,noWatchAction,noAttach,noMcp));
    #check(!mcpChild(16,3,0,0,mcpOption,noArgument,noArgument,noClient,noAttach,noWatchAction,noAttach,noMcp));
    #check(!mcpChild(20,5,1,0,mcpOption,noArgument,noArgument,noClient,noAttach,noWatchAction,noAttach,noMcp));
    #check(!mcpChild(20,5,0,1,mcpOption,mcpTask,emptyMcpTask,noClient,noAttach,noWatchAction,noAttach,noMcp));
    #check(!mcpChild(14,3,0,0,mcpOption,noArgument,noArgument,mcpEntry,unreadableEntry,noWatchAction,noAttach,noMcp));
    #check(!mcpChild(17,4,0,1,mcpOption,noArgument,noArgument,mcpPinned,mcpInput,mcpProofName,badMcpProof,noMcp));
    #check(mcpChild(17,4,0,1,mcpOption,noArgument,noArgument,mcpPinned,mcpInput,mcpProofName,mcpProofBytes,mcpReplay));
    #check(mcpChild(20,5,0,0,mcpOption,mcpTask,mcpLetter,mcpEntry,mcpInput,noWatchAction,noAttach,mcpAsync));
    #check(mcpChild(18,3,1,0,mcpOption,noArgument,noArgument,noClient,noAttach,noWatchAction,noAttach,mcpCatalog));
}
isize prepareCommand(isize fd,isize action,isize length){#check(fd==3 && length==17);return 7;}
isize encodeCommand(isize fd,usize first,usize second,usize third){
    #check(fd==7 && first>0 && first<=18 && second<=19 && third<=18);
    return cast<isize>(10000*first+100*second+third);
}
isize noCommand(isize fd,usize first,usize second,usize third){#check(false);return -1;}
void commandPolicy(){
    #check(editorInvoke(57,0,3,22,17,prepareCommand,encodeCommand)==10000);
    #check(editorInvoke(80,0,3,27,17,prepareCommand,encodeCommand)==40000);
    #check(editorInvoke(80,3,3,46,17,prepareCommand,encodeCommand)==80700);
    #check(editorInvoke(70,2,3,25,17,prepareCommand,encodeCommand)==111318);
    #check(editorInvoke(70,0,3,26,17,prepareCommand,encodeCommand)==141800);
    #check(editorInvoke(70,0,3,44,17,prepareCommand,encodeCommand)==91500);
    #check(editorInvoke(70,0,3,49,17,prepareCommand,encodeCommand)==91900);
    #check(editorInvoke(70,1,3,49,17,prepareCommand,encodeCommand)==101900);
    #check(editorInvoke(70,2,3,49,17,prepareCommand,encodeCommand)==111900);
    #check(editorInvoke(80,0,3,49,17,noImage,noCommand)==-1);
    #check(editorInvoke(70,1,3,47,17,prepareCommand,encodeCommand)==101700);
    #check(editorInvoke(57,0,3,46,17,noImage,noCommand)==-1);
    #check(editorInvoke(70,3,3,22,17,noImage,noCommand)==-1);
    #check(editorInvoke(80,0,3,44,17,noImage,noCommand)==-1);
    #check(editorInvoke(80,2,3,22,17,failMapImage,noCommand)==-1);
}
isize editorMetadata(isize fd,slice_mut<isize> fields){
    #check(fd==8 && fields.len==2);
    fields[0]=33188;fields[1]=41;return 0;
}
isize sourceMetadata(isize fd,slice_mut<isize> fields){
    #check(fd==8 && fields.len==8);
    fields[0]=33188;
    fields[1]=41;
    return 0;
}
isize sourceFolder(isize fd,slice_mut<isize> fields){
    fields[0]=16877;fields[1]=41;return 0;
}
isize sourceTooLarge(isize fd,slice_mut<isize> fields){
    fields[0]=32768;fields[1]=4194305;return 0;
}
isize sourceNegative(isize fd,slice_mut<isize> fields){
    fields[0]=32768;fields[1]= -1;return 0;
}
isize sourceShort(isize fd,isize cap){return 40;}
isize sourceLong(isize fd,isize cap){return 42;}
void mcpReadPolicy(){
    #check(mcpSource(-1,7,noEntryOpen,noStat,noAttach,noClient)==-1);
    #check(mcpSource(3,0,noEntryOpen,noStat,noAttach,noClient)==-1);
    #check(mcpSource(3,7,missingEntry,noStat,noAttach,noClient)==-1);
    #check(mcpSource(3,7,getGrantedEntry,reopenedStatError,noAttach,keepEntry)==-1);
    #check(mcpSource(3,7,getGrantedEntry,sourceFolder,noAttach,keepEntry)==-1);
    #check(mcpSource(3,7,getGrantedEntry,sourceTooLarge,noAttach,keepEntry)==-1);
    #check(mcpSource(3,7,getGrantedEntry,sourceNegative,noAttach,keepEntry)==-1);
    #check(mcpSource(3,7,getGrantedEntry,sourceMetadata,sourceShort,keepEntry)==-1);
    #check(mcpSource(3,7,getGrantedEntry,sourceMetadata,sourceLong,keepEntry)==-1);
    #check(mcpSource(3,7,getGrantedEntry,sourceMetadata,projectBytes,failEntry)==-1);
    #check(mcpSource(3,7,getGrantedEntry,sourceMetadata,projectBytes,keepEntry)==41);
}
isize ownerExecute(isize fd,slice_mut<isize> fields){fields[0]=32832;return 0;}
isize groupExecute(isize fd,slice_mut<isize> fields){fields[0]=32776;return 0;}
isize otherExecute(isize fd,slice_mut<isize> fields){fields[0]=32769;return 0;}
usize launchPath(usize stack,usize index){
    #check(stack==11 && index>=3 && index<=5);
    return index+4;
}
isize launchDirectory(usize path){#check(path==8 || path==9);return cast<isize>(path)+1;}
isize launchFrame(isize fd,isize capacity){#check(fd==9 && capacity==400001);return 400000;}
isize emptyLaunchFrame(isize fd,isize capacity){return 0;}
isize fullLaunchFrame(isize fd,isize capacity){return capacity;}
void noLaunch(usize role,isize bytes,isize exe,isize root,isize install){#check(false);}
void plainLaunch(usize role,isize bytes,isize exe,isize root,isize install){
    #check(role==57 && bytes==0 && exe==8 && root== -1 && install== -1);
}
void projectLaunch(usize role,isize bytes,isize exe,isize root,isize install){
    #check(role==80 && bytes==0 && exe==8 && root==9 && install== -1);
}
void installedLaunch(usize role,isize bytes,isize exe,isize root,isize install){
    #check(role==70 && bytes==400000 && exe==8 && root==9 && install==10);
}
bool grantLaunch(usize stack,usize argc,usize editor){#check(stack==11 && argc==7 && editor==0);return true;}
void openPolicy(){
    #check(editorOpen(0,noReopen,noStat,noCloseTask)==-1);
    #check(editorOpen(7,failReopen,noStat,noCloseTask)==-1);
    #check(editorOpen(7,reopenGrant,reopenedStatError,closeOwner)==-1);
    #check(editorOpen(7,reopenGrant,editorMetadata,closeOwner)==-1);
    #check(editorOpen(7,reopenGrant,sourceFolder,closeOwner)==-1);
    #check(editorOpen(7,reopenGrant,ownerExecute,noCloseTask)==8);
    #check(editorOpen(7,reopenGrant,groupExecute,noCloseTask)==8);
    #check(editorOpen(7,reopenGrant,otherExecute,noCloseTask)==8);
    #check(!editorStart(11,2,1,0,noAttach,noArgument,noReopen,noReopen,noWatchAction,noCloseTask,noLaunch));
    #check(!editorStart(11,3,0,0,noAttach,noArgument,noReopen,noReopen,noWatchAction,noCloseTask,noLaunch));
    #check(!editorStart(11,4,0,1,launchFrame,noArgument,noReopen,noReopen,noWatchAction,noCloseTask,noLaunch));
    #check(!editorStart(11,3,1,1,emptyLaunchFrame,noArgument,noReopen,noReopen,noWatchAction,noCloseTask,noLaunch));
    #check(!editorStart(11,5,0,1,fullLaunchFrame,noArgument,noReopen,noReopen,noWatchAction,noCloseTask,noLaunch));
    #check(!editorStart(11,5,1,0,noAttach,launchPath,reopenGrant,failReopen,noWatchAction,closeOwner,noLaunch));
    #check(editorStart(11,3,1,0,noAttach,launchPath,reopenGrant,noReopen,noWatchAction,noCloseTask,plainLaunch));
    #check(editorStart(11,4,1,0,noAttach,launchPath,reopenGrant,launchDirectory,noWatchAction,noCloseTask,projectLaunch));
    #check(editorStart(11,7,0,1,launchFrame,launchPath,reopenGrant,launchDirectory,grantLaunch,noCloseTask,installedLaunch));
}
bool queryOption(usize stack,usize index,usize key){
    if(index==2){return key==stack/100;}
    #check(index==3);
    return key==stack%100;
}
void noQuery(usize profile,usize mode,usize kind,bool snapshot){#check(false);}
void checkQuery(usize profile,usize mode,usize kind,bool snapshot){
    #check(profile==81 && mode==15 && kind==1 && !snapshot);
}
void navQuery(usize profile,usize mode,usize kind,bool snapshot){
    #check(profile==86 && mode==15 && kind==2 && !snapshot);
}
void graphQuery(usize profile,usize mode,usize kind,bool snapshot){
    #check(profile==81 && mode==15 && kind==3 && snapshot);
}
void queryPolicy(){
    #check(editorQuery(0,3,noBackend,noClient,noSelector,noQuery)==-1);
    #check(editorQuery(1412,1,noBackend,noClient,noSelector,noQuery)==-1);
    #check(editorQuery(1712,4,queryOption,noClient,noSelector,noQuery)==0);
    #check(editorQuery(2313,4,queryOption,noClient,noSelector,noQuery)==-1);
    #check(editorQuery(1400,3,queryOption,noClient,noSelector,noQuery)==-1);
    #check(editorQuery(2313,3,queryOption,noClient,badSelector,noQuery)==-1);
    #check(editorQuery(1412,3,queryOption,mcpEntry,noSelector,checkQuery)==1);
    #check(editorQuery(2221,3,queryOption,mcpPinned,noSelector,navQuery)==1);
    #check(editorQuery(2313,3,queryOption,noClient,validSelector,graphQuery)==1);
}
bool proofFlag(usize stack,usize index,usize key){#check(index==2);return stack==key;}
bool proofName(usize stack,usize offset,usize count){#check(offset==0 && count==3);return true;}
void noProofMode(usize profile,usize mode,isize bytes){#check(false);}
void streamReplay(usize profile,usize mode,isize bytes){#check(profile==61 && mode==10 && bytes==0);}
void editorReplay(usize profile,usize mode,isize bytes){#check(profile==84 && mode==15 && bytes==8192);}
void projectReplay(usize profile,usize mode,isize bytes){#check(profile==63 && mode==15 && bytes== -1);}
void lockedReplay(usize profile,usize mode,isize bytes){#check(profile==65 && mode==15 && bytes==8192);}
void proofGoals(usize profile,usize mode,isize bytes){#check(profile==88 && mode==15 && bytes==0);}
void proofPolicy(){
    #check(proofOptions(0,3,0,noBackend,noAttach,noWatchAction,noProofMode)==-1);
    #check(proofOptions(30,3,1,proofFlag,noAttach,noWatchAction,noProofMode)==0);
    #check(proofOptions(16,3,0,proofFlag,noAttach,noWatchAction,noProofMode)==0);
    #check(proofOptions(17,4,1,proofFlag,noAttach,noWatchAction,noProofMode)==-1);
    #check(proofOptions(27,2,0,proofFlag,noAttach,noWatchAction,noProofMode)==-1);
    #check(proofOptions(24,3,0,proofFlag,noAttach,failWatchAction,noProofMode)==-1);
    #check(proofOptions(25,3,0,proofFlag,noAttach,proofName,streamReplay)==1);
    #check(proofOptions(17,3,1,proofFlag,mcpProofBytes,proofName,editorReplay)==1);
    #check(proofOptions(27,3,0,proofFlag,unreadableEntry,proofName,projectReplay)==1);
    #check(proofOptions(29,3,0,proofFlag,mcpProofBytes,proofName,lockedReplay)==1);
    #check(proofOptions(30,3,0,proofFlag,noAttach,proofName,proofGoals)==1);
}
void routingPolicy(){
    #check(editorRoute(57,20,0,-1)==20);
    #check(editorRoute(70,21,67108863,255)==21);
    #check(editorRoute(80,20,67108864,0)==-1);
    #check(editorRoute(80,21,-1,0)==-1);
    #check(editorRoute(70,21,0,256)==-1);
    #check(editorRoute(70,21,0,-1)==-1);
    #check(editorRoute(80,46,0,0)==22);
    #check(editorRoute(70,46,0,0)==-1);
    #check(editorRoute(57,23,0,0)==-1);
    #check(editorRoute(70,48,0,0)==48);
    #check(editorRoute(70,23,0,0)==23);
    #check(editorRoute(70,39,0,0)==-1);
    #check(editorRoute(70,44,0,0)==22);
    #check(editorRoute(70,49,0,0)==22);
    #check(editorRoute(80,49,0,0)==-1);
    #check(editorRoute(150,28,0,0)==28);
    #check(editorRoute(150,39,0,0)==39);
    #check(editorRoute(80,44,0,0)==-1);
    #check(editorRoute(57,27,0,0)==22);
    #check(editorRoute(86,39,0,0)==39);
    #check(editorRoute(81,28,0,0)==28);
    #check(editorRoute(145,39,0,0)==39);
    #check(editorRoute(146,28,0,0)==28);
    #check(editorRoute(85,39,0,0)==0);
    #check(editorRoute(61,21,-2,0)==0);
    #check(editorRoute(84,21,0,-1)==0);
    #check(editorRoute(56,10,0,0)==0);
    #check(editorRoute(56,43,1,2)==43);
    #check(editorRoute(56,47,1,2)==43);
    #check(editorRoute(90,46,1,2)==43);
    #check(editorRoute(91,47,1,2)==43);
    #check(editorRoute(91,42,1,2)==0);
    #check(editorRoute(90,48,1,2)==0);
    #check(editorRoute(89,47,1,2)==0);
    #check(editorRoute(92,46,1,2)==0);
    #check(editorRoute(70,47,1,2)==22);
    #check(editorRoute(80,47,1,2)==-1);
    #check(editorRoute(91,22,0,0)==0);
}
bool startupKey(usize stack,usize index,usize flag){
    #check(index>=2 && index<=3 && (flag<58 || (flag>=87 && flag<=94)));
    if(index==2){return flag==stack/100;}
    return flag==stack%100;
}
bool poolKey(usize stack,usize index,usize flag){
    #check(index>=2 && index<=4 && flag<=96);
    if(index==2){return (flag==95 && stack<200) || (flag==96 && stack>=400);}
    if(index==3 && stack>=100){return flag==31;}
    #check((index==3 && stack<100) || (index==4 && stack>=100));
    return flag==stack%100;
}
void prefixPolicy(){
    #check(poolPrefix(0,3,noBackend)==-1);
    #check(poolPrefix(1,0,noBackend)==-1);
    #check(poolPrefix(1,1,noBackend)==0);
    #check(poolPrefix(1,2,poolKey)==-1);
    #check(poolPrefix(300,3,poolKey)==0);
    #check(poolPrefix(45,4,poolKey)==-1);
    #check(poolPrefix(46,4,poolKey)==1);
    #check(poolPrefix(51,4,poolKey)==1);
    #check(poolPrefix(52,4,poolKey)==-1);
    #check(poolPrefix(86,4,poolKey)==-1);
    #check(poolPrefix(87,4,poolKey)==1);
    #check(poolPrefix(90,4,poolKey)==1);
    #check(poolPrefix(91,4,poolKey)==-1);
    #check(poolPrefix(146,4,poolKey)==-1);
    #check(poolPrefix(146,5,poolKey)==1);
    #check(poolPrefix(190,5,poolKey)==1);
    #check(poolPrefix(186,5,poolKey)==-1);
    #check(poolPrefix(446,4,poolKey)==-1);
    #check(poolPrefix(446,5,poolKey)==2);
    #check(poolPrefix(490,5,poolKey)==2);
    #check(poolPrefix(491,5,poolKey)==-1);
    #check(startupPrefix(0,3,noBackend)==-1);
    #check(startupPrefix(1,2,noBackend)==0);
    #check(startupPrefix(3033,3,startupKey)==0);
    #check(startupPrefix(3139,3,startupKey)==-1);
    #check(startupPrefix(3140,3,startupKey)==1);
    #check(startupPrefix(3157,3,startupKey)==1);
    #check(startupPrefix(3158,3,startupKey)==-1);
    #check(startupPrefix(3186,3,startupKey)==-1);
    #check(startupPrefix(3187,3,startupKey)==1);
    #check(startupPrefix(3190,3,startupKey)==1);
    #check(startupPrefix(3191,3,startupKey)==-1);
    #check(startupPrefix(3233,3,startupKey)==2);
    #check(startupPrefix(3236,3,startupKey)==3);
    #check(startupPrefix(3237,3,startupKey)==-1);
    #check(startupPrefix(3291,3,startupKey)==3);
    #check(startupPrefix(3292,3,startupKey)==3);
    #check(startupPrefix(3293,3,startupKey)==3);
    #check(startupPrefix(3294,3,startupKey)==3);
    #check(startupPrefix(3295,3,startupKey)==-1);
}
bool derivedKey(usize stack,usize index,usize flag){
    #check(stack==9 && (index==2 || index==7));
    return (index==2 && flag==62) || (index==7 && flag==64);
}
bool rootedKey(usize stack,usize index,usize flag){
    #check(stack==9 && index==2);return flag==63;
}
usize pairName(usize stack,usize index){
    #check(stack==9 && (index==4 || index==7));
    if(index==7){return 3;}return index;
}
bool derivedRoot(usize stack,usize index,usize flag){
    #check(stack==9 && (index==2 || index==7));
    return (index==2 && flag==63) || (index==7 && flag==64);
}
usize proofPairName(usize stack,usize index){
    #check(stack==9 && (index==4 || index==8 || index==9));
    if(index==4){return 4;}return 3;
}
void noPair(usize mode,usize role,usize edit,usize stack,usize derive){#check(false);}
void pairRoot(usize mode,usize role,usize edit,usize stack,usize derive){
    #check(mode==15 && role==4 && edit==4 && stack==9 && derive==0);
}
void pairProof(usize mode,usize role,usize edit,usize stack,usize derive){
    #check(mode==15 && role==4 && edit==4 && stack==9 && derive==5);
}
void pairPolicy(){
    #check(startPair(0,3,noBackend,noArgument,noArgument,noWatchLeaf,noServerSlot,noServerSlot,noServerSlot,noWatch,noPair)==-1);
    #check(startPair(9,77,noBackend,noArgument,noArgument,noWatchLeaf,noServerSlot,noServerSlot,noServerSlot,noWatch,noPair)==-1);
    #check(startPair(9,6,rootedKey,noArgument,noArgument,noWatchLeaf,noServerSlot,noServerSlot,noServerSlot,noWatch,noPair)==-1);
    #check(startPair(9,7,rootedKey,pairName,watchChar,watchLeaf,noServerSlot,denySlot,sixthSlot,noWatch,noPair)==-1);
    #check(startPair(9,7,rootedKey,pairName,watchChar,watchLeaf,noServerSlot,fifthSlot,denySlot,noWatch,noPair)==-1);
    #check(startPair(9,7,rootedKey,pairName,watchChar,watchLeaf,noServerSlot,fifthSlot,sixthSlot,watchSource,pairRoot)==91);
    #check(startPair(9,8,derivedKey,proofPairName,watchChar,noWatchLeaf,noServerSlot,fifthSlot,sixthSlot,noWatch,pairProof)==91);
    #check(startPair(9,9,derivedRoot,proofPairName,watchChar,watchLeaf,noServerSlot,fifthSlot,sixthSlot,watchSource,pairProof)==91);
}
bool rawKey(usize text,usize key){#check(key<86);return text==key+1;}
void noMode(usize reader,usize service,usize compiler,usize printing){#check(false);}
void hostMode(usize reader,usize service,usize compiler,usize printing){
    #check(reader==8 && service==0 && compiler==1 && printing==0);
}
void fixtureMode(usize reader,usize service,usize compiler,usize printing){
    #check(reader==8 && service==50 && compiler==0 && printing==0);
}
void versionMode(usize reader,usize service,usize compiler,usize printing){
    #check(reader==8 && service==148 && compiler==0 && printing==0);
}
void bundleMode(usize reader,usize service,usize compiler,usize printing){
    #check(reader==8 && service==155 && compiler==0 && printing==0);
}
void threadMode(usize reader,usize service,usize compiler,usize printing){
    #check(reader==8 && service==156 && compiler==0 && printing==0);
}
void threadResult(usize reader,usize service,usize compiler,usize printing){
    #check(reader==8 && service==157 && compiler==0 && printing==1);
}
void optionPolicy(){
    #check(singleOption(0,noServerSlot,noMode)==-1);
    #check(singleOption(87,rawKey,noMode)==-1);
    #check(singleOption(74,rawKey,threadResult)==0);
    #check(singleOption(73,rawKey,threadMode)==0);
    #check(singleOption(72,rawKey,bundleMode)==0);
    #check(singleOption(70,rawKey,noMode)==3);
    #check(singleOption(71,rawKey,noMode)==4);
    #check(singleOption(10,rawKey,hostMode)==0);
    #check(singleOption(60,rawKey,fixtureMode)==1);
    #check(singleOption(67,rawKey,versionMode)==2);
}
bool multiKey(usize stack,usize index,usize flag){
    #check(index==2 || (stack==37 && index==3 && flag==4));
    return (index==2 && flag==stack) || index==3;
}
bool noWatchRequest(usize stack,usize argc,usize file,usize pinned,usize manual){
    #check(false);return false;
}
bool lockedWatch(usize stack,usize argc,usize file,usize pinned,usize manual){
    #check(stack==53 && argc==76 && file==1 && pinned==1 && manual==0);return true;
}
bool taskSuffix(usize stack,usize offset,usize argc){
    #check(stack==37 && offset==1 && argc==5);return true;
}
bool rejectSuffix(usize stack,usize offset,usize argc){return false;}
void evalMode(usize reader,usize service,usize compiler,usize printing){
    #check(reader==15 && service==53 && compiler==0 && printing==0);
}
bool inventoryWords(usize stack,usize argc){#check(stack==78 && argc==67);return true;}
void inventoryMode(usize reader,usize service,usize compiler,usize printing){
    #check(reader==15 && service==97 && compiler==0 && printing==0);
}
void multiPolicy(){
    #check(multiOption(0,3,noBackend,noWatchRequest,noServerSlot,noWatchAction,noMode)==-1);
    #check(multiOption(9,2,noBackend,noWatchRequest,noServerSlot,noWatchAction,noMode)==-1);
    #check(multiOption(9,77,noBackend,noWatchRequest,noServerSlot,noWatchAction,noMode)==-1);
    #check(multiOption(9,67,multiKey,noWatchRequest,noServerSlot,noWatchAction,noMode)==0);
    #check(multiOption(53,76,multiKey,lockedWatch,noServerSlot,noWatchAction,noMode)==3);
    #check(multiOption(37,6,multiKey,noWatchRequest,noServerSlot,taskSuffix,evalMode)==1);
    #check(multiOption(37,6,multiKey,noWatchRequest,noServerSlot,rejectSuffix,noMode)==-1);
    #check(multiOption(78,67,multiKey,noWatchRequest,inventoryWords,noWatchAction,inventoryMode)==1);
    #check(multiOption(78,67,multiKey,noWatchRequest,denySlot,noWatchAction,noMode)==-1);
    #check(multiOption(78,68,multiKey,noWatchRequest,noServerSlot,noWatchAction,noMode)==-1);
}
bool denyLaunchCall(usize stack,usize argc,bool first,bool second){#check(false);return false;}
bool launchLibrary(usize stack,usize argc,bool editor,bool library){
    #check(stack==82 && argc==4 && editor && library);return true;
}
bool rejectChild(usize stack,usize argc,bool file,bool locked){
    #check(stack==85 && !file && locked);return false;
}
isize noFrontProof(usize stack,usize argc,usize editor){#check(false);return -1;}
isize noEditorQuery(usize stack,usize argc){#check(false);return -1;}
isize rejectedFrontProof(usize stack,usize argc,usize editor){#check(editor==1);return -1;}
isize skipFrontProof(usize stack,usize argc,usize editor){#check(editor==1);return 0;}
isize frontQuery(usize stack,usize argc){#check(stack==14 && argc==3);return 1;}
bool followLocked(usize stack,usize argc,bool automatic,bool file){
    #check(stack==51 && automatic && !file);return true;
}
bool clientWords(usize stack,usize argc){#check(stack==86 && argc==4);return true;}
void clientRole(usize role,usize name){#check(role==2 && name==0);}
bool pinRooted(usize stack,usize argc,usize file,usize locked,usize manual){
    #check(file==1 && manual==1 && argc==3+locked);
    return (stack==90 && locked==1) || (stack==87 && locked==0);
}
bool launchRooted(usize stack,usize argc,bool automatic,bool file){
    #check(!file && argc==3);
    return (stack==90+16 && automatic) || (stack==87+8 && !automatic);
}
void servicePolicy(){
    #check(editorService(0,3,noBackend,denyLaunchCall,denyLaunchCall,noFrontProof,noEditorQuery)==-1);
    #check(editorService(9,68,noBackend,denyLaunchCall,denyLaunchCall,noFrontProof,noEditorQuery)==-1);
    #check(editorService(82,4,multiKey,launchLibrary,denyLaunchCall,noFrontProof,noEditorQuery)==2);
    #check(editorService(85,4,multiKey,denyLaunchCall,rejectChild,noFrontProof,noEditorQuery)==-1);
    #check(editorService(17,3,multiKey,denyLaunchCall,denyLaunchCall,rejectedFrontProof,noEditorQuery)==-1);
    #check(editorService(14,3,multiKey,denyLaunchCall,denyLaunchCall,skipFrontProof,frontQuery)==1);
    #check(liveService(9,2,noBackend,denyLaunchCall,noServerSlot,noServerSlot,badLink,noWatchRequest,noDerivation,noArgument,noArgument)==-1);
    #check(liveService(86,3,multiKey,denyLaunchCall,noServerSlot,noServerSlot,badLink,noWatchRequest,noDerivation,noArgument,noArgument)==-1);
    #check(liveService(86,4,multiKey,denyLaunchCall,denySlot,noServerSlot,badLink,noWatchRequest,noDerivation,noArgument,noArgument)==-1);
    #check(liveService(86,4,multiKey,denyLaunchCall,clientWords,noServerSlot,clientRole,noWatchRequest,noDerivation,noArgument,noArgument)==2);
    #check(liveService(40,3,multiKey,denyLaunchCall,noServerSlot,noServerSlot,badLink,noWatchRequest,noDerivation,noArgument,noArgument)==1);
    #check(liveService(40,6,multiKey,denyLaunchCall,noServerSlot,denySlot,badLink,noWatchRequest,noDerivation,noArgument,noArgument)==-1);
    #check(liveService(51,3,multiKey,followLocked,noServerSlot,noServerSlot,badLink,noWatchRequest,noDerivation,noArgument,noArgument)==4);
    #check(liveService(24,3,multiKey,denyLaunchCall,noServerSlot,noServerSlot,badLink,noWatchRequest,noDerivation,noArgument,noArgument)==0);
    #check(liveService(90,4,multiKey,denyLaunchCall,noServerSlot,noServerSlot,badLink,noWatchRequest,noDerivation,noArgument,noArgument)==-1);
    #check(liveService(90,5,multiKey,launchRooted,noServerSlot,noServerSlot,badLink,pinRooted,noDerivation,noArgument,noArgument)==4);
    #check(liveService(87,4,multiKey,launchRooted,noServerSlot,noServerSlot,badLink,pinRooted,noDerivation,noArgument,noArgument)==3);
}
isize narrowFrame(isize offset,isize space){
    #check(offset>=0 && space==4194305-offset);
    if(offset==0){return 1;}
    if(offset==1){return space-1;}
    #check(offset==4194304);return 0;
}
isize wideFrame(isize offset,isize space){
    #check(offset>=0 && space==8388609-offset);
    if(offset==0){return space-1;}
    #check(offset==8388608);return 0;
}
isize bundleFrame(isize offset,isize space){
    #check(offset>=0 && space==12582913-offset);
    if(offset==0){return 1;}
    if(offset==1){return space-1;}
    #check(offset==12582912);return 0;
}
isize fullFrame(isize offset,isize space){return space;}
isize overFrame(isize offset,isize space){return space+1;}
isize interruptedInput(isize offset,isize space){
    if(offset==0){return 123;}
    #check(offset==123);return -4;
}
void sourcePolicy(){
    #check(sourceInput(0,narrowFrame)==4194304);
    #check(sourceInput(126,narrowFrame)==4194304);
    #check(sourceInput(129,narrowFrame)==4194304);
    #check(sourceInput(66,wideFrame)==8388608);
    #check(sourceInput(155,bundleFrame)==12582912);
    #check(sourceInput(155,fullFrame)==-1);
    #check(sourceInput(155,interruptedInput)==-1);
    #check(sourceInput(89,wideFrame)==8388608);
    #check(sourceInput(100,wideFrame)==8388608);
    #check(sourceInput(127,wideFrame)==8388608);
    #check(sourceInput(128,wideFrame)==8388608);
    #check(sourceInput(0,fullFrame)==-1);
    #check(sourceInput(66,overFrame)==-1);
    #check(sourceInput(89,interruptedInput)==-1);
}
usize taskQueryByte(usize buffer,usize index){
    if(buffer==1){#check(index==32767);return 255;}
    if(buffer==2){
        #check(index<=2);
        if(index==2){return 0;}
        return 120+index;
    }
    // A shorter argument must stop the scan before this third byte.
    #check(buffer==3 && index>=2 && index<=3);
    return 118+index;
}
void taskQueryPolicy(){
    #check(taskInput(-9,-9,3,0,0,0,0,0,0,noArgument)==3);
    #check(taskInput(-9,1,1,1,0,0,0,0,0,noArgument)==2);
    #check(taskInput(-9,-9,5,1,0,0,0,0,0,noArgument)==6);
    #check(taskInput(-9,-9,8,1,0,0,0,0,0,noArgument)==9);
    #check(taskInput(-2,-2,0,0,-3,0,0,0,0,noArgument)==-3);
    #check(taskInput(-2,-1,0,0,0,1,0,0,0,noArgument)==0);
    #check(taskInput(-2,32768,0,0,0,1,0,0,0,noArgument)==0);
    #check(taskInput(-2,32767,0,0,0,1,0,0,0,taskQueryByte)==255);
    #check(taskInput(0,0,0,0,0,0,0,0,0,noArgument)==0);
    #check(taskInput(0,0,0,0,0,0,2,0,0,noArgument)==1);
    #check(taskInput(-3,4,0,0,0,0,2,3,4,noArgument)==0);
    #check(taskInput(2,5,0,0,0,0,2,3,4,noArgument)==0);
    #check(taskInput(2,3,0,0,0,0,2,3,5,taskQueryByte)==0);
    #check(taskInput(2,5,0,0,0,0,2,3,5,taskQueryByte)==0);
    #check(taskInput(2,4,0,0,0,0,2,3,4,taskQueryByte)==1);
}
isize nextObject(){return 10;}
isize noGeneration(){return -24;}
isize lowImage(){return 0;}
void noGenerationState(isize image,isize object,isize trial,isize pending){#check(false);}
void reservedImage(isize image,isize object,isize trial,isize pending){
    #check(image==7 && object==8 && trial==9 && pending==10);
}
void keepGeneration(isize image,isize object,isize trial,isize pending){
    #check(image==7 && object==8 && trial==-1 && pending==-1);
}
void publishGeneration(isize image,isize object,isize trial,isize pending){
    #check(image==9 && object==10 && trial==-1 && pending==-1);
}
isize releaseOld(isize fd){#check(fd==7 || fd==8);return -4;}
isize releaseNew(isize fd){#check(fd==9 || fd==10);return 0;}
void generationPolicy(){
    #check(nativeImage(31,0,7,8,-1,-1,noGeneration,denyPacketFile,noGenerationState,forbiddenInput)==0);
    #check(nativeImage(31,0,7,8,-1,-1,lowImage,denyPacketFile,noGenerationState,closeZero)==0);
    #check(nativeImage(31,0,7,8,-1,-1,fixedPacketFile,noGeneration,noGenerationState,snapshotRelease)==0);
    #check(nativeImage(31,0,7,8,-1,-1,fixedPacketFile,fixedPacketFile,noGenerationState,snapshotRelease)==0);
    #check(nativeImage(31,0,7,8,-1,-1,fixedPacketFile,nextObject,reservedImage,forbiddenInput)==1);
    #check(nativeImage(31,0,7,8,9,10,denyPacketFile,denyPacketFile,noGenerationState,forbiddenInput)==0);
    #check(nativeImage(33,1,7,8,-1,-1,denyPacketFile,denyPacketFile,noGenerationState,forbiddenInput)==0);
    #check(nativeImage(33,1,7,8,9,7,denyPacketFile,denyPacketFile,noGenerationState,forbiddenInput)==0);
    #check(nativeImage(33,1,-1,-1,9,10,denyPacketFile,denyPacketFile,publishGeneration,forbiddenInput)==1);
    #check(nativeImage(33,1,7,8,9,10,denyPacketFile,denyPacketFile,publishGeneration,releaseOld)==1);
    #check(nativeImage(33,0,7,8,9,10,denyPacketFile,denyPacketFile,keepGeneration,releaseNew)==1);
    #check(nativeImage(33,2,7,8,9,10,denyPacketFile,denyPacketFile,keepGeneration,releaseNew)==1);
}
isize lastLockBlock(isize fd,usize buffer,usize offset,usize room){
    #check(fd==5 && buffer==23 && offset==0 && room==4096);
    return 4096;
}
isize oversizedBlock(isize fd,usize buffer,usize offset,usize room){return 4097;}
usize lockOctet(usize buffer,usize offset){
    #check(buffer==23 && (offset==0 || offset==4095));
    if(offset==4095){return 255;}
    return 42;
}
void forbidWindow(usize pos,usize size){#check(false);}
void firstWindow(usize pos,usize size){#check(pos==1 && size==4096);}
void lastWindow(usize pos,usize size){#check(pos==4096 && size==4096);}
isize nearCeiling(isize fd,usize buffer,usize offset,usize room){
    #check(fd==6 && buffer==34 && offset+room==4194305);
    if(offset==4194301){return 2;}
    if(offset==4194303){return 1;}
    #check(offset==4194304);
    return 0;
}
void completeWindow(usize mark,usize size){#check(mark==4194300 && size==4194304);}
void projectWindowPolicy(){
    #check(pinByte(5,23,4096,4095,denyFetch,noArgument,forbidWindow)==-301);
    #check(pinByte(5,23,0,4097,denyFetch,noArgument,forbidWindow)==-301);
    #check(pinByte(5,23,4096,4096,oversizedBlock,noArgument,forbidWindow)==-301);
    #check(pinByte(5,23,4096,4096,emptyFetch,noArgument,forbidWindow)==-1);
    #check(pinByte(5,23,4096,4096,lastLockBlock,lockOctet,firstWindow)==42);
    #check(pinByte(5,23,4095,4096,denyFetch,lockOctet,lastWindow)==255);
    #check(appendFile(6,34,4194304,denyFetch,forbidWindow)==-301);
    #check(appendFile(6,34,4194303,fullFetch,forbidWindow)==-301);
    #check(appendFile(6,34,4194300,nearCeiling,completeWindow)==4194301);
}
isize grantFive(isize fd){#check(fd==5);return 0;}
isize grantNine(isize fd){#check(fd==9);return 0;}
isize badGrant(isize fd){#check(fd==5);return -9;}
isize projectMetadata(isize index){
    if(index==6){return 33188;}
    if(index==3){return 4294967295;}
    #check(index==29);return 27;
}
isize projectLetter(isize index){#check(index>=0 && index<4095);return 97;}
void projectTerminated(usize index,usize value){
    if(index==4095){#check(value==0);}
    else{#check(index<4095 && value==97);}
}
void noProjectByte(usize index,usize value){#check(false);}
void oneProjectByte(usize index,usize value){#check((index==0 && value==97) || (index==1 && value==0));}
isize forbiddenProject(usize dir,bool editor){#check(false);return -1;}
isize editorOpenTest(usize dir,bool editor){#check(dir==3 && editor);return -2;}
isize regularOpenTest(usize dir,bool editor){#check(dir==4 && !editor);return 12;}
void rejectProjectWatch(usize dir,isize watchedOpen){#check(false);}
void missingProjectWatch(usize dir,isize watchedOpen){#check(dir==3 && watchedOpen==-2);}
void foundProjectWatch(usize dir,isize watchedOpen){#check(dir==4 && watchedOpen==12);}
void projectAccessPolicy(){
    #check(projectAccess(91,1,5,9,grantNine,projectMetadata,forbiddenInput,noProjectByte,forbiddenProject,rejectProjectWatch,forbiddenInput)==32768);
    #check(projectAccess(90,1,5,9,grantFive,projectMetadata,forbiddenInput,noProjectByte,forbiddenProject,rejectProjectWatch,forbiddenInput)==32768);
    #check(projectAccess(91,1,5,5,badGrant,forbiddenInput,forbiddenInput,noProjectByte,forbiddenProject,rejectProjectWatch,forbiddenInput)==-301);
    #check(projectAccess(0,2,3,5,forbiddenInput,projectMetadata,forbiddenInput,noProjectByte,forbiddenProject,rejectProjectWatch,forbiddenInput)==4294967295);
    #check(projectAccess(0,2,4,5,forbiddenInput,forbiddenInput,forbiddenInput,noProjectByte,forbiddenProject,rejectProjectWatch,forbiddenInput)==-301);
    #check(projectAccess(131,2,29,5,forbiddenInput,projectMetadata,forbiddenInput,noProjectByte,forbiddenProject,rejectProjectWatch,forbiddenInput)==27);
    #check(projectAccess(131,2,30,5,forbiddenInput,forbiddenInput,forbiddenInput,noProjectByte,forbiddenProject,rejectProjectWatch,forbiddenInput)==-301);
    #check(projectAccess(0,3,4096,5,forbiddenInput,forbiddenInput,forbiddenInput,noProjectByte,forbiddenProject,rejectProjectWatch,forbiddenInput)==-301);
    #check(projectAccess(0,4,4095,5,forbiddenInput,forbiddenInput,projectLetter,projectTerminated,regularOpenTest,foundProjectWatch,forbiddenInput)==12);
    #check(projectAccess(0,5,5,9,forbiddenInput,forbiddenInput,forbiddenInput,noProjectByte,forbiddenProject,rejectProjectWatch,badGrant)==-9);
    usize[7] editor=[81,82,83,84,86,145,146];
    usize i=0;
    while(i<7){
        #check(projectAccess(editor[i],3,1,5,forbiddenInput,forbiddenInput,projectLetter,oneProjectByte,editorOpenTest,missingProjectWatch,forbiddenInput)==-2);
        i=i+1;
    }
    usize[5] ordinary=[80,85,87,144,147];
    i=0;
    while(i<5){
        #check(projectAccess(ordinary[i],4,1,5,forbiddenInput,forbiddenInput,projectLetter,oneProjectByte,regularOpenTest,foundProjectWatch,forbiddenInput)==12);
        i=i+1;
    }
}
isize toolDup(isize fd,isize target){
    #check((fd==7 && target==0) || (fd==8 && target==1));
    return target;
}
isize mergeDup(isize fd,isize target){
    if(target==3){#check(fd==9);return 3;}
    return toolDup(fd,target);
}
isize badMergeDup(isize fd,isize target){
    if(target==3){#check(fd==9);return -9;}
    return toolDup(fd,target);
}
isize noToolDup(isize fd,isize target){#check(false);return -1;}
isize toolRun(isize exe,usize argv){#check(exe==4 && argv==17);return -8;}
isize forbidTool(isize exe,usize argv){#check(false);return -8;}
isize routedRevision(isize action,isize decision){
    #check((action==31 || action==33) && decision==17);return 1;
}
isize routedStep(isize action,isize src,isize dst){
    #check(action>=48 && action<=55 && src==17 && dst== -3);return -12;
}
bool routedInvoke(isize image,usize request,usize reply){
    #check(image==9 && request==7328 && reply==4096);return true;
}
isize routeNative(isize tool,isize action,usize mailbox){
    return nativeControl(tool,9,action,17,-3,mailbox,routedRevision,routedStep,routedInvoke);
}
void nativeControlPolicy(){
    #check(routeNative(2,30,4096)==0 && routeNative(3,30,4096)==1);
    #check(routeNative(-1,31,4096)==0 && routeNative(2,48,4096)==0);
    #check(routeNative(3,31,4096)==1 && routeNative(3,33,4096)==1);
    #check(routeNative(3,32,4096)==0 && routeNative(3,47,4096)==0 && routeNative(3,56,4096)==0);
    #check(routeNative(3,48,4096)== -12 && routeNative(3,55,4096)== -12);
    #check(routeNative(3,34,4096)==1 && routeNative(3,34,0)==0);
    #check(routeNative(3,34,18446744073709551615)==0 && routeNative(2,34,4096)==0);
    #check(nativeControl(3,2,34,0,0,4096,routedRevision,routedStep,routedInvoke)==0);
}
void nativeLaunchPolicy(){
    nativeControlPolicy();
    #check(nativeLaunch(4,17,7,8,0,-1,failedFork,noToolDup,noTaskStatus,forbidTool,forbiddenTask,neverWait)==0);
    #check(nativeLaunch(4,17,7,8,0,-1,taskPid,noToolDup,noTaskStatus,forbidTool,forbiddenTask,cleanExit)==1);
    #check(nativeLaunch(4,17,7,8,0,-1,taskPid,noToolDup,noTaskStatus,forbidTool,forbiddenTask,noStatus)==0);
    #check(nativeLaunch(4,17,7,8,0,-1,taskPid,noToolDup,noTaskStatus,forbidTool,forbiddenTask,wrongPid)==0);
    #check(nativeLaunch(4,17,7,8,0,-1,taskPid,noToolDup,noTaskStatus,forbidTool,forbiddenTask,badExit)==0);
    #check(nativeLaunch(4,0,7,8,0,-1,noTaskStatus,noToolDup,noTaskStatus,forbidTool,forbiddenTask,neverWait)==0);
    #check(nativeLaunch(4,17,7,7,0,-1,noTaskStatus,noToolDup,noTaskStatus,forbidTool,forbiddenTask,neverWait)==0);
    #check(nativeLaunch(4,17,7,8,1,3,noTaskStatus,noToolDup,noTaskStatus,forbidTool,forbiddenTask,neverWait)==0);
    #check(nativeLaunch(3,17,7,8,1,9,noTaskStatus,noToolDup,noTaskStatus,forbidTool,forbiddenTask,neverWait)==0);
    #check(nativeLaunch(4,17,7,8,0,9,inWorker,toolDup,inWorker,toolRun,taskAbort,neverWait)==0);
    #check(nativeLaunch(4,17,7,8,1,9,inWorker,mergeDup,inWorker,toolRun,taskAbort,neverWait)==0);
    #check(nativeLaunch(4,17,7,8,1,9,inWorker,badMergeDup,inWorker,forbidTool,taskAbort,neverWait)==0);
    #check(nativeLaunch(4,17,7,8,1,9,inWorker,toolDup,failedFork,forbidTool,taskAbort,neverWait)==0);
}
usize toolArg(usize stack,usize index){#check(stack==5 && index==4);return 19;}
usize toolHead(usize path,usize offset){
    #check(path==19 && offset<=10);
    usize[11] name=[47,108,100,46,108,108,100,47,108,100,0];
    return name[offset];
}
usize lldHead(usize path,usize offset){
    #check(path==19 && offset<=9);
    usize[10] name=[47,97,47,108,100,46,108,108,100,0];
    return name[offset];
}
usize relativeHead(usize path,usize offset){return 46;}
isize toolPin(usize path){#check(path==19);return 8;}
isize toolRejectPin(usize path){return -1;}
isize noToolPin(usize path){#check(false);return 0;}
void toolGrant(usize dest,isize fd){#check(dest==31 && fd==8);}
void noToolGrant(usize dest,isize fd){#check(false);}
bool toolBuild(isize src,isize dst){#check(src==5 && dst==6);return true;}
bool toolMerge(isize src,isize dst){#check(src==6 && dst==7);return true;}
bool toolLink(isize src,isize dst){#check(src==7 && dst==8);return true;}
isize toolWrite(isize fd,usize buffer,usize bytes){
    #check(fd==5 && buffer==20 && bytes<=67108864 && bytes>0);
    if(bytes==9){return 8;}
    return cast<isize>(bytes);
}
isize toolSeal(isize fd){#check(fd==7 || fd==8);return fd-8;}
bool toolProbe(isize fd){#check(fd==8);return true;}
isize probeWord(isize index){#check(index>=0 && index<4);return index-4;}
isize buildAction(isize op,isize src,isize dst,usize bytes){
    return nativeStep(op,src,dst,7,8,9,20,bytes,taskPid,toolWrite,toolBuild,toolMerge,
                      toolLink,toolSeal,toolProbe,probeWord);
}
void nativeToolPolicy(){
    #check(nativePin(5,4,31,toolArg,toolHead,toolPin,toolGrant)==1);
    #check(nativePin(5,4,31,toolArg,lldHead,toolPin,toolGrant)==2);
    #check(nativePin(5,4,31,toolArg,relativeHead,noToolPin,noToolGrant)==0);
    #check(nativePin(5,4,31,toolArg,toolHead,toolRejectPin,noToolGrant)==0);
    #check(buildAction(48,0,0,0)==17 && buildAction(48,1,0,0)==7);
    #check(buildAction(48,2,0,0)==8 && buildAction(48,3,0,0)==9);
    #check(buildAction(48,4,0,0)==0 && buildAction(47,0,0,0)==0);
    #check(buildAction(49,5,0,67108864)==1 && buildAction(49,5,0,67108865)==0);
    #check(buildAction(49,5,0,9)==0 && buildAction(49,5,0,0)==0);
    #check(buildAction(50,5,6,0)==1 && buildAction(51,6,7,0)==1);
    #check(buildAction(52,7,8,0)==1 && buildAction(52,7,7,0)==0);
    #check(buildAction(50,2,6,0)==0 && buildAction(51,6,1,0)==0);
    #check(buildAction(53,7,0,0)==0 && buildAction(53,8,0,0)==1);
    #check(buildAction(54,8,0,0)==1 && buildAction(55,3,0,0)==-1);
    #check(buildAction(55,-1,0,0)==0 && buildAction(55,4,0,0)==0);
}
isize wallReading(isize id,slice_mut<isize> parts){
    #check(id==1 && parts.len==2);
    parts[0]=2147; parts[1]=483648000; return 0;
}
isize cpuReading(isize id,slice_mut<isize> parts){
    #check(id==2 && parts.len==2);
    parts[0]=2147483; parts[1]=647000000; return 0;
}
isize brokenClock(isize id,slice_mut<isize> parts){return -5;}
isize missingClock(isize id,slice_mut<isize> parts){parts[0]=1;return 0;}
isize wrappedClock(isize id,slice_mut<isize> parts){
    parts[0]=18446744073; parts[1]=709551616; return 0;
}
isize neverClock(isize id,slice_mut<isize> parts){#check(false);return -1;}
void swapTime(){}
void noSwapTime(){#check(false);}
void saveTime(usize stamp){#check(stamp==2147483648000 || stamp==2147483647000000);}
void noSaveTime(usize stamp){#check(false);}
isize peakTime(isize who){
    if(who==0){return 32768;}
    #check(who== -1); return 2147483648;
}
isize noPeakTime(isize who){#check(false);return -1;}
bool restoreTime(usize argv,usize count){#check(argv==13 && count==3);return true;}
bool noRestoreTime(usize argv,usize count){#check(false);return false;}
isize timeTest(isize op,isize query,usize start,ClockRead read){
    return timingRequest(op,query,4,6,13,start,read,noSwapTime,noSaveTime,peakTime,restoreTime);
}
isize timeGate(isize query,isize role,isize dir){
    return timingRequest(40,query,role,dir,0,0,neverClock,noSwapTime,noSaveTime,noPeakTime,noRestoreTime);
}
isize proofMax(isize id,slice_mut<isize> parts){
    #check(id==1 && parts.len==2);
    parts[0]=9223372036; parts[1]=854775807; return 0;
}
isize proofOverflow(isize id,slice_mut<isize> parts){
    parts[0]=9223372036; parts[1]=854775808; return 0;
}
void saveProofTime(usize stamp){#check(stamp==9223372036854775807);}
isize proofReading(isize query,usize start,ClockRead sample,TaskAction save){
    return timingRequest(65,query,0,0,0,start,sample,noSwapTime,save,noPeakTime,noRestoreTime);
}
void clockPolicy(){
    #check(editorRoute(128,63,0,0)==65 && editorRoute(128,63,1,0)==65);
    #check(editorRoute(128,63,-1,0)==-1 && editorRoute(128,63,2,0)==-1);
    #check(editorRoute(128,63,0,1)==-1 && editorRoute(128,65,0,0)==-1);
    #check(editorRoute(127,63,0,0)==0 && editorRoute(129,63,1,0)==0);
    #check(editorRoute(0,65,0,0)==65 && editorRoute(0,65,3,0)==65);
    #check(editorRoute(0,65,4,0)==-1 && editorRoute(70,65,1,0)==-1);
    #check(proofReading(0,0,proofMax,saveProofTime)==1);
    #check(proofReading(0,0,proofOverflow,noSaveTime)==-2);
    #check(proofReading(0,0,brokenClock,noSaveTime)==-2);
    #check(proofReading(0,0,missingClock,noSaveTime)==-2);
    #check(proofReading(1,9223372036854775807,neverClock,noSaveTime)==9);
    #check(proofReading(2,9223372036854775807,neverClock,noSaveTime)==223372036);
    #check(proofReading(3,9223372036854775807,neverClock,noSaveTime)==854775807);
    #check(proofReading(3,0,neverClock,noSaveTime)==0);
    #check(proofReading(4,0,neverClock,noSaveTime)==-2);
    #check(timeTest(65,0,0,neverClock)==-2);
    #check(timeGate(5,1,6)==1 && timeGate(5,3,5)==0 && timeGate(5,4,6)==1);
    #check(timeGate(5,2,6)==-2 && timeGate(0,1,6)==-2 && timeGate(2,3,6)==-2);
    #check(timeGate(4,4,6)==-2 && timeTest(40,4,0,neverClock)==1);
    #check(timeTest(40,2,0,neverClock)==32768 && timeTest(40,3,0,neverClock)==-1);
    #check(timingRequest(40,0,4,6,0,0,wallReading,swapTime,saveTime,noPeakTime,noRestoreTime)==0);
    #check(timingRequest(63,0,0,0,0,0,cpuReading,noSwapTime,saveTime,noPeakTime,noRestoreTime)==1);
    #check(timeTest(40,1,0,wallReading)==-1 && timeTest(40,1,1000,wallReading)==2147483647);
    #check(timeTest(40,1,2147483647001,wallReading)==0 && timeTest(40,1,2147483648001,wallReading)==-1);
    #check(timeTest(63,1,0,cpuReading)==-1 && timeTest(63,1,1000000,cpuReading)==2147483647);
    #check(timeTest(63,1,2147483647000000,cpuReading)==1 && timeTest(63,1,2147483647000001,cpuReading)==-1);
    #check(timeTest(63,1,0,brokenClock)==0 && timeTest(40,1,0,brokenClock)==-2);
    #check(timeTest(63,1,0,missingClock)==0 && timeTest(63,1,0,wrappedClock)==0);
    #check(timeTest(41,1,0,neverClock)==-2);
}
isize reportInspect(usize path){
    if(path==7){return -2;}
    #check(path==8); return 0;
}
isize reportWord(isize index){#check(index==35);return -2147483648;}
usize reportRead(usize source,usize i){#check(source==11 && i<3);return 255-i;}
usize badReportRead(usize source,usize i){return 256;}
void reportWrite(usize dest,usize i,usize byte){#check(dest==12 && i<3 && byte==255-i);}
void noReportWrite(usize dest,usize i,usize byte){#check(false);}
void reportSame(usize size,usize saved){#check(size==3 && saved==3);}
void reportAuto(usize size,usize saved){#check(size==0 && saved==3);}
void noReport(usize size,usize saved){#check(false);}
void reportPolicy(){
    #check(sessionStat(0,-1,7,8,reportInspect,reportWord)==-2);
    #check(sessionStat(1,-1,7,8,reportInspect,reportWord)==0);
    #check(sessionStat(1,35,7,8,reportInspect,reportWord)==-2147483648);
    #check(sessionStat(0,-2,7,8,reportInspect,reportWord)==2147483648);
    #check(sessionStat(0,36,7,8,reportInspect,reportWord)==2147483648);
    #check(sessionReport(0,12,6,11,3,reportRead,reportWrite,reportSame)==3);
    #check(sessionReport(1,11,3,12,5,reportRead,reportWrite,reportSame)==3);
    #check(sessionReport(2,11,3,12,0,reportRead,reportWrite,reportAuto)==3);
    #check(sessionReport(2,11,32768,12,4,reportRead,noReportWrite,noReport)==-1);
    #check(sessionReport(0,12,0,11,32768,reportRead,noReportWrite,noReport)==-1);
    #check(sessionReport(1,11,1,12,3,badReportRead,noReportWrite,noReport)==-1);
}
isize readLineInput(isize fd,usize base,usize offset,usize count){
    #check(fd==0 && base==51 && offset==0 && count==4088);return 4088;
}
isize overReadLine(isize fd,usize base,usize offset,usize count){return 4089;}
isize endReadLine(isize fd,usize base,usize offset,usize count){return 0;}
isize noReadLine(isize fd,usize base,usize offset,usize count){#check(false);return 0;}
void fullCursor(usize a,usize b,usize cursor,usize n){#check(a==52 && b==53 && cursor==0 && n==4088);}
void emptyCursor(usize a,usize b,usize cursor,usize n){#check(a==52 && b==53 && cursor==0 && n==0);}
void noCursor(usize a,usize b,usize cursor,usize n){#check(false);}
void lastProtocolByte(usize index,usize value){#check(index==32767 && value==255);}
void lastLength(usize n){#check(n==32768);}
void protocolPolicy(){
    #check(protocolRefill(51,52,53,4088,4088,4088,readLineInput,fullCursor)==0);
    #check(protocolRefill(51,52,53,4096,4096,4096,endReadLine,emptyCursor)==-1);
    #check(protocolRefill(51,52,53,1,0,4088,noReadLine,noCursor)==-2);
    #check(protocolRefill(51,52,53,0,1,4088,noReadLine,noCursor)==-2);
    #check(protocolRefill(51,52,53,4089,4089,4088,noReadLine,noCursor)==-2);
    #check(protocolRefill(51,52,53,0,0,4096,overReadLine,noCursor)==-2);
    #check(protocolPut(255,32767,lastProtocolByte,lastLength)==0);
    #check(protocolPut(256,32767,lastProtocolByte,lastLength)==-1);
    #check(protocolPut(255,32768,lastProtocolByte,lastLength)==-1);
    #check(protocolPut(-1,0,lastProtocolByte,lastLength)==-1);
    #check(protocolPut(0,-1,lastProtocolByte,lastLength)==-1);
}
bool certStage(usize args,usize n){#check(args==10 && n==3);return true;}
bool certDeny(usize args,usize n){#check(args==10 && n==3);return false;}
bool noCertStage(usize args,usize n){#check(false);return false;}
usize watchCertByte(usize base,usize i){#check(base==9 && i==32767);return 255;}
usize lastEvidence(usize base,usize i){#check(base==12 && i==8191);return 42;}
usize noEvidence(usize base,usize i){#check(false);return 0;}
isize guardMode(usize file,usize derive){
    return proofSelector(0,0,0,0,file,derive,0,0,noCertStage,noCertStage,noEvidence);
}
isize guardAccess(isize op,isize role,usize args){
    return proofSelector(op,0,role,args,0,1,9,0,noCertStage,noCertStage,noEvidence);
}
void certificatePolicy(){
    #check(guardMode(0,0)==0 && guardMode(10,0)==1 && guardMode(0,1)==2);
    #check(guardAccess(1,2,10)==-2 && guardAccess(1,4,10)==-2);
    #check(guardAccess(1,0,0)==-2 && guardAccess(2,0,0)==-2);
    #check(proofSelector(1,0,0,10,0,1,9,0,certStage,noCertStage,noEvidence)==3);
    #check(proofSelector(1,0,1,10,0,1,9,0,certStage,noCertStage,noEvidence)==3);
    #check(proofSelector(1,0,3,10,0,1,9,0,certDeny,noCertStage,noEvidence)==0);
    #check(proofSelector(2,0,0,10,0,1,9,0,noCertStage,certStage,noEvidence)==1);
    #check(proofSelector(3,32767,0,10,0,1,9,32768,noCertStage,noCertStage,watchCertByte)==255);
    #check(proofSelector(3,32768,0,10,0,1,9,32769,noCertStage,noCertStage,noEvidence)==-1);
    #check(proofSelector(3,-1,0,10,0,1,9,6,noCertStage,noCertStage,noEvidence)==-1);
    #check(guardAccess(3,0,10)==-1);
    #check(proofEvidence(-2,8193,12,noEvidence)==8193 && proofEvidence(-2,-1,12,noEvidence)==-1);
    #check(proofEvidence(8191,8192,12,lastEvidence)==42);
    #check(proofEvidence(8192,8193,12,noEvidence)==-1 && proofEvidence(0,-1,12,noEvidence)==-1);
    #check(proofEvidence(2,2,12,noEvidence)==-1 && proofEvidence(-1,8192,12,noEvidence)==-1);
}
void beginPages(){}
usize scanPages(usize i){#check(i==11775);return i;}
isize readPageField(usize pos){
    if(pos==200000000){return 100;}
    #check(pos==253485564);return -2147483648;
}
void writePageField(usize pos,isize word){#check(pos==153481468 && word== -2);}
bool pagesMatch(usize left,usize right){#check(left==259764736 && right==148230400);return true;}
void movePage(usize dst,usize src){
    #check((dst==159760640 && src==148230400) || (dst==148230400 && src==259764736));
}
void dirtyPage(usize index){#check(index==11775);}
usize diffPage(usize prior,usize start,usize size){
    #check(prior==248238592 && start==99 && size==100);
    return size;
}
isize pageAction(isize op,isize i,isize v){
    return projectPages(90,op,i,v,100000000,16,200000000,100,beginPages,scanPages,readPageField,
                        writePageField,pagesMatch,movePage,dirtyPage,diffPage);
}
isize pageGate(isize service,usize table,usize old,isize op){
    return projectPages(service,op,0,0,table,16,old,101,beginPages,scanPages,readPageField,
                        writePageField,pagesMatch,movePage,dirtyPage,diffPage);
}
void pagePolicy(){
    #check(pageAction(56,-1,0)==1 && pageAction(56,11775,0)==11775);
    #check(pageAction(56,11776,0)==11776 && pageAction(57,2047,0)==-2147483648);
    #check(pageAction(58,2047,-2)==1 && pageAction(57,-1,0)==0 && pageAction(58,2048,0)==0);
    #check(pageAction(59,1533,11775)==1 && pageAction(60,1533,11775)==1);
    #check(pageAction(61,1533,11775)==1 && pageAction(62,99,0)==101);
    #check(pageAction(59,1534,11775)==0 && pageAction(60,1533,11776)==0);
    #check(pageAction(61,-1,11775)==0 && pageAction(61,1533,-1)==0 && pageAction(62,101,0)==0);
    #check(pageGate(56,100000000,200000000,59)==0 && pageGate(91,16,200000000,58)==0);
    #check(pageGate(91,200004096,200000000,58)==0 && pageGate(90,100000000,200000000,62)==0);
    #check(pageGate(91,100000000,0,57)==0 && pageGate(91,100000000,0,61)==0);
    #check(pageGate(90,18446744073709551615,0,59)==0);
    #check(pageGate(90,100000000,18446744073709551615,60)==0);
}
usize bootWord(usize stack,usize index){#check(stack==42 && index<=4);return index+10;}
isize bootSingle(usize key){#check(key==12);return 1;}
void bootFixture(){}
isize bootNone(usize stack,usize argc){#check(stack==42 && argc>=3);return 0;}
isize bootDenied(usize stack,usize argc){return -1;}
isize bootDead(usize stack,usize argc){#check(false);return 0;}
isize bootNamed(usize stack,usize argc){return 2;}
isize bootProof(usize stack,usize argc,usize editor){
    #check(stack==42 && argc>=6 && editor==0);
    if(argc==6){return -1;}
    return 0;
}
bool bootTask(usize stack,usize argc){#check(stack==42 && argc==7);return true;}
isize bootMap(isize fd,isize bytes,isize sharing){
    #check(fd== -1 && bytes==8192 && sharing==33);return 12345;
}
isize bootFail(isize fd,isize bytes,isize sharing){return -12;}
void bootPublish(isize service,isize reader,usize path,isize mailbox){
    #check(service==56 && reader==8 && path==14 && mailbox==12345);
}
isize bootSelect(usize argc,SelectEditor multi,SelectEditor editor,SelectEditor session,MapImage map){
    return startupRequest(42,argc,bootWord,bootSingle,multi,editor,bootNone,session,bootProof,
                          bootTask,bootFixture,map,bootPublish);
}
isize resetFixture(usize sig){#check(sig==14 || sig==25);return 0;}
isize maskFixture(usize mask){#check(mask==16785408);return 0;}
isize readFixture(usize address){#check(address>=14 && address<=16);return 0;}
isize badFixture(usize ignored){return -1;}
usize unexpectedFixture(usize address){#check(false);return 0;}
usize softFixture(usize address){
    if(address==14){return 18446744073709551615;}
    if(address==15){return 1023;}
    return 0;
}
isize applyFixture(usize address,usize limit){
    if(address==14){#check(limit==1048576);}
    if(address==15){#check(limit==1023);}
    if(address==16){#check(limit==0);}
    return 0;
}
isize alarmFixture(usize seconds){#check(seconds==15);return 99;}
void fixturePolicy(){
    #check(fixtureBudget(14,resetFixture,maskFixture,readFixture,softFixture,applyFixture,alarmFixture)==1);
    #check(fixtureBudget(15,resetFixture,maskFixture,readFixture,softFixture,applyFixture,alarmFixture)==1);
    #check(fixtureBudget(16,resetFixture,maskFixture,readFixture,softFixture,applyFixture,alarmFixture)==1);
    #check(fixtureBudget(14,badFixture,maskFixture,readFixture,unexpectedFixture,applyFixture,alarmFixture)==0);
    #check(fixtureBudget(14,resetFixture,badFixture,readFixture,unexpectedFixture,applyFixture,alarmFixture)==0);
    #check(fixtureBudget(14,resetFixture,maskFixture,badFixture,unexpectedFixture,applyFixture,alarmFixture)==0);
    #check(fixtureBudget(14,resetFixture,maskFixture,readFixture,softFixture,applyFixture,badFixture)==0);
}
isize initFixture(usize raw,usize total){#check(raw==42);return 2;}
void initForbidden(){#check(false);}
isize initNoRead(){#check(false);return 0;}
void initNoLength(usize count){#check(false);}
usize initShift(usize stack,usize count){#check(stack==42 && count==2);return 50;}
usize initNoShift(usize stack,usize count){#check(false);return 0;}
isize initSelected(usize stack,usize count){#check(stack==50 && count==2);return 1;}
isize initInput(){return 12582912;}
isize initLarge(){return 12582913;}
isize initRefused(){return -1;}
void initLength(usize count){#check(count==12582912);}
void initPolicy(){
    #check(startProcess(42,3,initFixture,initForbidden,bootFixture,initForbidden,initShift,
                        initSelected,initNoRead,initNoLength)==1);
    #check(startProcess(42,2,initFixture,initForbidden,initForbidden,initForbidden,initNoShift,
                        bootDead,initNoRead,initNoLength)==0);
    #check(startProcess(42,3,bootDenied,initForbidden,initForbidden,initForbidden,initNoShift,
                        bootDead,initNoRead,initNoLength)==0);
    #check(startProcess(42,3,bootNone,initForbidden,initForbidden,initForbidden,initNoShift,
                        bootDenied,initNoRead,initNoLength)==0);
    #check(startProcess(42,3,bootNone,initForbidden,initForbidden,initForbidden,initNoShift,
                        bootNone,initInput,initLength)==1);
    #check(startProcess(42,3,bootNone,initForbidden,initForbidden,initForbidden,initNoShift,
                        bootNone,initLarge,initNoLength)==0);
    #check(startProcess(42,3,bootNone,initForbidden,initForbidden,initForbidden,initNoShift,
                        bootNone,initRefused,initNoLength)==0);
}
void startupPolicy(){
    initPolicy();
    fixturePolicy();
    #check(scratchBanks(-1)==13 && scratchBanks(49)==13 && scratchBanks(50)==23);
    #check(scratchBanks(91)==23 && scratchBanks(92)==13 && scratchBanks(145)==23);
    #check(scratchBanks(146)==13 && scratchBanks(147)==23 && scratchBanks(150)==23 && scratchBanks(155)==13);
    #check(bootSelect(0,bootDead,bootDead,bootDead,bootMap)== -1);
    #check(bootSelect(2,bootDead,bootDead,bootDead,bootMap)==0);
    #check(bootSelect(4,bootDenied,bootDead,bootDead,bootMap)== -1);
    #check(bootSelect(4,bootNone,bootNone,bootNamed,bootMap)==1);
    #check(bootSelect(4,bootNone,bootNone,bootNamed,bootFail)== -1);
    #check(bootSelect(6,bootNone,bootNone,bootNone,bootMap)== -1);
    #check(bootSelect(7,bootNone,bootNone,bootNone,bootMap)==0);
    #check(bootSelect(8,bootNone,bootNone,bootNone,bootMap)== -1);
}
void coordinatePolicy(){
    #check(liveCoordinate(1,14,0,0)==1024 && liveCoordinate(1,14,22,524287)==12059647);
    #check(liveCoordinate(1,15,0,1)==48238592 && liveCoordinate(1,15,4194303,-1)==52432895);
    #check(liveCoordinate(0,14,0,0)== -1 && liveCoordinate(0,15,0,0)== -1);
    #check(liveCoordinate(1,14,23,0)== -1 && liveCoordinate(1,14,0,524288)== -1);
    #check(liveCoordinate(1,14,0,-1)== -1 && liveCoordinate(1,15,4194304,0)== -1);
    #check(liveCoordinate(0,16,0,-1)==0 && liveCoordinate(0,17,1023,-2147483648)==1023);
    #check(liveCoordinate(1,16,-1,0)== -1 && liveCoordinate(1,17,1024,0)== -1);
    #check(liveCoordinate(1,18,0,0)== -1 && liveCoordinate(1,14,9223372036854775807,0)== -1);
}
void wipeForbidden(usize value){ #check(false); }
void wipeUnexpected(usize slot,usize bytes){ #check(false); }
void wipeInactive(){ #check(false); }
void wipeDetach(usize slot){ #check(slot==77); }
void wipeDestroy(usize handle){ #check(handle==87); }
void wipeRecord(usize slot,usize bytes){ #check(slot==77 && bytes==16384); }
void wipeContext(usize handle){ #check(handle==7 || handle==8); }
void wipeNotify(){}
isize wipeDrain(){ return -4; }
void tlsCleanupPolicy(){
    #check(releaseSession(0,87,wipeForbidden,wipeForbidden,wipeUnexpected)==0);
    #check(releaseSession(77,0,wipeForbidden,wipeForbidden,wipeUnexpected)==0);
    #check(releaseSession(77,87,wipeDetach,wipeDestroy,wipeRecord)==1);
    #check(retireProvider(0,7,8,wipeInactive,wipeDrain,wipeForbidden,wipeInactive)==0);
    #check(retireProvider(1,0,0,wipeNotify,wipeDrain,wipeForbidden,wipeNotify)== -4);
    #check(retireProvider(1,7,0,wipeNotify,wipeDrain,wipeContext,wipeNotify)== -4);
    #check(retireProvider(1,0,8,wipeNotify,wipeDrain,wipeContext,wipeNotify)== -4);
    #check(retireProvider(1,7,8,wipeNotify,wipeDrain,wipeContext,wipeNotify)== -4);
}
isize txFind(usize key){
    #check(key>0 && key<9223372036854775807);
    if (key==1) { return -1; }
    if (key==2) { return 16; }
    return cast<isize>(key);
}
usize txKind(usize slot){
    #check(slot<16);
    if (slot==3) { return 3; }
    return 2;
}
isize txFd(usize slot){
    #check(slot!=3);
    if (slot==4) { return -1; }
    return 0;
}
usize txSlot(usize slot){
    #check(slot>=5);
    if (slot==5) { return 0; }
    return 77;
}
isize txRequest(usize slot,usize data,usize op,usize count){
    #check(slot==77 && data==85 && op==1);
    if (count==0) { return -22; }
    if (count==12) { return -71; }
    return 0;
}
void txSize(usize slot,usize count){ #check(slot==77 && count==11); }
isize txDispatch(usize slot,usize data,usize op,usize count){
    #check(slot==77 && data==85 && op==1 && count==11);
    return -115;
}
void tlsStepPolicy(){
    usize key=0;
    while (key<=5) {
        #check(advanceTls(key,85,1,11,txFind,txKind,txFd,txSlot,txRequest,
                          txSize,wipeInactive,txDispatch)== -9);
        key=key+1;
    }
    #check(advanceTls(9223372036854775807,85,1,11,txFind,txKind,txFd,txSlot,txRequest,
                      txSize,wipeInactive,txDispatch)== -9);
    #check(advanceTls(15,85,1,0,txFind,txKind,txFd,txSlot,txRequest,
                      txSize,wipeInactive,txDispatch)== -22);
    #check(advanceTls(15,85,1,12,txFind,txKind,txFd,txSlot,txRequest,
                      txSize,wipeInactive,txDispatch)== -71);
    #check(advanceTls(15,85,1,11,txFind,txKind,txFd,txSlot,txRequest,
                      txSize,wipeNotify,txDispatch)== -115);
}
isize bindReject(usize kind,usize width,usize family,usize ipv4,usize low){
    #check(false);
    return -5;
}
isize bindFour(usize kind,usize width,usize family,usize ipv4,usize low){
    #check(width==16 && family==2 && ipv4==16777343 && low==0);
    if (kind==1) { return 71; }
    #check(kind==16);
    return 72;
}
isize bindSix(usize kind,usize width,usize family,usize ipv4,usize low){
    #check(width==28 && family==10 && ipv4==0 && low==72057594037927936);
    if (kind==1) { return -98; }
    #check(kind==32);
    return 74;
}
void bindPolicy(){
    #check(bindLoopback(0,2,bindReject)== -22);
    #check(bindLoopback(2,1,bindReject)== -22);
    #check(bindLoopback(0,0,bindFour)==72);
    #check(bindLoopback(1,0,bindFour)==71);
    #check(bindLoopback(0,1,bindSix)==74);
    #check(bindLoopback(1,1,bindSix)== -98);
}
isize netNow(isize id,slice_mut<isize> parts){
    #check(id==1 && parts.len==2 && parts[0]== -1 && parts[1]== -1);
    parts[0]=9223372036854774; parts[1]=999999999;
    return 0;
}
isize netOverflow(isize id,slice_mut<isize> parts){
    parts[0]=9223372036854775; parts[1]=0; return 0;
}
isize netBadNanos(isize id,slice_mut<isize> parts){
    parts[0]=10; parts[1]=1000000000; return 0;
}
isize netBadSeconds(isize id,slice_mut<isize> parts){
    parts[0]= -1; parts[1]=123; return 0;
}
isize netBadStatus(isize id,slice_mut<isize> parts){return 1;}
isize netInterrupted(isize id,slice_mut<isize> parts){return -4;}
void transportClockPolicy(){
    #check(transportClock(wallReading)==2147483);
    #check(transportClock(netNow)==9223372036854774999);
    #check(transportClock(netOverflow)== -75);
    #check(transportClock(netBadNanos)== -75);
    #check(transportClock(netBadSeconds)== -75);
    #check(transportClock(missingClock)== -75);
    #check(transportClock(netBadStatus)== -5);
    #check(transportClock(netInterrupted)== -4);
}
void fileNoReport(){ #check(false); }
void fileReport(){}
usize fileNoLoad(usize args,usize index){ #check(false); return 0; }
usize fileLoad(usize args,usize index){
    #check(args==41 && (index==2 || index==3));
    if (index==2) { return 73; }
    return 74;
}
usize fileFlagOnly(usize args,usize index){ #check(index==2); return 99; }
bool fileOption(usize option){ return option==73; }
bool fileNoFlag(usize option){ #check(false); return false; }
isize fileNoOpen(usize name){ #check(false); return -1; }
isize fileOpenZero(usize name){ #check(name==74); return 0; }
isize fileOpenPath(usize name){ #check(name==73); return 5; }
isize fileOpenFail(usize name){ #check(name==74); return -1; }
void fileNoSave(isize fd){ #check(false); }
void fileSaveZero(isize fd){ #check(fd==0); }
void fileSavePath(isize fd){ #check(fd==5); }
void fileDrop(isize fd){ #check(fd== -1); }
isize fileNoInstall(isize fd,usize kind){ #check(false); return -1; }
isize fileInstall(isize fd,usize kind){
    #check(kind==8);
    if (fd==0) { return 1; }
    #check(fd==5);
    return -24;
}
void fileLaunchPolicy(){
    #check(launchFile(2,3,41,fileNoLoad,fileNoFlag,fileNoOpen,fileNoSave,fileNoReport)==0);
    #check(launchFile(0,2,0,fileNoLoad,fileNoFlag,fileNoOpen,fileNoSave,fileNoReport)==0);
    #check(launchFile(1,1,41,fileNoLoad,fileNoFlag,fileNoOpen,fileNoSave,fileNoReport)==1);
    #check(launchFile(1,2,41,fileNoLoad,fileNoFlag,fileNoOpen,fileNoSave,fileNoReport)==0);
    #check(launchFile(1,4,41,fileNoLoad,fileNoFlag,fileNoOpen,fileNoSave,fileNoReport)==0);
    #check(launchFile(1,3,41,fileFlagOnly,fileOption,fileNoOpen,fileNoSave,fileNoReport)==0);
    #check(launchFile(1,3,41,fileLoad,fileOption,fileOpenZero,fileSaveZero,fileNoReport)==1);
    #check(launchFile(1,3,41,fileLoad,fileOption,fileOpenFail,fileNoSave,fileReport)==0);
    #check(launchFile(0,1,41,fileNoLoad,fileNoFlag,fileNoOpen,fileNoSave,fileReport)==0);
    #check(launchFile(0,3,41,fileNoLoad,fileNoFlag,fileNoOpen,fileNoSave,fileReport)==0);
    #check(launchFile(0,2,41,fileLoad,fileNoFlag,fileOpenPath,fileSavePath,fileNoReport)==1);
    #check(claimFile(-1,fileNoSave,fileNoInstall)== -13);
    #check(claimFile(0,fileDrop,fileInstall)==1 && claimFile(5,fileDrop,fileInstall)== -24);
}
usize payloadNever(usize index){ #check(false); return 0; }
usize payloadRemaining(usize index){
    if (index<3) { return 3-index; }
    if (index==3) { return 0; }
    #check(index==32767);
    return 1;
}
usize payloadCorrupt(usize index){ #check(index==32767); return 2; }
void payloadPolicy(){
    #check(livePayload(262144,262141,3,payloadRemaining)==0);
    #check(livePayload(262145,0,2,payloadRemaining)==0);
    #check(livePayload(262145,0,3,payloadRemaining)==7);
    #check(livePayload(262147,0,1,payloadRemaining)==7);
    #check(livePayload(294911,262143,1,payloadRemaining)==0);
    #check(livePayload(294911,0,1,payloadCorrupt)==7);
    #check(livePayload(294911,0,2,payloadNever)==7);
    #check(livePayload(294912,0,1,payloadNever)==7);
    #check(livePayload(18446744073709551615,0,1,payloadNever)==7);
    #check(livePayload(262143,0,1,payloadNever)==7);
    #check(livePayload(294912,262143,2,payloadNever)==10);
    #check(livePayload(262144,262144,1,payloadNever)==10);
    #check(livePayload(262144,0,0,payloadNever)==10);
    #check(livePayload(262144,0,18446744073709551615,payloadNever)==10);
}
void resultZero(slice<u8> text){ #check(text.len==2 && text[0]==48 && text[1]==10); }
void resultMinusOne(slice<u8> text){
    #check(text.len==3 && text[0]==45 && text[1]==49 && text[2]==10);
}
void resultMin(slice<u8> text){
    u8[12] want=[45,50,49,52,55,52,56,51,54,52,56,10];
    #check(text.len==12);
    usize i=0;
    while (i<12) { #check(text[i]==want[i]); i=i+1; }
}
void resultMax(slice<u8> text){
    u8[11] want=[52,50,57,52,57,54,55,50,57,53,10];
    #check(text.len==11);
    usize i=0;
    while (i<11) { #check(text[i]==want[i]); i=i+1; }
}
void resultNever(slice<u8> text){ #check(false); }
void resultPolicy(){
    #check(printScalar(0,0,resultZero)==2 && printScalar(0,1,resultZero)==2);
    #check(printScalar(2147483648,0,resultMin)==12);
    #check(printScalar(4294967295,0,resultMinusOne)==3);
    #check(printScalar(4294967295,1,resultMax)==11);
    #check(printScalar(4294967296,1,resultNever)==0 && printScalar(7,2,resultNever)==0);
}
usize matchNoByte(usize text,usize index){ #check(false); return 0; }
usize matchByte(usize text,usize index){
    #check(index<=2);
    if (text==4) { #check(index==0); return 256; }
    if (index==0) { return 45; }
    if (index==1) {
        if (text==2) { return 0; }
        return 120;
    }
    if (text==3) { return 33; }
    return 0;
}
void optionMatchPolicy(){
    #check(exactOption(0,1,matchNoByte)==0 && exactOption(1,0,matchNoByte)==0);
    #check(exactOption(4,4,matchByte)==0);
    #check(exactOption(1,1,matchByte)==1);
    #check(exactOption(2,1,matchByte)==0 && exactOption(1,2,matchByte)==0);
    #check(exactOption(3,1,matchByte)==0 && exactOption(1,3,matchByte)==0);
}
void columnPolicy(){
    usize bank=524288;
    #check(columnTarget(43,1,3,0)==1 && columnTarget(44,1,3,0)==0);
    #check(columnTarget(43,1+bank,3,1)==0 && columnTarget(45,1+bank,3,1)==0);
    #check(columnTarget(44,4097+4096*bank,4097,1)==1);
    #check(columnTarget(46,1+4095*bank,520192,1)==4096);
    #check(columnTarget(46,1+4095*bank,520193,1)==0);
    #check(columnTarget(47,2+8191*bank,262143,1)==1);
    #check(columnTarget(47,2+8191*bank,262144,1)==0);
    #check(columnTarget(47,1+bank,262143,1)==0);
    #check(columnTarget(42,1,1,1)==0 && columnTarget(48,1,1,1)==0);
    #check(columnTarget(44,1,1,2)==0 && columnTarget(44,4294967297,1,1)==0);
}
void sourceEdgePolicy(){
    #check(sourceEdge(8,4,2,0,0)==0);
    #check(sourceEdge(9,4,2,255,1)==255);
    #check(sourceEdge(10,4,2,0,0)== -1);
    #check(sourceEdge(14,4,2,255,1)==255);
    #check(sourceEdge(15,4,2,0,0)==0);
    #check(sourceEdge(15,4,2,65,1)== -1);
    #check(sourceEdge(15,4,2,255,2)==255);
    #check(sourceEdge(8,4,4294967294,0,0)== -1);
    #check(sourceEdge(10,4,4294967294,0,0)==4);
    #check(sourceEdge(15,0,4294967294,0,0)==0);
    #check(sourceEdge(8,4,4,65,0)== -1 && sourceEdge(15,4,4294967295,0,0)== -1);
    #check(sourceEdge(8,12582912,12582911,255,0)==255);
    #check(sourceEdge(8,12582913,0,65,0)== -1);
    #check(sourceEdge(10,8,2,256,0)== -1 && sourceEdge(15,8,2,65,256)== -1);
}
void sessionPolicy(){
    sourceEdgePolicy();
    columnPolicy();
    optionMatchPolicy();
    resultPolicy();
    payloadPolicy();
    fileLaunchPolicy();
    transportClockPolicy();
    bindPolicy();
    tlsStepPolicy();
    tlsCleanupPolicy();
    coordinatePolicy();
    startupPolicy();
    pagePolicy();
    certificatePolicy();
    protocolPolicy();
    reportPolicy();
    clockPolicy();
    nativeToolPolicy();
    nativeLaunchPolicy();
    projectAccessPolicy();
    projectWindowPolicy();
    generationPolicy();
    taskQueryPolicy();
    sourcePolicy();
    servicePolicy();
    multiPolicy();
    optionPolicy();
    pairPolicy();
    prefixPolicy();
    routingPolicy();
    proofPolicy();
    queryPolicy();
    openPolicy();
    mcpReadPolicy();
    commandPolicy();
    mcpChildPolicy();
    editorGrantPolicy();
    editorResults();
    infoPolicy();
    grantPolicy();
    entryPolicy();
    recordPolicy();
    probePolicy();
    watchPolicy();
    serverPolicy();
    fetchPolicy();
    imagePolicy();
    credentialPolicy();
    channelPolicy();
    sessionLife();
    #check(sessionTask(2,8,9,noTaskStatus,noTaskStatus,noProbe,noSignal,noPacket,badRead,noTaskStatus)==-1);
    #check(sessionTask(9,-1,9,noTaskStatus,noTaskStatus,noProbe,noSignal,noPacket,badRead,noTaskStatus)==-1);
    #check(sessionTask(7,8,9,noTaskStatus,noTaskStatus,noProbe,noSignal,noPacket,badRead,noTaskStatus)==-1);
    #check(sessionTask(2,-1,9,inWorker,noTaskStatus,noProbe,noSignal,noPacket,badRead,noTaskStatus)==0);
    #check(sessionTask(2,-1,9,inOwner,parentChannel,noProbe,noSignal,taskPacket,pausedTask,noTaskStatus)==3);
    #check(sessionTask(3,8,9,noTaskStatus,noTaskStatus,noProbe,taskSignal,taskPacket,nextTurn,noTaskStatus)==9);
    #check(sessionTask(3,8,9,noTaskStatus,noTaskStatus,noProbe,taskSignal,shortPacket,badRead,noTaskStatus)==-1);
    #check(sessionTask(9,8,9,noTaskStatus,noTaskStatus,noProbe,taskSignal,shortPacket,badRead,cleanTask)==2);
    #check(sessionTask(10,8,9,noTaskStatus,noTaskStatus,noProbe,taskSignal,taskPacket,nextTurn,cleanTask)==2);
    #check(sessionTask(6,8,9,noTaskStatus,noTaskStatus,noProbe,noSignal,noPacket,badRead,cleanTask)==2);
}
void readerPolicy(){
    sessionPolicy();
    outputPolicy();
    taskOptionPolicy();
    #check(exchangePacket(-1,10,11,denyPacketFile,noTransfer,denyPacketRun,noTransfer,forbiddenInput)==0);
    #check(exchangePacket(2,10,11,denyPacketFile,noTransfer,denyPacketRun,noTransfer,forbiddenInput)==0);
    #check(exchangePacket(9,0,11,denyPacketFile,noTransfer,denyPacketRun,noTransfer,forbiddenInput)==0);
    #check(exchangePacket(9,10,0,denyPacketFile,noTransfer,denyPacketRun,noTransfer,forbiddenInput)==0);
    #check(exchangePacket(9,10,11,fixedPacketFile,noTransfer,denyPacketRun,noTransfer,forbiddenInput)==0);
    #check(exchangePacket(8,10,11,fixedPacketFile,noTransfer,denyPacketRun,noTransfer,snapshotRelease)==0);
    #check(readSnapshot(-1,11,5,1,forbiddenInput,denyFetch,forbiddenInput)==-1);
    #check(readSnapshot(9,0,5,1,forbiddenInput,denyFetch,snapshotRelease)==-1);
    #check(readSnapshot(9,11,0,1,forbiddenInput,denyFetch,snapshotRelease)==-1);
    #check(readSnapshot(9,11,4194306,1,forbiddenInput,denyFetch,snapshotRelease)==-1);
    #check(readSnapshot(9,11,5,2,forbiddenInput,denyFetch,snapshotRelease)==-1);
    #check(readSnapshot(9,11,5,1,errorInput,denyFetch,snapshotRelease)==-1);
    #check(readSnapshot(9,11,5,1,fakePeer,denyFetch,snapshotRelease)==-1);
    #check(readSnapshot(9,11,5,1,fileRegular,shortFetch,snapshotRelease)==4);
    #check(readSnapshot(9,11,5,0,forbiddenInput,shortFetch,snapshotRelease)==4);
    #check(readSnapshot(9,11,4194305,1,fileRegular,emptyFetch,snapshotRelease)==0);
    #check(readSnapshot(9,11,5,1,fileRegular,shortFetch,fakeRelease)==-1);
    #check(readSnapshot(9,11,5,1,fileRegular,brokenFetch,snapshotRelease)==-1);
    #check(readSnapshot(9,11,5,1,fileRegular,fullFetch,snapshotRelease)==-1);
    #check(readSnapshot(9,11,5,1,fileRegular,overFetch,snapshotRelease)==-1);
    #check(publishInput(-2,8,255,noByte)==12);
    #check(publishInput(-1,8,255,noByte)==13);
    #check(publishInput(2,8,0,noByte)==13);
    #check(publishInput(1,0,255,noByte)==12);
    #check(publishInput(1,8,256,noByte)==13);
    #check(publishInput(0,8,255,noneByte)==0);
    #check(publishInput(1,8,255,lastByte)==0);
    #check(socketInput(1,8,noArgument,badRead)==-1);
    #check(socketInput(3,8,noArgument,badRead)==-1);
    #check(socketInput(2,0,noArgument,badRead)==-1);
    #check(socketInput(2,8,socketDigits,highDescriptor)==3);
    #check(pinnedSocketInput(1,8,noArgument,badRead,noPin,forbiddenInput)==-1);
    #check(pinnedSocketInput(2,8,noArgument,fakeOpen,noPin,forbiddenInput)==9);
    #check(pinnedSocketInput(3,0,noArgument,badRead,noPin,forbiddenInput)==-1);
    #check(pinnedSocketInput(4,8,noArgument,badRead,noPin,forbiddenInput)==-1);
    #check(pinnedSocketInput(3,8,pinDigits,failedRead,noPin,forbiddenInput)==-1);
    #check(pinnedSocketInput(3,8,pinDigits,fakeOpen,matchPin,forbiddenInput)==9);
    #check(pinnedSocketInput(3,8,pinDigits,fakeOpen,denyPin,fakeRelease)==-1);
    #check(!matchesPeer(16,0,1,1,badRead));
    #check(!matchesPeer(8,0,1,0,badRead));
    #check(!matchesPeer(32,0,1,65536,badRead));
    #check(!retireInput(-1,badAction,forbiddenInput));
    #check(retireInput(0,idle,closeZero));
    #check(retireInput(9,idle,fakeRelease));
    #check(notifyJobs(3,1,0,0,0,0,readyJob,checkOne,sequence,checkTwo,takeJob)==1);
    #check(notifyJobs(3,1,0,1,0,0,pendingJob,checkOne,sequence,checkTwo,checkOne)==0);
    #check(notifyJobs(3,1,2,0,1,0,pendingJob,none,forbidden,none,none)==0);
    #check(notifyJobs(3,0,0,0,0,1,pendingJob,none,forbidden,none,none)==0);
    #check(notifyJobs(3,0,0,0,0,0,badJob,none,forbidden,none,none)== -1);
    #check(notifyJobs(1,1,0,0,0,0,badJob,none,forbidden,none,none)== -1);
    #check(notifyReader(0,0,false,0,0,forbiddenInput,none,forbidden,none,none));
    #check(notifyReader(1,2,false,0,0,forbiddenInput,none,forbidden,none,none));
    #check(notifyReader(1,0,false,1,0,probeInput,none,forbidden,none,none));
    #check(notifyReader(1,0,false,0,1,probeInput,none,forbidden,none,none));
    #check(!notifyReader(1,0,false,0,0,errorInput,none,forbidden,none,none));
    #check(notifyReader(1,0,false,0,0,waitInput,checkOne,sequence,checkTwo,checkOne));
    #check(notifyReader(1,0,true,0,0,forbiddenInput,checkOne,sequence,checkTwo,checkOne));
    #check(readDescriptor(1,8,yesInput,idle,noItems,forbidden,badLink,none,forbidden,none,noInput,badRead,badAction)==0);
    #check(readDescriptor(1,8,noInput,badAction,noItems,forbidden,noWaitFirst,checkOne,noLink,none,noInput,badRead,badAction)==-2);
    #check(readDescriptor(1,8,noInput,badAction,noItems,forbidden,noWaitFirst,checkOne,resumedFirst,clearQueue,noInput,failedRead,badAction)==-1);
    #check(readDescriptor(1,8,noInput,badAction,noItems,forbidden,noWaitFirst,checkOne,resumedFirst,clearQueue,yesInput,badRead,badAction)==0);
    #check(readDescriptor(1,8,noInput,badAction,noItems,forbidden,noWaitFirst,checkOne,resumedFirst,clearQueue,noInput,emptyRead,idle)==0);
    #check(readDescriptor(1,8,noInput,badAction,noItems,forbidden,noWaitFirst,checkOne,resumedFirst,clearQueue,noInput,goodRead,badAction)==1);
    #check(acquireFile(8,failedRead,forbiddenInput,forbiddenInput)==-1);
    #check(acquireFile(8,fakeOpen,fileRegular,forbiddenInput)==9);
    #check(acquireFile(8,fakeOpen,errorInput,fakeRelease)==-1);
    #check(acquireSocket(2,badRead,tcpMatch,forbiddenInput,forbiddenInput)==-1);
    #check(acquireSocket(2147483648,badRead,tcpMatch,forbiddenInput,forbiddenInput)==-1);
    #check(acquireSocket(8,failedRead,tcpMatch,forbiddenInput,forbiddenInput)==-1);
    #check(acquireSocket(8,fakeOpen,badLow,forbiddenInput,fakeRelease)==-1);
    #check(acquireSocket(8,fakeOpen,tcpMatch,errorInput,fakeRelease)==-1);
    #check(acquireSocket(8,fakeOpen,tcpMatch,fakePeer,forbiddenInput)==9);
}
isize echoMap(usize bytes){return cast<isize>(bytes);}
isize sameSize(isize handle,usize bytes){#check(cast<usize>(handle)==bytes);return 0;}
isize failedDrop(isize handle,usize bytes){return -12;}
isize cleanExit(isize pid,slice_mut<i32> state){
    #check(pid==17 && state[0]==-1);state[0]=0;return pid;
}
isize noStatus(isize pid,slice_mut<i32> state){return pid;}
isize wrongPid(isize pid,slice_mut<i32> state){state[0]=0;return pid+1;}
isize badExit(isize pid,slice_mut<i32> state){state[0]=256;return pid;}
isize neverWait(isize pid,slice_mut<i32> state){#check(false);return 0;}
isize startGood(usize job,i32 reader,i32 writer,usize slot){
    #check(job==7 && reader==3 && writer==4 && slot<3);
    return cast<isize>(slot)+17;
}
isize startPartial(usize job,i32 reader,i32 writer,usize slot){
    #check(slot<=1);
    if(slot==1){return -11;}
    return 17;
}
isize neverStart(usize job,i32 reader,i32 writer,usize slot){#check(false);return 17;}
bool closeGood(i32 fd){#check(fd==3 || fd==4);return true;}
bool failReader(i32 fd){return fd!=3;}
bool failWriter(i32 fd){return fd!=4;}
void openGate(usize job,bool ready){#check(job==7 && ready);}
void closedGate(usize job,bool ready){#check(job==7 && !ready);}
bool allJoined(isize pid){#check(pid>=17 && pid<=19);return true;}
bool firstJoined(isize pid){#check(pid==17);return true;}
bool neverJoin(isize pid){#check(false);return false;}
bool checkLast(isize pid){#check(pid!=19);return false;}
bool failJoin(isize pid){return false;}
usize fakeClaim(usize job){return job;}
bool noInvoke(usize job,usize index){#check(false);return false;}
bool cancelLast(usize job,usize index){#check(job==index && index==65535);return false;}
void didCancel(usize job){#check(job==65535);}
bool stopAt(usize job,usize index){#check(index<=job);return index!=job;}
isize gateEOF(i32 fd){#check(fd==3);return 0;}
isize gateError(i32 fd){#check(fd==3);return -5;}
isize gateData(i32 fd){#check(fd==3);return 1;}
isize noRead(i32 fd){#check(false);return 0;}
bool writerOnly(i32 fd){#check(fd==4);return true;}
void publishWork(usize state,usize flag){#check(state==8 && flag==1);}
void publishDone(usize state,usize flag){#check(state==8 && flag==2);}
usize takeWork(usize state){#check(state==8);return 1;}
usize takeDone(usize state){#check(state==8);return 2;}
isize noWire(isize fd,usize sending){#check(false);return -5;}
isize sendWire(isize fd,usize sending){#check(fd==9 && sending==1);return 1;}
isize readWire(isize fd,usize sending){#check(fd==9 && sending==0);return 1;}
isize eofWire(isize fd,usize sending){#check(fd==9 && sending==0);return 0;}
isize longWire(isize fd,usize sending){return 2;}
usize stopWire(isize fd,usize state,usize sending){#check(fd==9 && state==8);return sending;}
usize errorWire(isize fd,usize state,usize sending){#check(sending==1);return 2;}
usize staleWire(isize fd,usize state,usize sending){if(sending==0){return 2;}return 1;}
usize workWire(isize fd,usize state,usize sending){return 1;}
i32 testEndpoint(usize pair,usize side){#check(pair==8 && side<2);return 3+cast<i32>(side);}
i32 noEndpoint(usize pair,usize side){#check(false);return 0;}
i32 sameEndpoint(usize pair,usize side){return 3;}
isize forkOwner(){return 17;}
isize forkWorker(){return 0;}
isize forkDenied(){return -11;}
isize noFork(){#check(false);return -1;}
i32 noPrior(usize index){#check(false);return 0;}
i32 priorLink(usize index){#check(index<=1);if(index==0){return 0;}return 2;}
i32 staleLink(usize index){return 4;}
bool closeInherited(i32 fd){#check(fd==3 || fd==0 || fd==2);return true;}
bool failInherited(i32 fd){#check(fd==3 || fd==0);return fd==3;}
void noRemember(usize index,i32 owner,isize pid,usize total){#check(false);}
void didRemember(usize index,i32 owner,isize pid,usize total){
    #check(index==2 && owner==3 && pid==17 && total==3);
}
bool linkReady(usize index){#check(index==2);return true;}
bool linkLost(usize index){#check(index==2);return false;}
void noBind(usize index,i32 child){#check(false);}
void didBind(usize index,i32 child){#check(index==2 && child==4);}
void launchPolicy(){
    #check(launchWorker(16,16,8,badRead,noEndpoint,noFork,writerOnly,noPrior,noRemember,never,noBind)==0);
    #check(launchWorker(2,3,8,badRead,noEndpoint,noFork,writerOnly,noPrior,noRemember,never,noBind)==0);
    #check(launchWorker(2,2,0,badRead,noEndpoint,noFork,writerOnly,noPrior,noRemember,never,noBind)==0);
    #check(launchWorker(2,2,8,failedRead,noEndpoint,noFork,writerOnly,noPrior,noRemember,never,noBind)==0);
    #check(launchWorker(2,2,8,emptyRead,sameEndpoint,noFork,writerOnly,noPrior,noRemember,never,noBind)==0);
    #check(launchWorker(2,2,8,emptyRead,testEndpoint,forkDenied,closeGood,noPrior,noRemember,never,noBind)==0);
    #check(launchWorker(2,2,8,emptyRead,testEndpoint,forkOwner,failWriter,noPrior,didRemember,never,noBind)==0);
    #check(launchWorker(2,2,8,emptyRead,testEndpoint,forkOwner,writerOnly,noPrior,didRemember,linkLost,noBind)==0);
    #check(launchWorker(2,2,8,emptyRead,testEndpoint,forkOwner,writerOnly,noPrior,didRemember,linkReady,noBind)==1);
    #check(launchWorker(2,2,8,emptyRead,testEndpoint,forkWorker,failReader,noPrior,noRemember,never,noBind)==2);
    #check(launchWorker(2,2,8,emptyRead,testEndpoint,forkWorker,failInherited,priorLink,noRemember,never,noBind)==2);
    #check(launchWorker(2,2,8,emptyRead,testEndpoint,forkWorker,closeInherited,staleLink,noRemember,never,noBind)==2);
    #check(launchWorker(2,2,8,emptyRead,testEndpoint,forkWorker,closeInherited,priorLink,noRemember,never,didBind)==3);
}
void wirePolicy(){
    launchPolicy();
    #check(exchangeWorker(-1,8,0,1,badLink,forbidden,noWire)==2);
    #check(exchangeWorker(2147483648,8,0,1,badLink,forbidden,noWire)==2);
    #check(exchangeWorker(9,0,0,1,badLink,forbidden,noWire)==2);
    #check(exchangeWorker(9,8,2,1,badLink,forbidden,noWire)==2);
    #check(exchangeWorker(9,8,1,2,badLink,forbidden,noWire)==2);
    #check(exchangeWorker(9,8,0,1,publishWork,forbidden,sendWire)==1);
    #check(exchangeWorker(9,8,1,1,publishDone,forbidden,sendWire)==1);
    #check(exchangeWorker(9,8,0,0,badLink,takeDone,readWire)==1);
    #check(exchangeWorker(9,8,1,0,badLink,takeWork,readWire)==1);
    #check(exchangeWorker(9,8,0,0,badLink,takeWork,readWire)==2);
    #check(exchangeWorker(9,8,1,0,badLink,takeDone,readWire)==2);
    #check(exchangeWorker(9,8,0,0,badLink,takeDone,eofWire)==2);
    #check(exchangeWorker(9,8,1,0,badLink,forbidden,eofWire)==0);
    #check(exchangeWorker(9,8,1,1,publishDone,forbidden,longWire)==2);
    #check(serveWorker(9,8,stopWire,badAction)==0);
    #check(serveWorker(9,8,errorWire,badAction)==2);
    #check(serveWorker(9,8,staleWire,badAction)==2);
}
usize doneReport(usize records,usize slot,usize field){
    #check(records==8 && slot<2 && field<4);
    if(slot==0 && field==0){return 65535;}
    return 0;
}
usize lastReport(usize records,usize slot,usize field){
    if(slot==0 && field==0){return 65535;}
    if(slot==0 && field==1){return 4294967295;}
    if(records==9 && slot==0 && field==2){return 1;}
    return 0;
}
void onlyDone(usize ranks,usize slot,usize position){
    #check(ranks==16 && slot<2 && position==65536);
}
void lastRank(usize ranks,usize slot,usize position){
    #check(ranks==16 && slot<2 && position==65535+slot);
}
usize pickDone(usize ranks,usize width){#check(ranks==16 && width==2);return width;}
usize pickFirst(usize ranks,usize width){#check(ranks==16 && width==2);return 0;}
usize skipTake(usize records,usize slot,usize target){#check(false);return 0;}
usize takeLast(usize records,usize slot,usize target){
    #check(records==8 && slot==0 && target==24);
    return 4294967295;
}
usize noOrigin(usize base){#check(false);return 0;}
usize exactOrigin(usize base){#check(base==23);return 10;}
usize taggedReport(usize records,usize slot,usize field){
    if(slot!=0){return 0;}
    if(field==0){return 65535;}
    if(field==1){return 23*256+4;}
    if(field==2){return 1;}
    return records;
}
usize cancelAndTrap(usize records,usize slot,usize field){
    if(slot==0){
        if(field==1){return 4294967295;}
        return 0;
    }
    if(field==0){return 0;}
    if(field==1){return 23*256+4;}
    if(field==2){return 1;}
    return records;
}
usize takeTagged(usize records,usize slot,usize target){
    #check(records==10 && slot==0 && target==24);
    return 23*256+4;
}
void claimsPolicy(){
    #check(checkClaims(65536,2,65538,8,doneReport));
    #check(checkClaims(65536,2,2147549185,8,lastReport));
    #check(!checkClaims(65536,2,2147549184,8,lastReport));
    #check(!checkClaims(65536,2,2147549186,8,lastReport));
    #check(!checkClaims(2,2,2147483649,10,cancelAndTrap));
    #check(!checkClaims(65536,2,65537,8,lastReport));
    #check(!checkClaims(65536,2,2147549186,8,doneReport));
    #check(!checkClaims(65536,17,65538,8,doneReport));
    #check(!checkClaims(65536,2,65538,0,doneReport));
}
usize wideReport(usize records,usize slot,usize field){
    #check(slot<16 && field<4);
    if(field!=0){return 0;}
    if(slot==0){return 16;}
    if(records==1){return 0;}
    if(records==2 && slot==15){return 16;}
    return slot;
}
void wideRank(usize ranks,usize slot,usize position){
    #check(ranks==16 && slot<16 && position==65536);
}
usize widePick(usize ranks,usize width){#check(ranks==16 && width==16);return width;}
usize forgedStatus(usize count,usize width,usize claims,usize optional,usize records,usize ranks,usize target,
                   OutcomeBound bound,OutcomeWord wordAt,SetRank rankSlot,PickRank pickRank,TakeOutcome takeRank){
    #check(records==8);
    return target;
}
// A failed lane may stop inside a range. Successful lanes must finish
// their range, and no other lane can also report that range.
usize rangeReport(usize records,usize slot,usize field){
    if(field==1 && slot==0){return 4294967295;}
    if(field!=0){return 0;}
    if(slot==0){return 6;}
    return records;
}
bool cancelInRange(usize job,usize index){
    #check(job==255 && index>=2040 && index<=2044);
    return index!=2044;
}
void rangeCancelled(usize job){#check(job==255);}
void rangePolicy(){
    #check(!runClaims(2048,255,8,fakeClaim,cancelInRange,rangeCancelled));
    #check(runClaims(2048,256,8,fakeClaim,noInvoke,none));
    #check(runClaims(2049,257,8,fakeClaim,noInvoke,none));
    #check(runClaims(65536,2147483648,8,fakeClaim,noInvoke,none));
    #check(inspectBatch(65536,2,8194,0,8,16,24,8,checkClaims,auditOutcomes,noOrigin,doneReport,onlyDone,pickDone,skipTake)==0);
    #check(inspectBatch(65536,2,8193,0,8,16,24,8,checkClaims,auditOutcomes,noOrigin,doneReport,onlyDone,pickDone,skipTake)==2147483648);
    #check(inspectBatch(65536,2,8195,0,8,16,24,8,checkClaims,auditOutcomes,noOrigin,doneReport,onlyDone,pickDone,skipTake)==2147483648);
    #check(inspectBatch(65536,2,65538,0,8,16,24,8,checkClaims,auditOutcomes,noOrigin,doneReport,onlyDone,pickDone,skipTake)==2147483648);
    #check(inspectBatch(65536,2,65538,0,8,16,24,0,checkClaims,auditOutcomes,noOrigin,doneReport,onlyDone,pickDone,skipTake)==2147483648);
    #check(inspectBatch(65536,2,2147491841,1,8,16,24,8,checkClaims,auditOutcomes,noOrigin,lastReport,lastRank,pickFirst,takeLast)==4294967295);
    #check(inspectBatch(2048,2,2147483650,1,7,16,24,8,checkClaims,auditOutcomes,noOrigin,rangeReport,onlyDone,pickDone,skipTake)==2147483648);
    #check(inspectBatch(2048,2,2147483651,1,14,16,24,8,checkClaims,auditOutcomes,noOrigin,rangeReport,onlyDone,pickDone,skipTake)==2147483648);
}
void inspectionPolicy(){
    rangePolicy();
    #check(inspectBatch(65536,2,2147549185,0,10,16,24,1,checkClaims,auditOutcomes,exactOrigin,taggedReport,lastRank,pickFirst,takeTagged)==4);
    #check(inspectBatch(65536,2,2147549185,1,8,16,24,1,checkClaims,auditOutcomes,noOrigin,lastReport,lastRank,pickFirst,takeLast)==4294967295);
    #check(inspectBatch(65536,2,2147549185,0,8,16,4294967295,1,checkClaims,forgedStatus,noOrigin,lastReport,lastRank,pickFirst,skipTake)==2147483648);
    #check(inspectBatch(65536,2,65538,0,8,16,4294967296,1,checkClaims,forgedStatus,noOrigin,doneReport,onlyDone,pickDone,skipTake)==2147483648);
    #check(inspectBatch(65536,2,65538,0,8,16,4,1,checkClaims,forgedStatus,noOrigin,doneReport,onlyDone,pickDone,skipTake)==2147483648);
    // Idle slots share zero. The last slot cannot claim the first slot's positive index.
    #check(inspectBatch(17,16,33,0,1,16,24,1,checkClaims,auditOutcomes,noOrigin,wideReport,wideRank,widePick,skipTake)==0);
    #check(inspectBatch(17,16,33,0,3,16,24,1,checkClaims,auditOutcomes,noOrigin,wideReport,wideRank,widePick,skipTake)==0);
    #check(inspectBatch(17,16,33,0,2,16,24,1,checkClaims,forgedStatus,noOrigin,wideReport,wideRank,widePick,skipTake)==2147483648);
    #check(inspectBatch(17,16,32,0,1,16,24,1,checkClaims,forgedStatus,noOrigin,wideReport,wideRank,widePick,skipTake)==2147483648);
}
void auditPolicy(){
    claimsPolicy();
    inspectionPolicy();
    #check(auditOutcomes(65536,2,2147549185,0,10,16,24,exactOrigin,taggedReport,lastRank,pickFirst,takeTagged)==4);
    #check(auditOutcomes(65536,2,2147549185,0,11,16,24,exactOrigin,taggedReport,onlyDone,pickFirst,skipTake)==2147483648);
    #check(auditOutcomes(65536,2,65538,0,8,16,24,noOrigin,doneReport,onlyDone,pickDone,skipTake)==0);
    #check(auditOutcomes(65536,2,2147549185,1,8,16,24,noOrigin,lastReport,lastRank,pickFirst,takeLast)==4294967295);
    #check(auditOutcomes(65536,2,2147549185,1,9,16,24,noOrigin,lastReport,onlyDone,pickFirst,skipTake)==2147483648);
    #check(auditOutcomes(65536,2,2147549185,0,8,16,24,noOrigin,lastReport,onlyDone,pickFirst,skipTake)==2147483648);
    #check(auditOutcomes(65536,2,2147549183,1,8,16,24,noOrigin,lastReport,onlyDone,pickFirst,skipTake)==2147483648);
}
void workers(){
    auditPolicy();
    wirePolicy();
    #check(runSerial(0,0,noInvoke,none));
    #check(runSerial(2,2,stopAt,none));
    #check(!runSerial(65536,1,stopAt,checkOne));
    #check(runClaims(0,0,1,fakeClaim,noInvoke,none));
    #check(runClaims(65536,65536,1,fakeClaim,noInvoke,none));
    #check(runClaims(65536,2147483648,1,fakeClaim,noInvoke,none));
    #check(!runClaims(65536,65535,1,fakeClaim,cancelLast,didCancel));
    #check(awaitStart(1,3,4,closeGood,gateEOF,fakeClaim)==1);
    #check(awaitStart(0,3,4,closeGood,gateEOF,fakeClaim)==0);
    #check(awaitStart(2,3,4,closeGood,gateEOF,fakeClaim)==0);
    #check(awaitStart(1,3,4,failWriter,noRead,forbidden)==2);
    #check(awaitStart(1,3,4,failReader,gateEOF,forbidden)==2);
    #check(awaitStart(1,3,4,closeGood,gateError,forbidden)==2);
    #check(awaitStart(1,3,4,closeGood,gateData,forbidden)==2);
    usize maximum=18446744073709551615;
    #check(validBatchRanges(0,0,0,false,false));
    #check(validBatchRanges(65536,8,524296,false,false));
    #check(!validBatchRanges(65537,8,600000,false,false));
    #check(!validBatchRanges(maximum,8,16,false,true));
    #check(!validBatchRanges(1,0,8,true,false));
    #check(!validBatchRanges(1,8,0,false,true));
    #check(validBatchRanges(3,13,16,true,false));
    #check(!validBatchRanges(3,14,16,true,false));
    #check(validBatchRanges(3,16,13,false,true));
    #check(!validBatchRanges(3,16,14,false,true));
    #check(!validBatchRanges(1,13,24,false,true));
    #check(!validBatchRanges(1,24,13,true,false));
    #check(validBatchRanges(1,maximum-1,8,true,false));
    #check(!validBatchRanges(1,maximum,8,true,false));
    #check(!validBatchRanges(1,8,maximum-7,true,false));
}
void joins(){
    i32[1] status=[0];
    #check(!reapChild(0,view_mut(status,0,1),neverWait));
    #check(!reapChild(-1,view_mut(status,0,1),neverWait));
    #check(!reapChild(2147483648,view_mut(status,0,1),neverWait));
    #check(!reapChild(17,view_mut(status,0,0),neverWait));
    #check(reapChild(17,view_mut(status,0,1),cleanExit));
    #check(!reapChild(17,view_mut(status,0,1),noStatus));
    #check(!reapChild(17,view_mut(status,0,1),badExit));
    #check(!reapChild(17,view_mut(status,0,1),wrongPid));
    isize[17] ids=[90,90,90,90,90,90,90,90,90,90,90,90,90,90,90,90,90];
    #check(!isolatedTeam(view_mut(ids,0,0),7,3,4,neverStart,closeGood,closedGate,neverJoin));
    #check(!isolatedTeam(view_mut(ids,0,1),7,3,4,neverStart,closeGood,closedGate,neverJoin));
    #check(!isolatedTeam(view_mut(ids,0,17),7,3,4,neverStart,closeGood,closedGate,neverJoin));
    #check(!isolatedTeam(view_mut(ids,0,3),7,3,4,startPartial,closeGood,closedGate,firstJoined));
    #check(ids[0]==17 && ids[1]==90 && ids[2]==90);
    #check(isolatedTeam(view_mut(ids,0,3),7,3,4,startGood,closeGood,openGate,allJoined));
    #check(ids[0]==17 && ids[1]==18 && ids[2]==19 && ids[3]==90);
    #check(!isolatedTeam(view_mut(ids,0,3),7,3,4,startGood,failReader,closedGate,allJoined));
    #check(!isolatedTeam(view_mut(ids,0,3),7,3,4,startGood,failWriter,openGate,allJoined));
    #check(!isolatedTeam(view_mut(ids,0,3),7,3,4,startGood,closeGood,openGate,failJoin));
    #check(stopChild(3,17,closeGood,closeGood,firstJoined));
    #check(!stopChild(3,17,failReader,closeGood,firstJoined));
    #check(!stopChild(3,17,closeGood,failReader,firstJoined));
    #check(!stopChild(3,17,closeGood,closeGood,failJoin));
}
isize neverRun(usize frame,isize handle){#check(false);return 0;}
isize runCopy(usize frame,isize handle){#check(cast<isize>(frame)==handle);return 0;}
isize trapCopy(usize frame,isize handle){#check(frame==9 && handle==32);return 11;}
void commitCopy(usize frame,isize handle){#check(cast<isize>(frame)==handle);}
void discardCopy(usize frame,isize handle){#check(false);}
isize releaseZero(isize handle,usize bytes){#check(handle==0 && bytes==8);return -1;}
void exportStorage(){
    #check(stageExport(0,1,badRead,unexpected,neverRun,discardCopy)==-3);
    #check(stageExport(8,1048577,badRead,unexpected,neverRun,discardCopy)==-3);
    #check(stageExport(8,18446744073709551615,badRead,unexpected,neverRun,discardCopy)==-3);
    #check(stageExport(8,0,refused,unexpected,neverRun,discardCopy)==-2);
    #check(stageExport(8,0,nullMap,releaseZero,neverRun,discardCopy)==-2);
    #check(stageExport(8,0,echoMap,sameSize,runCopy,commitCopy)==0);
    #check(stageExport(8388608,1048576,echoMap,sameSize,runCopy,commitCopy)==0);
    #check(stageExport(9,4,echoMap,sameSize,trapCopy,discardCopy)==11);
    #check(stageExport(9,4,echoMap,failedDrop,trapCopy,discardCopy)==11);
}
void mappings(){
    usize maximum=18446744073709551615;
    #check(mapCells(1,0,false,0,echoMap,unexpected)==8);
    #check(mapCells(1055,0,false,0,echoMap,unexpected)==8440);
    #check(mapCells(1055,0,true,8440,badRead,sameSize)==1);
    #check(mapCells(1,1,false,0,echoMap,unexpected)==8);
    #check(mapCells(32,32,false,0,echoMap,unexpected)==256);
    #check(mapCells(1048608,32,false,0,echoMap,unexpected)==8388864);
    #check(mapCells(1048608,32,true,8388864,badRead,sameSize)==1);
    #check(mapCells(0,0,false,0,badRead,unexpected)==0);
    #check(mapCells(1056,0,false,0,badRead,unexpected)==0);
    #check(mapCells(1056,0,true,8192,badRead,unexpected)==0);
    #check(mapCells(31,32,false,0,badRead,unexpected)==0);
    #check(mapCells(33,33,true,8192,badRead,unexpected)==0);
    #check(mapCells(1048578,1,false,0,badRead,unexpected)==0);
    #check(mapCells(maximum,1,false,0,badRead,unexpected)==0);
    #check(mapCells(8,maximum,false,0,badRead,unexpected)==0);
    #check(mapCells(1,0,false,1,badRead,unexpected)==0);
    #check(mapCells(1,0,true,0,badRead,unexpected)==0);
    #check(mapCells(1,0,true,-1,badRead,unexpected)==0);
    #check(mapCells(1,0,false,0,refused,unexpected)==0);
    #check(mapCells(4,1,false,0,nullMap,unexpected)==0);
    #check(mapCells(1,0,true,8192,badRead,failedDrop)==0);
}
isize rollbackZero(isize handle,usize bytes){
    #check(handle==0 && bytes==8527872);return -1;
}
void startOne(usize item){#check(item==1);}
usize badHead(){#check(false);return 0;}
void takeOne(usize item,usize claimant,usize destination,usize words){
    #check(item==1 && claimant==0 && destination==8 && words==1);
}
void skipRoot(usize item,usize claimant,usize destination,usize words){#check(false);}
bool lastSlot(usize i,usize before,usize after){
    #check(i<8 && before==0 && after==512);return i==7;
}
bool noSlot(usize i,usize before,usize after){#check(false);return false;}
bool occupied(usize i,usize before,usize after){return false;}
bool retireLast(usize i,usize before,usize after){
    #check(i==7 && ((before==512 && after==1) || (before==1 && after==0)));
    return true;
}
void eraseLast(usize i){#check(i==7);}
isize spillMap(usize bytes){#check(bytes==512 || bytes==8440);return 16384;}
isize spillZero(isize handle,usize bytes){#check(handle==0 && bytes==512);return -1;}
isize spillDrop(isize handle,usize bytes){#check(handle==16384 && bytes==8440);return -12;}
void ownerPolicy(){
    #check(ownerStorage(512,0,0,8192,lastSlot,none,badRead,unexpected)==11776);
    #check(ownerStorage(512,1,11776,8192,retireLast,eraseLast,badRead,unexpected)==0);
    #check(ownerStorage(512,1,11776,8192,occupied,none,badRead,unexpected)==-1);
    #check(ownerStorage(512,1,11777,8192,noSlot,none,badRead,unexpected)==-1);
    #check(ownerStorage(512,0,0,8192,occupied,none,spillMap,unexpected)==16384);
    #check(ownerStorage(512,0,0,8192,occupied,none,nullMap,spillZero)==-1);
    #check(ownerStorage(512,0,0,8192,occupied,none,refused,unexpected)==-1);
    #check(ownerStorage(8440,0,0,8192,noSlot,none,spillMap,unexpected)==16384);
    #check(ownerStorage(8440,1,16384,8192,noSlot,none,badRead,spillDrop)==-12);
    #check(ownerStorage(8440,1,4096,8192,noSlot,none,badRead,unexpected)==-1);
    #check(ownerStorage(8440,1,8192,8192,noSlot,none,badRead,unexpected)==-1);
    #check(ownerStorage(8,1,-1,8192,noSlot,none,badRead,unexpected)==-1);
    #check(ownerStorage(8,0,1,8192,noSlot,none,badRead,unexpected)==-1);
    #check(ownerStorage(8,2,0,8192,noSlot,none,badRead,unexpected)==-1);
    #check(ownerStorage(0,0,0,8192,noSlot,none,badRead,unexpected)==-1);
    #check(ownerStorage(7,0,0,8192,noSlot,none,badRead,unexpected)==-1);
    #check(ownerStorage(8448,0,0,8192,noSlot,none,badRead,unexpected)==-1);
    #check(ownerStorage(8,0,0,9223372036854771712,noSlot,none,badRead,unexpected)==-1);
}
void rootsPolicy(){
    #check(reserveTask(8527872,testReserve,unexpected)==8192);
    #check(reserveTask(8527872,refused,unexpected)==-12);
    #check(reserveTask(8527872,nullMap,rollbackZero)==-1);
    #check(reserveTask(8527871,badRead,unexpected)==-1);
    #check(driveRoot(1,8,noItems,noItems,noItems,noItems,noItems,noItems,startOne,finalPoll,oneItem,takeOne));
    #check(!driveRoot(0,8,noItems,noItems,noItems,noItems,noItems,noItems,none,finalPoll,badHead,skipRoot));
    #check(!driveRoot(1,0,noItems,noItems,noItems,noItems,noItems,noItems,none,finalPoll,badHead,skipRoot));
    #check(!driveRoot(1,8,oneItem,noItems,noItems,noItems,noItems,noItems,none,finalPoll,badHead,skipRoot));
    #check(!driveRoot(1,8,noItems,oneItem,noItems,noItems,noItems,noItems,none,finalPoll,badHead,skipRoot));
    #check(!driveRoot(1,8,noItems,noItems,oneItem,noItems,noItems,noItems,none,finalPoll,badHead,skipRoot));
    #check(!driveRoot(1,8,noItems,noItems,noItems,oneItem,noItems,noItems,none,finalPoll,badHead,skipRoot));
    #check(!driveRoot(1,8,noItems,noItems,noItems,noItems,oneItem,noItems,none,finalPoll,badHead,skipRoot));
    #check(!driveRoot(1,8,noItems,noItems,noItems,noItems,noItems,oneItem,none,finalPoll,badHead,skipRoot));
    #check(!driveRoot(1,8,noItems,noItems,noItems,noItems,noItems,noItems,startOne,stopTwo,badHead,skipRoot));
    #check(!driveRoot(1,8,noItems,noItems,noItems,noItems,noItems,noItems,startOne,finalPoll,noItems,skipRoot));
}
void memory(){
    #check(acquireTask(testReserve,testProtect,unexpected)==8192);
    #check(acquireTask(refused,unexpected,unexpected)==0);
    #check(acquireTask(nullMap,unexpected,unexpected)==0);
    #check(acquireTask(testReserve,denied,testRelease)==0);
    #check(acquireTask(testReserve,denied,broken)==0);
    #check(!releaseTask(0,unexpected) && !releaseTask(-1,unexpected));
    #check(releaseTask(8192,testRelease) && !releaseTask(8192,broken));
    usize maximum=18446744073709551615;
    #check(chargeView(0,0,0,1)==1 && chargeView(1,1,0,8)==2);
    #check(chargeView(0,0,1048576,1)==1048577 && chargeView(0,0,1048577,1)==0);
    #check(chargeView(0,0,524288,2)==1048577 && chargeView(0,0,524289,2)==0);
    #check(chargeView(1048605,31,1,2)==1048608 && chargeView(1048605,31,1,3)==0);
    #check(chargeView(1048607,31,0,1)==1048608 && chargeView(1048608,32,0,1)==0);
    #check(chargeView(0,0,maximum,1)==0 && chargeView(0,0,1,maximum)==0);
    #check(chargeView(maximum,0,0,1)==0 && chargeView(0,maximum,0,1)==0);
    #check(chargeView(0,1,0,1)==0 && chargeView(0,0,1,0)==0);
}
usize keyAt(usize i){#check(i<16);if(i==2){return 9;}if(i==15){return 41;}return 0;}
isize locate(usize key){#check(key==9 || key==0);return 2;}
isize noRoom(usize key){#check(key==0);return -1;}
usize kindTwo(usize i){#check(i==2);return 2;}
usize invalidKind(usize i){return 3;}
isize twoFd(usize i){#check(i==2);return 9;}
void slotPublish(usize i,usize key,usize kind,isize fd,usize next){
    #check(i==2 && key==9223372036854775806 && kind==8 && fd==9 && next==9223372036854775807);
}
isize closeEither(isize key){#check(key==9 || key==41);if(key==9){return -4;}return -2;}
isize skipFirst(isize key){#check(key==9);return -4;}
isize queryFd(usize key,usize mask){
    if(key==9){#check(mask==59);return 3;}
    if(key==10){#check(mask==50);return 4;}
    #check(mask==4);if(key==11){return 5;}return -9;
}
isize observePair(isize fd,isize timer,bool writing,i32 delay){
    if(writing){#check(fd==4 && timer==5 && delay==60000);return 2;}
    #check(fd==3 && timer==-1);
    if(delay==3){return -4;}
    if(delay==4){return 1;}
    return 0;
}
isize makeSocket(usize kind,usize width){
    #check((kind==1 && width==16) || (kind==2 && width==28) ||
           (kind==16 && width==16) || (kind==32 && width==28));
    return 9;
}
isize noSocket(usize kind,usize width){return -24;}
isize beginSocket(isize fd,usize address,usize width){
    #check(fd==9 && address==11 && (width==16 || width==28));
    return 0;
}
isize pendingSocket(isize fd,usize address,usize width){return -115;}
isize strangeSocket(isize fd,usize address,usize width){return 1;}
isize giveSocket(isize fd,usize kind){
    #check(fd==9);
    if(kind==32){return -24;}
    return cast<isize>(kind)+1;
}
isize neverGive(isize fd,usize kind){#check(false);return -5;}
isize readySocket(isize fd){#check(fd==9);return 0;}
isize tcp4(usize domain,usize flags,usize protocol){
    #check(domain==2 && flags==526337 && protocol==6);
    return 0;
}
isize tcp6(usize domain,usize flags,usize protocol){
    #check(domain==10 && flags==526337 && protocol==6);
    return 9;
}
isize udp4(usize domain,usize flags,usize protocol){
    #check(domain==2 && flags==526338 && protocol==17);
    return 9;
}
isize udp6(usize domain,usize flags,usize protocol){
    #check(domain==10 && flags==526338 && protocol==17);
    return 9;
}
isize noDescriptor(usize domain,usize flags,usize protocol){return -24;}
isize denyDualStack(isize fd){#check(fd==9);return -92;}
isize brokenOption(isize fd){return 1;}
isize forShutdown(usize key,usize allow){
    #check(allow==2);
    if(key==1){return 0;}
    return -9;
}
isize finishStream(isize fd){#check(fd==0);return -107;}
isize takeTls(isize fd,usize kind){#check(kind==2 && fd==0);return 27;}
isize denyTls(isize fd,usize kind){#check(kind==2 && fd==0);return -24;}
isize dropTls(isize key){#check(key==27);return -4;}
usize newClient(isize key,usize role){#check(key==27 && role==1);return 41;}
usize newServer(isize key,usize role){#check(key==27 && role==0);return 43;}
usize outOfTls(isize key,usize role){#check(key==27 && role==1);return 0;}
usize skipTls(isize key,usize role){#check(false);return 0;}
bool bindTls(usize h,isize fd){#check((h==41 || h==43) && fd==0);return true;}
bool failBind(usize h,isize fd){#check(h==43 && fd==0);return false;}
bool skipBind(usize h,isize fd){#check(false);return false;}
bool verifyHost(usize h,usize flags){#check(h==41 && flags==34);return true;}
bool rejectHost(usize h,usize flags){#check(h==41 && flags==34);return false;}
bool skipHost(usize h,usize flags){#check(false);return false;}
void startTls(usize h){#check(h==43);}
void skipStart(usize h){#check(false);}
bool hasTls(usize args){#check(args==101);return true;}
bool denyFlag(usize args){#check(args==101);return false;}
bool noFlag(usize args){#check(false);return false;}
isize noMask(){#check(false);return -1;}
isize denyMask(){return -1;}
isize maskPipe(){return 0;}
i32 noInit(usize flags){#check(false);return 0;}
i32 initProvider(usize flags){#check(flags==128);return 1;}
i32 denyProvider(usize flags){#check(flags==128);return 2;}
bool versions(usize ctx,usize version,usize cache){
    #check((ctx==7 || ctx==9) && version==772 && cache==0);
    return true;
}
bool denyServer(usize ctx,usize version,usize cache){return ctx==7;}
bool noLimits(usize ctx,usize version,usize cache){#check(false);return false;}
i32 trustPath(usize ctx,usize path,usize mode){#check(ctx==7 && path==21 && mode==1);return 1;}
i32 keyPath(usize ctx,usize path,usize mode){#check(ctx==9 && path==23 && mode==1);return 1;}
i32 rejectFile(usize ctx,usize path,usize mode){return -1;}
i32 noTlsFile(usize ctx,usize path,usize mode){#check(false);return 0;}
i32 sendChain(usize ctx,usize path){#check(ctx==9 && path==22);return 1;}
i32 rejectChain(usize ctx,usize path){return 2;}
i32 ticketCount(usize ctx,usize n){#check(ctx==9 && n==0);return 1;}
i32 rejectTickets(usize ctx,usize n){return 0;}
i32 noTlsPair(usize ctx,usize n){#check(false);return 0;}
i32 keyMatches(usize ctx){#check(ctx==9);return 1;}
i32 wrongKey(usize ctx){return 0;}
usize caByte(usize path,usize offset){#check(offset==0);return path;}
i32 clientRoots(usize ctx,usize path,usize mode){#check(ctx==9 && path==65 && mode==3);return 1;}
i32 verifyBoth(usize ctx){#check(ctx==9);return 3;}
usize paramsOf(usize ctx){#check(ctx==9);return 10;}
usize missingParam(usize ctx){return 0;}
i32 bindSan(usize params,usize host,usize flags){#check(params==10 && host==12 && flags==34);return 1;}
i32 exactSan(usize params){#check(params==10);return 34;}
i32 allowCN(usize params){return 2;}
i32 enableCrl(usize params,usize flags){#check(params==10 && flags==12);return 1;}
usize currentCrl(usize params){#check(params==10);return 32780;}
usize onlyLeaf(usize params){return 4;}
usize bypassTime(usize params){return 2097164;}
usize forgedTime(usize params){return 14;}
usize noInspect(usize params){#check(false);return 0;}
void endpointPolicy(){
    #check(!tlsPeerRevocation(0,10,noInit,noTlsPair,noInspect));
    #check(!tlsPeerRevocation(9,0,noInit,noTlsPair,noInspect));
    #check(!tlsPeerRevocation(9,10,wrongKey,noTlsPair,noInspect));
    #check(!tlsPeerRevocation(9,10,keyMatches,rejectChain,noInspect));
    #check(!tlsPeerRevocation(9,10,keyMatches,enableCrl,onlyLeaf));
    #check(!tlsPeerRevocation(9,10,keyMatches,enableCrl,bypassTime));
    #check(!tlsPeerRevocation(9,10,keyMatches,enableCrl,forgedTime));
    #check(tlsPeerRevocation(9,10,keyMatches,enableCrl,currentCrl));
    #check(!tlsClientName(0,12,paramsOf,noTlsFile,noInit));
    #check(!tlsClientName(9,0,paramsOf,noTlsFile,noInit));
    #check(!tlsClientName(9,12,missingParam,noTlsFile,noInit));
    #check(!tlsClientName(9,12,paramsOf,rejectFile,noInit));
    #check(!tlsClientName(9,12,paramsOf,bindSan,allowCN));
    #check(tlsClientName(9,12,paramsOf,bindSan,exactSan));
    #check(tlsDialCredentials(0,0,21,22,23,caByte,noTlsPair,noTlsFile,noInit,noInit));
    #check(!tlsDialCredentials(0,9,21,22,23,caByte,noTlsPair,noTlsFile,noInit,noInit));
    #check(!tlsDialCredentials(0,0,45,22,23,caByte,noTlsPair,noTlsFile,noInit,noInit));
    #check(!tlsDialCredentials(0,0,21,45,23,caByte,noTlsPair,noTlsFile,noInit,noInit));
    #check(!tlsDialCredentials(0,0,21,22,0,caByte,noTlsPair,noTlsFile,noInit,noInit));
    #check(!tlsDialCredentials(1,0,21,22,23,caByte,noTlsPair,noTlsFile,noInit,noInit));
    #check(!tlsDialCredentials(1,9,21,22,23,caByte,noTlsPair,noTlsFile,noInit,wrongKey));
    #check(!tlsDialCredentials(1,9,21,22,23,caByte,rejectChain,noTlsFile,noInit,keyMatches));
    #check(!tlsDialCredentials(1,9,21,22,23,caByte,sendChain,rejectFile,noInit,keyMatches));
    #check(!tlsDialCredentials(1,9,21,22,23,caByte,sendChain,keyPath,wrongKey,keyMatches));
    #check(tlsDialCredentials(1,9,21,22,23,caByte,sendChain,keyPath,keyMatches,keyMatches));
    #check(tlsClientAuth(0,0,65,caByte,noTlsFile,noInit));
    #check(!tlsClientAuth(0,9,65,caByte,noTlsFile,noInit));
    #check(!tlsClientAuth(0,0,0,caByte,noTlsFile,noInit));
    #check(!tlsClientAuth(0,0,45,caByte,noTlsFile,noInit));
    #check(!tlsClientAuth(1,0,65,caByte,noTlsFile,noInit));
    #check(!tlsClientAuth(2,9,65,caByte,noTlsFile,noInit));
    #check(!tlsClientAuth(1,9,65,caByte,rejectFile,noInit));
    #check(!tlsClientAuth(1,9,65,caByte,clientRoots,keyMatches));
    #check(tlsClientAuth(1,9,65,caByte,clientRoots,verifyBoth));
    #check(!authorizeTls(4,101,noFlag,noMask,noInit));
    #check(!authorizeTls(6,101,noFlag,noMask,noInit));
    #check(!authorizeTls(5,0,noFlag,noMask,noInit));
    #check(!authorizeTls(5,101,denyFlag,noMask,noInit));
    #check(!authorizeTls(5,101,hasTls,denyMask,noInit));
    #check(!authorizeTls(5,101,hasTls,maskPipe,denyProvider));
    #check(authorizeTls(5,101,hasTls,maskPipe,initProvider));
    #check(!configureTls(0,9,21,22,23,noLimits,noTlsFile,noTlsPair,noTlsFile,noInit,noTlsPair));
    #check(!configureTls(7,0,21,22,23,noLimits,noTlsFile,noTlsPair,noTlsFile,noInit,noTlsPair));
    #check(!configureTls(7,7,21,22,23,noLimits,noTlsFile,noTlsPair,noTlsFile,noInit,noTlsPair));
    #check(!configureTls(7,9,0,22,23,noLimits,noTlsFile,noTlsPair,noTlsFile,noInit,noTlsPair));
    #check(!configureTls(7,9,21,22,23,denyServer,noTlsFile,noTlsPair,noTlsFile,noInit,noTlsPair));
    #check(!configureTls(7,9,21,22,23,versions,rejectFile,noTlsPair,noTlsFile,noInit,noTlsPair));
    #check(!configureTls(7,9,21,22,23,versions,trustPath,rejectChain,noTlsFile,noInit,noTlsPair));
    #check(!configureTls(7,9,21,22,23,versions,trustPath,sendChain,rejectFile,noInit,noTlsPair));
    #check(!configureTls(7,9,21,22,23,versions,trustPath,sendChain,keyPath,wrongKey,noTlsPair));
    #check(!configureTls(7,9,21,22,23,versions,trustPath,sendChain,keyPath,keyMatches,rejectTickets));
    #check(configureTls(7,9,21,22,23,versions,trustPath,sendChain,keyPath,keyMatches,ticketCount));
    #check(installSession(0,1,denyTls,skipTls,skipBind,skipHost,skipStart,forbiddenInput)==-24);
    #check(installSession(0,2,takeTls,skipTls,skipBind,skipHost,skipStart,dropTls)==-71);
    #check(installSession(0,1,takeTls,outOfTls,skipBind,skipHost,skipStart,dropTls)==-71);
    #check(installSession(0,0,takeTls,newServer,failBind,skipHost,skipStart,dropTls)==-71);
    #check(installSession(0,1,takeTls,newClient,bindTls,rejectHost,skipStart,dropTls)==-71);
    #check(installSession(0,1,takeTls,newClient,bindTls,verifyHost,skipStart,forbiddenInput)==27);
    #check(installSession(0,0,takeTls,newServer,bindTls,skipHost,startTls,forbiddenInput)==27);
    #check(createSocket(0,16,noDescriptor,forbiddenInput,forbiddenInput)==-22);
    #check(createSocket(1,17,noDescriptor,forbiddenInput,forbiddenInput)==-22);
    #check(createSocket(16,28,noDescriptor,forbiddenInput,forbiddenInput)==-22);
    #check(createSocket(32,16,noDescriptor,forbiddenInput,forbiddenInput)==-22);
    #check(createSocket(2,28,noDescriptor,forbiddenInput,forbiddenInput)==-24);
    #check(createSocket(1,16,tcp4,forbiddenInput,forbiddenInput)==0);
    #check(createSocket(2,28,tcp6,readySocket,forbiddenInput)==9);
    #check(createSocket(16,16,udp4,forbiddenInput,forbiddenInput)==9);
    #check(createSocket(32,28,udp6,readySocket,forbiddenInput)==9);
    #check(createSocket(1,28,tcp6,denyDualStack,fakeRelease)==-92);
    #check(createSocket(32,28,udp6,brokenOption,fakeRelease)==-5);
    #check(shutdownStream(0,forShutdown,forbiddenInput)==-9);
    #check(shutdownStream(1,forShutdown,finishStream)==-107);
    #check(startEndpoint(1,0,16,noSocket,beginSocket,forbiddenInput,neverGive,forbiddenInput)==-22);
    #check(startEndpoint(1,11,15,noSocket,beginSocket,forbiddenInput,neverGive,forbiddenInput)==-22);
    #check(startEndpoint(8,11,28,noSocket,beginSocket,forbiddenInput,neverGive,forbiddenInput)==-22);
    #check(startEndpoint(32,11,16,noSocket,beginSocket,forbiddenInput,neverGive,forbiddenInput)==-22);
    #check(startEndpoint(16,11,28,noSocket,beginSocket,forbiddenInput,neverGive,forbiddenInput)==-22);
    #check(startEndpoint(1,11,16,noSocket,beginSocket,forbiddenInput,neverGive,forbiddenInput)==-24);
    #check(startEndpoint(1,11,16,makeSocket,pendingSocket,forbiddenInput,neverGive,fakeRelease)==-115);
    #check(startEndpoint(1,11,16,makeSocket,beginSocket,fakeRelease,neverGive,fakeRelease)==-4);
    #check(startEndpoint(1,11,16,makeSocket,beginSocket,readySocket,giveSocket,forbiddenInput)==2);
    #check(startEndpoint(2,11,28,makeSocket,pendingSocket,forbiddenInput,giveSocket,forbiddenInput)==3);
    #check(startEndpoint(2,11,28,makeSocket,beginSocket,forbiddenInput,giveSocket,forbiddenInput)==3);
    #check(startEndpoint(2,11,28,makeSocket,strangeSocket,forbiddenInput,neverGive,fakeRelease)==-5);
    #check(startEndpoint(16,11,16,makeSocket,beginSocket,forbiddenInput,giveSocket,forbiddenInput)==17);
    #check(startEndpoint(32,11,28,makeSocket,beginSocket,forbiddenInput,giveSocket,forbiddenInput)==-24);
}
isize timerFd(){return 9;}
isize firstFd(){return 0;}
isize noTimer(){return -24;}
isize forbidTimer(){#check(false);return -5;}
isize oneMillisecond(isize fd,isize sec,isize ns){
    #check(fd==0 && sec==0 && ns==1000000);return 0;
}
isize almostSecond(isize fd,isize sec,isize ns){
    #check(fd==9 && sec==0 && ns==999000000);return -22;
}
isize oneSecond(isize fd,isize sec,isize ns){
    #check(fd==9 && sec==1 && ns==0);return 0;
}
isize fullMinute(isize fd,isize sec,isize ns){
    #check(fd==9 && sec==60 && ns==0);return 0;
}
isize unexpectedArm(isize fd,isize sec,isize ns){#check(false);return -5;}
isize badArmStatus(isize fd,isize sec,isize ns){return 1;}
isize firstTimer(isize fd,usize kind){#check(fd==0 && kind==4);return 1;}
isize fullTable(isize fd,usize kind){#check(fd==9 && kind==4);return -24;}
void timerPolicy(){
    #check(startTimer(-1,forbidTimer,unexpectedArm,neverGive,forbiddenInput)==-22);
    #check(startTimer(0,forbidTimer,unexpectedArm,neverGive,forbiddenInput)==-22);
    #check(startTimer(60001,forbidTimer,unexpectedArm,neverGive,forbiddenInput)==-22);
    #check(startTimer(1,noTimer,unexpectedArm,neverGive,forbiddenInput)==-24);
    #check(startTimer(1,firstFd,oneMillisecond,firstTimer,forbiddenInput)==1);
    #check(startTimer(999,timerFd,almostSecond,neverGive,fakeRelease)==-22);
    #check(startTimer(1000,timerFd,oneSecond,fullTable,forbiddenInput)==-24);
    #check(startTimer(60000,timerFd,fullMinute,giveSocket,forbiddenInput)==5);
    #check(startTimer(5,timerFd,badArmStatus,neverGive,fakeRelease)==-5);
}
isize packetKey(usize key,usize allow){
    if(key==4 && (allow==48 || allow==16)){return 7;}
    if(key==6 && (allow==48 || allow==32)){return 8;}
    return -9;
}
isize noLookup(usize key,usize allow){#check(false);return -9;}
isize packetName(isize fd,usize address){
    #check((fd==7 || fd==8) && address==10);
    return 0;
}
isize noName(isize fd,usize address){#check(false);return -5;}
isize missingName(isize fd,usize address){return -4;}
usize local4(usize slot){#check(slot==10 || slot==11);return 65538;}
usize local6(usize slot){#check(slot==10 || slot==11);return 65546;}
usize wrongPort(usize slot){if(slot==10){return 65538;}return 131074;}
usize onlyPeer(usize slot){#check(slot==10);return 65538;}
isize send4(isize fd,usize bytes,usize count,usize addr,usize width){
    #check(fd==7 && bytes==0 && count==0 && addr==10 && width==16);
    return 0;
}
isize send6(isize fd,usize bytes,usize count,usize addr,usize width){
    #check(fd==8 && bytes==20 && count==65507 && addr==10 && width==28);
    return -11;
}
isize noSend(isize fd,usize bytes,usize count,usize addr,usize width){#check(false);return -5;}
isize noReceive(isize fd,usize bytes,usize count,usize addr){#check(false);return -5;}
isize readPair(isize fd,usize bytes,usize count,usize addr){
    #check((fd==7 || fd==8) && bytes==20 && count<=3 && addr==11);
    return 2;
}
isize interrupted(isize fd,usize bytes,usize count,usize addr){return -4;}
void packetPolicy(){
    #check(transferPacket(1,0,0,20,65508,10,11,noLookup,noName,forbidden,noSend,noReceive)==-90);
    #check(transferPacket(0,4,4,20,1,10,10,noLookup,noName,forbidden,noSend,noReceive)==-22);
    #check(transferPacket(0,1,4,20,1,10,11,packetKey,noName,forbidden,noSend,noReceive)==-9);
    #check(transferPacket(1,4,6,20,1,10,11,packetKey,noName,forbidden,noSend,noReceive)==-97);
    #check(transferPacket(0,6,6,20,1,10,11,packetKey,missingName,forbidden,noSend,noReceive)==-4);
    #check(transferPacket(1,4,4,20,1,10,11,packetKey,packetName,local6,noSend,noReceive)==-13);
    #check(transferPacket(1,4,4,0,0,10,11,packetKey,packetName,local4,send4,noReceive)==0);
    #check(transferPacket(1,6,6,20,65507,10,11,packetKey,packetName,local6,send6,noReceive)==-11);
    #check(transferPacket(0,4,4,20,3,10,11,packetKey,packetName,onlyPeer,noSend,interrupted)==-4);
    #check(transferPacket(0,4,4,20,1,10,11,packetKey,packetName,wrongPort,noSend,readPair)==-13);
    #check(transferPacket(0,4,4,20,1,10,11,packetKey,packetName,local4,noSend,readPair)==-90);
    #check(transferPacket(0,6,6,20,3,10,11,packetKey,packetName,local6,noSend,readPair)==2);
}
isize streamKey(usize key,usize allow){
    if(key==1 && allow==1){return 3;}
    if(key==2 && allow==2){return 4;}
    if(key==2 && allow==10){return 4;}
    if(key==8 && allow==10){return 0;}
    return -9;
}
isize takePeer(isize fd,usize address){#check(fd==3 && address==20);return 9;}
isize busyPeer(isize fd,usize address){#check(fd==3 && address==20);return -11;}
bool allowPeer(usize address){#check(address==20);return true;}
bool denyPeer(usize address){#check(address==20);return false;}
isize acceptKey(isize fd){#check(fd==9);return 7;}
isize failedKey(isize fd){#check(fd==9);return -24;}
isize noTransfer(isize fd,usize bytes,usize count){#check(false);return -5;}
isize fileEnd(isize fd,usize bytes,usize count){#check(fd==0 && bytes==20 && count==65536);return 0;}
isize transferTwo(isize fd,usize bytes,usize count){#check(fd==4 && bytes==20);return 2;}
isize streamInterrupted(isize fd,usize bytes,usize count){return -4;}
isize streamBusy(isize fd,usize bytes,usize count){return -11;}
isize dialName(isize fd,usize address){#check(fd==3 && address==10);return 0;}
isize peerName(isize fd,usize address){#check(fd==4 && address==10);return 0;}
usize emptyPort(usize address){return 2;}
usize badFamily(usize address){return 65537;}
isize noDial(usize address,usize width){#check(false);return -5;}
isize dialFour(usize address,usize width){#check(address==10 && width==16);return 7;}
isize dialSix(usize address,usize width){#check(address==10 && width==28);return -24;}
isize noError(isize fd){#check(fd==4);return 0;}
isize optionError(isize fd){return -4;}
isize refusedError(isize fd){return 111;}
isize invalidError(isize fd){return 4096;}
usize noField(usize slot,usize field){#check(false);return 0;}
usize fieldAt(usize slot,usize field){
    if(field==0){
        if(slot==1){return 2;}
        if(slot==2){return 4295032834;}
        if(slot==3){return 65537;}
        if(slot<10){return 65538;}
        return 4294901770;
    }
    if(slot==4 || slot==5){
        #check(field==1);
        if(slot==4){return 33554559;}
        return 16777343;
    }
    #check(slot>=10 && field>=2 && field<=4);
    if(field==2){
        if(slot==11){return 1;}
        return 0;
    }
    if(field==3){
        #check(slot!=11);
        if(slot==12){return 0;}
        return 72057594037927936;
    }
    #check(slot!=11 && slot!=12);
    if(slot==13){return 1;}
    return 0;
}
void identityPolicy(){
    #check(endpointIdentity(0,16,noField)==0);
    #check(endpointIdentity(5,15,noField)==0);
    #check(endpointIdentity(10,29,noField)==0);
    #check(endpointIdentity(1,16,fieldAt)==0);
    #check(endpointIdentity(2,16,fieldAt)==0);
    #check(endpointIdentity(3,16,fieldAt)==0);
    #check(endpointIdentity(4,16,fieldAt)==0);
    #check(endpointIdentity(5,16,fieldAt)==65538);
    #check(endpointIdentity(5,28,fieldAt)==0);
    #check(endpointIdentity(10,16,fieldAt)==0);
    #check(endpointIdentity(10,28,fieldAt)==4294901770);
    #check(endpointIdentity(11,28,fieldAt)==0);
    #check(endpointIdentity(12,28,fieldAt)==0);
    #check(endpointIdentity(13,28,fieldAt)==0);
}
isize pairLookup(usize key,usize allow){
    #check(allow==2);
    if(key==4){return 4;}
    if(key==3){return 3;}
    return -9;
}
isize pairSuccess(isize fd,usize address){#check(address==10);return 0;}
isize pairError(isize fd,usize address){return 5;}
void streamPolicy(){
    #check(pairedStreams(4,3,0,noLookup,noName,noName,forbidden)==-22);
    #check(pairedStreams(4,1,10,pairLookup,noName,noName,forbidden)==-9);
    #check(pairedStreams(4,4,10,pairLookup,noName,noName,forbidden)==-13);
    #check(pairedStreams(4,3,10,pairLookup,missingName,noName,forbidden)==-4);
    #check(pairedStreams(4,3,10,pairLookup,pairError,noName,forbidden)==-5);
    #check(pairedStreams(4,3,10,pairLookup,peerName,noName,badFamily)==-13);
    #check(pairedStreams(4,3,10,pairLookup,peerName,noName,emptyPort)==-13);
    #check(pairedStreams(4,3,10,pairLookup,peerName,missingName,local4)==-4);
    #check(pairedStreams(4,3,10,pairLookup,peerName,pairError,local4)==-5);
    #check(pairedStreams(4,3,10,pairLookup,pairSuccess,dialName,local4)==-13);
    identityPolicy();
    #check(dialStream(1,0,noLookup,noName,forbidden,noDial)==-22);
    #check(dialStream(2,10,streamKey,noName,forbidden,noDial)==-9);
    #check(dialStream(1,10,streamKey,missingName,forbidden,noDial)==-4);
    #check(dialStream(1,10,streamKey,dialName,emptyPort,noDial)==-13);
    #check(dialStream(1,10,streamKey,dialName,badFamily,noDial)==-13);
    #check(dialStream(1,10,streamKey,dialName,local4,dialFour)==7);
    #check(dialStream(1,10,streamKey,dialName,local6,dialSix)==-24);
    #check(confirmStream(2,0,noLookup,forbiddenInput,noName,forbidden)==-22);
    #check(confirmStream(1,10,streamKey,forbiddenInput,noName,forbidden)==-9);
    #check(confirmStream(2,10,streamKey,optionError,noName,forbidden)==-4);
    #check(confirmStream(2,10,streamKey,refusedError,noName,forbidden)==-111);
    #check(confirmStream(2,10,streamKey,invalidError,noName,forbidden)==-5);
    #check(confirmStream(2,10,streamKey,noError,missingName,forbidden)==-4);
    #check(confirmStream(2,10,streamKey,noError,peerName,emptyPort)==-13);
    #check(confirmStream(2,10,streamKey,noError,peerName,badFamily)==-13);
    #check(confirmStream(2,10,streamKey,noError,peerName,local4)==0);
    #check(confirmStream(2,10,streamKey,noError,peerName,local6)==0);
    #check(acceptStream(1,0,noLookup,noName,never,forbiddenInput,forbiddenInput)==-22);
    #check(acceptStream(2,20,streamKey,noName,never,forbiddenInput,forbiddenInput)==-9);
    #check(acceptStream(1,20,streamKey,busyPeer,never,forbiddenInput,forbiddenInput)==-11);
    #check(acceptStream(1,20,streamKey,takePeer,denyPeer,forbiddenInput,fakeRelease)==-13);
    #check(acceptStream(1,20,streamKey,takePeer,allowPeer,failedKey,forbiddenInput)==-24);
    #check(acceptStream(1,20,streamKey,takePeer,allowPeer,acceptKey,forbiddenInput)==7);
    #check(streamTransfer(0,2,20,0,noLookup,noTransfer,noTransfer)==-22);
    #check(streamTransfer(1,2,20,65537,noLookup,noTransfer,noTransfer)==-22);
    #check(streamTransfer(2,2,20,1,noLookup,noTransfer,noTransfer)==-22);
    #check(streamTransfer(1,2,0,1,noLookup,noTransfer,noTransfer)==-22);
    #check(streamTransfer(0,1,20,1,streamKey,noTransfer,noTransfer)==-9);
    #check(streamTransfer(1,8,20,1,streamKey,noTransfer,noTransfer)==-9);
    #check(streamTransfer(0,8,20,65536,streamKey,fileEnd,noTransfer)==0);
    #check(streamTransfer(0,2,20,4,streamKey,transferTwo,noTransfer)==2);
    #check(streamTransfer(1,2,20,4,streamKey,noTransfer,transferTwo)==2);
    #check(streamTransfer(0,2,20,1,streamKey,transferTwo,noTransfer)==-5);
    #check(streamTransfer(1,2,20,1,streamKey,noTransfer,transferTwo)==-5);
    #check(streamTransfer(0,2,20,4,streamKey,streamInterrupted,noTransfer)==-4);
    #check(streamTransfer(1,2,20,4,streamKey,noTransfer,streamBusy)==-11);
}
void resourcePolicy(){
    streamPolicy();
    packetPolicy();
    timerPolicy();
    endpointPolicy();
    #check(findResource(41,keyAt)==15 && findResource(0,keyAt)==0 && findResource(8,keyAt)==-1);
    #check(installResource(9,8,9223372036854775806,locate,slotPublish,forbiddenInput)==9223372036854775806);
    #check(installResource(9,8,9223372036854775807,locate,slotPublish,fakeRelease)==-75);
    #check(installResource(9,8,0,locate,slotPublish,fakeRelease)==-75);
    #check(installResource(9,8,9,noRoom,slotPublish,fakeRelease)==-24);
    #check(installResource(-5,8,1,badRead,slotPublish,forbiddenInput)==-5);
    #check(accessResource(0,63,true,badRead,forbidden,badRead,none,forbiddenInput)==-9);
    #check(accessResource(9,63,false,locate,invalidKind,badRead,none,forbiddenInput)==-9);
    #check(accessResource(9,4,false,locate,kindTwo,badRead,none,forbiddenInput)==-9);
    #check(accessResource(9,50,false,locate,kindTwo,twoFd,none,forbiddenInput)==9);
    #check(accessResource(9,63,true,locate,kindTwo,twoFd,checkTwo,fakeRelease)==-4);
    #check(drainResources(keyAt,closeEither)==-4);
    #check(waitResource(10,11,1,60000,queryFd,observePair)==-125);
    #check(waitResource(10,12,1,0,queryFd,observePair)==-9);
    #check(waitResource(9,0,0,60001,queryFd,observePair)==-22);
    #check(waitResource(9,0,0,0,queryFd,observePair)==-11);
    #check(waitResource(9,0,0,1,queryFd,observePair)==-110);
    #check(waitResource(9,0,0,3,queryFd,observePair)==-4);
    #check(waitResource(9,0,0,4,queryFd,observePair)==0);
}
// The fake handles encode the expected next state plus one and the
// exact number of bytes allowed to reach the read destination.
void nextTls(usize slot,usize data,i32 state,usize prefix){
    #check(cast<usize>(state+1)==slot && prefix==data);
}
void noTls(usize slot,usize data,i32 state,usize prefix){#check(false);}
bool noStage(usize slot,usize data,usize count,bool retry){#check(false);return false;}
bool writeStage(usize slot,usize data,usize count,bool retry){
    #check(retry==(slot!=1) && data==0 && count==16384);
    return slot!=5;
}
i32 tlsOne(usize slot,usize count){return 1;}
i32 tlsZero(usize slot,usize count){return 0;}
i32 tlsAgain(usize slot,usize count){#check(count==16384);return -1;}
isize tlsWhy(usize slot,i32 rc){#check(rc==-1);return 3;}
isize tlsNever(usize slot,i32 rc){#check(false);return 0;}
isize tlsDenied(usize slot){return 2;}
isize tlsUnused(usize slot){#check(false);return 0;}
void tlsPolicy(){
    #check(dispatchTls(5,0,0,0,tlsOne,noTlsPair,noTlsPair,noTlsPair,tlsNever,tlsDenied,tlsOutcome,nextTls)==-71);
    #check(dispatchTls(0,1,1,8,noTlsPair,tlsOne,noTlsPair,noTlsPair,tlsNever,tlsUnused,tlsOutcome,nextTls)==1);
    #check(dispatchTls(3,0,2,16384,noTlsPair,noTlsPair,tlsAgain,noTlsPair,tlsWhy,tlsUnused,tlsOutcome,nextTls)==-115);
    #check(dispatchTls(4,0,3,0,noTlsPair,noTlsPair,noTlsPair,tlsZero,tlsNever,tlsUnused,tlsOutcome,nextTls)==-11);
    #check(dispatchTls(0,0,4,0,noTlsPair,noTlsPair,noTlsPair,noTlsPair,tlsNever,tlsUnused,tlsOutcome,noTls)==-22);
    #check(dispatchTls(0,0,1,0,noTlsPair,noTlsPair,noTlsPair,noTlsPair,tlsNever,tlsUnused,tlsOutcome,noTls)==-22);
    #check(dispatchTls(0,0,2,16385,noTlsPair,noTlsPair,noTlsPair,noTlsPair,tlsNever,tlsUnused,tlsOutcome,noTls)==-22);
    #check(dispatchTls(0,0,3,1,noTlsPair,noTlsPair,noTlsPair,noTlsPair,tlsNever,tlsUnused,tlsOutcome,noTls)==-22);
    #check(tlsRequest(1,0,0,0,0,0,noStage,noTls)==0);
    #check(tlsRequest(5,0,0,2,0,0,noStage,nextTls)==-71);
    #check(tlsRequest(5,0,4,3,0,0,noStage,nextTls)==-71);
    #check(tlsRequest(5,0,-1,0,0,0,noStage,nextTls)==-71);
    #check(tlsRequest(1,0,-1,2,16384,0,writeStage,noTls)==0);
    #check(tlsRequest(2,0,2,2,16384,16384,writeStage,noTls)==0);
    #check(tlsRequest(5,0,2,2,16384,16384,writeStage,nextTls)==-71);
    #check(tlsRequest(5,0,2,2,16383,16384,noStage,nextTls)==-71);
    #check(tlsRequest(5,0,1,2,16384,16384,noStage,nextTls)==-71);
    #check(tlsRequest(1,0,1,1,0,2,noStage,noTls)==-22);
    #check(tlsRequest(1,0,-1,2,16385,0,noStage,noTls)==-22);
    #check(tlsRequest(1,0,-1,2,18446744073709551615,0,noStage,noTls)==-22);
    #check(tlsOutcome(0,0,0,0,1,0,nextTls)==0);
    #check(tlsOutcome(5,0,0,0,1,2,nextTls)==-71);
    #check(tlsOutcome(5,0,0,0,1,3,nextTls)==-71);
    #check(tlsOutcome(1,0,0,0,-1,2,nextTls)==-11);
    #check(tlsOutcome(2,0,1,2,-1,3,nextTls)==-115);
    #check(tlsOutcome(3,0,2,2,-1,2,nextTls)==-11);
    #check(tlsOutcome(0,1,1,2,1,0,nextTls)==1);
    #check(tlsOutcome(0,0,2,2,1,0,nextTls)==1);
    #check(tlsOutcome(5,0,1,2,3,0,nextTls)==-71);
    #check(tlsOutcome(5,0,1,2,0,5,nextTls)==-71);
    #check(tlsOutcome(5,0,2,2,0,6,nextTls)==-71);
    #check(tlsOutcome(4,0,1,2,0,6,nextTls)==0);
    #check(tlsOutcome(4,0,3,0,0,0,nextTls)==-11);
    #check(tlsOutcome(5,0,3,0,1,0,nextTls)==0);
}
bool startBatch(usize frame,isize handle){#check(frame==8 && handle==304);return true;}
bool partialBatch(usize frame,isize handle){#check(frame==8 && handle==524552);return false;}
bool forbidStart(usize frame,isize handle){#check(false);return false;}
usize successfulBatch(usize frame,isize handle){#check(frame==8 && handle==304);return 0;}
usize failedBatch(usize frame,isize handle){#check(frame==8 && handle==304);return 4294967295;}
usize noOutcome(usize frame,isize handle){#check(false);return 0;}
void stageFive(usize frame,isize handle){#check(frame==8 && handle==304);}
isize dropZero(isize handle,usize bytes){#check(handle==0 && bytes==304);return 0;}
isize unmapError(isize handle,usize bytes){#check(handle==304 && bytes==304);return -1;}
void commitBytes(usize output,usize scratch,usize count,usize packed){
    #check(output==8 && scratch==16 && count==65536 && packed==1);
}
void noCommit(usize output,usize scratch,usize count,usize packed){#check(false);}
isize mapPool(usize bytes){#check(bytes==1048928);return 304;}
isize unmapPool(isize handle,usize bytes){#check(handle==304 && bytes==1048928);return 0;}
isize zeroPool(isize handle,usize bytes){#check(handle==0 && bytes==1048928);return -5;}
void installPool(isize handle){#check(handle==304);}
void noInstall(isize handle){#check(false);}
bool noGrowth(usize existing,usize width){#check(false);return false;}
bool partialGrowth(usize existing,usize width){#check(existing==0 && width==3);return false;}
bool firstGrowth(usize existing,usize width){#check(existing==0 && width==3);return true;}
bool reusePool(usize existing,usize width){#check(existing==16 && width==3);return true;}
bool failPool(usize width){#check(width==3);return false;}
bool startPool(usize width){#check(width==3);return true;}
void preparePool(usize frame,isize handle){#check(frame==8 && handle==304);}
void stagePool(usize frame,isize handle){#check(frame==8 && handle==304);}
void pooledPolicy(){
    #check(!pooledBatch(0,5,3,0,0,badRead,unexpected,noInstall,noGrowth,discardCopy,never,noOutcome,discardCopy));
    #check(!pooledBatch(8,5,6,0,0,badRead,unexpected,noInstall,noGrowth,discardCopy,never,noOutcome,discardCopy));
    #check(!pooledBatch(8,65537,3,0,0,badRead,unexpected,noInstall,noGrowth,discardCopy,never,noOutcome,discardCopy));
    #check(!pooledBatch(8,5,3,0,1,badRead,unexpected,noInstall,noGrowth,discardCopy,never,noOutcome,discardCopy));
    #check(!pooledBatch(8,5,3,304,17,badRead,unexpected,noInstall,noGrowth,discardCopy,never,noOutcome,discardCopy));
    #check(!pooledBatch(8,5,3,0,0,refused,unexpected,noInstall,noGrowth,discardCopy,never,noOutcome,discardCopy));
    #check(!pooledBatch(8,5,3,0,0,nullMap,zeroPool,noInstall,noGrowth,discardCopy,never,noOutcome,discardCopy));
    #check(!pooledBatch(8,5,3,0,0,mapPool,unexpected,installPool,partialGrowth,discardCopy,never,noOutcome,discardCopy));
    #check(!pooledBatch(8,5,3,0,0,mapPool,unexpected,installPool,firstGrowth,preparePool,failPool,noOutcome,discardCopy));
    #check(pooledBatch(8,5,3,0,0,mapPool,unexpected,installPool,firstGrowth,preparePool,startPool,successfulBatch,stagePool));
    #check(pooledBatch(8,5,3,304,16,badRead,unexpected,noInstall,reusePool,preparePool,startPool,failedBatch,discardCopy));
    #check(retirePool(0,0,badAction,never,unexpected));
    #check(!retirePool(0,1,badAction,never,unexpected));
    #check(!retirePool(-1,0,badAction,never,unexpected));
    #check(retirePool(304,0,idle,all,unmapPool));
    #check(retirePool(304,3,idle,startPool,unmapPool));
    #check(!retirePool(304,3,idle,startPool,failedDrop));
    #check(!retirePool(304,3,idle,failPool,unmapPool));
}
void rejectTrap(usize record,usize code,usize start,usize end){#check(false);}
void taggedTrap(usize record,usize code,usize start,usize end){
    #check(record==9 && code==260 && start==30 && end==34);
}
void noBatchTrap(usize code,usize low,usize high){#check(false);}
void mapTrap(usize code,usize low,usize high){
    #check(code==7 && low==50 && high==70);
}
void jobTrap(usize code,usize low,usize high){
    #check(code==4 && low==20 && high==30);
}
void publishWords(usize output,usize scratch,usize count,usize packed){
    #check(output==8 && scratch==48 && count==5 && packed==0);
}
void publishBytes(usize output,usize scratch,usize count,usize packed){
    #check(output==11 && scratch==16 && count==5 && packed==1);
}
void publicationPolicy(){
    #check(finishBatch(8,48,5,0,4,0,0,0,0,50,70,validBatchRanges,resolveBatch,publishWords,noBatchTrap)==5);
    #check(finishBatch(11,16,5,1,0,0,1,0,0,50,70,validBatchRanges,resolveBatch,publishBytes,noBatchTrap)==5);
    #check(finishBatch(8,48,5,0,3,4294967295,1,0,0,50,70,validBatchRanges,resolveBatch,noCommit,noBatchTrap)==3);
    #check(finishBatch(8,48,5,0,3,4,0,20,30,50,70,validBatchRanges,resolveBatch,noCommit,jobTrap)==65537);
    #check(finishBatch(8,40,5,0,4,0,0,0,0,50,70,validBatchRanges,resolveBatch,noCommit,mapTrap)==65538);
    #check(finishBatch(12,16,5,1,0,0,1,0,0,50,70,validBatchRanges,resolveBatch,noCommit,mapTrap)==65538);
    #check(finishBatch(8,49,5,0,0,0,0,0,0,50,70,validBatchRanges,resolveBatch,noCommit,mapTrap)==65538);
    #check(finishBatch(8,18446744073709551608,5,0,0,0,0,0,0,50,70,validBatchRanges,resolveBatch,noCommit,mapTrap)==65538);
    #check(finishBatch(8,48,5,0,0,4294967295,1,1,2,50,70,validBatchRanges,resolveBatch,noCommit,mapTrap)==65538);
    #check(finishBatch(8,48,5,0,0,0,2,0,0,50,70,validBatchRanges,resolveBatch,noCommit,mapTrap)==65538);
}
void batchPolicy(){
    publicationPolicy();
    #check(routeBatchTrap(0,260,30,34,yesInput,badAction,rejectTrap)==4);
    #check(routeBatchTrap(0,260,30,34,noInput,badAction,rejectTrap)==7);
    #check(routeBatchTrap(9,260,30,34,badInput,idle,taggedTrap)==256);
    pooledPolicy();
    #check(!isolatedBatch(0,5,3,badRead,unexpected,forbidStart,noOutcome,discardCopy));
    #check(!isolatedBatch(8,5,1,badRead,unexpected,forbidStart,noOutcome,discardCopy));
    #check(!isolatedBatch(8,5,6,badRead,unexpected,forbidStart,noOutcome,discardCopy));
    #check(!isolatedBatch(8,65537,16,badRead,unexpected,forbidStart,noOutcome,discardCopy));
    #check(!isolatedBatch(8,65536,17,badRead,unexpected,forbidStart,noOutcome,discardCopy));
    #check(!isolatedBatch(8,5,3,refused,unexpected,forbidStart,noOutcome,discardCopy));
    #check(!isolatedBatch(8,5,3,nullMap,dropZero,forbidStart,noOutcome,discardCopy));
    #check(!isolatedBatch(8,65536,16,echoMap,sameSize,partialBatch,noOutcome,discardCopy));
    #check(!isolatedBatch(8,5,3,echoMap,unmapError,startBatch,successfulBatch,stageFive));
    #check(isolatedBatch(8,5,3,echoMap,sameSize,startBatch,failedBatch,discardCopy));
    #check(isolatedBatch(8,5,3,echoMap,sameSize,startBatch,successfulBatch,stageFive));
    #check(resolveBatch(8,16,65536,1,0,0,commitBytes)==65536);
    #check(resolveBatch(8,16,65536,1,65535,4294967295,noCommit)==65535);
    #check(resolveBatch(8,16,5,0,3,4,noCommit)==65537);
    #check(resolveBatch(8,16,5,0,5,4294967295,noCommit)==65538);
    #check(resolveBatch(8,16,5,0,4,4294967294,noCommit)==65538);
    #check(resolveBatch(8,16,5,2,0,0,noCommit)==65538);
    #check(resolveBatch(8,16,0,0,0,0,noCommit)==65538);
    #check(resolveBatch(8,16,65537,0,0,0,noCommit)==65538);
}
isize noteWord(usize slot){
    if(slot==4096){return 128;}
    #check(slot>=4097 && slot<=4224);
    return cast<isize>(slot);
}
isize badNoteWord(usize slot){
    if(slot==4096){return 2;}
    if(slot==4097){return 257;}
    #check(slot==4098);return -1;
}
isize noNote(usize slot){#check(false);return 0;}
void noIssueReport(usize status,usize code,usize low,usize high){#check(false);}
void expectReport(usize status,usize code,usize low,usize high){
    #check(low==4294967295 && high==0);
    #check((status==1 && code==301) || (status==101 && code==2147483648));
}
void issuePolicy(){
    u8[128] detail=[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0];
    auto dst=view_mut(detail,0,128);
    #check(diagnosticNote(1,301,noteWord,dst)==128 && dst[0]==1 && dst[127]==128);
    #check(diagnosticNote(1,301,badNoteWord,dst)==0);
    #check(diagnosticNote(101,301,noNote,dst)==0 && diagnosticNote(1,303,noNote,dst)==0);
    #check(diagnosticNote(1,301,noNote,view_mut(detail,0,127))==0);
    #check(compilerFailure(0,0,0,131,0,bootFixture,noIssueReport)==2);
    #check(compilerFailure(10301,4294967295,0,128,4,bootFixture,expectReport)==1);
    #check(compilerFailure(-2147483648,4294967295,0,131,0,bootFixture,expectReport)==101);
    #check(compilerFailure(10301,0,0,128,5,bootFixture,noIssueReport)==1);
    #check(compilerFailure(10301,0,0,131,0,bootFixture,noIssueReport)==1);
    #check(compilerFailure(2147483648,0,0,0,0,bootFixture,noIssueReport)==2);
}
void numberPolicy(){
    u8[13] bytes=[77,0,0,0,0,0,0,0,0,0,0,0,88];
    auto dst=view_mut(bytes,0,13);
    #check(appendNumber(-2147483648,1,dst)==12 && dst[0]==77 && dst[12]==88);
    #check(dst[1]==45 && dst[2]==50 && dst[11]==56);
    #check(appendNumber(0,2,dst)==3 && dst[1]==45 && dst[2]==48 && dst[3]==49);
    #check(appendNumber(0,3,dst)==0 && dst[3]==49);
    #check(appendNumber(2147483648,0,dst)==0 && appendNumber(-2147483649,0,dst)==0);
    #check(appendNumber(1,18446744073709551615,dst)==0 && dst[0]==77);
    #check(appendNumber(0,0,view_mut(bytes,0,10))==0);
}
void linePolicy(){
    numberPolicy();
    issuePolicy();
    u8[36] buffer=[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0];
    auto line=view_mut(buffer,0,36);
    #check(diagnosticLine(101,0,0,0,line)==15);
    #check(line[21]==84 && line[22]==48 && line[25]==48 && line[30]==91);
    #check(line[31]==48 && line[32]==44 && line[33]==48 && line[34]==41 && line[35]==10);
    #check(diagnosticLine(1,9999,4294967295,4294967295,line)==33);
    #check(line[3]==69 && line[4]==57 && line[7]==57 && line[13]==52 && line[22]==53 && line[23]==44);
    #check(diagnosticLine(1,10000,0,0,line)==0);
    #check(diagnosticLine(2,1,0,0,line)==0);
    #check(diagnosticLine(101,1,0,4294967296,line)==0);
    #check(line[3]==69 && line[35]==10);
    #check(diagnosticLine(101,1,0,0,view_mut(buffer,0,35))==0);
}
void coreBudget(){
    usize maximum=18446744073709551615;
    // The two adjacent slices are outside both aligned reservations.
    #check(transformBudget(8,8,72,3,75,4,80)==1);
    #check(transformBudget(8,8,72,4,76,4,80)==0);
    #check(transformBudget(8,8,76,4,72,3,80)==1);
    // Keep exactly one frame cell with an empty destination, then
    // try to spend it on input or output. A zero-length slice may have any address.
    #check(transformBudget(8,8,72,7,maximum,0,80)==1);
    #check(transformBudget(8,8,72,8,maximum,0,80)==0);
    #check(transformBudget(8,8,72,7,79,1,80)==0);
    #check(transformBudget(8,8,72,7,0,maximum,80)==0);
    #check(transformBudget(8,8,maximum,0,maximum,0,72)==8);
    #check(transformBudget(8,8,80,0,80,1,72)==7);
    #check(transformBudget(8,8,80,1,80,0,72)==7);
    #check(transformBudget(8,8,72,1,73,1,68)==0);
    #check(transformBudget(8,8,71,2,75,1,80)==0);
    #check(transformBudget(8,8,72,2,73,1,80)==0);
    #check(transformBudget(8,8,72,2,79,2,80)==0);
    #check(transformBudget(8,8,maximum-3,3,maximum-7,4,72)==1);
    #check(transformBudget(8,8,maximum-3,3,maximum-6,4,72)==0);
    #check(transformBudget(8,8,maximum-1,1,0,0,72)==7);
    #check(transformBudget(8,8,maximum-1,2,0,0,72)==0);
    #check(transformBudget(8,8,0,0,maximum,1,72)==0);
    #check(transformBudget(8,8,0,0,0,0,maximum-3)==0);
    #check(transformBudget(maximum-7,8,0,0,0,0,72)==0);
    #check(transformBudget(8,1152921504606846975,0,0,0,0,4)==1152921504606846975);
    #check(transformBudget(8,1152921504606846976,0,0,0,0,4)==0);
    #check(transformBudget(8,8,8,maximum,16,maximum,72)==0);
}
i32 main(){
    linePolicy();
    coreBudget();
    batchPolicy();
    tlsPolicy();
    taskJoins();
    turns();
    exportRanges();
    exportStorage();
    resourcePolicy();
    queues();
    readerPolicy();
    rootsPolicy();
    ownerPolicy();
    memory();
    mappings();
    joins();
    workers();
    #check(teamWidth(0,0,0)==17 && teamWidth(0,0,17)==17);
    #check(teamWidth(0,0,1)==0 && teamWidth(1,1,16)==1);
    #check(teamWidth(9,9,1)==1 && teamWidth(3,3,5)==3);
    #check(teamWidth(65536,65536,16)==16 && teamWidth(65537,65537,16)==17);
    #check(teamWidth(4,3,3)==17 && teamWidth(4,4,18446744073709551615)==17);
    #check(growTeam(2,4,extra) && growTeam(4,2,never));
    #check(!growTeam(0,17,never) && !growTeam(17,4,never));
    #check(!growTeam(0,4,fail));
    #check(!dispatchTeam(1,never,never) && !dispatchTeam(17,never,never));
    #check(dispatchTeam(16,all,all));
    #check(!dispatchTeam(4,fail,never) && !dispatchTeam(4,all,fail));
    #check(stopTeam(0,never) && stopTeam(16,all));
    #check(!stopTeam(17,never) && !stopTeam(2,stopTwo));
    u8[64] records=[ZEROS];
    #check(firstFailure(view(records,0,64),outcome)==4);
    records[0]=7; records[16]=8; records[32]=2; records[48]=5;
    #check(firstFailure(view(records,0,64),outcome)==2);
    records[48]=1;
    #check(firstFailure(view(records,0,64),outcome)==3);
    return 42;
}
""".replace("ZEROS", ",".join(["0"] * 64))


def pair_equivalence(pack, source):
    """Compare the scheduled passes with ordered leftmost pair substitution."""
    table = source.split(b"PackedPairs irPairs() {", 1)[1].split(b"];", 1)[0]
    pairs = [int(word).to_bytes(2, "little") for word in re.findall(rb"[0-9]+", table)]
    assert len(pairs) == len(set(pairs)) == 128
    raw = [bytes([c]) for c in range(128)]
    for left, right in pairs:
        # Both operands must be available before this rule runs.
        raw.append(raw[left] + raw[right])
    samples = [raw[a] + raw[b] + raw[c] for a, b in pairs for other, c in pairs if b == other]
    samples.extend(symbol * 7 for symbol in raw[128:])
    samples.extend([b" " * n for n in (1, 2, 3, 4, 5, 191, 192, 193)])
    # Stress second-pass matches on both sides of protected operands.
    # b99999 uses tag 511 and each repeated operand encodes a zero delta.
    for symbol in raw[128:]:
        samples.extend([symbol + b"b99999b99999" + symbol,
                        symbol * 2 + b"x50176x50121" + symbol * 3])
    prefix = b"    //|"

    def block(data):
        assert data.endswith(b"\n")
        return prefix + data[:-1].replace(b"\n", b"\n" + prefix) + b"\n"

    def matches(data):
        # Keep the last 32 possible starts in each bucket. The reference
        # walks forward to index the data and prices suffixes independently.
        head, links = {}, []
        for i in range(len(data)-3):
            a, b, c, d = data[i:i+4]
            bucket = (257**3*a + 257**2*b + 257*c + d) % 65536
            links.append(head.get(bucket))
            head[bucket] = i
        size = len(data)
        costs = [0]*(size+1)
        steps = [None]*size
        for start in reversed(range(size)):
            best = costs[start+1]+1, -1, 0
            prev = links[start] if start < len(links) else None
            maximum = min(24, size-start)
            for _ in range(32):
                if prev is None or start-prev > 65025:
                    break
                length = maximum
                while length >= 4 and data[start:start+length] != data[prev:prev+length]:
                    length -= 1
                for n in range(4, length+1):
                    distance = start-prev
                    price = 2 if n <= 11 and distance <= 255 else 3
                    best = min(best, (price+costs[start+n], -n, distance))
                if length == maximum:
                    break
                prev = links[prev]
            costs[start], n, distance = best
            steps[start] = -n, distance
        out = bytearray([1])
        i = 0
        while i < size:
            n, distance = steps[i]
            if n == 1:
                out.append(data[i])
            elif n <= 11 and distance <= 255:
                out.extend((n-2, distance))
            else:
                hi, lo = divmod(distance-1, 255)
                out.extend((n+7, hi+1, lo+1))
            i += n
        assert len(out) == costs[0]+1
        return bytes(out)

    def expand(data):
        assert data[0] == 1 and 0 not in data
        window = bytearray()
        stream = iter(data[1:])
        for code in stream:
            if 2 <= code <= 9 or 11 <= code <= 31:
                if code < 10:
                    length, back = code + 2, next(stream)
                else:
                    length, back = code - 7, 255*(next(stream)-1) + next(stream)
                assert 1 <= back <= len(window)
                for _ in range(length):
                    window.append(window[-back])
            else:
                assert code == 10 or code >= 32
                window.append(code)
        decoded = bytearray()
        prior = 0
        symbols = iter(window)
        for code in symbols:
            if code != 127:
                decoded.extend(raw[code])
                continue
            op = next(symbols) - 32
            assert 0 <= op < 224
            if op < 220:
                kind, delta = divmod(op, 110)
                value = prior + delta - 55
            else:
                kind, high = divmod(op - 220, 2)
                mid, low = next(symbols) - 32, next(symbols) - 32
                assert min(mid, low) >= 0
                value = (high * 224 + mid) * 224 + low
            assert 100 <= value <= 99999
            decoded.extend((b"x", b"b")[kind] + str(value).encode())
            prior = value
        return bytes(decoded)

    def substitute(data):
        for code, pair in enumerate(pairs, 128):
            assert 127 not in pair
            data = data.replace(pair, bytes([code]))
        return data

    def labels(data):
        # Substitute pairs independently in each gap between operands.
        out = bytearray()
        prior = cursor = 0
        for item in re.finditer(rb"([xb])([1-9][0-9]{2,4})", data):
            out.extend(substitute(data[cursor:item.start()]))
            kind = int(item[1] == b"b")
            value = int(item[2])
            diff = value - prior
            if -55 <= diff <= 54:
                out.extend((127, 32 + kind*110 + diff + 55))
            else:
                top, lower = divmod(value, 224*224)
                mid, low = divmod(lower, 224)
                out.extend((127, 252 + kind*2 + top, mid+32, low+32))
            cursor, prior = item.end(), value
        out.extend(substitute(data[cursor:]))
        return bytes(out)

    def canonical(data):
        result = block(data)
        data = labels(data)
        data = matches(data)
        assert block(expand(data)) == result
        # Round to four-word units, then express their count in base
        # three. This oracle does not use the packer's byte thresholds.
        data += bytes(-len(data) % 32)
        chunks, tail = divmod(len(data)//32, 9)
        middle, small = divmod(tail, 3)
        words = iter(struct.iter_unpack("<Q", data))
        for op, count, width in ((b"Wide", chunks, 36), (b"Blob", middle, 12), (b"Tail", small, 4)):
            for _ in range(count):
                line = b",".join(str(next(words)[0]).encode() for _ in range(width))
                result += b"    ir" + op + b"(" + line + b");\n"
        assert next(words, None) is None
        return result

    # Independent blocks exercise scratch reuse, newline pairs, the last
    # possible read, and both exact and padded output records at each width.
    sep = b"// next block\n"
    inputs = [b"\n", b"~"*95+b"\n", b"~"*96+b"\n", b"\n".join(samples)+b"\n",
              b"i32 "*65535 + b"   \n", b"end\n"]
    # Largest short deltas in both directions, the adjacent escapes,
    # absolute high-digit transition and resets across output records.
    labels_case = b"%x100 b154 x099 b0999 b209 x154 x098 x98 x100000 b99999 x50175 b50176 b50120 x50065\n"
    assert labels(b"x100b154b209x154x098") == (
        bytes([127, 252, 32, 132, 127, 251, 127, 254, 32, 241, 127, 32])
        + substitute(b"x098"))
    for offset in (31, 32, 33, 63, 64, 65, 92, 93, 94, 95, 96, 255, 256, 257, 287, 288, 289):
        lead = bytes(range(33, 33+min(94, offset))) + b"!"*max(0, offset-94)
        inputs.append(lead + labels_case*7)
    # The longest representable back-reference and the first
    # disallowed distance. Repetition crosses a complete ring wrap.
    for distance in (255, 256, 65025, 65026):
        inputs.append(b"~|{}" + b"!"*(distance-4) + b"~|{}\n")
    # Force the escape and all three operands across the call boundary.
    for count in (93, 94, 95):
        for target in (b"x99999", b"b50176"):
            prefix_bytes = b"".join(b"!" + bytes([i]) for i in range(33, 81))[:count]
            labels_encoded = matches(labels(prefix_bytes + target + b"\n"))
            assert labels_encoded[count+1] == 127, labels_encoded
            inputs.append(prefix_bytes + target + b"\n")
    # The closest occurrence need not be the best copy. A literal
    # can expose a longer overlapping copy one position later.
    older = b"~|{}!^%$[]<*~|{}!8??~|{}!^%$[]<\n"
    overlap = b"!!!!#!!!!!!!\n"
    assert labels(older) == older and matches(older).endswith(b"\x09\x14\n")
    assert labels(overlap) == overlap and matches(overlap) == b"\x01!!!!#!\x04\x01\n"
    inputs.extend((older, overlap))
    # All eight short opcodes, both distance forms at the boundary,
    # the transition back to a long length and overlapping copies.
    for n in range(4, 13):
        for distance in (255, 256):
            token = b"~|{}!^%$[]<>"[:n]
            data = token + b"?"*(distance-n) + token + b"\n"
            expected = (bytes((n-2, 255)) if distance == 255 and n <= 11 else
                        bytes((n+7, 1 + (distance-1)//255, 1 + (distance-1)%255)))
            assert matches(data).endswith(expected + b"\n")
            inputs.append(data)
        inputs.append(b"!"*(n+1) + b"\n")
    inputs.append(b"!"*262143 + b"\n")
    # Check every packed word in the installed source independently.
    seed = (ROOT / "compiler/seed.c100").read_bytes()
    calls = rb"((?:    ir(?:Wide|Blob|Tail)\([0-9,]+\);\n)+)"
    blocks = re.findall(rb"((?:^    //\|[^\n]*\n)+)" + calls, seed, re.M)
    def unmirror(text):
        data = bytearray()
        i = 0
        while i < len(text):
            byte = text[i]
            i += 1
            if byte != 126:
                data.append(byte)
            elif text[i] == 126:
                data.append(byte)
                i += 1
            else:
                a, b, length = text[i:i+3]
                assert 58 <= min(a,b,length) and max(a,b,length) <= 121
                i += 3
                distance = 64*(a-58)+(b-58)+1
                assert distance <= len(data)
                for _ in range(length-58+5):
                    assert data[-distance] != 10
                    data.append(data[-distance])
        assert data.endswith(b"\n") and len(data) <= 262144
        return bytes(data)

    marker = rb"^    /\*~\n(.*?)^    \|\*/\n"
    grouped = [(unmirror(text), body) for text, body in re.findall(marker + calls, seed, re.M | re.S)]
    expanded = re.sub(marker, lambda m: b"    /*|\n" + unmirror(m[1]) + b"    |*/\n", seed, flags=re.M | re.S)
    assert command([pack, "--tokens"], seed) == expanded
    assert len(seed) < len(expanded)
    # Both the inspected representation and the adjacent words must
    # round-trip. Damaging either one is a stale source, never a repair.
    pos = seed.index(b"    /*~\n") + 8
    assert seed[pos:pos+6] == b"define"
    assert command([pack, "--check"], seed[:pos]+b"D"+seed[pos+1:], 1) == b""
    assert command([pack, "--check"], seed[:pos]+b"~:::"+seed[pos:], 2) == b""
    assert blocks and grouped
    assert len(grouped) == len(re.findall(rb"^    //\+[a-z]{4}\n", seed, re.M))
    for name in (b"irWide(", b"irBlob(", b"irTail("):
        assert sum(body.count(name) for _, body in blocks + grouped) == seed.count(b"    " + name) > 0
    for lines, body in blocks + [(block(raw_text), body) for raw_text, body in grouped]:
        encoded = b"".join(int(n).to_bytes(8, "little") for n in re.findall(rb"[0-9]+", body))
        plain = expand(encoded.rstrip(b"\0"))
        assert block(plain) == lines
        assert canonical(plain) == lines + body
    # A wrong width, even on a correctly padded value, is stale.
    for name, wrong in ((b"irWide(", b"irBlob("), (b"irBlob(", b"irTail("), (b"irTail(", b"irWide(")):
        call = next(line for line in seed.splitlines(keepends=True) if line.startswith(b"    " + name))
        assert command([pack, "--check"], seed.replace(call, call.replace(name, wrong), 1), 1) == b""
        assert command([pack], call, 2) == b""
    opening, closing = b"    /*|\n", b"    |*/\n"
    short = b"    /*~\n"
    # Distance one overlaps the match. Check both ends of the copy
    # limits and an escaped tilde. Validate even in review mode.
    for text in (b"~~\n", b"a~:::\n", b"z~::y\n", b"ABCDE\n" + b"?"*4090 + b"~yy:\n"):
        plain = unmirror(text)
        packed = command([pack], short+text+closing)
        assert command([pack, "--check"], packed) == b""
        assert command([pack, "--tokens"], packed) == opening+plain+closing+canonical(plain)[len(block(plain)):]
    for text in (b"", b"~:::\n", b"~\n", b"~", b"x~::z\n", b"x~9::\n",
                 b"a\n~:::\n", b"a~::;\n*/\n", b"/*\n", b"!~::y"*3800+b"\n"):
        for mode in ([], ["--check"], ["--tokens"]):
            assert command([pack, *mode], short+text+closing, 2) == b""
    for text in (b"\n", b"ret void\n\n", b"!"*262143 + b"\n"):
        source_block = opening + text + closing
        packed = source_block + canonical(text)[len(block(text)):]
        assert command([pack], source_block) == packed
        assert command([pack], packed) == packed
        assert command([pack, "--check"], packed) == b""
        assert command([pack, "--check"], re.sub(rb"(    ir(?:Blob|Wide|Tail)\()", rb"\g<1>0,", packed, count=1), 1) == b""
    for broken in (opening, opening + closing, opening[:-1] + b"x\n" + closing,
                   opening + b"x\n" + closing[:-1], opening + b"x" + closing,
                   opening + b"!"*262144 + b"\n" + closing,
                   opening + b"\t\n" + closing, opening + b"x\x7f\n" + closing,
                   opening + b"a*/b\n" + closing, opening + b"/*\n" + closing):
        assert command([pack], broken, 2) == b""
        assert command([pack, "--check"], broken, 2) == b""
    expected = sep.join(map(canonical, inputs))
    assert command([pack], sep.join(map(block, inputs))) == expected
    assert command([pack], expected) == expected
    for invalid in (b"x"*262144 + b"\n", b"x\x7f\n", b"\x80\n", b"\t\n"):
        assert command([pack], block(invalid), 2) == b""


def ticket_policy(folder, stream, tools):
    """Exercise checked waits and reusable team lifetime without kernel timing."""
    source = (ROOT / "tools/pack-ir.c100").read_bytes()
    start = source.index(b"type TicketLoad =")
    end = source.index(b"type FrameGrant =", start)
    reports = source[source.index(b"#pure usize ticketRecord("):source.index(b"type CheckCounters =")]
    callbacks = b"".join(line for line in source.splitlines(keepends=True)
                         if line.startswith((b"type WorkerStep =", b"type NotifyInput =", b"type SetTask =",
                                             b"type WipeSlot =", b"type SwapSlot =")))
    probe = source[source.index(b"isize probeTicket("):source.index(b"bool threadTaskOptions(")]
    fixture = b"module tickets;\n" + callbacks + source[start:end] + reports + b"type PollInput = fn(isize timeout)->isize;\n" + probe + b"""
isize bothReady(isize delay){#check(delay==0);return 1;}
isize idleReady(isize delay){#check(delay==1);return 1;}
isize badPoll(isize delay){#check(false);return -1;}
isize noReady(isize delay){#check(delay==0);return 0;}
isize failPoll(isize delay){return -5;}
isize interruptPoll(isize delay){return -4;}
isize failSleep(usize h,isize word){#check(h==17 && word==1);return -5;}
isize stillLive(usize h){#check(h==17);return 81;}
isize ended(usize h){#check(h==17);return 0;}
isize acknowledged(usize h){#check(h==17);return 1;}
isize badLoad(usize h){#check(false);return 0;}
isize badWait(usize h,isize word){#check(false);return 0;}
isize timedOut(usize h,isize word){#check(h==17 && word==81);return -110;}
isize ioError(usize h,isize word){#check(h==17 && word==81);return -5;}
isize mapArena(usize n){#check(n==268435456);return 4096;}
isize failed(usize n){#check(n==268435456);return -12;}
isize zeroBase(usize n){#check(n==268435456);return 0;}
isize dropZero(usize p,usize n){#check(p==0 && n==268435456);return -1;}
isize unmap(usize p,usize n){#check(p==4096 && n==268435456);return 0;}
isize badUnmap(usize p,usize n){#check(false);return 0;}
void keepArena(usize p,usize n){#check(p==4096 && n==268435456);}
void badPair(usize p,usize n){#check(false);}
isize first(usize i){#check(i==0);return 17;}
isize last(usize i){#check(i==15);return 17;}
isize noClone(usize i){#check(i==3);return -11;}
void countOne(usize n){#check(n==1);}
void countAll(usize n){#check(n==16);}
void badCount(usize n){#check(false);}
isize idle(usize h){#check(h==17);return 2;}
void post(usize h,usize state){#check(h==17 && state==3);}
bool yes(usize h){#check(h==17);return true;}
bool no(usize h){#check(h==17);return false;}
bool badStep(usize h){#check(false);return false;}
void badAction(){#check(false);}
void clearArena(){}
void announce(usize h,usize state){#check(h==17 && state==2);}
void resetRecord(usize h){#check(h==17);}
bool claim(usize h,usize before,usize after){#check(h==17 && before==2 && after==1);return true;}
bool stale(usize h,usize before,usize after){#check(h==17 && before==2 && after==1);return false;}
bool badSwap(usize h,usize before,usize after){#check(false);return false;}
isize stopNow(usize h,isize word){#check(h==17 && word==2);return 3;}
isize workNow(usize h,isize word){#check(h==17 && word==2);return 1;}
isize invalid(usize h,isize word){#check(h==17 && word==2);return 0;}
isize waitError(usize h,isize word){#check(h==17);return -1;}
isize idleNow(usize h,isize word){#check(h==17 && word==1);return 2;}
isize staleNow(usize h,isize word){#check(h==17 && word==1);return 3;}
isize gateOpen(){return 1;}
isize gateClosed(){return 0;}
isize gateAbort(){return 2;}
isize gateError(){return -1;}
isize firstStack(usize p,usize n){#check(p==8392704 && n==8388608);return 0;}
isize lastStack(usize p,usize n){#check(p==260050944 && n==8388608);return 0;}
isize noStack(usize p,usize n){#check(p==8392704 && n==8388608);return -12;}
isize firstClone(usize h,usize token,usize i){#check(h==16781280 && token==55 && i==0);return 83;}
isize lastClone(usize h,usize token,usize i){#check(h==268439520 && token==0 && i==15);return 84;}
isize failedClone(usize h,usize token,usize i){#check(h==16781280);return -11;}
isize zeroClone(usize h,usize token,usize i){#check(h==16781280);return 0;}
isize badClone(usize h,usize token,usize i){#check(false);return 0;}
void bindTeam(usize base,usize n,usize claims){#check(base==4096 && n==268435456 && claims==871);}
void badBind(usize base,usize n,usize claims){#check(false);}
bool runTeam(usize token,usize width){#check(token==55 && width==16);return true;}
bool failTeam(usize token,usize width){#check(token==55 && width==16);return false;}
bool badTeam(usize token,usize width){#check(false);return false;}
isize failDrop(usize base,usize n){#check(base==4096 && n==268435456);return -12;}
isize mapTwo(usize n){#check(n==33554432);return 8192;}
void bindTwo(usize base,usize n,usize claims){#check(base==8192 && n==33554432 && claims==92);}
bool runTwo(usize token,usize width){#check(token==21 && width==2);return true;}
isize dropTwo(usize base,usize n){#check(base==8192 && n==33554432);return 0;}
i32 main(){
    #check(joinTicket(17,ended,acknowledged,badWait,badLoad));
    #check(!joinTicket(17,ended,ended,badWait,badLoad));
    #check(!joinTicket(17,ended,stillLive,badWait,badLoad));
    #check(!joinTicket(17,stillLive,badLoad,ioError,ended));
    #check(!joinTicket(17,stillLive,badLoad,timedOut,ended));
    #check(probeTicket(0,0,0,0,badLoad,badLoad,badWait,badPoll)== -1);
    #check(probeTicket(17,2,0,0,badLoad,badLoad,badWait,badPoll)== -1);
    #check(probeTicket(17,1,0,2,badLoad,badLoad,badWait,badPoll)== -1);
    #check(probeTicket(17,1,2,0,badLoad,badLoad,badWait,badPoll)== -1);
    #check(probeTicket(17,1,0,1,acknowledged,stillLive,badWait,noReady)==0);
    #check(probeTicket(17,1,0,0,acknowledged,stillLive,badWait,badPoll)==0);
    #check(probeTicket(17,0,-1,0,idle,stillLive,badWait,badPoll)==1);
    #check(probeTicket(17,1,-1,1,idle,stillLive,badWait,bothReady)==3);
    #check(probeTicket(17,1,-1,1,acknowledged,stillLive,badWait,idleReady)==2);
    #check(probeTicket(17,1,-1,1,acknowledged,stillLive,badWait,interruptPoll)== -4);
    #check(probeTicket(17,1,-1,1,acknowledged,stillLive,badWait,failPoll)== -1);
    #check(probeTicket(17,1,-1,0,acknowledged,stillLive,failSleep,badPoll)== -1);
    #check(probeTicket(17,1,0,1,idle,ended,badWait,badPoll)== -1);
    #check(probeTicket(17,0,0,1,acknowledged,stillLive,badWait,badPoll)== -1);
    #check(waitTicket(17,2,stillLive,badLoad,badWait)==81);
    #check(waitTicket(17,81,stillLive,ended,badWait)== -1);
    #check(waitTicket(17,81,stillLive,stillLive,ioError)== -1);
    #check(addTicket(0,mapArena,badUnmap,keepArena,first,countOne,idle));
    #check(!addTicket(0,failed,badUnmap,badPair,badLoad,badCount,badLoad));
    #check(!addTicket(0,zeroBase,dropZero,badPair,badLoad,badCount,badLoad));
    #check(!addTicket(3,badLoad,badUnmap,badPair,noClone,badCount,badLoad));
    #check(addTicket(15,badLoad,badUnmap,badPair,last,countAll,idle));
    #check(!addTicket(15,badLoad,badUnmap,badPair,last,countAll,ended));
    #check(!addTicket(16,badLoad,badUnmap,badPair,badLoad,badCount,badLoad));
    #check(!stopTicket(17,ended,badLoad,badAction,badPair,badStep,badStep));
    #check(stopTicket(17,stillLive,idle,badAction,post,yes,yes));
    #check(!stopTicket(17,stillLive,idle,badAction,post,yes,no));
    #check(!stopTicket(17,stillLive,idle,badAction,post,no,yes));
    #check(releaseTickets(0,1,badAction,badUnmap));
    #check(!releaseTickets(0,0,badAction,badUnmap));
    #check(releaseTickets(4096,1,clearArena,unmap));
    #check(!releaseTickets(4096,0,clearArena,unmap));
    #check(wakeAccepted(0) && wakeAccepted(1) && wakeAccepted(-4));
    #check(!wakeAccepted(2) && !wakeAccepted(-11) && !wakeAccepted(-1));
    #check(signalTicket(17,1,announce,no,badWait)==1);
    #check(signalTicket(17,0,badPair,badStep,workNow)==1);
    #check(signalTicket(17,0,badPair,badStep,stopNow)==0);
    #check(signalTicket(17,0,badPair,badStep,invalid)==2);
    #check(signalTicket(17,0,badPair,badStep,waitError)==2);
    #check(sendTicket(17,resetRecord,claim,yes));
    #check(!sendTicket(17,resetRecord,claim,no));
    #check(!sendTicket(17,resetRecord,stale,yes));
    #check(receiveTicket(17,idleNow));
    #check(!receiveTicket(17,staleNow));
    #check(!receiveTicket(17,waitError));
    #check(enterTicket(gateOpen,badAction));
    #check(!enterTicket(gateAbort,badAction));
    #check(!enterTicket(gateError,badAction));
    #check(spawnTicket(4096,16777216,55,0,firstStack,firstClone)==16781280);
    #check(spawnTicket(4096,268435456,0,15,lastStack,lastClone)==268439520);
    #check(spawnTicket(4096,16777216,55,0,noStack,badClone)== -1);
    #check(spawnTicket(4096,16777216,55,0,firstStack,failedClone)== -1);
    #check(spawnTicket(4096,16777216,55,0,firstStack,zeroClone)== -1);
    #check(spawnTicket(0,16777216,55,0,badUnmap,badClone)== -1);
    #check(spawnTicket(4097,16777216,55,0,badUnmap,badClone)== -1);
    #check(spawnTicket(4096,16777217,55,0,badUnmap,badClone)== -1);
    #check(spawnTicket(4096,16777216,55,1,badUnmap,badClone)== -1);
    #check(spawnTicket(4096,285212672,55,0,badUnmap,badClone)== -1);
    #check(spawnTicket(4096,268435456,55,16,badUnmap,badClone)== -1);
    #check(spawnTicket(9223372036854771712,16777216,55,0,badUnmap,badClone)== -1);
    #check(spawnTicket(18446744073709547520,16777216,55,0,badUnmap,badClone)== -1);
    #check(!freshTickets(0,55,871,badLoad,badBind,badTeam,badAction,badUnmap));
    #check(!freshTickets(1,55,871,badLoad,badBind,badTeam,badAction,badUnmap));
    #check(!freshTickets(17,55,871,badLoad,badBind,badTeam,badAction,badUnmap));
    #check(!freshTickets(16,55,871,failed,badBind,badTeam,badAction,badUnmap));
    #check(!freshTickets(16,55,871,zeroBase,badBind,badTeam,badAction,dropZero));
    #check(freshTickets(2,21,92,mapTwo,bindTwo,runTwo,clearArena,dropTwo));
    #check(freshTickets(16,55,871,mapArena,bindTeam,runTeam,clearArena,unmap));
    #check(!freshTickets(16,55,871,mapArena,bindTeam,failTeam,clearArena,unmap));
    #check(!freshTickets(16,55,871,mapArena,bindTeam,runTeam,clearArena,failDrop));
    usize ticketIndex=0;
    while(ticketIndex<16){
        usize bottom=4096+ticketIndex*16777216;
        usize handle=bottom+16777184;
        #check(locateTicket(4096,268435456,ticketIndex,1)==handle);
        #check(locateTicket(4096,268435456,bottom,0)==handle);
        #check(locateTicket(4096,268435456,bottom+8388608,0)==handle);
        #check(locateTicket(4096,268435456,bottom+16777215,0)==handle);
        #check(ticketRecord(4096,268435456,handle,268439552)==268439560+ticketIndex*16);
        #check(ticketRecord(4096,268435456,handle+1,268439552)==0);
        #check(ticketRecord(4096,268435456,handle-1,268439552)==0);
        ticketIndex=ticketIndex+1;
    }
    #check(locateTicket(4096,268435456,4095,0)==0);
    #check(locateTicket(4096,268435456,268439552,0)==0);
    #check(locateTicket(4096,268435456,16,1)==0);
    #check(locateTicket(4096,16777216,18446744073709551615,0)==0);
    #check(locateTicket(4096,16777216,18446744073709551615,1)==0);
    #check(locateTicket(4096,16777216,0,2)==0);
    #check(locateTicket(0,16777216,0,1)==0);
    #check(locateTicket(4097,16777216,0,1)==0);
    #check(locateTicket(4096,0,0,1)==0);
    #check(locateTicket(4096,33554431,0,1)==0);
    #check(locateTicket(4096,285212672,0,1)==0);
    #check(locateTicket(4096,18446744073709551615,0,1)==0);
    #check(locateTicket(18446744073709547520,16777216,0,1)==0);
    #check(ticketRecord(8192,16777216,16785376,4096)==4104);
    #check(ticketRecord(8192,16777216,0,4096)==0);
    #check(ticketRecord(8192,16777216,8191,4096)==0);
    #check(ticketRecord(8192,16777216,16785408,4096)==0);
    #check(ticketRecord(8192,16777216,16785376,0)==0);
    #check(ticketRecord(8192,16777216,16785376,4097)==0);
    #check(ticketRecord(8192,16777216,16785376,8192)==0);
    #check(ticketRecord(8192,16777216,16785376,18446744073709547520)==0);
    #check(ticketRecord(8192,16777215,16785376,4096)==0);
    #check(ticketRecord(8192,285212672,16785376,4096)==0);
    #check(ticketRecord(8193,16777216,16785377,4096)==0);
    #check(ticketRecord(9223372036854771712,16777216,16785376,4096)==0);
    return 42;
}
"""
    # Each negative must reach its precise callback, even after a prior
    # error. A false return or a different failing guard cannot mask it.
    for name, fault, text in (
        ("normal", None, fixture),
        ("drain", b"badLoad", fixture.replace(b"badLoad,ioError,ended", b"acknowledged,ioError,badLoad")),
        ("ack", b"badLoad", fixture.replace(b"ended,acknowledged,badWait", b"ended,badLoad,badWait")),
        ("phase", b"badLoad", fixture.replace(b"17,2,stillLive", b"17,81,stillLive")),
        ("zero", b"badUnmap", fixture.replace(b"zeroBase,dropZero", b"zeroBase,badUnmap")),
        ("record", b"badCount", fixture.replace(b"last,countAll,ended", b"last,badCount,badLoad")),
        ("yield", b"badAction", fixture.replace(b"stillLive,idle,badAction", b"stillLive,acknowledged,badAction")),
        ("post", b"badPair", fixture.replace(b"post,yes,yes", b"badPair,badStep,badStep")),
        ("join", b"badStep", fixture.replace(b"post,no,yes", b"post,no,badStep")),
        ("detach", b"badAction", fixture.replace(b"4096,0,clearArena,unmap", b"4096,0,badAction,badUnmap")),
        ("report", b"badPair", fixture.replace(b"announce,no,badWait", b"badPair,badStep,badWait")),
        ("hint", b"badStep", fixture.replace(b"announce,no,badWait", b"announce,badStep,badWait")),
        ("reset", b"badCount", fixture.replace(b"resetRecord,claim,yes", b"badCount,badSwap,badStep")),
        ("swap", b"badSwap", fixture.replace(b"resetRecord,claim,yes", b"resetRecord,badSwap,badStep")),
        ("stale", b"badStep", fixture.replace(b"resetRecord,stale,yes", b"resetRecord,stale,badStep")),
        ("gate", b"badAction", fixture.replace(b"gateOpen,badAction", b"gateClosed,badAction")),
        ("protect", b"badUnmap", fixture.replace(b"noStack,badClone", b"badUnmap,badClone")),
        ("clone", b"badClone", fixture.replace(b"firstStack,zeroClone", b"firstStack,badClone")),
        ("fresh-zero", b"badUnmap", fixture.replace(b"badAction,dropZero", b"badAction,badUnmap")),
        ("fresh-bind", b"badBind", fixture.replace(b"bindTwo,runTwo", b"badBind,badTeam")),
        ("fresh-run", b"badTeam", fixture.replace(b"runTwo,clearArena", b"badTeam,badAction")),
        ("fresh-detach", b"badAction", fixture.replace(b"failTeam,clearArena,unmap", b"failTeam,badAction,badUnmap")),
        ("fresh-unmap", b"badUnmap", fixture.replace(b"failTeam,clearArena,unmap", b"failTeam,clearArena,badUnmap")),
        ("release", b"badUnmap", fixture.replace(b"4096,0,clearArena,unmap", b"4096,0,clearArena,badUnmap")),
    ):
        worker_fixture(folder, stream, tools, "ticket-" + name, fault, text)


def frame_policy(folder, stream, tools):
    """Exercise frame address and rollback decisions without mapping memory."""
    source = (ROOT / "tools/pack-ir.c100").read_bytes()
    pages = source[source.index(b"type MapRegion ="):source.index(b"// Foreign views share")]
    frames = source[source.index(b"type FrameGrant ="):source.index(b"// Only an idle driver")]
    fixture = b"module frames;\n" + pages + frames + b"""
isize mapPages(usize n){#check(n==8527872);return 8192;}
isize badMap(usize n){#check(false);return 0;}
isize oddPages(usize n){return 8193;}
isize highPages(usize n){return 9223372036854771712;}
isize guarded(isize h,usize n){#check(h==8192 && n==4096);return 0;}
isize permit(isize h,usize n){#check(n==4096);return 0;}
isize deny(isize h,usize n){#check(h==8192 && n==4096);return -1;}
isize freePages(isize h,usize n){#check(h==8192 && n==8527872);return 0;}
isize oddRelease(isize h,usize n){#check(h==8193 && n==8527872);return -1;}
isize highRelease(isize h,usize n){#check(h==9223372036854771712 && n==8527872);return 0;}
isize badPage(isize h,usize n){#check(false);return 0;}
void ready(usize t,usize pc,usize sp,usize slot,usize code){
    #check(t==8400896 && pc==8400880 && sp==8400832 && slot==8400944 && code==771);
}
void badInit(usize t,usize pc,usize sp,usize slot,usize code){#check(false);}
i32 main(){
    #check(createFrame(771,acquireTask,mapPages,guarded,badPage,ready)==8400896);
    #check(createFrame(0,acquireTask,badMap,badPage,badPage,badInit)==0);
    #check(createFrame(771,acquireTask,mapPages,deny,freePages,badInit)==0);
    #check(createFrame(771,acquireTask,oddPages,permit,oddRelease,badInit)==0);
    #check(createFrame(771,acquireTask,highPages,permit,highRelease,badInit)==0);
    #check(retireFrame(8400896,releaseTask,freePages));
    #check(!retireFrame(0,releaseTask,badPage));
    #check(!retireFrame(8392704,releaseTask,badPage));
    #check(!retireFrame(8400897,releaseTask,badPage));
    #check(!retireFrame(18446744073709547520,releaseTask,badPage));
    return 42;
}
"""
    for name, fault, text in (
        ("normal", None, fixture),
        ("publish", b"badInit", fixture.replace(b"badPage,ready", b"badPage,badInit")),
        ("odd", b"badPage", fixture.replace(b"permit,oddRelease", b"permit,badPage")),
        ("high", b"badPage", fixture.replace(b"permit,highRelease", b"permit,badPage")),
        ("drop", b"badPage", fixture.replace(b"releaseTask,freePages", b"releaseTask,badPage")),
    ):
        worker_fixture(folder, stream, tools, "frame-" + name, fault, text)


def virtual_clock_policy(folder, stream, tools):
    """Preflight a timer group without requiring a native context switch."""
    source = (ROOT / "tools/pack-ir.c100").read_bytes()
    types = source[source.index(b"type ReadTask ="):source.index(b"type PollTask =")]
    policies = source[source.index(b"bool advanceTimers("):source.index(b"#pure usize ticketRecord(")]
    fixture = b"module virtualtime;\n" + types + policies + b"""
usize asleep(usize t){#check(t>0 && t<=4);return 3;}
usize invalid(usize t){if(t==2){return 1;}return 3;}
usize forbidden(usize t){#check(false);return 0;}
usize dueAt(usize t){if(t==4){return 11;}return 10;}
usize early(usize t){if(t==4){return 9;}return 10;}
usize last(usize t){return 18446744073709551615;}
usize group(usize t){#check(t<4);return t+1;}
usize cycle(usize t){if(t==3){return 2;}return t+1;}
usize repeat(usize t){return t;}
usize end(usize t){return 0;}
void record(usize n){#check(n==10);}
void maximum(usize n){#check(n==18446744073709551615);}
void badClock(usize n){#check(false);}
void badTurn(){#check(false);}
i32 main(){
    #check(advanceTimers(3,10,1,0,0,asleep,dueAt,group,record));
    #check(advanceTimers(18446744069414584320,18446744073709551615,1,0,0,asleep,last,end,maximum));
    #check(!advanceTimers(18446744069414584319,18446744073709551615,1,0,0,forbidden,last,end,badClock));
    #check(!advanceTimers(10,10,1,0,0,forbidden,forbidden,forbidden,badClock));
    #check(!advanceTimers(11,10,1,0,0,forbidden,forbidden,forbidden,badClock));
    #check(!advanceTimers(1,10,0,0,0,forbidden,forbidden,forbidden,badClock));
    #check(!advanceTimers(1,10,1,1,0,forbidden,forbidden,forbidden,badClock));
    #check(!advanceTimers(1,10,1,0,1,forbidden,forbidden,forbidden,badClock));
    #check(!advanceTimers(1,9,1,0,0,asleep,dueAt,forbidden,badClock));
    #check(!advanceTimers(1,10,1,0,0,invalid,dueAt,group,badClock));
    #check(!advanceTimers(1,10,1,0,0,asleep,early,group,badClock));
    #check(!advanceTimers(1,10,1,0,0,asleep,dueAt,cycle,badClock));
    #check(!advanceTimers(1,10,1,0,0,asleep,dueAt,repeat,badClock));
    #check(pollResult(1,8,8,badTurn) && !pollResult(0,8,8,badTurn));
    return 42;
}
"""
    for name, fault, text in (
        ("normal", None, fixture),
        ("publish", b"badClock", fixture.replace(b"group,record", b"group,badClock")),
        ("dispatch", b"badTurn", fixture.replace(b"pollResult(1,8", b"pollResult(-1,8")),
        ("status", b"badTurn", fixture.replace(b"pollResult(0,8", b"pollResult(2,8")),
        ("move", b"badTurn", fixture.replace(b"pollResult(1,8", b"pollResult(1,7")),
    ):
        worker_fixture(folder, stream, tools, "vtime-" + name, fault, text)


def worker_fixture(folder, stream, tools, name, fault, text):
    src = folder / (name + ".c100")
    src.write_bytes(text)
    status = 0 if fault is None else 101
    reference = run(ZERO, "run", src, "--print-result", status=status)
    if status:
        start = text.index(b"#check(false);", text.index(fault + b"("))
        assert reference == (b"", f"T0003 at [{start},{start+14})\n".encode()), reference
    else:
        assert reference == (b"42\n", b"")
    assert command([stream, "--interpret"], text, status) == reference[1 if status else 0]
    ir = command([stream, "--print-result"], text)
    for level in (0, 2):
        _, exe = compile_module(folder, "worker", ir, level, tools)
        assert run(exe, status=status) == reference


def checked_policy(folder, stream, tools):
    ticket_policy(folder, stream, tools)
    frame_policy(folder, stream, tools)
    virtual_clock_policy(folder, stream, tools)
    source = (ROOT / "tools/pack-ir.c100").read_bytes()
    policy, rest = source.split(b"i32 io_read(", 1)
    assert rest
    for name, fixture in [
        ("ok", POLICY_CASE),
        ("module-edge", POLICY_CASE.replace("sourceEdge(10,4,2,0,0)", "sourceEdge(9,4,2,0,0)")),
        ("directory-edge", POLICY_CASE.replace("sourceEdge(15,4,2,65,1)", "sourceEdge(15,4,2,65,0)")),
        ("slide-underflow", POLICY_CASE.replace("4097+4096*bank", "4096+4096*bank")),
        ("slide-overflow", POLICY_CASE.replace("1+bank,262143,1", "1+bank,262142,1")),
        ("flag-prefix", POLICY_CASE.replace("exactOption(2,1,matchByte)", "exactOption(2,2,matchByte)")),
        ("flag-trailing", POLICY_CASE.replace("exactOption(3,1,matchByte)", "exactOption(1,1,matchByte)")),
        ("print-sign", POLICY_CASE.replace("printScalar(2147483648,0", "printScalar(2147483648,1")),
        ("print-byte", POLICY_CASE.replace("printScalar(4294967295,1", "printScalar(4294967294,1")),
        ("payload-stack", POLICY_CASE.replace("livePayload(262144,262141,3", "livePayload(262144,262142,3")),
        ("payload-end", POLICY_CASE.replace("livePayload(294911,262143,1", "livePayload(294912,262143,1")),
        ("file-publish", POLICY_CASE.replace("fileOpenZero,fileSaveZero", "fileOpenZero,fileNoSave")),
        ("file-revoke", POLICY_CASE.replace("claimFile(0,fileDrop", "claimFile(0,fileNoSave")),
        ("transport-range", POLICY_CASE.replace("transportClock(netNow)", "transportClock(netOverflow)")),
        ("transport-missing", POLICY_CASE.replace("transportClock(missingClock)", "transportClock(netInterrupted)")),
        ("bind-role", POLICY_CASE.replace("bindLoopback(2,1,bindReject", "bindLoopback(1,1,bindReject")),
        ("bind-family", POLICY_CASE.replace("bindLoopback(0,1,bindSix", "bindLoopback(0,0,bindSix")),
        ("step-data", POLICY_CASE.replace("advanceTls(15,85,1,11", "advanceTls(15,86,1,11")),
        ("step-clear", POLICY_CASE.replace("txSize,wipeNotify,txDispatch", "txSize,wipeInactive,txDispatch")),
        ("wipe-slot", POLICY_CASE.replace("releaseSession(77,87,", "releaseSession(78,87,")),
        ("wipe-inactive", POLICY_CASE.replace("retireProvider(0,7,8", "retireProvider(1,7,8")),
        ("init-shift", POLICY_CASE.replace("startProcess(42,3,initFixture", "startProcess(42,4,initFixture")),
        ("init-length", POLICY_CASE.replace("bootNone,initLarge,initNoLength", "bootNone,initInput,initNoLength")),
        ("coordinate-bank", POLICY_CASE.replace("liveCoordinate(1,14,22,524287)", "liveCoordinate(1,14,23,524287)")),
        ("coordinate-mail", POLICY_CASE.replace("liveCoordinate(1,17,1024,0)", "liveCoordinate(1,17,1023,0)")),
        ("number-width", POLICY_CASE.replace("appendNumber(-2147483648,1,dst)", "appendNumber(-214748364,1,dst)")),
        ("number-bound", POLICY_CASE.replace("appendNumber(0,3,dst)", "appendNumber(0,2,dst)")),
        ("fixture-fetch", POLICY_CASE.replace("fixtureBudget(14,resetFixture,maskFixture,badFixture", "fixtureBudget(14,resetFixture,maskFixture,readFixture")),
        ("fixture-limit", POLICY_CASE.replace("address==15){#check(limit==1023)", "address==15){#check(limit==1048576)")),
        ("report-duplicate", POLICY_CASE.replace("compilerFailure(10301,0,0,128,5", "compilerFailure(10301,0,0,128,4")),
        ("report-unsupported", POLICY_CASE.replace("diagnosticNote(1,303,noNote", "diagnosticNote(1,302,noNote")),
        ("native-mailbox", POLICY_CASE.replace("routeNative(3,34,4096)", "routeNative(3,34,4097)")),
        ("native-disabled", POLICY_CASE.replace("routeNative(2,48,4096)", "routeNative(3,48,4096)")),
        ("boot-role", POLICY_CASE.replace("bootNamed(usize stack,usize argc){return 2;", "bootNamed(usize stack,usize argc){return 1;")),
        ("boot-fallthrough", POLICY_CASE.replace("bootSelect(4,bootDenied,bootDead", "bootSelect(4,bootNone,bootDead")),
        ("page-slot", POLICY_CASE.replace("pageAction(59,1534,11775)", "pageAction(59,1533,11775)")),
        ("page-alias", POLICY_CASE.replace("pageGate(91,200004096", "pageGate(91,200008192")),
        ("proof-role", POLICY_CASE.replace("guardAccess(1,2,10)", "guardAccess(1,1,10)")),
        ("proof-limit", POLICY_CASE.replace("proofEvidence(8192,8193", "proofEvidence(8191,8193")),
        ("input-limit", POLICY_CASE.replace("4089,4089,4088,noReadLine", "4088,4088,4088,noReadLine")),
        ("input-byte", POLICY_CASE.replace("protocolPut(256,32767", "protocolPut(254,32767")),
        ("report-slot", POLICY_CASE.replace("sessionStat(0,36,7,8", "sessionStat(0,34,7,8")),
        ("report-clear", POLICY_CASE.replace("sessionReport(2,11,3,12", "sessionReport(1,11,3,12")),
        ("clock-proof", POLICY_CASE.replace("proofReading(0,0,proofOverflow", "proofReading(0,0,proofMax")),
        ("clock-role", POLICY_CASE.replace("timeGate(2,3,6)", "timeGate(2,4,6)")),
        ("clock-range", POLICY_CASE.replace("timeTest(63,1,1000000,cpuReading)", "timeTest(63,1,1000001,cpuReading)")),
        ("tool-path", POLICY_CASE.replace("toolArg,relativeHead,noToolPin", "toolArg,toolHead,noToolPin")),
        ("tool-write", POLICY_CASE.replace("buildAction(49,5,0,9)", "buildAction(49,5,0,10)")),
        ("merge-only", POLICY_CASE.replace("4,17,7,8,0,9,inWorker,toolDup", "4,17,7,8,1,9,inWorker,toolDup")),
        ("tool-reap", POLICY_CASE.replace("forbidTool,forbiddenTask,cleanExit", "forbidTool,forbiddenTask,badExit")),
        ("private-pin", POLICY_CASE.replace("projectAccess(91,1,5,9,grantNine", "projectAccess(90,1,5,9,grantNine")),
        ("project-root", POLICY_CASE.replace("83,84,86,145,146", "83,84,85,145,146")),
        ("pin-cursor", POLICY_CASE.replace("denyFetch,lockOctet,lastWindow", "denyFetch,lockOctet,firstWindow")),
        ("append-mark", POLICY_CASE.replace("mark==4194300 && size==4194304", "mark==4194301 && size==4194304")),
        ("image-commit", POLICY_CASE.replace("nativeImage(33,1,7,8,9,10", "nativeImage(33,0,7,8,9,10")),
        ("task-name", POLICY_CASE.replace("taskInput(2,4,0,0,0,0,2,3,4", "taskInput(2,4,0,0,0,0,2,3,3")),
        ("bundle-mode", POLICY_CASE.replace("service==155", "service==66")),
        ("bundle-input", POLICY_CASE.replace("sourceInput(155,bundleFrame)", "sourceInput(66,bundleFrame)")),
        ("frame-width", POLICY_CASE.replace("sourceInput(128,wideFrame)", "sourceInput(129,wideFrame)")),
        ("editor-service", POLICY_CASE.replace("stack==82 && argc==4 && editor", "stack==82 && argc==4 && !editor")),
        ("client-role", POLICY_CASE.replace("role==2 && name==0", "role==3 && name==0")),
        ("watch-pin", POLICY_CASE.replace("argc==76 && file==1 && pinned==1", "argc==76 && file==1 && pinned==0")),
        ("flag-host", POLICY_CASE.replace("singleOption(10,rawKey,hostMode)", "singleOption(11,rawKey,hostMode)")),
        ("pair-proof", POLICY_CASE.replace("edit==4 && stack==9 && derive==5", "edit==4 && stack==9 && derive==3")),
        ("pool-prefix", POLICY_CASE.replace("poolPrefix(86,4,poolKey)", "poolPrefix(87,4,poolKey)")),
        ("prefix-deny", POLICY_CASE.replace("startupPrefix(3158,3,startupKey)", "startupPrefix(3157,3,startupKey)")),
        ("column-scope", POLICY_CASE.replace("editorRoute(91,47,1,2)", "editorRoute(92,47,1,2)")),
        ("column-limit", POLICY_CASE.replace("editorRoute(90,48,1,2)", "editorRoute(90,47,1,2)")),
        ("editor-scope", POLICY_CASE.replace("editorRoute(70,46,0,0)", "editorRoute(80,46,0,0)")),
        ("proof-scope", POLICY_CASE.replace("proofOptions(29,3,0", "proofOptions(27,3,0")),
        ("editor-query", POLICY_CASE.replace("editorQuery(2221,3", "editorQuery(2212,3")),
        ("editor-mode", POLICY_CASE.replace("reopenGrant,editorMetadata,closeOwner", "reopenGrant,ownerExecute,closeOwner")),
        ("editor-frame", POLICY_CASE.replace("11,5,0,1,fullLaunchFrame", "11,5,0,1,launchFrame")),
        ("mcp-size", POLICY_CASE.replace("sourceMetadata,sourceLong,keepEntry", "sourceMetadata,projectBytes,keepEntry")),
        ("mcp-scope", POLICY_CASE.replace("editorInvoke(70,2,3,25", "editorInvoke(70,1,3,25")),
        ("mcp-proof", POLICY_CASE.replace("mcpProofName,badMcpProof,noMcp", "mcpProofName,mcpProofBytes,noMcp")),
        ("editor-replay", POLICY_CASE.replace("mapGrant,parentChannel,sendProof", "mapGrant,parentChannel,shortProof")),
        ("editor-dup", POLICY_CASE.replace("inWorker,badDup,inWorker,noStoreTask", "inWorker,checkDup,inWorker,noStoreTask")),
        ("editor-snapshot", POLICY_CASE.replace("cleanExit,snapshotCheck,forbiddenTask", "cleanExit,fullCheck,forbiddenTask")),
        ("dir-inode", POLICY_CASE.replace("reopenGrant,changedInode,keepEntry", "reopenGrant,dirStat,keepEntry")),
        ("dir-pin", POLICY_CASE.replace("readPairEntry,closeCheckedPin,projectBytes", "readPairEntry,badPinClose,projectBytes")),
        ("grant-pin", POLICY_CASE.replace("grantWord,rejectPin,noGrantPublish", "grantWord,acceptPin,noGrantPublish")),
        ("grant-graph", POLICY_CASE.replace("grantWord,never,grantGraph", "grantWord,never,grantEntry")),
        ("entry-kind", POLICY_CASE.replace("keepEntry,folderMode,closeOwner", "keepEntry,folderMode,noCloseTask")),
        ("entry-pin", POLICY_CASE.replace("missingPin,closeOwner,noEntryPublish", "missingPin,noCloseTask,noEntryPublish")),
        ("watch-commit", POLICY_CASE.replace("nestedName,saveWatchByte,commitRow", "nestedName,saveWatchByte,noStoreTask")),
        ("watch-table", POLICY_CASE.replace("probeCount,noWatchRow,noArgument", "lastWatchRow,noWatchRow,noArgument")),
        ("probe-close", POLICY_CASE.replace("statFailed,closeProbe", "statFailed,noCloseTask")),
        ("probe-status", POLICY_CASE.replace("oldProbe,newProbe,noCloseTask", "oldProbe,changedProbe,noCloseTask")),
        ("watch-leaf", POLICY_CASE.replace("watchLeaf(1,watchChar)", "watchLeaf(2,watchChar)")),
        ("watch-proof", POLICY_CASE.replace("seventhSlot,sixthSlot,fullAction", "seventhSlot,seventhSlot,fullAction")),
        ("paired-order", POLICY_CASE.replace("pairSuccess,dialName,local4", "pairSuccess,peerName,local4")),
        ("paired-status", POLICY_CASE.replace("pairLookup,peerName,pairError,local4", "pairLookup,peerName,missingName,local4")),
        ("server-index", POLICY_CASE.replace("fifthSlot,sixthSlot,thirdSlot", "fifthSlot,fifthSlot,thirdSlot")),
        ("server-watch", POLICY_CASE.replace("thirdSlot,validSelector,watchedTask", "thirdSlot,noSelector,watchedTask")),
        ("entry-close", POLICY_CASE.replace("parentChannel,failEntry,closeOwner", "parentChannel,failEntry,noCloseTask")),
        ("pinned-overlay", POLICY_CASE.replace("plainBytes,inOwner,publishPlain,validSelector,proofLimit", "plainBytes,inOwner,publishPlain,validSelector,noCloseTask")),
        ("image-publish", POLICY_CASE.replace("publishImage,oldImage,closeOwner", "noCloseTask,oldImage,closeOwner")),
        ("image-release", POLICY_CASE.replace("publishImage,oldImage,closeOwner", "publishImage,noAttach,closeOwner")),
        ("peer-uid", POLICY_CASE.replace("sessionPeer(8,7,credentials)", "sessionPeer(8,4294967294,credentials)")),
        ("peer-cleanup", POLICY_CASE.replace("noAttach,foreignClient,closeOwner,noCloseTask", "noAttach,foreignClient,noCloseTask,noCloseTask")),
        ("reject-peer", POLICY_CASE.replace("foreignClient,noClient,noStoreTask,closeOwner", "foreignClient,noClient,noStoreTask,noCloseTask")),
        ("packet-size", POLICY_CASE.replace("clientPoll,longMessage,noCloseTask", "clientPoll,fullMessage,noCloseTask")),
        ("short-output", POLICY_CASE.replace("base==11);", "base==12);")),
        ("session-orphan", POLICY_CASE.replace("inWorker,taskPid,noCloseTask,noStoreTask,taskAbort", "inWorker,taskPid,noCloseTask,noStoreTask,forbiddenTask")),
        ("session-wait", POLICY_CASE.replace("dropTask,closeOwner,badExit", "dropTask,closeOwner,neverWait")),
        ("session-reap", POLICY_CASE.replace("shortPacket,badRead,cleanTask", "shortPacket,badRead,noTaskStatus")),
        ("args-commit", POLICY_CASE.replace("sampleChar,sampleByte,checkThree", "sampleChar,sampleByte,none")),
        ("task-options", POLICY_CASE.replace("taskFlag,fullScript,selectedScript", "taskFlag,fullScript,noSelection")),
        ("trap-publish", POLICY_CASE.replace("badInput,idle,taggedTrap", "badInput,idle,rejectTrap")),
        ("packet-duplicate", POLICY_CASE.replace("denyPacketRun,noTransfer,snapshotRelease", "denyPacketRun,noTransfer,forbiddenInput")),
        ("snapshot-stat", POLICY_CASE.replace("errorInput,denyFetch,snapshotRelease", "errorInput,denyFetch,forbiddenInput")),
        ("snapshot-partial", POLICY_CASE.replace("brokenFetch,snapshotRelease", "brokenFetch,forbiddenInput")),
        ("snapshot-full", POLICY_CASE.replace("fullFetch,snapshotRelease", "fullFetch,forbiddenInput")),
        ("snapshot-close", POLICY_CASE.replace("shortFetch,fakeRelease", "shortFetch,forbiddenInput")),
        ("tls-verify", POLICY_CASE.replace("tlsNever,tlsDenied", "tlsNever,tlsUnused")),
        ("tls-classify", POLICY_CASE.replace("tlsWhy,tlsUnused", "tlsNever,tlsUnused")),
        ("tls-no-grant", POLICY_CASE.replace("5,101,hasTls,maskPipe,initProvider", "5,101,noFlag,maskPipe,initProvider")),
        ("tls-wrong-key", POLICY_CASE.replace("keyPath,keyMatches,ticketCount", "keyPath,wrongKey,ticketCount")),
        ("tls-no-tickets", POLICY_CASE.replace("keyMatches,ticketCount", "keyMatches,noTlsPair")),
        ("tls-no-identity", POLICY_CASE.replace("bindTls,verifyHost", "bindTls,skipHost")),
        ("tls-no-accept", POLICY_CASE.replace("skipHost,startTls", "skipHost,skipStart")),
        ("tls-failed-name", POLICY_CASE.replace("rejectHost,skipStart,dropTls", "rejectHost,skipStart,forbiddenInput")),
        ("tls-no-object", POLICY_CASE.replace("outOfTls,skipBind,skipHost,skipStart,dropTls", "outOfTls,skipBind,skipHost,skipStart,forbiddenInput")),
        ("tls-failed-bind", POLICY_CASE.replace("failBind,skipHost,skipStart,dropTls", "failBind,skipHost,skipStart,forbiddenInput")),
        ("v6-rollback", POLICY_CASE.replace("denyDualStack,fakeRelease", "denyDualStack,forbiddenInput")),
        ("shutdown-grant", POLICY_CASE.replace("forShutdown,finishStream", "forShutdown,forbiddenInput")),
        ("audit-origin", POLICY_CASE.replace("exactOrigin,taggedReport", "noOrigin,taggedReport")),
        ("zero-map", POLICY_CASE.replace("8527872,nullMap,rollbackZero", "8527872,nullMap,unexpected")),
        ("owner-clear", POLICY_CASE.replace("retireLast,eraseLast", "retireLast,none")),
        ("owner-zero", POLICY_CASE.replace("nullMap,spillZero", "nullMap,unexpected")),
        ("root-take", POLICY_CASE.replace("finalPoll,oneItem,takeOne", "finalPoll,oneItem,skipRoot")),
        ("audit-rank", POLICY_CASE.replace("lastReport,lastRank", "lastReport,onlyDone")),
        ("audit-take", POLICY_CASE.replace("pickFirst,takeLast", "pickFirst,skipTake")),
        ("launch-discard", POLICY_CASE.replace("forkDenied,closeGood", "forkDenied,writerOnly")),
        ("launch-remember", POLICY_CASE.replace("didRemember,never,noBind", "noRemember,never,noBind")),
        ("launch-receive", POLICY_CASE.replace("didRemember,linkReady", "didRemember,never")),
        ("launch-inherited", POLICY_CASE.replace("closeInherited,priorLink", "closeInherited,noPrior")),
        ("launch-bind", POLICY_CASE.replace("never,didBind", "never,noBind")),
        ("pool-zero", POLICY_CASE.replace("nullMap,zeroPool", "nullMap,unexpected")),
        ("pool-install", POLICY_CASE.replace("installPool,partialGrowth", "noInstall,partialGrowth")),
        ("pool-prepare", POLICY_CASE.replace("preparePool,failPool", "discardCopy,failPool")),
        ("pool-stage", POLICY_CASE.replace("successfulBatch,stagePool", "successfulBatch,discardCopy")),
        ("pool-detach", POLICY_CASE.replace("0,idle,all,unmapPool", "0,badAction,all,unmapPool")),
        ("pool-retire", POLICY_CASE.replace("failPool,unmapPool", "failPool,unexpected")),
        ("wire-publish", POLICY_CASE.replace("publishWork,forbidden,sendWire", "badLink,forbidden,sendWire")),
        ("wire-receive", POLICY_CASE.replace("takeDone,readWire)==1", "forbidden,readWire)==1")),
        ("wire-dispatch", POLICY_CASE.replace("stopWire,badAction", "workWire,badAction")),
        ("reader-byte", POLICY_CASE.replace("publishInput(1,8,255,lastByte", "publishInput(1,8,255,noByte")),
        ("reader-none", POLICY_CASE.replace("publishInput(0,8,255,noneByte", "publishInput(0,8,255,noByte")),
        ("socket-argument", POLICY_CASE.replace("socketDigits,highDescriptor", "socketDigits,badRead")),
        ("input-clear", POLICY_CASE.replace("retireInput(0,idle", "retireInput(0,badAction")),
        ("input-close", POLICY_CASE.replace("retireInput(9,idle,fakeRelease", "retireInput(9,idle,forbiddenInput")),
        ("peer-release", POLICY_CASE.replace("denyPeer,forbiddenInput,fakeRelease", "denyPeer,forbiddenInput,forbiddenInput")),
        ("peer-install", POLICY_CASE.replace("allowPeer,acceptKey", "allowPeer,forbiddenInput")),
        ("stream-read", POLICY_CASE.replace("fileEnd,noTransfer", "noTransfer,noTransfer")),
        ("stream-write", POLICY_CASE.replace("noTransfer,streamBusy", "noTransfer,noTransfer")),
        ("packet-send", POLICY_CASE.replace("local4,send4,noReceive", "local4,noSend,noReceive")),
        ("packet-recv", POLICY_CASE.replace("local6,noSend,readPair", "local6,noSend,noReceive")),
        ("timer-release", POLICY_CASE.replace("almostSecond,neverGive,fakeRelease", "almostSecond,neverGive,forbiddenInput")),
        ("timer-publish", POLICY_CASE.replace("fullMinute,giveSocket", "fullMinute,neverGive")),
        ("isolated-zero", POLICY_CASE.replace("nullMap,dropZero", "nullMap,unexpected")),
        ("isolated-partial", POLICY_CASE.replace("sameSize,partialBatch", "unexpected,partialBatch")),
        ("isolated-cancel", POLICY_CASE.replace("sameSize,startBatch,failedBatch", "unexpected,startBatch,failedBatch")),
        ("isolated-stage", POLICY_CASE.replace("successfulBatch,stageFive", "successfulBatch,discardCopy")),
        ("batch-commit", POLICY_CASE.replace("65536,1,0,0,commitBytes", "65536,1,0,0,noCommit")),
        ("bind-close", POLICY_CASE.replace("neverGive,fakeRelease)==-115", "neverGive,forbiddenInput)==-115")),
        ("listen-close", POLICY_CASE.replace("neverGive,fakeRelease)==-4", "neverGive,forbiddenInput)==-4")),
        ("listen-start", POLICY_CASE.replace("beginSocket,readySocket", "beginSocket,forbiddenInput")),
        ("connect-install", POLICY_CASE.replace("pendingSocket,forbiddenInput,giveSocket", "pendingSocket,forbiddenInput,neverGive")),
        ("park-join", POLICY_CASE.replace("taskState,checkJoin,badInput", "taskState,badLink,badInput")),
        ("park-read", POLICY_CASE.replace("taskState,checkReader,badInput", "taskState,badLink,badInput")),
        ("park-timer", POLICY_CASE.replace("noInput,checkSleep,none", "noInput,noDelay,none")),
        ("park-stopped", POLICY_CASE.replace("yesInput,checkCancelled,none", "yesInput,noDelay,none")),
        ("turn-spawn", POLICY_CASE.replace("taskState,noParent,cold", "taskState,noParent,none")),
        ("turn-complete", POLICY_CASE.replace("oneItem,taskState,finishing", "oneItem,taskState,badLink")),
        ("turn-script", POLICY_CASE.replace("fetchMax,checkOne,lastByte", "fetchMax,checkOne,noByte")),
        ("turn-stop", POLICY_CASE.replace("yesInput,noItems,forbidden,none,noneByte", "yesInput,noItems,forbidden,none,noByte")),
        ("save-zero", POLICY_CASE.replace("nullMap,releaseZero,neverRun", "nullMap,unexpected,neverRun")),
        ("save-publish", POLICY_CASE.replace("sameSize,runCopy,commitCopy", "sameSize,runCopy,discardCopy")),
        ("save-trap", POLICY_CASE.replace("sameSize,trapCopy,discardCopy", "unexpected,trapCopy,discardCopy")),
        ("save-range", POLICY_CASE.replace("1,true,previousRange,keepRange)==4", "1,true,previousRange,noRange)==4")),
        ("claim-cold", POLICY_CASE.replace("claimForOne,cold,checkOne,oneItem", "claimForOne,none,checkOne,oneItem")),
        ("deliver", POLICY_CASE.replace("oneWord,consume,copyResult,checkTwo", "oneWord,consume,noCopy,checkTwo")),
        ("retire", POLICY_CASE.replace("noParent,consume,noCopy,checkTwo", "noParent,consume,noCopy,none")),
        ("tls-retry", POLICY_CASE.replace("16384,16384,writeStage,nextTls", "16384,16384,noStage,nextTls")),
        ("require-crl", POLICY_CASE.replace("enableCrl,currentCrl", "enableCrl,onlyLeaf")),
        ("named-client", POLICY_CASE.replace("bindSan,exactSan", "bindSan,allowCN")),
        ("dial-auth", POLICY_CASE.replace("keyPath,keyMatches,keyMatches", "keyPath,keyMatches,verifyBoth")),
        ("client-auth", POLICY_CASE.replace("caByte,clientRoots,verifyBoth", "caByte,clientRoots,keyMatches")),
        ("tls-prefix", POLICY_CASE.replace("tlsOutcome(0,1,1,2,1,0", "tlsOutcome(0,0,1,2,1,0")),
        ("serial-limit", POLICY_CASE.replace("65536,1,stopAt", "65537,1,stopAt")),
        ("serial-stop", POLICY_CASE.replace("stopAt,checkOne", "stopAt,none")),
        ("claim-limit", POLICY_CASE.replace("65536,65536,1,fakeClaim", "65537,65536,1,fakeClaim")),
        ("cancel-publish", POLICY_CASE.replace("cancelLast,didCancel", "cancelLast,none")),
        ("reader-close", POLICY_CASE.replace("closeGood,gateError", "writerOnly,gateError")),
        ("isolated-cleanup", POLICY_CASE.replace("openGate,failJoin", "openGate,checkLast")),
        ("pool-cleanup", POLICY_CASE.replace("failReader,closeGood,firstJoined", "failReader,closeGood,neverJoin")),
        ("wrong-size", POLICY_CASE.replace("true,8440,badRead,sameSize", "true,8448,badRead,sameSize")),
        ("cleanup", POLICY_CASE.replace("stopTeam(2,stopTwo)", "stopTeam(3,stopTwo)")),
        ("file-rollback", POLICY_CASE.replace("fakeOpen,errorInput,fakeRelease", "fakeOpen,errorInput,forbiddenInput")),
        ("tcp-rollback", POLICY_CASE.replace("badLow,forbiddenInput,fakeRelease", "badLow,forbiddenInput,forbiddenInput")),
        ("pin-rollback", POLICY_CASE.replace("fakeOpen,denyPin,fakeRelease", "fakeOpen,denyPin,forbiddenInput")),
        ("rollback", POLICY_CASE.replace("testReserve,denied,testRelease", "testReserve,denied,unexpected")),
        ("drain-all", POLICY_CASE.replace("keyAt,closeEither", "keyAt,skipFirst")),
        ("revoke", POLICY_CASE.replace("twoFd,checkTwo", "twoFd,none")),
        ("table-full", POLICY_CASE.replace("noRoom,slotPublish,fakeRelease", "noRoom,slotPublish,forbiddenInput")),
        ("bad-records", POLICY_CASE.replace("view(records,0,64)", "view(records,0,63)", 1)),
    ]:
        assert name == "ok" or fixture != POLICY_CASE, f"missing policy mutation: {name}"
        src = folder / f"policy-{name}.c100"
        program = policy + fixture.encode()
        src.write_bytes(program)
        status = 0 if name == "ok" else 101
        reference = run(ZERO, "run", src, "--print-result", status=status)
        if status:
            trap = b"T0004" if name in ("bad-records", "claim-limit", "serial-limit") else b"T0003"
            assert reference[1].startswith(trap + b" at [")
        else:
            assert reference == (b"42\n", b"")
        expected = reference[1] if status else reference[0]
        assert command([stream, "--interpret"], program, status) == expected
        ir = command([stream, "--print-result"], program)
        for level in (0, 2):
            _, exe = compile_module(folder, "policy", ir, level, tools)
            assert run(exe, status=status) == reference

    # Regeneration is C100-only. Compare the exact checked module with
    # the functions embedded in the standalone emitter. All definitions
    # are namespaced. The export policies have checked guard returns as well.
    seed = (ROOT / "compiler/seed.c100").read_bytes()
    pack_ir = command([stream, "--compiler"], source)
    _, pack = compile_module(folder, "pack", pack_ir, 0, tools)
    pair_equivalence(pack, source)
    joined = seed + b"\0" + pack_ir
    framed = joined + b"\0END1"
    assert command([pack, "--archive"], b"PKC1" + framed) == b""
    assert command([pack, "--archive"], b"PKE1" + framed) == seed
    # Only the trusted packer reads framed pairs. Normal compiler input,
    # including --modules, still stops at 4 MiB.
    assert command([stream, "--archive"], b"PKC1"+framed, 2) == b""
    assert command([stream, "--bundle"], b"module test; i32 main(){return 42;}", 2) == b""
    assert command([pack, "--bundle"], b"PKC1"+framed, 2) == b""
    assert command([stream, "--modules"], b"x"*4194305, 2) == b""
    emitted = command([stream, "--print-result"], BATCH.encode())
    definitions = re.findall(rb'^define internal i(?:64|1) @f\d+\([^\n]+\n.*?^}\n', pack_ir, re.M | re.S)
    assert len(definitions) >= 209
    job = b"module job;async i32 test(){return 0;}"
    threaded = [command([stream, mode], BATCH.encode())
                for mode in ("--threads-result", "--threads-once-result")]
    roles = {"pages", "fiber", "vtime", "tasks", "joins", "turns", "parks", "roots"}
    modules = [(emitted, {"queue", "traps", "reaps", "stops", "works", "solos", "apply", "wires", "loops", "batch", "drain", "forks", "audit"}),
               (command([stream, "--isolated-result"], BATCH.encode()), {"queue", "traps", "reaps", "gates", "works", "solos", "doors", "teams", "apply", "audit"}),
               (command([stream, "--async", "test"], job), roles | {"bytes"})]
    mixed_job = BATCH.encode() + b"\nasync i32 test(){return 0;}"
    modules.append((command([stream, "--async", "test"], mixed_job), modules[0][1] | roles | {"bytes", "wakes"}))
    async_team = command([stream, "--threads", "--async", "test", "--stdin"], mixed_job)
    trace_source = (ROOT / "tests/parallel/cpu_await.c100").read_bytes()
    trace_team = [command([stream, flag, "--async", "run"], trace_source)
                  for flag in ("--threads-record","--threads-replay")]
    for flag, extra in (("--stdin", set()), ("--input-file", {"files", "drops", "rgate"}),
                        ("--input-tcp", {"socks", "tcpin", "pinip", "pinok", "drops"})):
        unit = command([stream, "--async", "test", flag], job)
        modules.append((unit, roles | {"reads", "input"} | extra))
    views = command([stream, "--c-imports"],
                    b"module ffi;#extern_c void use(slice<u8> data);i32 main(){return 0;}")
    net = b"module net;#extern_c i64 linux_listen();i32 main(){return 0;}"
    modules.append((command([stream, "--linux-loopback"], net), {"opens", "dials", "pairs", "ports", "slots", "waits", "times", "files", "views", "dgram", "peers", "flows", "shuts", "binds", "stamp", "rgate", "rkeys"}))
    peer = net.replace(b"linux_listen()", b"linux_peer(i64 until,i64 timer)")
    modules.append((command([stream, "--linux-loopback"], peer), modules[-1][1] | {"peert"}))
    incoming = peer.replace(b"linux_peer(", b"linux_incoming(")
    modules.append((command([stream, "--linux-loopback"], incoming), modules[-1][1] | {"incom"}))
    query = peer.replace(b"linux_peer(i64 until,i64 timer)", b"linux_query(i64 until,i64 timer,slice_mut<u8> wire)")
    modules.append((command([stream, "--linux-loopback"], query), modules[-2][1] | {"cells", "dnsup"}))
    udp = peer.replace(b"linux_peer(", b"linux_udp_peer(")
    modules.append((command([stream, "--linux-loopback"], udp), modules[-3][1] | {"udpio"}))
    batch = peer.replace(b"linux_peer(", b"linux_next(")
    modules.append((command([stream, "--linux-loopback"], batch), modules[-3][1] | {"quota"}))
    modules.append((command([stream, "--linux-loopback-tls"], net), {"opens", "dials", "pairs", "ports", "slots", "waits", "times", "views", "steps", "peers", "setup", "grant", "pumps", "purge", "txfer", "binds", "stamp"}))
    dial = peer.replace(b"linux_peer(", b"linux_dial(")
    modules.append((command([stream, "--linux-loopback-tls"], dial), modules[-1][1] | {"peert", "clien"}))
    admit = peer.replace(b"linux_peer(", b"linux_admit(")
    modules.append((command([stream, "--linux-loopback-tls"], admit), modules[-2][1] | {"peert", "incom", "servr"}))
    secured = peer.replace(b"linux_peer(", b"linux_tls_next(")
    modules.append((command([stream, "--linux-loopback-tls"], secured), modules[-1][1] | {"quota"}))
    mutual = peer.replace(b"linux_peer(", b"linux_mtls(")
    modules.append((command([stream, "--linux-loopback-tls"], mutual), modules[-2][1] | {"authz"}))
    identity = peer.replace(b"linux_peer(", b"linux_mtls_dial(")
    modules.append((command([stream, "--linux-loopback-tls"], identity), modules[-4][1] | {"creds"}))
    named = peer.replace(b"linux_peer(", b"linux_mtls_name(")
    modules.append((command([stream, "--linux-loopback-tls"], named), modules[-2][1] | {"clien", "allow"}))
    named_batch = peer.replace(b"linux_peer(", b"linux_mtls_next(")
    modules.append((command([stream, "--linux-loopback-tls"], named_batch), modules[-1][1] | {"quota"}))
    revocation = peer.replace(b"linux_peer(", b"linux_dial_crl(")
    modules.append((command([stream, "--linux-loopback-tls"], revocation), modules[-7][1] | {"revok"}))
    modules.append((pack_ir, {"snaps", "relay", "hexes", "picks", "saves", "pause", "lives", "frame", "local", "image", "fetch", "serve", "lbase", "wopts", "probe", "track", "entry", "grnts", "ident", "facts", "child", "reply", "efdes", "query", "cmdls", "mcpin", "eopen", "estab", "edsel", "proof", "route", "prfix", "edits", "flags", "multi", "front", "stdin", "argio", "trial", "pfile", "paths", "spawn", "tools", "clock", "notes", "pulls", "certs", "banks", "boots", "bound", "calls", "extra", "issue", "limit", "digit", "coord", "start", "slide", "split", "pgrnt", "targs"}))
    modules.append((views, {"views", "cells"}))
    fixture = command([stream, "--test-print-result"], b"module fixture; i32 main(){return 42;}")
    modules.append((fixture, {"limit"}))
    # Both declaration orders must retain the staged view's scratch path.
    foreign = b"#extern_c void sink(slice<u8> data);"
    local = b"i32 main(){auto p=alloc(42);free(p);return 0;}"
    for body in (foreign+local, local+foreign):
        both = command([stream, "--c-imports"], b"module mixed;"+body)
        assert both.count(b"ptr @cell_map, ptr @cell_unmap)") == 4  # 2 views, 2 bank callbacks
        assert both.count(b"ptr @lend_map, ptr @lend_unmap)") == 2
        modules.append((both, {"views", "cells", "lease"}))
    modules.append((command([stream, "--c-api"], b"module x;pub void f(slice<u8> a){}"), {"range", "stage"}))
    modules.append((command([stream, "--c-api"], b"module x;pub i32 f(){return 42;}"), set()))
    owner = b"module heap;i32 main(){auto p=alloc(42);free(p);return 0;}"
    modules.append((command([stream, "--print-result"], owner), {"cells", "lease"}))
    arena = b"module region;i32 main(){arena a{auto p=alloc(a,42);}return 0;}"
    modules.append((command([stream, "--print-result"], arena), set()))
    for mode in ("--transform", "--transform-aarch64"):
        modules.append((command([stream, mode], b"module x;i32 bytes_main(slice<u8> s){return 0;}"), {"admit"}))
    prefixes = (["queue"] * 5 + ["pages"] * 2 + ["views"] + ["tasks"] * 4
                + ["reads"] * 2 + ["files", "socks", "cells", "reaps", "gates", "stops"]
                + ["works", "works", "doors"] + ["slots"] * 3 + ["waits"] * 2 + ["buddy"] * 3
                + ["steps"] * 2 + ["joins"] * 3 + ["range", "stage"] + ["turns"] * 3
                + ["bytes", "parks", "ports", "admit", "teams", "apply", "plain", "times", "dgram", "peers", "flows"]
                + ["input", "tcpin", "drops", "wires", "loops", "batch", "drain", "forks", "audit", "roots", "roots", "lease", "dials", "dials", "dials", "audit", "opens", "shuts", "solos", "setup", "grant", "grant", "pumps", "snaps", "relay", "pinip", "pinok", "traps", "hexes", "picks", "saves", "pause", "lives", "lives", "flush", "frame", "frame", "local", "local", "image", "fetch", "serve", "pairs", "lbase", "lbase", "wopts", "probe", "track", "entry", "entry", "grnts", "ident", "facts", "child", "reply", "efdes", "query", "cmdls", "mcpin", "eopen", "estab", "edsel", "proof", "route", "prfix", "edits", "flags", "multi", "front", "front", "stdin", "argio", "trial", "pfile", "pfile", "paths", "spawn", "tools", "tools", "clock", "notes", "notes", "pulls", "pulls", "certs", "certs", "banks", "boots", "bound", "calls", "extra", "issue", "limit", "digit", "coord", "start", "purge", "purge", "txfer", "binds", "stamp", "rgate", "rkeys", "reach", "print", "exact", "slide", "split", "futex", "futex"] + ["crews"] * 3 + ["posts"] * 4 + ["gated", "birth", "fresh", "taddr", "fiber", "fiber", "vtime", "vtime", "trecd", "audit", "apply", "pgrnt", "peert", "peert", "clien", "clien"] + ["incom"] * 3 + ["dnsup"] * 5 + ["udpio"] * 2 + ["servr"] * 2 + ["quota"] * 3 + ["wakes", "authz", "creds", "twait", "targs", "allow", "trace", "trace", "revok"])
    for i, prefix in enumerate(prefixes):
        expected = re.sub(rb"@f\d+\(", f"@{prefix}{i}(".encode(), definitions[i], count=1)
        if prefix in ("range", "stage", "admit", "plain", "traps", "extra", "taddr", "trecd"):
            expected = expected.replace(b'"no-builtins" {', b'"no-builtins" "warn-stack-size"="8192" {', 1)
        if prefix == "traps":
            expected, count = re.subn(rb"call void @guard\([^\n]+\)\nunreachable\n", b"ret i64 7\n", expected)
            assert count == 2
        if prefix in ("admit", "plain", "extra", "taddr", "trecd"):
            expected, count = re.subn(rb"call void @guard\([^\n]+\)\nunreachable\n", b"ret i64 0\n", expected)
            assert count == {"admit": 14, "plain": 27, "extra": 8, "taddr": 11, "trecd": 15}[prefix]
        if prefix in ("range", "stage"):
            labels = iter(f"%failure{j}".encode() for j in range(10))

            def returning_guard(match):
                label = next(labels)
                return label + b" = call i64 " + match[1] + b"\nret i64 " + label + b"\n"

            expected, count = re.subn(rb"call void (@guard\([^\n]+\))\nunreachable\n", returning_guard, expected)
            assert count == (10 if prefix == "range" else 2)
        if prefix == "trace":
            assert all(unit.count(expected)==1 for unit in trace_team) and expected not in async_team
        if prefix in ("twait", "wakes", "crews", "posts"):
            assert async_team.count(expected) == 1, i
        if prefix in ("gated", "fresh"):
            assert expected not in threaded[0] and threaded[1].count(expected) == 1, i
        if prefix in ("futex", "birth", "taddr", "trecd", "audit", "apply"):
            assert all(unit.count(expected) == 1 for unit in threaded), i
        if prefix in ("crews", "posts"):
            assert threaded[0].count(expected) == 1 and expected not in threaded[1], i
        for module, role in modules:
            # Ordinary executables have a text channel. ABI wrappers
            # return status directly and cannot enter the reporter.
            present = b"define internal void @report(" in module if prefix == "plain" else prefix in role
            if prefix == "flush":
                present = b"define internal void @write(" in module
            if prefix == "print":
                present = b"call void @print(i32 %result)" in module
            if prefix == "exact":
                present = b"define internal i1 @equals(" in module
            assert module.count(expected) == present, (prefix, i, role)
    groups = (b"pool", b"task", b"view", b"fifo", b"read", b"file", b"sock", b"heap",
              b"reap", b"gate", b"stop", b"work", b"door", b"slot", b"wait", b"live", b"mark", b"span",
              b"prep", b"done", b"join", b"take", b"args", b"copy", b"turn", b"byte", b"park", b"port", b"core", b"isol", b"send", b"line", b"time", b"pack", b"peer", b"data",
              b"emit", b"name", b"drop", b"wire", b"loop", b"team", b"halt", b"fork", b"scan", b"root", b"bank", b"dial", b"jobs", b"open", b"shut", b"solo", b"init", b"auth", b"pump", b"snap", b"xchg", b"pins", b"addr", b"fail", b"hexs", b"opts", b"save", b"sess", b"life", b"flow", b"chan", b"cred", b"swap", b"load", b"serv", b"pair", b"leaf", b"wopt", b"prob", b"rows", b"entr", b"perm", b"dirs", b"info", b"edit", b"resp", b"efds", b"mcpq", b"argv", b"msrc", b"eopn", b"estr", b"esel", b"prfs", b"edir", b"pref", b"duet", b"sopt", b"mopt", b"srvc", b"sget", b"targ", b"imgs", b"pbuf", b"path", b"exec", b"tool", b"tick", b"rept", b"pull", b"cert", b"memo", b"boot", b"caps", b"nctl", b"dmsg", b"derr", b"test", b"nums", b"prev", b"main", b"wipe", b"step", b"bind", b"msec", b"rarg", b"rkey", b"proj", b"prnt", b"word", b"cols", b"eofs", b"ftex", b"crew", b"post", b"poll", b"born", b"once", b"seek", b"fibr", b"jump", b"lane", b"owns", b"seal", b"pgrt", b"dest", b"vnam", b"recv", b"dnsq", b"udpp", b"stls", b"srve", b"wake", b"mtls", b"mtld", b"twai", b"thop", b"cnam", b"tlog", b"crls")
    markers = [b"    //+" + group + b"\n    //|\n" for group in groups]
    compact = b"".join(markers)
    stale = command([pack, "--modules"], compact + b"\0" + pack_ir)
    # The parser can reuse validated boundaries, never rendered bytes.
    # Check every group in reverse order and then alternate between
    # both ends. The proof of identity is the original ordered expansion.
    sections = re.split(rb"(?m)(?=^    //\+[a-z]{4}\n)", stale)[1:]
    assert len(sections) == len(markers)
    for group, section in zip(groups, sections):
        assert section.startswith(b"    //+" + group + b"\n")
    reverse = list(reversed(range(len(groups))))
    mixed = [i for pair in zip(reverse, range(len(groups))) for i in pair][:len(groups)]
    for order in (reverse, mixed):
        shuffled = b"".join(markers[i] for i in order)
        expected = b"".join(sections[i] for i in order)
        assert command([pack, "--modules"], shuffled + b"\0" + pack_ir) == expected
        assert command([pack, "--archive"], b"PKC1" + expected + b"\0" + pack_ir + b"\0END1") == b""
    # Late groups force an initial pass across both large functions.
    # Each fits on its own, but together they must still fail the group
    # output limit when revisited. Never publish a partial expansion.
    enlarged = pack_ir
    for entry in definitions[:2]:
        enlarged = enlarged.replace(entry, entry.replace(b"\n", b"\n" + b" " * 135000 + b"\n", 1), 1)
    late_first = b"".join(reversed(markers))
    assert command([pack, "--modules"], late_first + b"\0" + enlarged, 2) == b""
    assert command([pack, "--archive"], b"PKE1" + late_first + b"\0" + enlarged + b"\0END1", 2) == b""
    # Even a second separator beyond the checked definitions is invalid.
    assert command([pack, "--modules"], late_first + b"\0" + pack_ir + b"\0junk", 2) == b""
    pair = compact + b"\0" + pack_ir + b"\0END1"
    assert command([pack, "--archive"], b"PKE1"+pair) == stale
    assert command([pack, "--archive"], b"PKC1"+pair, 1) == b""
    full = stale.ljust(4194303) + b"\n"
    tail = b"\0" + pack_ir + b"\0END1"
    assert command([pack, "--archive"], b"PKC1" + full + tail) == b""
    assert command([pack, "--archive"], b"PKC1" + full + b"\n" + tail, 2) == b""
    for broken in (pair, b"PKX1"+pair, b"PKC1", b"PKE1"+pair[:-1], b"PKC1"+pair[:-5],
                   b"PKC1"+compact[:-1]+b"\0"+pack_ir+b"\0END1",
                   b"PKC1"+compact+b"\0"+pack_ir[:-1]+b"\0END1",
                   b"PKC1"+pair+b"x", b"PKC1"+compact+b"\0"+pack_ir[:pack_ir.index(definitions[43])]+b"\0END1",
                   b"PKE1"+pair.replace(b"END1", b"STOP"), b"PKE1"+pair+b"\0END1",
                   b"PKC1"+b"x"*4194305+pair, b"PKC1"+b"x"*8388605):
        assert command([pack, "--archive"], broken, 2) == b""
    for i, literal in ((0, b"65536"), (5, b"4096"), (7, b"1048576"), (9, b"18446744073709551615"),
                       (13, b"11"), (14, b"32768"), (15, b"2147483647"), (16, b"1055"),
                       (17, b"2147483647"), (18, b"16"), (19, b"512"), (20, b"65536"),
                       (21, b"65536"), (22, b"512"), (23, b"16"), (24, b"9223372036854775807"),
                       (25, b"9223372036854775807"), (26, b"60000"), (27, b"16"),
                       (28, b"65536"), (29, b"32768"), (30, b"294912"), (31, b"16384"),
                       (32, b"16384"), (33, b" 4\n"), (34, b" 6\n"), (35, b"8192"), (36, b"1048576"), (37, b"1048576"),
                       (38, b" 0\n"), (39, b" 5\n"), (40, b" 6\n"), (41, b"32768"), (42, b"4294967295"),
                       (43, b"115"), (44, b"1152921504606846975"), (45, b"264"), (46, b"65537"),
                       (48, b"60000"), (49, b"65507"), (50, b"-13"), (51, b"65536"),
                       (52, b"255"), (53, b"2147483647"), (54, b" 0\n"),
                       (55, b"2147483647"), (56, b" 2\n"), (57, b"1048928"), (58, b"1048928"),
                       (59, b" 16\n"), (60, b"2147483648"), (61, b"8527872"), (62, b" 1\n"), (63, b"8440"),
                       (64, b"65536"), (65, b"4095"), (66, b"16777343"), (67, b"2147483648"), (68, b"526337"), (69, b" 2\n"), (70, b"65536"), (71, b" 34\n"), (72, b" 128\n"), (73, b" 772\n"), (74, b"16384"), (75, b"4194305"), (76, b" 772\n"),
                       (77, b"65535"), (78, b"65535"), (79, b" 256\n"), (80, b"65536"), (81, b"32768"), (82, b"32770"), (83, b" 10\n"), (84, b" 99\n"), (85, b" 256\n"), (86, b"67108864"), (87, b" 1000\n"), (88, b" 30000\n"), (89, b" 12\n"), (90, b" 64\n"), (91, b"59768832"), (92, b"4194305"), (93, b" 8\n"), (94, b"65536"), (95, b"255"), (96, b" 68\n"), (97, b" 76\n"), (98, b"2052"), (99, b"4096"), (100, b"4096"), (101, b" 1\n"), (102, b" 7\n"), (103, b" 3\n"), (104, b"4194305"), (105, b"62914560"), (106, b"12582913"), (107, b"8192"), (108, b"8193"), (109, b" 47\n"), (110, b"4194305"), (111, b"4096"), (112, b"400001"), (113, b" 86\n"), (114, b"8193"), (115, b"67108864"), (116, b" 57\n"), (117, b" 76\n"), (118, b" 149\n"), (119, b" 76\n"), (120, b" 85\n"), (121, b" 86\n"), (122, b"8388609"), (123, b"32768"), (124, b" 31\n"), (125, b"4096"), (126, b"4194305"), (127, b" 131\n"), (128, b" 99\n"), (129, b" 47\n"), (130, b"67108864"), (131, b"709551615"), (132, b"2147483648"), (133, b"32768"), (134, b"4088"), (135, b"32768"), (136, b"32768"), (137, b"8192"), (138, b"53477376"), (139, b"8192"), (140, b" 147\n"), (141, b" 3232\n"), (142, b" 4097\n"), (143, b" 10000\n"), (144, b" 16785408\n"), (145, b" 1000000000\n"), (146, b" 48238592\n"), (147, b" 12582912\n"), (148, b" 16384\n"), (149, b" 1\n"), (150, b" 9223372036854775807\n"), (151, b" 16777343\n"), (152, b" 9223372036854774\n"), (153, b" 3\n"), (154, b" 8\n"), (155, b" 294912\n"), (156, b" 4294967295\n"), (157, b" 131072\n"), (158, b" 524288\n"), (159, b" 4294967294\n"), (160, b" -11\n"), (161, b" -110\n"),
                       (162, b" 268435456\n"), (163, b" 3\n"), (164, b" 268435456\n"),
                       (165, b" -4\n"), (166, b" 3\n"), (167, b" 2\n"), (168, b" 2\n"),
                       (169, b" 1\n"), (170, b" 8388608\n"), (171, b" 16777216\n"), (172, b" 16777184\n"),
                       (173, b" 8392704\n"), (174, b" 8392704\n"),
                       (175, b" 4294967295\n"), (176, b" 1\n"), (177, b" 16777184\n"), (178, b" 2147483648\n"), (179, b" 4194304\n"), (180, b" 95\n"), (181, b" 65535\n"), (182, b" 60000\n"), (183, b" 253\n"), (184, b" 772\n"),
                       (185, b" 28\n"), (186, b" 60000\n"), (187, b" 60000\n"),
                       (188, b" 253\n"), (189, b" 60000\n"), (190, b" 299\n"),
                       (191, b" 28\n"), (192, b" 299\n"),
                       (193, b" 28\n"), (194, b" 65507\n"),
                       (195, b" 45\n"), (196, b" 772\n"),
                       (197, b" 64\n"), (198, b" 4\n"), (199, b" 64\n"), (200, b" 3\n"), (201, b" 3\n"), (202, b" 45\n"), (203, b" -110\n"), (204, b" 156\n"), (205, b" 34\n"),
                       (206, b" 4096\n"), (207, b" 229376\n"), (208, b" 2097152\n")):
        changed = pack_ir.replace(definitions[i], definitions[i].replace(literal, b"999", 1))
        assert changed != pack_ir
        assert command([pack, "--check-modules"], stale + b"\0" + changed, 1) == b""
        if i in (41, 42, 43, 44, 45, 46, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72, 73, 74, 75, 76, 77, 78, 79, 80, 81, 82, 83, 84, 85, 86, 87, 88, 89, 90, 91, 92, 93, 94, 95, 96, 97, 98, 99, 100, 101, 102, 103, 104, 105, 106, 107, 108, 109, 110, 111, 112, 113, 114, 115, 116, 117, 118, 119, 120, 121, 122, 123, 124, 125, 126, 127, 128, 129, 130, 131, 132, 133, 134, 135, 136, 137, 138, 139, 140, 141, 142, 143, 144, 145, 146, 147, 148, 149, 150, 151, 152, 153, 154, 155, 156, 157, 158, 159, 160, 161, 162, 163, 164, 165, 166, 167, 168, 169, 170, 171, 172, 173, 174, 175, 176, 177, 178, 179, 180, 181, 182, 183, 184, 185, 186, 187, 188, 189, 190, 191, 192, 193, 194, 195, 196, 197, 198, 199, 200, 201, 202, 203, 204, 205, 206, 207, 208):
            assert command([pack, "--archive"], b"PKC1"+stale+b"\0"+changed+b"\0END1", 1) == b""
    for marker in markers:
        for malformed in (compact + marker, compact.replace(marker, b"")):
            assert command([pack, "--modules"], malformed + b"\0" + pack_ir, 2) == b""
    # Reject mismatched signatures, swapped targets, malformed spans
    # or a guard that could return into the old unreachable instruction.
    # Visit this policy first so each rejected variant stops early.
    def starting_at(group):
        i = groups.index(group)
        return b"".join(markers[i:] + markers[:i])

    reordered = starting_at(b"args")
    assert command([pack, "--modules"], reordered + b"\0" + pack_ir).startswith(b"    //+args")
    original = definitions[36]
    for pattern, replacement in (
        (rb"i1 %p", b"i32 %p"),
        (rb'"no-builtins"', b'"other"'),
        (rb"br i1 %x(\d+), label %b(\d+), label %b(\d+)", rb"br i1 %x\1, label %b\3, label %b\2"),
        (rb"b\d+:\ncall void @guard", b"b999:\ncall void @guard"),
        (rb"i1 false, i32 11,", b"i1 true, i32 11,"),
        (rb"i32 11, i32 \d+, i32 \d+", b"i32 1, i32 11, i32 12"),
        (rb"i32 11, i32 \d+, i32 \d+", b"i32 11, i32 42, i32 0"),
        (rb"i32 11, i32 \d+, i32 \d+", b"i32 11, i32 0, i32 999999999999"),
        (rb"call void @guard\([^\n]+\)\nunreachable", b"ret i64 0"),
        (rb"unreachable", b"ret i64 0"),
        (rb"unreachable\nb\d+:", b"unreachable\nb0:"),
    ):
        modified = re.sub(pattern, replacement, original, count=1)
        assert modified != original
        invalid = reordered + b"\0" + pack_ir.replace(original, modified)
        assert command([pack, "--modules"], invalid, 2) == b"", pattern
        assert command([pack, "--archive"], b"PKC1"+invalid+b"\0END1", 2) == b"", pattern
    # No library guard may run between acquisition and release. Move
    # a real callback before the size guard and reject that order even
    # though the number and shapes of failure blocks are unchanged.
    original = definitions[37]
    early = re.search(rb"^%x\d+ = call i64 %x\d+\([^\n]+\)\n", original, re.M)[0]
    reordered_call = original.replace(early, b"", 1).replace(b"body:\n", b"body:\n"+early, 1)
    for modified in (reordered_call,
                     original.replace(b"call void %x", b"call i64 %x", 1),
                     original.replace(b"i32 %next, i64 %x", b"i32 0, i64 %x", 1),
                     original.replace(early, early.replace(b")", b", i64 %x1)")),
                     original.replace(b"ptr %p", b"i64 %p", 1),
                     original.replace(b"@llvm.umul", b"@llvm.uadd", 1),
                     original.replace(b"unreachable", b"ret i64 0", 1)):
        assert modified != original
        invalid = reordered + b"\0" + pack_ir.replace(original, modified)
        assert command([pack, "--modules"], invalid, 2) == b""
        assert command([pack, "--archive"], b"PKC1"+invalid+b"\0END1", 2) == b""
    # Task and endpoint policies must keep their scalar and callback slots.
    # A nonlocal function reference or missing policy is also invalid.
    task_first = starting_at(b"turn")
    assert command([pack, "--modules"], task_first + b"\0" + pack_ir).startswith(b"    //+turn")
    for original in definitions[38:44]:
        for modified in (original.replace(b"ptr %p", b"i64 %p", 1),
                         original.replace(b"@guard", b"@f1", 1), b""):
            assert modified != original
            invalid = task_first + b"\0" + pack_ir.replace(original, modified)
            assert command([pack, "--modules"], invalid, 2) == b""
            assert command([pack, "--archive"], b"PKC1"+invalid+b"\0END1", 2) == b""
    original = definitions[44]
    core_first = starting_at(b"core")
    for modified in (original.replace(b"i64 %p", b"ptr %p", 1),
                     original.replace(b"i1 false, i32 2,", b"i1 false, i32 1,", 1),
                     original.replace(b"unreachable", b"ret i64 1", 1),
                     original.replace(b"@guard", b"@f1", 1), b""):
        assert modified != original
        invalid = core_first + b"\0" + pack_ir.replace(original, modified)
        assert command([pack, "--modules"], invalid, 2) == b""
        assert command([pack, "--archive"], b"PKC1"+invalid+b"\0END1", 2) == b""
    original = definitions[79]
    for modified in (original.replace(b"ptr %p", b"i64 %p", 1),
                     original.replace(b"i64 %p", b"ptr %p", 1),
                     original.replace(b"i1 false, i32 2,", b"i1 false, i32 1,", 1),
                     original.replace(b"unreachable", b"ret i64 7", 1),
                     original.replace(b"@guard", b"@f1", 1), b""):
        assert modified != original
        invalid = starting_at(b"fail") + b"\0" + pack_ir.replace(original, modified)
        assert command([pack, "--modules"], invalid, 2) == b""
        assert command([pack, "--archive"], b"PKC1"+invalid+b"\0END1", 2) == b""
    original = definitions[47]
    for modified in (original.replace(b"{ ptr, i64 }", b"i64", 1),
                     original.replace(b"i1 false, i32 6,", b"i1 false, i32 1,", 1),
                     original.replace(b"unreachable", b"ret i64 1", 1),
                     original.replace(b"@guard", b"@f1", 1), b""):
        assert modified != original
        invalid = starting_at(b"line") + b"\0" + pack_ir.replace(original, modified)
        assert command([pack, "--modules"], invalid, 2) == b""
        assert command([pack, "--archive"], b"PKC1"+invalid+b"\0END1", 2) == b""
    for i, group in ((45, b"isol"), (46, b"send"), (48, b"time"), (49, b"pack"), (50, b"peer"), (51, b"data"),
                     (52, b"emit"), (53, b"name"), (54, b"drop"),
                     (55, b"wire"), (56, b"loop"), (57, b"team"), (58, b"halt"), (59, b"fork"), (60, b"scan"),
                     (61, b"root"), (62, b"root"), (63, b"bank"), (64, b"dial"), (65, b"dial"), (66, b"dial"), (67, b"jobs"),
                     (68, b"open"), (69, b"shut"), (70, b"solo"), (71, b"init"), (72, b"auth"), (73, b"auth"), (74, b"pump"), (75, b"snap"), (76, b"xchg"),
                     (77, b"pins"), (78, b"addr"), (80, b"hexs"), (81, b"opts"), (82, b"save"), (83, b"sess"), (84, b"life"), (85, b"life"), (86, b"flow"), (87, b"chan"), (88, b"chan"), (89, b"cred"), (90, b"cred"), (91, b"swap"), (92, b"load"), (93, b"serv"), (94, b"pair"), (95, b"leaf"), (96, b"leaf"), (97, b"wopt"), (98, b"prob"), (99, b"rows"), (100, b"entr"), (101, b"entr"), (102, b"perm"), (103, b"dirs"), (104, b"info"), (105, b"edit"), (106, b"resp"), (107, b"efds"), (108, b"mcpq"), (109, b"argv"), (110, b"msrc"), (111, b"eopn"), (112, b"estr"), (113, b"esel"), (114, b"prfs"), (115, b"edir"), (116, b"pref"), (117, b"duet"), (118, b"sopt"), (119, b"mopt"), (120, b"srvc"), (121, b"srvc"), (122, b"sget"), (123, b"targ"), (124, b"imgs"), (125, b"pbuf"), (126, b"pbuf"), (127, b"path"), (128, b"exec"), (129, b"tool"), (130, b"tool"), (131, b"tick"), (132, b"rept"), (133, b"rept"), (134, b"pull"), (135, b"pull"), (136, b"cert"), (137, b"cert"), (138, b"memo"), (139, b"boot"), (140, b"caps"), (141, b"nctl"), (142, b"dmsg"), (143, b"derr"), (144, b"test"), (145, b"nums"), (146, b"prev"), (147, b"main"), (148, b"wipe"), (149, b"wipe"), (150, b"step"), (151, b"bind"), (152, b"msec"), (153, b"rarg"), (154, b"rkey"), (155, b"proj"), (156, b"prnt"), (157, b"word"), (158, b"cols"), (159, b"eofs"), (160, b"ftex"), (161, b"ftex"),
                     (162, b"crew"), (163, b"crew"), (164, b"crew"),
                     (165, b"post"), (166, b"post"), (167, b"post"), (168, b"post"), (169, b"poll"), (170, b"born"), (171, b"once"), (172, b"seek"),
                     (173, b"fibr"), (174, b"fibr"), (175, b"jump"), (176, b"jump"), (177, b"lane"), (178, b"owns"), (179, b"seal"), (180, b"pgrt"), (181, b"dest"), (182, b"dest"), (183, b"vnam"), (184, b"vnam"),
                     (185, b"recv"), (186, b"recv"), (187, b"recv"),
                     (188, b"dnsq"), (189, b"dnsq"), (190, b"dnsq"), (191, b"dnsq"), (192, b"dnsq"),
                     (193, b"udpp"), (194, b"udpp"),
                     (195, b"stls"), (196, b"stls"),
                     (197, b"srve"), (198, b"srve"), (199, b"srve"), (200, b"wake"), (201, b"mtls"), (202, b"mtld"), (203, b"twai"), (204, b"thop"), (205, b"cnam"),
                     (206, b"tlog"), (207, b"tlog"), (208, b"crls")):
        original = definitions[i]
        # Some policies have no callback pointer to corrupt.
        wrong_type = (original.replace(b"i64 %p", b"i32 %p", 1) if i in (115, 140, 145, 146, 158, 159, 165, 172, 177, 193)
                      else original.replace(b"ptr %p", b"i64 %p", 1))
        # A policy taking only a callback has no scalar to replace.
        other_type = (original.replace(b"i64 %p", b"ptr %p", 1) if b"i64 %p" in original.split(b"\n", 1)[0]
                      else original.replace(b"ptr %p", b"i32 %p", 1))
        changes = [wrong_type, other_type,
                   original.replace(b"@guard", b"@f1", 1), b""]
        if 160 <= i <= 208:
            result, wrong = (b"i64", b"i1") if i in (161, 166, 170, 172, 173, 177, 178, 179, 180, 181, 182, 185, 186, 187, 188, 189, 190, 191, 192, 193, 194, 197, 198, 199, 200, 203, 206, 207) else (b"i1", b"i64")
            changes.append(original.replace(b"internal " + result, b"internal " + wrong, 1))
        if i in (142, 145):
            changes.append(original.replace(b"{ ptr, i64 }", b"i64", 1))
        if i in (172, 177):
            changes.extend((original.replace(b"i1 false, i32 2,", b"i1 false, i32 1,", 1),
                            original.replace(b"unreachable", b"ret i64 1", 1),
                            original.replace(b"@guard", b"@taddr172" if i == 172 else b"@trecd177", 1)))
        if i == 142:
            changes.extend((original.replace(b"i1 false, i32 6,", b"i1 false, i32 1,", 1),
                            original.replace(b"unreachable", b"ret i64 1", 1)))
        for modified in changes:
            assert modified != original
            invalid = starting_at(group) + b"\0" + pack_ir.replace(original, modified)
            assert command([pack, "--modules"], invalid, 2) == b""
            assert command([pack, "--archive"], b"PKC1"+invalid+b"\0END1", 2) == b""
    foreign = pack_ir.replace(definitions[1], definitions[1].replace(b"@guard", b"@f123", 1))
    assert command([pack, "--archive"], b"PKC1"+compact+b"\0"+foreign+b"\0END1", 2) == b""
    for malformed in (compact, compact + b"\0", compact + b"\0" + foreign,
                      compact + b"\0" + pack_ir + b"\0other",
                      compact + b"\0" + pack_ir[:pack_ir.index(definitions[16])],
                      compact + b"\0" + pack_ir[:pack_ir.index(definitions[19])],
                      compact + compact + b"\0" + pack_ir):
        assert command([pack, "--modules"], malformed, 2) == b""


def main():
    tools = tool_env()
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="process map ") as tmp:
        folder = Path(tmp)
        compiler = command([SEEDS[-1], "emit-llvm", ROOT / "compiler/seed.c100", "--compiler"])
        _, stream = compile_module(folder, "compiler", compiler, 0, tools)
        exercise(folder, stream, tools)
        joined_threads(folder, stream, tools)
        reusable_threads(folder, stream, tools)
        from test_worker_limits import exercise_limits
        from test_worker_sample import exercise_sample
        with tempfile.TemporaryDirectory(dir=folder) as isolated:
            exercise_limits(Path(isolated), stream, tools)
            exercise_sample(Path(isolated), stream, tools)
        inherited_links(folder, stream, tools)
        imported_outcome(folder, stream, tools)
        trap_routing(folder, stream, tools)
        image_swap(folder, compiler, tools)
        project_files(folder, stream, tools)
        project_windows(folder, stream, tools)
        task_queries(folder, stream, tools)
        source_input(folder, stream, tools)
        service_startup(folder, stream, tools)
        diagnostic_failures(folder, stream, tools)
        product_numbers(folder, stream, tools)
        fixture_faults(folder, stream, tools)
        multi_options(folder, stream, tools)
        single_options(folder, stream, tools)
        pair_startup(folder, stream, tools)
        startup_prefix(folder, stream, tools)
        editor_routing(folder, stream, tools)
        editor_startup(folder, stream, tools)
        mcp_source(folder, compiler, tools)
        mcp_requests(folder, stream)
        editor_arguments(folder, compiler, tools)
        editor_descriptors(folder, compiler, tools)
        editor_child(folder, compiler, tools)
        directory_identity(folder, compiler, tools)
        entry_snapshots(folder, stream)
        watch_writer(folder, compiler, tools)
        watch_probe(folder, compiler, tools)
        certificate_reads(folder, stream, tools)
        protocol_input(folder, stream, tools)
        live_coordinates(folder, stream, tools)
        session_reports(folder, stream, tools)
        server_modes(folder, stream)
        session_setup(folder, compiler, tools)
        session_exchange(folder, compiler, tools)
        range_claims(folder, stream, tools)
        malformed_outcomes(folder, stream, tools)
        publication_faults(folder, stream, tools)
        pool_pressure(folder, stream, tools)
        checked_policy(folder, stream, tools)
    print("Checked C100 policy, serial, pooled and isolated workers, ordered cancellation, traps, cleanup and rollback passed")


if __name__ == "__main__":
    main()
