"""Time atomic save through a checked CLI result or diagnostic on shared sessions."""
import argparse
import json
import math
import os
from pathlib import Path
from statistics import median
import subprocess
import tempfile
from time import perf_counter_ns

from tool_sessions import ROOT, expect, require, save, server


def measure(cc, folder, relative, watch, args):
    src = folder / Path(relative).name
    base = (ROOT / relative).read_bytes()
    proof = src.name == "midpoint.c100"
    if proof:
        marker, edit, broken = b"a + (b - a) / 2", b"a + (b - a) / 3", b"a"
        name, inputs, answers = "midpoint", (40, 46), (43, 42)
    else:
        marker, edit, broken = b"48 <= c && c <= 57", b"49 <= c && c <= 57", b"true <= c"
        name, inputs, answers = "digit", (48,), (1, 0)
    require(base.count(marker) == 1, relative)
    variants = base, base.replace(marker, edit)
    invalid = base.replace(marker, broken)
    save(src, invalid)
    check = subprocess.run([cc, "check", src.name, "--json"], cwd=folder, stdout=subprocess.PIPE,
                           timeout=30)
    require(check.returncode == (0 if proof else 1), check)
    diagnostics = json.loads(check.stdout)["diagnostics"]
    for text, expected in zip(variants, answers):
        save(src, text)
        clean = subprocess.check_output([cc, "eval", src.name, name, *map(str, inputs)],
                                        cwd=folder, timeout=30)
        require(clean == f"{expected}\n".encode(), clean)
    save(src, base)
    flags = ["--watch"] if watch else []
    if proof:
        flags.extend(["--derive-cert", name])
    if args.llvm_lib:
        flags.extend(["--llvm-lib", str(args.llvm_lib.resolve(strict=True))])
    rows = []
    with server(cc, src, bool(args.llvm_lib), flags=flags) as (first, client, _):
        expect(first, revision=1, ok=True)
        slot = client("handle", name)["handle"]
        total = first["semantic_checked"]
        attempt = revision = 1

        def publish(data, state):
            nonlocal attempt
            start = save(src, data)
            if watch:
                while True:
                    reply = client("update")
                    event = reply["watch"]
                    if event["attempt"] > attempt and event["state"] in ("active", "rejected"):
                        require(event["state"] == state, reply)
                        attempt = event["attempt"]
                        break
                    require(perf_counter_ns() - start < 30_000_000_000, reply)
            else:
                reply = client("reload", revision)
            return reply, start, (perf_counter_ns() - start) / 1e6

        for i in range(args.samples + args.warmup):
            rejected, _, diagnostic = publish(invalid, "rejected")
            expect(rejected, ok=False, revision=revision, diagnostics=diagnostics,
                   error="certificate rejected" if proof else "rejected")
            expect(client("call", slot, *inputs), ok=True, revision=revision, value=answers[i % 2])
            update, start, publication = publish(variants[1 - i % 2], "active")
            call = client("call", slot, *inputs)
            elapsed = (perf_counter_ns() - start) / 1e6
            revision += 1
            expect(update, ok=True, revision=revision, diagnostics=[], semantic_checked=1,
                   semantic_reused=total-1, reused=total-1)
            if proof:
                cert = update["activeCertificate"]
                require(cert["revision"] == revision and cert["status"] == "checked"
                        and cert["evidence"] == "derived", cert)
            if args.llvm_lib:
                expect(update, native_emitted=1, native_full=False)
            expect(call, ok=True, revision=revision, value=answers[1 - i % 2])
            if i >= args.warmup:
                rows.append(dict(diagnostic_ms=diagnostic, publication_ms=publication, call_ms=elapsed,
                                 revision=revision))
    return dict(source=relative, watch=watch, functions=total, samples=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "build/c100")
    parser.add_argument("--cpu", type=int)
    parser.add_argument("--llvm-lib", type=Path)
    parser.add_argument("--samples", type=int, default=30)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if args.samples < 1 or args.warmup < 0:
        parser.error("need positive samples and nonnegative warmup")
    if args.cpu is not None:
        os.sched_setaffinity(0, [args.cpu])
    cc = args.compiler.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="session edits ") as out:
        results = [measure(cc, Path(out), src, mode, args)
                   for src in ("compiler/seed.c100", "examples/midpoint.c100") for mode in (False, True)]
    print("source mode functions diagnostic_ms publication_ms call_ms p95_call_ms")
    for row in results:
        samples = row["samples"]
        times = [median(r[key] for r in samples)
                 for key in ("diagnostic_ms", "publication_ms", "call_ms")]
        p95 = sorted(r["call_ms"] for r in samples)[math.ceil(.95 * len(samples))-1]
        print(row["source"], "watch" if row["watch"] else "reload", row["functions"],
              *(f"{x:.3f}" for x in [*times, p95]))
    if args.json:
        args.json.write_text(json.dumps(dict(compiler=str(cc), cpu=args.cpu, warmup=args.warmup,
                                             llvm=str(args.llvm_lib) if args.llvm_lib else None,
                                             results=results), indent=2) + "\n")
