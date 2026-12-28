"""Measure LSP reuse as packed LLVM emitters are added to the real compiler."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from test_lsp import Client, span


def grow(source, sample, count):
    # Sample whole lines, excluding dynamic references and control flow.
    pattern = re.compile(r"    /\* (?:(?!\*/).)* \*/ irText\(\d+\);(?: ir(?:Text|Chars)\(\d+\);)*")
    lines = [line for line in sample.splitlines() if pattern.fullmatch(line)]
    if count and not lines:
        raise ValueError("supply an unbatched seed as --sample")
    if count < 0 or (count and count*min(map(len, lines)) > 4*1024*1024):
        raise ValueError("choose a nonnegative line count within the LSP frame")
    for i in range(0, count, 30):
        chosen = [lines[len(lines)*j//count] for j in range(i, min(i+30, count))]
        source += f"\nvoid more{i}() {{\n" + "\n".join(chosen) + "\n}\n"
    return source


def trial(compiler, source, folder):
    uri = (folder / "work.c100").as_uri()
    # The ordinary compiler supplies reuse counts. A measurement-only
    # linker probe can additionally report the capacity of each snapshot.
    with tempfile.TemporaryFile() as log, subprocess.Popen(
            [compiler, "lsp"], cwd=folder, env=dict(os.environ, PATH=""),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log) as proc:
        try:
            client = Client(proc)
            client.request("initialize", processId=None, rootUri=folder.as_uri(), capabilities={})
            client.notify("initialized")
            client.open(uri, source)
            count = client.stats["semantic_checked"]
            assert count > 100 and not client.stats["semantic_reused"]
            where = span(source, "48 <= c")
            checks = []
            for version, text in enumerate(("49 <= c", "48 <= c"), 2):
                client.notify("textDocument/didChange",
                              textDocument=dict(uri=uri, version=version),
                              contentChanges=[{"range": where, "text": text}])
                errors = client.diagnostics(uri, version)
                assert not errors, errors
                checked = client.stats["semantic_checked"]
                assert client.stats["semantic_reused"] == client.stats["reused"] == count-checked
                checks.append(checked)
            client.request("shutdown")
            client.notify("exit")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
        log.seek(0)
        sizes = [int(line[6:]) for line in log if line.startswith(b"arena ")]
        assert len(sizes) in (0, 3), sizes
    return dict(source_bytes=len(source.encode()), functions=count, checked=checks, arena_bytes=sizes)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--compiler", type=Path, default=ROOT / "build/c100")
    parser.add_argument("--sample", type=Path, required=True, help="source of unbatched literal runs")
    parser.add_argument("--lines", type=int, nargs="+", default=[0, 1200])
    parser.add_argument("sources", type=Path, nargs="+")
    args = parser.parse_args()
    sample = args.sample.read_text()
    with tempfile.TemporaryDirectory() as name:
        for path in args.sources:
            for count in args.lines:
                source = grow(path.read_text(), sample, count)
                if (len(source.encode()) > 4*1024*1024 or
                        len(json.dumps(source, ensure_ascii=False).encode()) > 5*1024*1024-1000):
                    parser.error("choose a nonnegative line count that fits the LSP frame")
                result = trial(args.compiler.resolve(), source, Path(name))
                print(json.dumps(dict(path=str(path), added_lines=count, **result)))


if __name__ == "__main__":
    main()
