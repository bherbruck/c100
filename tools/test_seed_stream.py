"""Exercise the installed single-module compiler without a C runtime."""
import json
import os
import re
import resource
import signal
import time
import struct
from pathlib import Path
import subprocess
import tempfile
from test_seed_native import BUILD, ROOT, SEEDS, ZERO, run, tool_env


def command(args, data=b"", status=0):
    p = subprocess.run(args, input=data, capture_output=True, timeout=180,
                       env={"PATH": "", "LC_ALL": "C"})
    assert p.returncode == status, (args, p.returncode, p.stderr[:500])
    if status:
        assert not p.stdout, (args, "published a partial module")
        return p.stderr
    assert not p.stderr, (args, p.stderr[:500])
    return p.stdout


def compile_module(folder, name, module, level, tools):
    obj, exe = folder / (name + ".o"), folder / name
    command([tools["C100_LLC"], "-filetype=obj", f"-O={level}", "-o", obj, "-"], module)
    command([tools["C100_LD"], "-static", "-e", "_start", "--build-id=none",
             "--fatal-warnings", "-o", exe, obj])
    return obj, exe


def check(folder, first, source, level, tools):
    module = first
    initial = None
    for generation in range(1, 4):
        obj, exe = compile_module(folder, f"s{generation}", module, level, tools)
        result = (obj.read_bytes(), exe.read_bytes())
        if initial is None:
            initial = result
        assert result == initial, (generation, "object or executable mismatch")
        module = command([exe, "--compiler"], source)
        assert module == first, (generation, "compiler changed its own translation")

    frame_limit(folder, exe, level, tools)
    cell_bounds(folder, first, level, tools)
    pair_bounds(folder, first, level, tools)
    snapshot_reads(folder, first, level, tools)
    source_edges(folder, first, level, tools)
    output_writes(folder, first, level, tools)
    option_matches(folder, first, level, tools)
    packet_exchange(folder, first, level, tools)
    root_scope_lookup(folder, exe, level, tools)
    library(folder, exe, level, tools)
    services(folder, exe)
    declaration_walk(exe)
    high_tokens(folder, exe, level, tools)
    tasks(folder, exe, level, tools)
    specializations(folder, exe, level, tools)
    tagged_callbacks(folder, exe, level, tools)
    acceptance(folder, exe, level, tools)
    fixture_limits(folder, exe, level, tools)
    printed_results(folder, exe, level, tools)

    # The last executable has no host driver. Require the same result
    # on an ordinary input and the exact diagnostic on rejection.
    midpoint = ROOT / "examples/midpoint.c100"
    ir = command([exe, "--print-result"], midpoint.read_bytes())
    assert ir == command([SEEDS[-1], "emit-llvm", midpoint, "--print-result"])
    _, mid = compile_module(folder, "midpoint", ir, level, tools)
    assert command([mid]) == b"0\n"
    assert command([exe], b"module bad; i32 main(){return true;}", 1) == b"E0400 at [30,34)\n"
    assert command([exe], b"module bad; i32 main(){return 2147483648;}", 1) == b"E0401 at [30,40)\n"
    # Diagnosis after an entire function was emitted must discard it too.
    late = b"module bad; i32 one(){return 1;} i32 main(){return true;}"
    pos = late.index(b"true")
    assert command([exe], late, 1) == f"E0400 at [{pos},{pos+4})\n".encode()
    command([exe, "--unknown"], source, 2)
    command([exe, "--print-result", "--compiler"], source, 2)
    source_limits(folder, exe, level)
    print(f"Direct compiler -O{level} passed three generations, application and rejection checks")


def printed_results(folder, compiler, level, tools):
    signed = b"module small; i32 main(){return -2147483648;}"
    task = b"module large; async u32 answer(){await yield_now();return 4294967295;}"
    for source, flags, first in [(signed, [], -2147483648), (task, ["--async", "answer"], 4294967295)]:
        plain = command([compiler, *flags], source)
        assert b"@print156(" not in plain and b"@print(" not in plain
        module = command([compiler, *flags, "--print-result"], source)
        assert module.count(b"define internal i64 @print156(") == 1
        # Exercise identical raw words under both entry signatures. Keep
        # the real call first, including the task's full unsigned result.
        values = [0, 9, 10, 99, 100, 2147483647, -2147483648, -100, -10, -1]
        call = b"call void @print(i32 %result)\n"
        assert module.count(call) == 1
        extra = b"".join(f"call void @print(i32 {n})\n".encode() for n in values)
        _, exe = compile_module(folder, "printed", module.replace(call, call+extra), level, tools)
        if flags:
            values = [n & 0xffffffff for n in values]
        assert command([exe]) == b"".join(f"{n}\n".encode() for n in [first, *values])
        proc = subprocess.run([exe], capture_output=True, timeout=10,
                              env={"PATH": ""}, preexec_fn=lambda: os.close(1))
        assert (proc.returncode, proc.stdout, proc.stderr) == (2, b"", b"")


def option_matches(folder, module, level, tools):
    # Probe the real matcher independently of service selection. Every
    # compiler option must compare exactly, including shared prefixes.
    constants = dict(re.findall(rb'^@(\w+) = private constant \[\d+ x i8\] c"([^"]*)\\00"',
                                module, re.M))
    words = {b"--tls", b"--input-file", constants[b"require_flag"]}
    for table in (b"task_keys", b"single_keys"):
        row, = [line for line in module.splitlines() if line.startswith(b"@"+table+b" = ")]
        entries = re.findall(rb"ptr @(\w+)", row)
        assert entries and len(entries) == row.count(b"ptr @")
        words.update(constants[key] for key in entries)
    triples = []
    for word in sorted(words):
        for value in (word, b"", word[:-1], word+b"x", word+b"\xff", word.upper()):
            triples.extend((value, word, b"1" if value == word else b"0"))
    probe = adapter_probe(module, (b"exit", b"task_fetch", b"exact157", b"equals"))
    probe += b"""
define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {
  call void @exit(i32 98)
  unreachable
}
define void @c100_start(ptr %stack) noreturn {
entry:
  %argc = load i64, ptr %stack
  %args = getelementptr ptr, ptr %stack, i64 1
  br label %loop
loop:
  %i = phi i64 [1, %entry], [%next, %check]
  %done = icmp eq i64 %i, %argc
  br i1 %done, label %pass, label %check
check:
  %arg = getelementptr ptr, ptr %args, i64 %i
  %key = getelementptr ptr, ptr %arg, i64 1
  %out = getelementptr ptr, ptr %arg, i64 2
  %text = load ptr, ptr %arg
  %name = load ptr, ptr %key
  %answer = load ptr, ptr %out
  %digit = load i8, ptr %answer
  %expected = icmp eq i8 %digit, 49
  %match = call i1 @equals(ptr %text, ptr %name)
  %ok = icmp eq i1 %expected, %match
  %next = add i64 %i, 3
  br i1 %ok, label %loop, label %fail
fail:
  call void @exit(i32 99)
  unreachable
pass:
  call void @exit(i32 0)
  unreachable
}
"""
    _, exe = compile_module(folder, "option-matches", probe, level, tools)
    command([exe, *triples])


