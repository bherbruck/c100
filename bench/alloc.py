#!/usr/bin/env python3
"""Validate and measure allocation workloads using ordinary executable entry points."""
import argparse
from collections import Counter
import fcntl
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import platform
import random
import re
import shutil
import statistics
import struct
import subprocess
import sys
import tempfile
import termios
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT/"tools"))
from test_lsp import Client, span

SOURCE = (HERE/"alloc.c100").read_text()
WORK = {"arena": 1, "collection": 2}
CLOCK = time.perf_counter_ns


def oracle(name, seed, rounds):
    """Compute contents without pages, and costs independently from the lengths."""
    digest = allocs = requested = peak = items = 0
    sizes = Counter()
    for _ in range(rounds):
        n = seed % 64 + 1
        items += n
        values = bytearray()
        previous = seed
        for i in range(n):
            previous = (33 * previous + seed + 13 * i) % 251
            values.append(previous)
            digest = (31 * digest + previous + i) % 65521
        if name == "arena":
            allocs += 2 * n
            requested += 32 * n
            peak = 32
        else:
            capacity = 1 << max(2, (n-1).bit_length())
            allocs += capacity.bit_length() - 2
            requested += 8 * (2 * capacity - 4)
            peak = max(peak, 32 if capacity == 4 else 12 * capacity)
            sizes[capacity] += 1
        seed = (seed + digest + 17) % 256
    answer = values.ljust(64, b"\xff") + struct.pack("<5I", digest, allocs, allocs, requested, peak)
    return bytes(answer), dict(items=items, allocations=allocs, releases=allocs, requested_bytes=requested,
                               peak_live_bytes=peak, final_capacities=dict(sizes),
                               output_sha256=sha256(answer).hexdigest())


def request(name, seed, rounds):
    return struct.pack("<BBH", WORK[name], seed, rounds)


def packet(name, seed, rounds):
    return request(name, seed, rounds) + oracle(name, seed, rounds)[0]


def run(*args, data=b"", env=None, status=0):
    p = subprocess.run(args, input=data, env=env, capture_output=True, timeout=120)
    if p.returncode != status:
        raise ValueError((args, p.returncode, status, (p.stderr or p.stdout)[:500]))
    return p.stdout


def validate(exe):
    # Check every possible final length. Several multiround requests exercise
    # reuse, changes of length and the complete feedback recurrence.
    fixtures = b"".join(packet(name, seed, count) for name in WORK
                        for seed, count in [*((i, 1) for i in range(64)), (255, 2), (128, 257)])
    if run(exe, data=fixtures):
        raise ValueError("unexpected program output")
    valid = packet("collection", 63, 1)
    corrupt = [0, 32, 63, 64, 68, 72, 76, 80, 83]
    for index in corrupt:
        wrong = bytearray(valid)
        wrong[4+index] ^= 1
        run(exe, data=wrong, status=4)
    for data, status in [(b"\x03", 2), (request("arena", 0, 0), 2),
                         (valid[:3], 3), (valid[:-1], 3), (valid+b"\x01", 3)]:
        run(exe, data=data, status=status)
    return dict(requests=len(fixtures)//88, corruptions=len(corrupt), malformed=5,
                fixture_sha256=sha256(fixtures).hexdigest())


def exhausted():
    # Keep the original workload and allocation spans. This untimed wrapper
    # holds all slots through each request to exercise the mapping fallback.
    call = "run_batch(&mut out,op,rounds,seed);"
    if SOURCE.count(call) != 1:
        raise ValueError("cannot locate the batch call")
    source = SOURCE.replace(call, "pressure(&mut out,op,rounds,seed);")
    body = "".join(f"auto p{i}=alloc({i});" for i in range(8))
    body += "run_batch(out,op,rounds,seed);"
    body += "".join(f"#check(*p{i}=={i});free(p{i});" for i in range(8))
    return source + "void pressure(mut Output* out,usize op,usize rounds,usize seed){" + body + "}\n"


