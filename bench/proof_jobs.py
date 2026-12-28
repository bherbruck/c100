"""Compare live reload with prepare/call/commit on identical proof requirements."""
import argparse
import json
import math
from pathlib import Path
import select
import statistics
import subprocess
import tempfile
import time

from proof_sets import ENV, ROOT, TEMPLATE


def measure(cc, folder, warmup, samples, derive):
    src = folder / "parts.c100"
    base = "module parts;\n" + "".join(TEMPLATE.format(n=i, d=i+2) for i in range(16))

    def save(value):
        src.write_text(base + f"i32 probe(){{return {value};}}\n")

    save(0)
    flags = []
    for i in range(16):
        name = f"part{i}"
        if derive:
            flags.extend(["--derive-cert", name])
            continue
        proof = folder / name
        subprocess.check_output([cc, "prove", src, "--certify", name, "-o", proof, "--json"],
                                env=ENV, timeout=15)
        flags.extend(["--require-cert", name, proof])
    rows = []
    with subprocess.Popen([cc, "live", src, *flags], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          env=ENV) as proc:
        def request(command=None):
            if command:
                proc.stdin.write(command.encode() + b"\n")
                proc.stdin.flush()
            if not select.select([proc.stdout], [], [], 15)[0]:
                raise TimeoutError(command)
            reply = json.loads(proc.stdout.readline())
            assert reply["ok"], reply
            return reply

        def check(r, revision):
            assert r["revision"] == revision and len(r["activeCertificates"]) == 16
            assert all((p.get("evidence") == "derived") == derive for p in r["activeCertificates"])
            assert all(p["status"] == "checked" and p["revision"] == revision
                       for p in r["activeCertificates"])

        try:
            rev = 1
            check(request(), rev)
            handle = request("handle probe")["handle"]
            for i in range(warmup + samples):
                row = {}
                for staged in ((False, True) if i % 2 else (True, False)):
                    save(rev)
                    begin = time.perf_counter_ns()
                    if staged:
                        prep = request(f"prepare {rev}")
                        old = request(f"call {handle}")
                        row["old_ns"] = time.perf_counter_ns() - begin
                        check(prep, rev)
                        assert old["revision"] == rev and old["value"] == rev - 1
                        job = prep["proofJob"]
                        before = time.monotonic()
                        while job["state"] == "running":
                            if time.monotonic() - before > 10:
                                raise TimeoutError("proof job")
                            job = request("status")["proofJob"]
                        assert job["state"] == "checked" and job["base"] == rev
                        published = request(f"commit {job['ticket']}")
                    else:
                        published = request(f"reload {rev}")
                    call = request(f"call {handle}")
                    row["staged_ns" if staged else "reload_ns"] = time.perf_counter_ns() - begin
                    check(published, rev + 1)
                    assert published["semantic_checked"] == 1 and published["reused"] == 16
                    assert call["revision"] == rev + 1 and call["value"] == rev
                    rev += 1
                if i >= warmup:
                    rows.append(row)
            proc.stdin.write(b"quit\n")
            proc.stdin.flush()
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "build/c100")
    parser.add_argument("--samples", type=int, default=100)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--derive", action="store_true", help="construct and replay all 16 proofs")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if not __debug__ or not 1 <= args.samples <= 1000 or not 0 <= args.warmup <= 100:
        parser.error("use assertions, 1..1000 samples and 0..100 warm-ups")
    with tempfile.TemporaryDirectory(prefix="staged proof ") as temp:
        rows = measure(args.compiler.resolve(), Path(temp), args.warmup, args.samples, args.derive)
    for key in ("reload_ns", "old_ns", "staged_ns"):
        ms = sorted(r[key] / 1e6 for r in rows)
        print(f"{key} median {statistics.median(ms):.3f} ms, p95 {ms[math.ceil(.95*len(ms))-1]:.3f} ms")
    if args.json:
        args.json.write_text(json.dumps(rows, indent=2) + "\n")