def fixture_limits(folder, compiler, level, tools):
    zero = (ROOT / "tests/cases/zero.c100").read_bytes()
    raw = command([compiler, "--print-result"], zero)
    guarded = command([compiler, "--test-print-result"], zero)
    assert b"c100_fixture" not in raw and b"callq c100_fixture" in guarded
    _, product = compile_module(folder, "guarded", guarded, level, tools)
    assert command([product]) == command([compiler, "--test-interpret"], zero) == b"0\n"

    def inherited():
        # Neither an ignored signal nor a blocked signal may suppress a limit.
        for sig in (signal.SIGALRM, signal.SIGXFSZ):
            signal.signal(sig, signal.SIG_IGN)
        signal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGALRM, signal.SIGXFSZ])
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))

    # A stricter caller limit must win. Test each path with regular output.
    for args in ([product], [compiler, "--test-interpret"]):
        with (folder / "fixture.out").open("wb") as out:
            result = subprocess.run(args, input=zero, stdout=out, stderr=subprocess.PIPE,
                                    preexec_fn=inherited, timeout=20)
            assert result.returncode == -signal.SIGXFSZ, result
            assert out.tell() == 0

    if level != 2:
        return
    # Stall the compiler before EOF. Run a busy native fixture concurrently.
    src = b"module busy; i32 main(){while(true){}return 1;}"
    _, busy = compile_module(folder, "busy-guarded",
                             command([compiler, "--test-print-result"], src), level, tools)
    workers = []
    try:
        for args in ([compiler, "--test-interpret"], [busy]):
            start = time.monotonic()
            child = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, preexec_fn=inherited)
            workers.append((start, child))
        for start, child in workers:
            assert child.wait(timeout=25) == -signal.SIGALRM, (child.args, child.returncode)
            assert time.monotonic() - start >= 14
            assert child.communicate() == (b"", b"")
    finally:
        for _, child in workers:
            if child.poll() is None:
                child.kill()
            child.communicate()


def frame_limit(folder, compiler, level, tools):
    # Only a malformed caller can supply UINT32_MAX. Adding one to it
    # before checking would make that request look like a fresh stack.
    source = b"module limit;i32 main(){return 42;}"
    ir = command([compiler, "--print-result"], source)
    entry = b"%result = call i32 @f5(i32 0)"
    assert ir.count(entry) == 1
    for depth in (511, 512, -1):
        variant = ir.replace(entry, entry[:-2] + str(depth).encode() + b")")
        _, exe = compile_module(folder, "frame", variant, level, tools)
        if depth == 511:
            assert command([exe]) == b"42\n"
        else:
            assert command([exe], status=101) == b"T0011 at [13,35)\n"


def adapter_probe(module, names):
    def function(name):
        line = next(s for s in module.splitlines() if s.startswith(b"define internal ") and b"@"+name+b"(" in s)
        start = module.index(line)
        return module[start:module.index(b"\n}", start)+3]

    probe = module[:module.index(b"@fixture_default =")]
    probe += b"".join(s for s in module.splitlines(keepends=True)
                      if s.startswith((b"declare ", b"@meta =")))
    for name in names:
        probe += function(name)
    return probe + function(b"live_sys").replace(b"@live_sys(", b"@kernel(")


def packet_exchange(folder, module, level, tools):
    """Check frame sizes, close order and publication with faulting operations."""
    probe = adapter_probe(module, (b"exit", b"relay76", b"native_packet"))
    probe += b"""
@case = internal global i64 0
@trace = internal global i64 0
@request = internal global [772 x i8] zeroinitializer
@reply = internal global [3 x i64] [i64 11, i64 12, i64 13]
define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {
  call void @exit(i32 99)
  unreachable
}
define internal void @record(i64 %event) {
  %old = load i64, ptr @trace
  %shift = mul i64 %old, 10
  %next = add i64 %shift, %event
  store i64 %next, ptr @trace
  ret void
}
define internal i64 @packet_file(i32 %depth) {
  %old = load i64, ptr @trace
  call void @record(i64 1)
  %first = icmp eq i64 %old, 0
  %which = load i64, ptr @case
  %nofd = icmp eq i64 %which, 2
  %low = icmp eq i64 %which, 8
  %bad = select i1 %low, i64 2, i64 7
  %a = select i1 %nofd, i64 -24, i64 %bad
  %noout = icmp eq i64 %which, 3
  %b = select i1 %noout, i64 -24, i64 8
  %fd = select i1 %first, i64 %a, i64 %b
  ret i64 %fd
}
define internal i64 @packet_write(i32 %depth, i64 %fd, i64 %src, i64 %size) {
  call void @record(i64 2)
  %which = load i64, ptr @case
  %short = icmp eq i64 %which, 4
  %n = select i1 %short, i64 771, i64 %size
  ret i64 %n
}
define internal i1 @packet_run(i32 %depth, i64 %exe, i64 %in, i64 %out) {
  call void @record(i64 3)
  %which = load i64, ptr @case
  %ok = icmp ne i64 %which, 5
  ret i1 %ok
}
define internal i64 @packet_read(i32 %depth, i64 %fd, i64 %dst, i64 %size) {
  call void @record(i64 4)
  %p = inttoptr i64 %dst to ptr
  %q = getelementptr i64, ptr %p, i64 1
  store i64 21, ptr %p, align 4
  store i64 22, ptr %q, align 4
  %which = load i64, ptr @case
  %short = icmp eq i64 %which, 6
  %long = icmp eq i64 %which, 7
  %n = select i1 %short, i64 15, i64 16
  %ret = select i1 %long, i64 %size, i64 %n
  ret i64 %ret
}
define internal i64 @snapshot_close(i32 %depth, i64 %fd) {
  call void @record(i64 %fd)
  %which = load i64, ptr @case
  %fault = add i64 %fd, 2
  %fail = icmp eq i64 %which, %fault
  %ret = select i1 %fail, i64 -4, i64 0
  ret i64 %ret
}
define void @c100_start(ptr %stack) noreturn {
  %argc = load i64, ptr %stack
  store i64 %argc, ptr @case
  %ok = call i1 @native_packet(i64 9, ptr @request, ptr @reply)
  %status = zext i1 %ok to i64
  %result = alloca [2 x i64]
  %second = getelementptr i64, ptr %result, i64 1
  %events = load i64, ptr @trace
  store i64 %events, ptr %result
  store i64 %status, ptr %second
  %ptr = ptrtoint ptr %result to i64
  %written = call i64 @kernel(i64 1, i64 1, i64 %ptr, i64 16, i64 0, i64 0, i64 0)
  %frame = call i64 @kernel(i64 1, i64 1, i64 ptrtoint (ptr @reply to i64), i64 24, i64 0, i64 0, i64 0)
  call void @exit(i32 0)
  unreachable
}
"""
    _, exe = compile_module(folder, "exchange", probe, level, tools)
    # A descriptor acquired at 2 must be closed without launching a tool.
    # Both close failures leave the result and its canary untouched.
    for i, events in enumerate((1123487, 1, 117, 11287, 112387, 1123487, 1123487,
                                12, 1123487, 1123487)):
        data = command([exe] + ["fault"] * i)
        expected = (events, 1, 21, 22, 13) if i == 0 else (events, 0, 11, 12, 13)
        assert struct.unpack("<5Q", data) == expected, (level, i, data)


def output_writes(folder, module, level, tools):
    """Interrupt a partial product and verify the resumed address and count."""
    probe = adapter_probe(module, (b"exit", b"flush86", b"write", b"io_finish"))
    probe += b"""
@calls = internal global i64 0
@product = internal constant [9 x i8] c"abcdefghi"
@size = internal global i32 9
define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {
  call void @exit(i32 99)
  unreachable
}
define internal i64 @output_write(i32 %d, i64 %fd, i64 %addr, i64 %n) {
  %i = load i64, ptr @calls
  %next = add i64 %i, 1
  store i64 %next, ptr @calls
  %first = icmp eq i64 %i, 0
  %off = select i1 %first, i64 0, i64 4
  %pos = getelementptr i8, ptr @product, i64 %off
  %want = ptrtoint ptr %pos to i64
  %left = sub i64 9, %off
  %a = icmp eq i64 %addr, %want
  %b = icmp eq i64 %n, %left
  %c = and i1 %a, %b
  %out = icmp eq i64 %fd, 1
  %ok = and i1 %c, %out
  br i1 %ok, label %reply, label %bad
reply:
  switch i64 %i, label %bad [i64 0, label %send i64 1, label %retry i64 2, label %send]
retry:
  ret i64 -4
send:
  %part = select i1 %first, i64 4, i64 %n
  %done = call i64 @kernel(i64 1, i64 %fd, i64 %addr, i64 %part, i64 0, i64 0, i64 0)
  ret i64 %done
bad:
  ret i64 -5
}
define void @c100_start(ptr %stack) noreturn {
  %result = call i32 @io_finish(i32 0)
  call void @exit(i32 %result)
  unreachable
}
"""
    _, exe = compile_module(folder, "output", probe, level, tools)
    assert command([exe]) == b"abcdefghi"
    for failure in (b"0", b"10", b"-5"):
        broken = probe.replace(b"ret i64 -4", b"ret i64 " + failure)
        _, exe = compile_module(folder, "output", broken, level, tools)
        assert run(exe, status=2) == (b"abcd", b"")


