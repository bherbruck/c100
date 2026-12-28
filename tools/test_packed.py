"""Differential tests for reachable compact byte staging and the fallback."""
import ctypes as ct
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT/"build/c100").resolve()
CLANG = os.environ.get("C100_CLANG", "clang")
PROBE = """#!/bin/sh
printf '%s\\n' "$@" > "$ARGUMENTS"
exec "$REAL_CLANG" "$@"
"""
SOURCE = """
module packed;
T keep<T>(T x) { return x; }
i32 nested(i32 n) {
    if (n == 0) { return 0; }
    return nested(n - 1);
}
i32 rewrite(slice<u8> data, slice_mut<u8> out, u8 code)
    #requires(code != 4) #ensures(result != -5)
{
    out[0] = 33;
    if (code == 1) { return cast<i32>(out[0] + 255); }
    if (code == 2) { return 100 / (cast<i32>(code) - 2); }
    #check(code != 3);
    if (code == 5) { return -5; }
    if (code == 6) { return cast<i32>(data[data.len]); }
    if (code == 8) {
        while (code == 8) #invariant(code != 8) { break; }
    }
    if (code == 9) { return cast<i32>(cast<u8>(cast<u32>(code) + 256)); }
    if (code == 11) { return nested(520); }
    if (code == 12) { out[out.len] = code; }
    if (code == 13) { auto bad = view(data, data.len, 0); }
    if (code == 14) { auto bad = view(data, 0, data.len + 1); }
    usize i = 0;
    while (i < data.len && i + 1 < out.len) {
        out[i + 1] = keep::<u8>(data[i]);
        i = i + 1;
    }
    return -7;
}
i32 transform_main(slice<u8> input, slice_mut<u8> output) {
    if (input.len < 3 || output.len < 3) { return -1; }
    u8 code = input[0];
    auto rest = view(input, 1, input.len);
    auto data = view(rest, 1, rest.len);
    output[0] = 55;
    auto out = view_mut(output, 1, output.len - 1);
    return rewrite(data, out, code);
}
"""
ENTRY = """
i32 transform_main(slice<u8> input, slice_mut<u8> output) {
    output[0] = input[1];
    return cast<i32>(output[1]);
}
"""
# Each incompatible body must be excluded only when it is unreachable.
FALLBACK = [
    "u8 unused(){ u8[2] a=[4,5]; return a[1]; }",
    "u8 unused(){ u8[1] a=[5]; auto s=view(a,0,1); return s[0]; }",
    "i8 unused(slice<i8> s){ return s[0]; }",
    "u16 unused(slice_mut<u16> s){ return s[0]; }",
    "u8 unused(slice<u8> s){ auto ptr=&s[0]; return *ptr; }",
    "u8 unused(){ u8 x=5; auto ptr=&x; return *ptr; }",
    "u8 id(u8 x){ return x; } u8 unused(){ auto f=id; return f(7); }",
    "u8 unused(u8 x){ auto f=fn[x]()->u8{return x;}; return f(); }",
    "struct R {u8 x;}; u8 unused(){auto r=R{x:1}; return r.x;}",
    "u8 unused(u8 x){" + "x=x+1;"*250 + "auto p=&x; return *p;}",
]


def build(tmp, label, source, level, packed):
    obj, lib = tmp/f"{label}.o", tmp/f"{label}.so"
    path = tmp/f"{label}.c100"
    path.write_text(source)
    env = dict(os.environ, REAL_CLANG=CLANG, C100_CLANG=str(tmp/"probe"),
               ARGUMENTS=str(tmp/"args"))
    subprocess.run([CC, "build", path, "--freestanding", "--opt", level,
                    "-o", obj], check=True, cwd=ROOT, env=env)
    options = (tmp/"args").read_text().splitlines()
    assert ("-DC100_CORE_PACKED" in options) == packed, (label, options)
    assert not subprocess.check_output(["nm", "-u", obj]).strip()
    if "-DC100_CORE_TRANSFORM" not in options:
        assert not packed
        return None
    subprocess.run([CLANG, "-shared", obj, "-o", lib], check=True)
    fn = ct.CDLL(str(lib)).c100_transform
    fn.argtypes = [ct.c_void_p, ct.c_size_t]*3 + [ct.c_void_p]
    return fn


def execute(fn, src, initial, trap, expected, want, cells=65536):
    scratch = (ct.c_uint64 * (cells+2))()
    ct.memset(scratch, 0xa5, ct.sizeof(scratch))
    buf = ct.create_string_buffer(b"!" + src + b"?")
    out = ct.create_string_buffer(b"[" + initial + b"]")
    result = ct.c_int32(123)
    got = fn(ct.byref(scratch,8), cells, ct.byref(buf,1) if src else None,
             len(src), ct.byref(out,1) if initial else None, len(initial), ct.byref(result))
    assert scratch[0] == scratch[-1] == 0xa5a5a5a5a5a5a5a5
    assert buf.raw == b"!" + src + b"?\0"
    assert (got, result.value) == (trap, 123 if trap else expected), (src[:8], cells, got, result)
    assert out.raw == b"[" + (initial if trap else want) + b"]\0"


