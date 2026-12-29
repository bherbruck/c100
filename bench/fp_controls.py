"""Measure strict FP control reads and per-activation probe reuse."""
import argparse
import ctypes as ct
import json
import os
from pathlib import Path
from random import Random
from statistics import median
from tempfile import TemporaryDirectory

import geometry
import mesh
import mesh_views

HERE = geometry.HERE


# The trial changes exactly one line in the private FP helper. Both
# control reads, the memory clobber, masks and failure branches remain.
REGISTER = rb'call void asm sideeffect "stmxcsr ($0)\0Afnstcw ($1)", "r,r,~{memory}"(ptr %s, ptr %x)'
MEMORY = (rb'call void asm sideeffect "stmxcsr $0\0Afnstcw $1", '
          rb'"=*m,=*m,~{memory}"(ptr elementtype(i32) %s, ptr elementtype(i16) %x)')


def compile_ir(ir, obj, full=True):
    if full:
        ir = geometry.run("opt", "-passes=default<O2>", "-S", "-o", "-", "-", data=ir)
    lib = obj.with_suffix(".so")
    geometry.run("llc", "-relocation-model=pic", "-filetype=obj", "-O=2", "-o", obj, "-", data=ir)
    geometry.run("ld", "-shared", "-z", "defs", obj, "-o", lib)
    return lib


def build(folder, compiler, workload, label, full, memory_trial=False):
    ir = geometry.run(compiler, "--c-api", data=(HERE/(workload+".c100")).read_bytes(),
                      env={"PATH": ""})
    if ir.count(REGISTER) != 1:
        raise ValueError("expected one unmodified FP helper")
    if memory_trial and label == "after":
        ir = ir.replace(REGISTER, MEMORY)
    obj = folder/(label+workload+("-full" if full else "-fast")+".o")
    lib = compile_ir(ir, obj, full)
    return lib, int(geometry.run("size", obj).splitlines()[1].split()[0])


def study(args, folder):
    inputs = geometry.cases(512)
    cases = {}
    for name, vertices, faces, code in mesh_views.fixtures():
        data, _ = mesh.packet(name, vertices, faces, code)
        cases[name] = mesh_views.Buffers(data, code)
    rng = Random(846)
    report = {}
    if args.staging:
        report["compilers"] = {k: geometry.digest(p) for k, p in
                               (("before", args.staging), ("after", args.stream))}
        report["cpu"] = args.cpu
    for full in (False, True):
        fns = {}
        mode = "full" if full else "fast"
        row = report[mode] = dict(text={}, samples={})
        for label in ("before", "after"):
            stream = args.staging if label == "before" and args.staging else args.stream
            lib, geo_size = build(folder, stream, "geometry", label, full, not args.staging)
            geo = geometry.validate(lib, geometry.ABI, inputs)
            lib, mesh_size = build(folder, stream, "mesh", label, full, not args.staging)
            fn = mesh_views.load(lib, mode)
            for packet in cases.values():
                packet.reset()
                mesh_views.solve(fn, packet)
            fns[label] = (geo, fn)
            row["text"][label] = [geo_size, mesh_size]
        for name, reps in [("singleton", 160), ("cloud", 15), ("winding", 120), ("grid64", 40),
                           ("grid512", 10), ("relief8192", 1), ("invalid_first8192", 4)]:
            samples = row["samples"][name] = dict(before=[], after=[])
            for i in range(args.rounds + 3):
                for label in rng.sample(list(fns), 2):
                    geo, fn = fns[label]
                    if name in inputs:
                        call = geometry.Call(*inputs[name][:2])
                        def check():
                            if geo(*call.args):
                                raise ValueError(name)
                        timing = mesh_views.elapsed(check, reps)
                        call.verify(0)
                    else:
                        packet = cases[name]
                        packet.reset()
                        timing = mesh_views.elapsed(lambda: packet.call(fn), reps)
                        packet.verify()
                    if i >= 3:
                        samples[label].append(timing[1]/reps)
            a, b = (median(samples[k]) for k in ("before", "after"))
            wins = sum(x > y for x, y in zip(samples["before"],samples["after"]))
            print(mode, name, f"{a/1000:.2f} -> {b/1000:.2f} us ({b/a:.3f}x, {wins} wins)", flush=True)
    return report