def source_edges(folder, module, level, tools):
    """Exercise byte interpretation independently of the lexer and packer."""
    probe = adapter_probe(module, (b"exit", b"split159", b"io_read"))
    probe += b"".join(line for line in module.splitlines(keepends=True)
                      if line.startswith((b"@mode =", b"@source =", b"@limit =", b"@ends =", b"@live_text =")))
    probe += b"""
define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {
  call void @exit(i32 99)
  unreachable
}
define void @c100_start(ptr %stack) noreturn {
"""
    cap = 12 * 1024 * 1024
    # mode, length, offset, byte, directory end mark, expected return
    cases = [
        (8, 1, 0, 0, 0, 0), (9, 4, 2, 255, 1, 255),
        (10, 4, 2, 0, 0, -1), (14, 4, 2, 255, 1, 255),
        (15, 4, 2, 0, 0, 0), (15, 4, 2, 0, 1, -1),
        (16, 4, 2, 65, 1, -1), (16, 4, 2, 128, 0, 128),
        (8, cap, cap-1, 255, 0, 255), (8, cap, cap-1, 0, 0, 0),
        (8, cap+1, 0, 0, 0, -1), (8, cap, cap, 0, 0, -1),
        (9, 4, -2, 0, 0, -1), (10, 4, -2, 0, 0, 4),
        (15, 0, -2, 0, 0, 0), (15, 4, -1, 0, 0, -1),
        (15, 4, 2**31-1, 0, 0, -1), (15, 4, -2**31, 0, 0, -1),
    ]
    for i, (mode, n, offset, byte, mark, expected) in enumerate(cases):
        # A query or rejected range must never read the source pointer.
        data = "@source" if 0 <= offset < n <= cap else "null"
        at = offset if data == "@source" else 0
        tag = at if at <= 4194304 else 0
        probe += f"""
  store i32 {mode}, ptr @mode
  store i32 {n}, ptr @limit
  store ptr {data}, ptr @live_text
  store i8 {byte}, ptr getelementptr (i8, ptr @source, i32 {at})
  store i8 {mark}, ptr getelementptr (i8, ptr @ends, i32 {tag})
  %out{i} = call i32 @io_read(i32 0, i32 {offset})
  %ok{i} = icmp eq i32 %out{i}, {expected}
  br i1 %ok{i}, label %next{i}, label %bad{i}
bad{i}:
  call void @exit(i32 {i+1})
  unreachable
next{i}:
""".encode()
    probe += b"  call void @exit(i32 0)\n  unreachable\n}\n"
    _, exe = compile_module(folder, "source-edges", probe, level, tools)
    command([exe])


def snapshot_reads(folder, module, level, tools):
    """Inject one interruption after a short read and inspect the exact output."""
    probe = adapter_probe(module, (b"exit", b"snaps75", b"snapshot_read", b"snapshot_kind",
                                  b"snapshot_close", b"read_regular_fd", b"read_stream_fd"))
    probe += b"""
@calls = internal global i64 0
@closes = internal global i32 0
@fault = internal global i1 false
define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {
  call void @exit(i32 99)
  unreachable
}
define internal i64 @live_sys(i64 %nr, i64 %a, i64 %b, i64 %c, i64 %d, i64 %e, i64 %f) {
  switch i64 %nr, label %stat [ i64 0, label %read i64 3, label %close ]
stat:
  %mode = call i64 @kernel(i64 %nr, i64 %a, i64 %b, i64 %c, i64 0, i64 0, i64 0)
  ret i64 %mode
read:
  %index = load i64, ptr @calls
  %next = add i64 %index, 1
  store i64 %next, ptr @calls
  %second = icmp eq i64 %index, 1
  br i1 %second, label %interrupted, label %partial
interrupted:
  ret i64 -4
partial:
  %large = icmp ugt i64 %c, 3
  %limit = select i1 %large, i64 3, i64 %c
  %got = call i64 @kernel(i64 0, i64 %a, i64 %b, i64 %limit, i64 0, i64 0, i64 0)
  ret i64 %got
close:
  %old = load i32, ptr @closes
  %total = add i32 %old, 1
  store i32 %total, ptr @closes
  %closed = call i64 @kernel(i64 3, i64 %a, i64 0, i64 0, i64 0, i64 0, i64 0)
  %fail = load i1, ptr @fault
  %status = select i1 %fail, i64 -4, i64 %closed
  ret i64 %status
}
define void @c100_start(ptr %stack) noreturn {
  %buffer = alloca [8 x i8]
  %argc = load i64, ptr %stack
  %inject = icmp eq i64 %argc, 2
  store i1 %inject, ptr @fault
  %file = icmp eq i64 %argc, 3
  br i1 %file, label %regular, label %stream
regular:
  %a = call i32 @read_regular_fd(i64 0, ptr %buffer, i64 8)
  br label %check
stream:
  %b = call i32 @read_stream_fd(i64 0, ptr %buffer, i64 8)
  br label %check
check:
  %size = phi i32 [%a, %regular], [%b, %stream]
  %closed = load i32, ptr @closes
  %once = icmp eq i32 %closed, 1
  br i1 %once, label %result, label %bad
result:
  %reject = icmp eq i32 %size, -1
  br i1 %reject, label %failed, label %write
failed:
  call void @exit(i32 2)
  unreachable
write:
  %addr = ptrtoint ptr %buffer to i64
  %length = zext i32 %size to i64
  %sent = call i64 @kernel(i64 1, i64 1, i64 %addr, i64 %length, i64 0, i64 0, i64 0)
  call void @exit(i32 0)
  unreachable
bad:
  call void @exit(i32 98)
  unreachable
}
"""
    _, exe = compile_module(folder, "snapshot", probe, level, tools)
    for data in (b"", b"abc", b"1234567"):
        assert command([exe], data) == data
        command([exe, "close-error"], data, 2)
    command([exe], b"12345678", 2)
    command([exe, "regular", "pipe"], b"data", 2)
    path = folder/"regular"
    path.write_bytes(b"regular")
    with path.open("rb") as src:
        accepted = subprocess.run([exe, "regular", "file"], stdin=src, capture_output=True,
                                  env={"PATH": ""}, check=True, timeout=10)
    assert accepted.stdout == b"regular" and not accepted.stderr


