"""Compare identical scalar campaigns with one warmup per driver and size."""
import argparse
import json
import os
from pathlib import Path
import random
import resource
from statistics import median
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]


def cpu():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--before", type=Path, required=True)
parser.add_argument("--compiler", type=Path, default=ROOT/"build/c100")
parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
parser.add_argument("--rounds", type=int, default=11)
parser.add_argument("--json", type=Path)
args = parser.parse_args()
if args.rounds < 1 or args.cpu not in os.sched_getaffinity(0):
    parser.error("choose a positive round count and an available CPU")
os.sched_setaffinity(0, {args.cpu})
rng = random.Random(41)
drivers = {"before":args.before.resolve(strict=True), "after":args.compiler.resolve(strict=True)}
versions = {k:subprocess.check_output([cc, "--version"], text=True).strip()
            for k, cc in drivers.items()}
report = dict(cpu=args.cpu, rounds=args.rounds, versions=versions, rows=[])
print("trials | CPU ms before after | elapsed ms before after")
for count in (49, 1000, 1000000):
    times = {name:{"wall":[], "cpu":[]} for name in drivers}
    expected = None
    for i in range(args.rounds+1):
        for name in rng.sample(list(drivers), len(drivers)):
            start = cpu()
            then = time.monotonic_ns()
            data = subprocess.check_output([drivers[name], "fuzz", ROOT/"examples/midpoint.c100",
                                            "midpoint", "--seed", "1", "--runs", str(count)],
                                           timeout=60, env=dict(os.environ, PATH=""))
            if i:
                times[name]["wall"].append((time.monotonic_ns()-then)/1e6)
                times[name]["cpu"].append((cpu()-start)*1000)
            if expected is not None and data != expected:
                raise RuntimeError("campaign reports differ")
            expected = data
    r = json.loads(expected)
    if r["accepted"]+r["rejected"] != count or r["status"] != "passed":
        raise RuntimeError("incomplete campaign")
    report["rows"].append(dict(trials=count, result=r, samples_ms=times))
    print(count, *(round(median(times[k][clock]),3)
                   for clock in ("cpu","wall") for k in drivers), flush=True)
if args.json:
    args.json.write_text(json.dumps(report, indent=2)+"\n")
