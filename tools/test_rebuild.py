"""Rebuild in a disposable source checkout with only cc, as and ld on PATH."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = ("runtime.o", "host.o", "shared.o", "task.o", "c100")


def snapshot(build):
    return {name: ((build / name).stat().st_ino, (build / name).stat().st_mtime_ns,
                   (build / name).read_bytes()) for name in OUTPUTS}


def run(*cmd, status=0, cwd=None, **params):
    proc = subprocess.run(cmd, cwd=cwd or root, env=dict(env, **params),
                          capture_output=True, text=True, timeout=180)
    assert proc.returncode == status, (cmd, proc.returncode, proc.stdout[:500], proc.stderr[:1500])
    return proc


def rebuild(**kwargs):
    result = run("build/c100", "rebuild", **kwargs)
    data = json.loads(result.stdout)
    assert data["schema"] == 1
    return data


def check(compiled, linked, published=None, **kwargs):
    result = rebuild(**kwargs)
    count = sum(1 for f in bootstrap.glob("*.c") if f.name != "host.c") + 6
    assert result["compiled"] == compiled and result["reused"] == count - compiled, result
    assert result["linked"] is linked, result
    if published is not None:
        assert result["published"] == published, result
    assert not list(build.glob(".rebuild-*"))


def rejected(**params):
    before = snapshot(build)
    result = run("build/c100", "rebuild", status=2, **params)
    assert not result.stdout and "rebuild" in result.stderr, result
    assert snapshot(build) == before
    assert not list(build.glob(".rebuild-*")), list(build.iterdir())


with tempfile.TemporaryDirectory(prefix="c100 rebuild ") as tmp:
    root = Path(tmp) / "clean checkout $1"
    root.mkdir()
    for folder in ("bootstrap", "runtime", "tools"):
        shutil.copytree(ROOT / folder, root / folder)
    bootstrap = root / "bootstrap"
    build = root / "build"
    cache = build / ".rebuild"
    tools = Path(tmp) / "host tools"
    tools.mkdir()
    for name in ("sh", "cc", "as", "ld", "mkdir", "mv", "rm", "rmdir"):
        (tools / name).symlink_to(shutil.which(name))
    env = dict(os.environ, PATH=str(tools), LC_ALL="C", CC="cc")
    (bootstrap / "host.c").write_text("#error excluded bridge\n")
    # Test observable code changes, including a path with spaces and shell syntax.
    probe = bootstrap / "name with spaces $(never).c"
    header = bootstrap / "value.h"
    probe.write_text('#include "value.h"\nint probe(void) { return VALUE; }\n')
    header.write_text("#define VALUE 41\n")
    main = bootstrap / "main.c"
    text = main.read_text()
    start = "int main(int argc, char **argv) {"
    assert text.count(start) == 1
    main.write_text(text.replace(start, start + '\n    extern int probe(void);\n'
                                 '    if (argc==2 && !strcmp(argv[1],"--probe")) return probe();'))
    run("sh", "bootstrap/stage0.sh")
    run("build/c100", "--probe", status=41)
    for name in ("sh", "mkdir", "mv", "rm", "rmdir"):
        (tools / name).unlink()
    compiler = tools / "C compiler"
    compiler.symlink_to(tools / "cc")
    env["CC"] = str(compiler)
    run("build/c100", "rebuild", "extra", status=2)
    run(build / "c100", "rebuild", cwd=Path(tmp), status=2)
    run("build/c100", "check", "tools/rebuild.c100")
    assert run("build/c100", "fmt", "tools/rebuild.c100").stdout == (root / "tools/rebuild.c100").read_text()

    # A short read can deliver valid bytes and set ferror at the same time.
    # The next read on that stream must never be attempted.
    partial = root / "partial.c"
    partial.write_text(r"""
