"""Paired installed freestanding builds and validated issue 3/4 runtime trials."""
import argparse
import ctypes as ct
import json
import os
from pathlib import Path
import platform
import random
import re
import shutil
from statistics import geometric_mean, median
import subprocess
import tempfile
import time

import combined
from combined import HERE, WORK, p95, sha
from direct import cpu_ns, kernel_cases, run
from kernels import CELLS
from transform import metadata

BASELINES = ("C", "C++", "Rust")
PIPELINES = {"fast": "codegen", "full": "default<O2>"}
FLAGS = ["--freestanding", "--opt", "2"]
OPT = ["-passes=default<O2>", "-S", "-o", "-", "-"]
LLC = ["-relocation-model=pic", "-filetype=obj", "-O=2"]
RUST = ["--edition=2021", "-C", "opt-level=2", "-C", "panic=abort"]


def checked(command, env, data=None):
    return subprocess.run(command, input=data, env=env, check=True, timeout=120,
                          stdout=subprocess.PIPE).stdout


def setup(args):
    tools = {}
    for tool in ("clang", "clang++", "gcc", "rustc", "llc", "opt"):
        var = "C100_CXX" if tool == "clang++" else "C100_"+tool.upper()
        path = shutil.which(os.environ.get(var, tool))
        if not path:
            raise SystemExit(f"Set {var} to an installed {tool}")
        tools[tool] = os.path.abspath(path)
    env = dict(os.environ, C100_LLC=tools["llc"], C100_CLANG="/missing/clang")
    envs = {"fast": dict(env, C100_OPT="off"), "full": dict(env, C100_OPT=tools["opt"])}
    reports = {}
    for label, expected in PIPELINES.items():
        report = json.loads(checked([args.cli, "toolchain"], envs[label]))
        if report["pipeline"] != expected or report["level"] != 2:
            raise ValueError(f"Unexpected pipeline {label}: {report}")
        reports[label] = report
    return tools, envs, reports


def verify(source, objects, args, tools, envs):
    # Cross-check the actual published objects independently. Both pipelines
    # must start with the same public transform and use the stated passes.
    modules = [checked([args.cli, "emit-llvm", source, "--transform"], env)
               for env in envs.values()]
    if modules[0] != modules[1]:
        raise ValueError(f"Frontend mismatch for {source.name}")
    for label, obj in objects.items():
        ir = modules[0]
        if label == "full":
            ir = run(tools["opt"], *OPT, data=ir)
        if run(tools["llc"], *LLC, "-o", "-", "-", data=ir) != obj.read_bytes():
            raise ValueError(f"Wrong pipeline object for {source.name}/{label}")
    return sha(modules[0])


