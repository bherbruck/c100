"""Issue #8. Verify and time UTF-8 decoding and JSON document validation."""
import argparse
import ctypes as ct
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import random
import re
import shutil
from statistics import median
import struct
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
C100 = {"fast", "full", "stage0"}
SYMBOLS = {"scan": "c100abi2_textbench_4_scan_vSAMI", "parse": "c100abi2_textbench_5_parse_vSAMI",
           "touch": "c100abi2_textbench_5_touch_vSAMI"}
TIMER = time.monotonic_ns


def digest(data):
    return sha256(data).hexdigest()


def classify(line):
    """Independent JSON parser, plus the standard library's depth and scalar policies."""
    def inspect(v, depth):
        if isinstance(v, str):
            v.encode("utf-8")
        elif isinstance(v, (list, dict)):
            if depth >= 64:
                raise ValueError("depth")
            if isinstance(v, dict):
                for k in v:
                    k.encode("utf-8")
                v = v.values()
            for child in v:
                inspect(child, depth + 1)

    def invalid(_):
        raise ValueError("nonfinite")

    try:
        v = json.loads(line.decode("utf-8"), parse_constant=invalid)
        inspect(v, 0)
    except ValueError:
        return 0
    if isinstance(v, bool):
        return 5 if v else 6
    return {dict: 1, list: 2, str: 3, int: 4, float: 4, type(None): 7}[type(v)]


def fixture(op, src):
    if op == "scan":
        try:
            words = list(map(ord, src.decode("utf-8")))
        except UnicodeDecodeError as error:
            words = [*map(ord, src[:error.start].decode("utf-8")), 0x110000]
    else:
        if not src.endswith(b"\n"):
            raise ValueError("unterminated JSON line")
        words = [classify(line) for line in src[:-1].split(b"\n")]
    return op, src, struct.pack(f"<{len(words)}I", *words)


def corpora():
    rng = random.Random(80208)
    phrase = "field: café | Καλημέρα | 語 | 👩‍💻 | \0 | \U0010ffff\n"
    scan = "".join(f"{i}:{phrase}" for i in range(512)).encode()
    lines = []
    for i in range(160):
        doc = dict(id=i, label=phrase, samples=[True, False, None, -0.25, rng.randrange(2**31)],
                   meta={"path": "a\\b\"c", "exponent": 1.25e-23})
        lines.append(json.dumps(doc, ensure_ascii=bool(i % 2)).encode())
        lines.append(b' ["x",{},-2.75e+5,[]]\r')
        if i % 8 == 0:
            lines.append(b'{"bad":[0,1,]}')
    return {"utf8": fixture("scan", scan), "json": fixture("parse", b"\n".join(lines) + b"\n")}


def edge_cases():
    for sample in (b"", bytes(range(128)), b"\xc2\x80\xdf\xbf\xe0\xa0\x80\xed\x9f\xbf",
                   b"\xf0\x90\x80\x80\xf4\x8f\xbf\xbf", b"\x80", b"\xc0\x80", b"\xff",
                   b"\xc2", b"\xe0\x80\x80", b"\xed\xa0\x80", b"\xf4\x90\x80\x80",
                   b"\xe2\x82", b"x\xf0\x9f\x92", b"ok\xc2_", b"x\xef\xbf!", b"y\xf0\x90\x80!"):
        yield fixture("scan", sample)
    docs = [b"", b" ", b"\tfalse", b"{}[]", b'[1 2]', b"0", b"null", b"true", b"NaN",
            b"-1E+03", b"+2", b"5.", b".1", b"00", b"0e-", b"tRue", b"tru", b"nullz",
            b'{"x":1,"x":2}', b'{"x":}', b'{"a" 0}', b'{"a":1,}', b'{]', b'[', b'[]',
            b'""', b'"a\x01"', b'"\x80"', b'"\xed\xae\x80"', br'"\ud800\udc00"',
            br'"\ud800"', br'"\udfff"', br'"\ud800\ud800"', br'"\u12xz"', br'"\a"',
            br'"\"\\\/\b\f\n\r\t"', b'"unclosed', b'[' * 64 + b'0' + b']' * 64,
            b'[' * 65 + b']' * 65, b'{"e":' * 65 + b'null' + b'}' * 65]
    if any(b"\n" in line for line in docs):
        raise ValueError("line break in edge document")
    yield fixture("parse", b"\n".join(docs) + b"\n")


