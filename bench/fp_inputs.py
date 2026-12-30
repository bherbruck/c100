"""Time strict numerical loops after an opaque input call at full optimization."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from random import Random
import resource
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

N = 1000003
# Expected bits from rounding the input and then each addition separately.
CASES = {
    "step64": (64, False, 4698119536946184192),
    "step32": (32, False, 1234736798),
    "cast64": (64, True, 4805179564791383552),
    "cast32": (32, True, 1434319235),
}


def sources(width, cast, bits, launch=False):
    term = f"cast<f{width}>(16777216+i)" if cast else "1.25"
    declaration = "" if launch else "#extern_c i32 elapsed();\n"
    program = f"""module inputs;
#extern_c i32 count();
{declaration}i32 main(){{
    i32 n=count();
    i32 i=0;
    f{width} sum=0.0;
    while(i<n){{
        sum=sum+{term};
        i=i+1;
    }}
    #check(f{width}_bits(sum)=={bits});
    return {"0" if launch else "elapsed()"};
}}
"""
    ty = "double" if width == 64 else "float"
    term = f"({ty})(16777216+i)" if cast else "1.25f"
    declaration = "" if launch else "int32_t c100_import_elapsed(void);\n"
    control = f"""#include <stdint.h>
#include <string.h>
int32_t c100_import_count(void);
{declaration}int main(void){{
    int32_t n=c100_import_count();
    {ty} sum=0;
    for (int32_t i=0;i<n;i++) sum=sum+{term};
    uint{width}_t bits;
    memcpy(&bits,&sum,sizeof bits);
    return bits!=UINT{width}_C({bits}){"" if launch else " ? 1 : c100_import_elapsed()"};
}}
"""
    return program, control


def cpu():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def timed(cmd, launch=False):
    initial = cpu()
    start = perf_counter_ns()
    out = None
    if launch:
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    else:
        out = subprocess.check_output(cmd, timeout=120)
    return round((cpu()-initial)*1e6), (perf_counter_ns()-start)//1000, out


def measure(args, folder):
    rng = Random(632)
    variants = {"standalone": args.standalone, "cold": args.cold}
    if args.before:
        variants.update(zip(("old-standalone", "old-cold"), args.before))
    if args.old_cold:
        variants["old-cold"] = args.old_cold
    if args.old_standalone:
        variants["old-standalone"] = args.old_standalone
    cc = os.getenv("CC", "cc")
    report = dict(cpu=args.cpu, iterations=N, rounds=args.rounds, clocks="microseconds",
                  versions={t: subprocess.check_output([t, "--version"], text=True).splitlines()[0]
                            for t in ("opt", "llc", "ld", os.getenv("C100_CLANG", "clang"), cc)},
                  compilers={}, cases={})
    for label, path in variants.items():
        emitter = path.with_name("c100-ir") if label.endswith("standalone") else path
        report["compilers"][label] = sha256(emitter.read_bytes()).hexdigest()
    adapter = folder/"input.c"
    counter = f"""#include <time.h>
#include <stdio.h>
static clock_t start;
int32_t c100_import_count(void){{
    start=clock();
    return {N};
}}
int32_t c100_import_elapsed(void){{
    clock_t stop=clock();
    if(start==(clock_t)-1 || stop<=start || CLOCKS_PER_SEC!=1000000) return 1;
    return printf("%ld\\n",(long)(stop-start))<0;
}}
"""
    if args.launch:
        counter = f"int32_t c100_import_count(void){{return {N};}}\n"
    adapter.write_text(counter)
    plain = folder/"plain.c"
    plain.write_text("#include <stdint.h>\n"+counter)
    for name, case in CASES.items():
        program, control = sources(*case, launch=args.launch)
        src, c = folder/"main.c100", folder/"main.c"
        src.write_text(program)
        c.write_text(control)
        commands = {"C17": [cc, "-std=c17", "-O3", "-fno-fast-math", "-ffp-contract=off",
                            c, plain]}
        for label, driver in variants.items():
            commands[label] = [driver, "build", src, "--opt", "2", "--c-imports", adapter]
        samples = report["cases"][name] = {}
        for label, cmd in commands.items():
            exe = folder/label
            cost = timed([*cmd, "-o", exe], args.launch)[:2]
            size = int(subprocess.check_output(["size", exe]).splitlines()[1].split()[0])
            samples[label] = dict(cpu=[], wall=[], build_cpu_wall=cost, text_bytes=size)
            if not args.launch:
                samples[label]["kernel"] = []
        for i in range(args.rounds+3):
            for label in rng.sample(list(commands), len(commands)):
                used, wall, out = timed([folder/label], args.launch)
                if i >= 3:
                    if out is not None:
                        samples[label]["kernel"].append(int(out))
                    samples[label]["cpu"].append(used)
                    samples[label]["wall"].append(wall)
        for label, row in samples.items():
            fields = ("cpu", "wall") if args.launch else ("kernel", "cpu", "wall")
            print(name, label, {key: median(row[key]) for key in fields}, flush=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("standalone", type=Path)
    parser.add_argument("cold", type=Path)
    compare = parser.add_mutually_exclusive_group()
    compare.add_argument("--before", nargs=2, type=Path, metavar=("STANDALONE", "COLD"))
    compare.add_argument("--old-cold", type=Path, help="compare cold builds with one shared standalone")
    compare.add_argument("--old-standalone", type=Path, help="compare standalone builds with one shared cold compiler")
    parser.add_argument("--launch", action="store_true",
                        help="omit the internal CPU timer, time only whole processes")
    parser.add_argument("--rounds", type=int, default=31)
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--json", required=True, type=Path)
    args = parser.parse_args()
    if args.rounds < 1 or args.cpu not in os.sched_getaffinity(0) or os.getenv("C100_OPT") == "off":
        parser.error("select an available CPU, positive round count and full O2")
    os.sched_setaffinity(0, {args.cpu})
    with TemporaryDirectory() as tmp:
        args.json.write_text(json.dumps(measure(args, Path(tmp)), indent=2)+"\n")
