"""Time checked standalone function bodies through a test-only LLVM bridge."""
import argparse
from array import array
import ctypes as ct
import json
import math
import os
from pathlib import Path
import platform
import random
import re
import resource
from statistics import median
import subprocess
import tempfile
import time

from combined import HERE, WORK, inputs, sha, split_program


BRIDGE = b"""
define i32 @bench(ptr %src, i64 %n, ptr %dst, i64 %m) {
  %a = insertvalue {ptr, i64} poison, ptr %src, 0
  %b = insertvalue {ptr, i64} %a, i64 %n, 1
  %c = insertvalue {ptr, i64} poison, ptr %dst, 0
  %d = insertvalue {ptr, i64} %c, i64 %m, 1
  %v = call i32 SYMBOL(i32 0, {ptr, i64} %b, {ptr, i64} %d)
  ret i32 %v
}
"""
SIGNATURE = (rb"^define internal i32 (@f\d+)\(i32 %depth,"
             rb' \{ ptr, i64 \} %p\d+, \{ ptr, i64 \} %p\d+\)(?: "no-builtins")? \{$')


def kernel_cases():
    # Exactly kernels.py's source byte sequence. Compute the expected
    # answer and the complete destination independently of either backend.
    rng = random.Random(3100)
    unsorted = rng.randbytes(2048)
    values = rng.randbytes(100000)
    matrix = rng.randbytes(96*96)
    rows = [matrix[i:i+96] for i in range(0, len(matrix), 96)]
    square = sum(sum(x*y for x, y in zip(a, b)) % 65536 for a in rows for b in zip(*rows))
    flags = bytearray(b"\0\0" + b"\1"*99998)
    for i in range(2, math.isqrt(len(flags))+1):
        if flags[i]:
            for j in range(i*i, len(flags), i):
                flags[j] = 0
    ordered = bytes(sorted(unsorted))
    total = sum(math.gcd(i, 100000) for i in range(1, 100001))
    return [(b"\x00\x1c", b"", 317811, b""),
            (b"\1", b"\xa5"*100000, sum(flags), bytes(flags)),
            (b"\2", unsorted, ordered[1024], ordered),
            (b"\3"+values, b"", sum(values), b""),
            (b"\4", b"", total, b""),
            (b"\5"+matrix, b"", square, b"")]


def combined_cases():
    # combined_driver.c seeds each operation separately. Insertion
    # consumes two bytes before it initializes the destination.
    state = 42
    stream = bytearray()
    for _ in range(100000):
        state = (1664525*state + 1013904223) & 0xffffffff
        stream.append(state >> 24)
    cases = []
    for op, (answer, output) in enumerate(inputs(), 1):
        size = {4: 100000, 6: 2+96*96}.get(op, 2)
        data = stream[:size]
        data[:2] = bytes([op, {1: 28, 6: 96}.get(op, 100)])
        initial = stream[2:2050] if op == 3 else bytes(len(output))
        cases.append((bytes(data), bytes(initial), answer, output))
    return cases


def run(*cmd, data=None):
    return subprocess.run(cmd, input=data, stdout=subprocess.PIPE, check=True).stdout


def cpu_ns():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return round((usage.ru_utime + usage.ru_stime)*1e9)


def timed(samples, stage, *cmd, data=None):
    cpu = cpu_ns()
    start = time.perf_counter_ns()
    result = run(*cmd, data=data)
    samples[stage] = dict(wall_ns=time.perf_counter_ns()-start, child_cpu_ns=cpu_ns()-cpu)
    return result


def instrument(module):
    # No rewritten loads, guard substitutions, noalias promises or
    # prevalidated lengths in the module supplied to the optimizer.
    names = re.findall(SIGNATURE, module, re.M)
    if len(names) != 1:
        raise ValueError(f"Expected a unique two-slice transform, got {names!r}")
    return module + BRIDGE.replace(b"SYMBOL", names[0])


def inspect_ir(module):
    reports = re.findall(rb"\bcall\b.*?@report\(i1 (\S+),", module)
    return dict(bytes=len(module), sha256=sha(module), report_calls=len(reports),
                report_true_calls=reports.count(b"true"),
                guard_calls=len(re.findall(rb"\bcall\b.*?@guard\(", module)),
                stack_saves=len(re.findall(rb"\bcall\b.*?@llvm.stacksave", module)),
                overflow_sites=len(re.findall(rb"\bcall\b.*?\.with\.overflow", module)))


