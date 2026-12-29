#!/usr/bin/env python3
"""Validate and measure the public four-view mesh kernel on Linux x86-64."""
import argparse
import ctypes as ct
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
from random import Random
import shutil
import struct
import tempfile
import time

import mesh

HERE = Path(__file__).resolve().parent
EXPORT = "c100abi2_mesh_5_solve_iSdSIMdMd"
POISON = struct.pack("<Q", 0x7ff8000000000001)
TIMED = {"grid64": 128, "grid512": 32, "grid8192": 4, "relief8192": 4,
         "invalid_first8192": 4, "invalid_last8192": 4}


def fixtures():
    for name, vertices, faces, code in mesh.examples():
        # Status 3 is the file adapter's capacity limit, not a solver result.
        yield name, vertices, faces, 0 if code == 3 else code
    yield "grid512", *mesh.grid(16, 16), 0
    vertices, faces = mesh.grid(64, 64)
    yield "relief8192", vertices, faces, 0
    # Identical view sizes. The first and last bad indices stop before
    # geometry but still exercise checked staging and result publication.
    bad = len(vertices)
    yield "invalid_first8192", vertices, [(bad, *faces[0][1:]), *faces[1:]], 4
    yield "invalid_last8192", vertices, [*faces[:-1], (*faces[-1][:2], bad)], 4


class Buffers:
    """Separate the expected trailer from the memory accessible via the views."""

    def __init__(self, data, result):
        vertices, count = struct.unpack_from("<II", data)
        start = 8 + 24 * vertices
        end = start + 12 * count
        if len(data) != end + (0 if result else 32 * count + 56):
            raise ValueError("unexpected packet size")
        # Aligned allocations, including nonnull addresses for empty inputs.
        self.xyz = (ct.c_double * (3 * vertices + 1))()
        self.indices = (ct.c_uint32 * (3 * count + 1))()
        self.faces = (ct.c_double * (4 * count + 2))()
        self.summary = (ct.c_double * 9)()
        self.result = ct.c_int32(-1)
        self.vertices = data[8:start] + bytes(8)
        self.triangles = data[start:end] + bytes(4)
        ct.memmove(self.xyz, self.vertices, len(self.vertices))
        ct.memmove(self.indices, self.triangles, len(self.triangles))
        self.blank = POISON * (4 * count + 2)
        self.expected = self.blank if result else POISON + data[end:-56] + POISON
        self.bounds = POISON * 9 if result else POISON + data[-56:] + POISON
        self.code = result
        self.args = (self.xyz, 3 * vertices, self.indices, 3 * count,
                     ct.byref(self.faces, 8), 4 * count, ct.byref(self.summary, 8), 7,
                     ct.byref(self.result))
        self.reset()

    def reset(self):
        ct.memmove(self.faces, self.blank, len(self.blank))
        ct.memmove(self.summary, POISON * 9, 72)
        self.result.value = -1

    def call(self, fn):
        status = fn(*self.args)
        if status != 0 or self.result.value != self.code:
            raise ValueError(f"ABI {status}, result {self.result.value}, expected {self.code}")

    def verify(self):
        for name, value, expected in [("positions", self.xyz, self.vertices),
                                      ("indices", self.indices, self.triangles),
                                      ("face outputs", self.faces, self.expected),
                                      ("summary", self.summary, self.bounds)]:
            if bytes(value) != expected:
                raise ValueError(f"modified input, guard or incorrect {name}")


def solve(fn, packet):
    packet.call(fn)
    packet.verify()


def elapsed(operation, repeats=1):
    start = time.perf_counter_ns()
    cpu = time.thread_time_ns()
    for _ in range(repeats):
        operation()
    active = time.thread_time_ns() - cpu
    return [time.perf_counter_ns() - start, active]


def configurations(args, report):
    for tag, pipeline in [("fast", "codegen"), ("full", "default<O2>")]:
        env = os.environ.copy()
        if tag == "fast":
            env["C100_OPT"] = "off"
        info = json.loads(mesh.run([args.standalone, "toolchain"], env=env))
        if info["pipeline"] != pipeline or info["level"] != 2:
            raise ValueError(info)
        report["pipelines"][tag] = info
        yield tag, args.standalone, ["--c-api", "--opt", "2"], env
    if args.standalone_only:
        return
    if args.stage0:
        yield "stage0", args.stage0, ["--c-api", "--opt", "2"], None
    else:
        report["unsupported"]["stage0"] = "No stage zero supplied"
    strict = ["-O3", "-fno-fast-math", "-ffp-contract=off", "-DMESH_VIEWS", "-fPIC", "-shared"]
    for tag, tool, flags in [
            ("C17", os.getenv("CC", "cc"), ["-std=c17", *strict]),
            ("C++20", os.getenv("CXX", "c++"), ["-x", "c++", "-std=c++20", *strict]),
            ("Rust", os.getenv("RUSTC", "rustc"), ["--edition=2021", "--cfg", "mesh_views",
                                                    "--crate-type=cdylib", "-C", "opt-level=3",
                                                    "-C", "panic=abort"])]:
        if shutil.which(tool):
            yield tag, tool, flags, None
        else:
            report["unsupported"][tag] = f"{tool} unavailable"


def compile_library(path, config):
    tag, tool, flags, env = config
    lib = path/"libc100.so"
    if tag in ("fast", "full", "stage0"):
        mesh.run([tool, "build", HERE/"mesh.c100", *flags, "-o", path], env=env)
        if f"extern int {EXPORT}(" not in (path/"c100.h").read_text():
            raise ValueError("missing public ABI 2 declaration")
    else:
        path.mkdir()
        source = HERE/("mesh.rs" if tag == "Rust" else "mesh.c")
        mesh.run([tool, *flags, source, "-o", lib])
    return lib


