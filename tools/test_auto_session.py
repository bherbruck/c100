"""Watched shared sessions, proof gates, pinned tasks and stale native work."""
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

from test_live_certificate import BASE, UPDATE, CC, issue, run
from test_session import read_reply, socket_for


def save(path, body):
    staged = path.with_suffix(".new")
    staged.write_text(body)
    staged.replace(path)


@contextmanager
def session(*args, cc=CC, env=None):
    name = f"auto-{os.getpid()}"
    cmd = [cc, "serve", src, "--session", name, "--watch", *args]

    def call(command):
        with socket_for(name) as peer:
            peer.sendall(command.encode())
            return read_reply(peer)

    with subprocess.Popen(cmd, stdout=subprocess.PIPE, env=env) as proc:
        try:
            assert select.select([proc.stdout], [], [], 15)[0], cmd
            first = json.loads(proc.stdout.readline())
            assert first["ok"] and first["revision"] == 1, first
            assert first["watch"] == {"attempt": 1, "state": "active"}
            assert call("update") == first
            yield call
            assert call("stop")["ok"]
            assert proc.wait(timeout=10) == 0 and not proc.stdout.read(1)
        finally:
            if proc.poll() is None:
                proc.kill()


def wait(call, attempt, state="active", error=None):
    deadline = time.monotonic()+20
    while time.monotonic() < deadline:
        update = call("update")
        info = update["watch"]
        if info["attempt"] >= attempt and info["state"] == state:
            assert update.get("error") == error and update["ok"] == (error is None), update
            return update
        time.sleep(.005)
    raise AssertionError((attempt, state, update))


def simple(opts):
    save(src, BASE)
    with session("--extend", *opts) as call:
        slot = call("handle tick")["handle"]
        assert call("step tick")["value"] == 1
        for cmd in ["prepare 1", "discard 1", "commit 1", "reload 1"]:
            assert call(cmd)["error"] == "automatic publication enabled"
        save(src, "module sample;/*")
        failed = wait(call, 2, "rejected", "rejected")
        assert failed["diagnostics"] and failed["revision"] == 1
        assert call("status")["ok"] and call("call "+slot+" 10")["value"] == 11
        save(src, UPDATE)
        result = wait(call, 3)
        assert result["revision"] == 2 and call("step tick")["value"] == 5
        if opts:
            assert result["native_emitted"] == 2
        save(src, BASE.replace("i32 tick", "i32 extra(){return 7;} i32 tick"))
        assert wait(call, 4)["revision"] == 3
        assert call("call extra")["value"] == 7
        assert call("call "+slot+" 10")["value"] == 11
        save(src, BASE.replace("i32 tick", "u32 tick").replace("return n+1;", "return 1;"))
        assert wait(call, 5, "rejected", "incompatible interface, restart required")["revision"] == 3


def proofs(opts):
    save(src, BASE)
    with session("--derive-cert", "midpoint", *opts) as call:
        slot = call("handle midpoint")["handle"]
        value = f"call {slot} 40 46"
        save(src, BASE.replace("a + (b - a) / 2", "a"))
        failed = wait(call, 2, "rejected", "certificate rejected")
        assert failed["failedCertificate"] == "midpoint" and call(value)["value"] == 43
        save(src, UPDATE)
        result = wait(call, 3)
        assert result["revision"] == 2 and result["activeCertificate"]["evidence"] == "derived"
        assert call(value)["value"] == 42
        # A burst may coalesce. The last revision must win even when
        # intervening saves cancel jobs or race native installation.
        for n in range(20, 60):
            save(src, BASE.replace("n+1", f"n+{n}"))
        deadline = time.monotonic()+20
        while call("call tick 1").get("value") != 60:
            assert time.monotonic() < deadline, call("update")
            time.sleep(.01)
        assert call(value)["value"] == 43 and call("handle midpoint")["handle"] == slot

    save(src, BASE)
    original = issue(src, cert)
    with session("--require-cert", "midpoint", cert, *opts) as call:
        save(src, UPDATE)
        assert wait(call, 2, "rejected", "certificate rejected")["revision"] == 1
        issue(src, cert)
        assert wait(call, 3)["revision"] == 2
        cert.unlink()
        assert wait(call, 4, "rejected", "certificate tool failure")["revision"] == 2
        save(src, BASE)
        assert wait(call, 5, "rejected", "certificate tool failure")["revision"] == 2
        save(cert, original.decode())
        assert wait(call, 6)["revision"] == 3
        assert call("call tick 1")["value"] == 2


