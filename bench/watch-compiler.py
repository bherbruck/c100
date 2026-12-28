"""Time the same lexer edit through two independent installed file watches."""
import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import random
import statistics
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from test_seed_project_watch import put, watch


def run(before, after, source, rounds, incremental=False):
    text = source.read_text()
    assert text.count("48 <= c") == 1
    changed = text.replace("48 <= c", "49 <= c")
    rng = random.Random(32)
    rows = {}
    with tempfile.TemporaryDirectory() as folder, ExitStack() as sessions:
        clients = {}
        for key, tool in (("before", before), ("after", after)):
            path = Path(folder) / (key + ".c100")
            put(path, text)
            start = time.monotonic_ns()
            event, _ = sessions.enter_context(watch(
                tool.resolve(), path, "--call", "digit", "48", file=True, timeout=45))
            first = event(1, semantic_reused=0)
            event(1, value=1)
            cold = time.monotonic_ns() - start
            rows[key] = dict(cold_ms=cold/1e6, checked=first["semantic_checked"], times_ms=[])
            clients[key] = (path, event)
        count = rows["before"]["checked"]
        assert count > 1000 and rows["after"]["checked"] == count
        order = list(clients)
        for i in range(rounds + 1):
            rng.shuffle(order)
            for key in order:
                path, event = clients[key]
                start = time.monotonic_ns()
                put(path, text if i % 2 else changed)
                response = event(i+2)
                event(i+2, value=i % 2)
                elapsed = time.monotonic_ns() - start
                reused = response["semantic_reused"]
                assert reused + response["semantic_checked"] == count
                assert response["reused"] == reused
                if incremental and key == "after":
                    assert 0 < reused < count
                else:
                    assert reused == 0
                assert rows[key].setdefault("edit_reused", reused) == reused
                if i:
                    rows[key]["times_ms"].append(elapsed/1e6)
    for key, tool in (("before", before), ("after", after)):
        rows[key]["median_ms"] = statistics.median(rows[key]["times_ms"])
        rows[key]["engine_sha256"] = hashlib.sha256(tool.with_name("c100-ir").read_bytes()).hexdigest()
    return dict(source_sha256=hashlib.sha256(text.encode()).hexdigest(), results=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("--rounds", type=int, default=7)
    parser.add_argument("--incremental", action="store_true",
                        help="require the second watcher to reuse unchanged scalar bodies")
    args = parser.parse_args()
    if not __debug__ or args.rounds < 1:
        parser.error("positive round count and enabled Python assertions required")
    print(json.dumps(run(**vars(args)), indent=2))
