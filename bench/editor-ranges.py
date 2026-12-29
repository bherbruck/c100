"""Paired range edits inside a compiler comment. Pass old and new editor paths, stream, and source."""
import contextlib
import hashlib
import json
import random
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import test_lsp

def trial(before, after, stream, seed):
    test_lsp.STANDALONE = True
    raw = seed.read_bytes()
    original = "48 <= c"
    pattern = original + " /* v00 */"
    source = raw.decode().replace(original, pattern, 1)
    position = test_lsp.span(source, pattern)
    rng = random.Random(43)
    rows = []
    with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as processes:
        uri = (Path(tmp) / "seed.c100").as_uri()
        clients = {}
        for name, editor in (("before", before), ("after", after)):
            p = processes.enter_context(subprocess.Popen(
                [editor.resolve(), "--stdio", stream.resolve()], cwd=tmp,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, env={"PATH": ""}))
            processes.callback(p.kill)
            client = test_lsp.Client(p)
            clients[name] = client, Path(f"/proc/{p.pid}/schedstat")
            client.request("initialize")
            client.open(uri, source)
        for i in range(1, 24):
            change = dict(range=position, rangeLength=len(pattern), text=pattern.replace("00", f"{i:02}"))
            for name in rng.sample(list(clients), 2):
                client, clock = clients[name]
                cpu = int(clock.read_text().split()[0])
                start = time.perf_counter_ns()
                client.notify("textDocument/didChange", contentChanges=[change],
                              textDocument=dict(uri=uri, version=i+1))
                assert client.diagnostics(uri, i+1) == [] and client.stats["diagnostic_reused"]
                wall = time.perf_counter_ns() - start
                used = int(clock.read_text().split()[0]) - cpu
                if i > 2:
                    rows.append(dict(sample=i-2, version=name, wall_ms=wall/1e6, cpu_ms=used/1e6))
        for client, _ in clients.values():
            client.request("shutdown")
            client.notify("exit")
            assert client.proc.wait(timeout=10) == 0
    for name in clients:
        measured = [r for r in rows if r["version"] == name]
        for key in ("wall_ms", "cpu_ms"):
            values = sorted(r[key] for r in measured)
            print(name, key, "median", statistics.median(values), "p95", values[19], file=sys.stderr)
    return dict(source=hashlib.sha256(raw).hexdigest(), bytes=len(raw), samples=rows)

if __name__ == "__main__":
    print(json.dumps(trial(*map(Path, sys.argv[1:])), indent=2))
