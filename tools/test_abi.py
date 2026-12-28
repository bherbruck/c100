"""Check stage-zero host bindings and compile LP64 layout probes on two targets."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG", "clang")
PROBE = """
#include <stddef.h>
#include <stdint.h>
#include "runtime/host.h"
_Static_assert(__CHAR_BIT__ == 8 && __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__, "byte order");
_Static_assert(sizeof(int) == 4 && _Alignof(int) == 4, "i32");
_Static_assert(sizeof(void *) == 8 && sizeof(uintptr_t) == 8, "address");
_Static_assert(sizeof(size_t) == 8 && _Alignof(uint64_t) == 8, "cell");
typedef struct { uint64_t address, length; } View;
typedef uint64_t Function;
typedef struct { uint8_t delta; int32_t offset; const int32_t *factor; } Captures;
typedef struct { Function entry; uint64_t bias; } Callback;
typedef struct { uint64_t unit, count; } Entry;
_Static_assert(sizeof(View) == 16 && offsetof(View, length) == 8, "view pair");
_Static_assert(sizeof(Function) == 8 && offsetof(Callback, bias) == 8, "thin function");
_Static_assert(sizeof(Captures) == 16 && offsetof(Captures, offset) == 4 &&
               offsetof(Captures, factor) == 8, "inline environment");
_Static_assert(sizeof(Entry[2]) == 32 && offsetof(Entry, count) == 8, "ledger stride");
int probe(int n) { return io_set(2, 3, io_read(n)); }
"""
BRIDGE = """
void c100_host_init(int argc, char **argv) { (void)argc; (void)argv; }
int io_read(int offset) { return offset + 1; }
int io_set(int a, int b, int c) { return a - b + c; }
"""
PROGRAM = """
module demo;
i32 io_read(i32 offset) { return 0; }
i32 io_set(i32 a, i32 b, i32 c) { return 0; }
i32 main() {
    #check(io_read(-2) == -1);
    #check(io_set(40,1,3) == 42);
    return 0;
}
"""


def run(*cmd, status=0, **options):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=30, **options)
    if p.returncode != status:
        raise RuntimeError(f"{cmd} expected {status}, got {p.returncode}\n{p.stdout}\n{p.stderr}")
    return p.stdout


def layouts(tmp):
    ledger = ROOT / "examples/ledger.c100"
    rows = [line.split() for line in run(CC, "ir", ledger).splitlines()]
    for op, immediates in (("view", {"2"}), ("index", {"2"}), ("offset", {"0", "1"})):
        actual = {row[5] for row in rows if len(row) > 5 and row[1] == op}
        if actual != immediates:
            raise ValueError((op, actual))
    ir = run(CC, "llvm", ledger)
    for triple, machine in (("x86_64-linux-gnu", 62), ("aarch64-linux-gnu", 183)):
        obj = tmp / (triple + ".o")
        # No target sysroot or linker is required. Check both a freestanding C
        # translation unit and the actual generated LLVM module.
        for lang, source, flags in (("c", PROBE, ["-ffreestanding", "-std=c11", "-I", ROOT]),
                                    ("ir", ir, ["-Wno-override-module"])):
            run(CLANG, "-target", triple, "-Werror", *flags, "-x", lang, "-c", "-",
                "-o", obj, input=source)
            elf = obj.read_bytes()[:20]
            if elf[:6] != b"\x7fELF\x02\x01" or int.from_bytes(elf[18:20], "little") != machine:
                raise ValueError((triple, lang, elf))
        print("Compiled C layout probe and ledger LLVM IR for", triple)


def callables(tmp):
    src = ROOT / "examples/callables.c100"
    ir = run(CC, "ir", src)
    # One hidden input cell followed by one cell for the function argument.
    assert "identity slots=" in ir and "input=2 result=1 callable_bytes=8" in ir
    rows = [line.split() for line in ir.splitlines() if line.strip()]
    assert {row[5] for row in rows if row[1] == "index"} == {"1"}
    assert {row[5] for row in rows if row[1] == "offset"} == {"0","1"}
    assert [row[-1] for row in rows if row[2] == "<lambda>"] == [
        "callable_bytes=8", "callable_bytes=4", "callable_bytes=4", "callable_bytes=16"]
    fields = [(0,4),(0,4),(0,1),(4,4),(8,8)]
    for op in ("pack","unpack"):
        assert [(int(row[4]),int(row[5])) for row in rows if row[1] == op] == fields
    llvm = run(CC, "llvm", src)
    assert "call i64 @rt_alloc" not in llvm
    assert "getelementptr i8" in llvm
    run(CC, "run", src)
    for opt in ("0", "2"):
        program = tmp / ("callables" + opt)
        run(CC, "build", src, "-o", program, "--opt", opt)
        run(program)
    print("Thin function arguments, results, arrays and packed captures passed at -O0 and -O2")


def bindings(tmp):
    src = tmp / "bridge.c100"
    host = tmp / "test host.c"
    out = tmp / "program"
    src.write_text(PROGRAM)
    host.write_text(BRIDGE)
    cmd = [CC, "build", src, "--host", host, "-o", out]
    for opt in ("0", "2"):
        run(*cmd, "--opt", opt)
        run(out)
    previous = out.read_bytes()
    for stub in ("bool io_mode(){return true;}", "i32 io_mode(i32 a){return a;}",
                 "i32 io_read(u32 a){return 0;}", "i32 io_other(){return 0;}",
                 "i32 io_mode() #requires(true){return 0;}", "pub i32 io_mode(){return 1;}",
                 "i32 io_mode(){return 1;} #pure i32 f(){return io_mode();}"):
        src.write_text("module bad;" + stub + "i32 main(){return 0;}")
        run(*cmd, status=1, env={**os.environ, "C100_CLANG": str(tmp / "nonexistent")})
        if out.read_bytes() != previous:
            raise ValueError("Bad signature changed a previously published executable")
    src.write_text(PROGRAM)
    host.write_text(BRIDGE.replace("int io_read", "long io_read"))
    run(*cmd, status=2)
    if out.read_bytes() != previous:
        raise ValueError("Host failure replaced a previously published executable")
    print("Host calls passed at -O0 and -O2, incompatible signatures rejected")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="c100 abi ") as directory:
        layouts(Path(directory))
        callables(Path(directory))
        bindings(Path(directory))
