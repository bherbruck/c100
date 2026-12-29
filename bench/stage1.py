"""Measure only the temporary compiler and its translation of the seed."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import subprocess
import tempfile
import time


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def usage_ns():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return round((usage.ru_utime + usage.ru_stime) * 1e9)


def measure(args, data=None):
    cpu = usage_ns()
    start = time.perf_counter_ns()
    p = subprocess.run(args, input=data, capture_output=True, timeout=600, check=True)
    times = dict(cpu_ns=usage_ns()-cpu, wall_ns=time.perf_counter_ns()-start)
    if p.stderr:
        raise ValueError((args, p.stderr[:500]))
    return p.stdout, times


def study(args, root):
    llc = os.environ.get("C100_LLC", "llc")
    ld = os.environ.get("C100_LD", "ld")
    source = args.seed.read_bytes()
    module, emit = measure([args.stream, "--compiler"], source)
    if not module:
        raise ValueError("missing first-generation IR")
    report = dict(schema=1, runner=digest(Path(__file__)), stream=digest(args.stream),
                  source=digest(args.seed), source_bytes=len(source),
                  stage1_ir=hashlib.sha256(module).hexdigest(), stage1_emit=emit,
                  affinity=sorted(os.sched_getaffinity(0)), trials=[],
                  tools={t:subprocess.check_output([t, "--version"], timeout=10, text=True).splitlines()[0]
                         for t in (llc, ld)})
    expected = None
    binaries = {}
    exe = root / "stage1"
    obj = root / "stage1.o"
    for i in range(args.rounds):
        for level in ((2, 0) if i % 2 == 0 else (0, 2)):
            output, codegen = measure([llc, "-filetype=obj", f"-O={level}", "-o", obj, "-"], module)
            if output or not obj.stat().st_size:
                raise ValueError("unexpected code generator output")
            output, link = measure([ld, "-static", "-e", "_start", "--build-id=none",
                                    "--fatal-warnings", "-o", exe, obj])
            if output or not exe.stat().st_size:
                raise ValueError("unexpected linker output")
            result, translate = measure([exe, "--compiler"], source)
            if expected is None:
                expected = result
                report["stage2_ir"] = hashlib.sha256(result).hexdigest()
            if not result or result != expected:
                raise ValueError("second-generation IR mismatch")
            pair = (digest(obj), digest(exe))
            if pair != binaries.setdefault(level, pair):
                raise ValueError("nonrepeatable first-generation compiler")
            row = dict(round=i+1, level=level, codegen=codegen, link=link, translate=translate,
                       object=pair[0], executable=pair[1], executable_bytes=exe.stat().st_size)
            for key in ("cpu_ns", "wall_ns"):
                row[key] = codegen[key]+link[key]+translate[key]
            report["trials"].append(row)
            print(i+1, level, row["cpu_ns"]/1e9, row["wall_ns"]/1e9, flush=True)
            obj.unlink()
            exe.unlink()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream", type=Path, required=True)
    parser.add_argument("--seed", type=Path, default=Path("compiler/seed.c100"))
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("choose positive rounds")
    args.stream = args.stream.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="stage one ") as folder:
        report = study(args, Path(folder))
    args.output.write_text(json.dumps(report, indent=2)+"\n")


if __name__ == "__main__":
    main()
