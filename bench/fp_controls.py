"""Experiment with direct memory outputs for strict FP control reads."""
import argparse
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


def build(folder, compiler, workload, label, full):
    ir = geometry.run(compiler, "--c-api", data=(HERE/(workload+".c100")).read_bytes(),
                      env={"PATH": ""})
    if ir.count(REGISTER) != 1:
        raise ValueError("expected one unmodified FP helper")
    if label == "after":
        ir = ir.replace(REGISTER, MEMORY)
    if full:
        ir = geometry.run("opt", "-passes=default<O2>", "-S", "-o", "-", "-", data=ir)
    obj = folder/(label+workload+("-full" if full else "-fast")+".o")
    lib = obj.with_suffix(".so")
    geometry.run("llc", "-relocation-model=pic", "-filetype=obj", "-O=2", "-o", obj, "-", data=ir)
    geometry.run("ld", "-shared", "-z", "defs", obj, "-o", lib)
    return lib, int(geometry.run("size", obj).splitlines()[1].split()[0])


def study(args, folder):
    inputs = geometry.cases(512)
    cases = {}
    for name, vertices, faces, code in mesh_views.fixtures():
        data, _ = mesh.packet(name, vertices, faces, code)
        cases[name] = mesh_views.Buffers(data, code)
    rng = Random(846)
    report = {}
    for full in (False, True):
        fns = {}
        mode = "full" if full else "fast"
        row = report[mode] = dict(text={}, samples={})
        for label in ("before", "after"):
            lib, geo_size = build(folder, args.stream, "geometry", label, full)
            geo = geometry.validate(lib, geometry.ABI, inputs)
            lib, mesh_size = build(folder, args.stream, "mesh", label, full)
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=31)
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--json", type=Path, required=True)
    args = parser.parse_args()
    if args.cpu not in os.sched_getaffinity(0) or args.rounds < 1:
        parser.error("select a permitted CPU and positive sample count")
    os.sched_setaffinity(0, {args.cpu})
    args.stream = args.stream.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        args.json.write_text(json.dumps(study(args, Path(tmp)), indent=2) + "\n")
