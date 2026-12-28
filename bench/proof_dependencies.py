"""Time cold, warm and partially invalidated imported proofs in fresh processes."""
import argparse
import json
import math
import os
from pathlib import Path
from statistics import median
import subprocess
import tempfile
from time import perf_counter_ns


def module(file, imports, name, expr):
    public = "" if name == "range" else "pub "
    file.write_text(f"module {file.stem};\n{imports}{public}#pure u32 {name}(u32 a,u32 b) "
                    f"#requires(a<=b) #ensures(a<=result&&result<=b) {{return {expr};}}\n")


def sample(root, cache, expected):
    src, art = root/"app.c100", root/"proof"
    cmd = [args.compiler, "prove", src, "--certify", "range", "-o", art,
           "--proof-cache", cache, "--json"]
    start = perf_counter_ns()
    out = subprocess.check_output(cmd, env=env, timeout=30)
    elapsed = perf_counter_ns() - start
    obj = json.loads(out)
    hits = [d["function"] for d in obj["dependencies"] if d["cacheHit"]]
    if (not obj["ok"] or obj["lemmas"] != 4 or obj["lemmaHits"] != expected or
            obj["cacheHit"] != (expected == 4) or hits != ["fixed", "between", "prefix"][:expected]):
        raise RuntimeError(obj)
    subprocess.run([args.compiler, "replay-proof", src, "range", art], check=True,
                   env=env, stdout=subprocess.DEVNULL, timeout=30)
    return dict(wall=elapsed, derive=obj["derive_ns"], replay=obj["replay_ns"])


def summary(ns):
    return [round(t / 1e6, 4) for t in (median(ns), sorted(ns)[math.ceil(.95*len(ns))-1])]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--compiler", default="build/c100", type=Path)
    p.add_argument("--cpu", type=int)
    p.add_argument("--samples", type=int, default=40)
    p.add_argument("--warmup", type=int, default=4)
    p.add_argument("--json", type=Path)
    args = p.parse_args()
    if args.samples <= 0 or args.warmup < 0:
        p.error("expected samples > 0 and warmup >= 0")
    if args.cpu is not None:
        os.sched_setaffinity(0, {args.cpu})
    env = dict(os.environ, PATH="")
    results = {mode: [] for mode in ["empty", "warm", "edit"]}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        module(root/"side.c100", "", "fixed", "a+(b-a)/5")
        module(root/"middle.c100", "import mathbase;\n", "prefix",
               "mathbase.between(a,mathbase.between(a,b))")
        module(root/"app.c100", "import middle;\nimport side;\n", "range",
               "middle.prefix(side.fixed(a,b),b)")
        for i in range(-args.warmup, args.samples):
            for mode, divisor, hits in [("empty", 2, 0), ("warm", 2, 4), ("edit", 3, 1)]:
                module(root/"mathbase.c100", "", "between", f"a+(b-a)/{divisor}")
                data = sample(root, root/f"cache{i}", hits)
                if i >= 0:
                    results[mode].append(data)
    print("mode   median/p95 ms   wall   derive   replay")
    for mode, samples in results.items():
        print(mode, *(summary([s[key] for s in samples]) for key in samples[0]))
    if args.json:
        args.json.write_text(json.dumps(dict(cpu=args.cpu, warmup=args.warmup,
                                             samples_ns=results), indent=2) + "\n")
