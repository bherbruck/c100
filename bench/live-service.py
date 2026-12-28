"""Compare direct live service edits through the first checked call."""
import argparse
import hashlib
import json
from pathlib import Path
import random
import statistics
import subprocess
import tempfile
import time


def benchmark(compilers, n, rounds):
    with tempfile.TemporaryDirectory(prefix="edit ") as tmp:
        source = Path(tmp)/"session.c100"
        half = n//2
        head = "module demo;\n" + "".join(
            f"i32 f{i}(i32 x){{i32 y=x+{i};if(y>10000){{return y-1;}}return y+2;}}\n"
            for i in range(half))
        tail = "".join(
            f"i32 f{i}(i32 x){{return f{i-half}(x)+f{half}(x);}}\n"
            for i in range(half+1,n))

        def replace(i):
            source.write_text(head+f"i32 f{half}(i32 x){{return x+{i};}}\n"+tail)

        replace(0)
        procs = {}
        samples = {key: [] for key in compilers}
        shuffle = random.Random(68)

        def query(p, cmd):
            p.stdin.write((cmd+"\n").encode())
            p.stdin.flush()
            return json.loads(p.stdout.readline())

        try:
            for key, path in compilers.items():
                proc = subprocess.Popen([path,"--live",source], env={"PATH":""},
                                        stdin=subprocess.PIPE,stdout=subprocess.PIPE)
                procs[key] = proc
                assert json.loads(proc.stdout.readline())["semantic_checked"] == n
            order = list(procs)
            for rev in range(1,rounds+4):
                replace(rev)
                shuffle.shuffle(order)
                for key in order:
                    p = procs[key]
                    start = time.perf_counter_ns()
                    info = query(p, f"reload {rev}")
                    value = query(p, f"call f{half+1} 10")
                    elapsed = time.perf_counter_ns()-start
                    assert info["ok"] and info["revision"] == rev+1, info
                    assert value["value"] == 23+rev, value
                    if key == "after":
                        assert info["semantic_checked"] == 1 and info["reused"] == n-1, info
                    if rev > 3:
                        samples[key].append(elapsed/1e6)
        finally:
            for proc in procs.values():
                if proc.poll() is None:
                    proc.stdin.write(b"quit\n")
                    proc.stdin.flush()
                    assert proc.wait(timeout=5) == 0
        return {key: dict(median_ms=statistics.median(v), p95_ms=sorted(v)[(95*rounds-1)//100],
                          elapsed_ms=v) for key,v in samples.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before",required=True,type=Path)
    parser.add_argument("--after",required=True,type=Path)
    parser.add_argument("--rounds",type=int,default=31)
    parser.add_argument("--sizes",type=int,nargs="+",default=[100,1000,3000])
    args = parser.parse_args()
    paths = dict(before=args.before.resolve(), after=args.after.resolve())
    print(json.dumps(dict(sha256={k:hashlib.sha256(v.read_bytes()).hexdigest() for k,v in paths.items()},
                          cases={n:benchmark(paths,n,args.rounds) for n in args.sizes}),indent=2))
