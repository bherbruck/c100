#!/usr/bin/env python3
"""Profile the pinned 8af01d3e mesh snapshot. Never modifies a shipped compiler."""
import argparse
import ctypes as ct
from hashlib import sha256
import json
import os
from pathlib import Path
from random import Random
import resource
import subprocess
import sys
import tempfile

import mesh
import mesh_views as views


def run(*args, data=None):
    return subprocess.run(args, input=data, stdout=subprocess.PIPE, check=True).stdout


def subviews(src):
    """Try three checked xyz subviews in a private source copy."""
    src = src.replace("slice<f64> xyz, usize a, usize b, usize c",
                      "slice<f64> a, slice<f64> b, slice<f64> c")
    src = src.replace("face(xyz,a,b,c,", "face(view(xyz,a,a + 3),view(xyz,b,b + 3),view(xyz,c,c + 3),")
    for var in "abc":
        for offset in range(3):
            index = var if not offset else f"{var} + {offset}"
            src = src.replace(f"xyz[{index}]", f"{var}[{offset}]")
    return src


def compile_variants(folder, compiler, words=None):
    src = Path(mesh.__file__).resolve().parent
    source = (src / "mesh.c100").read_text()

    def optimize(text, stream=compiler):
        raw = run(stream, "--c-api", data=text.encode())
        return run("opt", "-passes=default<O2>", "-S", "-o", "-", "-", data=raw)

    opt = optimize(source)
    variant = optimize(subviews(source))
    control = (src / "mesh.c").read_bytes()
    if (sha256(opt).hexdigest() != "724655e4025199b02761cbc1a0f913a03fa75504757f7840c73d7291ea4edf4a"
            or sha256(variant).hexdigest() != "08e92c1fcd6233ecba81ae6233c4eb9cf3be84fc82c3712d7c5675cae85bd615"
            or sha256(control).hexdigest() != "d61602a865586f9044553bb458a2720c3cfd68c72cd87371cbe7746580bd1d9b"):
        raise ValueError("Probe positions require snapshot 8af01d3e and LLVM 19.1.7")

    marker = folder / "marker.c"
    marker.write_text("""
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <time.h>
#include <stdlib.h>
uint64_t slots[9];
__attribute__((visibility("hidden"))) void mark(int i) {
    struct timespec t;
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t)) abort();
    slots[i] = t.tv_sec * UINT64_C(1000000000) + t.tv_nsec;
}
""")
    modules = {"full": (opt, [255, 268, 642, 732, 764, 1041, 1112, 389, 390])}
    if words:
        bulk = optimize(source, words)
        if sha256(bulk).hexdigest() != "b222216e31911b67dcfbf8e0ef6bea672329e3c0d586eec65963addad70de9e1":
            raise ValueError("Unexpected LLVM module for word copies")
        modules["words"] = (bulk, [255, 268, 390, 482, 514, 792, 863, 290, 291])
    funcs = {}
    for probes in (False, True):
        label = "_probes" if probes else ""
        helpers = [marker] if probes else []
        targets = []
        for name, (ir, positions) in modules.items():
            lines = ir.decode().splitlines(keepends=True)
            if probes:
                # Boundaries before mmap, execution, preflight, faces, area,
                # extrema, publication, munmap, and after munmap, respectively.
                for point, line in enumerate(positions):
                    lines[line - 1] = f"  call void @mark(i32 {point})\n" + lines[line - 1]
                lines.append("\ndeclare void @mark(i32) nounwind\n")
            obj = folder / "solve.o"
            run("llc", "-filetype=obj", "-O=2", "-relocation-model=pic", "-o", obj, "-",
                data="".join(lines).encode())
            full = folder / (name + label + ".so")
            if probes:
                run("cc", "-O2", "-fPIC", "-shared", "-Wl,-z,defs", obj, *helpers, "-o", full)
            else:
                run("ld", "-shared", "-z", "defs", obj, "-o", full)
            targets.append((name, full))

        lines = control.decode().splitlines(keepends=True)
        if probes:
            for point, line in enumerate([35, 41, 45, 47, 53], 2):
                lines[line - 1] = f"    mark({point});\n" + lines[line - 1]
            lines.insert(0, "void mark(int);\n")
        c17 = folder / ("C17" + label + ".so")
        run("cc", "-std=c17", "-O3", "-DMESH_VIEWS", "-ffp-contract=off", "-fno-fast-math",
            "-fPIC", "-shared", "-x", "c", "-", *helpers, "-o", c17,
            data="".join(lines).encode())
        for tag, lib in [*targets, ("C17", c17)]:
            slots = (ct.c_uint64 * 9).in_dll(ct.CDLL(str(lib)), "slots") if probes else None
            funcs[tag + label] = (views.load(lib, "C17" if tag == "C17" else "full"), slots)
    if words:
        return funcs
    lib = folder / "subviews.so"
    run("llc", "-filetype=obj", "-O=2", "-relocation-model=pic", "-o", obj, "-", data=variant)
    run("ld", "-shared", "-z", "defs", obj, "-o", lib)
    funcs["subviews"] = (views.load(lib, "full"), None)
    return funcs