def measure(functions, inputs, cases, workloads, rounds, report):
    rng = Random(846)
    for name, reps in workloads:
        samples = report["thread_ns"][name] = {k: [] for k in functions}
        if "wall_ns" in report:
            report["wall_ns"][name] = {k: [] for k in functions}
        for i in range(rounds + 3):
            for label in rng.sample(list(functions), len(functions)):
                geo, fn = functions[label]
                if name in inputs:
                    call = geometry.Call(*inputs[name][:2])
                    def invoke():
                        if geo(*call.args):
                            raise ValueError(name)
                    wall, elapsed = mesh_views.elapsed(invoke, reps)
                    call.verify(0)
                else:
                    packet = cases[name]
                    packet.reset()
                    wall, elapsed = mesh_views.elapsed(lambda: packet.call(fn), reps)
                    packet.verify()
                if i >= 3:
                    samples[label].append(elapsed/reps)
                    if "wall_ns" in report:
                        report["wall_ns"][name][label].append(wall/reps)
        print(name, {k: round(median(v)/1000, 3) for k, v in samples.items()}, flush=True)


def counted_module(original):
    """Instrument a test copy only. The counter is reset for each serial call."""
    marker = b"define internal i1 @fpEnv() {\n"
    if original.count(marker) != 1:
        raise ValueError("missing direct FP helper")
    return original.replace(marker, b"@counter = global i64 0\n"+marker+b"""
  %prior = load volatile i64, ptr @counter
  %next = add i64 %prior, 1
  store volatile i64 %next, ptr @counter
""")


def mesh_probes(folder, compilers, cases):
    """Count actual helper entries, including calls within the face loop."""
    counts = {}
    for label, compiler in compilers.items():
        module = geometry.run(compiler, "--c-api", data=(HERE/"mesh.c100").read_bytes(),
                              env={"PATH": ""})
        lib = compile_ir(counted_module(module), folder/("mesh-counts-"+label+".o"))
        fn = mesh_views.load(lib, "full")
        counter = ct.c_uint64.in_dll(ct.CDLL(str(lib)), "counter")
        counts[label] = {}
        for name, packet in cases.items():
            packet.reset()
            counter.value = 0
            mesh_views.solve(fn, packet)
            counts[label][name] = counter.value
    return counts


def body_study(folder, compilers, inputs, control, rounds):
    # Match geometry.py's test-only bridge to separate checked arithmetic
    # from the public transactional wrapper. Count probes in a separate
    # copy of each module, never the timing copy.
    run = geometry.run
    src = (geometry.SOURCE+"\ni32 main(){return 0;}\n").encode()
    inputs = {k: inputs[k] for k in ("singleton", "cloud")}
    functions = {"C17": (control, None)}
    report = dict(probes={}, thread_ns={})
    for label, compiler in compilers.items():
        original = geometry.bridge(run(compiler, data=src, env={"PATH": ""}))
        counted = counted_module(original)
        for kind, ir in (("body", original), ("counts", counted)):
            obj = folder/(kind+label+".o")
            lib = compile_ir(ir, obj)
            if kind == "body":
                functions[label] = (geometry.validate(lib, "geometry", inputs), None)
            else:
                fn = geometry.load(lib, "geometry")
                counter = ct.c_uint64.in_dll(ct.CDLL(str(lib)), "counter")
                for name, (data, expected, _) in inputs.items():
                    counter.value = 0
                    call = geometry.Call(data, expected)
                    call.verify(fn(*call.args))
                    report["probes"].setdefault(label, {})[name] = counter.value
    measure(functions, inputs, {}, [(name, 32) for name in inputs], rounds, report)
    return report


