"""Required evidence gates each publication in live, watch and shared sessions."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile

CC = Path(sys.argv[1] if len(sys.argv) > 1 else "build/c100").resolve()
BASE = """module sample;
#pure u32 midpoint(u32 a,u32 b)
    #requires(a <= b)
    #ensures(a <= result && result <= b) {
    return a + (b - a) / 2;
}
i32 tick(i32 n){return n+1;}
"""
UPDATE = BASE.replace("/ 2", "/ 3").replace("n+1", "n+4")
REJECTED = "certificate rejected"
IO_ERROR = "certificate tool failure"


def run(*args, status=0, env=None):
    p = subprocess.run([CC, *args], input=b"", capture_output=True, env=env, timeout=20)
    assert p.returncode == status, (args, p.returncode, p.stdout[:500], p.stderr[:500])
    return p.stdout


def issue(source, artifact):
    result = json.loads(run("prove", source, "--certify", "midpoint", "-o", artifact, "--json",
                            env=dict(os.environ, PATH="")))
    assert result["certificate"] == "checked"
    return artifact.read_bytes()


def expect(reply, revision, error=None):
    assert reply["revision"] == revision and reply["ok"] == (error is None), reply
    assert reply.get("error") == error, reply
    if revision:
        assert reply["activeCertificate"] == {
            "revision": revision, "scope": "typed-ast", "function": "midpoint", "status": "checked"}
    else:
        assert "activeCertificate" not in reply
    return reply


@contextmanager
def start(*args, env=None, cc=CC):
    with subprocess.Popen([cc, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          bufsize=0, env=env) as p:
        def read(command=None):
            if command:
                p.stdin.write(command.encode() + b"\n")
            assert select.select([p.stdout], [], [], 15)[0], (args, command)
            raw = p.stdout.readline()
            assert raw, (args, p.poll())
            return json.loads(raw)
        try:
            yield p, read
        finally:
            if p.poll() is None:
                p.terminate()
                p.wait(timeout=10)


def instrument(directory):
    script = directory / "record calls"
    log = directory / "clang.log"
    script.write_text('#!/bin/sh\necho compiled >> "$LOG"\nexec "$REAL_CLANG" "$@"\n')
    script.chmod(0o700)
    env = dict(os.environ, C100_CLANG=str(script), LOG=str(log),
               REAL_CLANG=os.environ.get("C100_CLANG", "clang"))
    return env, log


def explicit(source, artifact, flags, native):
    source.write_text(BASE)
    original = issue(source, artifact)
    env, log = instrument(source.parent)
    args = ["live", source, *flags]
    if native:
        args.append("--native")
    else:
        env["PATH"] = ""
    with start(*args, env=env) as (p, read):
        expect(read(), 1)
        assert log.exists() == native
        calls = log.read_bytes() if native else None
        handle = read("handle midpoint")["handle"]
        assert read("step tick")["value"] == 1
        assert read("call " + handle + " 40 46")["value"] == 43
        # Unchanged code still requires fresh evidence, including the
        # comment-only edits that permit complete body reuse.
        source.write_text("// shifted\n" + BASE)
        artifact.write_bytes(original + b"!")
        expect(read("reload 1"), 1, REJECTED)
        assert artifact.read_bytes() == original + b"!"
        artifact.write_bytes(original)
        expect(read("reload 1"), 2)
        assert artifact.read_bytes() == original
        artifact.unlink()
        expect(read("reload 1"), 2, "stale revision")
        expect(read("reload 2"), 2, IO_ERROR)
        expect(read("status"), 2)
        assert not artifact.exists()
        source.write_text(UPDATE)
        artifact.write_bytes(original)
        expect(read("reload 2"), 2, REJECTED)
        assert artifact.read_bytes() == original
        assert read("call " + handle + " 40 46")["value"] == 43
        # Failed attempts preserved both the old code and scalar state.
        assert read("step tick")["value"] == 2
        changed = issue(source, artifact)
        assert changed != original
        corrupt = changed.replace(b"lin 4 1 1 1", b"lin 4 1 1 2", 1)
        assert corrupt != changed
        artifact.write_bytes(corrupt)
        expect(read("reload 2"), 2, REJECTED)
        assert artifact.read_bytes() == corrupt
        if native:
            assert log.read_bytes() == calls, "compiled a rejected native candidate"
        artifact.write_bytes(changed)
        expect(read("reload 2"), 3)
        assert read("call " + handle + " 40 46")["value"] == 42
        assert read("step tick")["value"] == 6
        if native:
            assert log.read_bytes() != calls
        # An unrelated mandatory failure cannot be authorized by evidence.
        source.write_text(UPDATE.replace("return n+4;", "#prove(false);return n+4;"))
        failure = expect(read("reload 3"), 3, "rejected")
        assert failure["diagnostics"][0]["code"] == "E0701"
        assert read("step tick")["value"] == 10
        p.stdin.write(b"quit\n")
        assert p.wait(timeout=10) == 0
    if native:
        log.unlink()


def watch(source, artifact, flags):
    source.write_text(BASE)
    artifact.unlink(missing_ok=True)
    with start("watch", source, *flags, "--step", "tick") as (p, read):
        expect(read(), 0, IO_ERROR)
        original = issue(source, artifact)
        expect(read(), 1)
        assert read()["value"] == 1
        artifact.write_bytes(original + b"tampered")
        expect(read(), 1, REJECTED)
        assert not select.select([p.stdout], [], [], 0.1)[0]
        artifact.unlink()
        expect(read(), 1, IO_ERROR)
        source.write_text(UPDATE)
        expect(read(), 1, IO_ERROR)
        issue(source, artifact)
        expect(read(), 2)
        assert read()["value"] == 5


def shared(source, artifact, flags):
    name = f"cert-{os.getpid()}"

    def client(*words):
        return json.loads(run("client", name, *words))

    source.write_text(BASE)
    issue(source, artifact)
    with start("serve", source, "--session", name, *flags) as (p, read):
        expect(read(), 1)
        source.write_text(UPDATE)
        expect(client("reload", "1"), 1, REJECTED)
        expect(client("status"), 1)
        assert client("call", "midpoint", "40", "46")["value"] == 43
        issue(source, artifact)
        expect(client("reload", "1"), 2)
        expect(client("reload", "1"), 2, "stale revision")
        assert client("call", "midpoint", "40", "46")["value"] == 42
        expect(client("stop"), 2)
        assert p.wait(timeout=10) == 0


def startup(source, artifact, flags):
    source.write_text(BASE)
    assert "activeCertificate" not in json.loads(run("live", source))
    env, log = instrument(source.parent)
    for cmd in [["live", source], ["serve", source, "--session", f"fail-{os.getpid()}"]]:
        artifact.unlink(missing_ok=True)
        expect(json.loads(run(*cmd, *flags, "--native", env=env, status=2)), 0, IO_ERROR)
        artifact.write_bytes(b"invalid")
        expect(json.loads(run(*cmd, *flags, "--native", env=env, status=1)), 0, REJECTED)
        assert not log.exists()
    issue(source, artifact)
    expect(json.loads(run("live", source, "--require-cert", "tick", artifact, status=1)), 0, REJECTED)
    for tail in (["--require-cert"], ["--require-cert", "midpoint"],
                 ["--require-cert", "", artifact], ["--require-cert", "midpoint", ""],
                 ["--require-cert", "midpoint", "--native"], [*flags, *flags]):
        run("live", source, *tail, status=2)
    run("watch", source, "--call", "midpoint", "40", "46", *flags, status=2)
    run("ir", source, *flags, status=2)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="live certificate ") as tmp:
        src = Path(tmp) / "program.c100"
        proof = Path(tmp) / "active proof"
        options = ["--require-cert", "midpoint", proof]
        startup(src, proof, options)
        for enabled in (False, True):
            explicit(src, proof, options, enabled)
        watch(src, proof, options)
        shared(src, proof, options)

    print("Required replay passed startup, rollback, native ordering, watch recovery and shared sessions")
