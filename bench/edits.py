"""Wall-clock edit latencies for C100's line-oriented live protocol (Linux)."""
import argparse
import json
import math
import os
from pathlib import Path
import platform
from random import Random
import shutil
from statistics import median
import subprocess
import tempfile
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
SEED = 1729


def program(n):
    """One leaf, a chain, a fan-out node, and independent component pairs."""
    random = Random(SEED)
    chain = min(n // 4, 400)
    fan = n // 8
    body = ["i32 chain1() { return leaf(); }"]
    body.extend(f"i32 chain{i}() {{ return chain{i-1}(); }}" for i in range(2, chain + 1))
    body.extend(f"i32 edge{i}() {{ #prove(1 < 2); return {random.randrange(1000)}; }}" for i in range(fan))
    # Keep each individual expression shallow regardless of fan-out.
    body.append("i32 fan() { i32 x = 0; " +
                " ".join(f"x = edge{i}();" for i in range(fan)) + " return x; }")
    body.extend([f"i32 main() {{ return chain{chain}(); }}",
                 "i32 readA(Pair a) { return a.value; }",
                 "i32 readB(Pair b) { return b.value; }"])
    for i in range(n - len(body) - 1):
        rhs = f"other{i-1}()" if i % 2 else str(random.randrange(1000))
        body.append(f"i32 other{i}() {{ return {rhs}; }}")
    assert len(body) + 1 == n
    fixed = ("\n".join(body) + "\n").encode()

    def variant(value, extra="", contract="true", suffix=""):
        return (f"module bench;\nstruct Pair {{ i32 value; {extra} }};\n"
                f"i32 leaf() #requires({contract}) {{ return {value}; }}\n").encode() + fixed + suffix.encode()

    return variant


def round_trip(proc, line):
    proc.stdin.write((line + "\n").encode())
    proc.stdin.flush()
    return json.loads(proc.stdout.readline())


def start(cc, src):
    proc = subprocess.Popen([cc, "live", src], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    result = json.loads(proc.stdout.readline())
    if not result["ok"] or result["revision"] != 1:
        raise RuntimeError(result)
    return proc


def stop(proc):
    proc.stdin.write(b"quit\n")
    proc.stdin.close()
    proc.stdout.close()
    if proc.wait(timeout=10):
        raise RuntimeError("live failed on exit")


def distribution(ns):
    if not ns:
        return "—"
    p95 = sorted(ns)[math.ceil(len(ns) * .95) - 1]
    return f"{median(ns)/1e6:.3f} / {p95/1e6:.3f}"


def native(cc, src, clang):
    """One cold native sample per size, separate from all edit trials."""
    ir = src.with_suffix(".ll")
    obj = src.with_suffix(".o")
    exe = src.with_suffix(".out")
    with ir.open("wb") as f:
        subprocess.run([cc, "llvm", src], check=True, stdout=f)
    t0 = perf_counter_ns()
    subprocess.run([clang, "-O0", "-c", ir, "-o", obj], check=True)
    t1 = perf_counter_ns()
    subprocess.run([clang, obj, cc.parent / "runtime.o", "-o", exe], check=True)
    t2 = perf_counter_ns()
    return [ir.stat().st_size, exe.stat().st_size, f"{(t1-t0)/1e6:.1f}", f"{(t2-t1)/1e6:.1f}"]


def benchmark(n, cc, src, args, clang):
    variant = program(n)
    src.write_bytes(variant(0))
    cold = []
    for i in range(-args.warmup, args.samples):
        before = perf_counter_ns()
        proc = start(cc, src)
        elapsed = perf_counter_ns() - before
        stop(proc)
        if i >= 0:
            cold.append(elapsed)
    proc = start(cc, src)
    revision, value = 1, 0
    rows = [[n, "cold", distribution(cold), "—", 0, 0, 0, 0, n]]
    try:
        for edit in ["leaf", "contract", "layout", "syntax", "repair"]:
            timings, calls, parsed, reused, proofs = [], [], [], [], []
            semantics, rechecks = [], []
            for i in range(-args.warmup, args.samples):
                if edit == "repair":
                    src.write_bytes(variant(value, suffix="/*"))
                    result = round_trip(proc, f"reload {revision}")
                    if result.get("error") != "rejected":
                        raise RuntimeError(result)
                patch = edit in ("repair", "leaf")
                if patch:
                    value += 1
                    text = variant(value)
                elif edit == "contract":
                    text = variant(value, contract=f"true && {i} == {i}")
                elif edit == "layout":
                    text = variant(value, extra=f"i32 field{i+args.warmup};")
                else:
                    text = variant(value, suffix="/*")
                src.write_bytes(text)
                t0 = perf_counter_ns()
                result = round_trip(proc, f"reload {revision}")
                elapsed = perf_counter_ns() - t0
                if patch:
                    revision += 1
                    call = round_trip(proc, "call leaf")
                    called = perf_counter_ns() - t0
                    if not call["ok"] or call["value"] != value:
                        raise RuntimeError(call)
                else:
                    error = "rejected" if edit == "syntax" else "incompatible interface, restart required"
                    if result.get("error") != error:
                        raise RuntimeError(result)
                if result["revision"] != revision or result["ok"] != patch:
                    raise RuntimeError(result)
                if i >= 0:
                    timings.append(elapsed)
                    if patch:
                        calls.append(called)
                        parsed.append(result["syntax_reused"])
                        reused.append(result["reused"])
                        proofs.append(result["proof_reused"])
                        semantics.append(result["semantic_reused"])
                        rechecks.append(result["semantic_checked"])
                        if rechecks[-1] + semantics[-1] != n:
                            raise RuntimeError(result)
            rows.append([n, edit, distribution(timings), distribution(calls),
                         min(parsed, default="—"), min(reused, default="—"), min(proofs, default="—"),
                         min(semantics, default="—"), max(rechecks, default="—")])
        status = Path(f"/proc/{proc.pid}/status").read_text()
        peak = next(line.split()[1] for line in status.splitlines() if line.startswith("VmHWM:"))
    finally:
        stop(proc)
    return rows, [n, peak, *native(cc, src, clang)]


def table(header, rows):
    print("|", " | ".join(header), "|")
    print("|", " | ".join(["---"] * len(header)), "|")
    for row in rows:
        print("|", " | ".join(map(str, row)), "|")


def version(*cmd):
    return subprocess.check_output(cmd, text=True).splitlines()[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--samples", type=int, default=200)
    parser.add_argument("--sizes", type=int, nargs="+", default=[100, 1000, 10000])
    args = parser.parse_args()
    if args.warmup < 0 or args.samples < 1 or min(args.sizes) < 10:
        parser.error("expected nonnegative warmups, positive samples and at least 10 functions")
    clang = os.environ.get("C100_CLANG") or "clang"
    cc = os.environ.get("CC") or "cc"
    flags = os.environ.get("CFLAGS") or "-O2 -g"
    cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    print("# Live edit measurements\n")
    print(f"{cpu}, {platform.system()} {platform.machine()}, {version(clang, '-dumpmachine')}.")
    print(f"Host compiler {version(cc, '--version')} with `{flags}`.")
    print(f"Native backend {version(clang, '--version')} with `-O0`.")
    print(f"Python {platform.python_version()}, seed {SEED}, {args.warmup} warm-ups and "
          f"{args.samples} samples per row.\n")
    rows, native_rows = [], []
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as tmp:
        # Keep binary, runtime and source consistent for a whole measurement.
        for name in ("c100", "runtime.o"):
            shutil.copy2(ROOT / "build" / name, tmp)
        for n in args.sizes:
            result, native_row = benchmark(n, Path(tmp) / "c100", Path(tmp) / "bench.c100", args, clang)
            rows.extend(result)
            native_rows.append(native_row)
    print("Durations are median / p95 in milliseconds. The first call includes publication. "
          "Reuse counts are minima among accepted edits. Rechecks are maxima. "
          "Rejected candidates leave the active counters unchanged.\n")
    table(["Functions", "Edit", "Reply", "First call", "Syntax reused", "IR reused", "Proofs reused", "Semantic reuse", "Rechecked"], rows)
    print("\nPeak RSS covers the live process. The separate native build uses one Clang "
          "compile and one link per size.\n")
    table(["Functions", "Peak KiB", "LLVM bytes", "Executable bytes", "Compile ms", "Link ms"], native_rows)


if __name__ == "__main__":
    main()