def chain_study(args, folder):
    """Compare immediate and delayed NaN packing at both geometry boundaries."""
    before = args.chains.resolve(strict=True)
    compilers = {"before": before, "after": args.stream}
    cc = os.getenv("CC", "cc")
    inputs = geometry.cases(512)
    lib, _, _ = geometry.build(folder/"C17", "C17", {"C17": cc})
    control = geometry.validate(lib, "geometry", inputs)
    report = dict(cpu=args.cpu, compilers={k: geometry.digest(p) for k, p in compilers.items()},
                  versions={t: geometry.run(t, "--version").decode().splitlines()[0]
                            for t in ("llc", "opt", "ld", cc)},
                  canonicalizations={}, thread_ns={})
    report["body"] = body_study(folder, compilers, inputs, control, args.rounds)
    functions = {"C17": (control, None)}
    for label, compiler in compilers.items():
        subdir = folder/label
        subdir.mkdir()
        lib, _ = build(subdir, compiler, "geometry", "original", True)
        functions[label] = (geometry.validate(lib, geometry.ABI, inputs), None)
        module = geometry.run(compiler, "--c-api", data=(HERE/"geometry.c100").read_bytes())
        report["canonicalizations"][label] = module.count(b"fcmp uno")
    measure(functions, inputs, {}, [("singleton", 8), ("cloud", 8)], args.rounds, report)
    return report


def reuse_study(args, folder):
    """Checked geometry and mesh calls with unmodified production modules."""
    old = (args.weights or args.reuse[0]).resolve(strict=True)
    cc = os.getenv("CC", "cc")
    variants = {"stream-before": old, "stream-after": args.stream}
    if args.reuse:
        variants["stage0-before"] = args.reuse[1].resolve(strict=True)
        variants["stage0-after"] = args.reuse[2].resolve(strict=True)
    tools = ["llc", "opt", "ld", cc]
    if args.reuse:
        tools.append(os.getenv("C100_CLANG", "clang"))
    report = dict(cpu=args.cpu, compilers={k: geometry.digest(p) for k, p in variants.items()},
                  versions={t: geometry.run(t, "--version").decode().splitlines()[0] for t in tools},
                  sizes={}, probes={}, thread_ns={})
    inputs = geometry.cases(512)
    cases = {}
    for name, vertices, faces, code in mesh_views.fixtures():
        data, _ = mesh.packet(name, vertices, faces, code)
        cases[name] = mesh_views.Buffers(data, code)
    functions = {}
    for label, compiler in [*variants.items(), ("C17", cc)]:
        is_c = label == "C17"
        libs = []
        for work in ("geometry", "mesh"):
            subdir = folder/(label+work)
            if label.startswith("stream"):
                subdir.mkdir()
                lib, _ = build(subdir, compiler, work, "original", True)
                module = geometry.run(compiler, "--c-api", data=(HERE/(work+".c100")).read_bytes())
                probes = module.count(b"call i1 @fpEnv()")
            else:
                tag = "C17" if is_c else "stage0"
                if work == "geometry":
                    lib, _, _ = geometry.build(subdir, tag, {tag: compiler})
                else:
                    flags = (["-std=c17", "-O3", "-fno-fast-math", "-ffp-contract=off",
                              "-DMESH_VIEWS", "-fPIC", "-shared"] if is_c else
                             ["--c-api", "--opt", "2"])
                    lib = mesh_views.compile_library(subdir, (tag, compiler, flags, None))
                if not is_c:
                    src = folder/(work+".c100")
                    src.write_text((HERE/src.name).read_text()+"\ni32 main(){return 0;}\n")
                    probes = geometry.run(compiler, "llvm", src).count(b"call void @rt_float_env(")
            if not is_c:
                if not probes:
                    raise ValueError(f"missing FP controls in {work}, {label}")
                report["probes"].setdefault(label, {})[work] = probes
            report["sizes"].setdefault(label, {})[work] = int(
                geometry.run("size", lib).splitlines()[1].split()[0])
            libs.append(lib)
        geo = geometry.validate(libs[0], "geometry" if is_c else geometry.ABI, inputs)
        fn = mesh_views.load(libs[1], "C17" if is_c else "full")
        for packet in cases.values():
            packet.reset()
            mesh_views.solve(fn, packet)
        functions[label] = (geo, fn)
    workloads = [("singleton", 8), ("cloud", 8), ("grid512", 4), ("relief8192", 1),
                 ("invalid_first8192", 1)]
    if args.weights:
        report["wall_ns"] = {}
        workloads = [("singleton", 160), ("cloud", 32), ("grid512", 16), ("grid8192", 4),
                     ("relief8192", 4), ("invalid_first8192", 4), ("invalid_last8192", 4)]
        report["repeats"] = dict(workloads)
    measure(functions, inputs, cases, workloads, args.rounds, report)
    direct = {"before": old, "after": args.stream}
    if args.reuse:
        report["body"] = body_study(folder, direct, inputs, functions["C17"][0], args.rounds)
    report["mesh_probes"] = mesh_probes(folder, direct, cases)
    return report


