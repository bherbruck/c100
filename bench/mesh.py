#!/usr/bin/env python3
"""Validate serial indexed mesh results using the public installed C100 CLI."""
import argparse
from decimal import Decimal, localcontext
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
TOLERANCE = Decimal("1e-13")


def grid(width, height, flat=False):
    vertices = [(float(x), float(y), 0.0 if flat else ((x * x + 3 * y + x * y) % 7) / 8)
                for y in range(height + 1) for x in range(width + 1)]
    faces = []
    for y in range(height):
        for x in range(width):
            a = y * (width + 1) + x
            b = a + width + 1
            faces.extend([(a, a + 1, b), (b, a + 1, b + 1)])
    return vertices, faces


def examples():
    # Five valid meshes, 110 faces, 475 binary64 results. Vertex numbers
    # and oriented triangles are shared by every build. The final point
    # in the first case affects the bounds but belongs to no triangle.
    yield "winding", [(-0., 0., 0.), (1., 0., 0.), (0., 1., 0.), (0., 0., 3.)], [
        (0, 1, 2), (0, 2, 1)], 0
    yield "degenerate", [(0., 0., 0.), (1., 2., 3.), (2., 4., 6.), (0., 1., 0.)], [
        (0, 1, 2), (1, 1, 3), (0, 1, 3), (3, 2, 1)], 0
    # Squaring the unscaled cross product overflows for the largest
    # triangle. The smallest triangle has subnormal squared length.
    hi, lo, k = 1e80, 1e-80, float(2**24)
    yield "scales", [(0., 0., 0.), (hi, hi, 0.), (0., hi, hi), (lo, 0., lo),
                     (0., lo, lo), (k, k + 1, 0.), (k - 1, k, 0.)], [
        (0, 1, 2), (0, 3, 4), (0, 5, 6), (0, 6, 5),
        (0, 1, 4), (0, 2, 3), (0, 4, 1), (0, 3, 2)], 0
    yield "grid32", *grid(4, 4), 0
    yield "grid64", *grid(8, 4), 0
    vertices, faces = grid(1, 1)
    yield "invalid_late", vertices, [faces[0], (0, 1, len(vertices))], 4
    yield "invalid_first", vertices, [(0xffffffff, 1, 2)], 4
    yield "nonfinite", vertices + [(math.inf, 0., 0.)], faces, 6
    yield "empty_vertices", [], [], 5
    # Preserve full data above the local array limit. Never substitute
    # a smaller grid or present a capacity rejection as a computed result.
    yield "grid8192", *grid(64, 64, flat=True), 3


def strict_face(a, b, c):
    """Binary64 witness for every output bit, including degeneracies and zero signs."""
    ux, uy, uz = (y - x for x, y in zip(a, b))
    vx, vy, vz = (y - x for x, y in zip(a, c))
    x, y, z = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    s = max(abs(x), abs(y), abs(z))
    if s == 0.0:
        return (0.0,) * 4
    x, y, z = x / s, y / s, z / s
    squared = (x * x + y * y) + z * z
    r = 1.0
    for _ in range(7):
        r = 0.5 * (r + squared / r)
    return x / r, y / r, z / r, (0.5 * s) * r


def reference_face(a, b, c):
    """Independent unscaled Decimal cross product and square root."""
    u = [b[i] - a[i] for i in range(3)]
    v = [c[i] - a[i] for i in range(3)]
    cross = [u[i-2] * v[i-1] - u[i-1] * v[i-2] for i in range(3)]
    length = sum(t * t for t in cross).sqrt()
    if length.is_zero():
        return (Decimal(0),) * 4
    return *(t / length for t in cross), length / 2