def build(folder, args, tools, rng):
    combined = (HERE/"combined.c100").read_text()
    sources = dict(kernels=(HERE/"kernels.c100").read_text(),
                   combined=combined, split=split_program(combined))
    # The compiler marks its private slice layout in the generated module.
    # Pairing is optional so historical compilers remain measurable.
    modes = ("llc", "opt")
    if args.packed_stream:
        modes += ("packed-llc", "packed-opt")
    variants = ["kernels/C", "combined/C"] + [
        f"{shape}/{mode}" for shape in sources for mode in modes]
    samples = {label: [] for label in variants}
    reports = {}
    functions = {}
    for cycle in range(args.build_rounds+1):
        for label in rng.sample(variants, len(variants)):
            shape, mode = label.split("/")
            prefix = folder / label.replace("/", "-")
            obj, lib = prefix.with_suffix(".o"), prefix.with_suffix(".so")
            stages = {}
            info = {}
            if mode == "C":
                source = HERE / (shape + ".c")
                info["source_sha256"] = sha(source.read_bytes())
                timed(stages, "clang", tools["clang"], "-O2", "-fPIC", "-std=c17",
                      "-c", source, "-o", obj)
                timed(stages, "link", tools["clang"], "-shared", "-Wl,-z,defs",
                      obj, "-o", lib)
                symbol = "reference" if shape == "kernels" else "run"
            else:
                source = (sources[shape] + "\ni32 main(){return 0;}\n").encode()
                info["source_sha256"] = sha(source)
                compiler = args.packed_stream if mode.startswith("packed-") else args.stream
                ir = instrument(timed(stages, "stream", compiler, data=source))
                packed = b"; c100 direct u8 stride 1" in ir.splitlines()
                if args.packed_stream and packed != mode.startswith("packed-"):
                    raise ValueError(f"Unexpected private u8 layout for {label}")
                info["u8_stride"] = 1 if packed else 8
                info["bridge_ir_sha256"] = sha(ir)
                if mode.endswith("opt"):
                    ir = timed(stages, "opt", tools["opt"], "-passes=default<O2>",
                               "-S", "-o", "-", "-", data=ir)
                info["ir"] = inspect_ir(ir)
                timed(stages, "llc", tools["llc"], "-relocation-model=pic", "-O=2",
                      "-filetype=obj", "-o", obj, "-", data=ir)
                timed(stages, "link", tools["ld"], "-shared", "-z", "defs", obj, "-o", lib)
                symbol = "bench"
            if cycle:
                samples[label].append(stages)
            sizes = run("size", "-A", obj)
            info["text_bytes"] = sum(map(int, re.findall(rb"^\.text(?:\.\S+)?\s+(\d+)", sizes, re.M)))
            info.update(object_bytes=obj.stat().st_size, library_bytes=lib.stat().st_size,
                        object_sha256=sha(obj.read_bytes()))
            if not info["text_bytes"] or reports.setdefault(label, info) != info:
                raise ValueError(f"Empty text or inconsistent build for {label}")
            if cycle == args.build_rounds:
                fn = getattr(ct.CDLL(str(lib)), symbol)
                fn.argtypes = [ct.c_void_p, ct.c_size_t]*2
                fn.restype = ct.c_int32
                functions[label] = fn
    for shape in sources:
        for mode in modes:
            if mode.endswith("opt"):
                direct = reports[shape+"/"+mode.replace("opt", "llc")]
                if direct["bridge_ir_sha256"] != reports[shape+"/"+mode]["bridge_ir_sha256"]:
                    raise ValueError(f"Different frontend outputs for {shape}/{mode}")
    for label, entry in reports.items():
        entry["samples"] = samples[label]
        for metric in ("wall_ns", "child_cpu_ns"):
            entry["median_"+metric] = median(sum(step[metric] for step in record.values())
                                             for record in samples[label])
        print(label, entry["text_bytes"], "text bytes,",
              round(entry["median_child_cpu_ns"]/1e6, 2), "ms child CPU", flush=True)
    return reports, functions