def live_study(args, folder):
    """Replay the exact native worker with no instrumentation or client traffic."""
    import resource
    import shutil
    import struct
    import sys
    from time import perf_counter_ns

    sys.path.insert(0, str(HERE.parent/"tools"))
    from test_seed_live_native import fp_worker
    tools = {name: os.environ.get(name) or shutil.which(name[5:].lower())
             for name in ("C100_LLC", "C100_LD")}
    loops = 250000
    src = folder/"live.c100"
    src.write_text("""module livebench;
i32 fold(i32 n){
    f64 x=1.0;
    while(n>0){x=(x+2.0)*1.0;n=n-1;}
    return cast<i32>(x);
}
""")
    report = dict(cpu=args.cpu, iterations=loops, rounds=args.rounds)
    packet = None
    workers = {}
    for label, compiler in (("before", args.live.resolve(strict=True)), ("after", args.stream)):
        module, packets, results = fp_worker(compiler, src, tools, f"call fold {loops}\nquit\n")
        assert results[0]["value"] == 2*loops+1 and len(packets) == 1
        if packet is not None:
            assert packets[0] == packet
        packet = packets[0]
        obj, worker = folder/(label+".o"), folder/label
        geometry.run(tools["C100_LLC"], "-filetype=obj", "-O=0", "-o", obj, "-", data=module)
        geometry.run(tools["C100_LD"], "-o", worker, obj)
        workers[label] = worker
        report[label] = dict(ir_bytes=len(module), object_bytes=obj.stat().st_size,
                             text_bytes=int(geometry.run("size", worker).splitlines()[1].split()[0]),
                             cpu_ms=[], wall_ms=[])

    def cpu():
        r = resource.getrusage(resource.RUSAGE_CHILDREN)
        return (r.ru_utime+r.ru_stime)*1000

    rng = Random(596)
    for i in range(args.rounds+1):
        order = list(workers)
        rng.shuffle(order)
        for label in order:
            initial = cpu()
            t = perf_counter_ns()
            reply = geometry.run(workers[label], data=packet)
            elapsed = (perf_counter_ns()-t)/1e6
            used = cpu()-initial
            assert struct.unpack("<4i", reply) == (259, 0, 0, 2*loops+1)
            if i:
                report[label]["cpu_ms"].append(used)
                report[label]["wall_ms"].append(elapsed)
    for label in workers:
        for field in ("cpu_ms", "wall_ms"):
            report[label]["median_"+field] = median(report[label][field])
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream", type=Path, required=True)
    compare = parser.add_mutually_exclusive_group()
    compare.add_argument("--live", type=Path, metavar="OLD_STREAM",
                         help="compare emitted native live workers at shipping O0")
    compare.add_argument("--staging", type=Path, metavar="OLD_STREAM",
                         help="compare public views from two unmodified stream compilers")
    compare.add_argument("--chains", type=Path, metavar="OLD_STREAM",
                      help="measure NaN packing in the checked and public geometry calls")
    compare.add_argument("--reuse", type=Path, nargs=3,
                        metavar=("OLD_STREAM", "OLD_STAGE0", "NEW_STAGE0"),
                        help="compare unmodified compiler pairs and C17 on both workloads")
    compare.add_argument("--weights", type=Path, metavar="OLD_STREAM",
                         help="compare public geometry and mesh calls with C17 and separate wall samples")
    parser.add_argument("--rounds", type=int, default=31)
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--json", type=Path, required=True)
    args = parser.parse_args()
    if args.cpu not in os.sched_getaffinity(0) or args.rounds < 1:
        parser.error("select a permitted CPU and positive sample count")
    os.sched_setaffinity(0, {args.cpu})
    args.stream = args.stream.resolve(strict=True)
    if args.staging:
        args.staging = args.staging.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        run_study = chain_study if args.chains else reuse_study if args.reuse or args.weights else study
        if args.live:
            run_study = live_study
        args.json.write_text(json.dumps(run_study(args, Path(tmp)), indent=2) + "\n")
