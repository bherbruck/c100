"""Explore and replay bounded cooperative schedules using checked IR."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

MAX_SEED = (1 << 64) - 1


def main():
    parser = argparse.ArgumentParser(prog="c100 schedule")
    parser.add_argument("--compiler", required=True)
    parser.add_argument("command", choices=["schedule"])
    parser.add_argument("file", type=Path)
    parser.add_argument("function")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--steps", type=int)
    parser.add_argument("--input-hex")
    parser.add_argument("--runs", type=int)
    parser.add_argument("--shrink", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--save", type=Path)
    group.add_argument("--replay", type=Path)
    args = parser.parse_args()
    steps = 10000 if args.steps is None else args.steps
    seed = 0 if args.seed is None else args.seed
    runs = 1 if args.runs is None else args.runs
    data = args.input_hex or ""
    expected = None
    if args.replay:
        if args.shrink or any(x is not None for x in (args.seed,args.steps,args.runs,args.input_hex)):
            parser.error("replay uses the witness input, budget and seed")
        with args.replay.open("rb") as source:
            raw = source.read(2_000_001)
        if len(raw) > 2_000_000:
            parser.error("oversize schedule")
        expected = json.loads(raw)
        if not isinstance(expected,dict) or expected.get("function") != args.function:
            parser.error("incompatible schedule")
        data, steps, seed = (expected.get(k) for k in ("input","budget","seed"))
    if type(seed) is not int or not 0 <= seed <= MAX_SEED:
        parser.error("seed must be an unsigned 64-bit integer")
    if type(steps) is not int or not 1 <= steps <= 10000 or not 1 <= runs <= 1000:
        parser.error("expected 1–10000 steps and 1–1000 runs")
    if not isinstance(data,str) or len(data) > 65536 or not re.fullmatch("(?:[a-fA-F0-9]{2})*",data):
        parser.error("expected up to 32768 bytes of hexadecimal input")
    base = [args.compiler, "run", str(args.file), "--async", args.function, "--trace", "--steps", str(steps)]
    if args.root:
        base.extend(["--root",str(args.root)])
    revision = None

    def execute(value, script):
        nonlocal revision
        proc = subprocess.run([*base,"--seed",str(value),"--input-hex",script],
                              capture_output=True,text=True,timeout=20)
        if proc.returncode:
            sys.stderr.write(proc.stderr)
            raise SystemExit(proc.returncode if proc.returncode in (1,2) else 2)
        trace = json.loads(proc.stdout)
        if revision is not None and trace["revision"] != revision:
            parser.error("source changed during schedule exploration")
        revision = trace["revision"]
        return trace

    for iteration in range(runs):
        trace = execute((seed + iteration) & MAX_SEED, data)
        if trace["status"] != "complete":
            break
    if expected is not None:
        # Type-sensitive comparison also checks the full dispatch sequence,
        # virtual clock, executor version, target and input consumption.
        ok = json.dumps(trace,sort_keys=True) == json.dumps(expected,sort_keys=True)
        print(json.dumps(dict(reproduced=ok,trace=trace)))
        return int(not ok)

    reductions = 0
    if args.shrink and trace["status"] in {"trap","property"}:
        def failure(t):
            return tuple(t.get(k) for k in ("status","trap","start","end"))
        # First remove redundant input suffixes. Try FIFO and progressively
        # clear seed bits while preserving the same failing instruction.
        script = trace["input"]
        for bit in range((len(script)//2).bit_length()-1,-1,-1):
            remove = 2 << bit
            if remove <= len(script):
                trial = execute(trace["seed"],script[:-remove])
                if failure(trial) == failure(trace):
                    trace, script = trial, trial["input"]
                    reductions += 1
        for bit in range(trace["seed"].bit_length()-1,-2,-1):
            candidate = trace["seed"] & ~(1 << bit) if bit >= 0 else 0
            if candidate != trace["seed"]:
                trial = execute(candidate,script)
                if failure(trial) == failure(trace) and trial["steps"] <= trace["steps"]:
                    trace = trial
                    reductions += 1
    if args.save:
        with args.save.open("x",encoding="utf-8") as destination:
            json.dump(trace,destination,separators=(",",":"))
            destination.write("\n")
    print(json.dumps(dict(runs=iteration+1,reductions=reductions,trace=trace)))
    return int(trace["status"] != "complete")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired) as exc:
        print(f"c100 schedule: {exc}", file=sys.stderr)
        sys.exit(2)
