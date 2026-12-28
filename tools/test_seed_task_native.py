"""Exercise the stand-alone LLVM task executor against the stage-zero scheduler."""
from pathlib import Path
import re
import shutil
import tempfile

import test_tcp
import test_task_fifo
import test_seed_async as tasks
import test_seed_async_callbacks as callbacks
import test_seed_async_expressions as expressions
from test_seed_native import BUILD, SEEDS, ZERO, run, tool_env


def fixtures(src):
    for name, entry, data, answer in (
        ("async", "answer", b"", 42), ("retry", "example", b"", 0),
        ("channels", "example", b"", 0), ("cancel", "race", b"*", 42),
        ("cancel", "race", b"", -1), ("stream", "packet", b"\x04C100", 4),
        ("packets", "example", b"\x03abc\x01\x00", 4),
    ):
        yield tasks.EXAMPLES / (name + ".c100"), entry, data, answer

    # Check 512 combinations of timer order, cancellation and join order
    # against the independent FIFO model, including a partial script.
    for n in (0, 277, 1024):
        data = bytes((113*i+5) % 256 for i in range(n))
        left, right, _ = test_task_fifo.model(data)
        src.write_text(test_task_fifo.body.replace("LEFT", str(left)).replace("RIGHT", str(right)))
        yield src, "probe", data, 42
    (src.parent / "workers.c100").write_text(callbacks.WORKERS)
    for source in (
        tasks.SNAPSHOT, tasks.FLOW, tasks.CHAIN, tasks.SHADOW, tasks.PROPAGATION,
        tasks.TIMER, callbacks.FORWARD, callbacks.TABLE, callbacks.GUARDS, callbacks.PURE,
        expressions.HANDLES, expressions.TYPED, expressions.FLOW, expressions.RELEASED,
    ):
        src.write_text(source)
        yield src, "answer", b"", 42
    for source, data in (
        (tasks.MESSAGE, b"\x02\x00\xff"), (callbacks.IO, b"*"), (expressions.INPUT, b"\x04\x02"),
    ):
        src.write_text(source)
        yield src, "answer", data, 42
    # The first table needs no separate spill. The constructed
    # record must contain both tables despite the intervening suspension.
    src.write_text("""module tables;
struct Wide { u8[3] first; i32 n; u64[2] last; };
async i32 slow(){await yield_now();return 39;}
async i32 answer(){
    auto item=Wide{first:[0,1,3],n:await slow(),last:[0,18446744073709551615]};
    #check(item.last[1]==18446744073709551615);
    return item.n+cast<i32>(item.first[2]);
}
""")
    yield src, "answer", b"", 42
    # A suspended task is outside the active synchronous call chain.
    for depth, expected in ((511, 42), (512, "T0011")):
        src.write_text("module depth;i32 recurse(i32 n){if(n==0){return 42;}return recurse(n-1);}"
                       f"async i32 answer(){{await yield_now();return recurse({depth});}}")
        yield src, "answer", b"", expected
    for source, expected in tasks.PROOF_CASES:
        src.write_text(source)
        yield src, "answer", b"", expected
    for trap, declarations, body in tasks.TRAPS:
        src.write_text("module traps;\n"+declarations+"\nasync i32 answer(){"+body+"}")
        yield src, "answer", b"", trap


def differential(folder, env):
    exe = folder / "binary"
    for src, entry, data, expected in fixtures(folder / "task.c100"):
        args = ["--async", entry, "--input-hex", data.hex()]
        status = 101 if isinstance(expected, str) else expected & 255
        oracle = run(ZERO, "run", src, *args, status=status)
        if isinstance(expected, str):
            assert oracle[1].startswith(expected.encode()), oracle
        units = {run(cc, "emit-llvm", src, *args, env=env)[0] for cc in SEEDS}
        assert len(units) == 1 and b"@task_switch" in units.pop()
        for level in ("0", "2"):
            run(SEEDS[-1], "build", src, "--native", *args, "--opt", level, "-o", exe, env=env)
            assert run(exe, status=status, env=env) == oracle, (src, level, oracle)


def descriptors(folder, env):
    def native(src, args, exe):
        for level in ("0", "2"):
            run(SEEDS[-1], "build", src, "--native", *args, "--opt", level, "-o", exe, env=env)
            yield SEEDS[-1], level

    exe = folder / "input"
    tasks.hosted(folder, exe, builds=native)
    src = folder / "reader.c100"
    src.write_text(test_tcp.SOURCE)
    for _ in native(src, ["--async", "test", "--input-tcp"], exe):
        test_tcp.exercise([exe], src)


