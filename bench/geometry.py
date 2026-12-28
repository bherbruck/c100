"""Validate strict geometry outputs, then benchmark checked native kernels."""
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
import subprocess
import sys
import tempfile
import time

from geometry_oracle import cases, packed
from test_lsp import Client, span

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCE = (HERE / "geometry.c100").read_text()
TIMER = time.perf_counter_ns
CANARY = 0xdeadbeefcafe1234
ABI = "c100abi2_geometry_9_transform_vSdMd"
SIGNATURE = (rb"^define internal void (@f\d+)\(i32 %depth, \{ ptr, i64 \} %p\d+, "
             rb"\{ ptr, i64 \} %p\d+\)(?: \"no-builtins\")? \{$")
BRIDGE = b"""
define i32 @geometry(ptr %src, i64 %n, ptr %dst, i64 %m) {
  %a = insertvalue {ptr, i64} poison, ptr %src, 0
  %b = insertvalue {ptr, i64} %a, i64 %n, 1
  %c = insertvalue {ptr, i64} poison, ptr %dst, 0
  %d = insertvalue {ptr, i64} %c, i64 %m, 1
  call void SYMBOL(i32 0, {ptr, i64} %b, {ptr, i64} %d)
  ret i32 0
}
"""


def run(*cmd, data=None, **kwargs):
    p = subprocess.run(cmd, input=data, capture_output=True, timeout=120, **kwargs)
    if p.returncode:
        raise RuntimeError(f"{cmd[0]} returned {p.returncode}: " +
                           (p.stderr or p.stdout).decode(errors="replace")[:1000])
    return p.stdout


def executable_source(inputs):
    # Exercise the ordinary standalone CLI and runtime with no LLVM adapter.
    chunks = [SOURCE]
    calls = []
    for num, (name, (src, expected, _)) in enumerate(inputs.items()):
        if name == "cloud":
            continue
        args = ",".join(f"f64_from_bits({v})" for v in src)
        chunks.append(f"void case{num}(){{f64[{len(src)}] a=[{args}];")
        chunks.append(f"f64[{len(expected)}] b=[" + ",".join(["0.0"]*len(expected)) + "];")
        chunks.append(f"transform(view(a,0,{len(src)}),view_mut(b,0,{len(expected)}));")
        chunks.extend(f"#check(f64_bits(b[{i}])=={v});" for i, v in enumerate(expected))
        chunks.append("}")
        calls.append(f"case{num}();")
    return "\n".join(chunks + ["i32 main(){", *calls, "return 0;}"])


def bridge(module):
    names = re.findall(SIGNATURE, module, re.M)
    if len(names) != 1 or b"@fpEnv()" not in module or b"call void @guard(" not in module:
        raise ValueError("unexpected checked slice signature or missing guards")
    return module + BRIDGE.replace(b"SYMBOL", names[0])


def standalone_checks(folder, inputs, variants, tools):
    path = folder / "edge.c100"
    path.write_text(executable_source(inputs))
    for label in variants:
        if label in ("fast", "full", "stage0"):
            exe = folder / ("exec-" + label)
            cc = tools["stage0" if label == "stage0" else "standalone"]
            opt = tools["opt"] if label == "full" else "off"
            run(cc, "build", path, "--opt", "2", "-o", exe,
                env=dict(os.environ, C100_OPT=opt))
            run(exe)
    # A malformed view length must trap in ordinary compiled code.
    path.write_text(SOURCE + """
i32 main() {
    f64[3] a = [1.0,2.0,3.0];
    f64[3] b = [0.0,0.0,0.0];
    transform(view(a,0,3),view_mut(b,0,3));
    return 0;
}
""")
    exe = folder / "invalid"
    run(tools["standalone"], "build", path, "--opt", "2", "-o", exe,
        env=dict(os.environ, C100_OPT=tools["opt"]))
    result = subprocess.run([exe], capture_output=True, timeout=10)
    if result.returncode != 101 or b"T0003" not in result.stderr:
        raise ValueError(f"expected checked shape trap, got {result!r}")


