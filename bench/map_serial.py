"""Pair two stream compilers on width-one maps and calibrate the syscall clock."""
import argparse
import json
import os
from pathlib import Path
import platform
from random import Random
import re
from statistics import median
import subprocess
import tempfile

from map_scaling import CASES, HERE, digest, instrument, packet, program, run, summary, version


def control(root, compiler, syscall):
    source = (HERE / "map_scaling.c").read_bytes()
    if syscall:
        marker = b"clock_gettime(CLOCK_MONOTONIC, &ts)"
        if source.count(marker) != 1:
            raise ValueError("missing C clock")
        source = (b"#define _GNU_SOURCE\n#include <sys/syscall.h>\n#include <unistd.h>\n" +
                  source.replace(marker, b"syscall(SYS_clock_gettime, CLOCK_MONOTONIC, &ts)"))
    exe = root / ("C-syscall" if syscall else "C")
    subprocess.run([compiler, "-x", "c", "-std=c17", "-O3", "-pthread", "-", "-o", exe],
                   input=source, check=True, timeout=90)
    return exe


def clock_only(module):
    # Move the end timestamp just before dispatch. Run and check every job as usual.
    ir, n = re.subn(rb"^(%x\d+ = call i64 @batch\(.*\)\n)(%end_time = call i64 @stamp\(\)\n)",
                    rb"\2\1", module, flags=re.M)
    if n != 1:
        raise ValueError("expected one instrumented batch")
    return ir


def compile_map(module, exe, full):
    if full:
        module = subprocess.check_output(["opt", "-passes=default<O2>", "-S", "-o", "-", "-"],
                                         input=module, timeout=90)
    obj = exe.with_suffix(".o")
    subprocess.run(["llc", "-O=2", "-filetype=obj", "-o", obj, "-"],
                   input=module, timeout=90, check=True)
    subprocess.run(["ld", "-static", "--build-id=none", "-e", "_start", obj, "-o", exe],
                   timeout=30, check=True)
    return exe


def study(args, root, report):
    rng = Random(report["seed"])
    controls = [control(root, args.cc, syscall) for syscall in (False, True)]
    for name in CASES:
        cheap = name in ("tiny", "copy")
        for width in ((1, 3) if cheap else (1,)):
            key = f"{name}-{width}"
            calls = 102 if cheap and width == 1 else 14
            data = packet(name, width, calls)
            source = program(name, width, calls)
            programs = {exe.name: (exe, data, False) for exe in controls}
            row = report["cases"][key] = dict(calls=calls, source=digest(source), packet=digest(data),
                                              modules={}, executables={}, order=[], results={})
            for tag, stream in (("before", args.before), ("after", args.after)):
                ir = subprocess.check_output([stream, "--print-result"], input=source,
                                             timeout=90, env={"PATH": ""})
                row["modules"][tag] = digest(ir)
                timed = instrument(ir, calls)
                for mode in ("fast", "full"):
                    label = mode+"-"+tag
                    exe = compile_map(timed, root / label, mode == "full")
                    programs[label] = (exe, b"", False)
                if key == "tiny-1" and tag == "after":
                    exe = compile_map(clock_only(timed), root / "clock", True)
                    programs["clock"] = (exe, b"", False)
            for label, spec in programs.items():
                run(spec, calls)
                row["executables"][label] = digest(spec[0].read_bytes())
                row["results"][label] = dict(warm_medians_ns=[])
            groups = [["fast-before", "fast-after"], ["full-before", "full-after"], ["C", "C-syscall"]]
            if "clock" in programs:
                groups.append(["clock"])
            for _ in range(args.rounds):
                order = [label for group in rng.sample(groups, len(groups))
                         for label in rng.sample(group, len(group))]
                row["order"].append(order)
                for label in order:
                    warm = run(programs[label], calls)[3:]
                    row["results"][label]["warm_medians_ns"].append(median(warm))
            for label, result in row["results"].items():
                result.update(summary(result["warm_medians_ns"]))
                print(key, label, result["median_ns"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=15)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("choose positive rounds")
    args.cc = os.environ.get("CC", "cc")
    args.before = args.before.resolve(strict=True)
    args.after = args.after.resolve(strict=True)
    report = dict(schema=1, seed=8214, rounds=args.rounds, platform=platform.platform(),
                  affinity=sorted(os.sched_getaffinity(0)), before=digest(args.before.read_bytes()),
                  after=digest(args.after.read_bytes()), tools={t: version(t) for t in (args.cc, "opt", "llc", "ld")},
                  sources={n: digest((HERE/n).read_bytes()) for n in
                           ("map_serial.py", "map_scaling.py", "map_scaling.c", "pool.py")}, cases={})
    with tempfile.TemporaryDirectory(prefix="map serial ") as folder:
        study(args, Path(folder), report)
    args.output.write_text(json.dumps(report, separators=(",", ":"))+"\n")


if __name__ == "__main__":
    main()