def oracle(name, vertices, triangles):
    """Round the high-precision answer only for the consumer tolerance test."""
    high = [tuple(map(Decimal.from_float, p)) for p in vertices]
    strict, real = [], []
    area, exact = 0.0, Decimal(0)
    for a, b, c in triangles:
        computed = strict_face(vertices[a], vertices[b], vertices[c])
        ideal = reference_face(high[a], high[b], high[c])
        strict.extend(computed)
        real.extend(ideal)
        area = area + computed[3]
        exact += ideal[3]
    strict.append(area)
    real.append(exact)
    for reduce in (min, max):
        strict.extend(map(reduce, zip(*vertices)))
        real.extend(map(reduce, zip(*high)))

    worst = {}
    for i, (got, ideal) in enumerate(zip(strict, real, strict=True)):
        face = i // 4 if i < 4 * len(triangles) else None
        field = (("nx", "ny", "nz", "area")[i % 4] if face is not None else
                 ("total", "min_x", "min_y", "min_z", "max_x", "max_y", "max_z")[i - 4 * len(triangles)])
        expected = Decimal.from_float(float(ideal))
        if not math.isfinite(got) or not expected.is_finite():
            raise ValueError((name, face, field, got, expected))
        error = abs(Decimal.from_float(got) - expected)
        if error > TOLERANCE * abs(expected):
            raise ValueError((name, face, field, got, expected, error))
        relative = error / abs(expected) if expected else Decimal(0)
        for metric, value in (("absolute", error), ("relative", relative)):
            keys = [metric, "face_" + metric] if face is not None else [metric]
            for key in keys:
                if key not in worst or value > worst[key]["error"]:
                    worst[key] = dict(error=value, face=face, field=field,
                                      value=got, reference=float(expected))
    for item in worst.values():
        item["error"] = float(item["error"])
    return strict, dict(words=len(strict), total=area, bounds=strict[-6:], worst=worst)


def packet(name, vertices, triangles, rc):
    raw = struct.pack("<II", len(vertices), len(triangles))
    raw += b"".join(struct.pack("<3d", *v) for v in vertices)
    raw += b"".join(struct.pack("<3I", *tri) for tri in triangles)
    entry = dict(vertices=len(vertices), faces=len(triangles), expected_exit=rc)
    if rc in (0, 3):
        with localcontext() as context:
            context.prec = 80
            strict, entry["oracle"] = oracle(name, vertices, triangles)
        raw += struct.pack(f"<{len(strict)}d", *strict)
    entry["sha256"] = sha256(raw).hexdigest()
    return raw, entry


def generate(folder, report):
    cases = {}
    for name, vertices, triangles, rc in examples():
        raw, entry = packet(name, vertices, triangles, rc)
        path = folder / (name + ".mesh")
        path.write_bytes(raw)
        cases[name] = path, rc
        report["fixtures"][name] = entry

    # Show that successful exit really depends on the output words,
    # including the very last face and the last bound. Flip one bit.
    base = cases["grid64"][0].read_bytes()
    for name, offset, status in [("wrong_normal", -11 * 8, 7),
                                 ("wrong_area", -8 * 8, 7),
                                 ("wrong_total", -7 * 8, 8),
                                 ("wrong_bound", -8, 8)]:
        broken = bytearray(base)
        broken[offset] ^= 1
        path = folder / (name + ".mesh")
        path.write_bytes(broken)
        cases[name] = path, status
    for name, data, status in [("short_payload", base[:89], 1),
                               ("short_trailer", base[:-1], 8),
                               ("trailing_byte", base + b"\0", 1)]:
        path = folder / (name + ".mesh")
        path.write_bytes(data)
        cases[name] = path, status
    return cases


def run(args, expected=0, env=None):
    p = subprocess.run(args, capture_output=True, timeout=90, env=env)
    if p.returncode != expected:
        detail = (p.stderr + p.stdout).decode(errors="replace")[:2000]
        raise RuntimeError(f"{args} exited {p.returncode}, expected {expected}. {detail}")
    return p.stdout


