"""Measure rejected edits and successful repairs using the stage-zero CLI on Linux."""
import argparse
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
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
import time

ROOT = Path(__file__).resolve().parents[1]
MODES = ("check", "live", "watch")
ERRORS = ("E0100", "E0301", "E0400", "E0401")


@dataclass(frozen=True)
class Workload:
    path: str
    function: str
    argument: str
    original: bytes
    replacement: bytes
    values: tuple
    invalid: tuple


WORK = (
    Workload("compiler/seed.c100", "digit", "48", b"48 <= c && c <= 57",
             b"49 <= c && c <= 57", (1, 0),
             (b"48 <= && c <= 57", b"48 <= missing && c <= 57",
              b"true <= c && c <= 57", b"2147483648 <= c && c <= 57")),
    Workload("tools/accept.c100", "hex", "65", b"return c - 55;",
             b"return c - 54;", (10, 11),
             (b"return c - ;", b"return c - absent;", b"return false;", b"return 2147483648;")),
)


def require(ok, *detail):
    if not ok:
        raise RuntimeError(detail)


def expect(reply, **fields):
    require(all(reply.get(k) == v for k, v in fields.items()), fields, reply)


def save(src, text):
    tmp = src.with_suffix(".tmp")
    start = time.perf_counter_ns()
    tmp.write_bytes(text)
    os.replace(tmp, src)
    return start


def receive(proc, line=None):
    if line is not None:
        proc.stdin.write((line + "\n").encode())
        proc.stdin.flush()
    raw = proc.stdout.readline()
    require(raw, "Unexpected EOF", proc.args, line)
    return json.loads(raw)


