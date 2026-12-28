"""Run the issue 3 and 4 benchmarks through the public freestanding ABI."""
import argparse
import ctypes as ct
import json
import os
from pathlib import Path
import platform
import random
import re
import shutil
import statistics
import subprocess
import tempfile
import time

import combined
import kernels
from combined import HERE, WORK, p95, sha
from direct import cpu_ns, kernel_cases, run, timed


def metadata(obj):
    undefined = run("nm", "-u", obj).decode().splitlines()
    sections = run("size", "-A", obj).decode()
    text = sum(map(int, re.findall(r"^\.text(?:\.[^\s]+)?\s+(\d+)", sections, re.M)))
    assert text
    return dict(bytes=obj.stat().st_size, text_bytes=text, undefined=undefined,
                sha256=sha(obj.read_bytes()))


def build(folder, compilers, tools, rounds):
    rng = random.Random(5)
    split = folder / "split.c100"
    split.write_text(combined.split_program((HERE/"combined.c100").read_text()))
    sources = {"kernels": HERE/"kernels.c100", "combined": HERE/"combined.c100", "split": split}
    variants = ["kernels/C", "combined/C"]
    for shape in sources:
        variants.append(shape+"/stage0")
        for label in compilers:
            variants += [shape+"/"+label+"-llc", shape+"/"+label+"-opt"]
    objects = {name: folder / (name.replace("/", "-")+".o") for name in variants}
    builds = {name: dict(samples=[]) for name in variants}
    for cycle in range(rounds+1):
        for name in rng.sample(variants, len(variants)):
            shape, mode = name.split("/")
            obj = objects[name]
            obj.unlink(missing_ok=True)
            stages = {}
            start_cpu = cpu_ns()
            start = time.perf_counter_ns()
            if mode == "C":
                flags = ["-std=c99", "-fPIC"] if shape == "kernels" else ["-std=c17"]
                timed(stages, "clang", tools["clang"], "-O2", *flags,
                      "-c", HERE/(shape+".c"), "-o", obj)
            elif mode == "stage0":
                timed(stages, "driver", tools["zero"], "build", sources[shape],
                      "--freestanding", "--opt", "2", "-o", obj)
            else:
                label, pipeline = mode.rsplit("-", 1)
                ir = timed(stages, "stream", compilers[label], "--transform",
                           data=sources[shape].read_bytes())
                if pipeline == "opt":
                    ir = timed(stages, "opt", tools["opt"], "-passes=default<O2>",
                               "-S", "-o", "-", "-", data=ir)
                timed(stages, "llc", tools["llc"], "-relocation-model=pic", "-O=2",
                      "-filetype=obj", "-o", obj, "-", data=ir)
            sample = dict(wall_ns=time.perf_counter_ns()-start, child_cpu_ns=cpu_ns()-start_cpu,
                          stages=stages)
            if cycle:
                builds[name]["samples"].append(sample)
    libs, programs = {}, {}
    for name, obj in objects.items():
        shape, mode = name.split("/")
        info = builds[name]
        info.update(metadata(obj))
        if mode != "C" and info["undefined"]:
            raise ValueError(f"Unexpected dependency for {name}")
        for clock in ("wall_ns", "child_cpu_ns"):
            info["median_"+clock] = statistics.median(x[clock] for x in info["samples"])
        if shape == "kernels":
            lib = obj.with_suffix(".so")
            if mode == "C":
                # Preserve the original shared build. Its separate object
                # above is measured only for compile cost and text size.
                run(tools["clang"], "-O2", "-std=c99", "-shared", "-fPIC", HERE/"kernels.c",
                    "-o", lib)
                fn = ct.CDLL(str(lib)).reference
                fn.argtypes = [ct.c_void_p, ct.c_size_t]*2
            else:
                run(tools["clang"], "-shared", obj, "-o", lib)
                fn = ct.CDLL(str(lib)).c100_transform
                fn.argtypes = [ct.c_void_p, ct.c_size_t]*3 + [ct.c_void_p]
            libs[mode] = fn
        else:
            exe = obj.with_suffix("")
            flags = [] if mode == "C" else ["-DC100"]
            run(tools["gcc"], "-O2", "-no-pie", "-DREPORT_THREAD_TIME", *flags,
                HERE/"combined_driver.c", obj, "-o", exe)
            programs[name] = exe
    paths = [*sources.values(), HERE/"combined.c", HERE/"combined_driver.c", HERE/"kernels.c",
             HERE/"kernels.py", HERE/"combined.py", HERE/"direct.py", Path(__file__)]
    return libs, programs, builds, {x.name: sha(x.read_bytes()) for x in paths}


def measure(libs, programs, rounds):
    wall, cpu, results = kernels.measure({k: v for k, v in libs.items() if k != "C"},
                                          libs["C"], rounds, 4)
    rows = {}
    for name, (_, _, answer, output) in zip(WORK, kernel_cases()):
        assert results[name] == (answer, output+b"\x7f")
        row = dict(result=answer, output_bytes=len(output), output_sha256=sha(output),
                   thread_us=cpu[name], times_us=wall[name], reps=1)
        for key, data in (("thread_", cpu), ("", wall)):
            row[key+"median_us"] = {k: statistics.median(v) for k, v in data[name].items()}
            row[key+"p95_us"] = {k: p95(v) for k, v in data[name].items()}
        rows[name] = row
    return {"kernels": rows, "combined": combined.measure(programs, rounds)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zero", type=Path, required=True)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--after", type=Path)
    parser.add_argument("--rounds", type=int, default=31)
    parser.add_argument("--build-rounds", type=int, default=11)
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--json", type=Path, required=True)
    args = parser.parse_args()
    if min(args.rounds, args.build_rounds) < 1:
        parser.error("Expected positive sample counts")
    os.sched_setaffinity(0, {args.cpu})
    compilers = {k: v.resolve(strict=True) for k, v in
                 (("before", args.before), ("after", args.after)) if v}
    tools = {name: shutil.which(os.environ.get("C100_"+name.upper(), name))
             for name in ("clang", "llc", "opt", "gcc")}
    if not all(tools.values()):
        parser.error("Set C100_CLANG, C100_LLC, C100_OPT and C100_GCC to installed tools")
    os.environ["C100_CLANG"] = tools["clang"]
    versions = {k: run(v, "--version").decode().splitlines()[0] for k, v in tools.items()}
    tools["zero"] = args.zero.resolve(strict=True)
    binaries = {k: sha(v.read_bytes()) for k, v in dict(stage0=tools["zero"], **compilers).items()}
    info = dict(platform=platform.platform(), python=platform.python_version(), cpu=args.cpu,
                cpu_model=re.search(r"model name\s*:\s*(.+)", Path("/proc/cpuinfo").read_text())[1],
                tools=versions, compilers=binaries, kernel_warmup=4, driver_warmup=3,
                rounds=args.rounds, build_rounds=args.build_rounds)
    with tempfile.TemporaryDirectory(prefix="transform ABI ") as tmp:
        libs, programs, info["builds"], info["sources"] = build(
            Path(tmp), compilers, tools, args.build_rounds)
        info["cases"] = measure(libs, programs, args.rounds)
    args.json.write_text(json.dumps(info, indent=2)+"\n")
    for shape, cases in info["cases"].items():
        for name, row in cases.items():
            medians = row["thread_median_us"]
            ref = medians["C" if shape == "kernels" else "combined/C"]
            print(shape, name, " ".join(f"{label} {v/ref:.2f}x" for label, v in medians.items()))


if __name__ == "__main__":
    main()
