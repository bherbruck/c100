"""Exercise independent clients, atomic publication and shared state."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

CC = Path(sys.argv[1] if len(sys.argv) > 1 else "build/c100").resolve()
BASE = "module m; i32 tick(i32 x){return x+1;} i32 answer(){return tick(39);}"


def exercise(src, native):
    name = f"test-{os.getpid()}"
    src.write_text(BASE)
    server = [CC, "serve", src, "--session", name, "--extend"] + (["--native"] if native else [])

    def client(*args, status=0):
        p = subprocess.run([CC, "client", name, *args], capture_output=True, timeout=20)
        assert p.returncode == status, (args, p.stderr, p.stdout)
        if not status:
            return json.loads(p.stdout)

    with subprocess.Popen(server, stdout=subprocess.PIPE) as proc:
        try:
            assert json.loads(proc.stdout.readline())["revision"] == 1
            assert subprocess.run(server, capture_output=True, timeout=5).returncode == 2
            # A client can disappear at any point. A packet with multiple
            # commands must never cause even the first action to execute.
            for payload in [b"", b"stop\nstatus", b"stop\0", b"stop " + b"x" * 17000, b"status"]:
                with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as raw:
                    raw.connect(f"\0c100.1.{os.geteuid()}.{name}")
                    if payload:
                        raw.sendall(payload)
            assert client("call", "answer")["value"] == 40
            handle = client("handle", "answer")["handle"]
            assert client("step", "tick")["value"] == 1
            src.write_text(BASE.replace("+1", "+3"))
            for command in (("reload", "1"), ("status",), ("handle", "answer"),
                            ("step", "tick"), ("call", "answer")):
                rejected = client(*command, "junk")
                assert not rejected["ok"] and rejected["error"] == "extra arguments", rejected
                assert rejected["revision"] == 1
            assert client("call", "answer")["value"] == 40
            with ThreadPoolExecutor(4) as threads:
                replies = list(threads.map(lambda _: client("reload", "1"), range(4)))
            assert sum(reply["ok"] for reply in replies) == 1, replies
            assert all(r["revision"] == 2 and (r["ok"] or r["error"] == "stale revision")
                       for r in replies)
            status = client("status")
            assert status["semantic_reused"] == 1 and status["semantic_checked"] == 1
            if native:
                assert status["native_emitted"] == 1
            assert client("call", handle)["value"] == 42
            assert client("step", "tick")["value"] == 4
            src.write_text("module m; " + "@" * 200)
            rejected = client("reload", "2")
            assert rejected["revision"] == 2 and not rejected["ok"] and rejected["diagnostics"]
            assert client("call", handle)["value"] == 42
            # Publication races on a new slot must preserve the old handle
            # and state, even across a previously rejected edit.
            src.write_text(BASE.replace("i32 tick", "i32 inc(i32 n){return n+4;} i32 tick")
                           .replace("return x+1;", "return inc(x);"))
            with ThreadPoolExecutor(4) as threads:
                replies = list(threads.map(lambda _: client("reload", "2"), range(4)))
            assert sum(x["ok"] for x in replies)==1 and all(x["revision"]==3 for x in replies)
            assert client("handle","inc")["handle"]=="@3"
            assert client("call",handle)["value"]==43 and client("step","tick")["value"]==8
            assert client("stop")["ok"]
            assert proc.wait(timeout=5) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
    client("status", status=2)


def socket_for(name):
    peer = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    peer.settimeout(8)
    peer.connect(f"\0c100.1.{os.geteuid()}.{name}")
    return peer


def read_reply(peer):
    chunks = []
    while True:
        packet = peer.recv(16384)
        assert packet, "peer lost a queued response"
        chunks.append(packet)
        if packet.endswith(b"\n"):
            return json.loads(b"".join(chunks))


def slow_peers(src):
    name = f"slow-{os.getpid()}"
    src.write_text(BASE)

    def client(*args, failure=False):
        p = subprocess.run([CC, "client", name, *args], capture_output=True, timeout=10)
        if failure:
            assert p.returncode == 2 and not p.stdout, (p.returncode, p.stdout[:200])
            return
        assert p.returncode == 0, (args, p.stderr)
        return json.loads(p.stdout)

    server = [CC, "serve", src, "--session", name]
    with subprocess.Popen(server, stdout=subprocess.PIPE) as proc:
        try:
            assert json.loads(proc.stdout.readline())["revision"] == 1
            # An idle connection stays usable while someone else issues a
            # request. Blocking on its recv would time it out first.
            with socket_for(name) as idle:
                assert client("status")["revision"] == 1
                idle.sendall(b"status")
                idle.shutdown(socket.SHUT_WR)
                assert read_reply(idle)["revision"] == 1

            # Leave a diagnostic much larger than a typical socket send
            # buffer unread. Publish another generation before draining the
            # old reply. The rejection must still describe the old snapshot.
            bad = "missing" + "x" * 900_000
            src.write_text(f"module m; i32 answer(){{return {bad};}}")
            with socket_for(name) as slow:
                slow.sendall(b"reload 1")
                assert slow.recv(1, socket.MSG_PEEK) == b"{"
                src.write_text(BASE.replace("+1", "+3"))
                assert client("reload", "1")["revision"] == 2
                earlier = read_reply(slow)
                assert earlier["revision"] == 1 and not earlier["ok"]
                assert bad in earlier["diagnostics"][0]["message"]
            assert client("call", "answer")["value"] == 42

            # Reject an oversized response without leaking an incomplete
            # JSON prefix or committing the rejected candidate.
            src.write_text(f"module m; i32 answer(){{return {bad}{bad};}}")
            client("reload", "2", failure=True)
            assert client("status")["revision"] == 2
            src.write_text(BASE.replace("+1", "+3"))

            # Concurrent successful steps update exactly one state, with
            # each value visible once in the replies.
            with ThreadPoolExecutor(6) as threads:
                states = list(threads.map(lambda _: client("step", "tick")["value"], range(12)))
            assert sorted(states) == list(range(3, 37, 3)), states
            with socket_for(name) as expired:
                assert expired.recv(1) == b""
            # Stop must close idle readers instead of waiting the full
            # receive timeout for each.
            with socket_for(name) as left, socket_for(name) as right:
                assert client("stop")["ok"]
                assert proc.wait(timeout=1) == 0
                assert not left.recv(1) and not right.recv(1)
        finally:
            if proc.poll() is None:
                proc.kill()


def incomplete_responses():
    # Simulate a same-user session that disconnects, exceeds a packet or
    # response limit, or supplies more than one line. Never print a prefix.
    name = f"short-{os.getpid()}"
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
        listener.bind(f"\0c100.1.{os.geteuid()}.{name}")
        listener.listen()
        listener.settimeout(5)
        for packets in ([b'{"ok":'], [b"{}\n{}\n"], [b"\0\n"], [b"x" * 16384 + b"\n"],
                        [b"x" * 16384] * 64):
            with subprocess.Popen([CC, "client", name, "status"], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) as proc:
                try:
                    conn, _ = listener.accept()
                    with conn:
                        conn.settimeout(5)
                        assert conn.recv(32) == b"status"
                        for packet in packets:
                            conn.sendall(packet)
                    out, err = proc.communicate(timeout=5)
                    assert proc.returncode == 2 and not out and b"incomplete" in err, (out[:100], err)
                finally:
                    if proc.poll() is None:
                        proc.kill()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        for native in (False, True):
            exercise(Path(tmp) / "shared file.c100", native)
        slow_peers(Path(tmp) / "queue.c100")
        incomplete_responses()
        for bad in ("", "bad/name", "a" * 65):
            assert subprocess.run([CC, "client", bad, "status"], capture_output=True,
                                  timeout=5).returncode == 2
    print("Shared sessions passed slow peers, packet and reply limits, atomic updates, rollback and shutdown")
