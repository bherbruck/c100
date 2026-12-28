"""Check direct loopback programs with no C frontend, host or socket adapter."""
import argparse
import os
from pathlib import Path
import re
import resource
import shutil
import subprocess
import tempfile

from test_seed_stream import ROOT, command, compile_module, tool_env

NETWORK = ROOT / "examples/network"
MODE = "--linux-loopback"
APP = (NETWORK / "loopback.c100").read_bytes()
TRANSPORT = (NETWORK / "transport.c100").read_bytes()
BUNDLE = b"\0".join((APP, TRANSPORT, (NETWORK / "frames.c100").read_bytes()))

# Every handle is checked against both identity and operation. Repeat past
# RLIMIT_NOFILE so leaking a descriptor on a full table also fails the test.
RESOURCES = b"module limits;\n" + APP[APP.index(b"#extern_c"):APP.index(b"bool cleanup")] + b"""
i32 main() {
    #check(linux_close(0)==-9 && linux_close(-1)==-9 && linux_close(3)==-9);
    #check(linux_timer(-1)==-22 && linux_timer(0)==-22 && linux_timer(60001)==-22);
    #check(linux_file()==-13);
    i64 listener=linux_listen();
    #check(listener>0 && linux_accept(listener)==-11);
    #check(linux_wait(listener,0,0,-1)==-22 && linux_wait(listener,0,0,60001)==-22);
    #check(linux_wait(listener,0,2,0)==-22 && linux_wait(listener,0,1,0)==-9);
    #check(linux_wait(listener,listener,0,0)==-9);
    #check(linux_connected(listener)==-9 && linux_shutdown(listener)==-9);
    u8[1] scratch=[99];
    #check(linux_read(listener,view_mut(scratch,0,1))==-9 && scratch[0]==99);
    #check(linux_write(listener,view(scratch,0,1))==-9);
    #check(linux_read(listener,view_mut(scratch,0,0))==-22);
    #check(linux_write(listener,view(scratch,0,0))==-22);
    #check(linux_close(listener)==0);
    i64 last=listener;
    i64[16] timers=[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0];
    i32 round=0;
    while (round<64) {
        usize i=0;
        while (i<16) {
            timers[i]=linux_timer(60000);
            #check(timers[i]>last);
            last=timers[i];
            i=i+1;
        }
        #check(linux_close(listener)==-9 && linux_close(0)==-9);
        #check(linux_connect(last)==-9 && linux_accept(last)==-9);
        #check(linux_wait(last,0,0,0)==-9 && linux_timer(100)==-24);
        #check(linux_read(last,view_mut(scratch,0,1))==-9 && scratch[0]==99);
        while (i>0) {
            i=i-1;
            #check(linux_close(timers[i])==0 && linux_close(timers[i])==-9);
        }
        round=round+1;
    }
    return 0;
}
"""

# Deterministic short writes, partial failure and oversized counts exercise
# the same C100 policy independently of the host's TCP buffering choices.
SCRIPTED = b"""module scripted;
import transport;
i64 clock() { return 7; }
i64 wait(i64 key, i64 timer, i32 direction, i32 timeout) {
    if (timeout!=13) { return -5; }
    return 0;
}
i64 read(i64 key, slice_mut<u8> bytes) {
    if (bytes.len==1) { return -110; }
    bytes[0]=42;
    return 1;
}
i64 write(i64 key, slice<u8> bytes) {
    if (key==2) { return 9; }
    if (key==3) { return 0; }
    if (cast<usize>(bytes[0])!=bytes.len) { return -5; }
    return 1;
}
i32 main() {
    auto driver=transport.Driver{clock:clock,wait:wait,read:read,write:write};
    auto budget=transport.deadline(driver,13,0);
    #check(budget.until==20);
    #check(transport.ready(driver,1,transport.Budget{until:7,timer:0},0)==-110);
    #check(transport.ready(driver,1,transport.deadline(driver,0,0),0)==-22);
    u8[4] bytes=[4,3,2,1];
    auto sent=transport.write_all(driver,1,view(bytes,0,4),4,budget);
    #check(sent.count==4 && sent.error==0);
    auto oversized=transport.write_all(driver,2,view(bytes,0,4),4,budget);
    #check(oversized.count==0 && oversized.error==-5);
    auto stuck=transport.write_all(driver,3,view(bytes,0,4),4,budget);
    #check(stuck.count==0 && stuck.error==-5);
    auto partial=transport.read_exact(driver,1,view_mut(bytes,0,4),budget);
    #check(partial.count==3 && partial.error==-110 && !partial.eof);
    #check(bytes[0]==42 && bytes[1]==42 && bytes[2]==42 && bytes[3]==1);
    return 0;
}
""" + b"\0" + TRANSPORT


READ = b"""module app;
#extern_c i64 linux_read(i64 key, slice_mut<u8> data);
i32 main() {
    u8[1] a=[1];
"""


