"""Clean C100-managed bootstrap and failure paths without Make or Python on PATH."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def invoke(root, env, expected=0, flags=()):
    result = subprocess.run(["build/c100", "bootstrap", *flags], cwd=root, env=env,
                            timeout=300, capture_output=True)
    assert result.returncode == expected, (result.returncode, result.stdout, result.stderr)
    assert not list((root / "build").glob(".bootstrap-*"))
    return result


def verify_failures(root, env, outputs, saved):
    """Exercise the real coordinator against cheap, deterministic test doubles."""
    subprocess.run(["build/c100", "build", "compiler/build.c100", "--opt", "2",
                    "--host", "compiler/build_host.c", "-o", "build/coordinator"],
                   cwd=root, env=env, timeout=30, check=True)
    # The fake compiler emits identical stages and can independently perturb
    # any output, including a byte beyond the first comparison buffer.
    (root / "simulate.c").write_text(r'''
#define _XOPEN_SOURCE 700
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
int main(int argc, char **argv) {
    const char *fault=getenv("FAULT");
    int stage=argv[0][strlen(argv[0])-1]-'0';
    if (argc<2 || !fault) return 3;
    if (!strcmp(argv[1],"build"))
        return argc<5 || link(argv[0],argv[4])!=0;
    if (!strcmp(argv[1],"tokens")) {
        if (argc!=3) return 3;
        for (int n=0;n<16384;n++) putchar('a');
        if (strstr(argv[2],"seed")) {
            if (!strcmp(fault,"seed") && stage==1) putchar('x');
        } else if (!strcmp(fault,"coordinator") && stage==3) return 0;
        return puts("ok")<0;
    }
    if (!strcmp(argv[1],"emit-c")) {
        if (!strcmp(fault,"normal")) return 3;
        if (stage==1 && !strcmp(fault,"signal")) raise(SIGKILL);
        if (stage==1 && !strcmp(fault,"timeout")) sleep(6);
        if (stage==2 && !strcmp(fault,"empty")) return 0;
        if (stage==3 && !strcmp(fault,"large")) return ftruncate(1,64*1024*1024)!=0;
        puts(stage==2 && !strcmp(fault,"c") ? "codE":"code");
        return stage==1 && !strcmp(fault,"exit");
    }
    char buf[16];
    if (strcmp(argv[1],"-std=c99") || !fgets(buf,sizeof buf,stdin) ||
        strcmp(buf,"code\n") || getchar()!=EOF) return 3;
    int optimized=0;
    for (int i=1; i<argc; ++i) {
        if (!strcmp(argv[i],"-disable-llvm-passes")) return 3;
        optimized |= !strcmp(argv[i],"-O2");
    }
    if (!optimized) return 3;
    if (!strcmp(fault,"optimized")) return puts("ir")<0;
    FILE *calls=fopen("calls","ab");
    if (!calls || fputc('i',calls)==EOF || fclose(calls)) return 3;
    if (!access("second",F_OK)) {
        if (!strcmp(fault,"rollback") && unlink("build/mock/stage2")) return 3;
        if (!strcmp(fault,"changed") &&
            (unlink("build/mock/stage3") || symlink("stage1","build/mock/stage3"))) return 3;
        if (!strcmp(fault,"ir")) return puts("ir?")<0;
    } else {
        FILE *f=fopen(access("first",F_OK) ? "first" : "second","w");
        if (!f || fclose(f)) return 3;
    }
    return puts("ir")<0;
}
''')
    subprocess.run([env["C100_CLANG"], "-std=c99", "simulate.c", "-o", "build/mock0"],
                   cwd=root, env=env, check=True, timeout=30)
    # Exercise timeout reporting with a short-lived test coordinator.
    # Production continues to use the fixed 90-second verification deadline.
    adapter = root / "compiler/build_host.c"
    host = adapter.read_text()
    assert host.count("DEADLINE = 90") == 1
    try:
        adapter.write_text(host.replace("DEADLINE = 90", "DEADLINE = 2"))
        subprocess.run(["build/c100", "build", "compiler/build.c100", "--opt", "2",
                        "--host", "compiler/build_host.c", "-o", "build/short"],
                       cwd=root, env=env, timeout=30, check=True)
    finally:
        adapter.write_text(host)
    work = root / "build" / "mock"
    old = [p.stat().st_ino for p in outputs]
    for fault, message in [
        ("seed", "seed tokens mismatch at stage 1"),
        ("coordinator", "coordinator tokens mismatch at stage 3"),
        ("empty", "generated C failed at stage 2 (output 0 bytes, exclusive limit 67108864)"),
        ("large", "generated C failed at stage 3 (output 67108864 bytes, exclusive limit 67108864)"),
        ("exit", "generated C failed at stage 1 (exit status 1)"),
        ("signal", "generated C failed at stage 1 (signal 9)"),
        ("timeout", "generated C failed at stage 1 (timed out at 2 seconds)"),
        ("launch", "LLVM IR failed at stage 1 (launch failed, errno 2)"),
        ("c", "generated C mismatch at stage 2"),
        ("ir", "LLVM IR mismatch at stage 3"),
        ("symlink", "unsafe or unavailable build/stage3"),
        ("rollback", "publish stage 2"),
        ("changed", "publish stage 3"),
    ]:
        work.mkdir()
        for marker in ("first", "second", "calls"):
            (root / marker).unlink(missing_ok=True)
        if fault == "symlink":
            outputs[2].rename(root / "old")
            outputs[2].symlink_to(root / "old")
        flags = [] if fault in {"seed", "coordinator"} else ["--verify"]
        coordinator = "build/short" if fault == "timeout" else "build/coordinator"
        backend = "build/absent" if fault == "launch" else "build/mock0"
        result = subprocess.run([coordinator, "build/mock0", "build/mock", *flags],
                                cwd=root, env=dict(env, C100_CLANG=backend, FAULT=fault),
                                capture_output=True, timeout=10)
        assert result.returncode == 2 and message.encode() in result.stderr, (fault, result)
        if fault == "symlink":
            assert outputs[2].is_symlink()
            (root / "old").replace(outputs[2])
        if fault in {"symlink", "rollback", "changed", "ir"}:
            assert (root / "calls").read_bytes() == b"iii"
        assert saved == [p.read_bytes() for p in outputs]
        assert old == [p.stat().st_ino for p in outputs]
        assert not list(work.glob("*.previous"))
        shutil.rmtree(work)

    # The fake stages are hard links to each participant's own compiler.
    # A mixed final batch would have more than one backing inode.
    def publish(mode):
        target = f"build/{mode}"
        driver = target + "0"
        (root / target).mkdir()
        shutil.copy2(root / "build/mock0", root / driver)
        flags = ["--verify"] if mode == "optimized" else []
        subprocess.run(["build/coordinator", driver, target, *flags], cwd=root,
                       env=dict(env, C100_CLANG="build/mock0", FAULT=mode),
                       capture_output=True, timeout=10, check=True)
        assert not list((root / target).iterdir())
        return (root / driver).stat().st_ino

    with ThreadPoolExecutor(2) as pool:
        candidates = set(pool.map(publish, ("normal", "optimized")))
    installed = {p.stat().st_ino for p in outputs}
    assert len(installed) == 1 and installed <= candidates


with tempfile.TemporaryDirectory(prefix="stage test ") as temp:
    root = Path(temp)
    for folder in ("bootstrap", "runtime", "compiler"):
        shutil.copytree(ROOT / folder, root / folder)
    (root / "build").mkdir()
    for name in ("c100", "host.o"):
        shutil.copy2(ROOT / "build" / name, root / "build")
    commands = root / "commands"
    commands.mkdir()
    for name in ("as", "ld"):
        (commands / name).symlink_to(shutil.which(name))
    clang = shutil.which(os.environ.get("C100_CLANG") or "clang")
    assert clang
    env = dict(os.environ, PATH=str(commands), C100_CLANG=str(Path(clang).resolve()))
    invoke(root, env, 2, ("--verify", "--verify"))
    good = invoke(root, env, flags=("--verify",))
    for message in (b"seed tokens match", b"coordinator tokens match", b"generated C and LLVM IR match (optimized -O2)"):
        assert message in good.stdout, good
    outputs = [root / "build" / f"stage{i}" for i in range(1, 4)]
    saved = [p.read_bytes() for p in outputs]
    assert saved[1] == saved[2] and saved[1]
    # Simulate a backend which succeeds but changes just one stage.
    wrapper = commands / "compiler with spaces"
    wrapper.write_text('''#!/bin/sh
"$REAL_CLANG" "$@" || exit 2
for arg in "$@"; do
    case "$arg" in
        */.c100-seed-*/program)
            if [ ! -f marker ]; then
                : > marker
                printf x >> "$arg"
            fi ;;
    esac
done
''')
    wrapper.chmod(0o755)
    mismatch = invoke(root, dict(env, C100_CLANG=str(wrapper), REAL_CLANG=env["C100_CLANG"]), 2)
    assert b"fixed point failed" in mismatch.stderr, mismatch
    assert saved == [p.read_bytes() for p in outputs]
    (root / "compiler/seed.c100").write_text("module seed; i32 main(){return missing;}")
    invoke(root, env, 1)
    assert saved == [p.read_bytes() for p in outputs]
    invoke(root, dict(env, C100_CLANG="/missing/c100-clang"), 2)
    assert saved == [p.read_bytes() for p in outputs]
    verify_failures(root, env, outputs, saved)
print("C100 bootstrap passed fixed-point, failure, rollback and concurrency checks")