@contextmanager
def session(cc, src, mode, work):
    cmd = [cc, mode, src.name]
    if mode == "watch":
        cmd += ["--call", work.function, work.argument]
    with subprocess.Popen(cmd, cwd=src.parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            expect(receive(proc), ok=True, revision=1, diagnostics=[])
            call = None
            if mode == "live":
                handle = receive(proc, "handle " + work.function)
                expect(handle, ok=True, revision=1)
                call = f"call {handle['handle']} {work.argument}"
            expect(receive(proc, call), ok=True, revision=1, value=work.values[0])
            yield proc, call
        finally:
            if proc.poll() is None:
                if mode == "watch":
                    proc.terminate()
                else:
                    proc.stdin.write(b"quit\n")
                    proc.stdin.flush()
            try:
                rc = proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise
            require(rc == (-signal.SIGTERM if mode == "watch" else 0), cmd, rc)


def fresh(cc, src, bad):
    cmd = [cc, "check", src.name, "--json"]
    start = save(src, bad)
    with subprocess.Popen(cmd, cwd=src.parent, stdout=subprocess.PIPE) as p:
        reply = receive(p)
        elapsed = time.perf_counter_ns() - start
        require(p.wait(timeout=10) == 1, cmd, reply)
    expect(reply, ok=False)
    return elapsed, reply["diagnostics"]


def trial(src, proc, call, bad, good, revision, old, new):
    reload = f"reload {revision}" if call else None
    start = save(src, bad)
    rejected = receive(proc, reload)
    diagnose = time.perf_counter_ns() - start
    expect(rejected, ok=False, error="rejected", revision=revision)
    if call:
        expect(receive(proc, call), ok=True, revision=revision, value=old)
    start = save(src, good)
    accepted = receive(proc, reload)
    value = receive(proc, call)
    recover = time.perf_counter_ns() - start
    expect(accepted, ok=True, diagnostics=[], revision=revision + 1)
    expect(value, ok=True, value=new, revision=revision + 1)
    return diagnose, recover, rejected["diagnostics"]


def peak(pid):
    lines = Path(f"/proc/{pid}/status").read_text().splitlines()
    return int(next(line for line in lines if line.startswith("VmHWM:")).split()[1])


def check_peak(cc, src, expected):
    # wait4's ru_maxrss can include the Python parent before exec. In an
    # untimed replay fill the pipe first so that even a short JSON write
    # blocks long enough to read the compiler's own post-exec VmHWM.
    rd, wr = os.pipe()
    with os.fdopen(rd, "rb") as reader, os.fdopen(wr, "wb", buffering=0) as writer:
        size = fcntl.fcntl(wr, fcntl.F_GETPIPE_SZ)
        require(writer.write(bytes(size)) == size, "short pipe prefill")
        with subprocess.Popen([cc, "check", src.name, "--json"], cwd=src.parent, stdout=writer) as p:
            writer.close()
            try:
                wait = Path(f"/proc/{p.pid}/wchan")
                deadline = time.monotonic() + 3
                while "pipe_write" not in wait.read_text():
                    require(time.monotonic() < deadline and p.poll() is None,
                            "fresh memory probe needs Linux /proc/PID/wchan with pipe_write")
                    time.sleep(0.0005)
                rss = peak(p.pid)
            finally:
                reader.read(size)
            reply = json.loads(reader.readline())
            require(p.wait(timeout=10) == 1 and reply["diagnostics"] == expected, reply)
    return rss


def measure(folder, cc, work, warmup, samples):
    original = (ROOT / work.path).read_bytes()
    require(original.count(work.original) == 1, work.path, "edit anchor changed")
    variants = (original, original.replace(work.original, work.replacement))
    paths, sessions, rows, probes = {}, {}, [], {}
    with ExitStack() as stack:
        for mode in MODES:
            src = folder / mode / Path(work.path).name
            src.parent.mkdir(parents=True, exist_ok=True)
            src.write_bytes(original)
            paths[mode] = src
            if mode != "check":
                sessions[mode] = stack.enter_context(session(cc, src, mode, work))
        for i in range((warmup + samples) * len(ERRORS)):
            signal.alarm(30)
            cycle, position = divmod(i, len(ERRORS))
            kind = (position + cycle) % len(ERRORS)
            bad = original.replace(work.original, b" " * (cycle % 5) + work.invalid[kind])
            good = variants[(i + 1) % 2]
            old, new = work.values[i % 2], work.values[(i + 1) % 2]
            row = dict(source=work.path, code=ERRORS[kind], revision=i+1, value=new)
            diagnostics = {}
            start = i % len(MODES)
            for mode in MODES[start:] + MODES[:start]:
                if mode == "check":
                    elapsed, diagnostics[mode] = fresh(cc, paths[mode], bad)
                else:
                    elapsed, recovery, diagnostics[mode] = trial(
                        paths[mode], *sessions[mode], bad, good, i+1, old, new)
                    row[mode + "_recovery_ns"] = recovery
                row[mode + "_diagnostic_ns"] = elapsed
            reference = diagnostics["check"]
            require(reference and reference[0]["code"] == ERRORS[kind] and
                    all(ds == reference for ds in diagnostics.values()), i, diagnostics)
            # Separate untimed process for every recovery, even after repeated edits.
            src = paths["check"]
            save(src, good)
            result = subprocess.check_output([cc, "eval", src.name, work.function, work.argument],
                                             cwd=src.parent, timeout=10)
            require(int(result) == new, work.path, i, result)
            if cycle >= warmup:
                row["diagnostics"] = reference
                rows.append(row)
                probes[kind] = bad, reference
        rss = {mode: peak(proc.pid) for mode, (proc, _) in sessions.items()}
    readings = []
    for bad, expected in probes.values():
        save(paths["check"], bad)
        readings.append(check_peak(cc, paths["check"], expected))
    rss["check"] = max(readings)
    return rows, rss, len(original), hashlib.sha256(original).hexdigest()[:16]


def distribution(rows, key):
    values = sorted(row[key] for row in rows)
    p95 = values[math.ceil(0.95 * len(values)) - 1]
    return f"{median(values) / 1e6:.3f} / {p95 / 1e6:.3f}"


def report(args, results, version, digest):
    print("# Save to diagnostic and recovery on real C100 sources\n")
    print(f"Each program ran {len(ERRORS) * args.samples} measured rejection and repair cycles "
          f"per mode after {len(ERRORS) * args.warmup} warm-ups. Times are median / nearest-rank "
          "p95 milliseconds. Each row uses the same invalid bytes in all three modes.\n")
    print("| Source | Diagnostic | Samples | Fresh check | Live | Watch | Live repair to value | Watch repair to value |")
    print("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for work, (rows, _, _, _) in zip(WORK, results):
        for kind in (*ERRORS, "All"):
            group = [r for r in rows if kind == "All" or r["code"] == kind]
            keys = ("check_diagnostic_ns", "live_diagnostic_ns", "watch_diagnostic_ns",
                    "live_recovery_ns", "watch_recovery_ns")
            times = " | ".join(distribution(group, key) for key in keys)
            print(f"| {Path(work.path).stem} | {kind} | {len(group)} | {times} |")
    print("\n## Peak resident memory\n")
    print("| Source | Bytes | SHA-256 prefix | Fresh check KiB | Live KiB | Watch KiB |")
    print("| --- | ---: | --- | ---: | ---: | ---: |")
    for work, (_, rss, size, rev) in zip(WORK, results):
        print(f"| [{work.path}](../{work.path}) | {size:,} | `{rev}` | "
              f"{rss['check']:,} | {rss['live']:,} | {rss['watch']:,} |")
    print("\nLinux `VmHWM` covers each persistent driver from startup through the last repair. "
          "The fresh column takes the largest of four separate untimed checks, one per error. "
          "A full pipe pauses each at the JSON write for sampling. Memory excludes the Python "
          "harness. The fresh samples and session peaks cover different lifetimes.\n")
    n = sum(len(r[0]) for r in results)
    print("## Correctness and scope\n")
    print(f"All {2*n:,} measured warm rejections matched the complete ordered fresh diagnostic "
          "arrays, including paths, codes, messages and byte spans. Rejections retained the "
          f"published revision. All {n:,} post-rejection live calls through the original handle "
          f"returned the old value. All {2*n:,} measured warm repairs advanced exactly one revision "
          f"and returned the expected new value, cross-checked with {n:,} fresh evaluations. "
          "Watch has no call channel during rejection. Its rollback check uses the retained "
          "revision and the next publication and call.\n")
    print("The edits alternate the lower bound in the seed lexer's `digit(48)` between 48 "
          "and 49 and the subtraction in the acceptance runner's `hex(65)` between 55 and 54. "
          "The values alternate between 1 and 0, and 10 and 11 respectively. Invalid edits "
          "rotate through incomplete expressions, unresolved identifiers, type mismatches and "
          "out-of-range literals. Leading spaces vary the error spans.\n")
    print("Each clock starts before writing a prepared edit to a sibling temporary file and "
          "includes atomic replacement. It stops at the first decoded JSON diagnostic reply or "
          "the decoded value after repair. Fresh checks include process launch. Exit checks, "
          "reference comparisons and rollback calls occur outside timing. Live and watch use "
          "the interpreter and start before timing. Live requires an explicit reload and call. "
          "Watch includes Linux notification time and an automatic call on success.\n")
    print("The mode order rotates each cycle. Each driver works in a separate directory with "
          "the same relative source filename. These local, serial saves exclude editor work, "
          "durability sync, native builds and background verification. Filesystem caches remain "
          "warm. Process launch, scheduling, notification and protocol overhead all affect "
          "the results. The benchmark calls individual functions in each source.\n")
    print("## Reproduction\n")
    cpu = next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
               if s.startswith("model name"))
    print(f"{cpu}, Linux {platform.release()} {platform.machine()}, Python {platform.python_version()}. "
          f"Driver `{version}`, SHA-256 prefix `{digest}`. Linux procfs must expose "
          "`VmHWM` and the pipe wait channel.\n")
    flags = os.environ.get("CFLAGS", "-O2 -g")
    print(f"    make -B CFLAGS={shlex.quote(flags)} all")
    cmd = ["python3", "bench/diagnostics.py", "--samples", str(args.samples),
           "--warmup", str(args.warmup), "--compiler", str(args.compiler)]
    if args.raw:
        cmd += ["--raw", str(args.raw)]
    print(f"    CFLAGS={shlex.quote(flags)} {shlex.join(cmd)}")
    print("\nThe harness copies the driver and both inputs to private temporary directories. "
          "Commands below use `$C100` for that copy. Each live session starts with "
          "`handle FUNCTION` and `call @SLOT ARG`. Each attempt sends `reload REVISION` "
          "then `call @SLOT ARG`. Watch receives saves only.\n")
    for work in WORK:
        name = Path(work.path).name
        print(f'    "$C100" check {name} --json')
        print(f'    "$C100" live {name}')
        print(f'    "$C100" watch {name} --call {work.function} {work.argument}')
        print(f'    "$C100" eval {name} {work.function} {work.argument}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("build/c100"))
    parser.add_argument("--samples", type=int, default=200, help="measured trials per error per source")
    parser.add_argument("--warmup", type=int, default=20, help="excluded trials per error per source")
    parser.add_argument("--raw", type=Path, help="also save measured rows as JSON Lines")
    args = parser.parse_args()
    if args.samples < 1 or args.warmup < 0:
        parser.error("samples must be positive and warmup nonnegative")

    def stalled(signum, frame):
        raise TimeoutError("benchmark made no progress for 30 seconds")

    signal.signal(signal.SIGALRM, stalled)
    signal.alarm(30)
    with tempfile.TemporaryDirectory(prefix="c100 diagnostics ") as directory:
        base = Path(directory)
        cc = base / "c100"
        shutil.copy2(args.compiler, cc)
        version = subprocess.check_output([cc, "--version"], text=True).strip()
        digest = hashlib.sha256(cc.read_bytes()).hexdigest()[:16]
        results = [measure(base, cc, work, args.warmup, args.samples) for work in WORK]
    signal.alarm(0)
    if args.raw:
        with args.raw.open("w") as out:
            for rows, _, _, _ in results:
                for row in rows:
                    print(json.dumps(row, sort_keys=True), file=out)
    report(args, results, version, digest)


if __name__ == "__main__":
    main()
