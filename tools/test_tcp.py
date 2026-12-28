"""Explicitly inherited TCP streams. All connections are private loopback pairs."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv)>1 else ROOT / "build/c100").resolve()
STAGES = [CC, *(CC.with_name(f"stage{i}") for i in range(1, 4))]
SOURCE = """module transport;
import std.stream;

async i32 byte() {
    match (await read_byte()) {
        Some(value) => { return cast<i32>(value); }
        None => { return -1; }
    }
}

async i32 test() {
    scope {
        auto pending = spawn byte();
        await yield_now();
        request_cancel(pending);
        request_cancel(pending);
        i32 skipped = await pending;
        #check(skipped == -1);
    }
    i32 command = await byte();
    if (command == -1) {
        i32 again = await byte();
        #check(again == -1);
        return -1;
    }
    if (command == 1) { return await byte(); }
    if (command == 2) {
        scope {
            auto idle = spawn byte();
            await sleep_ticks(5);
            request_cancel(idle);
            i32 empty = await idle;
            #check(empty == -1);
            return 42;
        }
    }
    if (command == 3) {
        match (await stream.read_message()) {
            Ok(message) => { return cast<i32>(message.size); }
            Err(e) => {
                #check(e == stream.ReadError.Truncated);
                return 254;
            }
        }
    }
    if (command == 4) {
        scope {
            auto first = spawn byte();
            auto second = spawn byte();
            i32 b = await second;
            i32 a = await first;
            #check(a == 0 && b == 255);
            return 42;
        }
    }
    return command;
}
"""


def run(args, code=0, **kwargs):
    result = subprocess.run(args, capture_output=True, timeout=15, **kwargs)
    assert result.returncode == code, (args, code, result.returncode, result.stderr)
    return result


@contextmanager
def connection(ip="127.0.0.1"):
    family = socket.AF_INET6 if ip == "::1" else socket.AF_INET
    with socket.socket(family) as listener, socket.socket(family) as writer:
        listener.settimeout(5)
        listener.bind((ip, 0))
        listener.listen(1)
        writer.settimeout(5)
        writer.connect(listener.getsockname())
        with listener.accept()[0] as reader:
            yield reader, writer


def transfer(args, data, code, *, ip="127.0.0.1", blocking=True, close=True):
    with connection(ip) as (reader, writer):
        reader.setblocking(blocking)
        fd = reader.fileno()
        flags = fcntl.fcntl(fd, fcntl.F_GETFL)
        writer.sendall(data)
        if close:
            writer.shutdown(socket.SHUT_WR)
        result = run([*args, str(fd)], code, pass_fds=(fd,), input=b"\x17")
        assert not result.stdout and not result.stderr
        assert fcntl.fcntl(fd, fcntl.F_GETFL) == flags


def interrupted(args, reset):
    # Queue one byte before launch. Wait for it to be consumed, not an
    # arbitrary delay, before completing or resetting the stream.
    with connection() as (reader, writer):
        fd = reader.fileno()
        writer.sendall(b"\x01" if reset else b"\x03\x04C")
        reader.settimeout(5)
        assert reader.recv(1, socket.MSG_PEEK)
        reader.setblocking(True)
        with subprocess.Popen([*args, str(fd)], pass_fds=(fd,),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
            try:
                deadline = time.monotonic() + 10
                while True:
                    try:
                        assert reader.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
                    except BlockingIOError:
                        break
                    assert time.monotonic() < deadline and child.poll() is None, args
                    time.sleep(.001)
                if reset:
                    writer.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    writer.close()
                else:
                    writer.sendall(b"100")
                out, err = child.communicate(timeout=10)
                start = SOURCE.index("await read_byte()")
                trap = f"T0013 at [{start},{start+17})\n".encode()
                assert not out and child.returncode == (101 if reset else 4), (args, err)
                assert err == (trap if reset else b""), (args, err)
            finally:
                if child.poll() is None:
                    child.kill()


def rejected(args, src):
    for text in ("0", "1", "2", "2147483648", "9999999999999999", "3x", "03", "+3", "-3", " 3"):
        assert run([*args, text], 2).stderr
    assert run(args, 2).stderr
    with socket.socket() as listener, socket.socket(type=socket.SOCK_DGRAM) as udp, src.open() as f:
        def reject(obj):
            fd = obj.fileno()
            assert b"TCP" in run([*args, str(fd)], 2, pass_fds=(fd,)).stderr
        reject(f)
        read, write = os.pipe()
        with os.fdopen(read, "rb") as pipe, os.fdopen(write, "wb"):
            reject(pipe)
        reject(listener)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        reject(listener)
        udp.connect(listener.getsockname())
        reject(udp)
        left, right = socket.socketpair()
        with left, right:
            reject(left)
        with connection() as (reader, _):
            reader.setsockopt(socket.SOL_SOCKET, socket.SO_RCVLOWAT, 2)
            reject(reader)


def cleanup(work):
    # Inspect the duplicate before process exit can mask an ownership bug.
    probe = work / "lifetime.c"
    probe.write_text(r'''
#include "runtime/task.h"
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
int main(int argc, char **argv) {
    static Machine m;
    assert(argc==2);
    int source=atoi(argv[1]);
    for (int i=0; i<32; ++i) {
        assert(!rt_input_tcp(&m,argv[1]));
        int owned=m.input;
        assert(owned>=3 && owned!=source && fcntl(owned,F_GETFD)==FD_CLOEXEC);
        if (!setjmp(m.unwind)) rt_fail(&m,INPUT_ERROR,1,2);
        rt_clear(&m);
        assert(!m.input && fcntl(owned,F_GETFD)==-1 && errno==EBADF);
        assert(fcntl(source,F_GETFD)>=0);
    }
    return 0;
}
''')
    binary = work / "lifetime"
    run([os.environ.get("CC", "cc"), "-std=c99", "-O2", "-DC100_INTERPRETER", "-I", ROOT,
         probe, ROOT/"runtime/task.c", ROOT/"runtime/trap.c", "-lm", "-o", binary])
    with connection() as (reader, writer):
        fd = reader.fileno()
        writer.sendall(b"*")
        run([binary, str(fd)], pass_fds=(fd,))
        reader.settimeout(2)
        assert reader.recv(1) == b"*"
        reader.close()
        assert writer.recv(1) == b""


def exercise(args, src):
    # A cancelled notification leaves byte 42 available. No EOF is required.
    transfer(args, b"*", 42, close=False)
    transfer(args, b"", 255)
    transfer(args, b"\x02", 42, close=False)
    transfer(args, b"\x03\x02x", 254)
    transfer(args, b"\x04\x00\xff", 42, ip="::1", blocking=False)
    interrupted(args, reset=False)
    interrupted(args, reset=True)
    rejected(args, src)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="TCP input ") as folder:
        work = Path(folder)
        cleanup(work)
        source = work / "reader.c100"
        source.write_text(SOURCE)
        flags = [source, "--async", "test", "--input-tcp"]
        exercise([CC, "run", *flags], source)
        for other in (["--stdin"], ["--input-hex", ""], ["--trace"], ["--input-file", source],
                      ["--input-tcp", "3"], ["--print-result"]):
            run([CC, "run", *flags, "3", *other], 2)
        run([CC, "schedule", source, "test", "--input-tcp", "3"], 2)
        for opts in (["--shared"], ["--freestanding"], ["--host", "bootstrap/host.c"]):
            run([CC, "build", *flags, *opts, "-o", work/"bad"], 2)
        assert not (work/"bad").exists()
        for cc in STAGES:
            target = work / "read"
            for opt in ("0", "2"):
                run([cc, "build", *flags, "--opt", opt, "-o", target])
                exercise([target], source)
                run([target, "3", "4"], 2)
            for invalid in ([source, "--input-tcp"], [*flags, "3"], [*flags, "--stdin"],
                            [*flags, "--input-file"], [*flags, "--input-hex", "00"],
                            [*flags, "--input-tcp"], [*flags, "--print-result"]):
                run([cc, "build", *invalid, "-o", work/"bad"], 2)
            assert not (work/"bad").exists()
            # A descriptor argument cannot grant access to ordinary scripted builds.
            run([cc, "build", source, "--async", "test", "--input-hex", "2a", "-o", target])
            with connection() as (reader, writer):
                writer.sendall(b"!")
                fd = reader.fileno()
                run([target, str(fd)], 42, pass_fds=(fd,))
                reader.settimeout(2)
                assert reader.recv(1) == b"!"
        assert "tcp" in json.loads(run([CC, "capabilities", "--json"]).stdout)["executor"]["hostedInput"]
    print("Hosted TCP input passed loopback, EOF, cancellation, reset, descriptor and isolation checks")
