"""Pair tiny matrix and fib28 calls with a one-read transform on the same ABI."""
import argparse
import json
import math
import os
from pathlib import Path
import platform
import random
import shutil
from statistics import median
import subprocess
import tempfile

from combined import HERE, ROOT, REPS, build, engine_sha256, metadata, p95, sha
from frame_cost import expected

# Same bytes, staging, trap recovery and result publication as the matrix
# driver. Only the second byte is observed. This is a comparison workload,
# not a subtraction-based estimate of any individual guard's cost.
READ = """module read_header;
i32 transform_main(slice<u8> data, slice_mut<u8> buf) {
    return cast<i32>(data[1]);
}
"""


def sample(exe, n, reps, answer):
    if n is None:
        result, wall, cpu = subprocess.check_output([exe, "1", str(reps)], timeout=30).split()
        if int(result) != answer:
            raise RuntimeError((exe, result, answer))
    else:
        wall, cpu = subprocess.check_output([exe, str(n), str(reps), str(answer)],
                                            timeout=30).split()
    return float(wall), float(cpu)


def measure(programs, n, rounds, rng):
    reps = REPS[0] if n is None else min(100000, 10000000 // max(1, n**3))
    value = 317811 if n is None else expected(n)
    data = {k: {"wall": [], "cpu": []} for k in programs}
    for _ in range(rounds):
        for label in rng.sample(list(programs), len(programs)):
            answer = n if label == "read" else value
            times = sample(programs[label], n, reps, answer)
            for clock, t in zip(("wall", "cpu"), times):
                if not 0 < t < math.inf:
                    raise ValueError((label, clock, t))
                data[label][clock].append(t)
    stats = {label: {clock: [median(v), p95(v)] for clock, v in clocks.items()}
             for label, clocks in data.items()}
    print("fib28" if n is None else f"matrix {n}", "CPU median p95 | wall median p95 (ns)")
    for label, clocks in stats.items():
        print(label, *(round(t, 2) for t in clocks["cpu"]), "|",
              *(round(t, 2) for t in clocks["wall"]), flush=True)
    return dict(result=value, reps=reps, median_p95_ns=stats, samples_ns=data)


def run(tmp, args):
    cc = {"before": args.before.resolve(strict=True), "after": args.compiler.resolve(strict=True)}
    clang = shutil.which(os.environ.get("C100_CLANG") or "clang")
    gcc = shutil.which("gcc")
    if not clang or not gcc:
        raise SystemExit("Clang and GCC are required")
    os.environ["C100_CLANG"] = clang
    os.environ["LC_ALL"] = "C"
    versions = {k: subprocess.check_output([p, "--version"], text=True).splitlines()[0]
                for k, p in {**cc, "clang": clang, "gcc": gcc}.items()}
    programs, objects, sources = build(tmp, cc, clang, gcc, args.compile_rounds)
    rng = random.Random(args.seed)
    times = {"fib28": measure(programs, None, args.rounds, rng)}

    if not args.fib_only:
        src = tmp / "read.c100"
        src.write_text(READ)
        programs["read"] = tmp / "read"
        subprocess.run([cc["after"], "build", src, "--freestanding", "--opt", "2",
                        "-o", tmp/"read.o"], check=True)
        objects["read"] = metadata(tmp/"read.o")
        sources["read.c100"] = sha(src.read_bytes())
        sources["frame_driver.c"] = sha((HERE/"frame_driver.c").read_bytes())
        for label, exe in programs.items():
            flags = [] if label == "C" else ["-DC100"]
            subprocess.run([gcc, "-O2", "-no-pie", *flags, HERE/"frame_driver.c",
                            exe.with_suffix(".o"), "-o", exe], check=True)
        for n in (0, 1, 2, 4, 8):
            times[f"matrix{n}"] = measure(programs, n, args.rounds, rng)
    return dict(cpu=args.cpu, rounds=args.rounds, seed=args.seed, compile_rounds=args.compile_rounds,
                platform=platform.platform(), versions=versions, objects=objects,
                compilers={label: sha(path.read_bytes()) for label, path in cc.items()},
                engine_sha256={label: engine_sha256(path) for label, path in cc.items()},
                runtimes={label: sha((path.parent.parent / "runtime/core.c").read_bytes())
                          for label, path in cc.items() if "(self-hosted," not in versions[label]},
                source_sha256=sources, workloads=times)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, default=ROOT/"build/c100")
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--rounds", type=int, default=31)
    parser.add_argument("--compile-rounds", type=int, default=3)
    parser.add_argument("--seed", type=int, default=602)
    parser.add_argument("--fib-only", action="store_true")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if min(args.rounds, args.compile_rounds) < 1 or args.cpu not in os.sched_getaffinity(0):
        parser.error("choose a permitted CPU and positive round counts")
    if platform.machine() != "x86_64":
        parser.error("the object metadata reader uses x86-64 relocations")
    os.sched_setaffinity(0, {args.cpu})
    with tempfile.TemporaryDirectory(prefix="entry costs ") as folder:
        data = run(Path(folder), args)
    if args.json:
        args.json.write_text(json.dumps(data, indent=2)+"\n")
