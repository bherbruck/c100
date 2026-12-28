"""Check isolated module literals embedded in the independent validation suite.

These are static test inputs, including incomplete source fragments. Only run
the compilers' checking commands. No test module is imported or executed.
"""
import argparse
import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def sources():
    seen = set()
    for path in sorted((ROOT / "tools").glob("test*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, (bytes, str)):
                continue
            text = node.value
            if isinstance(text, bytes):
                try:
                    text = text.decode()
                except UnicodeDecodeError:
                    continue
            if (not re.match(r'^\s*module\s+\w+\s*;', text)
                    or ('}' not in text and '#extern' not in text)
                    or 'import ' in text or '\0' in text or text in seen):
                continue
            seen.add(text)
            yield f"{path.name}:{node.lineno}", text.encode()


def check(argv, data=None):
    p = subprocess.run(argv, input=data if data is not None else b"", capture_output=True,
                       env={"PATH": "", "LC_ALL": "C"}, timeout=15)
    assert p.returncode in (0, 1), (argv, p.returncode, p.stderr[:160])
    if data is None:
        j = json.loads(p.stdout)
        assert j["ok"] == (p.returncode == 0)
        assert not p.stderr and j["schema"] == 1 and "revision" in j, argv
        if j["ok"]:
            assert not j["diagnostics"]
            return j["revision"], None
        first = j["diagnostics"][0]
        assert first["file"] == str(argv[2]) and first["severity"] == "error", first
        return j["revision"], (first["code"], first["start"], first["end"])
    assert not p.stdout
    if not p.returncode:
        assert not p.stderr
        return None
    m = re.fullmatch(rb'(E[0-9]{4}) at \[([0-9]+),([0-9]+)\)\n', p.stderr)
    assert m, p.stderr[:120]
    return m[1].decode(), int(m[2]), int(m[3])


def compare(zero, stream, source, cli=None):
    counts = Counter()
    gaps = []
    corpus = hashlib.sha256()
    for origin, data in sources():
        digest = hashlib.sha256(data).digest()
        corpus.update(digest)
        source.write_bytes(data)
        revision, expected = check([zero, "check", source, "--json"])
        got = check([stream, "--check"], data)
        if cli:
            actual_revision, diagnostic = check([cli, "check", source, "--json"])
            assert (actual_revision, diagnostic) == (revision, got), (
                origin, revision, actual_revision, diagnostic, got)
        if got == expected:
            counts["rejected" if got else "accepted"] += 1
            continue
        if not got:
            kind = "unexpected acceptance"
        elif not expected:
            kind = "standalone rejection"
        elif got[0] != expected[0]:
            kind = "different first code"
        else:
            kind = "different first span"
        counts[kind] += 1
        gaps.append(dict(origin=origin, sha256=digest.hex(), kind=kind, reference=expected, standalone=got))
        print(origin, "stage zero", expected, "standalone", got)
    print(sum(counts.values()), "unique module literals", json.dumps(counts, sort_keys=True))
    return dict(schema=1, installedCLI=bool(cli), corpusSHA256=corpus.hexdigest(),
                inputs=sum(counts.values()), counts=counts, gaps=gaps)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zero", required=True, type=Path)
    parser.add_argument("--stream", required=True, type=Path)
    parser.add_argument("--cli", type=Path, help="compare installed check --json to both engines")
    parser.add_argument("--report", type=Path, help="write the current corpus and all differences")
    parser.add_argument("--baseline", type=Path, help="fail on new or changed differences")
    parser.add_argument("--require-parity", action="store_true", help="fail on any difference")
    args = parser.parse_args()
    previous = json.loads(args.baseline.read_bytes()) if args.baseline else None
    with tempfile.TemporaryDirectory() as directory:
        report = compare(args.zero.resolve(strict=True), args.stream.resolve(strict=True),
                         Path(directory) / "input.c100", args.cli and args.cli.resolve(strict=True))
    if args.report:
        args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    counts = report["counts"]
    if counts["unexpected acceptance"] or counts["accepted"] < 440 or counts["rejected"] < 60:
        raise SystemExit("Unexpected acceptance or insufficient corpus coverage")
    if args.require_parity and report["gaps"]:
        raise SystemExit("Standalone check parity incomplete")
    if previous is not None:
        if previous["schema"] != 1 or (previous["installedCLI"] and not args.cli):
            raise SystemExit("Parity baseline requires matching comparison modes")
        # Identify cases by exact input bytes, independent of line numbers.
        # A resolved gap is welcome. Replacing it with a new one is not.
        def identity(row):
            return (row["sha256"], row["kind"], tuple(row["reference"] or ()),
                    tuple(row["standalone"] or ()))
        old = {identity(row) for row in previous["gaps"]}
        for row in report["gaps"]:
            if identity(row) not in old:
                raise SystemExit("New check parity difference in " + row["origin"])
