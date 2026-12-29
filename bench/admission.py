"""Measure the impact of inlining the ABI 2 admission check in both layouts."""
import argparse
import json
import os
from pathlib import Path
import random
import subprocess
import tempfile

from combined import HERE, metadata, split_program
from entry_cost import measure
from pipeline import OPT, LLC


def run(root, compiler, rounds, before=None):
    source = (HERE / "combined.c100").read_text()
    programs, objects = {}, {}
    for layout, text in [("combined", source), ("split", split_program(source))]:
        ir = subprocess.check_output([compiler, "--transform"], input=text.encode())
        if before:
            variants = [("before", subprocess.check_output([before, "--transform"], input=text.encode())),
                        ("after", ir)]
        else:
            line, = [x for x in ir.splitlines() if b"call i64 @admit44(" in x]
            if ir.count(line) != 1 or not line.endswith((b")", b") alwaysinline")):
                raise ValueError("unexpected transform wrapper")
            variants = [(tag, ir.replace(line, line.removesuffix(b" alwaysinline") + flag))
                        for tag, flag in [("ordinary", b""), ("outlined", b" noinline"),
                                          ("forced", b" alwaysinline")]]
        for tag, module in variants:
            name = layout + "-" + tag
            optimized = subprocess.check_output(["opt", *OPT], input=module)
            obj = root / (name + ".o")
            obj.write_bytes(subprocess.check_output(["llc", *LLC, "-o", "-", "-"], input=optimized))
            objects[name] = metadata(obj)
            if objects[name]["nm_u"]:
                raise ValueError(objects[name])
            programs[name] = root / name
            subprocess.run(["gcc", "-O2", "-no-pie", "-DC100", HERE / "frame_driver.c",
                            obj, "-o", programs[name]], check=True)
    ref = root / "reference.o"
    subprocess.run(["clang", "-O2", "-std=c17", "-c", HERE / "combined.c", "-o", ref], check=True)
    programs["C"] = root / "reference"
    subprocess.run(["gcc", "-O2", "-no-pie", HERE / "frame_driver.c", ref, "-o", programs["C"]], check=True)
    rng = random.Random(602)
    timings = {n: measure(programs, n, rounds, rng) for n in [96, 0, 1, 4, 8, 32, 64]}
    return dict(objects=objects, measurements=timings)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, help="pair two standalone compilers instead of toggling inlining")
    parser.add_argument("compiler", type=Path, help="standalone c100-ir")
    parser.add_argument("--rounds", type=int, default=31)
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--json", required=True, type=Path)
    args = parser.parse_args()
    if args.rounds < 1 or args.cpu not in os.sched_getaffinity(0):
        parser.error("choose an available CPU and a positive sample count")
    os.sched_setaffinity(0, {args.cpu})
    with tempfile.TemporaryDirectory(prefix="transform checks ") as tmp:
        data = run(Path(tmp), args.compiler.resolve(strict=True), args.rounds,
                   args.before.resolve(strict=True) if args.before else None)
    args.json.write_text(json.dumps(data, indent=2) + "\n")