#define _GNU_SOURCE
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <assert.h>
static int calls;
static ssize_t short_read(void *cookie, char *out, size_t n) {
    (void)cookie;
    ++calls;
    if (calls == 1) {
        assert(n >= 7);
        memcpy(out, "partial", 7);
        return 7;
    }
    if (calls == 2) { errno = EIO; return -1; }
    return 0;
}
static FILE *opened(const char *name, const char *mode) {
    if (!strcmp(name, "partial"))
        return fopencookie(NULL, "r", (cookie_io_functions_t){.read=short_read});
    return fopen(name, mode);
}
#define fopen opened
#include "bootstrap/rebuild.c"
int main(void) {
    assert(!copy_output("partial", "failed-output", false));
    assert(calls == 2);
}
""")
    run("cc", "-std=c99", "-O2", "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
        partial, "-o", root / "short-read")
    run(root / "short-read")
    assert not (root / "failed-output").read_bytes()

    # No unclaimed cache directory can be exchanged and discarded.
    cache.mkdir()
    marker = cache / "keep"
    marker.write_text("user data")
    rejected()
    assert marker.read_text() == "user data"
    cache.rename(build / "private user files")

    # No cache metadata may survive a failed first link.
    broken = bootstrap / "missing.c"
    broken.write_text("extern int missing(void); int failed(void) { return missing(); }\n")
    rejected()
    assert not cache.exists()
    broken.unlink()
    total = len(list(bootstrap.glob("*.c"))) - 1 + 6
    check(total, True)
    pristine = snapshot(build)
    check(0, False, 0)
    assert snapshot(build) == pristine
    rejected(CC="cc -O0")
    rejected(CC="/bin/true")

    # Include bytes, rather than timestamps, determine the affected unit.
    timestamp = header.stat().st_mtime_ns
    header.write_text("#define VALUE 42\n")
    os.utime(header, ns=(timestamp, timestamp))
    check(1, True, 1)
    run("build/c100", "--probe", status=42)
    probe.touch()
    check(0, False, 0)

    # An object deleted from the private cache must be regenerated.
    (cache / ("bootstrap." + probe.name + ".o")).unlink()
    check(1, True)
    (cache / "c100").unlink()
    check(0, True)
    # Truncation and same-length corruption are independent of timestamps.
    unit = cache / ("bootstrap." + probe.name + ".o")
    unit.write_bytes(unit.read_bytes()[:80])
    check(1, True)
    driver = cache / "c100"
    data = bytearray(driver.read_bytes())
    data[len(data) // 2] ^= 1
    driver.write_bytes(data)
    check(0, True)
    run("build/c100", "--probe", status=42)
    # Source removal requires a link even when every remaining unit hits.
    extra = bootstrap / "aaa.c"
    extra.write_text("int extra_unit = 7;\n")
    check(1, True)
    extra.unlink()
    check(0, True)
    # A changed order in the stored manifest must invalidate a link, too.
    inputs = cache / "inputs"
    inputs.write_bytes(inputs.read_bytes()[::-1])
    check(0, True)

    extra.write_text("#error fail_preprocess\n")
    rejected()
    extra.write_text("int malformed( ;\n")
    rejected()
    extra.write_text("extern int missing(void); int failed(void) { return missing(); }\n")
    header.write_text("#define VALUE 43\n")
    rejected()
    run("build/c100", "--probe", status=42)
    extra.unlink()
    check(1, True)
    run("build/c100", "--probe", status=43)

    # Only one concurrent invocation compiles and installs the new driver.
    header.write_text("#define VALUE 44\n")
    with ThreadPoolExecutor(max_workers=4) as workers:
        runs = [future.result() for future in [workers.submit(rebuild) for _ in range(4)]]
    assert sorted(r["compiled"] for r in runs) == [0, 0, 0, 1], runs
    assert sum(r["linked"] for r in runs) == sum(r["published"] for r in runs) == 1, runs
    run("build/c100", "--probe", status=44)

    # These changes affect exclusively one trap variant at a time.
    trap = root / "runtime/trap.c"
    for flag, name in (("C100_HOST", "host.o"), ("C100_SHARED", "shared.o"),
                       ("C100_INTERPRETER", "c100")):
        before = snapshot(build)
        with trap.open("a") as source:
            source.write(f"\n#ifdef {flag}\nint marker_{flag} = 1;\n#endif\n")
        check(1, name == "c100", 1)
        after = snapshot(build)
        assert [f for f in OUTPUTS if before[f] != after[f]] == [name]
    with (root / "runtime/task.c").open("a") as source:
        source.write("\nint task_marker = 1;\n")
    check(2, True, 2)

    # A different builder can truncate the public runtime or replace the
    # executable. A hit must restore the cached artifacts without relinking.
    before = snapshot(build)
    (build / ".compile").write_text("other builder")
    (build / "host.o").write_bytes(b"other builder")
    (build / "task.o").unlink()
    foreign = build / "other"
    foreign.write_bytes(pristine["c100"][2])
    foreign.chmod(0o755)
    foreign.replace(build / "c100")
    run("build/c100", "--probe", status=41)
    check(0, False, 3)
    assert not (build / ".compile").exists()
    assert all(before[name][2] == (build / name).read_bytes() for name in OUTPUTS)
    run("build/c100", "--probe", status=44)
    (build / "host.o").unlink()
    (build / "host.o").symlink_to("runtime.o")
    rejected()
    (build / "host.o").unlink()
    check(0, False, 1)

    # A changed identity at the same path must invalidate all cached objects.
    compiler.unlink()
    wrapper = root / "wrapper.c"
    wrapper.write_text("""
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
int main(int argc, char **argv) {
    if (getenv("C100_TEST_WAIT")) {
        fclose(fopen("waiting", "w"));
        for (;;) pause();
    }
    argv[0] = "cc";
    execvp(argv[0], argv);
    return 2;
}
""")
    run("cc", wrapper, "-o", compiler)
    check(total, True)
    check(0, False, 0)
    run("build/c100", "--probe", status=44)

    before = snapshot(build)
    with subprocess.Popen(["build/c100", "rebuild"], cwd=root, stderr=subprocess.PIPE,
                          env=dict(env, C100_TEST_WAIT="1")) as process:
        for _ in range(500):
            if (root / "waiting").exists():
                break
            time.sleep(0.01)
        process.terminate()
        assert process.wait(timeout=10) == 2 and (root / "waiting").exists()
    assert snapshot(build) == before and not list(build.glob(".rebuild-*"))
print("C100 clean and incremental rebuild, recovery, compiler and variant selection, concurrency passed")
