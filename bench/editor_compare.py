"""Compare installed LSP handlers on identical edits, alternating server order."""
import argparse
from pathlib import Path

from editor import ROOT, summary, trial


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path, nargs="+",
                        help="each binary needs its own installed tools and std tree")
    parser.add_argument("--rounds", type=int, default=4)
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--mode", choices=("Full", "Range", "both"), default="both")
    args = parser.parse_args()
    modes = ("Full", "Range") if args.mode == "both" else (args.mode,)
    compilers = [p.resolve() for p in args.compiler]
    if len(compilers) < 2 or len(set(compilers)) != len(compilers):
        parser.error("pass at least two distinct installed compilers")
    if args.rounds < 2 or args.rounds % 2 or args.samples < 1 or args.warmup < 0:
        parser.error("use positive even rounds, positive samples and nonnegative warm-up")
    seed = ROOT / "compiler/seed.c100"
    source = seed.read_text()
    assert source.count("48 <= c") == 1
    timings = {}
    inputs = {}
    for r in range(args.rounds):
        for compiler in (compilers if r % 2 == 0 else reversed(compilers)):
            for mode in modes:
                count, size, cold, runs = trial(compiler, seed, source, mode, args.samples, args.warmup)
                assert inputs.setdefault(mode, (count, size)) == (count, size)
                buckets = timings.setdefault((compiler, mode), [[], [], [], []])
                buckets[0].append(cold)
                for sample, values in zip(buckets[1:], runs):
                    sample.extend(values)
    print(f"Compiler source, {len(source.encode()):,} bytes, {inputs[modes[0]][0]} functions. "
          f"Median / nearest-rank p95 in milliseconds. Each entry uses {args.rounds} fresh "
          f"servers. Each measures {args.samples} cycles after warming up for {args.warmup}. "
          "Server order reverses every round. Each server contributes one cold open.\n")
    print("| Compiler | Sync | Max bytes | Open | Valid edit | Unknown name | Repair |")
    print("| --- | --- | ---: | ---: | ---: | ---: | ---: |")
    for (compiler, mode), results in timings.items():
        row = " | ".join(map(summary, results))
        print(f"| `{compiler}` | {mode} | {inputs[mode][1]:,} | {row} |")


if __name__ == "__main__":
    main()
