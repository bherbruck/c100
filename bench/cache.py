"""Measure independent release builds against a private native executable cache."""
import argparse
import hashlib
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import tempfile
from time import perf_counter_ns

from edits import ROOT, distribution, table, version

PROGRAMS = (("examples/json_tokens.c100", 0), ("tools/discover.c100", 1))
PHASES = ("Empty cache", "Hit", "Edited miss", "Restored hit")


def records(cache, standalone):
    # A fresh compilation publishes a new record by rename. A hit leaves
    # the existing record untouched. Observe both without wrapping Clang.
    result = {}
    for file in cache.rglob("c100-native-*" if standalone else "*.bin"):
        info = file.stat()
        result[file.name] = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)
    return result


def trial(cc, name, original, status, standalone=False):
    before = f"    return {status};\n}}".encode()
    if original.count(before) != 1:
        raise ValueError(f"Expected one final return of {status} in {name}")
    edited = original.replace(before, b"    return 42;\n}")
    times = []
    with tempfile.TemporaryDirectory(prefix="c100-cache-") as tmp:
        work = Path(tmp)
        src = work / Path(name).name
        cache = work / "cache"
        previous = {}
        for i, phase in enumerate(PHASES):
            if i != 1:
                src.write_bytes(edited if i == 2 else original)
            dest = work / f"program-{i}"
            cmd = [cc, "build", src, "--opt", "2", "--cache", cache, "-o", dest]
            start = perf_counter_ns()
            build = subprocess.run(cmd, cwd=work, capture_output=True, timeout=90)
            elapsed = perf_counter_ns() - start
            if build.returncode:
                raise RuntimeError((cmd, build.returncode, build.stdout, build.stderr))
            times.append(elapsed)

            current = records(cache, standalone)
            expected_count = 1 if i < 2 else 2
            if len(current) != expected_count or not previous.items() <= current.items():
                raise RuntimeError((name, phase, "Unexpected cache update", previous, current))
            previous = current
            binary = dest.read_bytes()
            if i == 0:
                reference = binary
                record_size = next(iter(current.values()))[-1]
            elif i == 2:
                if binary == reference:
                    raise RuntimeError((name, phase, "Edit reused old executable bytes"))
            elif binary != reference:
                raise RuntimeError((name, phase, "Cache hit changed executable bytes"))
            run = subprocess.run([dest], cwd=work, capture_output=True, timeout=15)
            result = run.returncode, run.stdout, run.stderr
            if result != (42 if i == 2 else status, b"", b""):
                raise RuntimeError((name, phase, result))
        if standalone:
            dest = work / "uncached"
            start = perf_counter_ns()
            subprocess.run([cc, "build", src, "--opt", "2", "-o", dest], cwd=work,
                           check=True, capture_output=True, timeout=90)
            times.append(perf_counter_ns() - start)
            if dest.read_bytes() != reference:
                raise RuntimeError("Cached executable differs from ordinary build")
    return times, len(reference), record_size


def benchmark(cc, root, name, status, warmup, samples, standalone=False):
    source = (root / name).read_bytes()
    results = []
    for index in range(warmup + samples):
        times, size, record = trial(cc, name, source, status, standalone)
        if index >= warmup:
            results.append(times)
    columns = list(zip(*results))
    ratio = median(columns[0]) / median(columns[1])
    return [f"`{name}`", *map(distribution, columns), f"{ratio:.2f}×", size, record]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--standalone", action="store_true", help="use an installed direct compiler")
    parser.add_argument("--compiler", type=Path, default=ROOT / "build/c100")
    parser.add_argument("--source-root", type=Path, default=ROOT)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--samples", type=int, default=20)
    args = parser.parse_args()
    if args.samples < 1 or args.warmup < 0:
        parser.error("expected positive samples and nonnegative warmups")
    cc = args.compiler.resolve(strict=True)
    clang = os.environ.get("C100_CLANG") or "clang"
    cpu = next((line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                if line.startswith("model name")), platform.machine())
    def identify():
        if args.standalone:
            digest = hashlib.sha256()
            for tool in (cc, cc.with_name("c100-plan"), cc.with_name("c100-ir")):
                digest.update(tool.read_bytes())
            return digest.hexdigest(), version(cc, "toolchain")
        return version(cc, "--version"), version(clang, "--version")

    compiler, backend = identify()
    rows = [benchmark(cc, args.source_root, name, status, args.warmup, args.samples, args.standalone)
            for name, status in PROGRAMS]
    if (compiler, backend) != identify():
        raise RuntimeError("Compiler version changed during benchmark")

    print("# Native executable cache measurements\n")
    print(f"{cpu}, {platform.system()} {platform.machine()}, Python {platform.python_version()}.")
    print(f"{compiler}, {backend}, `--opt 2 --cache DIR`.")
    print(f"Each program uses {args.warmup} warm-up and {args.samples} measured trials "
          f"for each phase.\n")
    print("Build times are median / nearest-rank p95 in milliseconds. The ratio divides "
          "the empty-cache median by the first-hit median. Sizes refer to the original program.\n")
    phases = (*PHASES, "Uncached") if args.standalone else PHASES
    table(["Input", *phases, "Cold / hit", "ELF bytes", "Record bytes"], rows)
    if args.standalone:
        print("\nEach trial ends with an uncached build on the restored source. "
              "Its executable must match the cold and warm outputs byte for byte. "
              "The compiler identifier hashes the launcher, planner and compiler in that order.")
    native = "LLVM optimization, code generation and linking" if args.standalone else "Clang and linking"
    print("\nEach trial starts with a fresh cache directory. Each build starts a separate "
          "compiler process and writes a new executable path. Timings include startup, "
          f"checking, LLVM IR generation, cache access and publication, plus {native} "
          "on misses. The benchmark leaves the OS page cache in place.\n")
    print("The JSON example validates a document and checks its token stream. The discovery "
          "tool uses its ordinary stub implementations without a host bridge. Their expected "
          "exit statuses are 0 and 1 respectively. Editing the final return changes each "
          "status to 42, then restoring the original source restores its previous status.\n")
    print("Source writes, record inspection, byte comparisons and execution are outside the "
          "timed interval. Both hits must match the original executable byte for byte. The "
          "edit must produce different bytes and add a second record. Existing records must "
          "retain their identities, sizes and modification times. Every run must match the "
          "expected exit status and have empty stdout and stderr.")


if __name__ == "__main__":
    main()