def compile_objects(folder, args, tools, envs, report):
    source = HERE/"combined.c100"
    split = folder/"split.c100"
    split.write_text(combined.split_program(source.read_text()))
    sources = dict(kernels=HERE/"kernels.c100", combined=source, split=split)
    files = [*sources.values(), HERE/"kernels.c", HERE/"combined.c", HERE/"combined_driver.c",
             HERE/"pipeline.cpp", HERE/"pipeline.rs", HERE/"pipeline_start.c", HERE/"combined.py", HERE/"kernels.py",
             HERE/"transform.py", HERE/"direct.py", Path(__file__)]
    report["source_sha256"] = {f.name: sha(f.read_bytes()) for f in files}
    host = dict(os.environ, C100_CLANG=tools["clang"])
    host.pop("C100_OPT", None)
    commands = {}
    for shape, src in sources.items():
        if shape != "split":
            pic = ["-fPIC"] if shape == "kernels" else []
            define = ["-DORIGINAL"] if shape == "kernels" else []
            cfg = ["--cfg", "original"] if shape == "kernels" else []
            commands[shape+"/C"] = [tools["clang"], "-O2", "-std=c17", *pic,
                                     "-c", HERE/(shape+".c")]
            commands[shape+"/C++"] = [tools["clang++"], "-O2", "-std=c++17", *pic,
                                       *define, "-c", HERE/"pipeline.cpp"]
            commands[shape+"/Rust"] = [tools["rustc"], *RUST, "--crate-type=lib",
                                        "--emit=obj", *cfg, HERE/"pipeline.rs"]
        for label, cli in [("stage0", args.zero), ("fast", args.cli), ("full", args.cli)]:
            commands[shape+"/"+label] = [cli, "build", src, *FLAGS]
    # Keep all builds in a private tree. The original files are never edited.
    for path in files:
        if path.parent == HERE and path.suffix in (".rs", ".c", ".cpp", ".c100"):
            shutil.copyfile(path, folder/path.name)
    for name, command in commands.items():
        commands[name] = [folder/x.name if x in files else x for x in command]
    paths = {k: folder/(k.replace("/", "-")+".o") for k in commands}
    builds = {}
    rng = random.Random(5)
    report["build_order"] = []
    for cycle in range(1 if args.check else args.build_rounds+1):
        order = rng.sample(list(commands), len(commands))
        report["build_order"].append(order)
        for name in order:
            mode = name.split("/")[1]
            obj = paths[name]
            obj.unlink(missing_ok=True)
            command = [*commands[name], "-o", obj]
            env = envs.get(mode, host)
            cpu = cpu_ns()
            start = time.perf_counter_ns()
            checked(command, env)
            timing = dict(wall_ns=time.perf_counter_ns()-start, child_cpu_ns=cpu_ns()-cpu)
            if not cycle:
                info = metadata(obj)
                if mode not in BASELINES and info["undefined"]:
                    raise ValueError(f"{name} has undefined symbols {info['undefined']}")
                args_for_report = [str(x).replace(str(folder), "$TMP")
                                   .replace(str(HERE), "bench") for x in command[1:]]
                builds[name] = dict(**info, flags=args_for_report, samples=[])
            else:
                if sha(obj.read_bytes()) != builds[name]["sha256"]:
                    raise ValueError(f"Inconsistent build for {name}")
                builds[name]["samples"].append(timing)
    report["input_ir_sha256"] = {
        shape: verify(src, {mode: paths[shape+"/"+mode] for mode in PIPELINES}, args, tools, envs)
        for shape, src in sources.items()}
    for entry in builds.values():
        if args.check:
            continue
        for clock in ("wall_ns", "child_cpu_ns"):
            entry["median_"+clock] = median(sample[clock] for sample in entry["samples"])
    report["builds"] = builds
    return paths, commands, host


def link(folder, tools, paths):
    # Keep Rust's real panic implementation for slice checks. Build the
    # language runtime archive separately from the measured kernel objects.
    runtime = folder/"runtime.a"
    run(tools["rustc"], *RUST, "--crate-name=pipeline_runtime", "--crate-type=staticlib",
        "-o", runtime, "-", data=b"")
    libraries = {}
    drivers = {}
    for name, obj in paths.items():
        shape, mode = name.split("/")
        rust = [runtime, "-ldl", "-lpthread", "-lm"] if mode == "Rust" else []
        if shape == "kernels":
            lib = obj.with_suffix(".so")
            run(tools["clang"], "-shared", obj, *rust, "-o", lib)
            dll = ct.CDLL(str(lib))
            params = [ct.c_void_p, ct.c_size_t]
            if mode in BASELINES:
                fn = dll.reference
                fn.argtypes = params*2
            else:
                fn = dll.c100_transform
                fn.argtypes = params*3 + [ct.c_void_p]
            fn.restype = ct.c_int32
            libraries[mode] = fn
        else:
            exe = obj.with_suffix("")
            defines = [] if mode in BASELINES else ["-DC100"]
            if rust:
                # This driver has a stub whose name would collide with std.
                defines.append("-Drust_eh_personality=driver_unused_personality")
            run(tools["gcc"], "-O2", "-no-pie", "-DREPORT_THREAD_TIME", *defines,
                HERE/"combined_driver.c", obj, *rust, "-o", exe)
            drivers[name] = exe
    return libraries, drivers, runtime


def launchers(paths, tools, runtime, threshold):
    binaries = {}
    for name, obj in paths.items():
        shape, mode = name.split("/")
        exe = obj.with_suffix(".start")
        flags = [] if mode in BASELINES else ["-DC100"]
        if shape == "kernels":
            flags.append("-DORIGINAL")
        rust = [runtime, "-ldl", "-lpthread", "-lm"] if mode == "Rust" else []
        run(tools["gcc"], "-O2", "-no-pie", *flags, HERE/"pipeline_start.c", obj,
            *rust, "-o", exe)
        run(exe, str(threshold))
        binaries[name] = exe
    return binaries


