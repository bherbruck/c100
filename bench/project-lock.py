"""Compare CPU time for fresh, generated and verified two-module projects."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import resource
from statistics import median
import subprocess
import tempfile


ENTRY = b"module main;import dep;i32 main(){return dep.item();}"
LEAF = b"module dep;pub i32 item(){return 42;}"
GRANT = 'exec 3< "$1" 4< "$2" 5< "$3" < "$4";exec "$5" "$6"'
MODES = ("--check-project", "--lock-project", "--check-project-locked")


def cpu_us():
    times = resource.getrusage(resource.RUSAGE_CHILDREN)
    return round(1_000_000 * (times.ru_utime + times.ru_stime))


def invoke(compiler, root, mode, *, rejected=False):
    command = ["/bin/sh", "-c", GRANT, "project-lock", root, root / "std", root / "pin",
               root / "main.c100", compiler, mode]
    start = cpu_us()
    proc = subprocess.run(command, capture_output=True, timeout=60, env={"PATH": ""})
    elapsed = cpu_us() - start
    expected = (1, b"E0304 at [0,0)\n") if rejected else (0, b"")
    if (proc.returncode, proc.stderr) != expected or (mode != "--lock-project" and proc.stdout):
        raise RuntimeError((compiler, mode, proc.returncode, proc.stdout[:120], proc.stderr[:120]))
    return elapsed, proc.stdout


def measure(root, compilers, size, samples):
    (root / "dep.c100").write_bytes(LEAF.rjust(size))
    pin = root / "pin"
    locks = [invoke(cc, root, "--lock-project")[1] for cc in compilers]
    if not locks[0] or locks[0] != locks[1]:
        raise RuntimeError("Lock bytes differ. Use compilers with the same lock format.")
    lock = locks[0]
    # Invalid pins must fail without partial output. Include a mismatch
    # within the second block of a long lock, plus short and excess input.
    offset = min(4096, len(lock) - 1)
    changed = lock[:offset] + bytes([lock[offset] ^ 1]) + lock[offset + 1:]
    for stale in (lock[:-1], lock + b"x", changed):
        pin.write_bytes(stale)
        for compiler in compilers:
            invoke(compiler, root, "--check-project-locked", rejected=True)
    pin.write_bytes(lock)
    times = {mode: {"before": [], "after": []} for mode in MODES}
    pair = list(zip(("before", "after"), compilers))
    for index in range(samples + 1):
        start = index % len(MODES)
        for mode in MODES[start:] + MODES[:start]:
            for name, compiler in pair:
                elapsed, data = invoke(compiler, root, mode)
                if mode == "--lock-project" and data != lock:
                    raise RuntimeError("Lock generation changed during measurement")
                if index:
                    times[mode][name].append(elapsed)
        pair.reverse()
    return {"dependency_bytes": size, "lock_bytes": len(lock), "cpu_us": times,
            "median_us": {mode: {name: median(values) for name, values in runs.items()}
                          for mode, runs in times.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for level in ("o0", "o2"):
        parser.add_argument("--" + level, nargs=2, metavar=("BEFORE", "AFTER"), type=Path)
    parser.add_argument("--samples", type=int, default=7)
    args = parser.parse_args()
    if not (args.o0 or args.o2) or args.samples < 1:
        parser.error("provide --o0 or --o2 and at least one sample")
    report = {"samples": args.samples, "warmups": 1, "platform": platform.platform(),
              "affinity": sorted(os.sched_getaffinity(0)), "builds": {}}
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "main.c100").write_bytes(ENTRY)
        (root / "std").mkdir()
        (root / "pin").touch()
        for level, binaries in (("O0", args.o0), ("O2", args.o2)):
            if binaries:
                pair = [p.resolve(strict=True) for p in binaries]
                hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in pair]
                report["builds"][level] = {
                    "sha256": dict(zip(("before", "after"), hashes)),
                    "cases": [measure(root, pair, size, args.samples) for size in (80, 262144)]}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
