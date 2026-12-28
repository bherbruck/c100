"""Compare both byte orders with Python's integer encoding and verify core linkage."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG", "clang")
LIBRARY = ROOT / "std/io.c100"
EXAMPLE = ROOT / "examples/binary.c100"
FORMATS = {"u16_le": (2, "little"), "u16_be": (2, "big"),
           "u32_le": (4, "little"), "u32_be": (4, "big")}
HOST = r"""
#include "runtime/core.h"
#include <assert.h>

int main(void) {
    static uint64_t scratch[16384];
    int32_t out = -1;
    assert(c100_run(scratch, 16384, NULL, 0, &out) == 0);
    assert(out == 0);
}
"""


def run(*args):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, (args, p.returncode, p.stdout, p.stderr)
    return p.stdout


def check_api():
    report = json.loads(run(CC, "index", LIBRARY))
    api = {a["id"]: a for a in report["api"] if a["public"]}
    assert set(api) == {f"std.io.{op}_{fmt}" for fmt in FORMATS for op in ("read", "write")}
    refs = json.loads(run(CC, "index", EXAMPLE))["symbols"]
    assert set(api) <= {item.get("id") for item in refs if not item["declaration"]}
    for name, entry in api.items():
        read = ".read_" in name
        assert entry["verification"] == "verified" and entry["allocation"] == "none", entry
        assert entry["capabilities"] == ["core"], entry
        assert entry["effects"] == ([] if read else ["external"]), entry
        assert entry["modes"][0] == ("shared" if read else "exclusive"), entry
        assert entry["errors"] == ["std.io.ByteError.InvalidOffset", "std.io.ByteError.Truncated"]
        assert entry["successType"] == (name.split("_")[1] if read else "usize")


def vectors():
    # The read source and the expected write destination are generated independently
    # of both codecs. Compare the entire backing array, even beyond the slice.
    body = ["module vectors;", "import std.io;"]
    calls = []
    for fmt, (width, order) in FORMATS.items():
        body.append(f"""
#terminates
bool test_{fmt}(usize size, usize offset, u{width * 8} value,
                u8[6] image, usize next, io.ByteError expected) {{
    if (size > 6) {{ return false; }}
    match (io.read_{fmt}(view(image, 0, size), offset)) {{
        Ok(word) => {{ if (next == 0 || word != value) {{ return false; }} }}
        Err(e) => {{ if (next != 0 || e != expected) {{ return false; }} }}
    }}
    u8[6] dest = [11, 22, 33, 44, 55, 66];
    match (io.write_{fmt}(view_mut(dest, 0, size), offset, value)) {{
        Ok(end) => {{ if (next == 0 || end != next) {{ return false; }} }}
        Err(e) => {{ if (next != 0 || e != expected) {{ return false; }} }}
    }}
    return dest[0] == image[0] && dest[1] == image[1] && dest[2] == image[2]
        && dest[3] == image[3] && dest[4] == image[4] && dest[5] == image[5];
}}
""")
        maximum = (1 << (8 * width)) - 1
        values = (0, 1, 255, 256, 0x12345678 & maximum, (maximum >> 1) + 1, maximum)
        cases = [(width, 0, 0), (6, 6 - width, maximum), (1 + width, 1, 256)]
        cases.extend((6, 1, n) for n in values)
        # Every possible width of a truncated field, at zero and nonzero offsets.
        cases.extend((n, 0, maximum) for n in range(width))
        cases.extend((n + 1, 1, maximum) for n in range(width))
        cases.extend([(6, 6, maximum), (6, 7, maximum), (6, (1 << 64) - 1, maximum)])
        for size, offset, value in cases:
            image = [11, 22, 33, 44, 55, 66]
            end = 0
            error = "InvalidOffset" if offset > size else "Truncated"
            if offset + width <= size:
                end = offset + width
                image[offset:end] = value.to_bytes(width, order)
            args = f"{size}, {offset}, {value}, {image}, {end}, io.ByteError.{error}"
            calls.append(f"    if (!test_{fmt}({args})) {{ return {len(calls) + 1}; }}")
    return "\n".join(body + ["#terminates i32 main() {", *calls, "    return 0;", "}"])


def prove(unit):
    report = json.loads(run(CC, "prove", unit, "--strict", "--json"))
    assert report["ok"] and report["strict"] and report["proved"] > 0
    assert report["unknown"] == report["refuted"] == 0
    proof = report["termination"]
    assert proof["functions"] == proof["proved"] >= 8, proof


def main():
    check_api()
    prove(LIBRARY)
    with tempfile.TemporaryDirectory(prefix="c100 io ") as folder:
        tmp = Path(folder)
        host, obj, binary = tmp / "host.c", tmp / "core.o", tmp / "runner"
        host.write_text(HOST)
        generated = tmp / "vectors.c100"
        generated.write_text(vectors())
        for source in (EXAMPLE, generated):
            prove(source)
            run(CC, "run", source)
            for level in ("0", "2"):
                run(CC, "build", source, "--opt", level, "-o", binary)
                run(binary)
                run(CC, "build", source, "--freestanding", "--opt", level, "-o", obj)
                assert not run("nm", "-u", obj).strip()
                run(CLANG, "-std=c99", "-Wall", "-Werror", "-I", ROOT, host, obj, "-o", binary)
                run(binary)
    print("std.io byte order, full widths, truncation, invalid offsets and core linkage passed")


if __name__ == "__main__":
    main()