def process_startup(binaries, rounds):
    trials = {k: dict(wall_ns=[], executable_bytes=exe.stat().st_size) for k,exe in binaries.items()}
    rng = random.Random(9)
    for cycle in range(rounds+1):
        for name in rng.sample(list(binaries), len(binaries)):
            exe = binaries[name]
            start = time.perf_counter_ns()
            subprocess.run([exe], check=True)
            wall = time.perf_counter_ns()-start
            if cycle:
                trials[name]["wall_ns"].append(wall)
    for row in trials.values():
        row["median_wall_ns"] = median(row["wall_ns"])
        row["p95_wall_ns"] = p95(row["wall_ns"])
    return trials


def rebuilds(folder, args, commands, host, envs, paths, tools, runtime, builds):
    # No incremental compiler API exists for these freestanding objects.
    # Measure ordinary repeated builds at the same paths after a one-token
    # edit, alternating between two separately verified Fibonacci outputs.
    results = {k: dict(samples=[]) for k in commands}
    rng = random.Random(19)
    for cycle in range(args.edit_rounds):
        old, threshold = (2, 3) if cycle % 2 == 0 else (3, 2)
        for file in ("kernels.c100", "combined.c100", "split.c100", "kernels.c",
                     "combined.c", "pipeline.rs"):
            path = folder/file
            text, count = re.subn(r"\bn\s*<\s*"+str(old)+r"\b",
                                  lambda m: m[0][:-1]+str(threshold), path.read_text(), count=1)
            if count != 1:
                raise ValueError(f"Missing recursion condition in {file}")
            path.write_text(text)
        for name in rng.sample(list(commands), len(commands)):
            mode = name.split("/")[1]
            obj = paths[name]
            env = envs.get(mode, host)
            cmd = [*commands[name], "-o", obj]
            cpu = cpu_ns()
            start = time.perf_counter_ns()
            checked(cmd, env)
            timing = dict(wall_ns=time.perf_counter_ns()-start, child_cpu_ns=cpu_ns()-cpu,
                          threshold=threshold)
            if (sha(obj.read_bytes()) == builds[name]["sha256"]) != (threshold == 2):
                raise ValueError(f"Stale or irreproducible edit for {name}")
            results[name]["samples"].append(timing)
        launchers(paths, tools, runtime, threshold)
    for row in results.values():
        for metric in ("wall_ns", "child_cpu_ns"):
            row["median_"+metric] = median(s[metric] for s in row["samples"])
    return results


def originals(libraries, rounds):
    # Preserve kernels.measure's ABI and timing boundary for the three
    # direct references as well as each checked implementation.
    scratch = (ct.c_uint64 * CELLS)()
    result = ct.c_int32()
    rng = random.Random(3100)
    cases = dict(zip(WORK, kernel_cases(), strict=True))
    rows = {}
    for work, (data, initial, answer, output) in cases.items():
        rows[work] = dict(result=answer, input_sha256=sha(data), initial_sha256=sha(initial),
                          output_sha256=sha(output), output_bytes=len(output), reps=1,
                          times_us={k: [] for k in libraries}, thread_us={k: [] for k in libraries})
    for cycle in range(rounds+4):
        for work in rng.sample(WORK, len(WORK)):
            data, initial, answer, output = cases[work]
            src = ct.create_string_buffer(data)
            dst = ct.create_string_buffer(len(initial)+1)
            params = (src, len(data), dst, len(initial))
            checked_params = (scratch, CELLS, *params, ct.byref(result))
            for label in rng.sample(list(libraries), len(libraries)):
                fn = libraries[label]
                baseline = label in BASELINES
                call = params if baseline else checked_params
                dst.raw = initial+b"\x7f"
                result.value = -1
                thread = time.thread_time_ns()
                start = time.perf_counter_ns()
                status = fn(*call)
                wall = time.perf_counter_ns()-start
                active = time.thread_time_ns()-thread
                outcome = status if baseline else result.value
                if (not baseline and status) or outcome != answer or (
                        src.raw != data+b"\0" or dst.raw != output+b"\x7f"):
                    raise ValueError(f"Invalid result or buffer for {work}/{label}")
                if cycle >= 4:
                    rows[work]["times_us"][label].append(wall/1000)
                    rows[work]["thread_us"][label].append(active/1000)
    for row in rows.values():
        for clock, key in [("times_us", ""), ("thread_us", "thread_")]:
            row[key+"median_us"] = {k: median(v) for k, v in row[clock].items()}
            row[key+"p95_us"] = {k: p95(v) for k, v in row[clock].items()}
    return rows


