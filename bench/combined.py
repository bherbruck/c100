"""Paired freestanding combined/split transform measurements for issue #4."""
import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import random
import re
import shutil
from statistics import median
import subprocess
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
WORK = ("fib28", "sieve", "insertion", "sum", "gcds", "square")
REPS = (5, 10, 5, 100, 3, 4)
SHAPES = ("combined", "split")
UNUSED_HELPER = "u8 spare(){u8[2] pair=[4,5];return pair[1];}"


def split_program(source: str) -> str:
    """Reproduce the issue's split.py, preserving each loop body verbatim."""
    tasks = []
    for op in range(2, 7):
        tag = f"    if (op == {op}) {{"
        start = source.index(tag)
        close = source.index("\n    }", start)
        body = source[start + len(tag):close]
        arg = "slice_mut<u8> buf" if op in (2, 3) else "slice<u8> data"
        suffix = "" if op == 3 else "\n    return total;"
        tasks.append(f"i32 task{op}({arg}) {{\n    i32 total = 0;\n    usize i = 0;"
                     + body + suffix + "\n}\n")
        source = (source[:start] + tag + f" return task{op}({arg.split()[-1]}); }}"
                  + source[close + len("\n    }"):])
    return source.replace("i32 transform_main", "".join(tasks) + "i32 transform_main")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def metadata(obj):
    def output(*cmd):
        return subprocess.check_output([*cmd, obj], text=True)

    undefined = output("nm", "-u").splitlines()
    if undefined:
        raise RuntimeError(f"{obj.name} has undefined symbols {undefined}")
    sections = output("size", "-A")
    text = sum(map(int, re.findall(r"^\.text(?:\.[^\s]+)?\s+(\d+)", sections, re.M)))
    if not text:
        raise RuntimeError(f"missing executable text for {obj.name}")
    # Count static relocation sites only, excluding helper definitions
    # and metadata sections such as .eh_frame.
    calls = Counter()
    in_text = False
    for line in output("readelf", "-rW").splitlines():
        if line.startswith("Relocation section"):
            in_text = bool(re.search(r"'\.rela?\.text[.']", line))
        elif in_text:
            ref = re.search(r"R_X86_64_(?:PLT32|PC32)\s+\S+\s+((?:rt_|c100_)\w+)", line)
            if ref:
                calls[ref.group(1)] += 1
    return dict(bytes=obj.stat().st_size, text_bytes=text, nm_u=undefined,
                size_text=int(output("size").splitlines()[1].split()[0]),
                helper_sites=dict(sorted(calls.items())), sha256=sha(obj.read_bytes()))


