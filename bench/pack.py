"""Compare two standalone packers against one compiler and one policy module."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import resource
from statistics import median
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]


def timed(exe, mode, data, expected):
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.monotonic_ns()
    p = subprocess.run([exe, mode], input=data, capture_output=True, timeout=120,
                       env={"LC_ALL": "C", "PATH": ""})
    elapsed = time.monotonic_ns() - start
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    if p.returncode or p.stderr or p.stdout != expected:
        raise RuntimeError((exe, mode, p.returncode, p.stderr[:160], len(p.stdout)))
    cpu = (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)
    return dict(cpu_ms=round(cpu * 1000, 3), wall_ms=round(elapsed / 1e6, 3))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("before", type=Path)
    ap.add_argument("after", type=Path)
    ap.add_argument("module", type=Path)
    ap.add_argument("--seed", type=Path, default=ROOT / "compiler/seed.c100")
    ap.add_argument("--rounds", type=int, default=5)
    args = ap.parse_args()
    if args.rounds < 1:
        ap.error("rounds must be positive")
    binaries = [args.before.resolve(), args.after.resolve()]
    seed, module = args.seed.read_bytes(), args.module.read_bytes()
    pair = seed + b"\0" + module + b"\0END1"
    markers = sorted(re.findall(rb"^    //\+[a-z]{4}\n", seed, re.M), reverse=True)
    if not markers or len(markers) != len(set(markers)):
        raise ValueError("Expected unique runtime markers")
    compact = b"".join(m + b"    //|\n" for m in markers)
    raw = compact + b"\0" + module
    output = subprocess.run([binaries[0], "--modules"], input=raw, capture_output=True,
                            timeout=120, check=True, env={"PATH": ""}).stdout
    if not output:
        raise ValueError("Missing generated policy text")
    results = {}
    for name, mode, data, expected in [
        ("archive_verify", "--archive", b"PKC1" + pair, b""),
        ("archive_generate", "--archive", b"PKE1" + pair, seed),
        ("compact_generate", "--modules", raw, output),
        ("compact_verify", "--check-modules", output + b"\0" + module, b""),
    ]:
        runs = [[], []]
        for r in range(args.rounds + 1):
            for j in (r % 2, 1 - r % 2):
                result = timed(binaries[j], mode, data, expected)
                if r:
                    runs[j].append(result)
        results[name] = {"runs": dict(zip(("before", "after"), runs))}
        for key in ("cpu_ms", "wall_ms"):
            results[name][key] = [median(row[key] for row in batch) for batch in runs]
    files = {"seed": args.seed, "module": args.module, "before": args.before, "after": args.after}
    print(json.dumps(dict(rounds=args.rounds, warmups=1, markers=len(markers),
                          sha256={k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in files.items()},
                          bytes={k: p.stat().st_size for k, p in files.items()}, results=results),
                     sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
