"""Paired --bench-native processes for the checked tool-launch migration."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import resource
import subprocess
import tempfile


def cpu_us():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return round((usage.ru_utime + usage.ru_stime) * 1_000_000)


def measure(binary, paths, samples):
    start = cpu_us()
    result = subprocess.run(
        [binary, "--bench-native", *paths],
        input=f"call {samples} 1\ncall f98 7\n".encode(),
        stdout=subprocess.PIPE, env={"PATH": ""}, check=True, timeout=180)
    elapsed = cpu_us() - start
    run = json.loads(result.stdout)
    totals = run["totals"]
    phases = run["phase_totals_us"]
    if (run["engine"] != "standalone-native" or run["results"] != [8, 16]
            or run["samples"] != samples or run["warmup"] != 1
            or len(run["times_us"]) != samples or len(run["ready_us"]) != samples
            or run["reused"] != [99] * samples
            or totals["semantic_checked"] != samples or totals["native_emitted"] != samples
            or totals["semantic_reused"] != 99 * samples
            or totals["native_reused"] != 99 * samples
            or sum(phases.values()) != sum(run["times_us"])
            or sum(run["native_totals_us"].values()) != phases["native"]):
        raise RuntimeError(f"unexpected native work or timings: {run}")
    return {"command_cpu_us": elapsed, "report": run}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for side in ("before", "after"):
        parser.add_argument(side, type=Path, help="raw standalone compiler")
    for tool in ("llc", "ld"):
        parser.add_argument("--" + tool, type=Path,
                            default=os.environ.get("C100_" + tool.upper()),
                            required=not os.environ.get("C100_" + tool.upper()))
    parser.add_argument("--pairs", type=int, default=6)
    parser.add_argument("--samples", type=int, default=5)
    args = parser.parse_args()
    if args.pairs < 1 or not 1 <= args.samples <= 256:
        parser.error("require at least one pair and 1..256 samples")
    tools = [args.llc.absolute(), args.ld.absolute()]
    hosts = {"before": args.before.resolve(), "after": args.after.resolve()}
    report = {
        "platform": platform.platform(), "affinity": sorted(os.sched_getaffinity(0)),
        "versions": [subprocess.check_output([tool, "--version"], text=True).splitlines()[0]
                     for tool in tools],
        "sha256": {side: hashlib.sha256(binary.read_bytes()).hexdigest()
                   for side, binary in hosts.items()},
        "pairs": [],
    }
    with tempfile.TemporaryDirectory() as tmp:
        original, changed = [Path(tmp, name) for name in ("a.c100", "b.c100")]
        source = "module edit;\ni32 leaf(i32 n){return n+1;}\n" + "".join(
            f"i32 f{i}(i32 n){{return leaf(n);}}\n" for i in range(99))
        original.write_text(source)
        changed.write_text(source.replace("n+1", "n*2+2"))
        for i in range(args.pairs):
            pair = []
            for side in (reversed(hosts) if i % 2 else hosts):
                run = measure(hosts[side], [original, changed, *tools], args.samples)
                pair.append({"side": side, **run})
            report["pairs"].append(pair)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
