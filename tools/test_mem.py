"""Strict proofs, freestanding linkage and differential byte-slice tests."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
LIB = ROOT / "std/mem.c100"
EXAMPLE = ROOT / "examples/memory.c100"
PUBLIC = {"std.mem.find_byte", "std.mem.equal", "std.mem.compare", "std.mem.fill"}

# Empty views, equal contents at different offsets, proper prefixes,
# overlapping ranges and values on either side of the signed-byte boundary.
DATA = bytes([0, 255, 0, 128, 127, 255, 0, 0, 129])
WINDOWS = [(0, 0), (9, 9), (0, 9), (0, 1), (2, 3), (1, 3),
           (5, 7), (0, 2), (3, 4), (4, 5), (0, 4), (6, 9)]
NEEDLES = (0, 1, 127, 128, 129, 255)
FILLS = (0, 129, 255)


def oracle():
    """Use Python's unsigned bytes semantics to generate independent expectations."""
    rows = ["module checks;", "import std.mem;"]
    for n, (first, end) in enumerate(WINDOWS):
        left = DATA[first:end]
        rows += [f"#noalloc #terminates i32 window{n}() {{",
                 f"u8[{len(DATA)}] data = {list(DATA)};",
                 f"auto a = view(data, {first}, {end});"]
        for byte in NEEDLES:
            index = left.find(bytes([byte]))
            expected = len(left) if index == -1 else index
            rows.append(f"if (mem.find_byte(a, {byte}) != {expected}) {{return 1;}}")
        for lo, hi in WINDOWS:
            right = DATA[lo:hi]
            order = (left > right) - (left < right)
            equal = "true" if left == right else "false"
            b = f"view(data, {lo}, {hi})"
            rows.append(f"if (mem.compare(a, {b}) != {order}) {{return 2;}}")
            rows.append(f"if (mem.equal(a, {b}) != {equal}) {{return 3;}}")
        # Check the full buffer after every fill, including both sides of
        # interior subviews and zero-length ranges at either endpoint.
        expected = bytearray(DATA)
        for value in FILLS:
            expected[first:end] = bytes([value]) * (end-first)
            rows.append(f"mem.fill(view_mut(data, {first}, {end}), {value});")
            for i, byte in enumerate(expected):
                rows.append(f"if (data[{i}] != {byte}) {{return 4;}}")
        rows.append("return 0;}")
    rows.append("#noalloc #terminates i32 main() {")
    for n in range(len(WINDOWS)):
        rows.append(f"if (window{n}() != 0) {{return {n+1};}}")
    rows.append("return 0;}")
    return "\n".join(rows)


def run(*args):
    p = subprocess.run(args, text=True, capture_output=True, timeout=30)
    assert p.returncode == 0, (args, p.returncode, p.stderr, p.stdout[:400])
    return p.stdout


def verify(src, count):
    proof = json.loads(run(CC, "prove", src, "--strict", "--json"))
    assert proof["ok"] and proof["strict"] and proof["proved"] > 0
    assert proof["unknown"] == proof["refuted"] == 0
    assert proof["termination"] == {"functions": count, "proved": count}
    return proof


def main():
    proof = verify(LIB, len(PUBLIC))
    assert proof["dependencies"] == ["std.mem"]
    api = json.loads(run(CC, "index", LIB))["api"]
    assert {entry["id"] for entry in api} == PUBLIC
    for entry in api:
        assert entry["public"] and entry["verification"] == "verified"
        assert entry["allocation"] == "none" and entry["capabilities"] == ["core"]
        if entry["id"] == "std.mem.fill":
            assert entry["effects"] == ["external"] and entry["modes"] == ["exclusive", "value"]
        else:
            assert entry["effects"] == []
    refs = json.loads(run(CC, "index", EXAMPLE))["symbols"]
    assert PUBLIC <= {item.get("id") for item in refs if not item["declaration"]}
    verify(EXAMPLE, len(PUBLIC) + 1)
    with tempfile.TemporaryDirectory() as tmp:
        generated = Path(tmp) / "windows.c100"
        generated.write_text(oracle())
        verify(generated, len(PUBLIC) + len(WINDOWS) + 1)
        exe = Path(tmp) / "compare"
        obj = Path(tmp) / "memory.o"
        for src in (EXAMPLE, generated):
            run(CC, "run", src)
            for opt in ("0", "2"):
                run(CC, "build", src, "--opt", opt, "-o", exe)
                run(exe)
                # Catch accidental libc dependencies, including a memset
                # synthesized by a loop optimization at -O2.
                run(CC, "build", src, "--opt", opt, "--freestanding", "-o", obj)
                assert not run("nm", "-u", obj).strip()
        for code, body in [
            ("E0400", "mem.fill(view(data,0,1),0); return 0;"),
            ("E0500", "auto shared=view(data,0,data.len); mem.fill(view_mut(data,0,1),0);"
                      "return cast<i32>(shared[0]);"),
        ]:
            generated.write_text("module reject; import std.mem; i32 main(){"
                                 "u8[3] data=[0,1,2];" + body + "}")
            rejected = subprocess.run([CC, "check", generated, "--json"],
                                      capture_output=True, timeout=10)
            assert rejected.returncode == 1, rejected
            assert code in [d["code"] for d in json.loads(rejected.stdout)["diagnostics"]]
    print(f"std.mem passed strict proof, freestanding linkage, {len(WINDOWS)*len(NEEDLES)} "
          f"searches, {len(WINDOWS)**2} slice pairs and {len(WINDOWS)*len(FILLS)} fills "
          "in the interpreter and at -O0 and -O2")


if __name__ == "__main__":
    main()
