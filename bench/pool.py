"""Measure cold and warm synchronous batch costs, including copies and joins."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import random
import re
import statistics
import struct
import subprocess
import time


ROOT = Path(__file__).resolve().parents[1]
CASES = {"tiny": (3, 100), "copy": (192, 100), "geometry": (192, 20)}
POLICIES = {"serial": (1, "--print-result"), "pool": (3, "--print-result"),
            "isolated": (3, "--isolated-result")}
SEED = 9017


def rows():
    # Three rows for each of 16 affine frames.
    for frame in range(16):
        for axis in range(3):
            yield [((frame * 13 + axis * 7 + p * 3) % 17) + 1 for p in range(4)]


def geometry():
    # Transform points on a cubic curve (x, x^2, x^3). The scalar worker
    # returns a checksum over every transformed coordinate. All integer
    # intermediates are exactly representable in binary64.
    terms = [f"fma({a}.0,x,fma({b}.0,x*x,fma({c}.0,x*x*x,{d}.0)))"
             for a, b, c, d in rows()]
    while len(terms) > 1:
        terms = [f"({terms[i]}+{terms[i+1]})" if i + 1 < len(terms) else terms[i]
                 for i in range(0, len(terms), 2)]
    return terms[0]


def oracle(x):
    return sum(a*x + b*x**2 + c*x**3 + d for a, b, c, d in rows())


def program(case, width, calls):
    n = CASES[case][0]
    kind = "i32" if case == "tiny" else "f64"
    worker = geometry() if case == "geometry" else "x"
    src = ",".join(str(i % 13) for i in range(n))
    dst = ",".join(["0"] * n)
    check = ",".join(str(oracle(i) if case == "geometry" else i) for i in range(13))
    return f"""module jobs;
#pure #terminates {kind} job({kind} x){{return {worker};}}
i32 main(){{
    {kind}[{n}] src=[{src}];
    {kind}[{n}] dst=[{dst}];
    {kind}[13] expected=[{check}];
    usize i=0;
    while(i<{calls}){{
        parallel_map(view(src,0,{n}),view_mut(dst,0,{n}),job,{width});
        usize j=0;
        while(j<{n}){{
            #check(dst[j]==expected[j%13]);
            j=j+1;
        }}
        i=i+1;
    }}
    return 42;
}}
""".encode()


TIMER = """
@times = internal global [COUNT x i64] zeroinitializer
@position = internal global i64 0
define internal i64 @stamp() noinline {
  %pair = alloca [2 x i64]
  %r = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},{rsi},~{rcx},~{r11},~{memory}"(i64 228, i64 1, ptr %pair)
  %ok = icmp eq i64 %r, 0
  br i1 %ok, label %read, label %error
error:
  call void @exit(i32 2)
  unreachable
read:
  %sec = load i64, ptr %pair
  %part = getelementptr i64, ptr %pair, i64 1
  %ns = load i64, ptr %part
  %base = mul i64 %sec, 1000000000
  %t = add i64 %base, %ns
  ret i64 %t
}
"""


def instrument(module, calls):
    # One static call site in the generated loop. Add only clock reads at
    # its boundaries. Export binary times after shutdown and all checks.
    before = "%start_time = call i64 @stamp()\n"
    after = """
