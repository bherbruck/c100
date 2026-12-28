"""Time and test atomic edits to the installed C100 LSP with independent CLI clients."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import secrets
import select
from statistics import median
import subprocess
import tempfile
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
FUNCTION = "simple_escape"
COUNTERS = ("syntax_reused", "semantic_reused", "semantic_checked", "reused", "proof_reused",
            "native_emitted", "native_images")


def require(test, *detail):
    if not test:
        raise RuntimeError(detail)


def expect(reply, **fields):
    for key, value in dict(schema=1, **fields).items():
        require(key in reply and type(reply[key]) is type(value) and reply[key] == value, fields, reply)


def save(src, data):
    stage = src.with_suffix(".next")
    start = perf_counter_ns()
    stage.write_bytes(data)
    stage.replace(src)
    return start


def variants(cc, src):
    original = (cc.parent.parent / "tools/lsp.c100").read_bytes()
    marker = b" || c == 47"
    require(original.count(marker) == 1, "Expected one slash escape in tools/lsp.c100")
    valid = [(original, 47), (original.replace(marker, b""), -1)]
    for text, answer in valid:
        save(src, text)
        clean = subprocess.check_output([cc, "eval", src.name, FUNCTION, "47"], cwd=src.parent)
        require(clean == f"{answer}\n".encode(), clean)
    invalid = []
    for value in (b"true", b"false"):
        broken = original.replace(marker, b" || c == " + value)
        save(src, broken)
        check = subprocess.run([cc, "check", src.name, "--json"], cwd=src.parent, stdout=subprocess.PIPE)
        at = broken.index(value, original.index(marker))
        diag = [dict(code="E0400", severity="error", file=src.name, start=at, end=at+len(value),
                     message="Expected u8, got bool")]
        require(check.returncode == 1, check)
        expect(json.loads(check.stdout), ok=False, diagnostics=diag)
        invalid.append((broken, diag))
    return valid, invalid


def peak(proc):
    status = Path(f"/proc/{proc.pid}/status").read_text()
    return int(re.search(r"^VmHWM:\s+(\d+) kB$", status, re.M)[1])


@contextmanager
def server(cc, src, native, rejected=False, flags=()):
    name = "lsp-" + secrets.token_hex(10)
    cmd = [cc, "serve", src.name, "--session", name, *flags]
    if native:
        cmd.append("--native")

    def client(*words):
        raw = subprocess.check_output([cc, "client", name, *map(str, words)], cwd=src.parent, timeout=30)
        return json.loads(raw)

    with subprocess.Popen(cmd, cwd=src.parent, stdout=subprocess.PIPE) as proc:
        try:
            require(select.select([proc.stdout], [], [], 60)[0], "startup timeout", cmd)
            first = json.loads(proc.stdout.readline())
            yield first, client, proc
            if not rejected:
                expect(client("stop"), ok=True)
            require(proc.wait(timeout=10) == int(rejected), cmd, proc.returncode)
        finally:
            if proc.poll() is None:
                proc.kill()


def handle(client, revision):
    reply = client("handle", FUNCTION)
    expect(reply, ok=True, revision=revision)
    require(re.fullmatch(r"@[1-9]\d*", reply["handle"]), reply)
    return reply["handle"]


def call(client, slot, revision, answer, byte=47):
    reply = client("call", slot, byte)
    done = perf_counter_ns()
    expect(reply, ok=True, revision=revision, value=answer)
    return done


def record(update, native, total, warm, error_ms, start, ready, done, proc):
    expect(update, ok=True, diagnostics=[])
    if warm:
        require(update["semantic_checked"] > 0 and update["semantic_reused"] > 0 and
                update["semantic_checked"] + update["semantic_reused"] == total, update)
        require(update["syntax_reused"] > 0 and update["proof_reused"] > 0, update)
        expect(update, reused=total-1)
    else:
        expect(update, revision=1, semantic_reused=0, semantic_checked=total, syntax_reused=0,
               proof_reused=0, reused=0)
    if native:
        expect(update, native_backend="clang", native_full=not warm,
               native_emitted=1 if warm else total, native_images=2 if warm else 1)
    else:
        require("native_emitted" not in update, update)
    return dict(diagnostic_ms=error_ms, publish_ms=(ready-start)/1e6, answer_ms=(done-start)/1e6,
                revision=update["revision"], peak_kib=peak(proc),
                **{key: update[key] for key in COUNTERS if key in update})


def measure(cc, folder, native, valid, invalid, warmup, samples):
    records = {"cold": [], "warm": []}
    src = folder / "warm/lsp.c100"
    fresh = folder / "cold/lsp.c100"
    save(src, valid[0][0])
    with server(cc, src, native) as (first, client, proc):
        active = first
        total = first["semantic_checked"]
        expect(first, ok=True, revision=1, diagnostics=[], semantic_reused=0)
        slot = handle(client, 1)
        call(client, slot, 1, valid[0][1])
        for i in range(warmup + samples):
            revision = i + 1
            old, previous = valid[i % 2]
            broken, diagnostics = invalid[i % 2]
            text, answer = valid[revision % 2]
            for mode in (("warm", "cold") if (i // 2) % 2 else ("cold", "warm")):
                if mode == "cold":
                    start = save(fresh, broken)
                    with server(cc, fresh, native, rejected=True) as (reply, _, _):
                        error_ms = (perf_counter_ns()-start)/1e6
                        expect(reply, ok=False, revision=0, error="rejected", diagnostics=diagnostics)
                    start = save(fresh, text)
                    with server(cc, fresh, native) as (reply, new_client, child):
                        ready = perf_counter_ns()
                        done = call(new_client, handle(new_client, 1), 1, answer)
                        row = record(reply, native, total, False, error_ms, start, ready, done, child)
                else:
                    start = save(src, broken)
                    rejected = client("reload", revision)
                    error_ms = (perf_counter_ns()-start)/1e6
                    expect(rejected, ok=False, revision=revision, error="rejected", diagnostics=diagnostics)
                    require(client("status") == active, "failed revision changed publication")
                    call(client, slot, revision, previous)
                    start = save(src, text)
                    update = client("reload", revision)
                    ready = perf_counter_ns()
                    active = update
                    done = call(client, slot, revision+1, answer)
                    row = record(update, native, total, True, error_ms, start, ready, done, proc)

                    # A second client has a valid, observably different file, but a stale base.
                    save(src, old)
                    stale = client("reload", revision)
                    expect(stale, ok=False, revision=revision+1, error="stale revision", diagnostics=[])
                    require(client("status") == update, "publication changed", stale, update)
                    require(handle(client, revision+1) == slot, "handle changed")
                    call(client, slot, revision+1, answer)
                    call(client, slot, revision+1, 10, 110)
                if i >= warmup:
                    row["answer"] = answer
                    records[mode].append(row)
    return records


def report(data):
    print("| Engine | Session | Diagnostic ms | Publish ms | Answer ms | Syntax | Semantic | Checked |"
          " IR | Proof | Emitted | Peak KiB |")
    print("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for engine, modes in data.items():
        for mode, rows in modes.items():
            def stats(key):
                times = sorted(row[key] for row in rows)
                return f"{median(times):.3f} / {times[math.ceil(.95*len(times))-1]:.3f}"

            fields = [stats(k) for k in ("diagnostic_ms", "publish_ms", "answer_ms")]
            for key in (*COUNTERS[:-1], "peak_kib"):
                pick = min if key.endswith("reused") else max
                fields.append(str(pick(row.get(key, "—") for row in rows)))
            print("|", engine, "|", mode, "|", " | ".join(fields), "|")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "build/c100")
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--samples", type=int, default=40)
    parser.add_argument("--warmup", type=int, default=4)
    parser.add_argument("--interpreter-only", action="store_true")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if args.cpu not in os.sched_getaffinity(0) or args.samples <= 0 or args.warmup < 0:
        parser.error("expected an available CPU, positive samples and nonnegative warmups")
    os.sched_setaffinity(0, {args.cpu})
    cc = args.compiler.resolve(strict=True)
    measurements = {}
    with tempfile.TemporaryDirectory(prefix="tool sessions ") as temp:
        folder = Path(temp)
        for sub in ("warm", "cold"):
            (folder / sub).mkdir()
        valid, invalid = variants(cc, folder / "lsp.c100")
        for engine in (["interpreter"] if args.interpreter_only else ["interpreter", "native"]):
            measurements[engine] = measure(cc, folder, engine == "native", valid, invalid,
                                           args.warmup, args.samples)
    if args.json:
        def version(cmd):
            return subprocess.check_output([cmd, "--version"], text=True).splitlines()[0]

        info = Path("/proc/cpuinfo").read_text()
        model = re.search(r"^model name\s*:\s*(.*)", info, re.M)
        data = dict(compiler=version(cc), cpu=args.cpu, cpu_model=model[1] if model else "unknown",
                    system=platform.platform(), python=platform.python_version(),
                    source_sha256=hashlib.sha256(valid[0][0]).hexdigest(),
                    samples=args.samples, warmup=args.warmup, diagnostics=[d for _, d in invalid],
                    records=measurements)
        if not args.interpreter_only:
            data["clang"] = version(os.environ.get("C100_CLANG") or "clang")
        args.json.write_text(json.dumps(data, indent=2) + "\n")
    report(measurements)


if __name__ == "__main__":
    main()
