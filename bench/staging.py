"""Pair complete packed transform calls on disjoint host buffers."""
import argparse
import json
import os
from pathlib import Path
import platform
import random
import shutil
from statistics import median
import subprocess
import tempfile
import time

from combined import HERE, ROOT, metadata, p95, sha

SOURCE = """module boundary;
i32 transform_main(slice<u8> input, slice_mut<u8> output) {
    if (input.len == 0) { return 0; }
    if (output.len != 0) { output[0] = input[input.len-1]; }
    return cast<i32>(input[0]);
}
"""
SIZES = [(0,0), (1,0), (2,0), (3,0), (7,7), (15,15), (16,16), (31,31),
         (33,32), (64,64), (128,128), (254,250), (512,512), (1000,0),
         (2048,2048), (65536,65536), (100000,0)]


def run(tmp, args):
    cc = {"before":args.before.resolve(strict=True), "after":args.compiler.resolve(strict=True)}
    gcc = shutil.which("gcc")
    clang = shutil.which(os.environ.get("C100_CLANG") or "clang")
    if not clang or not gcc:
        raise SystemExit("Clang and GCC required")
    os.environ["C100_CLANG"] = clang
    src, driver = tmp/"boundary.c100", HERE/"staging_driver.c"
    src.write_text(SOURCE)
    versions = {k:subprocess.check_output([v,"--version"],text=True).strip()
                for k,v in {**cc,"gcc":gcc,"clang":clang}.items()}
    rng = random.Random(204)
    samples = {k:[] for k in cc}
    for trial in range(args.compile_rounds+1):
        for name in rng.sample(list(cc),len(cc)):
            start = time.perf_counter_ns()
            subprocess.run([cc[name],"build",src,"--freestanding","--opt","2",
                            "-o",tmp/(name+".o")],check=True)
            if trial:
                samples[name].append(time.perf_counter_ns()-start)
    objects = {}
    for name,path in cc.items():
        obj = tmp/(name+".o")
        objects[name] = dict(**metadata(obj), build_ns=samples[name],
                             runtime_sha256=sha((path.parent.parent/"runtime/core.c").read_bytes()))
        subprocess.run([gcc,"-std=c99","-O2","-no-pie",driver,obj,"-o",tmp/name],check=True)
        print(name,objects[name]["text_bytes"],"text bytes,",median(samples[name])/1e6,"ms")
    rows = []
    print("input output | CPU ns before after | wall ns before after")
    for n,cap in SIZES:
        reps = min(100000, 32000000//(1+n+2*cap))
        times = {name:{"cpu":[],"wall":[]} for name in cc}
        for _ in range(args.rounds):
            for name in rng.sample(list(cc),len(cc)):
                wall,cpu = map(int,subprocess.check_output(
                    [tmp/name,str(n),str(cap),str(reps)],timeout=30).split())
                times[name]["cpu"].append(cpu/reps)
                times[name]["wall"].append(wall/reps)
        stats = {name:{clock:[median(values),p95(values)] for clock,values in record.items()}
                 for name,record in times.items()}
        rows.append(dict(count=n,capacity=cap,reps=reps,median_p95_ns=stats,samples_ns=times))
        print(n,cap,*[round(stats[key][clock][0],2) for clock in ("cpu","wall") for key in cc],flush=True)
    return dict(cpu=args.cpu,rounds=args.rounds,compile_rounds=args.compile_rounds,
                platform=platform.platform(),versions=versions,objects=objects,
                source_sha256=sha(src.read_bytes()),driver_sha256=sha(driver.read_bytes()),rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before",type=Path,required=True)
    parser.add_argument("--compiler",type=Path,default=ROOT/"build/c100")
    parser.add_argument("--cpu",type=int,default=min(os.sched_getaffinity(0)))
    parser.add_argument("--rounds",type=int,default=31)
    parser.add_argument("--compile-rounds",type=int,default=7)
    parser.add_argument("--json",type=Path)
    args = parser.parse_args()
    if min(args.rounds,args.compile_rounds)<1 or args.cpu not in os.sched_getaffinity(0):
        parser.error("choose a permitted CPU and positive round counts")
    os.sched_setaffinity(0,{args.cpu})
    with tempfile.TemporaryDirectory(prefix="staging ") as folder:
        report = run(Path(folder), args)
    if args.json:
        args.json.write_text(json.dumps(report,indent=2)+"\n")
