"""Measure checked numerical lemma reuse and invalidation in independent processes."""
import argparse
import json
import math
import os
from pathlib import Path
from statistics import median
import subprocess
import tempfile
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples/numerical"
CALLER = (EXAMPLES / "product_add.c100").read_text()
HELPER = (EXAMPLES / "accuracy.c100").read_text()
EDIT = CALLER.replace("800.0", "801.0", 1)
UPDATE = HELPER.replace("1000000000", "999999999")
MODES = [
    ("empty", CALLER, HELPER, 0),
    ("warm", CALLER, HELPER, 2),
    ("comment", CALLER, "// equivalent\n" + HELPER, 2),
    ("caller", EDIT, HELPER, 1),
    ("helper", EDIT, UPDATE, 0),
    ("updated", EDIT, UPDATE, 2),
]


def sample(compiler, src, cache, art, hits, env):
    command = [compiler, "prove", src, "--strict", "--certify", "blend",
               "--proof-cache", cache, "-o", art, "--json"]
    start = perf_counter_ns()
    data = json.loads(subprocess.check_output(command, timeout=45, env=env))
    wall = perf_counter_ns() - start
    child, = data["dependencies"]
    if (not data["ok"] or data["rule"] != "ieee-product-add-v1" or
            child["rule"] != "ieee-product-v1" or child["cacheHit"] != (hits > 0) or
            data["lemmas"] != 2 or data["lemmaHits"] != hits or
            data["cacheHit"] != (hits == 2) or (hits == 2 and data["derive_ns"]) or
            not 0 < child["replay_ns"] < data["replay_ns"]):
        raise RuntimeError(data)
    parts = {key: data[key + "_ns"] for key in ("issue", "derive", "replay", "cache")}
    other = parts["issue"] - sum(parts[key] for key in ("derive", "replay", "cache"))
    if min(other, *parts.values()) < 0 or wall < parts["issue"]:
        raise RuntimeError(data)
    # Independently read and check the entire bound artifact without a cache.
    start = perf_counter_ns()
    subprocess.run([compiler, "replay-proof", src, "blend", art],
                   check=True, timeout=45, env=env, stdout=subprocess.DEVNULL)
    standalone = perf_counter_ns() - start
    return dict(wall=wall, **parts, publish_and_graph=other, standalone=standalone,
                child_derive=child["derive_ns"], child_replay=child["replay_ns"],
                child_cache=child["cache_ns"])


def summary(values):
    return [round(t / 1e6, 6) for t in (median(values), sorted(values)[math.ceil(.95*len(values))-1])]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "build/c100")
    parser.add_argument("--samples", type=int, default=10)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--cpu", type=int)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if args.samples < 1 or args.warmup < 0:
        parser.error("expected samples > 0 and warmup >= 0")
    if args.cpu is not None:
        os.sched_setaffinity(0, {args.cpu})
    cc = args.compiler.resolve(strict=True)
    env = dict(os.environ, PATH="", C100_CLANG="/no/compiler")
    samples = {name: [] for name, *_ in MODES}
    expected = {name: hits for name, _, _, hits in MODES}
    with tempfile.TemporaryDirectory(prefix="numerical library ") as tmp:
        root = Path(tmp)
        src, helper = root / "product_add.c100", root / "accuracy.c100"
        for i in range(-args.warmup, args.samples):
            cache = root / f"library{i}"
            previous = None
            for mode, caller, leaf, hits in MODES:
                src.write_text(caller)
                helper.write_text(leaf)
                art = root / f"{i}_{mode}.cert"
                row = sample(cc, src, cache, art, hits, env)
                proof = art.read_bytes()
                if previous is not None and (previous == proof) != (hits == 2):
                    raise RuntimeError(f"Unexpected artifact identity after {mode}")
                previous = proof
                if i >= 0:
                    samples[mode].append(row)
    print("mode hits/2  median/p95 ms   wall   issue   derive   replay   cache   graph+publish   standalone")
    for mode, rows in samples.items():
        metrics = ("wall", "issue", "derive", "replay", "cache", "publish_and_graph", "standalone")
        print(mode, expected[mode], *(summary([row[key] for row in rows]) for key in metrics))
    if args.json:
        args.json.write_text(json.dumps(dict(compiler=str(cc), cpu=args.cpu, warmup=args.warmup,
                                             hits=expected, samples_ns=samples), indent=2) + "\n")


if __name__ == "__main__":
    main()
