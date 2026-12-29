"""Compare standalone project edits with a fixed source graph and interleaved compilers."""
import argparse
import hashlib
import json
from pathlib import Path
import resource
import shutil
import subprocess
import tempfile


def cpu():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def run(cli, root, edit, call, expected, count, samples, backend, guard):
    start = cpu()
    raw = subprocess.check_output(
        [cli, "bench", "--project", root, *guard, "--replace", *edit, *backend,
         "--samples", str(samples), "--warmup", "1", "--call", *call], timeout=180)
    elapsed = round((cpu() - start) * 1_000_000)
    row = json.loads(raw)
    totals = row["totals"]
    if (row["results"] != expected or len(row["times_us"]) != samples or
            totals["semantic_checked"] + totals["semantic_reused"] != count * samples or
            sum(row["times_us"]) != sum(row["phase_totals_us"].values())):
        raise ValueError(row)
    if guard and (totals["certificate_replays"] != samples or totals["proof_reused"] or
                  totals["semantic_reused"] != totals["ir_reused"]):
        raise ValueError(row)
    return dict(command_cpu_us=elapsed, **row)


def compare(args, root):
    (root / "main.c100").write_text(
        "module app; import mid; i32 entry(i32 x){return mid.step(x)+2;} i32 main(){return entry(39);}")
    (root / "mid.c100").write_text("module mid; import leaf; pub i32 step(i32 x){return leaf.f0(x);}")
    padding = " " * args.body_padding
    (root / "leaf.c100").write_text("module leaf;\n" + "".join(
        f"pub i32 f{i}(i32 n){{if(n<0){{return n;}} return n+1;{padding}}}\n" for i in range(args.leaf_functions)))
    sample = Path(__file__).resolve().parents[1] / "examples/project"
    engines = [("vm", args.samples, [])]
    if args.native_samples:
        engines.append(("native", args.native_samples,
                        ["--native", Path(args.llc).resolve(), Path(args.ld).resolve()]))
    builds = [("before", args.before), ("after", args.after)]
    hashes = {name: hashlib.sha256(path.with_name("c100-ir").read_bytes()).hexdigest()
              for name, path in builds}
    runs = []
    workloads = [
            ("example", sample, ("42) == 42", "41) == 41"), ["main"], [0, 0], 3),
            ("transitive", root, ("step(x)+2", "step(x)+4"), ["entry", "39"], [42, 44],
             args.leaf_functions + 3)]
    guard = []
    if args.qualified_calls:
        calls = "".join(f"x=leaf.f{i}(x);" for i in range(args.qualified_calls))
        (root / "main.c100").write_text(
            "module app; import leaf; i32 entry(i32 x){" + calls +
            "return x+2;} i32 main(){return entry(39);}")
        expected = [41 + args.qualified_calls, 43 + args.qualified_calls]
        workloads = [("qualified", root, ("x+2;", "x+4;"), ["entry", "39"], expected,
                      args.leaf_functions + 2)]
    if args.quotient:
        with (root / "main.c100").open("a") as src:
            src.write("#pure u32 midpoint(u32 a,u32 b) #requires(a<=b) "
                      "#ensures(a<=result && result<=b){return a+(b-a)/2;}")
        proof = root / "midpoint.cert"
        subprocess.run([args.before, "prove", root / "main.c100", "--certify", "midpoint",
                        "-o", proof], check=True, stdout=subprocess.DEVNULL, timeout=60)
        guard = ["--require-cert", "midpoint@ordered-quotient-v1", proof]
        workloads = [("guarded", root, ("step(x)+2", "step(x)+4"), ["entry", "39"], [42, 44],
                      args.leaf_functions + 4)]
    for workload, directory, edit, call, expected, count in workloads:
        for engine, samples, backend in engines:
            for pair in range(args.pairs):
                for name, cli in builds[::1 if pair % 2 == 0 else -1]:
                    row = run(cli, directory, edit, call, expected, count, samples, backend, guard)
                    runs.append(dict(workload=workload, build=name, pair=pair, **row))
    return dict(compiler_sha256=hashes, leaf_functions=args.leaf_functions,
                qualified_calls=args.qualified_calls, body_padding=args.body_padding, runs=runs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path, help="installed bin/c100 before the change")
    parser.add_argument("after", type=Path, help="installed bin/c100 after the change")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--qualified-calls", type=int, default=0,
                      help="number of distinct calls to imported leaf functions in the edited body")
    mode.add_argument("--quotient", action="store_true",
                      help="replay one identical supplied midpoint certificate on every edit")
    parser.add_argument("--llc", default=shutil.which("llc"))
    parser.add_argument("--ld", default=shutil.which("ld"))
    parser.add_argument("--pairs", type=int, default=2)
    parser.add_argument("--leaf-functions", type=int, default=128,
                        help="number of scalar definitions in the transitive dependency")
    parser.add_argument("--body-padding", type=int, default=0,
                        help="extra spaces inside each leaf body to isolate source comparisons")
    parser.add_argument("--samples", type=int, default=19)
    parser.add_argument("--native-samples", type=int, default=5, help="zero to omit native")
    args = parser.parse_args()
    if args.body_padding < 0 or args.body_padding * args.leaf_functions > 4*1024*1024:
        parser.error("expected nonnegative padding within the 4 MiB project limit")
    if args.leaf_functions < 1:
        parser.error("expected a positive number of leaf functions")
    if not 0 <= args.qualified_calls <= args.leaf_functions:
        parser.error("qualified calls must be between zero and the number of leaf functions")
    if args.pairs < 1 or not 1 <= args.samples <= 256 or not 0 <= args.native_samples <= 256:
        parser.error("expected positive pair count and valid sample counts")
    if args.native_samples and (not args.llc or not args.ld):
        parser.error("supply --llc and --ld or --native-samples 0")
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(compare(args, Path(work)), indent=2))
