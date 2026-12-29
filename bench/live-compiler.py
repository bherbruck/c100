"""Paired direct live edits of the complete compiler's digit predicate."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import statistics
import subprocess
import tempfile
import time


def exchange(process, command=None):
    if command:
        process.stdin.write((command+"\n").encode())
        process.stdin.flush()
    return json.loads(process.stdout.readline())


def finish(child):
    # Linux includes the largest high-water mark among reaped descendants.
    # This captures the forked checker, not the sum of concurrent processes.
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        pid, status, usage = os.wait4(child.pid, os.WNOHANG)
        if pid:
            child.returncode = os.waitstatus_to_exitcode(status)
            if child.returncode:
                raise subprocess.CalledProcessError(child.returncode, child.args)
            return usage
        time.sleep(0.01)
    raise subprocess.TimeoutExpired(child.args, 5)


def session_ticks(pid):
    """Linux user + system ticks of the live server and its reaped workers."""
    # The parent is idle at a reply boundary. Include cutime and cstime
    # because the checked candidate and query each run in a child.
    fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b") ", 1)[1].split()
    return sum(map(int, fields[11:15]))


def save(source, data):
    # Finish allocating file blocks before sampling the live metadata.
    # The timed operation starts after the source has reached the filesystem.
    with source.open("wb") as f:
        written = f.write(data)
        assert written == len(data)
        f.flush()
        os.fsync(f.fileno())


def edited(plain, edit):
    if edit == "literal":
        changed = plain.replace(b"48 <= c", b"49 <= c", 1)
        assert plain != changed and plain.count(b"48 <= c") == 1
    elif edit == "instructions":
        assert plain.count(b"48 <= c") == 1
        changed = plain.replace(b"48 <= c", b"48+1 <= c", 1)
    else:
        from compiler_edits import ORIGINAL, EDITS
        assert plain.count(ORIGINAL.encode()) == 1
        changed = plain.replace(ORIGINAL.encode(), EDITS[edit].encode(), 1)
    return changed


def measure(path, original, rounds, reuse=False, reuse_both=False, edit="literal", cpu=False,
            after_source=None):
    # A packer change can alter the compiler's own source. Measure it
    # separately from a fixed-input run and keep both digests.
    plain = original.read_bytes()
    programs = dict.fromkeys(path, plain)
    if after_source is not None:
        programs["after"] = after_source.read_bytes()
    changes = {key: edited(data, edit) for key, data in programs.items()}
    counts = {}
    totals = {}
    cold = {}
    usage = {}
    rejected = {}
    samples = {key: [] for key in path}
    ticks = {}
    order = list(path)
    shuffle = random.Random(75)
    with tempfile.TemporaryDirectory() as tmp:
        sources = {key: Path(tmp)/(key+".c100") for key in path}
        for key, source in sources.items():
            save(source, programs[key])
        servers = {}
        try:
            for key, binary in path.items():
                begin = time.monotonic_ns()
                child = subprocess.Popen([binary,"--live",sources[key]], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, env={"PATH":""})
                servers[key] = child
                info = exchange(child)
                assert info["ok"] and info["semantic_checked"] > 1000
                totals[key] = info["semantic_checked"]
                if after_source is None:
                    assert len(set(totals.values())) == 1
                assert exchange(child,"call digit 48")["value"] == 1
                cold[key] = (time.monotonic_ns() - begin) / 1e6
            for rev in range(1,rounds+3):
                for key, source in sources.items():
                    save(source, changes[key] if rev%2 else programs[key])
                shuffle.shuffle(order)
                for key in order:
                    child = servers[key]
                    begin = time.monotonic_ns()
                    info = exchange(child,f"reload {rev}")
                    result = exchange(child,"call digit 48")
                    elapsed = time.monotonic_ns()-begin
                    assert info["ok"] and info["revision"] == rev+1, (key, rev, info, result)
                    count = totals[key]
                    checks = (info["semantic_checked"],info["semantic_reused"])
                    assert sum(checks)==count and counts.setdefault(key,checks)==checks
                    if reuse_both or (reuse and key=="after"):
                        assert checks[1]>0 and checks[0]>0
                    else:
                        assert checks==(count,0)
                    assert result["value"] == 1-rev%2
                    if cpu and rev==2:
                        ticks[key] = session_ticks(child.pid)
                    if cpu and rev==rounds+2:
                        ticks[key] = session_ticks(child.pid)-ticks[key]
                    if rev>2:
                        samples[key].append(elapsed/1e6)
            for key, source in sources.items():
                save(source, programs[key].replace(b"48 <= c",b"xx <= c",1))
            for key, child in servers.items():
                begin = time.monotonic_ns()
                bad = exchange(child,f"reload {rounds+3}")
                rejected[key] = (time.monotonic_ns() - begin) / 1e6
                assert bad["revision"] == rounds + 3
                assert not bad["ok"] and bad["diagnostics"][0]["code"]=="E0301"
                assert exchange(child,"call digit 48")["value"] == 1-rounds%2
                child.stdin.write(b"quit\n")
                child.stdin.flush()
                usage[key] = finish(child)
        finally:
            for child in servers.values():
                if child.poll() is None:
                    child.kill()
                    child.wait()
    rows = {key:dict(checked=counts[key][0], reused=counts[key][1],
                     cold_ms=cold[key], peak_process_kib=usage[key].ru_maxrss, rejected_ms=rejected[key],
                     # wait4 covers the entire session including cold start,
                     # two warmups, rejection and all reaped worker processes.
                     session_user_ms=usage[key].ru_utime*1000,
                     session_system_ms=usage[key].ru_stime*1000,
                     median_ms=statistics.median(v),p95_ms=sorted(v)[(95*rounds-1)//100],
                     sha256=hashlib.sha256(path[key].read_bytes()).hexdigest(),samples_ms=v)
            for key,v in samples.items()}
    if cpu:
        for key,row in rows.items():
            row["measured_ticks"] = ticks[key]
            row["ticks_per_second"] = os.sysconf("SC_CLK_TCK")
            row["mean_edit_cpu_ms"] = 1000*ticks[key]/(rounds*row["ticks_per_second"])
    if after_source is not None:
        for key, row in rows.items():
            row["functions"] = totals[key]
            row["source_bytes"] = len(programs[key])
            row["source_sha256"] = hashlib.sha256(programs[key]).hexdigest()
    # Top-level dimensions always describe the first input.
    return dict(functions=next(iter(totals.values())),source_bytes=len(plain),sha256=hashlib.sha256(plain).hexdigest(),
                rounds=rounds,edit=edit,results=rows)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("before",type=Path)
    parser.add_argument("after",type=Path)
    parser.add_argument("source",type=Path)
    parser.add_argument("--after-source", type=Path,
                        help="measure another compiler source with the second binary")
    parser.add_argument("--rounds",type=int,default=21)
    parser.add_argument("--edit", choices=("literal", "instructions", "longer", "parentheses", "signature"), default="literal")
    parser.add_argument("--edit-cpu", action="store_true",
                        help="measure Linux server and worker CPU over accepted edits after warmup")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--reuse-both", action="store_true", help="require semantic reuse from both builds")
    modes.add_argument("--reuse",action="store_true",help="require body reuse in the second compiler")
    args=parser.parse_args()
    if args.rounds<1:
        parser.error("positive rounds required")
    print(json.dumps(measure(dict(before=args.before.resolve(),after=args.after.resolve()),
                             args.source,args.rounds,args.reuse,args.reuse_both,args.edit,args.edit_cpu,args.after_source),indent=2))