def mapping_faults(folder, env):
    # Distinct root and child spans. On an error the process exits at the
    # original guard. A failed child must never release the parent's stack.
    src, exe, log = folder / "frames.c100", folder / "frames", folder / "syscalls"
    src.write_text("module frames;\nasync i32 child(){await yield_now();return 42;}\n"
                   "async i32 answer(){return await child();}\n")
    observer = shutil.which("strace")
    assert observer
    root, child, release = b"T0007 at [63,104)\n", b"T0007 at [15,62)\n", b"T0007 at [0,0)\n"
    for level in ("0", "2"):
        run(SEEDS[-1], "build", src, "--native", "--async", "answer", "--print-result",
            "--opt", level, "-o", exe, env=env)
        for faults, trap, order in (
            ([], b"", "MPMPRR"),
            (["mmap:1"], root, "M"),
            (["mprotect:1"], root, "MPR"),
            (["mprotect:1", "munmap:1"], root, "MPR"),
            (["mmap:2"], child, "MPM"),
            (["mprotect:2"], child, "MPMPR"),
            (["mprotect:2", "munmap:1"], child, "MPMPR"),
            (["munmap:1"], release, "MPMPR"),
            (["munmap:2"], release, "MPMPRR"),
        ):
            args = [observer, "-qq", "-o", log, "-e", "trace=mmap,mprotect,munmap"]
            for fault in faults:
                call, when = fault.split(":")
                args.extend(["-e", f"inject={call}:error=ENOMEM:when={when}"])
            result = run(*args, exe, status=101 if faults else 0, env=env)
            assert result == (b"" if faults else b"42\n", trap), (faults, result)
            trace = log.read_text()
            assert trace.count("(INJECTED)") == len(faults), trace
            lines = trace.splitlines()
            assert len(lines) == len(order), trace
            mappings = []
            for op, line in zip(order, lines):
                if op == "M":
                    assert line.startswith("mmap(NULL, 8527872, PROT_READ|PROT_WRITE, "), line
                    if "(INJECTED)" not in line:
                        addr = line.split(" = ")[-1]
                        assert re.fullmatch("0x[0-9a-f]+", addr) and addr not in mappings
                        mappings.append(addr)
                elif op == "P":
                    assert line.startswith(f"mprotect({mappings[-1]}, 4096, PROT_NONE)"), line
                else:
                    assert line.startswith(f"munmap({mappings.pop()}, 8527872)"), line


def rejection(folder, env):
    src, out = folder / "bad.c100", folder / "preserved"
    out.write_bytes(b"previous")
    blocked = dict(env, C100_LLC="/missing/llc", C100_LD="/missing/ld")
    for code, source in [
        ("E0500", "module bad;" + tasks.UNJOINED),
        ("E0400", "module bad;async bool test(){return true;}"),
        ("E0600", "module bad;#noalloc async i32 test(){return await test();}"),
        ("E0200", "module bad;async i32 test(){" +
         "".join(f"auto a{i}=test();" for i in range(31)) + "return 0;}"),
        *(("E0500", expressions.PREFIX+"async i32 test(){"+body+"}")
          for body in expressions.LIFETIMES),
    ]:
        src.write_text(source)
        for args in (("build", src, "--native", "-o", out), ("emit-llvm", src)):
            raw, errors = run(SEEDS[-1], *args, "--async", "test", env=blocked, status=1)
            assert not raw and code.encode() in errors, (source, errors)
            assert out.read_bytes() == b"previous"
    src.write_text(tasks.CONTEXT)
    for args in (("--input-hex", "xy"), ("--input-hex", "00"*32769),
                 ("--input-file", "--stdin"), ("--input-tcp", "--print-result")):
        run(SEEDS[-1], "build", src, "--native", "--async", "answer", *args,
            "-o", out, env=blocked, status=2)
        assert out.read_bytes() == b"previous"
    for entry, expected in (([], 42), (["--async", "answer"], 21)):
        run(SEEDS[-1], "build", src, "--native", *entry, "-o", out, env=env)
        run(out, status=expected, env=env)


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="direct tasks ") as tmp:
        mapping_faults(Path(tmp), tool_env())
        rejection(Path(tmp), tool_env())
        descriptors(Path(tmp), tool_env())
        differential(Path(tmp), tool_env())
    print("Direct LLVM task values, scheduling, cancellation and traps passed")


if __name__ == "__main__":
    main()
