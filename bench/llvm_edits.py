"""Measure distinct, checked LLVM patches to real C100 code, including worker turnover."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import tempfile
from time import perf_counter_ns

from edits import ROOT
from seed import expect, receive, send

# Preserve the declaration and change a single literal inside the branch.
CASES = [
    ("compiler/seed.c100", "digit", 48, b"if (48 <= c && c <= 57) { return 1;", 1),
    ("tools/lsp.c100", "simple_escape", 110, b"if (c == 110) { return 10;", 10),
]


def resident(pid):
    # Sample at rest, outside the edit timer. PSS divides shared pages
    # among the processes using them. Transient linker peaks are excluded.
    processes = [pid]
    for entry in Path("/proc").glob("[0-9]*/stat"):
        try:
            if int(entry.read_text().rsplit(")", 1)[1].split()[1]) == pid:
                processes.append(int(entry.parent.name))
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            pass
    result = []
    for process in processes:
        lines = Path(f"/proc/{process}/smaps_rollup").read_text().splitlines()
        result.append(next(int(x.split()[1]) for x in lines if x.startswith("Pss:")))
    return result


def trial(cc, case, lib, samples, warmup):
    name, fn, arg, marker, base = case
    original = (ROOT / name).read_bytes()
    before, after = original.split(marker)
    start = before + marker.rsplit(b" ", 1)[0] + b" "
    rows, memory = [], {}
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / Path(name).name
        staged = src.with_suffix(".next")
        src.write_bytes(original)
        cmd = [cc, "live", src, "--native", "--llvm-lib", lib]
        begin = perf_counter_ns()
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            try:
                first = receive(proc)
                expect(first, ok=True, revision=1, native_backend="llvm", native_full=True)
                count = first["semantic_checked"]
                send(proc, "handle " + fn)
                call = f'call {receive(proc)["handle"]} {arg}'
                send(proc, call)
                expect(receive(proc), ok=True, revision=1, value=base)
                cold = perf_counter_ns() - begin
                memory[1] = resident(proc.pid)
                for rev in range(1, samples + warmup + 1):
                    value = base + rev
                    edit = start + str(value).encode() + b";" + after
                    begin = perf_counter_ns()
                    staged.write_bytes(edit)
                    os.replace(staged, src)
                    send(proc, f"reload {rev}")
                    update = receive(proc)
                    ready = perf_counter_ns()
                    send(proc, call)
                    called = receive(proc)
                    done = perf_counter_ns()
                    expect(update, ok=True, revision=rev+1, diagnostics=[], native_backend="llvm",
                           semantic_checked=1, semantic_reused=count-1, reused=count-1,
                           native_emitted=1, native_images=2, native_compacted=0)
                    expect(called, ok=True, revision=rev+1, value=value)
                    if rev > warmup:
                        rows.append(dict(revision=rev+1, answer=value, publish_ns=ready-begin,
                                         answer_ns=done-begin))
                    if rev in (1, 127, 128, samples+warmup):
                        memory[rev+1] = resident(proc.pid)
                send(proc, "quit")
                if proc.wait(timeout=10):
                    raise RuntimeError(cmd)
            finally:
                if proc.poll() is None:
                    proc.kill()
    return dict(cold_ns=cold, functions=count, source_sha256=hashlib.sha256(original).hexdigest(),
                pss_kib=memory, edits=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--llvm-lib", type=Path, required=True)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--compiler", type=Path, default=ROOT / "build/c100")
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--samples", type=int, default=150)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if args.cpu not in os.sched_getaffinity(0) or min(args.samples, args.rounds) < 1 or args.warmup < 0:
        parser.error("expected available CPU, positive rounds and samples and nonnegative warmups")
    if args.samples + args.warmup > 1000000:
        parser.error("at most one million edits per session")
    os.sched_setaffinity(0, {args.cpu})
    lib = args.llvm_lib.resolve(strict=True)
    drivers = [("current", args.compiler)]
    if args.before:
        drivers.insert(0, ("before", args.before))
    versions = {key: subprocess.check_output([cc, "--version"], text=True).strip() for key, cc in drivers}
    results = {}
    print("| Source | Driver | Edits | Cold ms | Answer p50 / p95 ms | Max sampled sum PSS KiB |")
    print("| --- | --- | ---: | ---: | ---: | ---: |")
    turnover = []
    for case in CASES:
        groups = results[case[0]] = {key: [] for key, _ in drivers}
        for i in range(args.rounds):
            for key, cc in (reversed(drivers) if i % 2 else drivers):
                groups[key].append(trial(cc, case, lib, args.samples, args.warmup))
        for key, runs in groups.items():
            times = sorted(e["answer_ns"]/1e6 for r in runs for e in r["edits"])
            peak = max(sum(v) for r in runs for v in r["pss_kib"].values())
            cold = median(r["cold_ns"] for r in runs) / 1e6
            print(f"| {case[0]} | {key} | {len(times)} | {cold:.2f} | "
                  f"{median(times):.3f} / {times[math.ceil(.95*len(times))-1]:.3f} | {peak:,} |", flush=True)
            # The 0.28 and 0.29 workers retire after every 128 emissions,
            # including the initial image. Compare the same edit positions
            # even if the other driver has a different recycling strategy.
            by_phase = [[], [], []]
            for run in runs:
                for edit in run["edits"]:
                    phase = {0: 1, 1: 2}.get(edit["revision"] % 128, 0)
                    by_phase[phase].append(edit["answer_ns"]/1e6)
            if all(by_phase):
                normal, retiring, starting = by_phase
                turnover.append(f"| {case[0]} | {key} | {len(starting)} | {median(normal):.3f} | "
                                f"{median(retiring):.3f} | {median(starting):.3f} | {max(times):.3f} |")
    if turnover:
        print("\n| Source | Driver | Restarts | Regular ms | Retire ms | Restart ms | Worst ms |")
        print("| --- | --- | ---: | ---: | ---: | ---: | ---: |")
        print(*turnover, sep="\n")
    if args.json:
        args.json.write_text(json.dumps(dict(versions=versions, library=str(lib), cpu=args.cpu,
                                             platform=platform.platform(), warmup=args.warmup,
                                             results=results), indent=2) + "\n")


if __name__ == "__main__":
    main()
