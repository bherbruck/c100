"""Build and run the optional adapter against checked C100 handlers offline."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DRIVER = Path(sys.argv[1] if len(sys.argv)>1 else ROOT/"build/c100").resolve()
CC = os.environ.get("CC") or "cc"
FLAGS = ["-std=c99", "-Wall", "-Wextra", "-Wpedantic", "-Werror", "-I."]
if os.environ.get("C100_NETWORK_SANITIZE") == "1":
    FLAGS += ["-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-g", "-no-pie"]
    os.environ.update(ASAN_OPTIONS="detect_leaks=1:halt_on_error=1", UBSAN_OPTIONS="halt_on_error=1")


def run(*args):
    subprocess.run(args, cwd=ROOT, check=True, timeout=60)


def failures(work, level):
    unit = work/"fail.c100"
    unit.write_text("""module fail;
i32 transform_main(slice<u8> input, slice_mut<u8> output) {
    output[0] = 99;
    #check(input[0] != 0);
    return 99;
}
""")
    probe = work/"probe.c"
    probe.write_text("""#include "runtime/network.h"
#include <assert.h>
#include <errno.h>
int main(void) {
    int trap = 0;
    size_t size = 33;
    uint8_t out = 7, in = 0;
    assert(c100_net_filter(&in,1,&out,1,&size,&trap)==EFAULT);
    assert(trap==3 && size==33 && out==7);
    in = 1;
    assert(c100_net_filter(&in,1,&out,1,&size,&trap)==EOVERFLOW);
    assert(!trap && size==33 && out==7);
    return 0;
}
""")
    run(DRIVER, "build", unit, "--freestanding", "--opt", level, "-o", work/"bad.o")
    run(CC, *FLAGS, "-O"+level, "runtime/network_filter.c", probe, work/"bad.o", "-o", work/"probe")
    run(work/"probe")


with tempfile.TemporaryDirectory(prefix="C100 network $ ") as folder:
    work = Path(folder).resolve()
    for level in ("0", "2"):
        run(DRIVER, "build", "examples/network/reply.c100", "--freestanding",
            "--opt", level, "-o", work/"reply.o")
        run(CC, *FLAGS, "-O"+level, "runtime/network_resolver.c", "-o", work/"resolver")
        run(CC, *FLAGS, "-O"+level, "-pthread", "-Wl,--wrap=send",
            "runtime/network.c", "runtime/network_filter.c", "tools/test_network.c",
            work/"reply.o", "-o", work/"host")
        run(work/"host", work/"resolver")
        failures(work, level)
print("Both optimization levels passed with C100 transform rollback")
