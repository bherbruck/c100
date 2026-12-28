"""Native cold publication and single-function live patches, measured on Linux."""
import argparse
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import tempfile
from time import perf_counter_ns

from edits import ROOT, SEED, distribution, program, round_trip, stop, table, version


def require(reply, **fields):
    if not reply["ok"] or any(reply.get(key) != value for key, value in fields.items()):
        raise RuntimeError((fields, reply))


def measure(cc, src, size, args):
    variant = program(size)
    src.write_bytes(variant(0))
    before = perf_counter_ns()
    cmd = [cc, "live", src, "--native"]
    if args.llvm_lib:
        cmd.extend(["--llvm-lib", args.llvm_lib])
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        ready = json.loads(proc.stdout.readline())
        cold = perf_counter_ns() - before
        require(ready, revision=1, native_emitted=size, native_images=1,
                native_backend="llvm" if args.llvm_lib else "clang")
        handle = round_trip(proc, "handle main")["handle"]
        require(round_trip(proc, f"call {handle}"), revision=1, value=0)
        published, called, replies = [], [], []
        for value in range(1, args.warmup + args.samples + 1):
            src.write_bytes(variant(value))
            before = perf_counter_ns()
            reply = round_trip(proc, f"reload {value}")
            loaded = perf_counter_ns()
            leaf = round_trip(proc, "call leaf")
            finished = perf_counter_ns()
            require(reply, revision=value+1, native_emitted=1, native_images=2)
            require(leaf, revision=value+1, value=value)
            require(round_trip(proc, f"call {handle}"), revision=value+1, value=value)
            if value > args.warmup:
                published.append(loaded-before)
                called.append(finished-before)
                replies.append(reply)
        status = Path(f"/proc/{proc.pid}/status").read_text()
        peak = next(line.split()[1] for line in status.splitlines() if line.startswith("VmHWM:"))
    finally:
        stop(proc)
    times = [size, f"{cold/1e6:.3f}", distribution(published), distribution(called), peak]
    counters = [size]
    for key in ("syntax_reused", "semantic_reused", "semantic_checked", "reused",
                "proof_reused", "native_emitted", "native_images"):
        values = [r[key] for r in replies]
        lo, hi = min(values), max(values)
        counters.append(str(lo) if lo == hi else f"{lo}–{hi}")
    return times, counters


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--compiler", type=Path, default=ROOT / "build/c100")
    parser.add_argument("--sizes", type=int, nargs="+", default=[100, 1000, 10000])
    parser.add_argument("--samples", type=int, default=10)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--llvm-lib", type=Path, help="absolute LLVM shared library for native sessions")
    args = parser.parse_args()
    if args.llvm_lib:
        args.llvm_lib = args.llvm_lib.resolve(strict=True)
    option = f" --llvm-lib {shlex.quote(str(args.llvm_lib))}" if args.llvm_lib else ""
    if min(args.sizes) < 10 or args.samples < 1 or args.warmup < 0:
        parser.error("expected at least ten functions, positive samples and nonnegative warmup")
    times, counters = [], []
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as directory:
        cc = Path(directory) / "c100"
        shutil.copy2(args.compiler, cc)
        shutil.copy2(args.compiler.parent / "shared.o", directory)
        for size in args.sizes:
            timing, counts = measure(cc, Path(directory) / "bench.c100", size, args)
            times.append(timing)
            counters.append(counts)
    print("# Native live patches\n")
    print("The cold sample times one new `live --native` process through its first "
          "successful publication, including compilation of every function. Each warm edit "
          "changes a single return literal in `leaf` and recompiles just that function.\n")
    print(f"Warm cells show median / nearest-rank p95 wall time in milliseconds for "
          f"{args.samples} edits after {args.warmup} warm-ups at each size.")
    if args.samples == 10:
        print("With ten samples the p95 is the maximum.")
    print("Peak memory covers the live process.\n")
    table(["Functions", "Cold ms", "Warm publication ms", "Through first call ms", "Peak KiB"], times)
    print("\nTiming starts after the source write, immediately before sending the reload "
          "request. Publication includes checking, LLVM emission, object generation, linking "
          "and loading. First call includes publication and one `call leaf` response.\n")
    print("Every edit must publish one new function, keep two images and return the new "
          "value. Outside the timed interval, a handle saved before the first edit calls "
          "`main` through up to 400 unchanged callers and must see the same value. "
          "Counters show the observed range for measured edits.\n")
    table(["Functions", "Syntax reused", "Semantic reused", "Semantic checked", "IR reused",
           "Proofs reused", "Native emitted", "Images"], counters)
    print("\nThe [seeded generator](edits.py) also includes one record declaration, explaining "
          "why the syntax count can equal the total number of functions.\n")
    cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    flags = os.environ.get("CFLAGS") or "-O2 -g"
    clang = os.environ.get("C100_CLANG") or "clang"
    print("## Reproduction\n")
    print(f"{cpu}, {platform.system()} {platform.machine()}.")
    print(f"Python {platform.python_version()}, seed {SEED}.")
    print(f"Host compiler {version(os.environ.get('CC') or 'cc', '--version')} with `{flags}`.")
    if args.llvm_lib:
        print(f"Native backend `{args.llvm_lib}` and {version('ld','--version')} with `-O0`.\n")
    else:
        print(f"Native backend {version(clang, '--version')} with `-O0`.\n")
    print(f"    make -B CFLAGS='{flags}' all")
    print(f"    CFLAGS='{flags}' python3 bench/patch.py --warmup {args.warmup} --samples "
          f"{args.samples} --sizes {' '.join(map(str, args.sizes))}{option}")


if __name__ == "__main__":
    main()
