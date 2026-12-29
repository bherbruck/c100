"""Measure the same change to digit with different token and byte offsets."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile


ORIGINAL = "i32 digit(i32 c) {\n    if (48 <= c"
CONTROL = ORIGINAL.replace("48", "49")
EDITS = {
    "literal": CONTROL,
    "longer": CONTROL.replace("49 ", "49   "),
    "parentheses": CONTROL.replace("49 <= c", "(49)<=c"),
    "signature": CONTROL.replace("digit(i32 c) {", "digit( i32 c){"),
}


def invoke(driver, *args):
    return subprocess.check_output([driver, *args], timeout=240)


def validate(row, engine, count):
    assert row["engine"] == engine and row["samples"] == count and row["warmup"] == 2
    times = row["times_us"]
    assert len(times) == count and min(times) >= 0
    assert sorted(times)[(count-1)//2] == row["p50_us"]
    assert sorted(times)[(95*count-1)//100] == row["p95_us"]
    totals = row["totals"]
    n, left = divmod(totals["semantic_checked"] + totals["semantic_reused"], count)
    assert n > 1000 and left == 0 and totals["semantic_checked"] >= count
    if engine == "standalone-vm":
        assert row["results"] == [1, 0]
        assert len(row["reused"]) == count and all(0 <= r < n for r in row["reused"])
        assert sum(row["reused"]) == totals["semantic_reused"] == totals["ir_reused"]
        assert sum(row["phase_totals_us"].values()) == sum(times)
        assert sum(row["body_totals_us"].values()) == row["phase_totals_us"]["bodies"]
    else:
        phases = row["phases_ns"].values()
        assert [sum(parts)//1000 for parts in zip(*phases, strict=True)] == times
    return n


def measure(zero, installed, source, samples):
    original = source.read_bytes()
    assert original.count(ORIGINAL.encode()) == 1
    # Stage zero compares each edit to a fresh call but omits values from JSON.
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "compiler.c100"
        for edit in [ORIGINAL, *EDITS.values()]:
            path.write_bytes(original.replace(ORIGINAL.encode(), edit.encode()))
            assert invoke(zero, "eval", path, "digit", "48").strip() == (
                b"1" if edit == ORIGINAL else b"0")

    binaries = {"stage0": zero, "installed": installed,
                "compiler": installed.with_name("c100-ir")}
    hashes = {key: hashlib.sha256(path.read_bytes()).hexdigest()
              for key, path in binaries.items()}
    engines = {"interpreter": zero, "standalone-vm": installed}
    order = [(name, engine) for name in EDITS for engine in engines]
    runs = []
    functions = None
    for name, engine in order + order[::-1]:
        raw = invoke(engines[engine], "bench", source, "--replace", ORIGINAL, EDITS[name],
                     "--samples", str(samples), "--warmup", "2", "--call", "digit", "48")
        row = json.loads(raw)
        n = validate(row, engine, samples)
        assert functions in (None, n)
        functions = n
        runs.append(dict(edit=name, **row))
    assert source.read_bytes() == original
    return dict(source_sha256=hashlib.sha256(original).hexdigest(), bytes=len(original),
                binaries_sha256=hashes, functions=functions, original=ORIGINAL,
                edits=EDITS, runs=runs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zero", type=Path, help="stage-zero c100")
    parser.add_argument("installed", type=Path, help="standalone bin/c100")
    parser.add_argument("--source", type=Path, default=Path("compiler/seed.c100"))
    parser.add_argument("--samples", type=int, default=10, help="edits per pass (two passes)")
    args = parser.parse_args()
    if not __debug__ or args.samples % 2 or not 2 <= args.samples <= 256:
        parser.error("enable assertions and choose an even sample count from 2 to 256")
    print(json.dumps(measure(args.zero.resolve(), args.installed.resolve(), args.source,
                             args.samples), indent=2))