def pair_bounds(folder, module, level, tools):
    """Exercise the exact emitted ranges without invoking a compiler session."""
    # The fixture budget preceding @exit now calls the checked guard.
    # This range probe needs only the exit adapter, never startup policy.
    probe = adapter_probe(module, (b"exit",))
    for line in module.splitlines(keepends=True):
        if line.startswith((b"@mode =", b"@source =", b"@limit =", b"@ends =", b"@live_text =")):
            probe += line
    probe += b"""
@prior = internal global [52432896 x i8] zeroinitializer
define internal i32 @pair(i32 %iface, i32 %action, i32 %a, i32 %b, ptr %old) {
  %live = icmp eq i32 %iface, 56
  br label %pair_test
"""
    start = module.index(b"pair_test:\n", module.index(b"define internal i32 @io_lock("))
    probe += module[start:module.index(b"grow_test:\n", start)]
    probe += b"""
grow_test:
  ret i32 9
none:
  ret i32 0
}
define void @c100_start(ptr %stack) noreturn {
  %packet = alloca [11 x i32]
  %n = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},{rsi},{rdx},~{rcx},~{r11},~{memory}"(i64 0, i64 0, ptr %packet, i64 44)
  %full = icmp eq i64 %n, 44
  br i1 %full, label %go, label %bad
go:
"""
    names = "iface mode action a b len prior mark change has want".split()
    for i, name in enumerate(names):
        probe += (f"  %{name}_at = getelementptr i32, ptr %packet, i32 {i}\n"
                  f"  %{name} = load i32, ptr %{name}_at\n").encode()
    probe += b"""
  store i32 %mode, ptr @mode
  store i32 %len, ptr @limit
  store i32 %prior, ptr @prior
  %boundary = getelementptr i8, ptr @ends, i32 %mark
  store i8 1, ptr %boundary
  %byte = getelementptr i8, ptr @source, i32 %change
  store i8 1, ptr %byte
  %present = icmp ne i32 %has, 0
  %old = select i1 %present, ptr @prior, ptr null
  %out = call i32 @pair(i32 %iface, i32 %action, i32 %a, i32 %b, ptr %old)
  %ok = icmp eq i32 %out, %want
  br i1 %ok, label %done, label %bad
done:
  call void @exit(i32 0)
  unreachable
bad:
  call void @exit(i32 3)
  unreachable
}
"""
    _, exe = compile_module(folder, "pair-bounds", probe, level, tools)
    cap = 4194304
    for op, width in ((42, 8), (64, 256)):
        def test(expected, iface=90, mode=15, a=1, b=3, size=cap, old=cap,
                 mark=cap, change=cap, present=1):
            command([exe], struct.pack("<11i", iface, mode, op, a, b, size, old,
                                      mark, change, present, expected))

        test(1, size=1+width, old=3+width)
        test(1, iface=91, a=cap-width, b=cap-width)
        test(1, iface=56, mode=8, mark=1)
        test(0, iface=56)
        test(0, iface=89)
        test(0, mode=14)
        test(0, present=0)
        test(0, size=width)
        test(0, old=2+width)
        for invalid in (-1, cap-width+1, 2**31-1):
            test(0, a=invalid, size=2**31-1)
            test(0, b=invalid, old=2**31-1)
        for i in (0, 1, 3, width//2, width-2, width-1):
            test(0, mark=1+i)
            test(-1, change=1+i)
        test(1, mark=0, change=1+width)


def cell_bounds(folder, module, level, tools):
    # Exercise the emitted accessors with coordinates that a well-formed
    # program never supplies. Isolate them from normal compiler startup.
    assert module.count(b"call void @init(ptr %stack)\ncall void @select_banks()\n") == 1
    probe = adapter_probe(module, (b"exit", b"bound140"))
    probe += b"""
define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {
  call void @exit(i32 99)
  unreachable
}
"""
    for line in module.splitlines(keepends=True):
        if line.startswith((b"@cells =", b"@live_table =", b"@interface =",
                            b"@recording =", b"@touched =")):
            probe += line
    probe += module[module.index(b"@bank_limit ="):module.index(b"define internal i32 @io_write(")]
    probe += b"""
define void @c100_start(ptr %stack) noreturn {
  %packet = alloca [3 x i32]
  %n = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},{rsi},{rdx},~{rcx},~{r11},~{memory}"(i64 0, i64 0, ptr %packet, i64 12)
  %full = icmp eq i64 %n, 12
  br i1 %full, label %go, label %bad
go:
  %iface = load i32, ptr %packet
  %b = getelementptr i32, ptr %packet, i32 1
  %i = getelementptr i32, ptr %packet, i32 2
  %bank = load i32, ptr %b
  %index = load i32, ptr %i
  store i32 %iface, ptr @interface
  call void @select_banks()
  %graph = sub i32 %iface, 90
  %tracking = icmp ult i32 %graph, 2
  store i1 %tracking, ptr @recording
  %written = call i32 @io_set(i32 0, i32 %bank, i32 %index, i32 42)
  %value = call i32 @io_get(i32 0, i32 %bank, i32 %index)
  %matches = icmp eq i32 %value, 42
  %base = mul i32 %bank, 524288
  %offset = add i32 %base, %index
  %page = udiv i32 %offset, 1024
  %flag = getelementptr i8, ptr @touched, i32 %page
  %actual = load i8, ptr %flag
  %expected = zext i1 %tracking to i8
  %marked = icmp eq i8 %actual, %expected
  %ok = and i1 %matches, %marked
  br i1 %ok, label %done, label %bad
done:
  call void @exit(i32 0)
  unreachable
bad:
  call void @exit(i32 3)
  unreachable
}
"""
    _, exe = compile_module(folder, "cell-bounds", probe, level, tools)
    expanded = {*range(50, 57), 85, 86, 89, 90, 91, 95, 96, 97, 100, 127, 128, 131, 145, 147, 150}
    for mode in [-(2**31), -1, *range(156), 2**31 - 1]:
        limit = 23 if mode in expanded else 13
        command([exe], struct.pack("<iii", mode, limit - 1, 524287))
        command([exe], struct.pack("<iii", mode, limit, 0), 2)
    for mode in (0, 90, 91):
        for bank, index in [(0, 0), (0, 1023), (0, 1024), (1, 0)]:
            command([exe], struct.pack("<iii", mode, bank, index))
        for bank, index in [(-1, 0), (0, -1), (0, 524288), (2**31 - 1, 0)]:
            command([exe], struct.pack("<iii", mode, bank, index), 2)


def root_scope_lookup(folder, compiler, level, tools):
    # Force a cluster that wraps at the end of the module table. Use
    # 64 names for the last successful probe and 65 for the fallback.
    names = []
    for multiple in range(1, 131**4 // 131071):
        x = multiple * 131071 - 1
        chars = []
        for _ in range(4):
            x, code = divmod(x, 131)
            chars.append(chr(code))
        name = "".join(reversed(chars))
        if name.isascii() and name[0].isalpha() and name.isalnum():
            names.append(name)
        if len(names) == 66:
            break
    assert len(names) == 66
    filler = "".join(f"i32 padding{i}(){{return {i};}}" for i in range(140))
    for n in (64, 65):
        functions = "".join(f"i32 {s}(i32 x){{return x+{i};}}" for i, s in enumerate(names[:n]))
        use = f"{names[0]}({names[n-1]}(arg))"
        prefix = "module collisions;" + filler + functions
        source = (prefix + f"i32 main(){{i32 arg={100-n};return {use}-57;}}").encode()
        # The outer parameter and inner local references must both survive
        # the fallback. Calls at opposite ends of the cluster have different bodies.
        command([compiler, "--check"], source)
        assert command([compiler, "--interpret"], source) == b"42\n"
        module = command([compiler, "--print-result"], source)
        _, exe = compile_module(folder, "collisions", module, level, tools)
        assert command([exe]) == b"42\n"
        for extra, code in [
            (f"i32 bad(){{return {names[n]}(0);}}", b"E0301"),
            (f"i32 bad(){{i32 {names[0]}=3;return 0;}}", b"E0302"),
            (f"i32 bad(){{return {names[0]}();}}", b"E0400"),
        ]:
            bad = (prefix + extra).encode()
            error = command([compiler, "--symbols"], bad, 1)
            assert code in error, error
    print(f"Root lookup collisions, local bindings and fallback passed at O{level}")


def source_limits(folder, compiler, level):
    limit = 4 * 1024 * 1024
    root = folder / f"source limits {level}"
    root.mkdir()
    entry = root / "main.c100"
    dep = root / "dep.c100"
    exact = b"module app; i32 main(){return 42;}".rjust(limit)
    entry.write_bytes(exact)
    assert command([compiler, "--check"], exact) == b""
    assert command([compiler, "--interpret"], exact) == b"42\n"
    assert command([compiler, "--check"], exact[:-1]+b"@", 1) == (
        f"E0001 at [{limit-1},{limit})\n".encode())
    hosted = [SEEDS[-1], "check", entry, "--json"]
    assert json.loads(command(hosted))["ok"]
    too_large = exact+b" "
    entry.write_bytes(too_large)
    assert b"source exceeds 4 MiB" in command(hosted, status=2)
    for mode in ([], ["--compiler"], ["--check"], ["--interpret"]):
        assert command([compiler, *mode], too_large, 2) == b""

    # A single separator byte is part of the same budget on both hosts.
    main = b"module app; import dep; i32 main(){return dep.value();}"
    child = b"module dep; pub i32 value(){return 42;}".rjust(limit-len(main)-1)
    bundled = main+b"\0"+child
    entry.write_bytes(main)
    dep.write_bytes(child)
    directory = ["/bin/sh", "-c", 'exec "$1" --check-project 3< "$2" 4< "$3" < "$4"',
                 "project", compiler, root, ROOT, entry]
    assert command([compiler, "--check-modules"], bundled) == b""
    assert command(directory) == b""
    assert json.loads(command(hosted))["ok"]
    dep.write_bytes(child+b" ")
    assert command([compiler, "--check-modules"], bundled+b" ", 2) == b""
    assert b"combined sources exceed 4 MiB" in command(hosted, status=2)
    assert command(directory, status=1).startswith(b"E0301 ")

    # The same NUL separates a concatenated graph, stays visible to the
    # directory lexer, and separates source bytes in a private proof frame.
    leaf = b"module dep; pub i32 value(){return 42;}"
    dep.write_bytes(leaf)
    graph = main+b"\0"+leaf
    assert command([compiler, "--check-modules"], graph) == b""
    assert command(directory) == b""
    proof = ["/bin/sh", "-c", 'exec "$1" --prove-entry 0 0 3< "$2" 4< "$3" < "$4"',
             "proof", compiler, root, ROOT, entry]
    assert command(proof).partition(b"\0")[2] == b"\1"+graph
    for path, data, offset in ((entry, main, len(main)), (dep, leaf, len(graph))):
        path.write_bytes(data+b"\0")
        assert command(directory, status=1) == f"E0001 at [{offset},{offset+1})\n".encode()
        path.write_bytes(data)


def library(folder, compiler, level, tools):
    source = ROOT / "examples/c-api/numbers.c100"
    module = command([compiler, "--c-api"], source.read_bytes())
    header = command([compiler, "--c-api-header"], source.read_bytes())
    assert module == command([SEEDS[-1], "emit-llvm", source, "--c-api"])
    dest = folder / f"interface-{level}"
    run(SEEDS[-1], "build", source, "--c-api", "--native", "-o", dest, env=tools)
    assert header == (dest / "c100.h").read_bytes()

    # The producer has no C compiler on PATH. Only the separate caller
    # below needs one. Its linked library comes from the bare stream IR.
    obj, lib = folder / "numbers.o", folder / "numbers.so"
    command([tools["C100_LLC"], "-filetype=obj", f"-O={level}",
             "-relocation-model=pic", "-o", obj, "-"], module)
    command([tools["C100_LD"], "-shared", "-z", "defs", "--fatal-warnings",
             "--build-id=none", "-o", lib, obj])
    (folder / "c100.h").write_bytes(header)
    caller = folder / "caller"
    run(os.environ.get("CC", "cc"), "-std=c99", "-I", folder,
        source.with_name("caller.c"), lib, "-o", caller)
    assert command([caller]) == b"sum = 42\ncaught T0004\nquotient = 42\n"

    records = folder / "record.c100"
    records.write_bytes(b"module test;pub i32 ok(){return 42;}pub struct R{i32 a;};pub R id(R a){return a;}")
    module = command([compiler, "--c-api"], records.read_bytes())
    assert module == command([SEEDS[-1], "emit-llvm", records, "--c-api"])
    assert b"define i32 @c100abi2_test_2_id_" in module
    dest = folder / f"record-{level}"
    run(SEEDS[-1], "build", records, "--c-api", "--native", "-o", dest, env=tools)
    assert command([compiler, "--c-api-header"], records.read_bytes()) == (dest / "c100.h").read_bytes()

    from test_interop import first_view
    views = folder / "views.c100"
    views.write_bytes(b"module test;pub i32 ok(){return 42;}pub i32 first(slice<i32> a){return a[0];}")
    module = command([compiler, "--c-api"], views.read_bytes())
    assert module == command([SEEDS[-1], "emit-llvm", views, "--c-api"])
    dest = folder / f"view-{level}"
    run(SEEDS[-1], "build", views, "--c-api", "--native", "--opt", str(level), "-o", dest, env=tools)
    assert command([compiler, "--c-api-header"], views.read_bytes()) == (dest / "c100.h").read_bytes()
    first_view(folder, dest, "c100_test_first")

    for data, code in [
        (b"struct R{i32 a;};pub i32 first(slice<R> v){return v[0].a;}", b"E0400"),
        (b"struct R{i32 a;};pub R id(R a){return a;}", b"E0400"),
        (b"pub struct R{i32[2] a;};pub R id(R a){return a;}", b"E0400"),
        (b"pub i32 bad(){return true;}", b"E0400"),
        (b"pub #effects(io) i32 bad(){return 0;}", b"E0600"),
        (b"pub i32 bad(){auto p=alloc(0);free(p);return 0;}", b"E0700"),
    ]:
        data = b"module test;pub i32 ok(){return 42;}" + data
        for mode in ("--c-api", "--c-api-header"):
            err = command([compiler, mode], data, 1)
            assert err.startswith(code + b" at ["), (data, mode, err)


def tasks(folder, compiler, level, tools):
    from test_seed_async_callbacks import FORWARD, GENERIC, WORKERS

    data = (ROOT / "examples/cancel.c100").read_bytes()
    src = folder / "race.c100"
    src.write_bytes(data)
    for flags in (
        ["--input-hex", "2A", "--print-result"],
        ["--input-hex", "2a"+"00"*32767, "--print-result"],
        ["--print-result"], ["--stdin"], ["--input-file"], ["--input-tcp"],
    ):
        args = ["--async", "race", *flags]
        ir = command([compiler, *args], data)
        assert ir == command([SEEDS[-1], "emit-llvm", src, *args])
        _, exe = compile_module(folder, "race", ir, level, tools)
        if "--print-result" in flags:
            assert command([exe]) == (b"42\n" if "--input-hex" in flags else b"-1\n")
        elif flags == ["--stdin"]:
            command([exe], b"*", status=42)
        else:
            command([exe], status=2)
    args = ["--async", "answer", "--print-result"]
    wide = b"module wide;async u32 answer(){await yield_now();return 4294967295;}"
    _, exe = compile_module(folder, "wide", command([compiler, *args], wide), level, tools)
    assert command([exe]) == b"4294967295\n"
    src.write_text(GENERIC)
    ir = command([compiler, *args], GENERIC.encode())
    assert ir == command([SEEDS[-1], "emit-llvm", src, *args])
    assert command([compiler, "--eval", "answer"], GENERIC.encode()) == b"42\n"
    _, exe = compile_module(folder, "generic-task", ir, level, tools)
    assert command([exe]) == b"42\n"
    bundle = FORWARD.encode() + b"\0" + WORKERS.encode()
    pin = command([compiler, "--lock"], bundle)
    ir = command([compiler, "--modules", *args], bundle)
    assert command([compiler, "--locked", *args], bundle + b"\0\0" + pin) == ir
    assert command([compiler, "--locked", *args], bundle, 1).startswith(b"E0304 ")
    # Directory grants come only from an explicit prefix. They give
    # exactly the same graph as a stream and enforce the same lock.
    entry = folder / "entry.c100"
    dependency = folder / "workers.c100"
    lock = folder / "task.lock"
    entry.write_text(FORWARD)
    dependency.write_text(WORKERS)
    lock.write_bytes(pin)

    def project(flag, status=0):
        shell = 'exec "$1" "$2" --async answer --print-result < "$3" 3< "$4" 4< "$5" 5< "$6"'
        return command(["/bin/sh", "-c", shell, "async", compiler, flag,
                        entry, folder, ROOT, lock], status=status)

    assert project("--project") == ir
    assert project("--project-locked") == ir
    # The full seven-argument form has both a project grant and a
    # script. Selection must preserve the explicit lock and print mode.
    script = ["--input-hex", "00aAfF", "--print-result"]
    scripted = command([compiler, "--modules", "--async", "answer", *script], bundle)
    assert command([compiler, "--locked", "--async", "answer", *script], bundle + b"\0\0" + pin) == scripted
    for flag in ("--project", "--project-locked"):
        shell = 'exec "$1" "$2" --async answer --input-hex 00AaFf --print-result < "$3" 3< "$4" 4< "$5" 5< "$6"'
        assert command(["/bin/sh", "-c", shell, "script", compiler, flag, entry, folder, ROOT, lock]) == scripted
    dependency.write_text(WORKERS+"\n")
    assert project("--project-locked", 1) == b"E0304 at [0,0)\n"
    dependency.unlink()
    dependency.symlink_to(entry)
    assert project("--project", 1).startswith(b"E0301 ")
    dependency.unlink()
    _, exe = compile_module(folder, "callbacks", ir, level, tools)
    assert command([exe]) == b"42\n"
    for bad in (["--async"], ["--async", "race", "--stdin", "--print-result"],
                ["--async", "race", "--input-hex", "2"],
                ["--async", "race", "--input-hex", "2x"],
                ["--async", "race", "--input-hex", "00"*32769],
                ["--async", "race", "--input-hex", "00"*32767+"1"],
                ["--async", "race", "--input-hex", "00"*32767+"0g"],
                ["--async", "race", "--input-hex", "00"*32768+"f"],
                ["--async", "race", "--input-hex", "00", "--stdin"],
                ["--async", "race", "--input-hex", "00", "--print-result", "extra"],
                ["--project", "--async"], ["--modules", "--async", "race", "--input-tcp", "3"],
                ["--locked", "--async", "race", "--input-file", "--print-result"],
                ["--project-locked", "--async", "race", "--input-hex", "22", "--stdin"],
                ["--check-project", "--async", "race"]):
        command([compiler, *bad], data, 2)
    assert command([compiler, "--async", "rac"], data, 1).startswith(b"E0400 ")


def tagged_callbacks(folder, compiler, level, tools):
    from test_seed_record_native import (CALLBACK_ROWS, TAG_CALLBACKS, TAG_CALLBACK_TRAP, TAG_CALLBACK_ERRORS,
                                         TAG_INLINE, TAG_INLINE_TRAP, TAG_NESTED,
                                         TAG_NESTED_TRAP, TAG_NESTED_ERRORS)

    path = folder / "callbacks.c100"
    for text, status in ((CALLBACK_ROWS, 0), (TAG_CALLBACKS, 0), (TAG_CALLBACK_TRAP, 101),
                         (TAG_INLINE, 0), (TAG_INLINE_TRAP, 101),
                         (TAG_NESTED, 0), (TAG_NESTED_TRAP, 101)):
        path.write_text(text)
        expected = command([ZERO, "run", path, "--print-result"], status=status)
        assert command([compiler, "--interpret"], text.encode(), status) == expected
        module = command([compiler, "--print-result"], text.encode())
        assert module == command([SEEDS[-1], "emit-llvm", path, "--print-result"])
        if text == CALLBACK_ROWS:
            # Left and Right share a single id instance. Six ordinary
            # functions and a lifted capture make eight bodies in total.
            assert sum(line.startswith(b"define internal ") and b" @f" in line
                       and line.split(b" @f")[1][:1].isdigit()
                       for line in module.splitlines()) == 8
        if text == TAG_NESTED:
            # Four ordinary functions, two id instances (shared Left/Right
            # and separate Extra), and one read instance for both loans.
            assert sum(line.startswith(b"define internal ") and b" @f" in line
                       and line.split(b" @f")[1][:1].isdigit()
                       for line in module.splitlines()) == 7
        _, exe = compile_module(folder, "callbacks", module, level, tools)
        assert command([exe], status=status) == expected
    for code, body in [*TAG_CALLBACK_ERRORS, *TAG_NESTED_ERRORS]:
        text = "module callbacks;" + body + "i32 main(){return 0;}"
        path.write_text(text)
        answer, _ = run(ZERO, "check", path, "--json", status=1)
        diag = json.loads(answer)["diagnostics"][0]
        assert diag["code"] == code, diag
        expected = f'{code} at [{diag["start"]},{diag["end"]})\n'.encode()
        for mode in ([], ["--interpret"]):
            assert command([compiler, *mode], text.encode(), 1) == expected, (mode, text)

    # Guest code can use tagged callbacks. Neither a scalar command
    # nor a foreign interface can receive a tagged callback result.
    data = b"module test;type F=fn()->i32;Option<F> g(){return None;}pub i32 ok(){return 42;}"
    for mode in ("--c-api", "--c-api-header"):
        assert command([compiler, mode], data, 1).startswith(b"E0200 at [")
    for args in (["--live", path], ["--live-native", path, tools["C100_LLC"], tools["C100_LD"]]):
        path.write_bytes(data)
        initial, reply, hidden = map(json.loads, command([compiler, *args], b"call ok\ncall g\nquit\n").splitlines())
        assert initial["revision"] == 1 and reply["value"] == 42
        assert hidden["error"] == "invalid scalar arguments"
        path.write_bytes(data.replace(b"=fn(", b"=fn_ref("))
        reply, errors = run(compiler, *args, status=1)
        report = json.loads(reply)
        assert not errors and not report["ok"] and report["revision"] == 0, report
        assert report["diagnostics"][0]["code"] == "E0500", report


def specializations(folder, compiler, level, tools):
    from test_seed_generics import AGGREGATES, RECURSION, APP, LIB, CALLABLES, GUARDS, QUALIFIED, chain
    from test_seed_generics import INLINE_RESULTS, INLINE_GUARDS, UNUSED_ASYNC

    cases = [
        (AGGREGATES, 42),
        (INLINE_RESULTS, 42),
        (UNUSED_ASYNC, 42),
        (INLINE_GUARDS, 42),
        (INLINE_GUARDS.replace("(step)(41)", "(step)(0)"), "T0004"),
        (CALLABLES, 42),
        (GUARDS, 42),
        (GUARDS.replace("(two)(41);", "(two)(1);"), "T0004"),
        (QUALIFIED, 42),
        (RECURSION, 42),
        ("module blank;void f<T>(){}i32 main(){return 42;}", 42),
        ("module library;pub T f<T>(T x){return unresolved(x);}i32 main(){return 42;}", 42),
        ((ROOT / "examples/seed_enums.c100").read_text(), 0),
        ("""module values;
            type Small=i32;
            T id<T>(T x){return x;}
            i32 main(){
                #check(id::<f32>(2.5)==2.5);
                return id::<Small>(id::<i32>(42));
            }""", 42),
        ("""module stride;
            struct Row { i32 a; i32 b; };
            type Rows = Row[3];
            type View = slice_mut<Row>;
            #effects(external) void put(View data){
                data[1] = data[0];
                data[1].b = 42;
            }
            i32 main(){
                Rows a=[Row{a:1,b:2},Row{a:3,b:4},Row{a:5,b:6}];
                put(view_mut(a,1,3));
                #check(a[0].a==1 && a[1].b==4 && a[2].a==3);
                return a[2].b;
            }""", 42),
    ]
    cases.append((cases[-1][0].replace("view_mut(a,1,3)", "view_mut(a,1,2)"), "T0006"))
    for clause, x, trap in (("#requires(x>0)", 0, "T0004"),
                            ("#ensures(result==x)", 1, "T0005"), ("", 255, "T0001")):
        cases.append(("module trap; T inc<T>(T x) " + clause + "{return x+1;}"
                      f"i32 main(){{return cast<i32>(inc::<u8>({x}));}}", trap))
    # Reference the template through an import and share the same
    # specialization through both the alias and the primitive spelling.
    app = APP.split("auto z=")[0] + "return cast<i32>(y.T+1);}"
    (folder / "library.c100").write_text(LIB)
    cases.append((app, 42))
    path = folder / "generic.c100"
    for text, expected in cases:
        path.write_text(text)
        payload = text.encode()
        mode = "--print-result"
        if text in (app, QUALIFIED):
            payload += b"\0" + LIB.encode()
            mode = "--modules-print-result"
        ir = command([compiler, mode], payload)
        assert ir == command([SEEDS[-1], "emit-llvm", path, "--print-result"])
        if text == CALLABLES:
            # Signatures from the source type argument remain visible
            # after the declaration scope has been replaced.
            report = command(["/bin/sh", "-c", 'exec "$1" --bindings 0 < "$4" 3< "$2" 4< "$3"',
                              "bindings", compiler, folder, ROOT, path])
            tuples = {tuple(row["typeArguments"]) for row in json.loads(report)["symbols"]
                      if row.get("typeArguments")}
            assert tuples == {("fn(i32)->i32",), ("fn(i32)->i32 #effects()",)}
        if text.startswith("module values;"):
            # Main and two concrete id functions.
            assert sum(line.startswith(b"define internal ") and b" @f" in line
                       and line.split(b" @f")[1][:1].isdigit()
                       for line in ir.splitlines()) == 3
        _, exe = compile_module(folder, "generic", ir, level, tools)
        status = 101 if isinstance(expected, str) else 0
        reference = command([ZERO, "run", path, "--print-result"], status=status)
        if status:
            assert reference.startswith(expected.encode() + b" at [")
        else:
            assert reference == f"{expected}\n".encode()
        assert command([exe], status=status) == reference
    for data, code in (
        (chain(49), "E0400"),
        (GUARDS.replace("<Big>(two)", "<Big>(one)"), "E0400"),
        ("module err;void f<T>(){}i32 main(){(f)::<fn_ref(i32)->i32>();return 0;}", "E0500"),
        ("module err;T id<T>(T x){return x;}i32 main(){return id::<bool>(1);}", "E0400"),
        ("module err;void f<T>(){}i32 main(){f::<slice<u8>>();return 0;}", "E0500"),
        ("module err;void f<T>(){return +;}i32 main(){return 0;}", "E0100"),
    ):
        assert command([compiler], data.encode(), 1).startswith(code.encode()+b" at [")
    print("Direct specializations, record and enum views, checked traps and rejections passed")


def services(folder, compiler):
    # No entry point is needed to check a library, and checking must work
    # independently of whether LLVM lowering supports a given construct.
    standalone = [compiler, "--check"]
    tokens = [compiler, "--tokens"]
    assert command(standalone, b"module lib; f32 value(){return 1.0;}") == b""
    assert command(tokens) == b""
    assert command(tokens, b" // comment\n") == b""
    assert command(tokens, b"module ok; /*", 1) == b"E0001 at [11,13)\n"
    # Do not accept partial matches in the packed keyword scanner.
    words = (b"if fn i8 u8 i32 pub mut own i16 i64 u16 u32 u64 void else true "
             b"type enum auto move cast bool free view while false const slice "
             b"break arena isize usize alloc module return import struct continue "
             b"view_mut slice_mut").split()
    prefixes = b"".join(b"i32 " + w + b"x(){return 0;}" for w in words)
    assert command(standalone, b"module names;" + prefixes) == b""
    for name in (b"pure", b"check", b"requires", b"terminates", b"invariant"):
        marker = b"#" + name + b"x"
        source = b"module k; " + marker + b" i32 f(){return 0;}"
        # The scanner sees the complete directive. This is a syntax
        # diagnostic, with exactly the same location as stage zero.
        bad = folder / "directive.c100"
        bad.write_bytes(source)
        ref = run(ZERO, "check", bad, "--json", status=1)
        error = json.loads(ref[0])["diagnostics"][0]
        assert (error["code"], error["start"], error["end"]) == ("E0200", 10, 10+len(marker))
        assert command(standalone, source, 1) == f"E0200 at [10,{10+len(marker)})\n".encode()
    # Skipping nested blocks must stop at the exact EOF on a missing
    # outer brace, even with more braces inside comments and trivia.
    for levels in (1, 256, 8192):
        source = b"module k; i32 f()" + b"{" * levels + b"/* } */" + b"}" * (levels-1) + b" // }\n"
        assert command(standalone, source, 1) == f"E0100 at [{len(source)},{len(source)})\n".encode()
    for name in ("compiler/seed", "examples/async", "examples/borrowed",
                 "examples/ownership", "examples/numerical/accuracy",
                 "examples/numerical/multiply_add", "examples/parallel/batch",
                 "examples/parallel/try_map"):
        path = ROOT / (name + ".c100")
        source = path.read_bytes()
        assert command(standalone, source) == b"", name
        assert command(tokens, source) == command([SEEDS[-1], "tokens", path]), name

    path = folder / "invalid.c100"
    for data, code in (
        (b"module bad; i32 main(){auto p=alloc(0);free(p);return *p;}", "E0500"),
        (b"module bad; #pure #terminates i32 f(i32 a){return f(a);}", "E0700"),
        (b"module bad; i32 f(){return true;}", "E0400"),
    ):
        path.write_bytes(data)
        raw, errors = run(SEEDS[-1], "check", path, "--json", status=1)
        assert not errors
        error, = json.loads(raw)["diagnostics"]
        assert error["code"] == code
        expected = f"{code} at [{error['start']},{error['end']})\n".encode()
        assert command(standalone, data, 1) == expected
    print("Standalone checking, token spans and rejection diagnostics passed")


def declaration_walk(compiler):
    # Check the first malformed token, including the zero-width cursor
    # at EOF. A storage or ABI diagnostic must not mask a syntax error.
    prefix = b"module aliases; type T="
    for left, token in (
            (b"", b"false"), (b"", b"1"), (b"own", b";"), (b"mut", b""),
            (b"i32[", b"]"), (b"i32[", b"x"), (b"i32[3", b";"),
            (b"slice<", b">"), (b"slice<", b""), (b"slice<i32", b";"),
            (b"fn(i32)->", b";"), (b"Result<i32,", b";"), (b"Option<", b""),
            (b"X.", b";"), (b"X[", b"?"), (b"i32 ", b"i32"),
            (b"Result<i32>", b"")):
        first = len(prefix + left)
        expected = f"E0100 at [{first},{first + len(token)})\n".encode()
        for flag in ("--check", "--interpret", "--print-result"):
            assert command([compiler, flag], prefix + left + token, 1) == expected

    # Alternate ordinary signatures and bodies with every kind of type
    # declaration, a generic and an inline callback signature.
    source = b"""module sequence;
i32 head(i32[2] a,i32 x) #requires(x>0) #ensures(result>=0) {return a[0];}
enum State{Off,On};
struct R{State tag; i32 x;};
type Table=R[2];
type F=fn(i32)->i32;
i32 call(fn(i32)->i32 f,i32 x){return f(x);}
T same<T>(T v){return v;}
i32 id(i32 x){return x;}
i32 main(){R r=R{tag:State.On,x:42};Table a=[r,r]; F f=id; return call(f,same::<i32>(a[0].x));}
"""
    assert command([compiler, "--interpret"], source) == b"42\n"
    for prefix in (b"#requires(", b"enum State{", b"struct R{", b"type Table=",
                   b"fn(i32", b"T same<T>", b"i32 main(){"):
        end = source.index(prefix) + len(prefix)
        expected = f"E0100 at [{end},{end})\n".encode()
        for args in (["--check"], ["--interpret"], ["--print-result"]):
            assert command([compiler, *args], source[:end], 1) == expected


def high_tokens(folder, compiler, level, tools):
    # Empty scopes exercise the whole token table without exhausting the
    # independent temporary, instruction, or stack bounds.
    before = b"module large; void fill(){" + b"{}" * 261700 + b"} "
    after = b"""
enum State{Off,On};
struct Item{i32 n;};
type Items=Item[2];
type Huge=Item[256];
void replace(mut Huge* p){(*p)[255].n=40;}
i32 read(Huge* p){return (*p)[255].n;}
type Flags=State[2];
type Fn=fn(i32 x)->i32;
i32 add(i32 x){return x+2;}
i32 main(){
    // A first tag above token 262143 must not overflow its origin slot.
    Option<i32> answer=Some(42);
    Item a=Item{n:40};
    own Items* p=alloc([a,a]);
    auto items=*p;
    free(p);
    own Flags* q=alloc([State.On,State.Off]);
    auto flags=*q;
    free(q);
    #check(flags[0]==State.On);
    Fn f=add;
    Fn[2] callbacks=[f,f];
    own Huge* all=alloc([ITEMS]);
    replace(&mut *all);
    i32 x=read(&*all);
    free(all);
    #check(x==items[0].n);
    return callbacks[1](x);
}
""".replace(b"ITEMS", b",".join([b"a"]*256))
    data = before + after
    assert not command([compiler, "--check"], data)
    assert command([compiler, "--interpret"], data) == b"42\n"
    ir = command([compiler, "--print-result"], data)
    _, exe = compile_module(folder, "large", ir, level, tools)
    assert command([exe]) == b"42\n"
    # At the top of the type bands a shorter array must still be distinct.
    wrong = data.replace(b"read(Huge*", b"read(Items*")
    assert command([compiler, "--check"], wrong, 1).startswith(b"E0400 ")
    # Late task and join handles retain the originating declaration.
    task = before + (ROOT / "examples/cancel.c100").read_bytes().split(b";", 1)[1]
    ir = command([compiler, "--async", "race", "--input-hex", "2a", "--print-result"], task)
    _, exe = compile_module(folder, "large-async", ir, level, tools)
    assert command([exe]) == b"42\n"
    # Certificate and navigation metadata also index late declarations.
    late = before + (ROOT / "examples/midpoint.c100").read_bytes().split(b";", 1)[1]
    report = json.loads(command([compiler, "--certificate-coverage"], late))
    assert [row["function"] for row in report["functions"] if row["ok"]] == ["midpoint"]
    nav = command([compiler, "--navigation"], late)
    use = late.rindex(b"midpoint")
    offsets = (use, use+8, late.index(b"midpoint"), 0)
    link = b"\0" + b"".join(i.to_bytes(3, "little") for i in offsets)
    assert nav.startswith(b"NAV\2") and link in nav
    # A candidate with a late bad return cannot overwrite the prior image.
    path = folder / "large.c100"
    data = before + b"i32 add(i32 x){return x+2;} i32 main(){return add(40);}"
    path.write_bytes(data)
    with subprocess.Popen([compiler, "--live", path], env={"PATH": ""},
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        assert json.loads(proc.stdout.readline())["ok"]
        path.write_bytes(data.replace(b"return x+2;", b"return x+3;"))
        proc.stdin.write(b"reload 1\n")
        proc.stdin.flush()
        assert json.loads(proc.stdout.readline())["ok"]
        path.write_bytes(data.replace(b"return x+2;", b"return true;"))
        output, _ = proc.communicate(b"reload 2\ncall main\n", timeout=30)
        rejected, result = map(json.loads, output.splitlines())
        assert proc.returncode == 0 and not rejected["ok"], rejected
        assert rejected["revision"] == 2 and result["value"] == 43, result
    data = b"module large; i32 main(){" + b"{}"*262136 + b"return -42;}"
    assert command([compiler, "--tokens"], data).count(b"\n") == 524285
    assert not command([compiler, "--check"], data)
    full = data + b";"
    expected = f"E0100 at [{len(data)},{len(full)})\n".encode()
    assert command([compiler, "--check"], full, 1) == expected
    assert command([compiler, "--tokens"], full, 1) == expected
    print("Late callback, aggregate identities, live rollback and token bounds passed")


def acceptance(folder, compiler, level, tools):
    cases = json.loads((ROOT / "tests/manifest.json").read_text())
    for case in cases:
        src = ROOT / "tests" / case["file"]
        expected, data = case["expect"], src.read_bytes()
        if str(expected).startswith("E"):
            raw, errors = run(ZERO, "check", src, "--json", status=1)
            assert not errors
            err, = json.loads(raw)["diagnostics"]
            assert err["code"] == expected
            actual = command([compiler, "--print-result"], data, 1)
            assert actual == f"{expected} at [{err['start']},{err['end']})\n".encode(), (case, actual)
            assert command([compiler, "--check"], data, 1) == actual, case
            continue
        assert command([compiler, "--check"], data) == b"", case
        ir = command([compiler, "--print-result"], data)
        _, exe = compile_module(folder, "case", ir, level, tools)
        if isinstance(expected, int):
            assert command([exe]) == f"{expected}\n".encode(), case
        else:
            trap = command([ZERO, "run", src, "--print-result"], status=101)
            assert trap.startswith(expected.encode() + b" at ["), (case, trap)
            assert command([exe], status=101) == trap, case
    print(f"Direct compiler -O{level} passed all {len(cases)} manifest cases including spans")


def optimized_compiler(folder, first, source, tools):
    # The optimizer can turn a copy loop into an external libc routine.
    # Link the whole compiler from its single object, then use it to
    # reproduce the original module and run the application corpus.
    opt = os.environ["C100_OPT"]
    optimized = command([opt, "-passes=default<O2>", "-S", "-o", "-", "-"], first)
    _, exe = compile_module(folder, "optimized", optimized, 2, tools)
    assert command([exe, "--compiler"], source) == first
    acceptance(folder, exe, 2, tools)
    print("Full O2 compiler linked standalone and reproduced its own LLVM module")


def main():
    tools = tool_env()
    path = ROOT / "compiler/seed.c100"
    source = path.read_bytes()
    modules = {command([cc, "emit-llvm", path, "--compiler"]) for cc in SEEDS}
    assert len(modules) == 1
    first = modules.pop()
    assert b"@io_read(" in first and b"@io_write(" in first
    with tempfile.TemporaryDirectory(prefix="self-host ", dir=BUILD) as tmp:
        for level in (0, 2):
            check(Path(tmp), first, source, level, tools)
        if os.environ.get("C100_OPT") not in (None, "", "off"):
            optimized_compiler(Path(tmp), first, source, tools)


if __name__ == "__main__":
    main()
