"""Persistent entry sessions, manual and watched jobs, proof pins and reconnects."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
import time

from test_session import read_reply, socket_for

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve(strict=True)
LLVM = Path(sys.argv[2]).resolve(strict=True) if len(sys.argv) > 2 else None
NAME = f"project-{os.getpid()}"
OFFLINE = dict(os.environ, PATH="", C100_CLANG="/absent/backend")
RULE = "ordered-quotient-v1"
FN = """#pure u32 midpoint(u32 a,u32 b)
#requires(a<=b) #ensures(a<=result && result<=b){return a+(b-a)/2;}
"""
BASE = ("module app; import lib;\n" + FN + FN.replace("midpoint", "third").replace("/2", "/3") +
        "i32 tick(i32 n){return lib.inc(n)+0;} i32 main(){#check(false);return 0;}"
        "async i32 slow(){await yield_now();return tick(40);}")
UPDATE = BASE.replace("+0", "+3")
LIB = "module lib; pub i32 inc(i32 n){return n+1;}"


def save(path, data):
    tmp = path.with_name("next")
    tmp.write_bytes(data if isinstance(data, bytes) else data.encode())
    tmp.replace(path)


def cli(*args, status=0):
    p = subprocess.run([driver, *args], cwd=work, env=OFFLINE, capture_output=True, timeout=30)
    assert p.returncode == status, (args, p.returncode, p.stderr, p.stdout)
    return p.stdout


def command(line):
    with socket_for(NAME) as peer:
        peer.sendall(line.encode())
        return read_reply(peer)


def disconnected(line):
    # A complete packet is a command even if its sender does not read the reply.
    with socket_for(NAME) as peer:
        peer.sendall(line.encode())


def wait_for(line, predicate):
    deadline = time.monotonic() + 50
    while time.monotonic() < deadline:
        result = command(line)
        if predicate(result):
            return result
        time.sleep(.01)
    raise AssertionError((line, result))


def attempt(number, error=None):
    state = "rejected" if error else "active"
    result = wait_for("update", lambda r: r["watch"]["attempt"] >= number and r["watch"]["state"] == state)
    assert result["ok"] == (error is None) and result.get("error") == error, result
    return result


def prepare(revision, state="checked"):
    start = command(f"prepare {revision}")
    assert start["ok"], start
    job = wait_for("status", lambda r: r["proofJob"]["state"] != "running")["proofJob"]
    assert job["base"] == revision and job["state"] == state, job
    assert job["ticket"] == start["proofJob"]["ticket"]
    return job["ticket"]


def reset():
    save(src, BASE)
    save(dep, LIB)
    save(pin, lock_bytes)
    save(proof, proof_bytes)
    marker.unlink(missing_ok=True)


@contextmanager
def session(mode, watch=False, gated=True, locked=True):
    reset()
    args = [*serve, "--session", NAME]
    if locked:
        args += ["--locked", str(locks) + "/"]
    env = OFFLINE
    if gated:
        args += required
    if watch:
        args.append("--watch")
    if mode == "llvm":
        args += ["--native", "--llvm-lib", LLVM]
        env = dict(os.environ, C100_CLANG="/absent/clang")
    elif mode == "clang":
        args.append("--native")
        env = dict(os.environ, REAL_CLANG=os.environ.get("C100_CLANG", "clang"),
                   C100_CLANG=str(backend), LATE_LOCK=str(marker), LOCK=str(pin))
    with tempfile.TemporaryFile() as errors, subprocess.Popen(
            [driver, *args], cwd=work, stdout=subprocess.PIPE, stderr=errors, env=env) as p:
        try:
            assert select.select([p.stdout], [], [], 45)[0], args
            first = json.loads(p.stdout.readline())
            assert first["ok"] and first["revision"] == 1, first
            if gated:
                rows = first["activeCertificates"]
                assert [r["function"] for r in rows] == ["midpoint", "third"], first
                assert [r["requiredRule"] for r in rows] == [RULE, RULE], first
                assert rows[1]["evidence"] == "derived"
            assert first.get("native_backend", "vm") == mode, first
            assert json.loads(cli("client", NAME, "status")) == first
            cli(*args, status=2)  # another server cannot take this name
            yield
            assert command("stop")["ok"]
            assert p.wait(timeout=15) == 0 and not p.stdout.read(1)
        except BaseException:
            errors.seek(0)
            print(errors.read()[-1500:], file=sys.stderr)
            raise
        finally:
            if p.poll() is None:
                p.kill()
    cli("client", NAME, "status", status=2)


def manual(mode):
    with session(mode):
        slot = command("handle tick")["handle"]
        assert command("step tick")["value"] == 1
        save(src, UPDATE)
        for req in ("reload 1 --locked other", "prepare 1 --root other", "reload 1 --project other"):
            assert command(req)["error"] == "extra arguments"
        assert command("call " + slot + " 0")["value"] == 1
        ticket = prepare(1)
        assert command(f"discard {ticket}")["ok"]
        assert command(f"commit {ticket}")["error"] == "stale ticket"

        # Resolved paths belong to one candidate. Replacement and discard
        # must not leak a file path into the next directory lookup.
        for path, replacement in ((src, UPDATE), (pin, lock_bytes), (proof, b"changed"),
                                  (dep, LIB + " "), (install / "tools/accept.c100", None),
                                  (install / "tools/lock.c100", None),
                                  (install / "tools/derive.c100", b"changed"),
                                  (install / "tools/cert.c100", b"changed")):
            before = path.read_bytes()
            ticket = prepare(1)
            save(path, before if replacement is None else replacement)
            stale = command(f"commit {ticket}")
            assert stale["revision"] == 1 and stale["error"] == "stale inputs", stale
            assert "proofJob" not in command("status")
            save(path, before)

        for path in (root, locks):
            backup = work / "backup"
            ticket = prepare(1)
            path.rename(backup)
            path.symlink_to(backup)
            assert command(f"commit {ticket}")["error"] == "stale inputs"
            assert command("prepare 1")["error"] == "tool failure"
            path.unlink()
            backup.rename(path)
        save(proof, b"invalid")
        ticket = prepare(1, "rejected")
        assert command(f"commit {ticket}")["failedCertificate"] == "midpoint"
        save(proof, proof_bytes)
        assert command("call " + slot + " 1")["value"] == 2
        if mode == "clang":
            ticket = prepare(1)
            marker.write_bytes(b"stale after linking")
            assert command(f"commit {ticket}")["error"] == "stale inputs"
            assert command("call " + slot + " 0")["value"] == 1
            save(pin, lock_bytes)

        # One peer can leave a busy root for another peer to drain. A
        # deferred commit retains its job, original revision and input set.
        ticket = prepare(1)
        disconnected("start slow")
        busy = wait_for("status", lambda r: r.get("pending"))
        assert busy["generation"] == 1
        assert command(f"commit {ticket}")["error"] == "busy"
        assert command("reload 1")["error"] == "busy"
        assert command("drain")["value"] == 41
        update = command(f"commit {ticket}")
        assert update["ok"] and update["revision"] == 2, update
        if mode != "vm":
            assert update["native_emitted"] == 1, update
        assert command("step tick")["value"] == 5
        assert command("reload 1")["error"] == "stale revision"
        save(dep, LIB.replace("+1", "+2"))
        failed = command("reload 2")
        assert failed["diagnostics"][0]["code"] == "E0304" and failed["revision"] == 2
        cli("lock", src, "--root", root, "-o", pin)
        assert command("reload 2")["revision"] == 3
        assert command("call " + slot + " 0")["value"] == 5
        save(src, UPDATE.replace("i32 tick(i32 n)", "i32 tick(i32 x)").replace("inc(n)", "inc(x)"))
        assert command("reload 3")["error"] == "incompatible interface, restart required"
        save(src, BASE)
        # Stop while a staged proof still owns a private candidate.
        assert command("prepare 3")["ok"]


def automatic(mode):
    with session(mode, watch=True):
        for msg in ("reload 1", "prepare 1", "commit 1", "discard 1"):
            assert command(msg)["error"] == "automatic publication enabled"
        slot = command("handle slow")["handle"]
        disconnected("start " + slot)
        wait_for("status", lambda r: r.get("pending"))
        save(src, UPDATE)
        wait_for("update", lambda r: r["watch"]["state"] == "queued")
        assert command("call tick 2")["value"] == 3
        disconnected("drain")
        assert attempt(2)["revision"] == 2
        assert command("call tick 2")["value"] == 6

        save(src, UPDATE.replace("/3", "/4"))
        assert attempt(3)["revision"] == 3  # derivation follows the new divisor
        save(src, BASE.replace("/2", "/4"))
        denied = attempt(4, "certificate rejected")
        assert denied["revision"] == 3 and denied["failedCertificate"] == "midpoint"
        assert command("call tick 0")["value"] == 4
        save(src, UPDATE)
        assert attempt(5)["revision"] == 4
        proof.unlink()
        assert attempt(6, "certificate tool failure")["revision"] == 4
        save(proof, proof_bytes)
        assert attempt(7)["revision"] == 5

        save(dep, LIB.replace("+1", "+5"))
        assert attempt(8, "rejected")["diagnostics"][0]["code"] == "E0304"
        cli("lock", src, "--root", root, "-o", pin)
        assert attempt(9)["revision"] == 6
        assert command("call tick 0")["value"] == 8
        wrong = work / "wrong lock"
        wrong.write_bytes(pin.read_bytes())
        alias = locks / "replacement"
        alias.symlink_to(wrong)
        alias.replace(pin)
        assert attempt(10, "tool failure")["revision"] == 6
        save(pin, wrong.read_bytes())
        assert attempt(11)["revision"] == 7
        assert command("start " + slot)["pending"]
        assert command("drain")["value"] == 48


with tempfile.TemporaryDirectory(prefix='persistent "$ local" ') as temp:
    work = Path(temp)
    install = work / "installed"
    (install / "build").mkdir(parents=True)
    (install / "tools").mkdir()
    driver = Path(shutil.copy2(CC, install / "build/c100"))
    for file in ("task.o", "shared.o"):
        shutil.copy2(CC.parent / file, install / "build")
    for tool in ("accept.c100", "lock.c100", "derive.c100", "cert.c100"):
        shutil.copy2(ROOT / "tools" / tool, install / "tools")
    root = work / "app $(touch invoked)"
    root.mkdir()
    src = root / "main.c100"
    dep = root / "lib.c100"
    locks = work / "pins"
    pin = locks / "main.c100.lock"
    proof = work / "proof file"
    marker = work / "replacement lock"
    backend = work / "backend"
    backend.write_text('#!/bin/sh\n"$REAL_CLANG" "$@" || exit $?\n'
                       'if [ -f "$LATE_LOCK" ]; then mv "$LATE_LOCK" "$LOCK"; fi\n')
    backend.chmod(0o755)
    hook = root / "build.sh"
    hook.write_text("#!/bin/sh\n: > invoked\n")
    hook.chmod(0o755)
    save(src, BASE)
    save(dep, LIB)
    serve = ("serve", "--project", str(root) + "///")
    required = ("--require-cert", "midpoint@" + RULE, proof, "--derive-cert", "third@" + RULE)
    cli("lock", "--project", root, "--entry", "-o", locks)
    cli("prove", src, "--certify", "midpoint", "-o", proof)
    lock_bytes = pin.read_bytes()
    proof_bytes = proof.read_bytes()
    for bad in ((), ("--session", "bad/name"), ("--session", NAME, "--entry"),
                ("--session", NAME, "--root", root), ("--session", NAME, "--host", hook),
                ("--session", NAME, "--watch", "--watch"), ("--session", NAME, "--call", "main"),
                ("--session", NAME, "--locked", ""), ("--session", NAME, "--session", NAME)):
        cli(*serve, *bad, status=2)
    wrong = (*serve, "--session", NAME, "--require-cert", "midpoint@branch-selection-v1", proof)
    denied = json.loads(cli(*wrong, status=1))
    assert denied["error"] == "certificate rejected" and denied["revision"] == 0, denied
    cli("client", NAME, "status", status=2)
    missing = (*serve, "--session", NAME, "--derive-cert", "third@" + RULE,
               "--require-cert", "midpoint@" + RULE, work / "absent")
    unavailable = json.loads(cli(*missing, status=2))
    assert unavailable["failedCertificate"] == "midpoint", unavailable
    for mode in ["vm", "clang"] + (["llvm"] if LLVM else []):
        manual(mode)
        automatic(mode)
    with session("vm", gated=False, locked=False):
        assert command("prepare 1")["error"] == "no certificate requirements"
        save(dep, LIB.replace("+1", "+7"))
        assert command("reload 1")["revision"] == 2
        assert command("call tick 0")["value"] == 7
        disconnected("start slow")
        wait_for("status", lambda r: r.get("pending"))  # stop with a live root
    with session("vm", watch=True, gated=False):
        save(src, UPDATE)
        assert attempt(2)["revision"] == 2
        pin.unlink()
        assert attempt(3, "tool failure")["revision"] == 2
        save(pin, lock_bytes)
        assert attempt(4)["revision"] == 3
    assert not (work / "invoked").exists()
print("Project sessions passed isolated jobs, lock recovery, disconnected peers and native activation")
