"""Exercise the installed sanitizer planner against small, observable C inputs."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DRIVER = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve(strict=True)
ARGS = ("build/c100", "rebuild", "--sanitize")
GUARD = """
#ifndef __has_feature
#define __has_feature(x) 0
#endif
#if !defined(__SANITIZE_ADDRESS__) && !__has_feature(address_sanitizer)
#error address sanitizer missing from preprocessing
#endif
#if !defined(C100_INTERPRETER) || defined(__PIE__) || defined(__PIC__)
#error unexpected variant
#endif
"""


def run(*args, status=0, **overrides):
    result = subprocess.run(args, cwd=root, env=dict(env, **overrides), capture_output=True,
                            timeout=45, text=True)
    assert result.returncode == status, (args, result.returncode, result.stdout, result.stderr)
    assert "runtime error:" not in result.stderr and "Sanitizer" not in result.stderr
    return result


def snapshot(paths):
    return {p: (p.lstat().st_ino, p.lstat().st_mtime_ns, p.read_bytes())
            for p in paths if p.exists()}


def rejected(*args, **overrides):
    watched = [*protected, binary, stamp, *cache.glob("*")]
    before = snapshot(watched)
    result = run(*args or ARGS, status=2, **overrides)
    assert not result.stdout and result.stderr
    assert snapshot(watched) == before
    assert not list(build.glob(".rebuild-*"))


def check(compiled, linked, published):
    data = json.loads(run(*ARGS).stdout)
    assert data == dict(schema=1, profile="sanitize", compiled=compiled,
                        reused=4-compiled, linked=linked, published=published), data
    assert snapshot(protected) == original
    assert not list(build.glob(".rebuild-*"))


with tempfile.TemporaryDirectory(prefix='sanitize "$ offline" ') as tmp:
    root = Path(tmp) / "checkout $(touch invoked)"
    tools = root / "tools"
    runtime = root / "runtime"
    bootstrap = root / "bootstrap"
    build = root / "build"
    host = root / "host tools"
    for folder in (tools, runtime, bootstrap, build, host):
        folder.mkdir(parents=True)
    for name in ("cc", "as", "ld"):
        (host / name).symlink_to(shutil.which(name))
    cc = host / "system compiler"
    cc.symlink_to(host / "cc")
    env = dict(os.environ, PATH=str(host), CC=str(cc), LC_ALL="C",
               ASAN_OPTIONS="detect_leaks=1", LSAN_OPTIONS="exitcode=96")
    planner = Path(shutil.copy2(ROOT / "tools/rebuild.c100", tools))
    shutil.copy2(ROOT / "tools/format.c100", tools)
    normal = Path(shutil.copy2(DRIVER, build / "c100"))
    binary = build / "c100-sanitize"
    cache = build / ".rebuild.sanitize"
    stamp = build / ".sancompile"
    (build / ".rebuild").mkdir()
    protected = [build / name for name in (".compile", ".rebuild/owner", ".rebuild/config",
                                           "runtime.o", "host.o", "shared.o", "task.o")]
    for path in protected:
        path.write_bytes(b"ordinary build")
    protected.append(normal)
    original = snapshot(protected)
    stamp.write_text("old Make command")
    assert "rebuild [--sanitize]" in run("build/c100", "--help").stdout
    assert run("build/c100", "fmt", planner).stdout == planner.read_text()
    rejected(*ARGS, "--sanitize")
    rejected(*ARGS, "--opt", "2")
    rejected("build/c100", "rebuild", "--sanitise")

    # Each driver unit requires instrumentation. A request to preprocess
    # even one PIC variant would fail. An excluded bridge cannot help link.
    (bootstrap / "host.c").write_text("#error excluded bridge\n")
    (bootstrap / "main.c").write_text(GUARD + """
extern int answer(void);
extern volatile int a, b;
int main(void) { return answer() + a + b; }
""")
    header = bootstrap / "amount.h"
    header.write_text("#define VALUE 40\n")
    extra = bootstrap / "helper $(false) file.c"
    source = GUARD + '#include "amount.h"\nint answer(void) { return VALUE; }\n'
    extra.write_text(source)
    (runtime / "trap.c").write_text(GUARD + "volatile int a = 1;\n")
    task = runtime / "task.c"
    task.write_text(GUARD + "volatile int unused = 1;\n")
    rejected()
    assert not binary.exists() and not cache.exists()
    task.write_text(GUARD + "volatile int b = 1;\n")
    rejected(CC="/absent/compiler")
    rejected(CC="/bin/true")

    # A normal cache marker never authorizes replacing the sanitizer cache.
    cache.mkdir()
    marker = cache / "owner"
    marker.write_text("C100 stage-zero rebuild cache v1\n")
    rejected()
    marker.unlink()
    cache.rmdir()
    binary.symlink_to(normal)
    rejected()
    binary.unlink()
    check(4, True, 1)
    assert not stamp.exists()
    run(binary, status=42)
    before = snapshot([binary])
    # The preprocessor guard alone cannot detect flags lost at compile time.
    data = binary.read_bytes()
    assert b"__asan_init" in data and b"__ubsan_handle_add_overflow_abort" in data
    key = (cache / "config").read_bytes().split(b"\0")
    assert b"-no-pie" in key and key.count(b"-fsanitize=address,undefined") == 2
    check(0, False, 0)
    assert snapshot([binary]) == before

    # Each failed phase leaves the previous instrumented driver and cache.
    for text in ("#error broken preprocessing\n", "bad syntax ;\n",
                 "extern int missing(void); int answer(void) {return missing();}\n"):
        extra.write_text(text)
        rejected()
        run(binary, status=42)
    extra.write_text(source)
    baseline = planner.read_text()
    planner.write_text(baseline.replace("i32 sanitize = io_sanitize();", "i32 sanitize = 0;"))
    rejected()
    planner.write_text(baseline)
    check(0, False, 0)
    old = header.stat().st_mtime_ns
    header.write_text("#define VALUE 41\n")
    os.utime(header, ns=(old, old))
    check(1, True, 1)
    run(binary, status=43)
    # A damaged cache entry must trigger recompilation. Public damage can
    # be repaired independently from the matching private driver pair.
    (cache / "interp.task.o").write_bytes(b"corrupt")
    result = json.loads(run(*ARGS).stdout)
    assert result["compiled"] == 1 and result["linked"]
    binary.write_bytes(b"other builder")
    stamp.write_text("changed Make command")
    check(0, False, 1)
    assert not stamp.exists()
    run(binary, status=43)
    (cache / "config").write_bytes(b"other flags")
    result = json.loads(run(*ARGS).stdout)
    assert result["compiled"] == 4 and result["linked"]

    header.write_text("#define VALUE 42\n")
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: json.loads(run(*ARGS).stdout), range(4)))
    assert sorted(x["compiled"] for x in results) == [0, 0, 0, 1], results
    assert sum(x["linked"] for x in results) == sum(x["published"] for x in results) == 1
    run(binary, status=44)
    check(0, False, 0)
    assert not (root / "invoked").exists()

print("Sanitizer rebuild passed instrumentation, profile isolation, cache recovery, rollback and concurrency")