def audit(exe, directory, fallback):
    """Trace only untimed standalone processes. Pair each unmap with its mapping."""
    log = directory/"trace"
    trace = ["strace", "-qq", "-o", log, "-e", "trace=mmap,munmap"]
    result = {}
    for name in WORK:
        data = b"".join(packet(name, s, 1) for s in range(64))
        run(*trace, exe, data=data)
        active = {}
        observed = []
        for line in log.read_text().splitlines():
            mapping = re.fullmatch(r"mmap\(NULL, (\d+), PROT_READ\|PROT_WRITE, MAP_PRIVATE\|MAP_ANONYMOUS, -1, 0\)\s+= (0x[0-9a-f]+)", line)
            release = re.fullmatch(r"munmap\((0x[0-9a-f]+), (\d+)\)\s+= 0", line)
            if mapping:
                size, addr = mapping.groups()
                if addr in active:
                    raise ValueError(line)
                active[addr] = int(size)
                observed.append(int(size))
            elif release:
                addr, size = release.groups()
                if active.pop(addr) != int(size):
                    raise ValueError(line)
                observed.append(-int(size))
            else:
                raise ValueError(line)
        expected = [8527872]  # one guarded root task
        if name == "collection" and fallback:
            for n in range(1, 65):
                width = 4
                expected.append(32)
                while width < n:
                    expected.extend([width*16, -width*8])
                    width *= 2
                expected.append(-width*8)
        expected.append(-8527872)
        if active or observed != expected:
            raise ValueError((name, "unexpected mapping trace", observed[:20]))
        calls = Counter(size for size in observed[1:-1] if size > 0)
        result[name] = dict(requests=64, task_bytes=expected[0], owner_mmaps_by_bytes=dict(calls),
                            owner_munmaps=sum(calls.values()), unmatched=len(active))
    if not fallback:
        return result
    # Inject failure after the root stack mapping and before the first
    # collection allocation. No verifier response can mask this trap.
    position = SOURCE.index("alloc([0,0,0,0])")
    end = position + len("alloc([0,0,0,0])")
    fail = subprocess.run([*trace, "-e", "inject=mmap:error=ENOMEM:when=2", exe],
                          capture_output=True, input=packet("collection", 63, 1), timeout=10)
    if (fail.returncode, fail.stdout, fail.stderr) != (101, b"", f"T0007 at [{position},{end})\n".encode()):
        raise ValueError(f"missing allocation failure trap: {fail}")
    if len(log.read_text().splitlines()) != 2:
        raise ValueError("unexpected mapping calls on allocation failure")
    result["failure_span"] = [position, end]
    return result


