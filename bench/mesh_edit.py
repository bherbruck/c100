"""Measure a real imported normal edit through the first fully checked mesh."""
import argparse
from decimal import localcontext
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import platform
import resource
from statistics import median
import struct
from tempfile import TemporaryDirectory
from time import perf_counter_ns

import mesh

HERE = Path(__file__).resolve().parent


def inputs(folder):
    original = (HERE / "mesh.c100").read_text()
    flipped = original
    for slot, axis in enumerate("xyz"):
        old = f"dst[{slot}] = {axis} / norm;"
        if flipped.count(old) != 1:
            raise ValueError("normal calculation changed")
        flipped = flipped.replace(old, f"dst[{slot}] = -({axis} / norm);")

    vertices, triangles = mesh.grid(8, 4)
    with localcontext() as ctx:
        ctx.prec = 80
        answers, reference = mesh.oracle("grid64", vertices, triangles)
    packet = struct.pack("<II", len(vertices), len(triangles))
    packet += b"".join(struct.pack("<3d", *v) for v in vertices)
    packet += b"".join(struct.pack("<3I", *tri) for tri in triangles)
    # Every grid cell spans one unit of xy. There are no degenerate
    # triangles, so reversing the normal flips all three signs, even -0.
    if len(answers) != 263 or any(answers[i] <= 0 for i in range(3, 256, 4)):
        raise ValueError("expected 64 nondegenerate faces")
    reverse = [-v if i < 256 and i % 4 < 3 else v for i, v in enumerate(answers)]
    paths = [folder / "original.mesh", folder / "flipped.mesh"]
    for path, values in zip(paths, (answers, reverse)):
        path.write_bytes(packet + struct.pack("<263d", *values))
    return [original.encode(), flipped.encode()], paths, reference


def cpu_ns():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return round((usage.ru_utime + usage.ru_stime) * 1e9)


def stats(samples):
    return {key: dict(median_ms=median(row[key] for row in samples) / 1e6,
                      p95_ms=sorted(row[key] for row in samples)[math.ceil(.95 * len(samples)) - 1] / 1e6)
            for key in ("edit_ns", "build_ns", "run_ns", "total_ns", "child_build_cpu_ns", "child_run_cpu_ns")}


def measure(cli, work, pairs, revision):
    sources, packets, reference = inputs(work)
    app = work / "mesh_run.c100"
    app.write_bytes((HERE / "mesh_run.c100").read_bytes())
    kernel = work / "mesh.c100"
    exe = work / "mesh"
    tmp = work / "pending"
    toolchain = json.loads(mesh.run([cli, "toolchain"]))
    if toolchain["pipeline"] != "default<O2>":
        raise ValueError("matched llc and opt required for full O2")
    report = dict(schema=1, revision=revision, system=platform.platform(), toolchain=toolchain,
                  oracle=reference, cases={}, method="full standalone build after atomic imported source edit")
    if hasattr(os, "sched_getaffinity"):
        report["affinity"] = sorted(os.sched_getaffinity(0))
    report["sha256"] = {p.name: sha256(p.read_bytes()).hexdigest() for p in
                        (cli, cli.parent / "c100-ir", cli.parent / "c100-plan", app, *packets)}
    report["kernel_sha256"] = [sha256(s).hexdigest() for s in sources]
    for level in ("0", "2"):
        build = [cli, "build", app, "--linux-loopback", "--opt", level, "-o", exe]
        run = [exe, "--input-file"]
        kernel.write_bytes(sources[0])
        mesh.run(build)
        mesh.run([*run, packets[0]])
        # Reject an invalid imported edit and require the old image to work.
        before = exe.read_bytes()
        kernel.write_bytes(sources[0].replace(b"x / norm;", b"missing / norm;"))
        mesh.run(build, expected=1)
        if exe.read_bytes() != before:
            raise ValueError("rejected build changed the executable")
        mesh.run([*run, packets[0]])
        kernel.write_bytes(sources[0])
        samples = []
        for i in range(2 * (pairs + 1)):
            index = 1 - i % 2
            c0 = cpu_ns()
            t0 = perf_counter_ns()
            tmp.write_bytes(sources[index])
            os.replace(tmp, kernel)
            t1 = perf_counter_ns()
            mesh.run(build)
            t2 = perf_counter_ns()
            c1 = cpu_ns()
            mesh.run([*run, packets[index]])
            t3 = perf_counter_ns()
            c2 = cpu_ns()
            # Outside timing, ensure a stale image or stale oracle fails.
            mesh.run([*run, packets[1 - index]], expected=7)
            if i >= 2:
                samples.append(dict(flipped=bool(index), edit_ns=t1-t0, build_ns=t2-t1,
                                    run_ns=t3-t2, total_ns=t3-t0,
                                    child_build_cpu_ns=c1-c0, child_run_cpu_ns=c2-c1))
        report["cases"]["O"+level] = dict(warmup_pairs=1, samples=samples,
                                            rejected_edit_preserved_image=True, stats=stats(samples))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--standalone", type=Path, required=True)
    parser.add_argument("--pairs", type=int, default=12)
    parser.add_argument("--compiler-revision")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.pairs < 1:
        parser.error("need at least one pair of edits")
    with TemporaryDirectory() as d:
        result = measure(args.standalone.resolve(), Path(d), args.pairs, args.compiler_revision)
    data = json.dumps(result, indent=2, allow_nan=False)
    if args.output:
        args.output.write_text(data + "\n")
    else:
        print(data)
