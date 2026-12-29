"""Compare two std.utf8/std.json revisions with one fixed standalone compiler."""
import argparse
import json
import os
from pathlib import Path
import platform
import random
import shutil
from statistics import median
import struct
import tempfile

from text import HERE, ROOT, SYMBOLS, corpora, digest, edge_cases, fixture, invoke, trial, verify

COUNT = """
pub #effects(external_write) void tally(slice<u8> src, slice_mut<u32> dst) {
    match (utf8.validate(src)) {
        Ok(n) => { dst[0] = cast<u32>(n); }
        Err(e) => { dst[0] = 1114112; }
    }
}
"""


def tally(src):
    try:
        count = len(src.decode("utf-8"))
    except UnicodeDecodeError:
        count = 0x110000
    return "tally", src, struct.pack("<I", count)


def compare(args, folder):
    SYMBOLS["tally"] = "c100abi2_textbench_5_tally_vSAMI"
    inputs = corpora()
    mixed = inputs["utf8"][1]
    inputs["mixed-count"] = tally(mixed)
    inputs["ascii-count"] = tally(b"A" * len(mixed))
    inputs["json-spaced"] = fixture("parse", b' [ 0 , { "a" : true } , [] ] \n' * 1024)
    inputs["json-compact"] = fixture("parse", b'[0,{"a":true},[]]\n' * 1024)
    checks = list(edge_cases())
    checks.extend([tally(src) for op, src, _ in checks if op == "scan"])
    checks.extend(inputs.values())
    source = folder/"text.c100"
    source.write_text((HERE/"text.c100").read_text() + COUNT)
    modules = ("std/utf8.c100", "std/json.c100")
    report = dict(schema=1, cpu=args.cpu, rounds=args.rounds, repetitions=16, warmup=2, seed=210,
                  machine=platform.platform(), model=next((s.split(":")[1].strip()
                      for s in Path("/proc/cpuinfo").read_text().splitlines()
                      if s.startswith("model name")), "unknown"),
                  compiler=invoke(args.standalone, "--version").strip(),
                  engine_sha256=digest((args.standalone.parent/"c100-ir").read_bytes()),
                  baseline=invoke("git", "-C", ROOT, "rev-parse", "--verify",
                                  "--end-of-options", args.baseline+"^{commit}").strip(),
                  candidate=invoke("git", "-C", ROOT, "rev-parse", "--verify",
                                   "--end-of-options", args.candidate+"^{commit}").strip(),
                  source_sha256=digest(source.read_bytes()), modules={}, cases={}, runs={})
    for label, (op, src, dst) in inputs.items():
        (folder/label).write_bytes(struct.pack("<II", len(src), len(dst)//4) + src + dst)
        report["cases"][label] = dict(bytes=len(src), src=digest(src), dst=digest(dst))
    host = folder/"host"
    invoke(os.getenv("CC", "gcc"), "-std=c17", "-O2", HERE/"text-host.c", "-ldl", "-o", host)
    compiler = folder/"bin/c100"
    shutil.copytree(args.standalone.parent, compiler.parent)
    shutil.copytree(args.standalone.parent.parent/"std", folder/"std")
    for version in ("before", "after"):
        for path in modules:
            revision = report["baseline" if version == "before" else "candidate"]
            content = invoke("git", "-C", ROOT, "show", revision+":"+path).encode()
            (folder/path).write_bytes(content)
            report["modules"].setdefault(version, {})[path] = digest(content)
        for mode, pipeline in (("fast", "codegen"), ("full", "default<O2>")):
            env = dict(os.environ, C100_OPT="off" if mode == "fast" else args.opt)
            info = json.loads(invoke(compiler, "toolchain", env=env))
            if info["pipeline"] != pipeline or info["level"] != 2:
                raise ValueError(info)
            report[mode] = info
            api = folder/(version+mode)
            invoke(compiler, "build", source, "--c-api", "--opt", "2", "-o", api, env=env)
            verify(mode, api/"libc100.so", checks)
    rng = random.Random(report["seed"])
    pairs = [(mode, label) for mode in ("fast", "full") for label in inputs]
    for _ in range(args.rounds):
        for mode, label in rng.sample(pairs, len(pairs)):
            record = report["runs"].setdefault(mode+"-"+label, {"order": [], "before": [], "after": []})
            order = rng.sample(["before", "after"], 2)
            record["order"].append(order[0])
            for version in order:
                cmd = [folder/(version+mode)/"libc100.so", SYMBOLS[inputs[label][0]], folder/label]
                row = trial(host, cmd, report["warmup"], report["repetitions"])
                record[version].append(row["cpu_ns"])
    for key, record in sorted(report["runs"].items()):
        old, new = (median(record[k])/16000 for k in ("before", "after"))
        print(f"{key:20s} {old:8.2f} -> {new:8.2f} us, {new/old-1:+.1%}")
    args.output.write_text(json.dumps(report, indent=2)+"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--standalone", required=True, type=Path)
    parser.add_argument("--baseline", required=True, help="git revision of previous std library")
    parser.add_argument("--candidate", default="HEAD", help="git revision of changed std library")
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--rounds", type=int, default=15)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.opt = shutil.which(os.environ.get("C100_OPT") or "opt")
    if args.rounds < 1 or not args.opt:
        parser.error("need positive rounds and a matching LLVM opt in C100_OPT")
    args.standalone = args.standalone.resolve()
    os.sched_setaffinity(0, {args.cpu})
    with tempfile.TemporaryDirectory(prefix="text-stdlib-") as work:
        compare(args, Path(work))
