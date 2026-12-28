"""Check cross-target diagnostics and lock identities without a cross linker."""
import json
import os
from pathlib import Path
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
    fake.write_text("#!/bin/sh\ncp \"$FAKE_OUTPUT\" \"$3\"\n")
    fake.chmod(0o700)
    source = work/"other"
    env = dict(os.environ, C100_CLANG=str(fake), FAKE_OUTPUT=str(source))
    for data in (old, old[:8], b"not an ELF object", CC.read_bytes()):
        source.write_bytes(data)
        run("build", unit, *ARM, "--locked", arm, "-o", obj, env=env, status=2)
        assert obj.read_bytes() == old
    run("build", unit, *ARM, "--locked", host, "-o", obj, status=1)
    assert obj.read_bytes() == old
    assert not list(work.glob(".c100-*"))

print("Freestanding target checks, lock isolation, malformed and wrong-machine output rejection passed")
