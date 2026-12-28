"""Check bounded FIFO state transitions against an independent deque."""
from collections import deque
import ctypes as ct
import json
from pathlib import Path
import random
import subprocess
import tempfile

from test_packed import CC, CLANG, ROOT, execute


SOURCE = """module fifo;
import std.channels;

i32 code(channels.ChannelError error) {
    if (error == channels.ChannelError.Invalid) { return -1; }
    if (error == channels.ChannelError.Closed) { return -2; }
    if (error == channels.ChannelError.Full) { return -3; }
    return -4;
}

i32 transform_main(slice<u8> op, slice_mut<u8> queue) {
    if (op[0] == 0) {
        match (channels.init(queue)) {
            Ok(n) => { return cast<i32>(n); }
            Err(e) => { return code(e); }
        }
    }
    if (op[0] == 1 || op[0] == 4) {
        match (channels.try_send(queue, op[1])) {
            Ok(n) => { #check(op[0] != 4); return cast<i32>(n); }
            Err(e) => { return code(e); }
        }
    }
    if (op[0] == 2) {
        match (channels.try_receive(queue)) {
            Ok(byte) => { return cast<i32>(byte); }
            Err(e) => { return code(e); }
        }
    }
    match (channels.close(queue)) {
        Ok(n) => { return cast<i32>(n); }
        Err(e) => { return code(e); }
    }
}
"""


def build(folder, opt):
    path = folder / "fifo.c100"
    obj = folder / f"fifo-{opt}.o"
    lib = obj.with_suffix(".so")
    path.write_text(SOURCE)
    subprocess.run([CC, "build", path, "--freestanding", "--opt", opt, "-o", obj], check=True)
    assert not subprocess.check_output(["nm", "-u", obj]).strip()
    subprocess.run([CLANG, "-shared", obj, "-o", lib], check=True)
    fn = ct.CDLL(str(lib)).c100_transform
    fn.argtypes = [ct.c_void_p, ct.c_size_t]*3 + [ct.c_void_p]
    return fn


def exercise(fn):
    rng = random.Random(2026137)
    for size in (0, 1, 2, 3, 259, 300):
        for op in range(4):
            state = bytes(size)
            execute(fn, bytes([op, 42]), state, 0, -1, state, 1024)
    for capacity in range(1, 256):
        for header in ((capacity, 0, 0), (0, 0, 2), (0, 0, 255), (255, 255, 1),
                       (0, min(capacity+1, 255), 2 if capacity == 255 else 0)):
            state = bytes(header) + rng.randbytes(capacity)
            for op in (1, 2, 3):
                execute(fn, bytes([op, 42]), state, 0, -1, state, 1024)
        state = bytearray(rng.randbytes(capacity+3))
        queue = deque()
        closed = False
        head = 0
        # Fill, hit Full, wrap around, then check arbitrary interleavings,
        # idempotent close, drain, reset and a failed publication after a store.
        steps = [0, 2, 4] + [1]*(capacity+1) + [2, 1] + [rng.choice((1, 2)) for _ in range(25)]
        for op in steps + [3, 3, 1] + [2]*(capacity+1) + [0, 1, 0, 2]:
            prior = bytes(state)
            byte = rng.randrange(256)
            if op == 0:
                head, closed = 0, False
                queue.clear()
                value = capacity
            elif op == 1:
                if closed:
                    value = -2
                elif len(queue) == capacity:
                    value = -3
                else:
                    state[3 + (head + len(queue)) % capacity] = byte
                    queue.append(byte)
                    value = len(queue)
            elif op == 2:
                if queue:
                    value = queue.popleft()
                    head = (head + 1) % capacity
                else:
                    value = -2 if closed else -4
            elif op == 3:
                closed = True
                value = len(queue)
            else:
                execute(fn, bytes([op, byte]), prior, 3, None, None, 1024)
                continue
            state[:3] = bytes([head, len(queue), closed])
            execute(fn, bytes([op, byte]), prior, 0, value, bytes(state), 1024)


def main():
    library = ROOT / "std/channels.c100"
    subprocess.check_output([CC, "prove", library, "--strict"])
    info = json.loads(subprocess.check_output([CC, "describe", "std.channels.try_send", "--json"]))
    assert info["effects"] == ["external"] and info["capabilities"] == ["core"]
    assert info["parameters"][0]["mode"] == "exclusive"
    assert "examples/channels.c100" in info["examples"]
    example = ROOT / "examples/channels.c100"
    args = ["--async", "example"]
    assert subprocess.run([CC, "run", example, *args], timeout=15).returncode == 42
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        for opt in ("0", "2"):
            exe = folder / "answer"
            subprocess.run([CC, "build", example, *args, "--opt", opt, "-o", exe], check=True)
            assert subprocess.run([exe], timeout=15).returncode == 42
            exercise(build(folder, opt))
    print("Channel FIFO passed all 255 capacities, invalid state, wraparound, close, rollback and async delivery")


if __name__ == "__main__":
    main()