def inputs():
    # Independent expected returns and complete buffers for the driver's
    # seed-42 byte stream. The sum includes both overwritten header bytes.
    stream = bytearray()
    state = 42
    for _ in range(100000):
        state = (1664525 * state + 1013904223) & 0xffffffff
        stream.append(state >> 24)
    sieve = bytearray(100000)
    primes = 0
    for n in range(2, len(sieve)):
        if not sieve[n]:
            primes += 1
            for multiple in range(n*n, len(sieve), n):
                sieve[multiple] = 1
    insertion = bytes(sorted(stream[2:2050]))
    gcds = sum(math.gcd(i, 100000) for i in range(1, 100001))
    rows = [stream[i:i+96] for i in range(2, 2+96*96, 96)]
    square = sum(sum(a*b for a, b in zip(row, col)) // 100 for row in rows for col in zip(*rows))
    return [(317811, b""), (primes, bytes(sieve)), (insertion[1024], insertion),
            (4+100+sum(stream[2:]), b""), (gcds, b""), (square, b"")]


def engine_sha256(compiler):
    """A standalone launcher drives a separate LLVM emitter."""
    version = subprocess.check_output([compiler, "--version"], text=True)
    if "(self-hosted," in version:
        return sha(compiler.with_name("c100-ir").read_bytes())
    return sha(compiler.read_bytes())


def build(tmp, compilers, clang, gcc, rounds, unused_helper=False):
    combined = HERE / "combined.c100"
    split = tmp / "split.c100"
    text = combined.read_text()
    extra = "\n" + UNUSED_HELPER + "\n" if unused_helper else ""
    if unused_helper:
        combined = tmp / combined.name
        combined.write_text(text + extra)
    split.write_text(split_program(text) + extra)
    jobs = {"C": [clang, "-O2", "-std=c17", "-c", HERE/"combined.c"]}
    for label, compiler in compilers.items():
        for shape, source in zip(SHAPES, (combined, split)):
            jobs[f"{label}/{shape}"] = [compiler, "build", source, "--freestanding", "--opt", "2"]
    labels = list(jobs)
    objects = {label: tmp / f"variant{i}.o" for i, label in enumerate(labels)}
    samples = {label: [] for label in labels}
    rng = random.Random(5)
    for cycle in range(rounds+1):
        for label in rng.sample(labels, len(labels)):
            obj = objects[label]
            obj.unlink(missing_ok=True)
            command = [*jobs[label], "-o", obj]
            start = time.perf_counter_ns()
            # Use blocking wait. A subprocess timeout can add polling delay.
            subprocess.run(command, check=True)
            elapsed = (time.perf_counter_ns()-start) / 1e6
            if cycle:
                samples[label].append(elapsed)
    executables, details = {}, {}
    for label, obj in objects.items():
        details[label] = dict(**metadata(obj), compile_ms=samples[label],
                              compile_median_ms=median(samples[label]), compile_p95_ms=p95(samples[label]))
        exe = obj.with_suffix("")
        flags = [] if label == "C" else ["-DC100"]
        subprocess.run([gcc, "-O2", "-no-pie", "-DREPORT_THREAD_TIME", *flags, HERE/"combined_driver.c", obj,
                        "-o", exe], check=True, timeout=30)
        executables[label] = exe
    names = [combined, split, HERE/"combined.c", HERE/"combined_driver.c"]
    return executables, details, {p.name: sha(p.read_bytes()) for p in names}


def measure(executables, rounds):
    rng = random.Random(5)
    data = {}
    for op,(name, reps, expected) in enumerate(zip(WORK, REPS, inputs()), 1):
        samples = {label: [] for label in executables}
        cpu = {label: [] for label in executables}
        for _ in range(rounds):
            for label in rng.sample(list(samples), len(samples)):
                raw = subprocess.check_output([executables[label], str(op), str(reps)], timeout=60)
                line, buf = raw.split(b"\n", 1)
                answer, ns, thread_ns = line.split()
                if (int(answer), buf) != expected:
                    raise RuntimeError(f"wrong output {label} {name}: {answer!r}, {len(buf)} bytes")
                elapsed = float(ns)/1000
                active = float(thread_ns)/1000
                if not (0 < elapsed < math.inf and 0 < active < math.inf):
                    raise RuntimeError(f"invalid measurement for {label} {name}")
                samples[label].append(elapsed)
                cpu[label].append(active)
        data[name] = dict(reps=reps, result=expected[0], output_bytes=len(expected[1]),
                          output_sha256=sha(expected[1]), times_us=samples,
                          thread_us=cpu, thread_median_us={k: median(v) for k,v in cpu.items()},
                          thread_p95_us={k: p95(v) for k,v in cpu.items()},
                          median_us={k: median(v) for k, v in samples.items()},
                          p95_us={k: p95(v) for k, v in samples.items()})
    return data


def p95(values):
    return sorted(values)[math.ceil(len(values)*0.95)-1]


def report(data):
    labels = data["labels"]
    workloads = data["workloads"]
    lines = ["# Paired dispatch measurements", "",
             f'{data["cpu_model"]}, logical CPU {data["cpu"]}, {data["system"]}.',
             f'{data["clang"]}, {data["gcc"]}.', "",
             f'{data["rounds"]} randomized round{"s" if data["rounds"] != 1 else ""} per workload with three warmups per process.',
             'Times are medians in µs per call. The p95 column uses nearest rank on process means.',
             'Ratios use medians. Every return and complete output buffer matched the independent oracle.',
             'See [method and commands](combined.md).', ""]
    if data.get("unused_helper"):
        lines.extend([f"Both C100 sources append the unused helper `{UNUSED_HELPER}`.", ""])
    for label in labels:
        lines.extend([f"## {label}", "",
                      "| Workload | C | Combined | Split | Combined p95 | Combined / split | Combined / C | Result |",
                      "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"])
        for name, item in workloads.items():
            times = item["times_us"]
            combined = times[label+"/combined"]
            c, a, b = median(times["C"]), median(combined), median(times[label+"/split"])
            lines.append(f"| {name} | {c:.3f} | {a:.3f} | {b:.3f} | {p95(combined):.3f} | "
                         f'{a/b:.2f}× | {a/c:.2f}× | {item["result"]} |')
        lines.append("")
        if all("thread_median_us" in w for w in workloads.values()):
            lines.extend([f"### {label} thread CPU time", "",
                          "These medians include both monotonic clock reads and exclude time off CPU.", "",
                          "| Workload | C | Combined | Split | Combined / split | Combined / C |",
                          "| --- | ---: | ---: | ---: | ---: | ---: |"])
            for name, item in workloads.items():
                t = item["thread_median_us"]
                c, a, b = t["C"], t[label+"/combined"], t[label+"/split"]
                lines.append(f"| {name} | {c:.3f} | {a:.3f} | {b:.3f} | {a/b:.2f}× | {a/c:.2f}× |")
            lines.append("")
    for label in labels[1:]:
        lines.extend([f"## Speedup from {labels[0]} to {label}", "",
                      "| Workload | Combined | Split |", "| --- | ---: | ---: |"])
        for name, item in workloads.items():
            times = item["times_us"]
            ratios = [median(times[labels[0]+"/"+s])/median(times[label+"/"+s]) for s in SHAPES]
            lines.append(f"| {name} | {ratios[0]:.2f}× | {ratios[1]:.2f}× |")
        lines.append("")
    lines.extend(["## Build measurements", "",
                  f'{data["compile_rounds"]} timed build{"s" if data["compile_rounds"] != 1 else ""} per object after one warmup. '
                  'All objects had empty nm -u output.',
                  "The last five columns count static text relocations.", "",
                  "| Object | Median ms | Object bytes | Text bytes | rt_enter | c100_reserve | rt_cast | rt_fail | c100_move |",
                  "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"])
    for label, obj in data["objects"].items():
        refs = obj["helper_sites"]
        counts = " | ".join(str(refs.get(k, 0)) for k in ("rt_enter", "c100_reserve", "rt_cast", "rt_fail", "c100_move"))
        lines.append(f'| {label} | {median(obj["compile_ms"]):.3f} | {obj["bytes"]} | '
                     f'{obj["text_bytes"]} | {counts} |')
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", action="append", nargs=2, metavar=("LABEL", "PATH"),
                        help="repeat to pair each compiler with both shapes, first label is baseline")
    parser.add_argument("--unused-helper", action="store_true",
                        help="append one unused array helper to both C100 sources")
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--rounds", type=int, default=11)
    parser.add_argument("--compile-rounds", type=int, default=5)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--markdown", type=Path)
    args = parser.parse_args()
    if args.rounds < 1 or args.compile_rounds < 1:
        parser.error("round counts must be positive")
    if args.cpu not in os.sched_getaffinity(0):
        parser.error("CPU is outside the allowed affinity set")
    if platform.machine() != "x86_64":
        parser.error("this reproduction counts x86-64 relocations")
    os.sched_setaffinity(0, {args.cpu})
    compilers = {}
    for label, path in args.compiler or [("current", ROOT/"build/c100")]:
        if label in compilers or not re.fullmatch(r"[a-zA-Z0-9_.-]+", label):
            parser.error("use unique compiler labels with letters, digits, dots, dashes or underscores")
        compilers[label] = Path(path).resolve(strict=True)
    clang = shutil.which(os.environ.get("C100_CLANG") or "clang")
    gcc = shutil.which("gcc")
    if not clang or not gcc:
        parser.error("C100_CLANG (or clang) and gcc are required")
    os.environ["LC_ALL"] = "C"  # GNU readelf section headings
    os.environ["C100_CLANG"] = clang

    def version(cc):
        return subprocess.check_output([cc, "--version"], text=True).splitlines()[0]

    cpuinfo = Path("/proc/cpuinfo").read_text()
    model = re.search(r"^model name\s*:\s*(.*)", cpuinfo, re.M)
    data = dict(cpu=args.cpu, cpu_model=model[1] if model else "unknown", system=platform.platform(),
                clang=version(clang), gcc=version(gcc), labels=list(compilers),
                compiler_sha256={k:sha(p.read_bytes()) for k, p in compilers.items()},
                rounds=args.rounds, compile_rounds=args.compile_rounds, warmup_calls=3, seed=5)
    if args.unused_helper:
        data["unused_helper"] = True
    with tempfile.TemporaryDirectory(prefix="paired transforms ") as work:
        executables, objects, sources = build(Path(work), compilers, clang, gcc, args.compile_rounds,
                                              args.unused_helper)
        data.update(objects=objects, source_sha256=sources, workloads=measure(executables, args.rounds))
    text = report(data)
    if args.json:
        args.json.write_text(json.dumps(data, indent=2)+"\n")
    if args.markdown:
        args.markdown.write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