%end_time = call i64 @stamp()
%elapsed = sub i64 %end_time, %start_time
%pos_time = load i64, ptr @position
%cell_time = getelementptr i64, ptr @times, i64 %pos_time
store i64 %elapsed, ptr %cell_time
%next_time = add i64 %pos_time, 1
store i64 %next_time, ptr @position"""
    module, n = re.subn(r"^%x\d+ = call i64 @batch\(.*$", lambda m: before + m[0] + after,
                        module.decode(), flags=re.M)
    assert n == 1
    marker = "call void @print(i32 %result)"
    assert module.count(marker) == 1
    emit = f"call void @write(i64 2, ptr @times, i64 {8*calls})\n"
    return (module.replace(marker, emit + marker) + TIMER.replace("COUNT", str(calls))).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def native_tools():
    # Both benchmarks always exercise full O2 as well as codegen alone.
    opt = os.getenv("C100_OPT")
    return {"opt": opt if opt and opt != "off" else "opt",
            "llc": os.getenv("C100_LLC") or "llc", "ld": os.getenv("C100_LD") or "ld"}


def workloads(threads, fresh=False):
    if fresh and not threads:
        raise ValueError("fresh comparison requires the identical-source thread set")
    policies = dict(POLICIES)
    if threads:
        policies["serial"] = (1, "--serial-result")
        policies["threads"] = (3, "--threads-result")
        if fresh:
            policies["once"] = (3, "--threads-once-result")
    for case, (_, rounds) in CASES.items():
        calls = rounds + 1
        # Use a single byte string for every backend when comparing
        # shared workers. The legacy run retains its source width of one.
        shared = program(case, 3, calls) if threads else None
        for policy, (workers, flag) in policies.items():
            source = shared if threads else program(case, workers, calls)
            yield f"{case}-{policy}", source, {
                "source": digest(source), "calls": calls, "workers": workers,
                "requested_workers": 3 if threads else workers, "option": flag}


def validate_workloads(info):
    expected = {f"{case}-{pipeline}": spec for case, _, spec in workloads(info["threads"], info["fresh"])
                for pipeline in ("fast", "full")}
    if expected.keys() != info["cases"].keys():
        raise ValueError("missing or unexpected benchmark executable")
    for name, spec in expected.items():
        if any(info["cases"][name].get(k) != v for k, v in spec.items()):
            raise ValueError(f"source or worker policy changed for {name}")


def build(folder, stream, threads=False, fresh=False):
    folder.mkdir(exist_ok=True, parents=True)
    info = {"compiler_sha256": digest(stream.read_bytes()),
            "source_sha256": digest((ROOT / "compiler/seed.c100").read_bytes()),
            "runner_sha256": digest(Path(__file__).read_bytes()),
            "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "threads": threads, "fresh": fresh, "tools": {}, "cases": {}}
    tools = native_tools()
    for tool, executable in tools.items():
        info["tools"][tool] = subprocess.check_output([executable, "--version"], text=True).splitlines()[0]
    for case, source, spec in workloads(threads, fresh):
        module = subprocess.check_output([stream, spec["option"]], input=source)
        timed = instrument(module, spec["calls"])
        for pipeline in ("fast", "full"):
            name = f"{case}-{pipeline}"
            obj = folder / (name + ".o")
            exe = folder / name
            ir = timed
            if pipeline == "full":
                ir = subprocess.check_output([tools["opt"], "-passes=default<O2>", "-S", "-o", "-", "-"], input=ir)
            subprocess.run([tools["llc"], "-O=2", "-filetype=obj", "-o", obj, "-"], input=ir, check=True)
            subprocess.run([tools["ld"], "-static", "--build-id=none", "-e", "_start", obj, "-o", exe], check=True)
            info["cases"][name] = {**spec, "program": digest(exe.read_bytes())}
    validate_workloads(info)
    (folder / "build.json").write_text(json.dumps(info, indent=2) + "\n")


def summary(values):
    return {"median_ns": statistics.median(values),
            "p95_ns": sorted(values)[math.ceil(0.95 * len(values))-1]}


def measure(folder, output, trials):
    build_info = json.loads((folder / "build.json").read_text())
    if build_info["runner_sha256"] != digest(Path(__file__).read_bytes()):
        raise ValueError("rebuild with this benchmark runner")
    validate_workloads(build_info)
    result = {"build": build_info, "affinity": sorted(os.sched_getaffinity(0)),
              "cpu": next(x.split(":")[1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
                          if x.startswith("model name")),
              "kernel": platform.release(), "cpu_max": Path("/sys/fs/cgroup/cpu.max").read_text().strip(),
              "shuffle_seed": SEED, "discarded_invocations_per_program": 1, "trials": trials,
              "order": [], "raw_ns": {}, "summary": {}}
    rng = random.Random(SEED)
    names = list(build_info["cases"])
    for t in range(trials + 1):
        rng.shuffle(names)
        result["order"].append(names.copy())
        for name in names:
            case = build_info["cases"][name]
            exe = folder / name
            if digest(exe.read_bytes()) != case["program"]:
                raise ValueError(name)
            start = time.perf_counter_ns()
            process = subprocess.run([exe], capture_output=True, timeout=30)
            total = time.perf_counter_ns() - start
            if process.returncode or process.stdout != b"42\n":
                raise RuntimeError((name, process.returncode, process.stderr[:100]))
            cold, *warm = struct.unpack(f"<{case['calls']}Q", process.stderr)
            assert 0 < min([cold, *warm]) <= max([cold, *warm]) < total
            if t:
                result["raw_ns"].setdefault(name, []).append(
                    {"process": total, "cold": cold, "warm": warm})
    for name, raw in sorted(result["raw_ns"].items()):
        values = {"cold": summary([row["cold"] for row in raw]),
                  "warm": summary([x for row in raw for x in row["warm"]]),
                  "process": summary([row["process"] for row in raw])}
        result["summary"][name] = values
        print(name, values["cold"], values["warm"])
    output.write_text(json.dumps(result, indent=1) + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stream", type=Path, help="compile the benchmark using this c100-ir")
    parser.add_argument("--folder", type=Path, default=ROOT / "build/pool")
    parser.add_argument("--output", type=Path, help="measure built programs, write JSON timings")
    parser.add_argument("--trials", type=int, default=9)
    parser.add_argument("--threads", action="store_true", help="compare four worker policies using identical source")
    parser.add_argument("--thread-startup", action="store_true", help="also launch a fresh thread team per map")
    args = parser.parse_args()
    if not (args.stream or args.output) or args.trials < 1:
        parser.error("provide --stream or --output, and positive trials")
    if args.thread_startup and not args.threads:
        parser.error("--thread-startup requires --threads")
    if args.threads and not args.stream:
        parser.error("--threads requires --stream when building the program set")
    if args.stream:
        build(args.folder, args.stream.resolve(), args.threads, args.thread_startup)
    if args.output:
        measure(args.folder, args.output, args.trials)


if __name__ == "__main__":
    main()
