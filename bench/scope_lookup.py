"""Independent timing and equivalence check for two standalone C100 compilers."""
import argparse
import hashlib
import json
from pathlib import Path
import resource
import statistics
import subprocess
import time


def sample(exe, mode, source):
    def cpu():
        r = resource.getrusage(resource.RUSAGE_CHILDREN)
        return r.ru_utime + r.ru_stime

    previous = cpu()
    start = time.monotonic_ns()
    p = subprocess.run([exe, mode], input=source, capture_output=True, env={"PATH": ""}, timeout=180)
    elapsed = (time.monotonic_ns() - start) / 1e6
    used = (cpu() - previous) * 1000
    if p.returncode or p.stderr:
        raise RuntimeError((exe, mode, p.returncode, p.stderr[:400]))
    return p.stdout, {"cpu_ms": used, "wall_ms": elapsed}


def compare(pair, mode, source, rounds):
    rows = [[], []]
    expected = None
    for _ in range(rounds):
        for n in (0, 1, 1, 0):
            data, timing = sample(pair[n], mode, source)
            if expected is None:
                expected = data
                if mode == "--symbols":
                    report = json.loads(data)
                    if not report["ok"] or report["module"] != "seed" or not report["symbols"]:
                        raise ValueError("expected the checked compiler index")
                elif mode == "--compiler" and b"define void @c100_start(" not in data:
                    raise ValueError("expected standalone LLVM IR")
            if data != expected:
                raise ValueError(f"different compiler output for {mode}")
            rows[n].append(timing)
    medians = [{k: statistics.median(r[k] for r in samples) for k in samples[0]}
               for samples in rows]
    return {"mode": mode, "output_bytes": len(expected),
            "sha256": hashlib.sha256(expected).hexdigest(), "medians": medians, "samples": rows}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("before", type=Path)
    ap.add_argument("after", type=Path)
    ap.add_argument("source", type=Path)
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--mode", action="append", choices=["check", "symbols", "compiler"])
    args = ap.parse_args()
    if args.rounds < 1:
        ap.error("at least one round is required")
    data = args.source.read_bytes()
    pair = [args.before.resolve(), args.after.resolve()]
    print(json.dumps({"compilers": [hashlib.sha256(p.read_bytes()).hexdigest() for p in pair],
                      "source": hashlib.sha256(data).hexdigest()}), flush=True)
    for mode in args.mode or ["symbols", "check", "compiler"]:
        print(json.dumps(compare(pair, "--" + mode, data, args.rounds)), flush=True)


if __name__ == "__main__":
    main()
