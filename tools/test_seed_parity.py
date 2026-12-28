"""Check isolated module literals embedded in the independent validation suite.

These are static test inputs, including incomplete source fragments. Only run
the compilers' checking commands. No test module is imported or executed.
"""
import argparse
import ast
from collections import Counter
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
        if j["ok"]:
            return None
        first = j["diagnostics"][0]
        return first["code"], first["start"], first["end"]
    assert not p.stdout
    if not p.returncode:
        assert not p.stderr
        return None
    m = re.fullmatch(rb'(E[0-9]{4}) at \[([0-9]+),([0-9]+)\)\n', p.stderr)
    assert m, p.stderr[:120]
    return m[1].decode(), int(m[2]), int(m[3])


def compare(zero, stream, source):
    counts = Counter()
    for origin, data in sources():
        source.write_bytes(data)
        expected = check([zero, "check", source, "--json"])
        got = check([stream, "--check"], data)
        if got == expected:
            counts["rejected" if got else "accepted"] += 1
            continue
        if not got:
            counts["unexpected acceptance"] += 1
        elif not expected:
            counts["standalone rejection"] += 1
        elif got[0] != expected[0]:
            counts["different first code"] += 1
        else:
            counts["different first span"] += 1
        print(origin, "stage zero", expected, "standalone", got)
    print(sum(counts.values()), "unique module literals", json.dumps(counts, sort_keys=True))
    assert not counts["unexpected acceptance"], counts
    assert counts["accepted"] >= 440 and counts["rejected"] >= 60, counts
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zero", required=True, type=Path)
    parser.add_argument("--stream", required=True, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        compare(args.zero.resolve(strict=True), args.stream.resolve(strict=True),
                Path(directory) / "input.c100")

