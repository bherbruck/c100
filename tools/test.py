"""Acceptance runner. Uses only the Python standard library."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"


def require(ok, why):
    if not ok:
        raise ValueError(why)


def invoke(*args):
    return subprocess.run(args, capture_output=True, text=True, timeout=15)


def exercise(cc, src, expected):
    rejected = isinstance(expected, str) and expected.startswith("E")
    check = invoke(cc, "check", src, "--json")
    require(check.returncode == int(rejected), (check.returncode, check.stderr))
    obj = json.loads(check.stdout)
    require(obj["schema"] == 1 and obj["ok"] is (not rejected), obj)
    require(isinstance(obj["revision"], str) and obj["revision"], obj)
    errors = []
    for d in obj["diagnostics"]:
        require(0 <= d["start"] <= d["end"] <= src.stat().st_size, d)
        require(d["message"] and Path(d["file"]).name == src.name, d)
        if d["severity"] == "error":
            errors.append(d["code"])
    if rejected:
        require(expected in errors, (expected, errors))
    else:
        require(not errors, errors)
    with tempfile.TemporaryDirectory(prefix="c100 test ") as tmp:
        for opt in ("0", "2"):
            out = Path(tmp) / ("program " + opt)
            b = invoke(cc, "build", src, "-o", out, "--opt", opt)
            require(b.returncode == int(rejected), (opt, b.returncode, b.stderr))
            if rejected:
                require(not out.exists(), "rejected source produced a binary")
                continue
            p = invoke(out)
            traps = re.findall(r"\bT[0-9]{4}\b", p.stderr)
            actual = (p.returncode, traps)
            want = (expected, []) if type(expected) is int else (101, [expected])
            require(actual == want, (opt, want, actual, p.stderr))


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--lint", action="store_true")
    mode.add_argument("--compiler", type=Path)
    args = parser.parse_args()
    cases = json.loads((TESTS / "manifest.json").read_text())
    files = {f.relative_to(TESTS).as_posix() for f in (TESTS / "cases").glob("*.c100")}
    require(len(cases) == len(files) > 0 and files == {c["file"] for c in cases},
            "manifest and cases must correspond one-to-one")
    if args.compiler:
        cc = args.compiler.resolve(strict=True)
    failures = 0
    for c in cases:
        src, want = TESTS / c["file"], c["expect"]
        require(src.read_text(encoding="utf8").strip(), src)
        require((type(want) is int and 0 <= want <= 255) or
                (isinstance(want, str) and re.fullmatch("[ET][0-9]{4}", want)), c)
        if args.compiler:
            try:
                exercise(cc, src, want)
            except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired) as e:
                print("FAIL", src.name, str(e)[:500])
                failures += 1
    print("Linted" if args.lint else "Ran", len(cases), "cases,", failures, "failures")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