def build(folder, label, tools):
    folder.mkdir()
    lib = folder / "geometry.so"
    commands = []
    source = folder / "geometry.c100"
    source.write_text(SOURCE + "\ni32 main(){return 0;}\n")
    obj = folder / "geometry.o"

    def invoke(*cmd, data=None):
        commands.append([str(arg).replace(str(folder), "$BUILD").replace(str(HERE), "$BENCH")
                         for arg in cmd])
        return run(*cmd, data=data)

    start = TIMER()
    if label in ("fast", "full"):
        module = bridge(invoke(tools["standalone"], "emit-llvm", source))
        if label == "full":
            module = invoke(tools["opt"], "-passes=default<O2>", "-S", "-o", "-", "-", data=module)
        invoke(tools["llc"], "-O=2", "-filetype=obj", "-relocation-model=pic",
               "-o", obj, "-", data=module)
        invoke(tools["ld"], "-shared", "-z", "defs", "--build-id=none", obj, "-o", lib)
    elif label == "stage0":
        invoke(tools[label], "build", source, "--c-api", "--opt", "2", "-o", folder/"api")
        lib = folder / "api/libc100.so"
        if ABI not in (folder / "api/c100.h").read_text():
            raise ValueError("unexpected stage-zero ABI")
    elif label == "rust":
        invoke(tools[label], "--edition=2021", "--crate-type=cdylib", "-C", "opt-level=3",
               "-C", "panic=abort", HERE/"geometry.rs", "-o", lib)
    else:
        cpp = label == "cpp"
        invoke(tools[label], "-x", "c++" if cpp else "c", "-std=c++20" if cpp else "-std=c17",
               "-O3", "-fno-fast-math", "-ffp-contract=off", "-fPIC", "-shared",
               HERE/"geometry.c", "-o", lib)
    return lib, commands, TIMER() - start


def load(path, symbol):
    fn = getattr(ct.CDLL(str(path)), symbol)
    fn.argtypes = [ct.c_void_p, ct.c_size_t, ct.c_void_p, ct.c_size_t]
    fn.restype = ct.c_int
    return fn


class Call:
    def __init__(self, src, dst):
        self.input = packed([CANARY, *src, CANARY])
        self.output = packed([CANARY, *dst, CANARY])
        self.a = (ct.c_double * (len(src)+2)).from_buffer_copy(self.input)
        # Every initial output word differs from its expected final value.
        initial = packed([CANARY, *(v ^ 1 for v in dst), CANARY])
        self.b = (ct.c_double * (len(dst)+2)).from_buffer_copy(initial)
        self.args = (ct.byref(self.a, 8), len(src), ct.byref(self.b, 8), len(dst))

    def verify(self, status):
        if status or bytes(self.a) != self.input:
            raise ValueError(f"status {status}, input change or input canary violation")
        actual = bytes(self.b)
        if actual != self.output:
            i = next(i for i, (a, b) in enumerate(zip(actual, self.output)) if a != b) // 8
            got = actual[i*8:i*8+8][::-1].hex()
            expected = self.output[i*8:i*8+8][::-1].hex()
            raise ValueError(f"word {i-1}: got 0x{got}, expected 0x{expected}")


def validate(lib, symbol, inputs):
    fn = load(lib, symbol)
    for name, (src, dst, _) in inputs.items():
        call = Call(src, dst)
        try:
            call.verify(fn(*call.args))
        except ValueError as exc:
            raise ValueError(f"{name}: {exc}") from exc
    if symbol == ABI:
        # The public adapter must preserve every output on a shape trap.
        src, dst, _ = inputs["singleton"]
        for n, m in [(len(src)-1, len(dst)), (len(src), len(dst)-1)]:
            call = Call(src, dst)
            before = bytes(call.b)
            status = fn(call.args[0], n, call.args[2], m)
            if status != 3 or bytes(call.b) != before or bytes(call.a) != call.input:
                raise ValueError("stage zero did not roll back the malformed view")
    return fn


def revision():
    try:
        return run("git", "-C", ROOT, "rev-parse", "HEAD").decode().strip()
    except (OSError, RuntimeError):
        return None


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def first_call(path, symbol):
    # A new interpreter ensures the library has not been loaded. Exclude
    # Python process startup, constructing buffers and checking the answer.
    src, dst = json.load(sys.stdin)
    call = Call(src, dst)
    start = TIMER()
    fn = load(path, symbol)
    loaded = TIMER()
    status = fn(*call.args)
    end = TIMER()
    call.verify(status)
    print(json.dumps(dict(load_ns=loaded-start, first_call_ns=end-loaded, total_ns=end-start)))


