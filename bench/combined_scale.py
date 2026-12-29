"""Sweep logical frame sizes on issue 4's combined byte sum.

    python3 bench/combined_scale.py --compiler before ../old/build/c100 \
        --compiler after build/c100 --cpu 2 --rounds 11 --json build/scale.json

Each added #check(true) also adds operations. This probes a frame boundary,
without isolating frame size from instruction count or changing the sum loop.
"""
import argparse
import json
import math
import os
from pathlib import Path
import platform
import random
import re
import shutil
from statistics import median
import subprocess
import tempfile

import combined as bench

SLOTS = (353, 1023, 1024, 1025, 1152, 2400)
OP = 4
REPS = bench.REPS[OP - 1]


def build(tmp, compilers, gcc, slot_reference=None):
    source = (bench.HERE / "combined.c100").read_text()
    marker = "    i32 op ="
    if source.count(marker) != 1:
        raise RuntimeError("expected a single dispatch in combined.c100")
    variants = {}
    executables = {}
    for slots in SLOTS:
        padding = "    #check(true);\n" * (slots - SLOTS[0])
        src = tmp / "combined.c100"
        src.write_text(source.replace(marker, padding + marker))
        for label, compiler in compilers.items():
            key = f"{label}/{slots}"
            ir = subprocess.check_output([compiler, "ir", src], text=True)
            own = re.findall(r"^fn \d+ (?:\w+\.)?transform_main slots=(\d+)\b", ir, re.M)
            if len(own) != 1:
                raise RuntimeError(f"{key} missing unique transform frame")
            # These thresholds refer to stage zero's logical frame.
            # The standalone emitter counts local storage separately.
            reference = subprocess.check_output([slot_reference, "ir", src], text=True) if slot_reference else ir
            actual = re.findall(r"^fn \d+ transform_main slots=(\d+)\b", reference, re.M)
            if actual != [str(slots)]:
                raise RuntimeError(f"{key} expected {slots} logical cells, got {actual}")
            exe = tmp / f"variant{len(executables)}"
            obj = exe.with_suffix(".o")
            subprocess.run([compiler, "build", src, "--freestanding", "--opt", "2",
                            "-o", obj], check=True)
            variants[key] = dict(compiler=label, slots=slots, compiler_slots=int(own[0]), source_sha256=bench.sha(src.read_bytes()),
                                 object=bench.metadata(obj), times_us=[])
            subprocess.run([gcc, "-O2", "-no-pie", "-DC100", bench.HERE / "combined_driver.c",
                            obj, "-o", exe], check=True)
            executables[key] = exe
    return variants, executables


def measure(variants, executables, rounds):
    expected = bench.inputs()[OP - 1]
    rng = random.Random(5)
    for _ in range(rounds):
        for key in rng.sample(list(executables), len(executables)):
            raw = subprocess.check_output([executables[key], str(OP), str(REPS)], timeout=60)
            header, buf = raw.split(b"\n", 1)
            answer, ns = header.split()
            if (int(answer), buf) != expected:
                raise RuntimeError(f"{key} returned {answer!r} with {len(buf)} output bytes")
            elapsed = float(ns) / 1000
            if not (0 < elapsed < math.inf):
                raise RuntimeError(f"{key} invalid timing {ns!r}")
            variants[key]["times_us"].append(elapsed)
    for item in variants.values():
        item.update(median_us=median(item["times_us"]), p95_us=bench.p95(item["times_us"]))
    return expected[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", action="append", nargs=2, metavar=("LABEL", "PATH"))
    parser.add_argument("--slot-reference", type=Path, help="stage zero used to verify logical frame sizes")
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--rounds", type=int, default=11)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("round count must be positive")
    if args.cpu not in os.sched_getaffinity(0):
        parser.error("CPU is outside the allowed affinity set")
    if platform.machine() != "x86_64":
        parser.error("helper relocation counts require x86-64")
    os.sched_setaffinity(0, {args.cpu})
    compilers = {}
    for label, path in args.compiler or [("current", bench.ROOT / "build/c100")]:
        if label in compilers or not re.fullmatch(r"[a-zA-Z0-9_.-]+", label):
            parser.error("use distinct labels with letters, digits, dots, dashes or underscores")
        compilers[label] = Path(path).resolve(strict=True)
    clang = shutil.which(os.environ.get("C100_CLANG") or "clang")
    gcc = shutil.which("gcc")
    if not clang or not gcc:
        parser.error("C100_CLANG (or clang) and gcc are required")
    os.environ.update(LC_ALL="C", C100_CLANG=clang)
    with tempfile.TemporaryDirectory(prefix="combined scale ") as folder:
        variants, executables = build(Path(folder), compilers, gcc, args.slot_reference)
        result = measure(variants, executables, args.rounds)
    if args.json:
        model = re.search(r"^model name\s*:\s*(.*)", Path("/proc/cpuinfo").read_text(), re.M)
        data = dict(cpu=args.cpu, cpu_model=model[1] if model else "unknown", system=platform.platform(),
                    clang=subprocess.check_output([clang, "--version"], text=True).splitlines()[0],
                    gcc=subprocess.check_output([gcc, "--version"], text=True).splitlines()[0],
                    slot_reference_sha256=bench.sha(args.slot_reference.read_bytes()) if args.slot_reference else None,
                    engine_sha256={k: bench.engine_sha256(p) for k, p in compilers.items()},
                    compiler_sha256={k: bench.sha(p.read_bytes()) for k, p in compilers.items()},
                    driver_sha256=bench.sha((bench.HERE / "combined_driver.c").read_bytes()),
                    workload=bench.WORK[OP - 1], result=result, rounds=args.rounds,
                    reps=REPS, warmup_calls=3, seed=5, variants=variants)
        args.json.write_text(json.dumps(data, indent=2) + "\n")
    print(f"Byte sum {result}, {args.rounds} rounds on CPU {args.cpu}, all nm -u empty")
    print("| Compiler | Slots | Median µs | p95 µs | Object bytes | Text bytes |")
    print("| --- | ---: | ---: | ---: | ---: | ---: |")
    for item in variants.values():
        obj = item["object"]
        print(f'| {item["compiler"]} | {item["slots"]} | {item["median_us"]:.3f} | '
              f'{item["p95_us"]:.3f} | {obj["bytes"]} | {obj["text_bytes"]} |')


if __name__ == "__main__":
    main()
