"""Time LSP edits to the real compiler, checking results and reused work."""
import argparse
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from test_lsp import Client, span


def trial(cc, seed, source, mode, samples, warmup):
    with subprocess.Popen([cc, "lsp"], cwd=ROOT, env=dict(os.environ, PATH=""),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
        try:
            client = Client(p)
            assert client.request("initialize")["capabilities"]["textDocumentSync"] == 2
            uri = seed.as_uri()
            start = time.perf_counter_ns()
            client.open(uri, source)
            cold = (time.perf_counter_ns()-start)/1e6
            count = client.stats["semantic_checked"]
            assert count > 100 and not client.stats["semantic_reused"]
            where = span(source, "48 <= c")
            changes = []
            for edit in ("49 <= c", "xx <= c", "48 <= c"):
                if mode == "Range":
                    changes.append({"range": where, "text": edit})
                else:
                    changes.append({"text": source.replace("48 <= c", edit, 1)})
            runs = [[], [], []]
            version = 1
            maximum = 0
            for cycle in range(samples+warmup):
                for i, change in enumerate(changes):
                    version += 1
                    message = dict(jsonrpc="2.0", method="textDocument/didChange", params=dict(
                        textDocument=dict(uri=uri, version=version), contentChanges=[change]))
                    data = json.dumps(message, ensure_ascii=False).encode()
                    maximum = max(maximum, len(data))
                    start = time.perf_counter_ns()
                    client.send(data)
                    errors = client.diagnostics(uri, version)
                    elapsed = (time.perf_counter_ns()-start)/1e6
                    if i == 1:
                        assert [d["code"] for d in errors] == ["E0301"], errors
                        assert errors[0]["range"]["start"] == where["start"]
                        assert client.stats is None
                    else:
                        stats = client.stats
                        assert not errors and stats["semantic_checked"] == 1, (errors, stats)
                        assert stats["semantic_reused"] == stats["reused"] == count-1, stats
                    if cycle >= warmup:
                        runs[i].append(elapsed)
            assert client.request("shutdown") is None
            client.notify("exit")
            assert p.wait(timeout=10) == 0
            return count, maximum, cold, runs
        finally:
            if p.poll() is None:
                p.kill()


def declarations(cc, seed, source, samples, warmup):
    """Time edits outside a body. Always restore the original in the next request."""
    header = "i32 digit(i32 c) {"
    helper = "i32 new_digit_helper(i32 c) {return digit(c);}\n"
    const = "const i32 INSTANCE_BUCKETS = 96;"
    assert source.count(header) == source.count(const) == 1
    edits = [(header, helper + header, "Insert helper", "Remove helper"),
             (const, const.replace("96", "97"), "Change constant", "Restore constant")]
    with subprocess.Popen([cc, "lsp"], cwd=ROOT, env=dict(os.environ, PATH=""),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
        try:
            client = Client(p)
            client.request("initialize")
            uri = seed.as_uri()
            client.open(uri, source)
            count = client.stats["semantic_checked"]
            cases = []
            for old, new, forward, backward in edits:
                cases.append([(forward, {"range": span(source, old), "text": new}),
                              (backward, {"range": span(source.replace(old, new), new), "text": old})])
            data = {}
            version = 1
            for cycle in range(samples + warmup):
                # Rotate the order to share allocation and scheduling effects.
                for pair in cases[::1 if cycle % 2 == 0 else -1]:
                    for label, change in pair:
                        version += 1
                        msg = json.dumps(dict(jsonrpc="2.0", method="textDocument/didChange",
                            params=dict(textDocument=dict(uri=uri, version=version),
                                        contentChanges=[change]))).encode()
                        start = time.perf_counter_ns()
                        client.send(msg)
                        errors = client.diagnostics(uri, version)
                        elapsed = (time.perf_counter_ns() - start) / 1e6
                        assert not errors, errors
                        stats = client.stats
                        checked = stats["semantic_checked"]
                        reused = stats["semantic_reused"]
                        assert checked + reused == count + (label == "Insert helper"), stats
                        assert checked == (0 if label == "Remove helper" else 1), stats
                        result = (checked, reused, stats["reused"])
                        prior, values = data.setdefault(label, (result, []))
                        assert prior == result
                        if cycle >= warmup:
                            values.append(elapsed)
            peak = next(int(line.split()[1]) for line in Path(f"/proc/{p.pid}/status").read_text().splitlines()
                        if line.startswith("VmHWM:"))
            assert client.request("shutdown") is None
            client.notify("exit")
            assert p.wait(timeout=10) == 0
            return data, peak
        finally:
            if p.poll() is None:
                p.kill()


def summary(values):
    p95 = sorted(values)[math.ceil(len(values)*0.95)-1]
    return f"{statistics.median(values):.3f} / {p95:.3f}"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", default=30, type=int)
    parser.add_argument("--warmup", default=3, type=int)
    args = parser.parse_args()
    if args.samples < 1 or args.warmup < 0:
        parser.error("positive sample count and nonnegative warm-up required")
    cc = ROOT / "build/c100"
    seed = ROOT / "compiler/seed.c100"
    source = seed.read_text()
    assert source.count("48 <= c") == 1
    results = [(mode, *trial(cc, seed, source, mode, args.samples, args.warmup))
               for mode in ("Full", "Range")]
    version = subprocess.check_output([cc, "--version"], text=True).strip()
    print("# Editor response on compiler source\n")
    print(f"Each server opens [the compiler](../compiler/seed.c100) once "
          f"({len(source.encode()):,} bytes, {results[0][1]} functions). "
          "Each cycle changes the digit predicate from 48 to 49, introduces "
          "an unknown name and repairs it to 48. Only in-memory text changes. "
          "Both modes use the same compiler caches.\n")
    print(f"Wall time in milliseconds from sending a prepared JSON message to "
          f"decoding the diagnostics. Each cell after open is median / nearest-rank p95 "
          f"over {args.samples} cycles after {args.warmup} warm-up cycles. "
          "Open is a single sample after initialization. Bytes exclude framing.\n")
    print("| Update | Max change bytes | Open | Valid edit | Unknown name | Repair |")
    print("| --- | ---: | ---: | ---: | ---: | ---: |")
    for mode, count, size, cold, runs in results:
        assert count == results[0][1]
        print(f"| {mode} | {size:,} | {cold:.3f} | " + " | ".join(map(summary, runs)) + " |")
    print(f"\nEvery successful edit and repair rechecked one function and reused {count-1} "
          "semantic results and IR bodies. Every rejected edit reported E0301 at the "
          "edited position. This measures the local protocol and checking, excluding "
          "editor rendering, disk writes and program execution.\n")
    rows, peak = declarations(cc, seed, source, args.samples, args.warmup)
    print("## Declaration edits\n")
    print(f"A separate server alternates range edits and their inverses. "
          f"One adds a caller of `digit` and the other changes `INSTANCE_BUCKETS` from 96 to 97. "
          f"Times use the same sample counts as above. Peak resident memory for this server "
          f"was {peak:,} KiB. IR reuse has a separate compatibility check.\n")
    print("| Edit | Diagnostics (ms) | Bodies checked | Semantics reused | IR bodies reused |")
    print("| --- | ---: | ---: | ---: | ---: |")
    for label, ((checked, reused, ir), values) in rows.items():
        print(f"| {label} | {summary(values)} | {checked} | {reused} | {ir} |")
    print()
    print(f"Measured with `{version}` on {platform.system()} "
          f"{platform.release()} {platform.machine()} using Python {platform.python_version()}.\n")
    print(f"\x60\x60\x60sh\nbuild/c100 rebuild\npython3 bench/editor.py --samples {args.samples} "
          f"--warmup {args.warmup}\n\x60\x60\x60")


if __name__ == "__main__":
    main()