def edit(compiler, folder):
    uri = (folder / "geometry.c100").as_uri()
    with subprocess.Popen([compiler, "lsp"], cwd=folder,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            client = Client(proc)
            client.request("initialize", processId=None, capabilities={})
            client.notify("initialized")
            client.open(uri, SOURCE)
            change = dict(range=span(SOURCE, "15"), text="18")
            start = TIMER()
            client.notify("textDocument/didChange", textDocument=dict(uri=uri, version=2),
                          contentChanges=[change])
            errors = client.diagnostics(uri, 2)
            ns = TIMER()-start
            if errors:
                raise ValueError(errors)
            client.request("shutdown")
            client.notify("exit")
            if proc.wait(timeout=10):
                raise ValueError("editor failed to shut down")
            return dict(wall_ns=ns, stats=client.stats)
        finally:
            if proc.poll() is None:
                proc.kill()


def steady(fn, src, dst, repetitions):
    call = Call(src, dst)
    status = 0
    args = call.args
    wall = TIMER()
    cpu = time.thread_time_ns()
    for _ in range(repetitions):
        status |= fn(*args)
    cpu = time.thread_time_ns() - cpu
    wall = TIMER() - wall
    call.verify(status)
    return dict(wall_ns=wall, cpu_ns=cpu)


def benchmark(args, folder, tools, inputs, variants, report):
    rng = random.Random(args.seed)
    libraries = {}
    for name in rng.sample(variants, len(variants)):
        lib, commands, _ = build(folder/name, name, tools)
        symbol = ABI if name == "stage0" else "geometry"
        fn = validate(lib, symbol, inputs)
        libraries[name] = lib, symbol, fn
        report["variants"][name] = dict(commands=commands, library_bytes=lib.stat().st_size,
                                        fixtures_passed=len(inputs))
    standalone_checks(folder, inputs, variants, tools)
    report["standalone_runtime"] = dict(edge_cases=len(inputs)-1, malformed_length="T0003")
    if args.check:
        return

    src, dst, _ = inputs["cloud"]
    packet = json.dumps([src, dst]).encode()
    report["trials"] = trials = {}
    report["medians_ns"] = summaries = {}

    def measure(phase, names, cycles, key, action):
        records = trials[phase] = []
        by_name = {name: [] for name in names}
        for cycle in range(-args.warmup, cycles):
            for name in rng.sample(names, len(names)):
                values = action(name, cycle)
                records.append(dict(variant=name, cycle=cycle, **values))
                if cycle >= 0:
                    by_name[name].append(values[key])
        summaries[phase] = {n: median(v) for n, v in by_name.items()}

    def fresh(name, cycle):
        lib, _, ns = build(folder/f"new-{name}-{cycle}", name, tools)
        validate(lib, libraries[name][1], inputs)
        return dict(wall_ns=ns)

    def startup(name, cycle):
        lib, symbol, _ = libraries[name]
        return json.loads(run(sys.executable, "-B", __file__, "--first-call", lib, symbol, data=packet))

    editors = []
    if "c100-lsp" in report["compiler_sha256"]:
        editors.append("standalone")
    else:
        report["unsupported"]["standalone_edit"] = "no c100-lsp beside the launcher"
    if "stage0" in variants:
        editors.append("stage0")
    measure("fresh_build", variants, args.builds, "wall_ns", fresh)
    measure("edit_to_diagnostics", editors, args.startups, "wall_ns", lambda n, _: edit(tools[n], folder))
    measure("load_and_first_call", variants, args.startups, "total_ns", startup)
    measure("steady_batch", variants, args.samples, "wall_ns",
            lambda n, _: steady(libraries[n][2], src, dst, args.repetitions))


def isolated(args, folder, tools, inputs, variants, report):
    # A checked trap in a standalone executable body exits the calling
    # process. Keep the reporter alive even if native validation fails.
    path = folder / "report.json"
    pid = os.fork()
    if pid == 0:
        try:
            benchmark(args, folder, tools, inputs, variants, report)
        except BaseException as exc:
            report["failure"] = repr(exc)
        path.write_text(json.dumps(report, allow_nan=False))
        os._exit(0)
    _, status = os.waitpid(pid, 0)
    if status:
        raise RuntimeError(f"native worker exited {os.waitstatus_to_exitcode(status)}")
    report.update(json.loads(path.read_text()))
    if "failure" in report:
        raise RuntimeError(report["failure"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--standalone", type=Path, required=True, help="standalone bin/c100")
    parser.add_argument("--stage0", type=Path, help="stage-zero build/c100")
    parser.add_argument("--compiler-revision", help="provenance of supplied C100 compilers")
    parser.add_argument("--standalone-only", action="store_true", help="omit C/C++/Rust and stage zero")
    parser.add_argument("--check", action="store_true", help="validate only, no timing report")
    parser.add_argument("--cpu", type=int, help="CPU affinity for parent and child processes")
    parser.add_argument("--points", type=int, default=4096)
    parser.add_argument("--samples", type=int, default=21)
    parser.add_argument("--repetitions", type=int, default=32)
    parser.add_argument("--builds", type=int, default=3)
    parser.add_argument("--startups", type=int, default=7)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--seed", type=int, default=8908)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not __debug__ or sys.byteorder != "little" or platform.machine() != "x86_64":
        parser.error("expected Python assertions and little-endian Linux x86-64")
    if args.standalone_only and args.stage0:
        parser.error("--standalone-only conflicts with --stage0")
    if not 1 <= args.points <= 100000 or min(args.samples, args.repetitions, args.builds,
                                           args.startups, args.warmup) < 1:
        parser.error("expected 1..100000 points and positive trial counts")
    if args.cpu is not None:
        os.sched_setaffinity(0, {args.cpu})
    if not args.check and len(os.sched_getaffinity(0)) != 1:
        parser.error("pin one available CPU with --cpu for measurements")

    tools = dict(standalone=str(args.standalone.resolve()))
    if args.stage0:
        tools["stage0"] = str(args.stage0.resolve())
    candidates = dict(llc="llc", opt="opt", ld="ld")
    if not args.standalone_only:
        candidates.update(c="gcc", cpp="g++", rust="rustc")
    report = dict(schema=1, mode="check" if args.check else "timing",
                  floating_point="strict binary64, separate multiplies and adds",
                  revision=revision(), compiler_revision=args.compiler_revision,
                  sources={p.name: digest(p) for p in [
                      HERE/"geometry.c100", HERE/"geometry.c", HERE/"geometry.rs",
                      HERE/"geometry.py", HERE/"geometry_oracle.py",
                      ROOT/"tools/test_numerical_profile.py", ROOT/"tools/test_lsp.py"]},
                  host=dict(platform=platform.platform(), cpu=next((line.split(":")[1].strip()
                            for line in Path("/proc/cpuinfo").read_text().splitlines()
                            if line.startswith("model name")), "unknown"),
                            affinity=sorted(os.sched_getaffinity(0)), python=platform.python_version(),
                            logical_cpus=os.cpu_count()),
                  settings={k: v for k, v in vars(args).items()
                            if k not in ("standalone", "stage0", "output", "compiler_revision")},
                  versions={}, unsupported={}, variants={}, success=False)
    try:
        for name, default in candidates.items():
            executable = os.getenv(dict(llc="C100_LLC", opt="C100_OPT", ld="C100_LD",
                                        c="CC", cpp="CXX", rust="RUSTC")[name]) or default
            if name == "opt" and executable == "off":
                executable = "opt"
            path = shutil.which(executable)
            if not path:
                if name in ("c", "cpp", "rust"):
                    report["unsupported"][name] = f"{executable} unavailable"
                    continue
                raise FileNotFoundError(executable)
            tools[name] = os.path.abspath(path)
            report["versions"][name] = run(path, "--version").decode().splitlines()[0]
        if not args.stage0:
            report["unsupported"]["stage0"] = "not supplied"
        variants = ["fast", "full"] + [k for k in ("stage0", "c", "cpp", "rust") if k in tools]
        report["executables"] = tools
        files = [args.standalone.resolve().with_name(n) for n in ("c100", "c100-ir", "c100-plan")]
        report["compiler_sha256"] = {p.name: digest(p) for p in files}
        editor = args.standalone.resolve().with_name("c100-lsp")
        if editor.is_file():
            report["compiler_sha256"]["c100-lsp"] = digest(editor)
        if args.stage0:
            report["compiler_sha256"]["stage0"] = digest(args.stage0.resolve())
            report["versions"]["clang"] = run(os.getenv("C100_CLANG", "clang"),
                                                "--version").decode().splitlines()[0]
        report["standalone_pipelines"] = {}
        for profile, opt in [("fast", "off"), ("full", tools["opt"])]:
            info = json.loads(run(tools["standalone"], "toolchain",
                                  env=dict(os.environ, C100_OPT=opt)))
            expected = "codegen" if profile == "fast" else "default<O2>"
            if info["pipeline"] != expected:
                raise ValueError(f"{profile}: expected {expected}, got {info}")
            report["standalone_pipelines"][profile] = info
        inputs = cases(args.points)
        report["fixtures"] = {name: result for name, (_, _, result) in inputs.items()}
        with tempfile.TemporaryDirectory(prefix="geometry-") as d:
            isolated(args, Path(d), tools, inputs, variants, report)
        report["success"] = True
    except Exception as exc:
        report["failure"] = str(exc) or repr(exc)
        raise
    finally:
        result = json.dumps(report, indent=2, allow_nan=False) + "\n"
        if args.output:
            args.output.write_text(result)
        else:
            print(result, end="")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--first-call"]:
        first_call(*sys.argv[2:])
    else:
        main()
