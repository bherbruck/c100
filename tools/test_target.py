"""Check cross-target diagnostics and lock identities without a cross linker."""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
ARM = ["--freestanding", "--target", "aarch64-linux-gnu"]
HOST = ["--freestanding", "--target", "x86_64-pc-linux-gnu"]
OFFLINE = dict(os.environ, PATH="", C100_CLANG="/absent/clang")


def run(*args, status=0, env=OFFLINE):
    p = subprocess.run([CC, *args], capture_output=True, env=env, timeout=15)
    assert p.returncode == status, (args, p.returncode, p.stdout[:512], p.stderr[:512])
    return p


def check(path, *args, code=None):
    p = run("check", path, "--json", *args, status=int(bool(code)))
    result = json.loads(p.stdout)
    assert result["ok"] == (code is None), result
    if code:
        assert result["diagnostics"][0]["code"] == code, result
    return result["revision"]


def damaged_tables(data):
    # Mutate a valid output while preserving ELF class, machine and file type.
    headers, = struct.unpack_from("<Q", data, 40)
    stride, count = struct.unpack_from("<HH", data, 58)
    rows = range(headers, headers + count * stride, stride)
    table, = [pos for pos in rows if struct.unpack_from("<I", data, pos + 4)[0] == 2]
    symbols, size, link = struct.unpack_from("<QQI", data, table + 24)
    strings = rows[link]
    start, length = struct.unpack_from("<QQ", data, strings + 24)
    assert stride == 64 and data[start + length - 1] == 0 and size >= 48
    entries = range(symbols, symbols + size, 24)
    entry, = [pos for pos in entries
              if data.startswith(b"c100_run\0", start + struct.unpack_from("<I", data, pos)[0])]
    text = rows[struct.unpack_from("<H", data, entry + 6)[0]]
    text_size, = struct.unpack_from("<Q", data, text + 32)
    for pos, fmt, value in (
        (40, "Q", 2**64 - 1), (58, "H", 0), (60, "H", 0), (60, "H", 65535),
        (table + 4, "I", 1), (table + 4, "I", 11), (table + 8, "Q", 0x800),
        (table + 24, "Q", 2**64 - 1), (table + 32, "Q", 0),
        (table + 32, "Q", size - 1), (table + 32, "Q", 2**64 - 1),
        (table + 40, "I", count), (table + 44, "I", 0), (table + 56, "Q", 0),
        (strings + 4, "I", 2), (start + length - 1, "B", 65),
        (symbols, "I", 1), (symbols + size - 24, "I", length),
        (symbols + size - 18, "H", 0), (symbols + size - 18, "H", 65535),
        # A defined name alone is insufficient. Check binding, type,
        # visibility, section, start, size and executable storage.
        (entry + 4, "B", 0x22), (entry + 4, "B", 0x11), (entry + 5, "B", 2),
        (entry + 6, "H", 0xfff1), (entry + 8, "Q", text_size), (entry + 16, "Q", 0),
        (entry + 16, "Q", 2**64 - 1), (text + 8, "Q", 2), (text + 8, "Q", 4),
    ):
        bad = bytearray(data)
        struct.pack_into("<" + fmt, bad, pos, value)
        yield bad
    # Duplicate the entire entry in place of another global function.
    other = next(pos for pos in entries if pos != entry and data[pos + 4] == 0x12)
    bad = bytearray(data)
    bad[other:other + 24] = data[entry:entry + 24]
    yield bad


