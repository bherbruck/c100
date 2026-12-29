"""Paired installed VM and native edits of the actual UTF-8 and JSON classifier."""
import argparse
import json
from pathlib import Path
import resource
import subprocess
import tempfile


def cpu():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def run(project, before, after, native):
    samples = 9 if native else 15
    options = ["--native", *native] if native else []
    results = []
    for label in ("before", "after", "after", "before", "after", "before", "before", "after"):
        cli = before if label == "before" else after
        start = cpu()
        data = json.loads(subprocess.check_output([
            cli, "bench", "--project", project, "--replace", "return 3;", "return 8;",
            "--samples", str(samples), "--warmup", "2", *options, "--call", "main"
        ], env={"PATH": "/bin"}))
        data["cpu_ms"] = round((cpu() - start) * 1000, 3)
        data["variant"] = label
        assert data["results"] == [3, 8], data
        assert len(data["times_us"]) == samples
        if native:
            assert data["totals"]["native_emitted"] == samples
            totals = data["totals"]
            functions = totals["semantic_checked"] + totals["semantic_reused"]
            assert totals["native_reused"] == functions - samples
        if label == "after":
            assert min(data["reused"]) > 0 and data["totals"]["semantic_checked"] == 5 * samples
        results.append(data)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--native", nargs=2, metavar=("LLC", "LD"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        body = Path(__file__).with_name("text.c100").read_text()
        body = body.replace("module textbench;", "module main;")
        main = "i32 main(){u8[3] src=[34,65,34];return cast<i32>(classify(view(src,0,3)));}\n"
        (root / "main.c100").write_text(body + main)
        print(json.dumps(run(root, args.before.resolve(), args.after.resolve(), args.native), indent=2))
