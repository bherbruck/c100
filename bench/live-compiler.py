"""Paired direct live edits of the complete compiler's digit predicate."""
import argparse
import hashlib
import json
from pathlib import Path
import random
import statistics
import subprocess
import tempfile
import time


def exchange(process, command=None):
    if command:
        process.stdin.write((command+"\n").encode())
        process.stdin.flush()
    return json.loads(process.stdout.readline())


def measure(path, original, rounds, reuse=False):
    plain = original.read_bytes()
    changed = plain.replace(b"48 <= c", b"49 <= c", 1)
    assert plain != changed and plain.count(b"48 <= c") == 1
    counts = {}
    samples = {key: [] for key in path}
    order = list(path)
    shuffle = random.Random(75)
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp)/"compiler.c100"
        source.write_bytes(plain)
        servers = {}
        try:
            for key, binary in path.items():
                child = subprocess.Popen([binary,"--live",source], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, env={"PATH":""})
                servers[key] = child
                info = exchange(child)
                assert info["ok"] and info["semantic_checked"] > 1000
                count = info["semantic_checked"]
                assert exchange(child,"call digit 48")["value"] == 1
            for rev in range(1,rounds+3):
                source.write_bytes(changed if rev%2 else plain)
                shuffle.shuffle(order)
                for key in order:
                    child = servers[key]
                    begin = time.monotonic_ns()
                    info = exchange(child,f"reload {rev}")
                    result = exchange(child,"call digit 48")
                    elapsed = time.monotonic_ns()-begin
                    assert info["ok"] and info["revision"] == rev+1
                    checks = (info["semantic_checked"],info["semantic_reused"])
                    assert sum(checks)==count and counts.setdefault(key,checks)==checks
                    if reuse and key=="after":
                        assert checks[1]>0 and checks[0]>0
                    else:
                        assert checks==(count,0)
                    assert result["value"] == 1-rev%2
                    if rev>2:
                        samples[key].append(elapsed/1e6)
            source.write_bytes(plain.replace(b"48 <= c",b"xx <= c",1))
            for child in servers.values():
                bad = exchange(child,f"reload {rounds+3}")
                assert not bad["ok"] and bad["diagnostics"][0]["code"]=="E0301"
                assert exchange(child,"call digit 48")["value"] == 1-rounds%2
                child.stdin.write(b"quit\n")
                child.stdin.flush()
                assert child.wait(timeout=5) == 0
        finally:
            for child in servers.values():
                if child.poll() is None:
                    child.kill()
                    child.wait()
    rows = {key:dict(checked=counts[key][0], reused=counts[key][1],
                     median_ms=statistics.median(v),p95_ms=sorted(v)[(95*rounds-1)//100],
                     sha256=hashlib.sha256(path[key].read_bytes()).hexdigest(),samples_ms=v)
            for key,v in samples.items()}
    return dict(functions=count,source_bytes=len(plain),sha256=hashlib.sha256(plain).hexdigest(),
                rounds=rounds,results=rows)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("before",type=Path)
    parser.add_argument("after",type=Path)
    parser.add_argument("source",type=Path)
    parser.add_argument("--rounds",type=int,default=21)
    parser.add_argument("--reuse",action="store_true",help="require body reuse in the second compiler")
    args=parser.parse_args()
    if args.rounds<1:
        parser.error("positive rounds required")
    print(json.dumps(measure(dict(before=args.before.resolve(),after=args.after.resolve()),
                             args.source,args.rounds,args.reuse),indent=2))
