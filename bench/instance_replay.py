"""Pair a generic call edit with lexer and language server edits in both drivers."""
import argparse
import json
import os
import platform
import tempfile
from pathlib import Path

from task_replay import digest, run


def source(count):
    lines = ["module probe;", "i32 answer(){return group0(40);}"]
    for i in range(count):
        lines.append(f"T plus{i}<T>(T n){{return n+1;}}")
        lines.append(f"i32 group{i}(i32 value){{return plus{i}::<i32>(value);}}")
    return "\n".join(lines)+"\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--before", type=Path, required=True, help="0.33 compiler")
    ap.add_argument("--compiler", type=Path, default=Path("build/c100"))
    ap.add_argument("--source-root", type=Path, required=True, help="0.33 source tree")
    ap.add_argument("--cpu", type=int, required=True)
    ap.add_argument("--json", type=Path, required=True)
    args = ap.parse_args()
    os.sched_setaffinity(0, {args.cpu})
    drivers = {"before": args.before.resolve(strict=True),
               "after": args.compiler.resolve(strict=True)}
    samples = {}
    with tempfile.TemporaryDirectory() as tmp:
        cases = [("seed",args.source_root/"compiler/seed.c100",
                  ["48 <= c","49 <= c"],["digit","48"],381),
                 ("lsp",args.source_root/"tools/lsp.c100",
                  [" || c == 47"," "],["simple_escape","47"],81)]
        for n in [1,64,512,1000]:
            path = Path(tmp)/f"generic{n}.c100"
            path.write_text(source(n))
            cases.append((f"generic{n}",path,["group0(40)","group0(41)"],["answer"],2*n+1))
        for name,path,edit,call,count in cases:
            case = samples[name] = dict(source_sha256=digest(path),edit=edit,
                                        call=call,before=[],after=[])
            for label in ("before","after","after","before"):
                checked = count if name.startswith("generic") and label=="before" else 1
                result = run(drivers[label],path,edit,call,(checked,count-checked,count-1))
                case[label].append(result)
                print(name,label,result["p50_us"],result["p95_us"],flush=True)
    record = dict(platform=platform.platform(),cpu=args.cpu,samples=samples,
                  driver_sha256={k:digest(v) for k,v in drivers.items()})
    args.json.write_text(json.dumps(record,indent=1)+"\n")


if __name__=="__main__":
    main()
