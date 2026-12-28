"""Hosted input is opt-in and works through the interpreter and native tasks."""
import array
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import termios
import time

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
STREAM = ROOT / "examples/stream.c100"
RACE = ROOT / "examples/cancel.c100"

SOURCE = """module readers;
async i32 receive() {
    match (await read_byte()) {
        Some(byte) => { return cast<i32>(byte); }
        None => { return -1; }
    }
}
async i32 pair() {
    scope {
        auto a = spawn receive();
        auto b = spawn receive();
        i32 second = await b;
        i32 first = await a;
        #check(first == 0 && second == 255);
        return 42;
    }
}
async i32 cancel_waiter() {
    scope {
        auto child = spawn receive();
        await sleep_ticks(10);
        request_cancel(child);
        request_cancel(child);
        i32 received = await child;
        #check(received == -1);
        return 42;
    }
}
async i32 middle() {
    scope {
        auto a = spawn receive();
        auto b = spawn receive();
        auto c = spawn receive();
        await yield_now();
        request_cancel(b);
        i32 first = await a;
        i32 removed = await b;
        i32 third = await c;
        #check(first == 40 && removed == -1 && third == 2);
        return first + third;
    }
}
async i32 eof() {
    i32 x = await receive();
    i32 y = await receive();
    #check(x == -1 && y == -1);
    return 42;
}
"""


def run(args, expected=0, **kwargs):
    proc = subprocess.run(args, capture_output=True, timeout=10, **kwargs)
    assert proc.returncode == expected, (args, proc.returncode, proc.stderr, proc.stdout[:200])
    return proc


def commands(src, entry, work):
    args = [src, "--async", entry, "--stdin"]
    yield [CC, "run", *args]
    for opt in ("0", "2"):
        exe = work / "reader"
        run([CC, "build", *args, "--opt", opt, "-o", exe])
        yield [exe]


def wait_for_drain(reader, child):
    deadline = time.monotonic() + 5
    remaining = array.array("i", [0])
    while True:
        # Sample exit first. The child can consume the final byte and
        # exit between two observations. Only a nonempty pipe sampled
        # *after* exit proves that it left a fragment unread.
        status = child.poll()
        fcntl.ioctl(reader, termios.FIONREAD, remaining, True)
        if not remaining[0]:
            return
        assert status is None, ("reader exited with pending input", status, remaining[0])
        assert time.monotonic() < deadline, ("reader stalled", remaining[0])
        time.sleep(0.001)


def drain_on_exit():
    # Force the read and exit at poll time. Checking pending bytes
    # before polling used to reject this valid final fragment.
    reader, writer = os.pipe()
    try:
        class Finishing:
            def poll(self):
                assert os.read(reader, 1) == b"x"
                return 8

        os.write(writer, b"x")
        wait_for_drain(reader, Finishing())
        os.write(writer, b"xy")
        try:
            wait_for_drain(reader, Finishing())
        except AssertionError as error:
            assert error.args == (("reader exited with pending input", 8, 1),)
        else:
            raise AssertionError("unread byte accepted")
    finally:
        os.close(writer)
        os.close(reader)


def pipe(args, fragments, expected, *, blocking=False, wait_for_read=False):
    # Leave the producer open. A reader that waits for EOF or blocks
    # a cancellation timer will hang and fail this test.
    reader, writer = os.pipe()
    try:
        os.set_blocking(reader, blocking)
        with subprocess.Popen(args, stdin=reader, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
            try:
                for data in fragments:
                    os.write(writer, data)
                    if wait_for_read:
                        wait_for_drain(reader, child)
                stdout, stderr = child.communicate(timeout=10)
                assert child.returncode == expected, (args, child.returncode, stderr, stdout)
                assert os.get_blocking(reader) == blocking
            finally:
                if child.poll() is None:
                    child.kill()
    finally:
        os.close(writer)
        os.close(reader)


def main(work):
    drain_on_exit()
    src = work / "readers.c100"
    src.write_text(SOURCE)
    for args in commands(STREAM, "packet", work):
        for data, expected in [(b"", 255), (b"\x00", 0), (b"\x03xx", 255),
                               (b"A", 254), (b"\x04C100", 4), (bytes([64])+bytes(range(64)), 64)]:
            run(args, expected, input=data)
        pipe(args, [b"\x04", b"C", b"100"], 4)
        for blocking in (False, True):
            pipe(args, [bytes([x]) for x in [8, *range(8)]], 8,
                 blocking=blocking, wait_for_read=True)
        # A directory is a readable descriptor that fails on read(2).
        fd = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
        try:
            trap = run(args, 101, stdin=fd).stderr
            start = STREAM.read_bytes().index(b"await read_byte()")
            assert trap == f"T0013 at [{start},{start+17})\n".encode(), trap
        finally:
            os.close(fd)
    for args in commands(src, "pair", work):
        run(args, 42, input=bytes([0, 255]))
    for args in commands(src, "eof", work):
        run(args, 42, input=b"")
    for args in commands(src, "cancel_waiter", work):
        pipe(args, [], 42)
    for args in commands(src, "middle", work):
        pipe(args, [bytes([40, 2])], 42)
    for args in commands(RACE, "race", work):
        pipe(args, [b"*"], 42)
    # No implicit system input, even with data on descriptor zero.
    run([CC, "run", STREAM, "--async", "packet"], 255, input=b"\x00")
    run([CC, "build", STREAM, "--async", "packet", "-o", work / "empty"])
    run([work / "empty"], 255, input=b"\x00")
    for flags in [[], ["--stdin"], ["--input-hex", ""], ["--trace"], ["--seed", "42"]]:
        entry = ["--async", "packet"] if flags else []
        run([CC, "run", STREAM, *entry, "--stdin", *flags], 2)
    run([CC, "schedule", STREAM, "packet", "--stdin"], 2)
    run([CC, "build", STREAM, "--stdin", "--async", "packet", "--shared", "-o", work/"bad"], 2)
    assert not (work/"bad").exists()
    profile = json.loads(run([CC,"index",STREAM]).stdout)["executor"]
    assert profile["input"] == "scripted-bytes" and profile["hostedInput"] == ["stdin", "file", "tcp"]


with tempfile.TemporaryDirectory(prefix="c100 stdin ") as folder:
    main(Path(folder))
print("Hosted task input, FIFO reads, cancellation, EOF, error spans and replay isolation passed")
