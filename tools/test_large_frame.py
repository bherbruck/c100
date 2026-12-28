"""Source-level differential tests for packed loops in large freestanding transforms."""
import argparse
import ctypes as ct
from pathlib import Path
import re
import tempfile

from test_leaf import CLANG, ROOT, capture, run


# One reduction at either end of the function. The second may need its
# original checked loop for a negative seed, overflow or a late bad index.
SOURCE = """module large;
i32 adjust(i32 x) { return x+1; }
i32 transform_main(slice<u8> data, slice_mut<u8> buf) {
    u8 tag = data[0];
    buf[0] = 17;
    i32 first = 0;
    usize i = 1;
    while (i < data.len) {
        first = first + cast<i32>(data[i]);
        i = i + 1;
    }
    PADDING
    i32 changed = adjust(first);
    first = changed;
    buf[0] = cast<u8>(first % 256);
    usize stop = buf.len;
    if (tag == 3 || tag == 4) { stop = stop + 1; }
    i32 second = first;
    if (tag == 1 || tag == 4) { second = 2147483630; }
    if (tag == 2) { second = -7; }
    usize j = 0;
    while (j < stop) {
        second = second + cast<i32>(buf[j]);
        j = j + 1;
    }
    buf[j-1] = cast<u8>(j % 256);
    #check(tag != 5);
    return second;
}
"""

# A real escape into the callee, not just a pointer type in an unused function.
ESCAPE = (SOURCE.replace("i32 adjust(i32 x) { return x+1; }",
                         "i32 adjust(mut i32* x) { *x = *x+1; return *x; }")
          .replace("adjust(first)", "adjust(&mut first)")
          .replace("first = changed;", "#check(first == changed);"))


def cases():
    for n in (0, 1, 15, 16, 17, 31, 32, 33, 255, 256, 257, 4097):
        payload = bytes((i*173 + n) % 256 for i in range(n))
        initial = bytes((j*79 + 9) % 256 for j in range(max(1, n)))
        for tag in (0, 2, 3, 5):
            yield bytes([tag]) + payload, initial
    # Each term is one. The sum fits through exactly 17 additions.
    # At 18 the overflow must win over a subsequent bounds trap.
    for tag in (1, 4):
        for size in (1, 16, 17, 18, 33):
            yield bytes([tag, 0]), bytes([1])*size


def reference(data, initial):
    tag = data[0]
    first = 1 + sum(data[1:])
    out = bytearray(initial)
    out[0] = first % 256
    seed = 2147483630 if tag in (1, 4) else -7 if tag == 2 else first
    total = seed + sum(out)
    trap = {3: 6, 4: 6, 5: 3}.get(tag, 0)
    if total > 2147483647:
        trap = 1
    out[-1] = len(out) % 256
    return (trap, -123, initial) if trap else (0, total, bytes(out))


def exercise(fn, frames):
    scratch = (ct.c_uint64 * 32768)()
    for data, initial in cases():
        needed = len(data) + len(initial) + frames
        assert needed + 2 <= len(scratch)
        for cells, expected in ((needed-1, (7, -123, initial)), (needed, reference(data, initial))):
            ct.memset(scratch, 0xA5 if cells == needed else 0xFF, ct.sizeof(scratch))
            scratch[0] = scratch[cells+1] = 0xBADF00D
            arg = ct.create_string_buffer(data, len(data))
            out = ct.create_string_buffer(b"<"+initial+b">", len(initial)+2)
            answer = ct.c_int32(-123)
            status = fn(ct.byref(scratch, 8), cells, arg, len(data),
                        ct.byref(out, 1), len(initial), ct.byref(answer))
            actual = status, answer.value, out.raw[1:-1]
            assert actual == expected, (data[0], len(data), cells, actual[:2], expected[:2])
            assert scratch[0] == scratch[cells+1] == 0xBADF00D
            assert arg.raw == data and out.raw[:1] + out.raw[-1:] == b"<>"


def check(tmp, opts, name, guards, escape=False):
    src = tmp / f"{name}.c100"
    src.write_text((ESCAPE if escape else SOURCE).replace("PADDING", "#check(true);\n    "*guards))
    ir = run(opts.compiler, "ir", src).stdout.decode()
    slots = {fn: int(n) for fn, n in re.findall(r"^fn \d+ (\S+) slots=(\d+)", ir, re.M)}
    slots_main = slots["transform_main"]
    ops = len(ir.split(" transform_main slots=")[1].splitlines()) - 1
    assert slots_main > 1024 and (ops > 4096) == (guards == 2112), (name, slots_main, ops)
    # The late loop begins past the former cap. In particular the clone
    # of the first loop must not collide with any original instruction.
    assert ops > 2 * guards
    # Include both bookkeeping cells. The helper runs after an output write.
    frames = slots_main + slots["adjust"] + 2
    for level in ("0", "2"):
        obj, lib = tmp/"unit.o", tmp/f"{name}-{level}.so"
        run(opts.compiler, "build", src, "--freestanding", "--opt", level, "-o", obj,
            env=capture(tmp))
        assert not run("nm", "-u", obj).stdout.strip()
        text = (tmp/"input.ll").read_text()
        decision, = [line for line in text.splitlines() if "; frame=" in line and f"cells={slots_main} " in line]
        fast = level == "2" and not escape and not opts.baseline
        assert ("frame=compact " if fast else "frame=scratch ") in decision, decision
        assert text.count("load <16 x i8>") == (2 if fast else 0), decision
        run(CLANG, "-shared", obj, "-o", lib)
        fn = ct.CDLL(str(lib)).c100_transform
        fn.argtypes = [ct.c_void_p, ct.c_size_t]*3 + [ct.POINTER(ct.c_int32)]
        fn.restype = ct.c_int
        exercise(fn, frames)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", nargs="?", type=Path, default=ROOT/"build/c100")
    parser.add_argument("--baseline", action="store_true", help="expect the old 1024/4096 fallback")
    args = parser.parse_args()
    args.compiler = args.compiler.resolve()
    with tempfile.TemporaryDirectory(prefix="large frames ") as folder:
        work = Path(folder)
        check(work, args, "wide", 1024)
        check(work, args, "long", 2112)
        check(work, args, "escaped", 1024, escape=True)
    print("Large frame reductions, address escape, exact scratch, trap order and rollback passed")