def symbol(name, op):
    return SYMBOLS[op] if name in C100 else op


def verify(name, lib, samples):
    dll = ct.CDLL(str(lib))
    for op, src, dst in samples:
        call = getattr(dll, symbol(name, op))
        call.argtypes = [ct.c_void_p, ct.c_size_t, ct.c_void_p, ct.c_size_t]
        call.restype = ct.c_int
        guarded = b"\xbd" + src + b"\xbd"
        a = (ct.c_ubyte * len(guarded)).from_buffer_copy(guarded)
        guard = b"\xef\xbe\xad\xde"
        expected = guard + dst + guard
        b = (ct.c_uint32 * (len(dst)//4 + 2)).from_buffer_copy(guard + b"\xff"*len(dst) + guard)
        status = call(ct.byref(a, 1), len(src), ct.byref(b, 4), len(dst)//4)
        if status or bytes(a) != guarded:
            raise ValueError(f"{name} {op} input damage or status {status} on {len(src)} bytes")
        if bytes(b) != expected:
            i = next(i for i, (x, y) in enumerate(zip(bytes(b), expected)) if x != y)
            raise ValueError(f"{name} {op} incorrect output at byte {i-4}")


def invoke(*cmd, env=None):
    result = subprocess.run(cmd, env=env, capture_output=True, timeout=120)
    if result.returncode:
        raise RuntimeError(f"{cmd} returned {result.returncode}: {result.stderr.decode(errors='replace')[:2048]}")
    return result.stdout.decode()


def compile_lib(name, tools, out, env):
    lib = out / "libc100.so"
    if name in C100:
        cmd = [tools.get(name, tools["standalone"]), "build", HERE/"text.c100",
               "--c-api", "--opt", "2", "-o", out]
    else:
        out.mkdir()
        if name == "rust":
            cmd = [tools[name], "--edition=2021", "--crate-type=cdylib", "-C", "opt-level=3",
                   "-C", "panic=abort", HERE/"text.rs", "-o", lib]
        else:
            cpp = name == "cpp"
            cmd = [tools[name], "-x", "c++" if cpp else "c", "-std=c++20" if cpp else "-std=c17",
                   "-O3", "-fPIC", "-shared", HERE/"text.c", "-o", lib]
    start = TIMER()
    invoke(*cmd, env=env)
    ns = TIMER() - start
    if name in C100:
        header = (out/"c100.h").read_text()
        for fn in SYMBOLS.values():
            if f"extern int {fn}(const uint8_t *a0, size_t n0, uint32_t *a1, size_t n1);" not in header:
                raise ValueError(f"unexpected borrowed-view ABI for {fn}")
    flags = [str(arg).replace(str(out), "$OUT").replace(str(HERE), "$BENCH") for arg in cmd]
    return lib, flags, ns


def audit(folder, tools, cmd):
    trace = folder/"trace"
    result = invoke(tools["strace"], "-o", trace, "-e", "trace=mmap,munmap,brk,write",
                    folder/"audit", *cmd, "1", "1")
    calls, frees, requested = map(int, result.split())
    lines = trace.read_text().splitlines()
    start, end = (next(i for i, line in enumerate(lines) if line.startswith(f'write(2, "{s}\\n"'))
                  for s in ("begin", "end"))
    if start >= end:
        raise ValueError("audit markers out of order")
    region = lines[start+1:end]
    sizes = [int(line.split(",")[1]) for line in region if line.startswith("mmap(")]
    if any("= -1" in line for line in region):
        raise ValueError(region)
    return dict(heap_calls=calls, free_calls=frees, heap_requested_bytes=requested,
                mmap_calls=len(sizes), mmap_requested_bytes=sum(sizes),
                munmap_calls=sum(line.startswith("munmap(") for line in region),
                brk_calls=sum(line.startswith("brk(") for line in region))


def trial(host, cmd, warmup, reps):
    start = TIMER()
    ready, wall, cpu, peak = map(int, invoke(host, *cmd, str(warmup), str(reps)).split())
    if ready <= start or min(wall, cpu, peak) <= 0:
        raise ValueError("no measurement")
    return dict(startup_ns=ready-start, wall_ns=wall, cpu_ns=cpu, peak_rss_kib=peak)


def edits(folder, tools, args):
    project = folder / "project"
    project.mkdir()
    text = (HERE/"text.c100").read_text().replace("module textbench;", "module main;")
    main = "i32 main(){u8[3] src=[34,65,34];return cast<i32>(classify(view(src,0,3)));}\n"
    (project/"main.c100").write_text(text + main)
    result = {}
    for name in ("standalone", "stage0"):
        if name not in tools:
            continue
        data = json.loads(invoke(tools[name], "bench", "--project", project, "--replace",
                                 "return 3;", "return 8;", "--samples", str(args.samples),
                                 "--warmup", str(args.warmup), "--call", "main"))
        if data["project"]["result_bits"] != [f"{v:016x}" for v in (3, 8)]:
            raise ValueError(f"{name} incorrect classifier edit result")
        result[name] = data
    return result


def run(args, folder, tools, report):
    inputs = corpora()
    samples = [*edge_cases(), *inputs.values()]
    touch = {}
    for key, (_, src, dst) in inputs.items():
        # Same lengths and prefilled 0xff words as the real kernel calls.
        touch[key + "-touch"] = "touch", src, struct.pack("<I", src[0]) + b"\xff" * (len(dst) - 4)
    report["inputs"] = {}
    for key, (op, src, dst) in {**inputs, **touch}.items():
        (folder/key).write_bytes(struct.pack("<II", len(src), len(dst)//4) + src + dst)
        report["inputs"][key] = dict(op=op, bytes=len(src), words=len(dst)//4,
                                     input_sha256=digest(src), output_sha256=digest(dst))
    envs = {}
    for name, pipeline in (("fast", "codegen"), ("full", "default<O2>")):
        env = dict(os.environ, C100_LLC=tools["llc"], C100_LD=tools["ld"],
                   C100_OPT=tools["opt"] if name == "full" else "off")
        info = json.loads(invoke(tools["standalone"], "toolchain", env=env))
        if info["pipeline"] != pipeline or info["level"] != 2:
            raise ValueError(info)
        report[name] = info
        envs[name] = env
    if args.stage0:
        envs["stage0"] = dict(os.environ, C100_CLANG=tools["clang"])
    if not args.standalone_only:
        envs.update(c=None, cpp=None, rust=None)

    def build(name, path):
        lib, flags, ns = compile_lib(name, tools, path, envs[name])
        cases = [*samples, *touch.values()] if name in C100 else samples
        verify(name, lib, cases)
        report["variants"][name] = dict(flags=flags, bytes=lib.stat().st_size, verified=len(cases))
        return lib, ns

    # Validate every lane, including full timed payloads, before collecting timings.
    libraries = {}
    for name in envs:
        libraries[name], _ = build(name, folder/name)
    if args.check:
        return
    rng = random.Random(args.seed)
    for i in range(args.builds):
        for name in rng.sample(list(envs), len(envs)):
            fresh = folder/f"build-{i}-{name}"
            _, ns = build(name, fresh)
            report["builds"].append(dict(name=name, round=i, wall_ns=ns))
            shutil.rmtree(fresh)

    for kind, extra in (("host", []), ("audit", ["-DAUDIT", "-fno-builtin"])):
        invoke(tools["c"], "-std=c17", "-O2", *extra, HERE/"text-host.c", "-ldl", "-o", folder/kind)
    commands = {}
    for name, path in libraries.items():
        cases = {**inputs, **touch} if name in C100 else inputs
        for key, (op, _, _) in cases.items():
            cmd = [path, symbol(name, op), folder/key]
            commands[name, key] = cmd
            record = report["variants"][name]
            record.setdefault("audit", {})[key] = audit(folder, tools, cmd)

    for i in range(args.samples):
        for name, key in rng.sample(list(commands), len(commands)):
            cmd = commands[name, key]
            result = trial(folder/"host", cmd, args.warmup, args.repetitions)
            report["trials"].append(dict(name=name, case=key, round=i, **result))
    report["incremental"] = edits(folder, tools, args)
    for name, key in commands:
        rows = [row for row in report["trials"] if row["name"] == name and row["case"] == key]
        med = {k: median(r[k] for r in rows) for k in ("wall_ns", "cpu_ns", "startup_ns")}
        print(f"{name:7} {key}: wall {med['wall_ns']/args.repetitions/1000:.1f} us, "
              f"CPU {med['cpu_ns']/args.repetitions/1000:.1f} us, startup {med['startup_ns']/1e6:.3f} ms")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--standalone", required=True, type=Path, help="installed bin/c100")
    parser.add_argument("--stage0", type=Path, help="reference build/c100")
    parser.add_argument("--standalone-only", action="store_true", help="C frontend-free --check")
    parser.add_argument("--check", action="store_true", help="verify without a timing report")
    parser.add_argument("--cpu", type=int, help="pin measurements to this Linux logical CPU")
    parser.add_argument("--samples", type=int, default=11)
    parser.add_argument("--repetitions", type=int, default=16)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--builds", type=int, default=3)
    parser.add_argument("--seed", type=int, default=80208)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--standalone-revision")
    parser.add_argument("--stage0-revision")
    args = parser.parse_args()
    if sys.platform != "linux" or platform.machine() != "x86_64":
        parser.error("requires Linux x86-64")
    if args.standalone_only and (not args.check or args.stage0):
        parser.error("--standalone-only requires --check and excludes --stage0")
    if min(args.samples, args.repetitions, args.warmup, args.builds) < 1:
        parser.error("counts must be positive")
    if args.cpu is not None:
        os.sched_setaffinity(0, {args.cpu})
    affinity = sorted(os.sched_getaffinity(0))
    if not args.check and (len(affinity) != 1 or not args.output):
        parser.error("measurements require --cpu and --output")
    if args.check and args.output:
        parser.error("--check does not produce timings")
    tools = {"standalone": str(args.standalone.resolve())}
    candidates = dict(llc=("C100_LLC", "llc"), ld=("C100_LD", "ld"), opt=("C100_OPT", "opt"))
    if args.stage0:
        tools["stage0"] = str(args.stage0.resolve())
        candidates.update(clang=("C100_CLANG", "clang"))
    if not args.standalone_only:
        candidates.update(c=("CC", "gcc"), cpp=("CXX", "g++"),
                          rust=("C100_RUSTC", os.getenv("RUSTC", "rustc")))
    if not args.check:
        candidates["strace"] = ("STRACE", "strace")
    files = [HERE/f"text.{suffix}" for suffix in ("c", "rs", "c100", "py")]
    files += [HERE/"text-host.c", ROOT/"std/json.c100", ROOT/"std/utf8.c100"]
    report = dict(schema=1, success=False, settings={k: v for k, v in vars(args).items()
                  if k not in ("output", "standalone", "stage0")}, variants={}, builds=[], trials=[],
                  sources={str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in files})
    try:
        for key, (env, default) in candidates.items():
            tool = shutil.which(os.environ.get(env) or default)
            if not tool:
                raise ValueError(f"missing {key}, set {env} to its executable")
            tools[key] = os.path.abspath(tool)
        if not args.check:
            revision = None
            if shutil.which("git"):
                git = subprocess.run(["git", "-C", ROOT, "rev-parse", "HEAD"], capture_output=True)
                if git.returncode == 0:
                    revision = git.stdout.decode().strip()
            report.update(revision=revision, tools=tools,
                compiler_sha256={name:digest(Path(tools[name]).read_bytes())
                                 for name in ("standalone", "stage0") if name in tools},
                engine_sha256=digest((args.standalone.resolve().parent/"c100-ir").read_bytes()),
                versions={k: invoke(v, "--version").splitlines()[0] for k, v in tools.items()},
                host=dict(affinity=affinity, platform=platform.platform(), python=platform.python_version(),
                          cpu=next((x.split(":")[1].strip() for x in Path("/proc/cpuinfo").read_text()
                                    .splitlines() if x.startswith("model name")), "unknown"),
                          logical_cpus=os.cpu_count()))
        with tempfile.TemporaryDirectory(prefix="textbench-") as tmp:
            run(args, Path(tmp), tools, report)
        report["success"] = True
        print("verified UTF-8 and JSON:", ", ".join(report["variants"]))
    except Exception as exc:
        report["failure"] = str(exc)
        raise
    finally:
        if args.output:
            args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