def study(funcs):
    packets = {}
    for name, vertices, faces, code in views.fixtures():
        data, _ = mesh.packet(name, vertices, faces, code)
        packet = views.Buffers(data, code)
        for fn, _ in funcs.values():
            packet.reset()
            views.solve(fn, packet)
        packets[name] = packet
    rng = Random(543)
    samples = {}
    for name in ["grid8192", "relief8192", "grid512", "invalid_first8192", "invalid_last8192"]:
        packet = packets[name]
        cases = samples[name] = {label: [] for label in funcs}
        for i in range(104):
            for label in rng.sample(list(funcs), len(funcs)):
                fn, slots = funcs[label]
                packet.reset()
                if slots is not None:
                    slots[:] = [0] * 9
                wall, cpu = views.elapsed(lambda: packet.call(fn))
                packet.verify()
                row = [wall, cpu]
                if slots is not None:
                    marks = list(slots)
                    if packet.code:
                        if label.startswith("C17"):
                            marks = []
                        else:
                            marks = marks[:3] + marks[6:]
                    elif label.startswith("C17"):
                        marks = marks[2:7]
                    if marks and (0 in marks or sorted(marks) != marks or marks[-1] - marks[0] > cpu):
                        raise ValueError((name, label, marks, cpu))
                    row += [b - a for a, b in zip(marks, marks[1:])]
                if i >= 3:
                    cases[label].append(row)
    # Use longer uninstrumented batches for getrusage's coarser CPU split.
    batches = {}
    for name in samples:
        packet = packets[name]
        reps = 128 if name == "grid512" else 32
        order = [label for label, (_, slots) in funcs.items() if slots is None]
        records = {label: [] for label in order}
        batches[name] = {"calls": reps, "samples": records}
        for i in range(26):
            for label in rng.sample(order, len(order)):
                fn, _ = funcs[label]
                packet.reset()
                start = resource.getrusage(resource.RUSAGE_THREAD)
                wall, cpu = views.elapsed(lambda: packet.call(fn), reps)
                end = resource.getrusage(resource.RUSAGE_THREAD)
                packet.verify()
                if i >= 3:
                    user = round((end.ru_utime - start.ru_utime) * 1e6)
                    system = round((end.ru_stime - start.ru_stime) * 1e6)
                    records[label].append([wall, cpu, user, system])
    return {"checked": list(packets), "single": samples, "batches": batches}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream", type=Path, required=True)
    parser.add_argument("--words", type=Path, help="compare 64-bit word copies instead of subviews")
    parser.add_argument("--cpu", type=int, required=True)
    args = parser.parse_args()
    os.sched_setaffinity(0, {args.cpu})
    with tempfile.TemporaryDirectory() as directory:
        result = study(compile_variants(Path(directory), args.stream.resolve(), args.words and args.words.resolve()))
    if args.words:
        result["words_sha256"] = sha256(args.words.read_bytes()).hexdigest()
    result["cpu"] = args.cpu
    result["stream_sha256"] = sha256(args.stream.read_bytes()).hexdigest()
    result["versions"] = {name: run(name, "--version").decode().strip().splitlines()[0]
                          for name in ("opt", "llc", "ld", "cc")}
    json.dump(result, sys.stdout, separators=(",", ":"))
    print()
