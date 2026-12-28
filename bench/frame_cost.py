"""Measure issue 4 matrix dispatch over small and large, valid inputs."""
import argparse
import json
import math
import os
from pathlib import Path
import random
import shutil
from statistics import median
import subprocess
import tempfile

from combined import HERE, ROOT, build, p95, sha

SIZES = (0, 1, 4, 8, 16, 32, 64, 95, 96, 97, 128)


def expected(n):
    # Preserve the C fixture's header and byte sequence. Even all-255
    # inputs in these dimensions have a representable signed total.
    if not 0 <= n <= 128 or n**3 * 255**2 // 100 >= 2**31:
        raise ValueError(n)
    state = 42
    data = bytearray()
    for _ in range(2 + n*n):
        state = (1664525*state + 1013904223) & 0xffffffff
        data.append(state >> 24)
    rows = [data[2+i*n:2+(i+1)*n] for i in range(n)]
    return sum(sum(a*b for a, b in zip(row, col)) // 100 for row in rows for col in zip(*rows))


def measure(executables, rounds):
    rng = random.Random(734)
    sizes = {}
    for n in SIZES:
        value = expected(n)
        reps = min(100000, max(4, 10000000 // max(1, n**3)))
        samples = {key: [] for key in executables}
        cpu = {key: [] for key in executables}
        for _ in range(rounds):
            for key in rng.sample(list(samples), len(samples)):
                wall, thread = map(float, subprocess.check_output(
                    [executables[key], str(n), str(reps), str(value)], timeout=30).split())
                if not (0 < wall < math.inf and 0 < thread < math.inf):
                    raise RuntimeError(f"bad timing {key} {n} {wall} {thread}")
                samples[key].append(wall)
                cpu[key].append(thread)
        medians = {k: median(v) for k, v in samples.items()}
        thread_medians = {k: median(v) for k, v in cpu.items()}
        print(n, value, *[f"{v:.2f}" for v in medians.values()],
              "| CPU", *[f"{v:.2f}" for v in thread_medians.values()], flush=True)
        sizes[n] = dict(result=value, reps=reps, median_ns=medians,
                        p95_ns={k: p95(v) for k, v in samples.items()}, times_ns=samples,
                        cpu_median_ns=thread_medians, cpu_times_ns=cpu,
                        cpu_p95_ns={k: p95(v) for k, v in cpu.items()})
    return sizes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--compiler", type=Path, default=ROOT/"build/c100")
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--rounds", type=int, default=31)
    parser.add_argument("--compile-rounds", type=int, default=7)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if min(args.rounds, args.compile_rounds) < 1:
        parser.error("round counts must be positive")
    if args.cpu not in os.sched_getaffinity(0):
        parser.error("CPU is outside the allowed affinity set")
    os.sched_setaffinity(0, {args.cpu})
    compilers = {"before": args.before.resolve(strict=True)} if args.before else {}
    compilers["current"] = args.compiler.resolve(strict=True)
    clang = shutil.which(os.environ.get("C100_CLANG") or "clang")
    gcc = shutil.which("gcc")
    if not clang or not gcc:
        parser.error("Clang and GCC are required")
    os.environ["C100_CLANG"] = clang
    with tempfile.TemporaryDirectory() as folder:
        programs, details, hashes = build(Path(folder), compilers, clang, gcc, args.compile_rounds)
        hashes.pop("combined_driver.c")
        hashes["frame_driver.c"] = sha((HERE/"frame_driver.c").read_bytes())
        for key, exe in programs.items():
            flags = [] if key == "C" else ["-DC100"]
            subprocess.run([gcc, "-O2", "-no-pie", *flags, HERE/"frame_driver.c",
                            exe.with_suffix(".o"), "-o", exe], check=True)
        print("dimension answer", *programs, "(wall | CPU, median ns)")
        sizes = measure(programs, args.rounds)
    if args.json:
        versions = {key: subprocess.check_output([path, "--version"], text=True).strip()
                    for key, path in compilers.items()}
        report = dict(cpu=args.cpu, rounds=args.rounds, compile_rounds=args.compile_rounds,
                      versions=versions, objects=details, source_sha256=hashes, sizes=sizes)
        args.json.write_text(json.dumps(report, indent=2) + "\n")
