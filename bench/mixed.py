"""Measure selective semantic invalidation with generic instances in the same module."""
import argparse
import json
import os
import platform
from pathlib import Path
import signal
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from edits import ROOT, distribution, table, version


def source(count):
    # Exactly count monomorphic functions, including the concrete id instance.
    fixed = """module changed;
T id<T>(T x) {return x;}
i32 use() {return id::<i32>(42);}
i32 leaf(i32 value) {return value;}
i32 next(i32 value) {return leaf(value);}
i32 reader() {return next(use());}
"""
    return (fixed + "".join(f"i32 independent{i}() {{return {i};}}\n" for i in range(count-5))).encode()


def trial(cc, src, count, kind, cycles):
    initial = source(count)
    if kind == "header":
        other = initial.replace(b"leaf(i32", b"leaf(/* input */ i32")
    elif kind == "template":
        other = initial.replace(b"return x;", b"return x+1;")
    else:
        other = initial.replace(b"return value;", b"return value+1;")
    assert initial != other
    src.write_bytes(initial)
    stage = src.with_suffix(".tmp")
    rows = []
    with subprocess.Popen([cc, "live", src], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True) as proc:
        def command(cmd):
            print(cmd, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())
        try:
            start = json.loads(proc.stdout.readline())
            assert start["ok"] and start["semantic_checked"] == count, start
            for i in range(1, cycles+6):
                signal.alarm(30)
                text = other if i % 2 else initial
                begin = perf_counter_ns()
                stage.write_bytes(text)
                os.replace(stage, src)
                reload = command(f"reload {i}")
                ready = perf_counter_ns()
                assert reload["ok"] and reload["revision"] == i+1, reload
                call = command("call reader")
                elapsed = perf_counter_ns() - begin
                expected = 42 + (i % 2 if kind != "header" else 0)
                assert call["ok"] and call["value"] == expected and call["revision"] == i+1, call
                assert reload["semantic_checked"] + reload["semantic_reused"] == count, reload
                if i>5:
                    rows.append((ready-begin, elapsed, reload["semantic_checked"], reload["semantic_reused"]))
        finally:
            signal.alarm(0)
            if proc.poll() is None:
                print("quit", file=proc.stdin, flush=True)
            proc.wait(timeout=10)
    latency, total, checked, reused = zip(*rows)
    return [count, kind, distribution(latency), distribution(total), max(checked), min(reused)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--compiler", type=Path, default=ROOT / "build/c100")
    parser.add_argument("--samples", type=int, default=50)
    args = parser.parse_args()
    if args.samples<1:
        parser.error("expected positive sample count")
    print("# Incremental analysis in a module with a generic call\n")
    print(f"Median / nearest-rank p95 wall time in milliseconds over {args.samples} saves "
          "after five warm-ups per row. Counts show maximum rechecks and minimum reuses. "
          "Each save atomically replaces a source file. The timer starts before writing it "
          "and ends at the decoded reload reply or the first verified interpreter result.\n")
    rows = []
    with TemporaryDirectory() as tmp:
        src = Path(tmp) / "changed.c100"
        for count in (100, 1000, 10000):
            for kind in ("body", "header", "template"):
                rows.append(trial(args.compiler, src, count, kind, args.samples))
    table(["Functions", "Edit", "Save to reload", "Save to value", "Checked", "Reused"], rows)
    print("\nThe body edit changes a leaf result. The header edit adds or removes an inline "
          "parameter comment. The template edit changes the return expression in a generic "
          "identity function with one concrete instance. The test calls a function that consumes "
          "both paths after every edit and checks the result and revision. Counts include "
          "the instance and exclude the uninstantiated template.\n")
    cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    print(f"{cpu}, {platform.system()} {platform.machine()}, Python {platform.python_version()}.")
    flags = os.environ.get("CFLAGS") or "-O2 -g"
    print(f"Host compiler {version(os.environ.get('CC', 'cc'), '--version')} with `{flags}`.\n")
    print(f"    make -B CFLAGS='{flags}' all")
    print(f"    python3 bench/mixed.py --samples {args.samples}")


if __name__ == "__main__":
    main()