def imports():
    dep = root/"helper.c100"
    save(dep, "module helper;pub i32 number(){return 3;}")
    save(src, BASE.replace("module sample;", "module sample; import helper;")
                  .replace("n+1", "n+helper.number()"))
    lock = root/"project.lock"
    run("lock", src, "-o", lock)
    with session("--locked", lock, "--derive-cert", "midpoint") as call:
        dep.unlink()
        assert wait(call, 2, "rejected", "rejected")["revision"] == 1
        save(dep, "module helper;pub i32 number(){return 8;}")
        assert wait(call, 3, "rejected", "rejected")["diagnostics"][0]["code"] == "E0304"
        assert call("call tick 1")["value"] == 4
        run("lock", src, "-o", lock)
        assert wait(call, 4)["revision"] == 2
        assert call("call tick 1")["value"] == 9


def pin(opts):
    task = "async i32 slow(){await yield_now();return tick(1);}"
    save(src, BASE + task)
    with session("--derive-cert", "midpoint", *opts) as call:
        handle = call("handle slow")["handle"]
        assert call("start " + handle)["pending"]
        assert call("poll")["pending"]
        save(src, UPDATE + task)
        assert wait(call, 1, "queued")["revision"] == 1
        assert call("call tick 1")["value"] == 2
        assert call("drain")["value"] == 2
        update = wait(call, 2)
        assert update["revision"] == 2
        if opts:
            assert update["native_emitted"] == 2 and not update["native_full"], update
        assert call("start " + handle)["pending"]
        assert call("drain")["value"] == 5
        assert call("call tick 1")["value"] == 5


def installed():
    driver = root/"copy/build/c100"
    source = root/"copy/tools/derive.c100"
    driver.parent.mkdir(parents=True)
    source.parent.mkdir()
    shutil.copy2(CC, driver)
    for n in ("cert.c100", "derive.c100"):
        shutil.copy2(CC.parents[1]/"tools"/n, source.parent)
    save(src, BASE)
    with session("--derive-cert", "midpoint", cc=driver, env=dict(os.environ, PATH="")) as call:
        original = source.read_text()
        save(source, original.replace("io_offer(4, 1, 1, 1)", "io_offer(4, 1, 1, 0)"))
        wait(call, 2, "rejected", "certificate rejected")
        assert call("call midpoint 40 46")["value"] == 43
        save(source, original)
        assert wait(call, 3)["revision"] == 2


def race():
    # Replace the root with invalid code after native generation starts.
    # A stale generated patch must never become observable.
    save(src, BASE)
    wrapper, mark = root/"wrap", root/"mark"
    wrapper.write_text('#!/bin/sh\nset -eu\nif test -f "$MARK"; then echo "/*" > "$SRC"; fi\n'
                       'exec "$CLANG" "$@"\n')
    wrapper.chmod(0o700)
    env = dict(os.environ, C100_CLANG=str(wrapper), SRC=str(src), MARK=str(mark),
               CLANG=os.environ.get("C100_CLANG", "clang"))
    for policy in ([], ["--derive-cert", "midpoint"]):
        with session("--native", *policy, env=env) as call:
            mark.touch()
            save(src, UPDATE)
            # A completed proof must wake an idle session without a
            # client having to poll or explicitly commit the candidate.
            deadline = time.monotonic()+15
            while not src.read_text().startswith("/*"):
                assert time.monotonic() < deadline, "idle server did not advance"
                time.sleep(.01)
            assert wait(call, 3, "rejected", "rejected")["revision"] == 1
            assert call("call tick 0")["value"] == 1
            mark.unlink()
            save(src, UPDATE)
            assert wait(call, 4)["revision"] == 2
            assert call("call tick 0")["value"] == 4
        save(src, BASE)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="watch session ") as folder:
        root = Path(folder)
        src, cert = root/"sample.c100", root/"claim"
        if len(sys.argv) == 3:
            opts = ["--native", "--llvm-lib", str(Path(sys.argv[2]).resolve(strict=True))]
            simple(opts)
            proofs(opts)
            pin(opts)
        else:
            save(src, BASE)
            run("serve", src, "--watch", "--session", "invalid", "--watch", status=2)
            run("live", src, "--watch", status=2)
            for opts in ([], ["--native"]):
                simple(opts)
                proofs(opts)
                pin(opts)
            imports()
            installed()
            race()
    print("Watched sessions passed publication, saved handles, errors, proof gating and repair")
