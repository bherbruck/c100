"""Run one native map workload with an explicit snapshot of CPU limits."""
import argparse
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile

import pool


POLICY = Path(__file__).resolve().parents[1] / "std/workers.c100"
MODES = {"threads": "--threads-result", "pool": "--print-result",
         "serial": "--serial-result", "isolated": "--isolated-result"}
REASONS = ("Invalid", "Empty", "Serial", "Missing", "Requested", "Online",
           "Affinity", "Quota", "User", "Shared", "Length", "Grain")


def stream_policy():
    # The isolated-process stream profile accepts a single module.
    # Use the installed policy body under the workload's local name.
    data = POLICY.read_bytes()
    assert data.startswith(b"module std.workers;")
    return b"module jobs;" + data[len(b"module std.workers;"):]


def cpu_max(data):
    match = re.fullmatch(rb"(max|[1-9][0-9]{0,19}) ([1-9][0-9]{0,19})\n?", data)
    if match:
        unlimited = match[1] == b"max"
        quota = 0 if unlimited else int(match[1])
        period = int(match[2])
        if max(quota, period) < 1 << 64:
            return quota, period, unlimited
    return 0, 0, False


def observe():
    # Read only an unambiguous namespace root. Do not apply the host root
    # quota to a process in a different or nested cgroup.
    group = raw = b""
    try:
        with Path("/proc/self/cgroup").open("rb") as handle:
            group = handle.read(6)
        if group == b"0::/\n":
            with Path("/sys/fs/cgroup/cpu.max").open("rb") as handle:
                raw = handle.read(43)
    except OSError:
        pass
    try:
        online = max(0, os.sysconf("SC_NPROCESSORS_ONLN"))
        mask = sorted(os.sched_getaffinity(0))
    except OSError:
        online, mask = 0, []
    return online, mask, group, raw


def limits(online, affinity, quota, period, unlimited, user, callers, serial):
    return (f"Limits{{online:{online}, affinity:{affinity}, quota:{quota}, period:{period}, "
            f"unlimited:{str(unlimited).lower()}, user:{user}, callers:{callers}, "
            f"serial:{str(serial).lower()}}}")


def snapshot_source(snapshot, user, callers, serial):
    online, mask, group, raw = snapshot
    # Reject oversized masks instead of dropping high bits.
    bitmap = bytearray(max(mask) // 8 + 1) if mask and max(mask) < 65536 else bytearray()
    if bitmap:
        for cpu in mask:
            bitmap[cpu // 8] |= 1 << (cpu % 8)
    lines, views = [], []
    for name, data in (("group", group), ("quota", raw), ("mask", bitmap)):
        cells = ",".join(map(str, data)) or "0"
        lines.append(f"u8[{len(data) or 1}] {name} = [{cells}];")
        views.append(f"view({name},0,{len(data)})")
    params = ",".join(views + [str(online), str(user), str(callers), str(serial).lower()])
    lines.append(f"auto observed = linux_limits({params});")
    # Compare the parsed fields with an independent oracle before timing.
    quota, period, unlimited = cpu_max(raw) if group == b"0::/\n" else (0, 0, False)
    affinity = len(mask) if bitmap else 0
    lines.append(f"#check(observed.affinity == {affinity} && observed.quota == {quota} && "
                 f"observed.period == {period} && observed.unlimited == {str(unlimited).lower()});")
    return "\n    ".join(lines), limits(online, affinity, quota, period, unlimited, user, callers, serial)


def program(case, request, setup, minimum=1):
    count, rounds = pool.CASES[case]
    # Keep the checked policy and the timed loop in one stream module so
    # even --isolated-result runs the exact requested backend.
    src = pool.program(case, "choice.width", rounds + 1).decode()
    start = "module jobs;"
    assert src.startswith(start) and src.count("i32 main(){") == src.count("return 42;") == 1
    selection = setup + f"\n    auto choice = plan_grain({count}, {request}, observed, {minimum});"
    # Emit the count and reason after every map and result check completes.
    report = "\n".join(f"if (choice.reason == Reason.{reason}) {{ "
                       f"return {32*i} + cast<i32>(choice.active); }}"
                       for i, reason in enumerate(REASONS))
    src = src[len(start):].replace("i32 main(){", "i32 main(){\n    " + selection)
    return stream_policy() + src.replace("return 42;", report + "\n    return -1;").encode()


def measure(args, folder):
    snapshot = observe()
    setup, facts = snapshot_source(snapshot, args.limit, args.callers, args.backend == "serial")
    source = program(args.case, args.request, setup, args.minimum)
    module = subprocess.check_output([args.stream, MODES[args.backend]], input=source)
    calls = pool.CASES[args.case][1] + 1
    tools = pool.native_tools()
    ir = subprocess.check_output([tools["opt"], "-passes=default<O2>", "-S", "-o", "-", "-"],
                                 input=pool.instrument(module, calls))
    obj, exe = folder / "job.o", folder / "job"
    subprocess.run([tools["llc"], "-O=2", "-filetype=obj", "-o", obj, "-"], input=ir, check=True)
    subprocess.run([tools["ld"], "-static", "-e", "_start", "--build-id=none", obj, "-o", exe], check=True)
    samples = []
    answer = None
    for trial in range(args.trials + 1):
        if observe() != snapshot:
            raise RuntimeError("CPU observations changed before execution")
        p = subprocess.run([exe], capture_output=True, timeout=30, check=True)
        if observe() != snapshot or (answer is not None and p.stdout != answer):
            raise RuntimeError("CPU observations or policy changed")
        answer = p.stdout
        times = struct.unpack(f"<{calls}Q", p.stderr)
        if min(times) == 0:
            raise ValueError("empty timing interval")
        if trial:
            samples.append(times)
    reason, active = divmod(int(answer), 32)
    if not 1 <= active <= 16 or not 2 <= reason < len(REASONS):
        raise ValueError("invalid worker plan")
    return {"case": args.case, "backend": args.backend, "requested": args.request,
            "minimum": args.minimum, "limits": facts, "affinity": snapshot[1], "active": active, "reason": REASONS[reason],
            "compiler": pool.digest(args.stream.read_bytes()), "source": pool.digest(source),
            "cold": pool.summary([x[0] for x in samples]),
            "warm": pool.summary([t for x in samples for t in x[1:]]), "raw_ns": samples}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stream", type=Path, required=True)
    parser.add_argument("--backend", required=True, choices=MODES)
    parser.add_argument("--case", required=True, choices=pool.CASES)
    parser.add_argument("--request", type=int, default=16)
    parser.add_argument("--limit", type=int, default=16)
    parser.add_argument("--callers", type=int, default=1)
    parser.add_argument("--minimum", type=int, default=1, help="minimum items per active lane")
    parser.add_argument("--trials", type=int, default=9)
    args = parser.parse_args()
    if not (1 <= args.request <= 16 and 1 <= args.limit < 1 << 64
            and 1 <= args.callers < 1 << 64 and 0 <= args.minimum < 1 << 64 and args.trials > 0):
        parser.error("request must be 1..16, limit and callers positive usize, minimum a usize, trials positive")
    with tempfile.TemporaryDirectory() as folder:
        print(json.dumps(measure(args, Path(folder))))


if __name__ == "__main__":
    main()
