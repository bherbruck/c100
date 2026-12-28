"""Seed C exports, callback declarations and compatibility with stage zero."""
from pathlib import Path
import os
import tempfile

import test_interop as api
from test_seed_borrowed import BUILD, NO_TOOLS, STAGES, run


def header_matrix(tmp):
    # Signature contents cover each scalar code, an escaped module name,
    # names with lengths, view qualifiers and mixed platform layouts.
    src = tmp / "demo.c100"
    scalar = "".join(f"pub {ty} same_{ty}({ty} x){{return x;}}" for ty, _, _ in api.TYPES)
    fields = "".join(f"u8 {'n'*105}{i};" for i in range(24))
    programs = [
        api.DATA.replace("module data;", "module a_Z /* gap */ .Zed;") + scalar,
        # A callback symbol over 4095 bytes requires an array initializer.
        f"module big;pub struct Big{{{fields}}};pub Big add(Big x){{return x;}}",
        "module width; pub i32 " + "a"*128 + "(i32 x){return x;}",
    ]
    for n, text in enumerate(programs):
        src.write_text(text)
        headers = []
        for cc in STAGES:
            api.C100 = cc
            dest = tmp / f"{n} {cc.name}"
            api.build(src, dest, "--opt", "2")
            headers.append((dest / "c100.h").read_bytes())
        assert len(set(headers)) == 1, (n, "header mismatch")
        run(api.CC, "-x", "c", "-std=c11", "-pedantic-errors", "-Werror", "-DC100_CALLBACKS",
            "-Iruntime", "-fsyntax-only", dest / "c100.h")
        if n == 0:
            # Link callers compiled against the opposite stage's header.
            caller = tmp / "caller.c"
            caller.write_text(api.DATA_CALLER.replace("c100_data_", "c100_aZuZZZdZZed_"))
            for current, other in [(STAGES[0], STAGES[-1]), (STAGES[-1], STAGES[0])]:
                out = tmp / "caller"
                run(api.CC, "-std=c11", "-I", tmp / f"0 {current.name}", caller,
                    tmp / f"0 {other.name}" / "libc100.so", "-o", out)
                run(out)


def policies(tmp):
    src, dest = tmp / "root.c100", tmp / "exports"
    helper, lock = tmp / "helper.c100", tmp / "lock"
    src.write_text("module root;import helper;pub i32 next(){return helper.step();}")
    helper.write_text("module helper;pub i32 step(){return 42;}")
    for cc in STAGES[1:]:
        api.C100 = cc
        run(cc, "lock", src, "-o", lock)
        api.build(src, tmp / ("locked " + cc.name), "--locked", lock)
        helper.write_text("module helper;pub i32 step(){return 0;}")
        api.build(src, dest, "--locked", lock, status=1, env=NO_TOOLS)
        helper.write_text("module helper;pub i32 step(){return 42;}")
        for args in [("--c-imports", "bad.c"), ("--c-object", "bad.o"), ("--print-result",),
                     ("--require-cert", "next", "proof")]:
            api.build(src, dest, *args, status=2, env=NO_TOOLS)
        api.build(src, dest, "--export", "helper.step", status=1, env=NO_TOOLS)
        assert not dest.exists()
    # All hosted self-built stages must accept the original template
    # without a synthetic use, and return the same header as stage zero.
    src.write_text("module demo;pub T id<T>(T x){return x;}pub i32 ok(){return 1;}")
    headers = []
    for cc in STAGES:
        api.C100 = cc
        target = tmp / ("template " + cc.name)
        api.build(src, target, "--export", "ok")
        headers.append((target / "c100.h").read_bytes())
        err = api.build(src, dest, "--export", "id", status=1, env=NO_TOOLS)
        assert "E0301" in err.stderr and not dest.exists()
    assert len(set(headers)) == 1 and b"c100_demo_id(" not in headers[0]
    src.write_text("module demo;pub i32 " + "a"*129 + "(){return 1;}")
    for cc in STAGES:
        api.C100 = cc
        p = api.build(src, dest, status=1, env=NO_TOOLS)
        assert "E0400" in p.stderr and not dest.exists()


def resource_traps(tmp):
    src, caller = tmp / "work.c100", tmp / "budget.c"
    src.write_text("""module budget;
i32 recurse(){return recurse();}
pub i32 update(slice_mut<i32> p,i32 mode){
    p[0]=9;
    if(mode==1){while(true){}}
    if(mode==2){return recurse();}
    return p[0]+1;
}
""")
    caller.write_text("""#include "c100.h"
#include <assert.h>
int main(void) {
    int32_t value = 1, out = 2;
    assert(c100_budget_update(&value,1,1,&out)==10);
    assert(value==1 && out==2);
    assert(c100_budget_update(&value,1,2,&out)==11);
    assert(value==1 && out==2);
    assert(c100_budget_update(&value,1,0,&out)==0);
    assert(value==9 && out==10);
    return 0;
}
""")
    for opt in ("0", "2"):
        output = tmp / ("bounded " + opt)
        exe = tmp / "budget"
        api.build(src, output, "--opt", opt)
        api.link(caller, exe, output)
        run(exe, env=NO_TOOLS)


def publication_race(tmp):
    src, dest = api.DEMO / "numbers.c100", tmp / "race"
    # Install an empty destination after a successful real link but before
    # publication. An ordinary rename() would replace it.
    wrapped = tmp / "forge destination"
    wrapped.write_text('#!/bin/sh\n"$REAL_CLANG" "$@" || exit $?\nmkdir "$DESTINATION"\n')
    wrapped.chmod(0o700)
    env = dict(os.environ, DESTINATION=str(dest), REAL_CLANG=os.getenv("C100_CLANG", "clang"),
               C100_CLANG=str(wrapped))
    api.build(src, dest, status=2, env=env)
    assert dest.is_dir() and not list(dest.iterdir())


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed api, $ ") as path:
        tmp = Path(path)
        header_matrix(tmp)
        policies(tmp)
        api.C100 = STAGES[-1]
        publication_race(tmp)
        resource_traps(tmp)
        api.execution(tmp)
        api.extended(tmp)
        api.compatibility(tmp)
        api.rejection(tmp)
        api.publication(tmp)
    print("Seed exports passed cross-stage headers, link compatibility, rollback and C callers")


if __name__ == "__main__":
    main()
