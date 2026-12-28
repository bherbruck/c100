"""Measure an actual compiler edit with fresh eval, live reload and watch."""
import argparse
from contextlib import ExitStack, contextmanager
import json
import math
import os
from pathlib import Path
import platform
import shlex
import shutil
import signal
from statistics import median
import subprocess
import tempfile
from time import perf_counter_ns

from edits import ROOT, distribution, table, version


def variants():
    original = (ROOT / "compiler/seed.c100").read_bytes()
    rule = b"i32 digit(i32 c) {\n    if (48 <= c && c <= 57)"
    if original.count(rule) != 1:
        raise ValueError("Expected one digit predicate in the seed compiler")
    changed = original.replace(rule, rule.replace(b"48", b"49"))
    return original, changed


def expect(reply, **fields):
    if any(reply.get(key) != value for key, value in fields.items()):
        raise RuntimeError((fields, reply))


def send(proc, command):
    proc.stdin.write((command + "\n").encode())
    proc.stdin.flush()


def receive(proc):
    line = proc.stdout.readline()
    if not line:
        raise RuntimeError(f"Unexpected EOF from {proc.args}")
    return json.loads(line)


@contextmanager
def session(cc, src, mode, native, library):
    cmd = [cc, mode, src]
    if native:
        cmd.append("--native")
        if library:
            cmd.extend(["--llvm-lib", library])
    if mode == "watch":
        cmd.extend(["--call", "digit", "48"])
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            first = receive(proc)
            expect(first, ok=True, revision=1)
            if native:
                expect(first, native_backend="llvm" if library else "clang")
            if mode == "live":
                send(proc, "call digit 48")
            expect(receive(proc), ok=True, revision=1, value=1)
            yield proc
        finally:
            if proc.poll() is None:
                if mode == "watch":
                    proc.terminate()
                else:
                    send(proc, "quit")
            try:
                code = proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise
            if code and not (mode == "watch" and code == -signal.SIGTERM):
                raise RuntimeError((cmd, code))


def edit(cc, src, mode, proc, text, index):
    staged = src.with_suffix(".tmp")
    start = perf_counter_ns()
    staged.write_bytes(text)
    rename = perf_counter_ns()
    os.replace(staged, src)
    if mode == "eval":
        # Include process creation and exit without a polling timeout.
        result = subprocess.check_output([cc, "eval", src, "digit", "48"])
        value = int(result)
        ready = reply = None
    else:
        if mode == "live":
            send(proc, f"reload {index}")
        reply = receive(proc)
        ready = perf_counter_ns()
        if mode == "live":
            send(proc, "call digit 48")
        called = receive(proc)
        value = called["value"]
    done = perf_counter_ns()
    if value != 1 - index % 2:
        raise RuntimeError((mode, index, value))
    if reply is not None:
        expect(reply, ok=True, revision=index + 1, diagnostics=[])
        expect(called, ok=True, revision=index + 1)
    return done - start, done - rename, None if ready is None else ready - start, reply


def measure(directory, cc, texts, native, warmup, count, library=None):
    modes = ["live", "watch"] if native else ["eval", "live", "watch"]
    times = {mode: [] for mode in modes}
    with ExitStack() as stack:
        sources, sessions = {}, {}
        for mode in modes:
            # Independent directories prevent an unrelated save from waking watch.
            path = directory / mode / "seed.c100"
            path.parent.mkdir(parents=True)
            path.write_bytes(texts[0])
            sources[mode] = path
            sessions[mode] = None if mode == "eval" else stack.enter_context(
                session(cc, path, mode, native, library))
        for i in range(1, warmup + count + 1):
            # Rotate the order to limit drift and first-position effects.
            offset = (i - 1) % len(modes)
            for mode in modes[offset:] + modes[:offset]:
                signal.alarm(30)
                row = edit(cc, sources[mode], mode, sessions[mode], texts[i % 2], i)
                if i > warmup:
                    times[mode].append(row)
    return times


def report(times):
    rows = []
    for mode, values in times.items():
        total, rename, ready, replies = zip(*values)
        rows.append([mode, distribution(total), distribution(rename),
                     distribution(ready) if ready[0] is not None else "—",
                     min(r["syntax_reused"] for r in replies) if replies[0] else "—",
                     min(r["reused"] for r in replies) if replies[0] else "—",
                     max(r["semantic_checked"] for r in replies) if replies[0] else "—",
                     max(r["native_emitted"] for r in replies) if replies[0] and "native_emitted" in replies[0] else "—"])
    table(["Mode", "Save to value", "Rename to value", "Save to reload reply",
           "Syntax reused", "IR reused", "Rechecked", "Emitted"], rows)