def load(lib, tag):
    dll = ct.CDLL(str(lib))
    fn = getattr(dll, EXPORT if tag in ("fast", "full", "stage0") else "mesh_views")
    fn.argtypes = [ct.c_void_p, ct.c_size_t] * 4 + [ct.POINTER(ct.c_int32)]
    fn.restype = ct.c_int
    return fn


def study(args, folder, report):
    cases = {}
    for name, vertices, faces, code in fixtures():
        data, info = mesh.packet(name, vertices, faces, code)
        path = folder/(name + ".mesh")
        path.write_bytes(data)
        cases[name] = (path, Buffers(data, code))
        report["fixtures"][name] = info

    def verify(tag, fn):
        for name, (_, packet) in cases.items():
            packet.reset()
            try:
                solve(fn, packet)
            except ValueError as exc:
                raise ValueError(f"{tag} {name}: {exc}") from exc

    configs = {item[0]: item for item in configurations(args, report)}
    functions = {}
    for tag, config in configs.items():
        lib = compile_library(folder/tag, config)
        functions[tag] = load(lib, tag)
        verify(tag, functions[tag])
        report["variants"][tag] = dict(flags=config[2], bytes=lib.stat().st_size,
                                        tool=mesh.run([config[1], "--version"]).decode().splitlines()[0])
    if args.check:
        return

    # Time a fresh image's first load and call, then verify every fixture.
    rng = Random(8104)
    for i in range(args.builds):
        for tag in rng.sample(list(configs), len(configs)):
            path = folder/f"{i}-{tag}"
            start = time.perf_counter_ns()
            lib = compile_library(path, configs[tag])
            build = time.perf_counter_ns() - start
            packet = cases["relief8192"][1]
            packet.reset()
            start = time.perf_counter_ns()
            fn = load(lib, tag)
            packet.call(fn)
            first = time.perf_counter_ns() - start
            packet.verify()
            verify(tag, fn)
            report["builds"].append([i, tag, build, first])

    for name in TIMED:
        path, packet = cases[name]
        data = path.read_bytes()
        report["prepare"][name] = [elapsed(lambda: Buffers(data, packet.code)) for _ in range(args.rounds)]
        for fn in functions.values():
            for _ in range(3):
                solve(fn, packet)
    order = [(name, tag) for name in TIMED for tag in functions]
    for i in range(args.rounds):
        for name, tag in rng.sample(order, len(order)):
            path, packet = cases[name]
            fn = functions[tag]
            packet.reset()
            steady = elapsed(lambda: packet.call(fn), TIMED[name])
            packet.verify()
            end_to_end = elapsed(lambda: solve(fn, Buffers(path.read_bytes(), packet.code)))
            report["trials"].append([i, name, tag, *steady, *end_to_end])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--standalone", type=Path, required=True)
    parser.add_argument("--stage0", type=Path)
    parser.add_argument("--standalone-only", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--rounds", type=int, default=11)
    parser.add_argument("--builds", type=int, default=3)
    parser.add_argument("--compiler-revision")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not args.check and not args.output:
        parser.error("timing runs require --output")
    if args.cpu not in os.sched_getaffinity(0) or min(args.builds, args.rounds) < 1:
        parser.error("select a permitted CPU and positive sample counts")
    if args.standalone_only and args.stage0:
        parser.error("--standalone-only excludes --stage0")
    os.sched_setaffinity(0, {args.cpu})
    args.standalone = args.standalone.resolve(strict=True)
    if args.stage0:
        args.stage0 = args.stage0.resolve(strict=True)
    sources = ["mesh.py", "mesh_views.py", "mesh.c100"]
    if not args.standalone_only:
        sources.extend(["mesh.c", "mesh.rs"])
    report = dict(schema=1, platform=platform.platform(), python=platform.python_version(),
                  cpu=args.cpu, cpu_model=next(line.split(":", 1)[1].strip()
                                               for line in Path("/proc/cpuinfo").read_text().splitlines()
                                               if line.startswith("model name")),
                  compiler_revision=args.compiler_revision,
                  sources={n: sha256((HERE/n).read_bytes()).hexdigest() for n in sources},
                  installation={n: sha256((args.standalone.parent/n).read_bytes()).hexdigest()
                                for n in ("c100", "c100-plan", "c100-ir")},
                  fixtures={}, variants={}, pipelines={}, unsupported={},
                  warmups=3, seed=8104, repetitions=TIMED, prepare={}, builds=[], trials=[],
                  build_columns=["round", "tag", "build_wall_ns", "load_and_first_call_wall_ns"],
                  trial_columns=["round", "case", "tag", "batch_wall_ns", "batch_cpu_ns",
                                 "file_to_checked_output_wall_ns", "file_to_checked_output_cpu_ns"])
    try:
        if args.stage0:
            report["stage0_sha256"] = sha256(args.stage0.read_bytes()).hexdigest()
            clang = os.getenv("C100_CLANG", "clang")
            report["stage0_clang"] = mesh.run([clang, "--version"]).decode().splitlines()[0]
        with tempfile.TemporaryDirectory(prefix="mesh views ") as temp:
            study(args, Path(temp), report)
    except Exception as exc:
        report["failure"] = str(exc)
        raise
    finally:
        if args.output:
            args.output.write_text(json.dumps(report, allow_nan=False, indent=2) + "\n")
    print("Verified", len(report["fixtures"]), "mesh cases with", ", ".join(report["variants"]))
    if report["unsupported"]:
        print("Unsupported", report["unsupported"])


if __name__ == "__main__":
    main()