def validate(name, exe, cases, report, *, large=False):
    row = report["builds"][name]
    row.update(exits={}, valid_faces=0, checked_scalars=0)
    for key, (path, expected) in cases.items():
        if expected == 3 and large:
            expected = 0
        run([exe, "--input-file", path], expected)
        row["exits"][key] = expected
        if expected == 0:
            case = report["fixtures"][key]
            row["valid_faces"] += case["faces"]
            row["checked_scalars"] += case["oracle"]["words"]
    target = (8302, 33250) if large else (110, 475)
    if (row["valid_faces"], row["checked_scalars"]) != target:
        raise ValueError("unexpected fixture coverage")


def standalone(cli, work, cases, report):
    report["installation"] = {name: sha256((cli.parent / name).read_bytes()).hexdigest()
                              for name in ("c100", "c100-plan", "c100-ir")}
    for name, level in [("standalone_O0", "0"), ("codegen_O2", "2"), ("full_O2", "2")]:
        env = os.environ.copy()
        row = report["builds"][name] = dict(flags=["--linux-loopback", "--opt", level])
        if name == "codegen_O2":
            env["C100_OPT"] = "off"
        if level == "2":
            row["toolchain"] = json.loads(run([cli, "toolchain"], env=env))
            if name == "full_O2" and row["toolchain"]["pipeline"] != "default<O2>":
                raise ValueError("full O2 requires matched LLVM opt and llc. Check C100_OPT")
        exe = work / name
        run([cli, "build", HERE / "mesh_run.c100", *row["flags"], "-o", exe], env=env)
        validate(name, exe, cases, report)


def controls(work, cases, report):
    common = ["-O3", "-fno-fast-math", "-ffp-contract=off", "-Wall", "-Wextra"]
    compilers = [
        ("C17", os.getenv("CC", "cc"), ["-std=c17", *common], "mesh.c"),
        ("C++20", os.getenv("CXX", "c++"), ["-x", "c++", "-std=c++20", *common], "mesh.c"),
        ("Rust", os.getenv("RUSTC", "rustc"), ["--edition=2021", "-C", "opt-level=3"], "mesh.rs"),
    ]
    for name, cc, flags, source in compilers:
        if not shutil.which(cc):
            report["unsupported"][name] = f"{cc} unavailable"
            continue
        exe = work / name
        row = report["builds"][name] = dict(flags=flags)
        row["compiler"] = run([cc, "--version"]).decode().splitlines()[0]
        run([cc, *flags, HERE / source, "-o", exe])
        validate(name, exe, cases, report, large=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--standalone", type=Path, required=True)
    parser.add_argument("--fixtures", type=Path, help="also save input packets to a new directory")
    parser.add_argument("--standalone-only", action="store_true",
                        help="require only Python and the installed C100 toolchain")
    parser.add_argument("--compiler-revision", help="source revision corresponding to the installation")
    parser.add_argument("--output", type=Path, help="save the JSON report instead of printing it")
    args = parser.parse_args()
    sources = ["mesh.py", "mesh.c100", "mesh_run.c100"]
    if not args.standalone_only:
        sources.extend(["mesh.c", "mesh.rs"])
    report = dict(schema=1, compiler_revision=args.compiler_revision, mode="serial correctness", system=platform.system(),
                  arch=platform.machine(), python=platform.python_version(),
                  decimal_precision=80, relative_tolerance=str(TOLERANCE),
                  source_sha256={s: sha256((HERE / s).read_bytes()).hexdigest() for s in sources},
                  fixtures={}, builds={}, unsupported={
                      "grid8192": "The contiguous C100 driver uses 256-cell arrays. "
                                  "Its capacity is 85 vertices and 64 triangles."})
    try:
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            cases = generate(work, report)
            if args.fixtures:
                args.fixtures.mkdir(parents=True)
                for path, _ in cases.values():
                    shutil.copyfile(path, args.fixtures / path.name)
            standalone(args.standalone.resolve(), work, cases, report)
            if not args.standalone_only:
                controls(work, cases, report)
    except Exception as exc:
        report["failure"] = str(exc)
        raise
    finally:
        text = json.dumps(report, indent=2, allow_nan=False) + "\n"
        if args.output:
            args.output.write_text(text)
        else:
            print(text, end="")


if __name__ == "__main__":
    main()
