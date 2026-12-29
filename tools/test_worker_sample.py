"""Check opt-in Linux CPU observation, including incomplete and failed reads."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import tempfile

from test_seed_native import BUILD, ROOT, tool_env
from test_seed_stream import command


BENCH = ROOT / "bench"
SAMPLE = (BENCH / "worker_sample.c100").read_bytes()
ADAPTER = (BENCH / "worker_sample.ll").read_bytes()


def fixture():
    # Give the real file loops local ordinary files, an eight-CPU mask and
    # synthetic filesystem types. Keep the actual syscalls and errno paths.
    code = ADAPTER.replace(b'[18 x i8] c"/proc/self/cgroup', b'[6 x i8] c"group')
    code = code.replace(b'[23 x i8] c"/sys/fs/cgroup/cpu.max', b'[6 x i8] c"quota')
    code = code.replace(b"@owned = internal", b"@fixture = internal global i64 0\n@owned = internal")
    code = code.replace(b"remember:\n", b"""remember:
  %magic = select i1 %group, i64 40864, i64 1667723888
  store i64 %magic, ptr @fixture
""")
    code = code.replace(b"%type = load i64, ptr %info", b"%type = load i64, ptr @fixture")
    code = code.replace(b"  ret i64 %n\n}", b"  store i64 255, ptr %mask, align 1\n  ret i64 8\n}", 1)
    # Exercise short reads in both files, even for exact-limit contents.
    code = code.replace(b"ptr %dest, i64 %bytes)\n  ret i64 %n", b"ptr %dest, i64 1)\n  ret i64 %n")
    assert b"ptr %dest, i64 1)" in code and b"store i64 255, ptr %mask, align 1" in code
    return code


def exercise_sample(folder, stream, tools):
    stream = stream.resolve()

    def build(source, adapter, level):
        entry = folder / "sample.c100"
        entry.write_bytes(source)
        ir = command(["/bin/sh", "-c", 'exec "$1" --c-imports-project < "$4" 3< "$2" 4< "$3"',
                      "sample", stream, folder, ROOT, entry])
        parts = []
        for name, module in (("probe", ir), ("linux", adapter)):
            obj = folder / (name + ".o")
            if level and tools.get("C100_OPT"):
                module = command([tools["C100_OPT"], "-passes=default<O2>", "-S", "-"], module)
            command([tools["C100_LLC"], "-filetype=obj", f"-O={level}", "-o", obj, "-"], module)
            parts.append(obj)
        command([tools["C100_LD"], "-static", "-e", "_start", "--build-id=none",
                 "--fatal-warnings", "-o", folder / "probe", *parts])

    def observe(*faults, status=0):
        log = folder / "probe.trace"
        args = ["strace", "-qq", "-o", log, "-e",
                "trace=sched_getaffinity,open,openat,read,fstatfs,close,write,clone,fork"]
        for fault in faults:
            args += ["-e", "inject=" + fault]
        p = subprocess.run([*args, "./probe"], cwd=folder, capture_output=True, timeout=15)
        trace = log.read_text()
        assert p.returncode == status and not p.stderr, (p, trace)
        assert not re.search(r"^(openat|clone|fork)\(", trace, re.M), trace
        assert ("(INJECTED)" in trace) == bool(faults), trace
        if status:
            assert not p.stdout
            return (), trace
        assert re.fullmatch(rb"\d+ \d+ \d+ [01] \d+\n", p.stdout), p
        return tuple(map(int, p.stdout.split())), trace

    group = folder / "group"
    quota = folder / "quota"
    root = b"0::/\n"
    missing = (8, 0, 0, 0, 1)
    absent = (0, 0, 0, 0, 1)
    for level in (0, 2):
        build(SAMPLE, ADAPTER, level)
        result, trace = observe()
        assert trace.startswith("sched_getaffinity(0, 128, "), trace
        count = len(os.sched_getaffinity(0))
        if " = -1 " in trace.splitlines()[0]:
            assert result == absent
        else:
            assert result[0] == count, (result, trace)
        paths = re.findall(r'^open\("([^"]+)"', trace, re.M)
        membership, limit = "/proc/self/cgroup", "/sys/fs/cgroup/cpu.max"
        assert paths in ([], [membership], [membership, limit, membership]), paths
        if result[2]:
            assert paths == [membership, limit, membership]
            assert result[4] == min(16, count, 16 if result[3] else max(1, result[1] // result[2]))
        else:
            assert result[4] == 1
        for failure in ("error=EINVAL", "retval=129", "retval=7"):
            result, trace = observe("sched_getaffinity:" + failure)
            assert result == absent and "open(" not in trace, trace
        observe("write:error=EIO", status=2)

        serial = SAMPLE.replace(b"observe(16, 1, false)", b"observe(16, 1, true)")
        build(serial, ADAPTER, level)
        result, trace = observe()
        assert result == absent and "sched_getaffinity(" not in trace and "open(" not in trace
        invalid = serial.replace(b"workers.plan(65536, 16", b"workers.plan(0, 17")
        build(invalid, ADAPTER, level)
        result, trace = observe()
        assert result == (0, 0, 0, 0, 17) and "sched_getaffinity(" not in trace and "open(" not in trace

        build(SAMPLE, fixture(), level)
        group.write_bytes(root)
        top = (1 << 64) - 1
        for raw, expected in (
            (b"max 100000\n", (8, 0, 100000, 1, 8)),
            (b"399999 100000", (8, 399999, 100000, 0, 3)),
            (b"1 2\n", (8, 1, 2, 0, 1)),
            (f"{top} {top}\n".encode(), (8, top, top, 0, 1)),
            (f"{top} {top}\nx".encode(), missing),
            (b"18446744073709551616 1", missing),
            (b"max 0", missing), (b"max 01", missing), (b"1 2\n3 4", missing),
        ):
            quota.write_bytes(raw)
            result, trace = observe()
            assert result == expected and trace.count("close(") == 3, (raw, result, trace)
        for raw in (b"", b"0::/", b"0::/child\n", root+b"x", b"1::/\n"):
            group.write_bytes(raw)
            result, trace = observe()
            assert result == missing and 'open("quota"' not in trace, trace

        group.write_bytes(root)
        quota.write_bytes(b"4 1\n")
        for fault, closes in (
            ("open:error=EINTR:when=1+", 0), ("open:error=EACCES:when=1", 0),
            ("read:error=EINTR:when=1+", 1), ("read:retval=7:when=1", 1),
            ("fstatfs:error=EIO:when=1", 1), ("close:error=EINTR:when=1", 1),
            ("open:error=EACCES:when=2", 2), ("read:error=EIO:when=8", 3),
            ("close:error=EIO:when=2", 3), ("open:error=EIO:when=3", 2),
            ("close:error=EIO:when=3", 3),
        ):
            result, trace = observe(fault)
            assert result == missing and trace.count("close(") == closes, (fault, result, trace)
            assert trace.count("(INJECTED)") == (9 if fault.endswith("+") else 1)
        result, trace = observe("open:error=EINTR:when=1", "read:error=EINTR:when=2")
        assert result == (8, 4, 1, 0, 4) and trace.count("close(") == 3, trace
        quota.unlink()
        quota.symlink_to("group")
        result, trace = observe()
        assert result == missing and "ELOOP" in trace and trace.count("close(") == 2, trace
        quota.unlink()
        # Real fstatfs on the local fixture must reject it before reading.
        wrong = fixture().replace(b"%type = load i64, ptr @fixture", b"%type = load i64, ptr %info")
        build(SAMPLE, wrong, level)
        result, trace = observe()
        assert result == missing and "read(" not in trace and trace.count("close(") == 1, trace


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream", type=Path, required=True)
    args = parser.parse_args()
    BUILD.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        exercise_sample(Path(tmp), args.stream, tool_env())
    print("Freestanding worker observation checks passed")
