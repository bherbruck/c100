"""Optional LLVM C API live backend and system linker. Pass compiler and library paths."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from test_patch import CC, ROOT, SOURCE, session, retirement, async_fallback

LIB = Path(sys.argv[2]).resolve(strict=True)
ENV = dict(os.environ, C100_CLANG="/no/clang")
LD = shutil.which("ld")
assert LD


def args(src, *opts, status):
    p = subprocess.run([CC, "live", src, *opts], input=b"quit\n", env=ENV,
                       timeout=10, capture_output=True)
    assert p.returncode == status, (opts, p)
    if status == 1:
        reply = json.loads(p.stdout)
        assert reply["error"] == "native build failed" and reply["revision"] == 0


def failures(src):
    src.write_text(SOURCE)
    args(src, "--llvm-lib", LIB, status=2)
    args(src, "--native", "--llvm-lib", "relative", status=2)
    args(src, "--native", "--llvm-lib", LIB, "--llvm-lib", LIB, status=2)
    args(src, "--native", "--llvm-lib", src, status=1)
    args(src, "--native", "--llvm-lib", src.parent/"missing", status=1)
    # A real loadable object that does not provide the LLVM C APIs.
    bad = src.parent/"unrelated library.so"
    subprocess.run([LD,"-shared",ROOT/"build/shared.o","-o",bad],check=True)
    args(src, "--native", "--llvm-lib", bad, status=1)
    linker = src.parent/"ld"
    linker.symlink_to(LD)
    lib = src.parent/"LLVM library.so"
    lib.symlink_to(LIB)
    env = dict(ENV, PATH=str(src.parent))
    with session(src, env, lib) as (_, request):
        ready = request()
        assert ready["ok"] and ready["native_backend"] == "llvm" and ready["native_emitted"] == 10
        handle = request("call saved")["handle"]
        assert request("call " + handle + " 41")["value"] == 42
        # The library stays pinned to the session. There is no compiler
        # or linker command available until the symlink is restored.
        lib.unlink()
        linker.unlink()
        changed = SOURCE.replace("n+1", "n+20")
        src.write_text(changed)
        error = request("reload 1")
        assert error["revision"] == 1 and error["error"] == "native build failed", error
        assert request("call outer 41")["value"] == 42
        assert request("call " + handle + " 41")["value"] == 42
        src.write_text("// shift 🌙\n" + SOURCE)
        status = request("reload 1")
        assert status["ok"] and status["native_emitted"] == 0
        zero = request("call divide 0")
        assert zero["trap"] == "T0002" and src.read_bytes()[zero["start"]:zero["end"]] == b"84 / n"
        linker.symlink_to(LD)
        src.write_text(changed)
        status = request("reload 2")
        assert status["ok"] and status["native_emitted"] == 1 and status["native_images"] == 2
        for cmd in ("call outer 41", "call "+handle+" 41", "call invoke", "call capture 38"):
            assert request(cmd)["value"] == 61
        src.write_text(changed.replace("n+20","unknown"))
        assert request("reload 3")["error"] == "rejected"
        assert request("call invoke")["value"] == 61


def seed(src):
    source = (ROOT/"compiler/seed.c100").read_text()
    src.write_text(source)
    with session(src, ENV, LIB) as (_, request):
        total = request()["native_emitted"]
        assert request("call digit 48")["value"] == 1
        src.write_text(source.replace("48 <= c", "49 <= c"))
        reply = request("reload 1")
        assert reply["semantic_checked"] == reply["native_emitted"] == 1
        assert reply["reused"] == total-1 and request("call digit 48")["value"] == 0


with tempfile.TemporaryDirectory(prefix="c100 native test ") as folder:
    src = Path(folder)/"sample.c100"
    failures(src)
    seed(src)
    retirement(src, LIB)
    async_fallback(src, LIB)
print(f"Verified compiler edits, bindings, rollback, trap spans, retirement and async with {LIB.name}")