def prepare(case, cells):
    data, initial, answer, output = case
    ctype = ct.c_uint64 if cells else ct.c_uint8
    step = ct.sizeof(ctype)

    def guarded(raw):
        payload = array("Q", list(raw)).tobytes() if cells else raw
        return b"\x91"*step + payload + b"\xe7"*step

    src_image = guarded(data)
    dst_image = guarded(initial)
    expected = guarded(output)
    src = (ctype * (len(data)+2))()
    dst = (ctype * (len(initial)+2))()
    params = (ct.byref(src, step), len(data), ct.byref(dst, step), len(initial))

    def measure(fn):
        # Refresh both ranges immediately before each call. Otherwise
        # variants sharing a storage format can inherit warmer input.
        ct.memmove(src, src_image, len(src_image))
        ct.memmove(dst, dst_image, len(dst_image))
        cpu = time.thread_time_ns()
        start = time.perf_counter_ns()
        result = fn(*params)
        wall_ns = time.perf_counter_ns()-start
        thread_ns = time.thread_time_ns()-cpu
        if result != answer or bytes(src) != src_image or bytes(dst) != expected:
            raise ValueError(f"Return, input, output or canary mismatch for {fn}: {result} vs {answer}")
        return thread_ns, wall_ns
    return measure


def measure(args, functions, builds, rng):
    jobs = {}
    rows = {}
    for shape, cases in [("kernels", kernel_cases()), ("combined", combined_cases())]:
        labels = [name for name in functions if name.startswith(shape+"/") or
                  (shape == "combined" and name.startswith("split/"))]
        for work, case in zip(WORK, cases, strict=True):
            key = shape+"/"+work
            data, initial, answer, output = case
            rows[key] = dict(answer=answer, input_sha256=sha(data), initial_sha256=sha(initial),
                             output_sha256=sha(output), input_len=len(data), output_len=len(initial),
                             times={label: dict(thread_ns=[], wall_ns=[]) for label in labels})
            jobs[key] = (prepare(case, False), prepare(case, True))
    for cycle in range(args.warmup+args.rounds):
        for name in rng.sample(list(rows), len(rows)):
            times = rows[name]["times"]
            for label in rng.sample(list(times), len(times)):
                call = jobs[name][builds[label].get("u8_stride", 1) == 8]
                cpu, wall = call(functions[label])
                if cycle >= args.warmup:
                    times[label]["thread_ns"].append(cpu)
                    times[label]["wall_ns"].append(wall)
    for name, row in rows.items():
        for metric in ("thread_ns", "wall_ns"):
            medians = {k: median(v[metric]) for k, v in row["times"].items()}
            row["median_"+metric] = medians
        times = row["median_thread_ns"]
        ref = times[name.split("/")[0]+"/C"]
        row["ratios"] = {k: v/ref for k, v in times.items() if not k.endswith("/C")}
        print(name, " ".join(f"{k} {v:.2f}x" for k, v in row["ratios"].items()))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream", type=Path, required=True)
    parser.add_argument("--packed-stream", type=Path,
                        help="pair a packed compiler with an older eight-byte-cell --stream")
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--rounds", type=int, default=21)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--build-rounds", type=int, default=5)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if min(args.rounds, args.build_rounds) < 1 or args.warmup < 0:
        parser.error("Use positive sample counts and nonnegative warmups")
    args.stream = args.stream.resolve(strict=True)
    if args.packed_stream:
        args.packed_stream = args.packed_stream.resolve(strict=True)
    os.sched_setaffinity(0, {args.cpu})
    tools = {name: os.environ.get("C100_"+name.upper(), name)
             for name in ("clang", "llc", "opt", "ld")}
    info = dict(cpu=args.cpu, platform=platform.platform(), python=platform.python_version(),
                cpu_model=re.search(r"model name\s*:\s*(.+)", Path("/proc/cpuinfo").read_text())[1],
                rounds=args.rounds, warmup=args.warmup, build_rounds=args.build_rounds,
                stream_sha256=sha(args.stream.read_bytes()), benchmark_sha256=sha(Path(__file__).read_bytes()),
                tools={k: run(v, "--version").decode().splitlines()[0] for k, v in tools.items()})
    if args.packed_stream:
        info["packed_stream_sha256"] = sha(args.packed_stream.read_bytes())
    with tempfile.TemporaryDirectory(prefix="direct benchmark ") as tmp:
        info["builds"], functions = build(Path(tmp), args, tools, random.Random(13))
        info["cases"] = measure(args, functions, info["builds"], random.Random(57))
    if args.json:
        args.json.write_text(json.dumps(info, indent=2)+"\n")


if __name__ == "__main__":
    main()