def summarize(rows):
    summary = {}
    for shape in ("kernels", "combined", "split"):
        data = rows["kernels" if shape == "kernels" else "combined"]
        for mode in [*BASELINES, "stage0", "fast", "full"]:
            if shape == "split" and mode in BASELINES:
                continue
            name = shape+"/"+mode
            key = mode if shape == "kernels" else name
            ref = "C" if shape == "kernels" else "combined/C"
            summary[name] = {}
            for clock in ("thread_median_us", "median_us"):
                ratios = {w: r[clock][key]/r[clock][ref] for w, r in data.items()}
                summary[name][clock] = dict(ratios=ratios, geomean=geometric_mean(ratios.values()))
            print(f"{name:18} {summary[name]['thread_median_us']['geomean']:.3f}x C")
    return summary


def source_base():
    # A source archive can live in an unrelated checkout or on a machine
    # without Git. Binary and source hashes remain available in both cases.
    try:
        root, head = subprocess.check_output(
            ["git", "-C", HERE, "rev-parse", "--show-toplevel", "HEAD"],
            stderr=subprocess.DEVNULL, text=True).splitlines()
    except (OSError, subprocess.CalledProcessError, ValueError):
        return None
    return head if Path(root).resolve() == HERE.parent else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--zero", type=Path, required=True)
    parser.add_argument("--compiler-revision", help="source revision used to build the supplied compilers")
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--rounds", type=int, default=31)
    parser.add_argument("--build-rounds", type=int, default=11)
    parser.add_argument("--edit-rounds", type=int, default=3)
    output = parser.add_mutually_exclusive_group(required=True)
    output.add_argument("--json", type=Path)
    output.add_argument("--check", action="store_true", help="verify the complete matrix without a timing report")
    args = parser.parse_args()
    if min(args.rounds, args.build_rounds, args.edit_rounds) < 1 or not __debug__:
        parser.error("Use positive rounds with Python assertions enabled")
    allowed = sorted(os.sched_getaffinity(0))
    os.sched_setaffinity(0, {args.cpu})
    args.cli = args.cli.resolve(strict=True)
    args.zero = args.zero.resolve(strict=True)
    tools, envs, reports = setup(args)
    binaries = {"stage0": args.zero, "cli": args.cli, "compiler": args.cli.with_name("c100-ir"),
                "planner": args.cli.with_name("c100-plan")}
    report = dict(cpu=args.cpu, allowed_cpus=allowed, platform=platform.platform(), python=platform.python_version(),
                  cpu_model=re.search(r"model name\s*:\s*(.+)", Path("/proc/cpuinfo").read_text())[1],
                  source_base=source_base(),
                  compiler_revision=args.compiler_revision,
                  stage0=run(args.zero, "--version").decode().strip(),
                  binary_sha256={k: sha(v.read_bytes()) for k, v in binaries.items()},
                  versions={k: run(v, "--version").decode().splitlines()[0] for k,v in tools.items()},
                  toolchains=reports, opt=OPT, llc=LLC, rounds=args.rounds, build_rounds=args.build_rounds,
                  build_warmup=1, kernel_warmup=4, driver_warmup=3, validation_rounds=1,
                  edit_rounds=args.edit_rounds, startup_warmup=1,
                  rng_seeds=dict(build=5, kernels=3100, combined=5, startup=9, edit=19))
    with tempfile.TemporaryDirectory(prefix="pipeline ") as tmp:
        paths, commands, host = compile_objects(Path(tmp), args, tools, envs, report)
        libs, drivers, runtime = link(Path(tmp), tools, paths)
        report["trial_labels"] = dict(original=list(libs), dispatch=list(drivers), startup=list(paths))
        # Independently check all returns and output bytes before accepting
        # timing samples. The same checks also run in every measured round.
        originals(libs, 1)
        combined.measure(drivers, 1)
        binaries_for_startup = launchers(paths, tools, runtime, 2)
        if args.check:
            print("Validated 15 objects, six installed pipeline reproductions and all runtime fixtures")
            return
        report["startup"] = process_startup(binaries_for_startup, args.rounds)
        rows = dict(kernels=originals(libs, args.rounds),
                    combined=combined.measure(drivers, args.rounds))
        report.update(cases=rows, relative_to_c=summarize(rows))
        report["edits"] = rebuilds(Path(tmp), args, commands, host, envs, paths, tools, runtime,
                                   report["builds"])
    if report["binary_sha256"] != {k: sha(v.read_bytes()) for k, v in binaries.items()}:
        raise ValueError("A compiler changed during benchmarking")
    args.json.write_text(json.dumps(report, indent=2)+"\n")


if __name__ == "__main__":
    main()