def edit(cli, folder):
    uri = (folder/"edit.c100").as_uri()
    with subprocess.Popen([cli, "lsp"], cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
        try:
            client = Client(p)
            client.request("initialize", processId=None, capabilities={})
            client.notify("initialized")
            client.open(uri, SOURCE)
            replacement = dict(range=span(SOURCE, "17) % 256"), text="19) % 256")
            start = CLOCK()
            client.notify("textDocument/didChange", textDocument=dict(uri=uri, version=2),
                          contentChanges=[replacement])
            issues = client.diagnostics(uri, 2)
            ns = CLOCK() - start
            if issues:
                raise ValueError(issues)
            client.request("shutdown")
            client.notify("exit")
            if p.wait(timeout=10):
                raise ValueError("LSP exit failed")
            return dict(wall_ns=ns, stats=client.stats)
        finally:
            if p.poll() is None:
                p.kill()


class Worker:
    """A process stopped at each input boundary, with no timer in the program."""
    def __init__(self, path):
        before = CLOCK()
        self.p = subprocess.Popen([path], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, bufsize=0)
        self.root = Path("/proc")/str(self.p.pid)
        try:
            self.wait_input()
            self.startup = dict(wall_ns=CLOCK()-before, **self.memory())
        except BaseException:
            self.close(True)
            raise

    def wait_input(self):
        # The parent never sends the next message early. No pending pipe
        # bytes plus a sleeping reader means that the preceding step ended.
        deadline = CLOCK()+30_000_000_000
        while CLOCK() < deadline:
            if self.p.poll() is not None:
                raise RuntimeError((self.p.returncode, self.p.stderr.read(512)))
            pending = fcntl.ioctl(self.p.stdin.fileno(), termios.FIONREAD, bytes(4))
            if not any(pending) and (self.root/"stat").read_text().rsplit(")", 1)[1].split()[0] == "S":
                call = (self.root/"syscall").read_text().split()
                # Linux x86-64 read on fd 0 or poll with one descriptor.
                if call[0] == "0" and int(call[1], 0) == 0 or call[0] == "7" and int(call[2], 0) == 1:
                    return
            os.sched_yield()
        raise TimeoutError("program did not reach the next blocking read")

    def memory(self):
        raw = (self.root/"status").read_text()
        def field(name):
            return int(re.search(r"^"+name+r":\s*(\d+) kB", raw, re.M)[1])
        return dict(vm_hwm_kib=field("VmHWM"), vm_rss_kib=field("VmRSS"))

    def batch(self, payload, expected):
        def cpu():
            return int((self.root/"schedstat").read_text().split()[0])
        initial = cpu()
        start = CLOCK()
        if self.p.stdin.write(payload) != len(payload):
            raise RuntimeError("short command")
        self.wait_input()
        elapsed = CLOCK()-start
        used = cpu()-initial
        if used <= 0:
            raise RuntimeError("missing scheduler accounting")
        stats = dict(cpu_ns=used, wall_ns=elapsed, **self.memory())
        # The output comparison and its 84 byte reads are outside the timer.
        if self.p.stdin.write(expected) != len(expected):
            raise RuntimeError("short verification")
        self.wait_input()
        return stats

    def close(self, abort=False):
        if abort:
            self.p.kill()
        out, err = self.p.communicate(timeout=10)
        if not abort and (self.p.returncode or out or err):
            raise RuntimeError((self.p.returncode, out, err[:512]))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def setup(args, record):
    cli = args.standalone.resolve()
    candidates = {"llc": ("C100_LLC", "llc"), "ld": ("C100_LD", "ld"), "opt": ("C100_OPT", "opt")}
    if args.stage0:
        candidates["clang"] = ("C100_CLANG", "clang")
    else:
        record["unsupported"]["stage0"] = "no stage-zero driver supplied"
    if not args.standalone_only:
        candidates.update(c=("CC", "gcc"), cpp=("CXX", "g++"), rust=("RUSTC", "rustc"))
    if args.audit:
        candidates["strace"] = ("", "strace")
    tools = {}
    for name, (variable, fallback) in candidates.items():
        tool = os.getenv(variable) or fallback
        if name == "rust":
            tool = os.getenv("C100_RUSTC") or tool
        if name == "opt" and tool == "off":
            tool = "opt"
        path = shutil.which(tool)
        if not path:
            if name in ("c", "cpp", "rust"):
                record["unsupported"][name] = f"{tool} unavailable"
                continue
            raise FileNotFoundError(tool)
        tools[name] = str(Path(path).absolute())
        record["versions"][name] = run(path, "--version").decode().splitlines()[0]
    record["tools"] = tools
    for name in ("c100", "c100-ir", "c100-plan", "c100-lsp"):
        record["compiler_sha256"][name] = digest(cli.parent/name)
    configs = {}
    flags = ["build", "alloc.c100", "--async", "serve", "--stdin", "--opt", "2"]
    for name, opt, pipeline in (("fast", "off", "codegen"), ("full", tools["opt"], "default<O2>")):
        env = dict(os.environ, C100_LLC=tools["llc"], C100_LD=tools["ld"], C100_OPT=opt,
                   C100_CLANG="/missing/clang")
        info = json.loads(run(cli, "toolchain", env=env))
        if info["pipeline"] != pipeline or info["level"] != 2:
            raise ValueError((name, info))
        record["pipelines"][name] = info
        configs[name] = ([str(cli), *flags], env)
    if args.stage0:
        stage0 = args.stage0.resolve()
        env = dict(os.environ, C100_CLANG=tools["clang"])
        env.pop("C100_OPT", None)
        configs["stage0"] = ([str(stage0), *flags], env)
        record["compiler_sha256"]["stage0"] = digest(stage0)
        record["versions"]["stage0"] = run(stage0, "--version").decode().strip()
    for name, control in [
            ("c", ["-std=c17", "-O3", "-Wall", "-Wextra", "alloc.c"]),
            ("cpp", ["-x", "c++", "-std=c++20", "-O3", "-Wall", "-Wextra", "alloc.c"]),
            ("rust", ["--edition=2021", "-C", "opt-level=3", "-C", "panic=abort",
                      "-C", "strip=debuginfo", "alloc.rs"])]:
        if name in tools:
            configs[name] = ([tools[name], *control], None)
    for name, (command, _) in configs.items():
        record["variants"][name] = dict(command=[*command, "-o", "program"])
    return configs


def build(folder, config, source=None):
    folder.mkdir()
    command, env = config
    for name in ("alloc.c100", "alloc.c", "alloc.rs"):
        if name in command:
            if name == "alloc.c100" and source is not None:
                (folder/name).write_text(source)
            else:
                shutil.copyfile(HERE/name, folder/name)
    before = CLOCK()
    proc = subprocess.run([*command, "-o", "program"], env=env, cwd=folder, capture_output=True, timeout=120)
    ns = CLOCK()-before
    if proc.returncode:
        raise RuntimeError((command, proc.returncode, (proc.stderr or proc.stdout)[:600]))
    exe = folder/"program"
    return exe, dict(wall_ns=ns, file_bytes=exe.stat().st_size, sha256=digest(exe))


def trials(args, configs, root, record):
    rng = random.Random(args.seed)
    programs = {}
    for name in rng.sample(list(configs), len(configs)):
        exe, metadata = build(root/name, configs[name])
        programs[name] = exe
        row = record["variants"][name]
        row.update(file_bytes=metadata["file_bytes"], sha256=metadata["sha256"], validation=validate(exe))
        if args.audit and name in ("fast", "full"):
            row["audit"] = audit(exe, root, args.legacy_mappings)
            if not args.legacy_mappings:
                probe, _ = build(root/(name+"-pressure"), configs[name], exhausted())
                row["pressure"] = dict(validation=validate(probe), audit=audit(probe, root, True))
    if args.check:
        return
    # All binaries have passed the complete oracle before any measured phase.
    def order(names, count):
        for cycle in range(-args.warmup, count):
            for label in rng.sample(list(names), len(names)):
                yield cycle, label

    data = record["trials"] = dict(build=[], edit=[], startup=[], work=[])
    for cycle, name in order(configs, args.builds):
        with tempfile.TemporaryDirectory(dir=root) as temp:
            exe, metadata = build(Path(temp)/"fresh", configs[name])
            validate(exe)
            data["build"].append(dict(cycle=cycle, variant=name, **metadata))
    editors = {"standalone": args.standalone.resolve()}
    if args.stage0:
        editors["stage0"] = args.stage0.resolve()
    for cycle, name in order(editors, args.edits):
        data["edit"].append(dict(cycle=cycle, variant=name, **edit(editors[name], root)))
    for cycle, name in order(configs, args.startups):
        worker = Worker(programs[name])
        worker.close()
        data["startup"].append(dict(cycle=cycle, variant=name, **worker.startup))

    # Each process handles one workload, so VmHWM cannot leak from the other.
    workers = {}
    try:
        for name in rng.sample(list(programs), len(programs)):
            for op in WORK:
                workers[name, op] = Worker(programs[name])
        for cycle in range(-args.warmup, args.samples):
            seed = rng.randrange(256)
            packet_data = {op: oracle(op, seed, args.rounds) for op in WORK}
            for name, op in rng.sample(list(workers), len(workers)):
                worker = workers[name, op]
                answer, meta = packet_data[op]
                timing = worker.batch(request(op, seed, args.rounds), answer)
                data["work"].append(dict(cycle=cycle, variant=name, workload=op, seed=seed,
                                         rounds=args.rounds, initial_rss_kib=worker.startup["vm_rss_kib"],
                                         **meta, **timing))
    finally:
        failed = sys.exc_info()[0] is not None
        cleanup = []
        for worker in workers.values():
            try:
                worker.close(failed)
            except Exception as exc:
                cleanup.append(exc)
        if cleanup and not failed:
            raise RuntimeError(cleanup)
    record["summary"] = summary(data)


def summary(data):
    rows = {}
    for phase, samples in data.items():
        rows[phase] = {}
        for name in sorted({s["variant"] for s in samples}):
            group = [s for s in samples if s["variant"] == name and s["cycle"] >= 0]
            if phase != "work":
                rows[phase][name] = dict(median_wall_ns=statistics.median(s["wall_ns"] for s in group))
                continue
            result = rows[phase][name] = {}
            for op in WORK:
                trials = [s for s in group if s["workload"] == op]
                times = sorted(s["cpu_ns"]/s["rounds"] for s in trials)
                result[op] = dict(median_cpu_ns_per_round=statistics.median(times),
                                  p95_cpu_ns_per_round=times[math.ceil(.95*len(times))-1],
                                  median_wall_ns_per_round=statistics.median(
                                      s["wall_ns"]/s["rounds"] for s in trials),
                                  peak_vm_hwm_kib=max(s["vm_hwm_kib"] for s in trials))
    return rows


def quota():
    try:
        folder = Path("/sys/fs/cgroup")
        counters = dict(row.split() for row in (folder/"cpu.stat").read_text().splitlines())
        return dict(cpu_max=(folder/"cpu.max").read_text().strip(),
                    throttled_usec=int(counters["throttled_usec"]),
                    throttled_periods=int(counters["nr_throttled"]))
    except (OSError, KeyError):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--standalone", required=True, type=Path, help="installed bin/c100")
    parser.add_argument("--stage0", type=Path, help="source bootstrap driver")
    parser.add_argument("--standalone-only", action="store_true", help="omit C/C++/Rust and stage zero")
    parser.add_argument("--compiler-revision", help="source commit of the standalone compiler")
    parser.add_argument("--stage0-revision", help="source commit of the bootstrap compiler")
    parser.add_argument("--check", action="store_true", help="deterministic validation only")
    parser.add_argument("--audit", action="store_true", help="trace standalone allocation syscalls with strace")
    parser.add_argument("--legacy-mappings", action="store_true",
                        help="audit a pre-pool compiler that maps every owner")
    parser.add_argument("--cpu", type=int)
    parser.add_argument("--seed", type=int, default=20808)
    parser.add_argument("--samples", type=int, default=21)
    parser.add_argument("--rounds", type=int, default=1024)
    parser.add_argument("--builds", type=int, default=3)
    parser.add_argument("--edits", type=int, default=7)
    parser.add_argument("--startups", type=int, default=7)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.legacy_mappings and not args.audit:
        parser.error("--legacy-mappings requires --audit")
    if args.standalone_only and args.stage0:
        parser.error("--stage0 conflicts with --standalone-only")
    if not 1 <= args.rounds <= 65535 or min(args.samples, args.builds, args.edits, args.startups, args.warmup) < 1:
        parser.error("expected 1..65535 rounds and positive trial counts")
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        parser.error("requires Linux x86-64")
    if args.cpu is not None:
        os.sched_setaffinity(0, {args.cpu})
    if not args.check and len(os.sched_getaffinity(0)) != 1:
        parser.error("pin one CPU with --cpu")
    try:
        revision = run("git", "-C", ROOT, "rev-parse", "HEAD").decode().strip()
    except (OSError, ValueError):
        revision = None
    files = [HERE/n for n in ("alloc.py", "alloc.c100", "alloc.c", "alloc.rs")] + [ROOT/"tools/test_lsp.py"]
    record = dict(schema=1, success=False, mode="check" if args.check else "timing", revision=revision,
                  source_sha256={p.name:digest(p) for p in files}, variants={}, unsupported={},
                  compiler_revision=args.compiler_revision, stage0_revision=args.stage0_revision,
                  versions={}, compiler_sha256={}, pipelines={},
                  settings={k:v for k,v in vars(args).items() if not isinstance(v, Path)},
                  host=dict(platform=platform.platform(), python=platform.python_version(),
                            affinity=sorted(os.sched_getaffinity(0)), logical_cpus=os.cpu_count(),
                            cpu=next(line.split(":")[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                                     if line.startswith("model name")),
                            page_bytes=os.sysconf("SC_PAGESIZE")))
    if not args.check:
        record["host"]["quota_before"] = quota()
    try:
        configs = setup(args, record)
        with tempfile.TemporaryDirectory(prefix="c100-alloc-") as temp:
            trials(args, configs, Path(temp), record)
        record["success"] = True
    except Exception as exc:
        record["failure"] = repr(exc)
        raise
    finally:
        if not args.check:
            record["host"]["quota_after"] = quota()
        output = json.dumps(record, indent=2, sort_keys=True)+"\n"
        if args.output:
            args.output.write_text(output)
        else:
            sys.stdout.write(output)


if __name__ == "__main__":
    main()
