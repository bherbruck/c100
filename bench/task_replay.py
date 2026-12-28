"""Compare C100 bench runs for an async edit and edits to the compiler and LSP."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile


def tasks(count):
    lines = ["module tasks;",
             "async i32 leaf(i32 x){await yield_now();return x+1;}",
             "async i32 answer(){return await leaf(41);}"]
    for i in range(count - 2):
        lines.append(f"async i32 sibling{i}(i32 arg){{auto cold=leaf(arg);"
                     f"scope {{auto child=spawn cold;auto a=await child;return a+{i};}}}}")
    return "\n".join(lines)


def run(compiler, path, edit, call, expected):
    p = subprocess.run([compiler, "bench", path, "--replace", *edit,
                        "--samples", "100", "--warmup", "10", "--call", *call],
                       capture_output=True, text=True, timeout=120)
    if p.returncode:
        raise SystemExit(p.stderr)
    result = json.loads(p.stdout)
    counts = result["totals"]
    n = result["samples"]
    observed = (counts["semantic_checked"], counts["semantic_reused"], counts["ir_reused"])
    if n != 100 or len(result["times_us"]) != n or observed != tuple(n * x for x in expected):
        raise SystemExit(f"{path}: expected {expected} per edit, got {observed} over {n} edits")
    return result


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True, help="0.31 driver")
    parser.add_argument("--compiler", type=Path, default=Path("build/c100"))
    parser.add_argument("--source-root", type=Path, required=True, help="0.31 sources")
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--json", type=Path, required=True)
    args = parser.parse_args()
    os.sched_setaffinity(0, {args.cpu})
    compilers = {"before": args.before.resolve(strict=True),
                 "after": args.compiler.resolve(strict=True)}
    samples = {}
    with tempfile.TemporaryDirectory() as tmp:
        # Use the same source bytes for both compilers, even if their own
        # self-hosted source trees differ.
        cases = [("seed", args.source_root / "compiler/seed.c100",
                  ["48 <= c", "49 <= c"], ["digit", "48"], None),
                 ("lsp", args.source_root / "tools/lsp.c100",
                  [" || c == 47", " "], ["simple_escape", "47"], None)]
        for size in [2, 100, 1000, 4000]:
            path = Path(tmp) / f"tasks{size}.c100"
            path.write_text(tasks(size))
            cases.append((f"tasks{size}", path, ["x+1", "x+2"], ["answer"], size))
        for name, path, edit, call, size in cases:
            case = samples[name] = dict(source_sha256=digest(path), edit=edit, call=call,
                                        before=[], after=[])
            for label in ("before", "after", "after", "before"):
                total = size or (369 if name == "seed" else 81)
                checked = total if size and label == "before" else 1
                expected = (checked, total - checked, total - 1)
                result = run(compilers[label], path, edit, call, expected)
                case[label].append(result)
                print(name, label, result["p50_us"], result["p95_us"], flush=True)
    record = dict(platform=platform.platform(), cpu=args.cpu, samples=samples,
                  driver_sha256={k: digest(v) for k, v in compilers.items()})
    args.json.write_text(json.dumps(record, indent=1) + "\n")


if __name__ == "__main__":
    main()
