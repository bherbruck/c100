"""Measure identical x86-64 transform bytes at all offsets in a 64-byte line."""
import argparse
import json
import os
from pathlib import Path
import platform
import random
import subprocess
import tempfile

from combined import HERE, metadata, sha, split_program
from entry_cost import measure
from pipeline import OPT, LLC


def run(root, args):
    def call(*cmd, data=None):
        return subprocess.check_output(cmd, input=data)

    source = (HERE / "combined.c100").read_text()
    script = root / "join.ld"
    # Keep relative displacements, including the jump table, invariant.
    script.write_text("SECTIONS { .c100test : { *(.text) *(.rodata) } }\n")
    driver = root / "driver.o"
    call("gcc", "-O2", "-DC100", "-c", HERE / "frame_driver.c", "-o", driver)
    ref = root / "ref.o"
    call("clang", "-O2", "-std=c17", "-c", HERE / "combined.c", "-o", ref)
    oracle = root / "reference"
    call("gcc", "-O2", "-no-pie", HERE / "frame_driver.c", ref, "-o", oracle)
    versions = {name: call(name, "--version").decode().splitlines()[0]
                for name in ("gcc", "clang", "opt", "llc", "ld", "objcopy")}
    rng = random.Random(args.seed)
    results = {}
    for layout, text in [("combined", source), ("split", split_program(source))]:
        ir = call(args.compiler, "--transform", data=text.encode())
        optimized = call("opt", *OPT, data=ir)
        obj, joined, aligned = (root / name for name in ("test.o", "joined.o", "aligned.o"))
        obj.write_bytes(call("llc", *LLC, "-o", "-", "-", data=optimized))
        info = metadata(obj)
        if info["nm_u"]:
            raise RuntimeError(info)
        call("ld", "-r", "-T", script, obj, "-o", joined)
        call("objcopy", "--set-section-alignment", ".c100test=1", joined, aligned)
        programs = {}
        blob = None
        for offset in range(64):
            name = str(offset)
            exe = root / name
            address = 0x500000 + offset
            call("gcc", "-no-pie", f"-Wl,--section-start=.c100test={address:#x}",
                 driver, aligned, "-o", exe)
            raw = root / "section"
            call("objcopy", "--dump-section", f".c100test={raw}", exe)
            line, = [s for s in call("objdump", "-h", exe).splitlines()
                     if b" .c100test " in s]
            if int(line.split()[3], 16) != address:
                raise RuntimeError(line)
            if blob is None:
                blob = raw.read_bytes()
            if not blob or raw.read_bytes() != blob:
                raise RuntimeError(f"{layout} at {offset} has different linked bytes")
            programs[name] = exe
        programs["C"] = oracle
        print(layout, len(blob), sha(blob), flush=True)
        results[layout] = dict(object=info, linked_bytes=len(blob), linked_sha256=sha(blob),
                               ir_sha256=sha(ir), timings=measure(programs, 96, args.rounds, rng))
    return dict(rounds=args.rounds, cpu=args.cpu, versions=versions, platform=platform.platform(),
                seed=args.seed, results=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--json", type=Path, required=True)
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--seed", type=int, default=3160)
    parser.add_argument("--rounds", type=int, default=31)
    args = parser.parse_args()
    if args.cpu not in os.sched_getaffinity(0) or args.rounds < 1:
        parser.error("choose a permitted CPU and positive round count")
    if platform.machine() != "x86_64" or platform.system() != "Linux":
        parser.error("requires Linux x86-64 with GNU binutils")
    os.sched_setaffinity(0, {args.cpu})
    with tempfile.TemporaryDirectory() as directory:
        args.json.write_text(json.dumps(run(Path(directory), args), indent=2) + "\n")
