"""Pair whole-module and incremental standalone native sessions on identical edits."""
import argparse
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
from statistics import median
import subprocess
import tempfile
import time


def stats(data):
    return {"median_ms": round(median(data), 3),
            "p95_ms": round(sorted(data)[math.ceil(len(data)*.95)-1], 3)}


def check(ok, context):
    if not ok:
        raise RuntimeError(context)


def read(proc, query=None):
    if query:
        print(query, file=proc.stdin, flush=True)
    response = json.loads(proc.stdout.readline())
    if not response.get("ok"):
        raise RuntimeError((query, response))
    return response


def write(source, callers, i):
    expr = "n" if i%2 == 0 else "n*2"
    source.write_text(f"module edit;\ni32 leaf(i32 n){{return {expr}+{i};}}\n"+callers)


def trace(count, args, folder, callers):
    # Only time waits in the child that submits a patch to llc. This
    # diagnostic run stays separate from the paired latency measurements.
    log = folder / f"trace-{count}"
    source = folder / "edit.c100"
    write(source, callers, 0)
    command = [shutil.which("strace"), "-ff", "--seccomp-bpf", "-qq", "-T", "-s", "128",
               "-e", "trace=execveat,wait4,pwrite64", "-o", log,
               args.after, "--live-native", source, args.llc, args.ld]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, env={"PATH": ""}) as proc:
        try:
            check(read(proc)["revision"] == 1, "initial revision")
            write(source, callers, 1)
            check(read(proc, "reload 1")["native_emitted"] == 1, "patch size")
            check(read(proc, f"call f{count-2} 7")["value"] == 15, "patch result")
        finally:
            if proc.poll() is None:
                print("quit", file=proc.stdin, flush=True)
                proc.wait(timeout=15)
    rows = []
    for path in folder.glob(log.name+".*"):
        lines = path.read_text().splitlines()
        patches = [line for line in lines if "pwrite64(" in line and "target triple" in line
                   and "@owner" in line]
        if not patches:
            continue
        check(len(patches) == 1, patches)
        size = int(re.search(r" = (\d+) <", patches[0]).group(1))
        waits = [round(float(t)*1000, 3) for line in lines if line.startswith("wait4(")
                 for t in re.findall(r"<([0-9.]+)>", line)]
        check(len(waits) == 4, waits)
        rows.append({"patch_bytes": size, "llc_ms": waits[0], "merge_ms": waits[1],
                     "link_ms": waits[2], "probe_ms": waits[3]})
    check(len(rows) == 1, rows)
    return {"functions": count, **rows[0]}


def measure(count, args, folder):
    # The first leaf moves every following definition when its token
    # count changes. Every caller depends on it through a direct call.
    source = folder / "edit.c100"
    callers = "".join(f"i32 f{i}(i32 n){{return leaf(n);}}\n" for i in range(count-1))
    if args.trace:
        return trace(count, args, folder, callers)

    write(source, callers, 0)
    sessions = {}
    rows = {}
    with ExitStack() as stack:
        try:
            for name in ("before", "after"):
                start = time.perf_counter_ns()
                proc = stack.enter_context(subprocess.Popen(
                    [getattr(args, name), "--live-native", source, args.llc, args.ld],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={"PATH": ""}))
                sessions[name] = proc
                initial = read(proc)
                check(initial["revision"] == 1 and initial["native"], initial)
                check(read(proc, f"call f{count-2} 7")["value"] == 7, "initial result")
                cold = (time.perf_counter_ns()-start)/1e6
                rows[name] = {"cold_ms": round(cold, 3), "first": [], "reload": []}
            for i in range(1, args.samples+args.warmups+1):
                write(source, callers, i)
                for name in (("before", "after") if i%2 else ("after", "before")):
                    proc = sessions[name]
                    start = time.perf_counter_ns()
                    result = read(proc, f"reload {i}")
                    published = time.perf_counter_ns()
                    value = read(proc, f"call f{count-2} 7")["value"]
                    done = time.perf_counter_ns()
                    check(value == i+(14 if i%2 else 7), (name, value, i))
                    check(result["revision"] == i+1 and result["semantic_checked"] == 1, result)
                    if name == "after":
                        check(result["native_emitted"] == 1 and result["native_reused"] == count-1,
                              result)
                    if i > args.warmups:
                        rows[name]["first"].append((done-start)/1e6)
                        rows[name]["reload"].append((published-start)/1e6)
        finally:
            for proc in sessions.values():
                if proc.poll() is None:
                    print("quit", file=proc.stdin, flush=True)
                    proc.wait(timeout=15)
    for row in rows.values():
        for key in ("first", "reload"):
            row[key] = stats(row[key])
    return {"functions": count, **rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--llc", default=os.getenv("C100_LLC"))
    parser.add_argument("--ld", default=os.getenv("C100_LD"))
    parser.add_argument("--sizes", nargs="+", type=int, default=[100, 1000, 10000])
    parser.add_argument("--samples", type=int, default=20)
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--trace", action="store_true",
                        help="Only trace one incremental reload per size using strace")
    args = parser.parse_args()
    args.before = args.before.absolute()
    args.after = args.after.absolute()
    if args.trace and not shutil.which("strace"):
        parser.error("--trace requires strace")
    if not all(path and os.path.isabs(path) for path in [args.llc, args.ld]):
        parser.error("Specify absolute tool paths with --llc and --ld")
    if min(args.sizes) < 2 or args.samples < 1 or args.warmups < 0:
        parser.error("Use at least two functions and one sample")
    print(json.dumps({"python": platform.python_version(), "platform": platform.platform(),
                      "samples": 1 if args.trace else args.samples,
                      "warmups": 0 if args.trace else args.warmups,
                      "llc": subprocess.check_output([args.llc, "--version"], text=True).splitlines()[0],
                      "ld": subprocess.check_output([args.ld, "--version"], text=True).splitlines()[0]}), flush=True)
    with tempfile.TemporaryDirectory() as folder:
        for n in args.sizes:
            print(json.dumps(measure(n, args, Path(folder))), flush=True)


if __name__ == "__main__":
    main()
