"""Pair the same full-O2 map executable on one CPU and a three-CPU mask."""
import argparse
import json
import os
from pathlib import Path
import platform
import random
import resource
import statistics
import time

import pool
import pool_policy


SEED = 217
CGROUP = Path("/sys/fs/cgroup")


def counters():
    fields = dict(row.split() for row in (CGROUP / "cpu.stat").read_text().splitlines())
    return {key: int(fields[key]) for key in ("usage_usec", "nr_throttled", "throttled_usec")}


def sample(folder, name, case, cpus):
    if pool.digest((folder / name).read_bytes()) != case["program"]:
        raise ValueError(f"changed executable: {name}")
    os.sched_setaffinity(0, cpus)
    if os.sched_getaffinity(0) != set(cpus):
        raise RuntimeError("requested CPU mask unavailable")
    prior = counters()
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.perf_counter_ns()
    cold, *warm = pool_policy.run(folder, "", name, case["calls"])
    elapsed = time.perf_counter_ns() - start
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    group = {k: value - prior[k] for k, value in counters().items()}
    if min(cold, *warm) <= 0 or sum(warm) + cold > elapsed or min(group.values()) < 0:
        raise ValueError(f"inconsistent timing for {name}")
    cpu = (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)
    return {"cold_ns": cold, "warm_ns": warm, "elapsed_ns": elapsed, "cpu_ns": round(cpu*1e9),
            "preemptions": after.ru_nivcsw - before.ru_nivcsw, "cgroup": group}


def summarize(rows):
    calls = [x for row in rows for x in row["warm_ns"]]
    medians = [statistics.median(row["warm_ns"]) for row in rows]
    return {**pool.summary(calls), "run_min_ns": min(medians), "run_max_ns": max(medians),
            "cpu_per_elapsed": sum(r["cpu_ns"] for r in rows) / sum(r["elapsed_ns"] for r in rows),
            "throttled_runs": sum(r["cgroup"]["nr_throttled"] > 0 for r in rows)}


def measure(folder, trials):
    info = json.loads((folder / "build.json").read_text())
    if (info["runner_sha256"] != pool.digest(Path(pool.__file__).read_bytes())
            or not info["threads"] or not info["fresh"]):
        raise ValueError("rebuild with pool.py --threads --thread-startup")
    pool.validate_workloads(info)
    mask = sorted(os.sched_getaffinity(0))
    if len(mask) != 3:
        raise ValueError("choose three allowed CPUs with taskset")
    masks = {"one": mask[:1], "three": mask}
    names = sorted(n for n in info["cases"] if n.endswith("-full"))
    rng = random.Random(SEED)
    pairs = {name: [] for name in names}
    order = []
    try:
        for t in range(trials + 1):
            rng.shuffle(names)
            order.append(names.copy())
            for name in names:
                labels = list(masks)
                rng.shuffle(labels)
                pair = {k: sample(folder, name, info["cases"][name], masks[k]) for k in labels}
                if t:
                    pairs[name].append(pair)
    finally:
        os.sched_setaffinity(0, mask)
    summary = {name: {k: summarize([pair[k] for pair in rows]) for k in masks}
               for name, rows in pairs.items()}
    return {"build": info, "affinity": masks, "cpu_max": (CGROUP / "cpu.max").read_text().strip(),
            "cpu": next(x.split(":")[1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
                        if x.startswith("model name")),
            "kernel": platform.release(), "seed": SEED, "trials": trials, "discarded_pairs": 1,
            "scripts": {p.name: pool.digest(p.read_bytes()) for p in (Path(__file__), Path(pool_policy.__file__))},
            "order": order, "pairs": pairs, "summary": summary}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=9)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.trials < 1:
        parser.error("choose a positive number of trials")
    result = measure(args.folder, args.trials)
    args.output.write_text(json.dumps(result) + "\n")
    for name, values in result["summary"].items():
        for k, v in values.items():
            print(f"{name:22} {k:5} {v['median_ns']:10.1f} {v['p95_ns']:10} "
                  f"{v['cpu_per_elapsed']:.2f} {v['throttled_runs']}/{args.trials}")


if __name__ == "__main__":
    main()
