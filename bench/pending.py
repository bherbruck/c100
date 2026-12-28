"""Latency of edits to a function with two suspended instances (Linux)."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
from time import perf_counter_ns

from edits import ROOT, SEED, distribution, program, round_trip, stop, table, version


def candidate(size):
    # Retain the same seeded call graph and proof obligations as edits.py.
    prefix = program(size - 2)(0)
    source = (ROOT / "examples/async.c100").read_text().split(";", 1)[1]
    before, marker, after = source.partition("return x;")
    if not marker:
        raise ValueError("expected identity to return x")
    return lambda value: prefix + (before + f"return x + {value};" + after).encode()


def require(reply, **expected):
    if any(reply.get(key) != value for key, value in expected.items()):
        raise RuntimeError((expected, reply))


def trial(proc, src, variant, rev, edit):
    require(round_trip(proc, "start answer"), ok=True, pending=True, revision=rev)
    # Parent blocks on its first join. Both children yield and set timers.
    for task in (1, 2, 3, 2, 3):
        require(round_trip(proc, "poll"), ok=True, pending=True, clock=0, task=task)
    rejected = edit == "unknown"
    src.write_bytes(variant(edit))
    start = perf_counter_ns()
    blocked = round_trip(proc, f"reload {rev}")
    busy = perf_counter_ns()
    require(blocked, ok=False, error="busy", generation=rev, revision=rev, task=3)
    completed = round_trip(proc, "drain")
    drained = perf_counter_ns()
    require(completed, ok=True, pending=False, value=42 + 2 * (rev - 1), clock=3)
    reply = round_trip(proc, f"reload {rev}")
    retry = perf_counter_ns()
    times = [busy - start, drained - start, retry - start]
    if rejected:
        require(reply, ok=False, revision=rev, error="rejected")
        if not any(d["code"] == "E0301" for d in reply["diagnostics"]):
            raise RuntimeError(reply)
    else:
        require(reply, ok=True, revision=rev + 1)
        require(round_trip(proc, "start answer"), ok=True, revision=rev + 1)
        value = round_trip(proc, "drain")
        times.append(perf_counter_ns() - start)
        require(value, ok=True, pending=False, value=42 + 2 * rev, clock=3)
    return times, reply


def measure(cc, src, mode, size, args):
    variant = candidate(size)
    src.write_bytes(variant(0))
    cmd = [cc, "live", src] + (["--native"] if mode == "native" else [])
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    rows = []
    try:
        require(json.loads(proc.stdout.readline()), ok=True, revision=1)
        rev = 1
        for rejected in (True, False):
            columns = [[], [], [], []]
            syntax, ir = [], []
            for i in range(-args.warmup, args.samples):
                values, reply = trial(proc, src, variant, rev, "unknown" if rejected else rev)
                rev = reply["revision"]
                if i >= 0:
                    for column, value in zip(columns, values):
                        column.append(value)
                    if not rejected:
                        syntax.append(reply["syntax_reused"])
                        ir.append(reply["reused"])
            rows.append([size, mode, "invalid" if rejected else "valid",
                         *(distribution(column) for column in columns)])
        status = Path(f"/proc/{proc.pid}/status").read_text()
        peak = next(line.split()[1] for line in status.splitlines() if line.startswith("VmHWM:"))
    finally:
        stop(proc)
    return rows, [size, mode, peak, min(syntax), min(ir)]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--compiler", type=Path, default=ROOT / "build/c100")
    p.add_argument("--warmup", type=int, default=20)
    p.add_argument("--samples", type=int, default=200)
    p.add_argument("--sizes", type=int, nargs="+", default=[100, 1000])
    args = p.parse_args()
    if min(args.sizes) < 12 or args.warmup < 0 or args.samples < 1:
        p.error("use at least 12 functions, nonnegative warmup and positive samples")
    rows, memory = [], []
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as tmp:
        cc = Path(tmp) / "c100"
        shutil.copy2(args.compiler, cc)
        for obj in ("shared.o", "task.o"):
            shutil.copy2(args.compiler.parent / obj, tmp)
        for size in args.sizes:
            for mode in ("interpreter", "native"):
                times, peak = measure(cc, Path(tmp) / "bench.c100", mode, size, args)
                rows.extend(times)
                memory.append(peak)
    clang = os.environ.get("C100_CLANG") or "clang"
    host = os.environ.get("CC") or "cc"
    flags = os.environ.get("CFLAGS") or "-O2 -g"
    cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    print("# Edit latency with suspended children\n")
    print(f"{cpu}, {platform.system()} {platform.machine()}, {version(clang, '-dumpmachine')}.")
    print(f"Host compiler {version(host, '--version')} with `{flags}`.")
    print(f"Native backend {version(clang, '--version')} with `-O0`.")
    print(f"Python {platform.python_version()}, seed {SEED}, {args.warmup} warm-ups and "
          f"{args.samples} samples per row.\n")
    print("Each cell shows median / nearest-rank p95 in milliseconds from the first reload "
          "request after writing the edit. Times are cumulative.\n")
    table(["Functions", "Engine", "Edit", "Busy reply", "Old root drained",
           "Diagnostics or publication", "New root returned"], rows)
    print("\nTwo children in [the example](../examples/async.c100) suspend in the same function "
          "on virtual timers at ticks 1 and 3. Their parent waits for the first child. The "
          "benchmark adds the seeded call graph and proof obligations from [edits.py](edits.py). "
          "It changes the suspended function’s return expression to use an undefined name or "
          "a new increment. Each trial checks the busy reply, drains the prior generation to "
          "tick 3, verifies its original result and retries the reload. The timers add no real sleep.\n")
    print("Invalid edits must return E0301 and preserve the revision. Valid edits must advance "
          "the revision and return the updated sum on a new run. Native publication includes "
          "Clang compilation, linking and loading the new image. Peak RSS covers the live process. "
          "Reuse counts are minimums for valid edits.\n")
    table(["Functions", "Engine", "Peak KiB", "Syntax reused", "IR reused"], memory)
    print("\nReproduce on Linux from the project root.\n")
    print(f"    make -B CFLAGS='{flags}' all")
    print(f"    CFLAGS='{flags}' python3 bench/pending.py --warmup {args.warmup} "
          f"--samples {args.samples} --sizes {' '.join(map(str, args.sizes))}")


if __name__ == "__main__":
    main()
