"""Measure construction and independent replay on clean and reused proofs."""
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


def measure(cc, folder, n):
    art = folder/"midpoint.cert"
    cache = folder/"cache"
    baseline = None
    rows = [[],[]]
    for i in range(n):
        # 2 and 66 deliberately compete for a slot. Each pair starts with
        # a miss. The second call rebinds the proof across a comment edit.
        source = folder/"midpoint.c100"
        body = (ROOT/"examples/midpoint.c100").read_text()
        if i%2:
            body = body.replace("/ 2","/ 66")
        for hit in (0,1):
            source.write_text("// edit\n"*hit+body)
            cmd=[cc,"prove",source,"--certify","midpoint","-o",art,
                 "--proof-cache",cache,"--json"]
            begin = time.perf_counter_ns()
            raw = subprocess.check_output(cmd,env=dict(os.environ,PATH=""),timeout=10)
            elapsed = time.perf_counter_ns()-begin
            data = json.loads(raw)
            assert data["ok"] and data["cacheHit"]==bool(hit)
            assert data["certificate"]=="checked" and len(data["checked"])==4
            assert data["replay_ns"]>0 and (data["derive_ns"]==0)==bool(hit)
            if hit:
                assert art.read_bytes()==baseline
            else:
                baseline=art.read_bytes()
            rows[hit].append((data["derive_ns"],data["replay_ns"],elapsed))
    return rows


def summary(values):
    p95=sorted(values)[math.ceil(len(values)*.95)-1]
    return f"{statistics.median(values)/1000:.1f} / {p95/1000:.1f}"


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples",type=int,default=100)
    args=parser.parse_args()
    if not 1<=args.samples<=10000:
        parser.error("expected 1 to 10000 pairs")
    cc=ROOT/"build/c100"
    with tempfile.TemporaryDirectory(prefix="c100 certificate bench ") as tmp:
        rows=measure(cc,Path(tmp),args.samples)
    version=subprocess.check_output([cc,"--version"],text=True).strip()
    print("# Proof construction and replay\n")
    print(f"Measured on `{version}`. Each cell shows median / nearest-rank p95 "
          f"in microseconds across {args.samples} pairs. Each command runs in a new process.\n")
    print("| Evidence | Derive | Replay | Whole command |")
    print("| --- | ---: | ---: | ---: |")
    for label,values in zip(("Construct","Reuse"),rows):
        print(f"| {label} | "+" | ".join(summary(col) for col in zip(*values))+" |")
    print("\nThe input alternates between divisors 2 and 66 in the "
          "[midpoint example](../examples/midpoint.c100). They map to the same slot. "
          "The first command constructs and checks evidence. The second adds a comment "
          "and requires a cache hit and identical certificate bytes. Derivation and "
          "replay include loading the corresponding C100 tool. Whole command time "
          "also includes process startup, ordinary verification, cache I/O and durable "
          "artifact writes. The fixed five-row derivation is small. Filesystem overhead "
          "can dominate the saving. No guards are removed.\n")
    print(f"Run `python3 bench/certificate.py --samples {args.samples}` from the source root.")


if __name__=="__main__":
    main()
