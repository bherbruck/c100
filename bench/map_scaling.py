"""Compare equal-work serial and parallel synchronous maps on one or more CPUs."""
import argparse
import json
import os
from pathlib import Path
import platform
from random import Random
import shutil
import resource
import struct
import subprocess
import tempfile
import time

from pool import digest, instrument, native_tools, summary

HERE = Path(__file__).resolve().parent
CASES = {"tiny": [0]*3, "copy": [0]*256, "uniform": [128]*256, "skew": [0]*255+[32768]}
WIDTHS = (1, 3)
SEED = 8491


def fixture(name):
    # The low ten bits distinguish jobs even in a zero-iteration batch.
    src = [steps*1024+i+1 for i, steps in enumerate(CASES[name])]
    expected = []
    for value in src:
        y = value
        for _ in range(value // 1024):
            y = (y % 65521)*251 + 17
        expected.append(y)
    return src, expected


def program(name, width, calls):
    src, expected = fixture(name)
    n = len(src)
    return f"""module jobs;
#pure #terminates
u32 job(u32 x) {{
    u32 n=x/1024;
    u32 i=0;
    u32 y=x;
    while(i<n)
        #invariant(i<=n)
        #decreases(n-i)
    {{
        y=(y%65521)*251+17;
        i=i+1;
    }}
    return y;
}}

i32 main() {{
    u32[{n}] src=[{','.join(map(str, src))}];
    u32[{n}] dst=[{','.join(['0']*n)}];
    u32[{n}] expected=[{','.join(map(str, expected))}];
    usize i=0;
    while(i<{calls}) {{
        parallel_map(view(src,0,{n}),view_mut(dst,0,{n}),job,{width});
        usize j=0;
        while(j<{n}) {{
            #check(dst[j]==expected[j]);
            dst[j]=0;
            j=j+1;
        }}
        i=i+1;
    }}
    return 42;
}}
""".encode()

def packet(case, width, calls):
    src, expected = fixture(case)
    # Zero poisons all public destinations between calls. Distinct
    # expected values also catch any out-of-order publication.
    if min(expected) <= 0 or len(set(expected)) != len(expected):
        raise ValueError("ambiguous job outputs")
    return struct.pack(f"<{3 + 2*len(src)}I", len(src), width, calls, *src, *expected)


def controls(root, report):
    result = {}
    for name, compiler, source, flags in (
        ("C17", os.getenv("CC", "cc"), "map_scaling.c", ["-std=c17", "-O3", "-pthread"]),
        ("C++20", os.getenv("CXX", "c++"), "map_scaling.c",
         ["-x", "c++", "-std=c++20", "-O3", "-pthread"]),
        ("Rust", os.getenv("RUSTC", "rustc"), "map_scaling.rs",
         ["--edition=2021", "-C", "opt-level=3", "-C", "panic=abort"])):
        if not shutil.which(compiler):
            report["unsupported"][name] = f"{compiler} unavailable"
            continue
        exe = root/name
        report["tools"][name] = dict(version=version(compiler), flags=flags)
        subprocess.run([compiler, *flags, HERE/source, "-o", exe], timeout=120, check=True)
        result[name] = exe
    return result


def version(tool):
    return subprocess.check_output([tool, "--version"], timeout=10, text=True).splitlines()[0]


def build(args, root, report):
    common = {} if args.standalone_only else controls(root, report)
    if args.stage0:
        report["tools"]["stage0"] = dict(version=version(args.stage0),
                                          sha256=digest(args.stage0.read_bytes()))
        report["tools"]["clang"] = version(os.getenv("C100_CLANG", "clang"))
        report["unsupported"]["stage0_intervals"] = "Native process only, no batch timer"
    elif not args.standalone_only:
        report["unsupported"]["stage0"] = "No stage zero supplied"
    tools = native_tools()
    for tool, executable in tools.items():
        report["tools"][tool] = version(executable)
    for case in CASES:
        for width in WIDTHS:
            key = f"{case}-{width}"
            source = program(case, width, args.calls)
            data = packet(case, width, args.calls)
            meta = report["cases"][key] = dict(jobs=len(CASES[case]), workers=width,
                steps=sum(CASES[case]), source=digest(source), packet=digest(data), executables={})
            programs = dict(common)
            if args.stage0:
                path = root/(key+".c100")
                path.write_bytes(source)
                programs["stage0"] = root/(key+"-stage0")
                subprocess.run([args.stage0, "build", path, "--opt", "2", "-o", programs["stage0"]],
                               timeout=120, check=True)
            ir = subprocess.check_output([args.stream, "--print-result"], input=source,
                                         timeout=60, env={"PATH": ""})
            timed = instrument(ir, args.calls)
            for mode in ("fast", "full"):
                module = timed
                if mode == "full":
                    module = subprocess.check_output([tools["opt"], "-passes=default<O2>", "-S", "-o", "-", "-"],
                                                     input=module, timeout=90)
                obj = root/"map.o"
                exe = root/(key+"-"+mode)
                subprocess.run([tools["llc"], "-O=2", "-filetype=obj", "-o", obj, "-"],
                               input=module, timeout=90, check=True)
                subprocess.run([tools["ld"], "-static", "--build-id=none", "-e", "_start", obj, "-o", exe],
                               timeout=30, check=True)
                programs[mode] = exe
            for tag, exe in programs.items():
                meta["executables"][tag] = digest(exe.read_bytes())
                yield key+"-"+tag, (exe, data if tag in common else b"", tag == "stage0")


def child_cpu_ns():
    cpu = resource.getrusage(resource.RUSAGE_CHILDREN)
    return round((cpu.ru_utime + cpu.ru_stime)*1e9)


def run(spec, calls):
    exe, data, stage0 = spec
    cpu = child_cpu_ns()
    start = time.perf_counter_ns()
    p = subprocess.run([exe], capture_output=True, input=data, timeout=60)
    elapsed = time.perf_counter_ns()-start
    cpu = child_cpu_ns()-cpu
    if stage0:
        if (p.returncode, p.stdout, p.stderr) != (42, b"", b""):
            raise ValueError((exe, p.returncode, p.stdout[:80], p.stderr[:160]))
        return [elapsed, cpu]
    if p.returncode or p.stdout != b"42\n" or len(p.stderr) != 8*calls:
        raise ValueError((exe, p.returncode, p.stdout[:80], p.stderr[:160]))
    stamps = struct.unpack(f"<{calls}Q", p.stderr)
    if not min(stamps) or sum(stamps) > elapsed:
        raise ValueError((exe, "bad batch timing", stamps, elapsed))
    return [elapsed, cpu, *stamps]


def range_program(n, calls):
    # Packed byte arrays reach the range threshold without a large frame.
    return f"""module wide;
#pure #terminates u8 job(u8 x){{return x;}}
i32 main(){{
    u8[{n}] src=[{','.join(str(k%251+1) for k in range(n))}];
    u8[{n}] dst=[{','.join('0' for _ in range(n))}];
    usize i=0;
    while(i<{calls}){{
        parallel_map(src,dst,job,3);
        usize j=0;
        while(j<{n}){{#check(dst[j]==src[j]);dst[j]=0;j=j+1;}}
        i=i+1;
    }}
    return 42;
}}""".encode()


def range_build(args, root, report):
    tools = native_tools()
    report["baseline"] = digest(args.range_baseline.read_bytes())
    for key, tool in tools.items():
        report["tools"][key] = version(tool)
    for n in (2047, 2048, 2049, 3072):
        src = range_program(n, args.calls)
        for policy, flag in (("threads", "--threads-result"), ("processes", "--print-result")):
            key = f"{policy}-{n}"
            meta = report["cases"][key] = dict(source=digest(src), executables={})
            for tag, compiler in (("before", args.range_baseline), ("after", args.stream)):
                ir = subprocess.check_output([compiler, flag], input=src, env={"PATH": ""}, timeout=60)
                module = subprocess.check_output([tools["opt"], "-passes=default<O2>", "-S", "-o", "-", "-"],
                                                 input=instrument(ir, args.calls), timeout=120)
                exe = root / (key + "-" + tag)
                obj = root / "map.o"
                subprocess.run([tools["llc"], "-O=2", "-filetype=obj", "-o", obj, "-"],
                               input=module, check=True, timeout=120)
                subprocess.run([tools["ld"], "-static", "--build-id=none", "-e", "_start", obj, "-o", exe],
                               check=True, timeout=30)
                meta["executables"][tag] = digest(exe.read_bytes())
                yield exe.name, (exe, b"", False)


def study(args, root, report):
    builder = range_build if args.range_baseline else build
    programs = dict(builder(args, root, report))
    for spec in programs.values():
        run(spec, args.calls)
    if args.check:
        return
    rng = Random(SEED)
    samples = {name: [] for name in programs}
    for _ in range(args.rounds):
        order = rng.sample(list(programs), len(programs))
        report["order"].append(order)
        for name in order:
            samples[name].append(run(programs[name], args.calls))
    report["observations_ns"] = samples
    for name, trials in samples.items():
        row = report["summary"][name] = dict(process=summary([x[0] for x in trials]),
                                             cpu=summary([x[1] for x in trials]))
        if len(trials[0]) > 2:
            row.update(first=summary([x[2] for x in trials]),
                       warm=summary([v for x in trials for v in x[3:]]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream", type=Path, required=True)
    parser.add_argument("--stage0", type=Path)
    parser.add_argument("--range-baseline", type=Path, help="compare packed maps against this standalone stream compiler")
    parser.add_argument("--standalone-only", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--rounds", type=int, default=9)
    parser.add_argument("--calls", type=int, default=13, help="first batch plus warm batches")
    parser.add_argument("--compiler-revision")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not args.check and not args.output:
        parser.error("timing requires --output")
    if args.rounds < 1 or not 2 <= args.calls <= 128:
        parser.error("choose positive rounds and 2 through 128 calls")
    if args.range_baseline:
        args.range_baseline = args.range_baseline.resolve(strict=True)
        args.standalone_only = True
    if args.stage0 and args.standalone_only:
        parser.error("--standalone-only excludes --stage0")
    args.stream = args.stream.resolve(strict=True)
    if args.stage0:
        args.stage0 = args.stage0.resolve(strict=True)
    sources = ["map_scaling.py", "pool.py"]
    if not args.standalone_only:
        sources.extend(["map_scaling.c", "map_scaling.rs"])
    report = dict(schema=1, compiler_revision=args.compiler_revision, stream=digest(args.stream.read_bytes()),
                  sources={n:digest((HERE/n).read_bytes()) for n in sources}, platform=platform.platform(),
                  cpu=next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                           if line.startswith("model name")), affinity=sorted(os.sched_getaffinity(0)),
                  seed=SEED, rounds=args.rounds, calls=args.calls, tools={}, cases={}, unsupported={},
                  order=[], summary={})
    try:
        with tempfile.TemporaryDirectory(prefix="map scaling ") as folder:
            study(args, Path(folder), report)
    except Exception as exc:
        report["failure"] = str(exc)
        raise
    finally:
        if args.output:
            args.output.write_text(json.dumps(report, separators=(",", ":"))+"\n")
    print("Verified", sum(len(row["executables"]) for row in report["cases"].values()), "map variants")
    if report["unsupported"]:
        print("Unsupported", report["unsupported"])


if __name__ == "__main__":
    main()
