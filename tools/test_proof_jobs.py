"""Check immutable proof candidates, nonblocking calls and delayed publication."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import os
import shutil
import tempfile
import time

from test_live_certificate import BASE, UPDATE, CC, REJECTED, IO_ERROR, expect, issue, run, start


def pending(reply, ticket, revision):
    expect(reply, revision)
    assert reply["proofJob"] == {"base": revision, "ticket": ticket, "state": "running"}, reply


def wait(read, ticket, state="checked"):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        reply = read("status")
        job = reply["proofJob"]
        assert reply["ok"] and job["base"] == reply["revision"] and job["ticket"] == ticket
        if job["state"] != "running":
            assert job["state"] == state, reply
            return
        time.sleep(.002)
    raise AssertionError("worker did not finish")


def quit_session(p):
    p.stdin.write(b"quit\n")
    assert p.wait(timeout=10) == 0


def explicit(native):
    source.write_text(BASE)
    old = issue(source, artifact)
    args = ["live", source, *flags, "--extend"]
    env = dict(os.environ, PATH="")
    if native:
        args.append("--native")
        env = os.environ.copy()
        # Make an edit inside the native build, after the first freshness check.
        wrapper = root / "compiler wrapper"
        wrapper.write_text('#!/bin/sh\nset -eu\nprintf x >> "$LOG"\n'
                           'if [ -e "$MARK" ]; then printf "\\n" >> "$SOURCE"; fi\n'
                           'exec "$REAL_CLANG" "$@"\n')
        wrapper.chmod(0o700)
        env.update(C100_CLANG=str(wrapper), REAL_CLANG=os.environ.get("C100_CLANG", "clang"),
                   SOURCE=str(source), MARK=str(root / "mark"), LOG=str(root / "log"))
    with start(*args, env=env) as (p, read):
        expect(read(), 1)
        handle = read("handle midpoint")["handle"]
        assert read("step tick")["value"] == 1
        expect(read("prepare 2"), 1, "stale revision")
        expect(read("prepare 1 extra"), 1, "extra arguments")
        source.write_text(BASE.replace("return n+1;", "#prove(false);return n+1;"))
        assert expect(read("prepare 1"), 1, "rejected")["diagnostics"][0]["code"] == "E0701"
        source.write_text(UPDATE)
        if native:
            log = Path(env["LOG"])
            initial = log.read_bytes()
        pending(read("prepare 1"), 1, 1)
        # A later repair on disk cannot supply evidence to the old job.
        changed = issue(source, artifact)
        wait(read, 1, "rejected")
        assert expect(read("commit 1"), 1, REJECTED)["failedCertificate"] == "midpoint"
        expect(read("commit 1"), 1, "stale ticket")
        pending(read("prepare 1"), 2, 1)
        expect(read("prepare 1"), 1, "proof job exists")
        expect(read("discard 1"), 1, "stale ticket")
        assert "proofJob" not in expect(read("discard 2"), 1)
        expect(read("commit 2"), 1, "stale ticket")
        pending(read("prepare 1"), 3, 1)
        artifact.write_bytes(old)
        wait(read, 3)
        expect(read("commit 3"), 1, "stale inputs")
        artifact.write_bytes(changed)
        pending(read("prepare 1"), 4, 1)
        before = source.stat()
        source.write_text(UPDATE.replace("n+4", "n+5"))
        os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
        wait(read, 4)
        expect(read("commit 4"), 1, "stale inputs")
        assert read("call " + handle + " 40 46")["value"] == 43
        source.write_text(UPDATE)
        if native:
            assert log.read_bytes() == initial
            Path(env["MARK"]).touch()
            pending(read("prepare 1"), 5, 1)
            wait(read, 5)
            expect(read("commit 5"), 1, "stale inputs")
            assert log.read_bytes() != initial
            assert read("call " + handle + " 40 46")["value"] == 43
            Path(env["MARK"]).unlink()
        source.write_text(UPDATE + "i32 helper(){return 17;}\n")
        ticket = 6 if native else 5
        pending(read("prepare 1"), ticket, 1)
        assert read("step tick")["value"] == 2
        assert read("call helper")["error"] == "unknown function"
        wait(read, ticket)
        assert read("call " + handle + " 40 46")["value"] == 43
        expect(read(f"commit {ticket} extra"), 1, "extra arguments")
        assert "proofJob" not in expect(read(f"commit {ticket}"), 2)
        assert read("call " + handle + " 40 46")["value"] == 42
        assert read("step tick")["value"] == 6 and read("call helper")["value"] == 17
        pending(read("prepare 2"), ticket + 1, 2)
        assert "proofJob" not in expect(read("reload 2"), 3)
        expect(read(f"commit {ticket+1}"), 3, "stale ticket")
        artifact.unlink()
        expect(read("prepare 3"), 3, IO_ERROR)
        artifact.write_bytes(changed)
        pending(read("prepare 3"), ticket + 2, 3)
        quit_session(p)


def dependencies():
    dep = root / "dep.c100"
    dep.write_text("module dep; pub i32 value(){return 3;}")
    source.write_text(BASE.replace("module sample;", "module sample; import dep;") +
                      "async i32 slow(){await yield_now();return dep.value();}\n")
    issue(source, artifact)
    lock = root / "project.lock"
    run("lock", source, "-o", lock)
    with start("live", source, *flags, "--locked", lock) as (p, read):
        expect(read(), 1)
        for ticket, path in enumerate((dep, lock), 1):
            pending(read("prepare 1"), ticket, 1)
            before = path.read_bytes()
            path.write_bytes(before + b" ")
            wait(read, ticket)
            expect(read(f"commit {ticket}"), 1, "stale inputs")
            path.write_bytes(before)
        pending(read("prepare 1"), 3, 1)
        assert read("start slow")["pending"]
        wait(read, 3)
        expect(read("commit 3"), 1, "busy")
        assert read("drain")["value"] == 3
        expect(read("commit 3"), 2)
        quit_session(p)


def kernel():
    installed = root / "copy" / "build" / "c100"
    checker = installed.parents[1] / "tools" / "cert.c100"
    installed.parent.mkdir(parents=True)
    checker.parent.mkdir()
    shutil.copy2(CC, installed)
    shutil.copy2(CC.parents[1] / "tools" / "cert.c100", checker)
    source.write_text(BASE)
    issue(source, artifact)
    with start("live", source, *flags, cc=installed) as (p, read):
        expect(read(), 1)
        pending(read("prepare 1"), 1, 1)
        checker.unlink()
        wait(read, 1)
        expect(read("commit 1"), 1, "stale inputs")
        expect(read("prepare 1"), 1, IO_ERROR)
        checker.write_text("module cert; i32 main(){return 0;}")
        pending(read("prepare 1"), 2, 1)
        wait(read, 2, "failed")
        expect(read("commit 2"), 1, IO_ERROR)
        quit_session(p)


def several():
    # The final selected claim must be checked even after a valid first proof.
    source.write_text(BASE + BASE[BASE.index("#pure"):BASE.index("i32 tick")].replace(
        "midpoint", "third").replace("/ 2", "/ 3"))
    issue(source, artifact)
    second = root / "third"
    run("prove", source, "--certify", "third", "-o", second)
    good = second.read_bytes()
    with start("live", source, *flags, "--require-cert", "third", second) as (p, read):
        assert len(read()["activeCertificates"]) == 2
        second.write_bytes(artifact.read_bytes())
        job = read("prepare 1")["proofJob"]
        assert job["ticket"] == 1 and job["base"] == 1
        second.write_bytes(good)
        wait(read, 1, "rejected")
        rejected = read("commit 1")
        assert rejected["error"] == REJECTED and rejected["failedCertificate"] == "third"
        assert read("prepare 1")["proofJob"]["ticket"] == 2
        # status reads the completion recorded by the child exit handler.
        # It cannot switch the active generation.
        wait(read, 2)
        assert read("status")["revision"] == 1
        committed = read("commit 2")
        assert committed["ok"] and "proofJob" not in committed, committed
        assert [e["revision"] for e in committed["activeCertificates"]] == [2, 2]
        # Exercise both possible timings of immediate commit. Closing the
        # request before completion must not lose its pending candidate.
        for ticket in range(3, 13):
            rev = ticket - 1
            assert read(f"prepare {rev}")["proofJob"]["ticket"] == ticket
            reply = read(f"commit {ticket}")
            if not reply["ok"]:
                assert reply["error"] == "proof pending" and reply["revision"] == rev
                wait(read, ticket)
                reply = read(f"commit {ticket}")
            assert reply["ok"] and reply["revision"] == ticket, reply
        quit_session(p)


def shared():
    name = f"proof-jobs-{os.getpid()}"

    def client(line):
        return json.loads(run("client", name, *line.split()))

    source.write_text(BASE)
    issue(source, artifact)
    with start("serve", source, "--session", name, *flags) as (p, read):
        expect(read(), 1)
        source.write_text(UPDATE)
        issue(source, artifact)
        pending(client("prepare 1"), 1, 1)
        assert client("call midpoint 40 46")["value"] == 43
        wait(client, 1)
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(client, ["commit 1"] * 4))
        assert sum(r["ok"] for r in replies) == 1
        for reply in replies:
            expect(reply, 2, None if reply["ok"] else "stale ticket")
        assert client("call midpoint 40 46")["value"] == 42
        pending(client("prepare 2"), 2, 2)
        expect(client("stop"), 2)
        assert p.wait(timeout=10) == 0


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="proof jobs ") as d:
        root = Path(d)
        source = root / "sample.c100"
        artifact = root / "proof"
        flags = ["--require-cert", "midpoint", artifact]
        source.write_text(BASE)
        with start("live", source) as (proc, read):
            assert read()["ok"]
            assert read("prepare 1")["error"] == "no certificate requirements"
            quit_session(proc)
        explicit(False)
        explicit(True)
        dependencies()
        kernel()
        several()
        shared()
    print("Background replay passed immutable inputs, stale jobs, rollback, pinned tasks and shared commits")
