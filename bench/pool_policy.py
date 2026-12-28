"""Compare two direct schedulers with paired executions of bench/pool.py."""
import argparse
import json
import os
from pathlib import Path
import platform
import random
import statistics
import struct
import subprocess
import tempfile

from pool import build, ROOT


SEED = 37


def generate(root, before, after):
    programs = {}
    for label, compiler in [("before", before), ("after", after)]:
        build(root / label, compiler.resolve())
        programs[label] = json.loads((root / label / "build.json").read_text())
    for name, case in programs["before"]["cases"].items():
        assert programs["after"]["cases"][name]["source"] == case["source"], name
    return programs


def run(root, label, name, calls):
    exe = root / label / name
    p = subprocess.run([exe], capture_output=True, timeout=10)
    if p.returncode != 0 or p.stdout != b"42\n":
        raise RuntimeError((name, p.returncode, p.stderr[:100]))
    times = struct.unpack(f"<{calls}Q", p.stderr)
    assert min(times) > 0
    return times


def measure(root, programs, rounds):
    # Shuffle policies together, then run both revisions of the same
    # workload back-to-back in a randomly selected order. This avoids
    # comparing different periods of machine load for the two revisions.
    cases = programs["after"]["cases"]
    names = [name for name in cases if "isolated" not in name]
    rng = random.Random(SEED)
    labels = ["before", "after"]
    pairs = {name: [] for name in names}
    for trial in range(rounds + 1):
        rng.shuffle(names)
        for name in names:
            rng.shuffle(labels)
            values = {label: run(root, label, name, cases[name]["calls"]) for label in labels}
            if trial:
                pairs[name].append([statistics.median(values[label][1:]) for label in ("before", "after")])
    return pairs


def report(programs, pairs, affinity):
    return {
        "affinity": affinity, "seed": SEED,
        "kernel": platform.release(),
        "cpu": next(line.split(":")[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                    if line.startswith("model name")),
        "quota": Path("/sys/fs/cgroup/cpu.max").read_text().strip(),
        "tools": programs["after"]["tools"],
        "pool_runner_sha256": programs["after"]["runner_sha256"],
        "before_compiler_sha256": programs["before"]["compiler_sha256"],
        "after_compiler_sha256": programs["after"]["compiler_sha256"],
        "candidate_source_sha256": programs["after"]["source_sha256"],
        "warm_calls_per_process": {name: programs["after"]["cases"][name]["calls"] - 1 for name in pairs},
        "pairs": len(next(iter(pairs.values()))),
        "warm_medians_ns_before_after": pairs,
    }


def print_summary(data):
    for name, pairs in sorted(data["warm_medians_ns_before_after"].items()):
        before, after = zip(*pairs)
        ratio = statistics.median(new / old for old, new in pairs)
        print(f"{name:22} {statistics.median(before):10.1f} {statistics.median(after):10.1f} {ratio:.3f}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--before", required=True, type=Path, help="baseline c100-ir")
    parser.add_argument("--after", required=True, type=Path, help="candidate c100-ir")
    parser.add_argument("--rounds", type=int, default=81)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("choose a positive number of rounds")
    (ROOT / "build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "build", prefix="paired ") as tmp:
        root = Path(tmp)
        programs = generate(root, args.before, args.after)
        pairs = measure(root, programs, args.rounds)
        data = report(programs, pairs, sorted(os.sched_getaffinity(0)))
        args.output.write_text(json.dumps(data, sort_keys=True) + "\n")
        print_summary(data)


if __name__ == "__main__":
    main()