def refusals(stream):
    for signature in (
        "i64 linux_open()", "i64 linux_listenX()", "i64 xinux_listen()",
        "u64 linux_listen()", "i64 linux_listen(i32 port)",
        "i64 linux_timer(i64 duration)", "i64 linux_connect(u64 fd)",
        "i64 linux_read(i64 fd,slice<u8> data)",
        "i64 linux_write(i64 fd,slice_mut<u8> data)",
        "i64 linux_write(i64 fd,slice<u32> data)",
        "i64 linux_wait(i64 fd,i64 timer,i32 direction,i64 timeout)",
    ):
        source = f"module app; #extern_c {signature}; i32 main(){{return 0;}}"
        err = command([stream, MODE], source.encode(), status=1)
        assert err.startswith(b"E0400"), (signature, err)
    prefix = b"module app; #extern_c i64 linux_listen(); "
    for source in (
        prefix + b"#pure i64 f(){return linux_listen();} i32 main(){return 0;}",
        b"module app; i32 main(){return 0;}",
        (ROOT / "examples/parallel/batch.c100").read_bytes().replace(b"module batch;", prefix),
    ):
        assert command([stream, MODE], source, status=1).startswith(b"E0600")
    for source, code in (
        (READ + b"auto b=view(a,0,1); i64 n=linux_read(1,view_mut(a,0,1)); "
                b"return cast<i32>(b[0]);}", b"E0500"),
        (READ + b"i64 n=linux_read(1,view(a,0,1)); return 0;}", b"E0400"),
        (prefix + b"#terminates i64 f(){return linux_listen();} i32 main(){return 0;}", b"E0700"),
        ((ROOT / "examples/async.c100").read_bytes().replace(b"module async;", prefix)
         + b"\ni32 main(){return 0;}", b"E0600"),
    ):
        err = command([stream, MODE], source, status=1)
        assert err.startswith(code), (source, err)
    assert command([stream, "--modules"], BUNDLE, status=1).startswith(b"E0700")


def limit_descriptors():
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))


def run(*args, status=0):
    p = subprocess.run(args, capture_output=True, timeout=10, env={"PATH": ""},
                       preexec_fn=limit_descriptors)
    assert p.returncode == status and not p.stdout, (args, p.returncode, p.stderr[:500])
    if not status:
        assert not p.stderr, p.stderr


def exercise(folder, app):
    path = folder / "one request.bin"
    run(app)
    for payload, code in ((b"\4ping", 0), (b"\4pin", 1), (b"\4ping!", 1), (b"\4pong", 1)):
        path.write_bytes(payload)
        run(app, "--input-file", path, status=code)
        assert path.read_bytes() == payload
    for bad in (folder, folder / "absent", folder / "symlink", folder / "fifo"):
        run(app, "--input-file", bad, status=2)
    run(app, path, status=2)
    run(app, "--file", path, status=2)
    run(app, "--input-file", path, path, status=2)


def trace(folder, app):
    log = folder / "calls"
    path = folder / "one request.bin"
    path.write_bytes(b"\4ping")
    run(shutil.which("strace"), "-qq", "-f", "-o", log, app, "--input-file", path)
    calls = log.read_text()
    assert calls.count("execve(") == 1 and not re.search(r"\b(?:clone3?|vfork|fork)\(", calls)
    assert calls.count("socket(AF_INET, SOCK_STREAM|SOCK_CLOEXEC|SOCK_NONBLOCK") == 2
    assert calls.count('inet_addr("127.0.0.1")') >= 3
    assert "timerfd_create(CLOCK_MONOTONIC" in calls
    assert calls.count("MSG_NOSIGNAL") == 6 and calls.count("SHUT_WR") == 2
    opened = re.findall(r"\b(?:open|socket|accept4|timerfd_create)\(.*\) += (\d+)$", calls, re.M)
    closed = re.findall(r"\bclose\((\d+)\) += 0$", calls, re.M)
    assert len(opened) == 5 and sorted(opened) == sorted(closed), (opened, closed)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stream", required=True, type=Path)
    parser.add_argument("--zero", type=Path)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    tools = tool_env()
    if args.zero:
        command([args.zero, "check", NETWORK / "loopback.c100", "--json"])
    refusals(args.stream)
    app = command([args.stream, MODE], BUNDLE)
    assert b"define internal i64 @c100_import_linux_listen" in app
    assert b"define i32 @main(" not in app and b"declare i64 @c100_import_" not in app
    resources = command([args.stream, MODE], RESOURCES)
    bounds = command([args.stream, MODE], READ + b"i64 n=linux_read(1,view_mut(a,0,2)); return 0;}")
    scripted = command([args.stream, "--modules"], SCRIPTED)
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        (folder / "symlink").symlink_to("one request.bin")
        os.mkfifo(folder / "fifo")
        for level in (0, 2):
            def build(label, ir):
                return compile_module(folder, label, ir, level, tools)[1]

            assert command([build("bounds", bounds)], status=101).startswith(b"T0006")
            run(build("scripted", scripted))
            run(build("resources", resources))
            exe = build("loopback", app)
            exercise(folder, exe)
            if args.trace:
                trace(folder, exe)
    print("Checked C100 loopback, read-only grant, deadlines and cancellation at O0 and O2")


if __name__ == "__main__":
    main()