def compare(fresh, warm):
    cold_times = sorted(row[0] for row in fresh)
    warm_times = sorted(row[0] for row in warm)
    rank = math.ceil(0.95 * len(fresh)) - 1
    middle = median(warm_times) / median(cold_times)
    tail = warm_times[rank] / cold_times[rank]
    return (f"median {abs(1-middle):.1%} {'lower' if middle < 1 else 'higher'}, "
            f"p95 {abs(1-tail):.1%} {'lower' if tail < 1 else 'higher'}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--compiler", type=Path, default=ROOT / "build/c100")
    parser.add_argument("--samples", type=int, default=200)
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--native-samples", type=int, default=0)
    parser.add_argument("--native-warmup", type=int, default=2)
    parser.add_argument("--llvm-lib", type=Path, help="absolute LLVM shared library for native sessions")
    args = parser.parse_args()
    if args.llvm_lib:
        args.llvm_lib = args.llvm_lib.resolve(strict=True)
    option = f" --llvm-lib {shlex.quote(str(args.llvm_lib))}" if args.llvm_lib else ""
    if args.llvm_lib and not args.native_samples:
        parser.error("--llvm-lib needs --native-samples")
    if args.samples < 1 or min(args.warmup, args.native_samples, args.native_warmup) < 0:
        parser.error("expected positive samples and nonnegative warmups and native samples")

    def stalled(signum, frame):
        raise TimeoutError("No benchmark progress in 30 seconds")

    signal.signal(signal.SIGALRM, stalled)
    signal.alarm(30)
    texts = variants()
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as tmp:
        base = Path(tmp)
        cc = base / "c100"
        shutil.copy2(args.compiler, cc)
        seed = base / "seed.c100"
        seed.write_bytes(texts[0])
        ir = subprocess.check_output([cc, "ir", seed])
        functions = sum(line.startswith(b"fn ") for line in ir.splitlines())
        interpreted = measure(base / "ir", cc, texts, False, args.warmup, args.samples)
        if args.native_samples:
            shutil.copy2(args.compiler.parent / "shared.o", base)
            native = measure(base / "native", cc, texts, True, args.native_warmup, args.native_samples, args.llvm_lib)
    signal.alarm(0)

    print("# Editing the compiler's digit predicate\n")
    print(f"Each trial saves a private copy of [the seed compiler](../compiler/seed.c100) "
          f"({len(texts[0]):,} bytes, {functions} functions). It alternates the lower bound in `digit` between 48 "
          "and 49. Every call to `digit(48)` must alternate between 0 and 1. Every warm "
          "session must publish exactly the next revision.\n")
    print("## Interpreter\n")
    print(f"Median / nearest-rank p95 wall time in milliseconds over {args.samples} edits "
          f"per mode after {args.warmup} warm-ups. Reuse counts are minimums per edit. Rechecked bodies and native functions emitted are maxima.\n")
    report(interpreted)
    print("\nSave-to-value time compared with fresh `eval`\n")
    for mode in ("live", "watch"):
        print(f"- `{mode}` {compare(interpreted['eval'], interpreted[mode])}")
    print("\nEach mode uses the same compiler binary and its own file. The order rotates every "
          "round. Save time starts before writing a sibling temporary file. Rename time starts "
          "immediately before replacing the source with that file. Both end when the caller "
          "decodes the new result. The reload column ends at the first decoded reply. "
          "Watch can buffer both replies until the automatic call finishes.\n")
    print("- `eval FILE digit 48` starts and exits a fresh process for each edit. Filesystem "
          "caches stay warm.")
    print("- `live FILE` receives an explicit reload and then a separate `call digit 48`.")
    print("- `watch FILE --call digit 48` detects the atomic save and calls the function "
          "automatically. The timer includes file notification and any delay before reloading.\n")
    print("The two persistent sessions start before timing. This comparison includes process "
          "startup, cache reuse and protocol costs. It does not isolate the savings from any "
          "single compiler pass. It exercises the seed lexer function in C100, without "
          "rebuilding the self-hosted compiler executable.\n")
    if args.native_samples:
        print("## Native sessions\n")
        print(f"Separate `--native` trials include object generation, linking and image loading. "
              f"Each mode ran {args.native_samples} edits after {args.native_warmup} warm-ups. "
              "Percentiles use the nearest rank.\n")
        report(native)
        print()
    cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    flags = os.environ.get("CFLAGS") or "-O2 -g"
    print("## Reproduction\n")
    print(f"{cpu}, {platform.system()} {platform.machine()}, Python {platform.python_version()}.")
    print(f"Host compiler {version(os.environ.get('CC') or 'cc', '--version')} with `{flags}`.")
    if args.llvm_lib:
        print(f"Native backend `{args.llvm_lib}` and {version('ld','--version')} with `-O0`.")
    elif args.native_samples:
        print(f"Native backend {version(os.environ.get('C100_CLANG') or 'clang', '--version')} "
              "with `-O0`.")
    print(f"\n    make -B CFLAGS='{flags}' all")
    print(f"    CFLAGS='{flags}' python3 bench/seed.py --samples {args.samples} "
          f"--warmup {args.warmup} --native-samples {args.native_samples} "
          f"--native-warmup {args.native_warmup}{option}")


if __name__ == "__main__":
    main()
