"""Installed standard modules in the finite self-hosted profile."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LIB = """module std.slice;
pub #pure bool is_empty(slice<u8> bytes) #ensures(result == (bytes.len == 0)) {
    return bytes.len == 0;
}
pub void touch() {}
"""
MATH = """module std.math;
import std.slice;
pub #pure i32 answer(slice<u8> bytes) {
    if (slice.is_empty(bytes)) {return 42;}
    return 0;
}
"""
APP = """module app;
import std /* prefix */ . slice;
import std.math;
i32 main(){
    u8[2] bytes=[1,2];
    slice<u8> empty=view(bytes,0,0);
    slice.touch();
    #check(slice.is_empty(empty));
    return math.answer(empty);
}
"""


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def run(*args, cwd, status=0, env=None):
    proc = subprocess.run(args, cwd=cwd, capture_output=True, timeout=20, env=env)
    assert proc.returncode == status, (args, proc.returncode, proc.stderr[:500], proc.stdout[:500])
    return proc


def suite(work):
    install = work / "relocated"
    outside = work / "unrelated"
    project = work / "project"
    src = project / "input.c100"
    out = outside / "executable"
    math = install / "std/math.c100"
    shared = install / "std/slice.c100"
    compilers = [install / "bin" / f for f in ("c100", "stage1", "stage2", "stage3")]
    seeds = compilers[1:]
    compilers[0].parent.mkdir(parents=True)
    for cc in compilers:
        shutil.copy2(ROOT / "build" / cc.name, cc)
    (install / "compiler").mkdir()
    shutil.copy2(ROOT / "compiler/seed_rt.h", install / "compiler")
    write(shared, LIB)
    write(math, MATH)
    write(src, APP)
    # A project or current directory must not supply native build headers.
    write(outside / "compiler/seed_rt.h", '#error "wrong header"')
    write(outside / "std/slice.c100", "invalid")
    check_env = dict(os.environ, PATH="", C100_CLANG="/nonexistent/clang")

    def verify(path, *flags, code=None, stages=compilers):
        results = set()
        for cc in stages:
            p = run(cc, "check", path, "--json", *flags, cwd=outside,
                    env=check_env, status=1 if code else 0)
            obj = json.loads(p.stdout)
            assert obj["ok"] == (code is None), obj
            span = None
            if code:
                d = obj["diagnostics"][0]
                assert d["code"] == code, (cc, obj)
                span = (d["file"], d["start"], d["end"])
            results.add((obj["revision"], span))
        assert len(results) == 1, results
        return results.pop()

    revision, _ = verify(src)
    assert verify(src, "--root", install)[0] == revision
    assert verify(src, "--root", project)[0] == revision
    via_link = outside / "compiler-link"
    via_link.symlink_to(seeds[-1])
    assert verify(src, stages=[via_link])[0] == revision
    assert len({run(cc, "emit-c", src, cwd=outside).stdout for cc in seeds}) == 1
    for cc in seeds:
        for opt in ("0", "2"):
            run(cc, "build", src, "-o", out, "--opt", opt, cwd=outside)
            run(out, cwd=outside, status=42)
    for cc in seeds:
        run(cc, "build", src, "-o", shared, cwd=outside, status=2)
        assert shared.read_text() == LIB
    # The generated translation uses the installed header even when launched
    # through a symlink. An absent or redirected header cannot be substituted.
    run(via_link, "build", src, "-o", out, cwd=outside)
    run(out, cwd=outside, status=42)
    first = out.read_bytes()
    header = install / "compiler/seed_rt.h"
    saved = header.with_suffix(".saved")
    header.rename(saved)
    run(seeds[-1], "build", src, "-o", out, cwd=outside, status=2)
    header.symlink_to(saved)
    run(seeds[-1], "build", src, "-o", out, cwd=outside, status=2)
    assert out.read_bytes() == first
    header.unlink()
    saved.rename(header)
    write(shared, LIB + "// revision change\n")
    assert verify(src)[0] != revision
    write(shared, LIB)
    assert verify(src)[0] == revision

    # A library is checked through every pass. Imported entry points cannot
    # satisfy the executable entry requirement for a different root module.
    for library in (shared, math):
        verify(library)
        for cc in seeds:
            p = run(cc, "build", library, "-o", out, cwd=outside, status=1)
            assert b"E0301" in p.stderr and out.read_bytes() == first
            run(cc, "emit-c", library, cwd=outside, status=1)
    write(src, "module lib; import helper; pub i32 value(){return helper.main();}")
    write(project / "helper.c100", "module helper; pub i32 main(){return 42;}")
    verify(src)
    for cc in seeds:
        run(cc, "build", src, "-o", out, cwd=outside, status=1)
    write(src, "module lib; pub i32 value(){return missing;}")
    verify(src, code="E0301")
    write(project / "main.c100", "module main;")
    for declaration in ("const i32 main=42;", "pub type main=i32;", "import main;",
                        "pub bool main(){return true;}", "pub i32 main(i32 x){return x;}"):
        write(src, "module lib; " + declaration)
        verify(src, code="E0400")

    # Import errors refer to the importing file. Diagnostics inside the
    # library must preserve the installed path and local UTF-8 byte offsets.
    write(src, APP)
    write(math, MATH.replace("42", "/* 🌙 */ missing"))
    _, (path, start, end) = verify(src, code="E0301")
    assert Path(path).resolve() == math and math.read_bytes()[start:end] == b"missing"
    write(math, MATH.replace("std.math", "std.other"))
    verify(src, code="E0303")
    write(math, MATH)
    write(shared, LIB.replace("pub void", "void"))
    verify(src, code="E0301")
    write(shared, LIB)
    write(src, "module app;import std.absent;")
    verify(src, code="E0200")
    write(src, "module app;import std..math;")
    verify(src, code="E0100")
    write(src, "module app;import other.slice;")
    verify(src, code="E0100")
    write(src, LIB)
    verify(src, code="E0302")
    write(src, APP)
    shadow = project / "std/slice.c100"
    write(shadow, LIB)
    verify(src, code="E0302")
    assert verify(src, "--root", install)[0] == revision
    shadow.unlink()
    os.link(shared, shadow)
    verify(src, code="E0302")
    shadow.unlink()
    shadow.symlink_to(outside / "std/slice.c100")
    verify(src, code="E0302")

    # Host traversal is descriptor-relative. Even a link to a file inside
    # the trusted directory is refused by the seed host profile.
    shadow.unlink()
    shared.rename(shared.with_suffix(".saved"))
    shared.symlink_to(shared.with_suffix(".saved"))
    verify(src, code="E0200", stages=seeds)
    shared.unlink()
    os.mkfifo(shared)
    verify(src, code="E0200")
    shared.unlink()
    verify(src, code="E0200")
    write(outside / "outside.c100", "module std.deep.outside;")
    (install / "std/deep").symlink_to(outside, target_is_directory=True)
    write(src, "module app;import std.deep.outside;")
    verify(src, code="E0200")
    assert out.read_bytes() == first


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix='c100 std "relocation" ') as directory:
        suite(Path(directory))
    print("Seed library-only checking, relocated imports, UTF-8 spans, shadows and safe lookup passed")
