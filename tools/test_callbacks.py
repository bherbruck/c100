"""Exercise the opt-in typed callback adapter from real C callers on Linux."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = os.environ.get("CC", "cc")
C100 = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
MODULE = """module plugin;
pub struct Sample { f64 value; u8 tag; };
pub void noop(){}
pub i32 transform(i32 x){return x+1;}
pub Sample update(slice_mut<Sample> a, bool ok){
    a[0].value=a[0].value+a[0].value;
    #check(ok);
    return a[0];
}
"""


def run(*args, fails=False):
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=80)
    assert (result.returncode != 0) == fails, (args, result.returncode, result.stdout, result.stderr)
    return result


def test(tmp, opt):
    def library(name, source):
        src = tmp / f"{name}.c100"
        src.write_text(source)
        run(C100, "build", src, "--opt", opt, "--c-api", "-o", tmp / name)
        return tmp / name / "libc100.so"

    first = library("first", MODULE)
    second = library("second", MODULE.replace("x+1", "x+43"))
    incompatible = library("bad", MODULE.replace("i32", "u32").replace("u8 tag", "i8 tag"))
    assert first.with_name("c100.h").read_bytes() == second.with_name("c100.h").read_bytes()
    current, candidate = tmp / "active.so", tmp / "updated.so"
    shutil.copy(first, current)
    shutil.copy(second, candidate)
    bad_object = tmp / "bad_object.so"
    dependency = tmp / "dependency.so"
    src = tmp / "fixture.c"
    src.write_text("int c100abi1_plugin_transform_ii;\n")
    run(CC, "-shared", "-fPIC", src, "-o", bad_object)
    src.write_text("int placeholder;\n")
    run(CC, "-shared", "-fPIC", src, "-Wl,--no-as-needed", first, "-o", dependency)
    symlink = tmp / "link"
    symlink.symlink_to(first)

    caller = tmp / "caller"
    common = [CC, "-std=c11", "-pthread", "-Wall", "-Wextra", "-Werror", "-pedantic",
              f"-O{opt}", "-Iruntime", "-I", first.parent]
    run(*common, "tools/test_callbacks.c", "runtime/callback.c", "-ldl",
        "-Wl,--wrap=c100cb_enter,--wrap=c100cb_enter_at,--wrap=dlopen", first, "-o", caller)
    result = run(caller, first, second, incompatible, current, candidate, bad_object,
                 dependency, symlink, tmp, src)
    assert "replacement passed" in result.stdout and not result.stderr

    # Retained-only clients require no link against the initial library.
    src.write_text("""#define C100_CALLBACKS
#include "c100.h"
#include <assert.h>
int main(int argc,char **argv) {
    assert(argc==2);
    c100cb_type_plugin_noop fn;
    assert(!c100cb_register_plugin_noop(argv[1],&fn));
    assert(!fn.invoke(fn.context));
    assert(!c100cb_invoke_at_plugin_noop(fn.context, 1));
    assert(c100cb_invoke_at_plugin_noop(fn.context, 2) == C100_CB_STALE);
    return c100cb_release(fn.context);
}
""")
    run(*common, src, "runtime/callback.c", "-ldl", "-o", caller)
    run(caller, first)
    src.write_text("""#define C100_CALLBACKS
#include "c100.h"
void wrong(c100cb_type_plugin_noop cb) {
    c100cb_type_plugin_transform t=cb;
    (void)t;
}
""")
    run(*common, "-c", src, "-o", tmp / "invalid.o", fails=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="typed callbacks ", dir=ROOT / "build") as name:
        for opt in ("0", "2"):
            tmp = Path(name) / opt
            tmp.mkdir()
            test(tmp, opt)
    print("Typed borrowed and registered callbacks passed at -O0 and -O2")
