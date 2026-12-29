"""Measure geometry at its public ABI and separate mapping from private transfers."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from random import Random
import re
import resource
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns, thread_time_ns

from fp_controls import compile_ir
import geometry as geo


def controls(ir):
    # These serial, benchmark-only controls never leave the temporary directory.
    # The ABI still validates each claim. Removing the invocation leaves three
    # side-effecting transfers and an unchanged private destination.
    copies, n = re.subn(rb"^call void @f\d+\(i32 0, ptr %api, .*\)\n", b"", ir, flags=re.M)
    mapping, m = re.subn(rb'^%x\d+ = call .*asm sideeffect "rep movsq".*\n', b"", copies, flags=re.M)
    if (n, m) != (1, 3):
        raise ValueError("unexpected geometry call or transfer count")
    return copies, mapping


def serial(ir):
    # No release, denial, lifetime or concurrency semantics. This is a cost
    # estimate with one private test buffer per module and no parallel callers.
    if b"@stage37(" not in ir or ir.count(b'asm sideeffect "syscall"') != 2:
        raise ValueError("unexpected mapping implementation")
    ir, maps = re.subn(rb'^  %handle = call i64 asm sideeffect "syscall".*\n',
                       b'  %handle = ptrtoint ptr @test_storage to i64\n', ir, flags=re.M)
    ir, releases = re.subn(rb'^  %rc = call i64 asm sideeffect "syscall".*\n',
                           b'  %rc = add i64 0, 0\n', ir, flags=re.M)
    if (maps, releases) != (1, 1):
        raise ValueError("expected one mapping and one release")
    return ir + b"@test_storage = internal global [1048576 x i64] zeroinitializer, align 4096\n"


def children():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def build(folder, compilers, inputs, report, rounds):
    cc = os.getenv("CC", "cc")
    report["versions"] = {name: geo.run(name, "--version").decode().splitlines()[0]
                          for name in (cc, "opt", "llc", "ld")}
    report["compilers"] = {k: geo.digest(v) for k, v in compilers.items()}
    source = geo.SOURCE.encode()
    report["source"] = sha256(source).hexdigest()
    lib, _, _ = geo.build(folder/"C17", "C17", {"C17": cc})
    functions = {"C17": geo.validate(lib, "geometry", inputs)}
    sizes = report["text_bytes"] = {"C17": int(geo.run("size", lib).splitlines()[1].split()[0])}
    costs = report["build_us"] = {k: [] for k in compilers}
    modules = {}
    rng = Random(674)
    for i in range(rounds+1):
        for name in rng.sample(list(compilers), len(compilers)):
            compiler = compilers[name]
            obj = folder/(name+".o")
            cpu, wall = children(), perf_counter_ns()
            ir = geo.run(compiler, "--c-api", data=source, env={"PATH": ""})
            lib = compile_ir(ir, obj)
            elapsed = (perf_counter_ns()-wall)//1000
            used = round((children()-cpu)*1e6)
            if modules.setdefault(name, ir) != ir:
                raise ValueError("unstable emission")
            if i:
                costs[name].append([used, elapsed])
    copies, mapping = controls(modules["before"])
    extra = {"mapping": mapping, "transfers": copies}
    for name, ir in modules.items():
        extra[name+"-serial"] = serial(ir)
    for name, ir in {**modules, **extra}.items():
        lib = folder/(name+".so")
        if name in extra:
            compile_ir(ir, folder/(name+".o"))
        sizes[name] = int(geo.run("size", lib).splitlines()[1].split()[0])
        if name in ("mapping", "transfers"):
            functions[name] = geo.load(lib, geo.ABI)
        else:
            functions[name] = geo.validate(lib, geo.ABI, inputs)
    return functions


def study(args, folder):
    report = dict(cpu=args.cpu, rounds=args.rounds, samples={})
    inputs = geo.cases(512)
    functions = build(folder, {"before": args.before, "after": args.after},
                      inputs, report, args.builds)
    rng = Random(201)
    for name, n in [("singleton", 120), ("cloud", 32)]:
        src, dst, data = inputs[name]
        sample = report["samples"][name] = dict(inputs=data, repeats=n, per_call_ns={})
        values = sample["per_call_ns"]
        for i in range(args.rounds+3):
            for label in rng.sample(list(functions), len(functions)):
                fn = functions[label]
                call = geo.Call(src, dst)
                initial, params = bytes(call.b), call.args
                status = 0
                wall, cpu = perf_counter_ns(), thread_time_ns()
                for _ in range(n):
                    status |= fn(*params)
                used, elapsed = thread_time_ns()-cpu, perf_counter_ns()-wall
                if label in ("mapping", "transfers"):
                    if status or bytes(call.a) != call.input or bytes(call.b) != initial:
                        raise ValueError("mapping control changed caller data")
                else:
                    call.verify(status)
                if i >= 3:
                    values.setdefault(label, []).append([round(used/n), round(elapsed/n)])
        print(name, {k: median(p[0] for p in v) for k, v in values.items()}, flush=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--rounds", type=int, default=41)
    parser.add_argument("--builds", type=int, default=9)
    parser.add_argument("--json", required=True, type=Path)
    args = parser.parse_args()
    if args.cpu not in os.sched_getaffinity(0) or min(args.rounds, args.builds) < 1:
        parser.error("select an available CPU and positive sample counts")
    os.sched_setaffinity(0, {args.cpu})
    with TemporaryDirectory() as tmp:
        args.json.write_text(json.dumps(study(args, Path(tmp)), indent=2)+"\n")