def check(fn):
    for code, trap in [(v,v) for v in (1,2,3,4,5,6,8,9,11)] + [(v,6) for v in (12,13,14)]:
        execute(fn, bytes([code, 0, 255]), b"abcd", trap, None, None)
        execute(fn, b"\xff\0\xfe", b"abcd", 0, -7, b"7!\xfed")
    rng = random.Random(3100)
    for count in [0,1,2,3,4,7,8,9,15,16,17,127,256,257,4097]:
        for size in [0,1,2,3,4,7,8,13,16,33,256,4099]:
            data = (b"\xff" + rng.randbytes(count))[:count]
            initial = rng.randbytes(size)
            if min(count,size) < 3:
                execute(fn, data, initial, 0, -1, initial)
            else:
                n = min(count-2,size-3)
                execute(fn, data, initial, 0, -7, b"7!" + data[2:2+n] + initial[2+n:])


def adjacent(fn):
    # The two byte ranges may share an allocation. Test adjacency in
    # both orders, a one-byte overlap, and rollback after both stores.
    scratch = (ct.c_uint64 * 65536)()
    rng = random.Random(3700)
    for n in (3, 7, 15, 16, 17, 31, 32, 33, 63, 64, 65, 255, 256, 4097):
        for reverse in (False, True):
            for code, overlap in ((255, 0), (3, 0), (255, 1)):
                data = bytes([code]) + rng.randbytes(n-1)
                old = rng.randbytes(n)
                before = b"!" + (old + data if reverse else data + old) + b"?"
                storage = ct.create_string_buffer(before, len(before))
                left, right = 1, n+1-overlap
                src, dest = (right,left) if reverse else (left,right)
                result = ct.c_int32(123)
                trap = fn(scratch, len(scratch), ct.byref(storage,src), n,
                          ct.byref(storage,dest), n, ct.byref(result))
                if overlap or code == 3:
                    assert (trap, result.value, storage.raw) == (7 if overlap else 3, 123, before)
                else:
                    expected = b"7!" + data[2:-1] + old[-1:]
                    assert (trap, result.value) == (0, -7)
                    assert storage.raw == before[:dest] + expected + before[dest+n:]


def main(tmp):
    shim = tmp/"probe"
    shim.write_text(PROBE)
    shim.chmod(0o700)
    fixtures = [build(tmp, "bytes"+level, SOURCE, level, level=="2") for level in ("0", "2")]
    for fn in fixtures:
        check(fn)
        adjacent(fn)
    # Compute the full scratch threshold from the unoptimized ABI. Crossing
    # it must change the outcome at exactly the same size in packed mode.
    src, initial = b"\xff\0\xfe", b"abcd"
    scratch = (ct.c_uint64*2048)()
    for cells in range(len(scratch)):
        out, result = ct.create_string_buffer(initial), ct.c_int32(0)
        if not fixtures[0](scratch,cells,src,len(src),out,len(initial),ct.byref(result)):
            break
    else:
        raise AssertionError("no successful invocation")
    for fn in fixtures:
        for n in range(cells):
            execute(fn, src, initial, 7, None, None, n)
        execute(fn, src, initial, 0, -7, b"7!\xfed", cells)
    calls = ["unused()", "unused()", "unused(view(a,0,1))", "unused(view_mut(a,0,1))",
             "unused(input)", "unused()", "unused()", "unused(input[0])", "unused()", "unused(input[0])"]
    assert len(calls) == len(FALLBACK)
    for i, (body, call) in enumerate(zip(FALLBACK, calls)):
        prefix = "module fallback;\n"+body
        fn = build(tmp, f"dead{i}", prefix+ENTRY, "2", True)
        execute(fn, b"\x11\xfe", b"\xaa\xbc", 0, 188, b"\xfe\xbc")
        # All branches count even when they are skipped by the test input.
        local = {2:"i8[1] a=[1];", 3:"u16[1] a=[1];"}.get(i,"")
        probe = f"if(input[0]==0){{{local}return cast<i32>({call});}}"
        entry = ENTRY.replace("output[0] =", probe+"output[0] =")
        fn = build(tmp, f"fallback{i}", prefix+entry, "2", False)
        execute(fn, b"\x11\xfe", b"\xaa\xbc", 0, 188, b"\xfe\xbc")
    # Size alone no longer forces fallback. Keep the original large body.
    wide = "u8 unused(u8 x){" + "x=x+1;"*250 + "return x;}"
    fn = build(tmp, "wide", "module wide;\n"+wide+ENTRY, "2", True)
    execute(fn, b"\x11\xfe", b"\xaa\xbc", 0, 188, b"\xfe\xbc")
    build(tmp, "read", "module read; i32 bytes_main(slice<u8> x){return cast<i32>(x[0]);}", "2", False)
    build(tmp, "kernels", (ROOT/"bench/kernels.c100").read_text(), "2", True)
    print("Compact byte staging, nested views, scratch limits, rollback and fallback passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="packed core ") as folder:
        main(Path(folder))
