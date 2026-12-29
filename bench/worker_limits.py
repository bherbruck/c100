"""Run one native map workload with an explicit snapshot of CPU limits."""
import argparse
import json
import os
from pathlib import Path
import random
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


def program(case, request, setup, minimum=1, form="view"):
    count, rounds = pool.CASES[case]
    # Keep the checked policy and the timed loop in one stream module so
    # even --isolated-result runs the exact requested backend.
    src = pool.program(case, "choice.width", rounds + 1).decode()
    start = "module jobs;"
    assert src.startswith(start) and src.count("i32 main(){") == src.count("return 42;") == 1
    selection = setup + f"\n    auto choice = plan_grain({count}, {request}, observed, {minimum});"
    if form != "view":
        # Keep the standalone grammar narrow. Both forms receive the
        # very same width, selected once by the C100 policy.
        selection += "\n    usize lanes = choice.width;"
        old = f"parallel_map(view(src,0,{count}),view_mut(dst,0,{count}),job,choice.width);\n"
        loop = "parallel for (k in src, lanes) { dst[k] = job(src[k]); }"
        # Align the closing delimiters and subsequent source bytes. The
        # complete IR should match including every diagnostic span.
        direct = "parallel_map(src,dst,job,lanes".ljust(len(loop)-1) + ");"
        old += "        usize j=0;\n"
        if src.count(old) != 1:
            raise ValueError("missing map and verification cursor")
        # The checker uses token positions as local SSA names. Declare
        # the verification cursor before the differing token sequences.
        src = src.replace(old, "usize j=0;\n        " + (loop+"\n" if form == "loop" else direct))
        # Poison the destination outside every interval, including the
        # first call. This integer is also exactly representable in f64.
        poison = "2147483647"
        assert all(pool.oracle(x) < int(poison) for x in range(13))
        src = src.replace("dst=[" + ",".join(["0"]*count) + "]", "dst=[" + ",".join([poison]*count) + "]")
        src = src.replace("j=j+1;", f"dst[j]={poison}; j=j+1;")
        assert src.count(poison) >= count+1
    # Emit the count and reason after every map and result check completes.
    report = "\n".join(f"if (choice.reason == Reason.{reason}) {{ "
                       f"return {32*i} + cast<i32>(choice.active); }}"
                       for i, reason in enumerate(REASONS))
    src = src[len(start):].replace("i32 main(){", "i32 main(){\n    " + selection)
    return stream_policy() + src.replace("return 42;", report + "\n    return -1;").encode()


def measure(args, folder):
    snapshot = observe()
    setup, facts = snapshot_source(snapshot, args.limit, args.callers, args.backend == "serial")
    count, rounds = pool.CASES[args.case]
    calls = rounds + 1
    tools = pool.native_tools()
    if args.fast:
        del tools["opt"]
    forms = ["map", "loop"] if args.indexed else ["view"]
    reference = None
    builds = {}
    for form in forms:
        source = program(args.case, args.request, setup, args.minimum, form)
        module = subprocess.check_output([args.stream, MODES[args.backend]], input=source, env={"PATH": ""})
        ir = pool.instrument(module, calls)
        if not args.fast:
            ir = subprocess.check_output([tools["opt"], "-passes=default<O2>", "-S", "-o", "-", "-"], input=ir)
        obj, exe = folder / "job.o", folder / form
        subprocess.run([tools["llc"], "-O=2", "-filetype=obj", "-o", obj, "-"], input=ir, check=True)
        subprocess.run([tools["ld"], "-static", "-e", "_start", "--build-id=none", obj, "-o", exe], check=True)
        if form == "loop" and (module != reference or exe.read_bytes() != (folder/"map").read_bytes()):
            raise ValueError("indexed and map builds differ")
        reference = module
        builds[form] = dict(source=pool.digest(source), ir=pool.digest(module),
                            executable=pool.digest(exe.read_bytes()), bytes=exe.stat().st_size)
    samples = {form: [] for form in forms}
    answer = None
    rng = random.Random(pool.SEED)
    order = []
    for trial in range(1 if args.check else args.trials + 1):
        # Validate both programs before sampling either one.
        rng.shuffle(forms)
        order.append(forms.copy())
        for form in forms:
            if observe() != snapshot:
                raise RuntimeError("CPU observations changed before execution")
            p = subprocess.run([folder/form], capture_output=True, timeout=30, check=True, env={"PATH": ""})
            if observe() != snapshot or (answer is not None and p.stdout != answer):
                raise RuntimeError("CPU observations or policy changed")
            answer = p.stdout
            times = struct.unpack(f"<{calls}Q", p.stderr)
            if min(times) == 0:
                raise ValueError("empty timing interval")
            if trial:
                samples[form].append(times)
    reason, active = divmod(int(answer), 32)
    if not 1 <= active <= 16 or not 2 <= reason < len(REASONS):
        raise ValueError("invalid worker plan")
    result = dict(case=args.case, backend=args.backend, requested=args.request, minimum=args.minimum,
                  limits=facts, affinity=snapshot[1], active=active, reason=REASONS[reason],
                  compiler=pool.digest(args.stream.read_bytes()), pipeline="fast" if args.fast else "full")

    def timings(rows):
        warm = [t for x in rows for t in x[1:]]
        return dict(cold=pool.summary([x[0] for x in rows]), warm=pool.summary(warm), raw_ns=rows,
                    warm_items_per_second=count*len(warm)*1e9/sum(warm))

    if args.indexed or args.check:
        result.update(builds=builds, count=count, calls=calls, seed=pool.SEED, order=order,
                      revision=args.compiler_revision, check=args.check, kernel=os.uname().release,
                      runner=pool.digest(Path(__file__).read_bytes()), workload=pool.digest(Path(pool.__file__).read_bytes()),
                      cpu=next((x.split(":")[1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
                                if x.startswith("model name")), None),
                      tools={k: subprocess.check_output([v, "--version"], text=True).splitlines()[0]
                             for k, v in tools.items()})
        if not args.check:
            result["timings"] = {form: timings(rows) for form, rows in samples.items()}
    else:
        result.update(source=builds["view"]["source"], **timings(samples["view"]))
    return result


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
    parser.add_argument("--indexed", action="store_true", help="pair a whole-array map with an indexed loop")
    parser.add_argument("--fast", action="store_true", help="use llc O2 without the opt O2 pipeline")
    parser.add_argument("--check", action="store_true", help="validate without reporting times")
    parser.add_argument("--compiler-revision")
    args = parser.parse_args()
    if args.indexed and not args.check and not args.compiler_revision:
        parser.error("paired timing requires --compiler-revision")
    if not (1 <= args.request <= 16 and 1 <= args.limit < 1 << 64
            and 1 <= args.callers < 1 << 64 and 0 <= args.minimum < 1 << 64 and args.trials > 0):
        parser.error("request must be 1..16, limit and callers positive usize, minimum a usize, trials positive")
    with tempfile.TemporaryDirectory() as folder:
        print(json.dumps(measure(args, Path(folder))))


if __name__ == "__main__":
    main()