with tempfile.TemporaryDirectory(prefix="core profile ") as tmp:
    work = Path(tmp)
    unit = ROOT / "examples/packet.c100"
    host, arm = work/"host.lock", work/"arm.lock"
    run("lock", unit, *ARM, "-o", arm)
    run("lock", unit, *HOST, "-o", host)
    arm_bytes = arm.read_bytes()
    assert arm_bytes.replace(ARM[-1].encode(), HOST[-1].encode(), 1) == host.read_bytes()
    assert check(unit, *ARM, "--locked", arm) == check(unit, *HOST, "--locked", host)
    check(unit, *ARM, "--locked", host, code="E0304")
    check(unit, "--freestanding", "--locked", arm, code="E0304")
    check(unit, "--freestanding", "--locked", host)
    for flags in (["--target", ARM[-1]], ARM + ARM[1:], ["--freestanding", "--target", "unknown"]):
        run("check", unit, *flags, status=2)
    src = work/"bad.c100"
    # A target-specific diagnostic must survive transitive resolution and
    # refer to the failing module's import, including with Clang unavailable.
    dep = work/"feature.c100"
    src.write_text("module invalid;import feature;i32 main(){return 0;}")
    # Checked transport callbacks and DNS codecs need no socket grant.
    dep.write_text("module feature; import std.net; import std.dns;")
    for flags in (ARM, HOST, []):
        check(src, *flags)
    for name, hint in (("fs","bytes_main"), ("process","host"),
                       ("time","elapsed ticks"), ("sync","std.channels"),
                       ("missing","capabilities"), ("stream","std.text"), ("async","synchronous")):
        dep.write_text(f"module feature; import std.{name};")
        expected = "E0600" if name in ("stream", "async") else "E0200"
        for flags in (ARM, HOST):
            report = json.loads(run("check",src,"--json",*flags,status=1).stdout)
            row, = report["diagnostics"]
            assert row["code"]==expected and Path(row["file"])==dep, row
            assert f"std.{name}" in dep.read_text()[row["start"]:row["end"]], row
            assert all(t in row["message"] for t in (flags[-1],hint,"freestanding",f"std.{name}")), row
            for cmd in ("lock","build"):
                message = run(cmd,src,*flags,"-o",arm,status=1).stderr.decode()
                assert row["message"] in message and arm.read_bytes()==arm_bytes, message
        if expected=="E0600":
            check(src)
        else:
            message = run("check",src,status=1).stderr.decode()
            assert HOST[-1] in message and "hosted" in message, message
            if name=="fs":
                assert "--input-file" in message
    for code, body in (
        ("E0301", "i32 unused(){return 1;}"),
        ("E0600", "i32 main(){return 0;} void unused(){auto x=alloc(1);free(x);}"),
        ("E0600", "async i32 other(){return 0;} i32 main(){return 0;}"),
        ("E0400", "i32 bytes_main(slice_mut<u8> b){return 1;}"),
        ("E0400", "i32 main(){return 1;} i32 bytes_main(slice<u8> b){return 1;}"),
    ):
        src.write_text("module invalid;" + body)
        for flags in (ARM, HOST):
            check(src, *flags, code=code)
            run("lock", src, *flags, "-o", arm, status=1)
            assert arm.read_bytes() == arm_bytes

    # A successful compiler process can still produce an object for the wrong
    # architecture. Keep the last good output if its ELF header is unsuitable.
    obj = work/"good.o"
    run("build", unit, *HOST, "-o", obj, env=os.environ)
    old = obj.read_bytes()
    fake = work/"fake compiler"
    fake.write_text("#!/bin/sh\n/bin/cp \"$FAKE_OUTPUT\" \"$3\"\n")
    fake.chmod(0o700)
    source = work/"other"
    env = dict(OFFLINE, C100_CLANG=str(fake), FAKE_OUTPUT=str(source))
    source.write_bytes(old)
    run("build", unit, *HOST, "-o", obj, env=env)
    assert obj.read_bytes() == old

    def reject(data, flags=HOST, program=unit):
        source.write_bytes(data)
        result = run("build", program, *flags, "-o", obj, env=env, status=2)
        assert obj.read_bytes() == old and not list(work.glob(".c100-*"))
        return result.stderr

    for data in (old, old[:8], b"not an ELF object", CC.read_bytes()):
        reject(data, ARM + ["--locked", arm])
    for data in damaged_tables(old):
        reject(data)

    # Replay real objects with the opposite ABI. Even complete objects
    # without external dependencies must match the selected entry.
    transform = work/"transform.c100"
    transform.write_text("module transform; i32 transform_main(slice<u8> input, "
                         "slice_mut<u8> output) { return 0; }")
    run("build", transform, *HOST, "-o", source, env=os.environ)
    reject(source.read_bytes())
    reject(old, program=transform)

    def compile_object(code):
        subprocess.run([os.environ.get("C100_CLANG", "clang"), "-ffreestanding", "-fno-pic",
                        "-x", "c", "-c", "-", "-o", source], input=code.encode(),
                       check=True, timeout=15)
        return bytearray(source.read_bytes())

    for name, program in (("c100_run", unit), ("c100_transform", transform)):
        data = compile_object(f"int {name}_suffix(void){{return 0;}}")
        assert b"missing freestanding entry: " + name.encode() in reject(data, program=program)
    reject(compile_object("int c100_run(void){return 0;} int c100_transform(void){return 0;}"))

    # Produce real undefined strong and weak references. Changing only the
    # machine field also exercises the AArch64 scanner without a cross linker.
    for attr in ("", "__attribute__((weak))"):
        code = f"extern int dependency(void) {attr}; int use(void){{return dependency();}}"
        data = compile_object(code)
        for flags, machine in ((HOST, 62), (ARM, 183)):
            struct.pack_into("<H", data, 18, machine)
            assert b"undefined freestanding symbol: dependency" in reject(data, flags)

    run("build", unit, *ARM, "--locked", host, "-o", obj, status=1)
    assert obj.read_bytes() == old
    assert not list(work.glob(".c100-*"))

print("Freestanding target checks, lock isolation, ELF symbol validation and rollback passed")
