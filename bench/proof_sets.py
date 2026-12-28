"""Time required replay as the number of independent selected functions grows."""
import argparse
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
ENV = dict(os.environ, PATH="")
TEMPLATE = """#pure u32 part{n}(u32 a,u32 b)
    #requires(a<=b)
    #ensures(a<=result && result<=b) {{
    return a+(b-a)/{d};
}}
"""


def time_check(cc, source, args, count):
    start = time.perf_counter_ns()
    raw = subprocess.check_output([cc, "check", source, "--json", *args[:count*3]],
                                  env=ENV, timeout=15)
    end = time.perf_counter_ns()
    reply = json.loads(raw)
    assert reply["ok"] and reply["certificate"] == "checked", reply
    if count == 1:
        assert reply["function"] == "part0"
    else:
        assert reply["certificates"] == [
            dict(function=f"part{i}", status="checked") for i in range(count)]
    return (end-start)/1e6


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT/"build/c100")
    parser.add_argument("--samples", type=int, default=40)
    parser.add_argument("--json", type=Path)
    options = parser.parse_args()
    if not 1 <= options.samples <= 1000:
        parser.error("expected 1 to 1000 samples")
    with tempfile.TemporaryDirectory(prefix="proof sets ") as tmp:
        src = Path(tmp)/"parts.c100"
        src.write_text("module parts;\n" + "".join(TEMPLATE.format(n=i,d=i+2) for i in range(16)))
        flags = []
        for i in range(16):
            name = f"part{i}"
            proof = Path(tmp)/name
            subprocess.check_output([options.compiler, "prove", src, "--certify", name,
                                     "-o", proof, "--json"], env=ENV, timeout=15)
            flags.extend(["--require-cert", name, proof])
        results = {k: [] for k in (1,2,8,16)}
        for round_no in range(options.samples+2):
            for k in (list(results) if round_no % 2 else reversed(results)):
                ms = time_check(options.compiler, src, flags, k)
                if round_no >= 2:
                    results[k].append(ms)
    for k, row in results.items():
        p95 = sorted(row)[math.ceil(.95*len(row))-1]
        print(f"{k} proofs, median {statistics.median(row):.3f} ms, p95 {p95:.3f} ms")
    if options.json:
        options.json.write_text(json.dumps(results, indent=2)+"\n")


if __name__ == "__main__":
    main()
