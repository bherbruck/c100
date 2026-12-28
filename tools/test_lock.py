"""Canonical, offline import locks and last-good behavior with live updates."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile

CC = Path(sys.argv[1] if len(sys.argv) > 1 else "build/c100").resolve()
ROOT = """module app;
import lib.a;
import lib.b;
import std.math;
i32 answer(){return math.clamp(a.fetch()+b.fetch(),0,100);}
i32 main(){return answer()-42;}
"""
DEP = "module shared;\r\n// α 🚀\r\npub i32 read(){return 21;}"
OFFLINE = dict(os.environ, PATH="", C100_CLANG="/absent/compiler")


def run(*args, status=0, env=None):
    p = subprocess.run([CC, *args], capture_output=True, env=env, timeout=20)
    assert p.returncode == status, (args, p.returncode, p.stdout[:500], p.stderr[:500])
    return p.stdout


def write(path, data):
    temp = path.with_suffix(".new")
    temp.write_bytes(data)
    temp.replace(path)


def live(native):
    args = ["--native"] if native else []
    with subprocess.Popen([CC, "live", main, *locked, *args], text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        def request(line):
            print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())
        try:
            assert json.loads(proc.stdout.readline())["revision"] == 1
            handle = request("handle answer")["handle"]
            dep.write_text(DEP.replace("21", "20"))
            result = request("reload 1")
            assert not result["ok"] and result["diagnostics"][0]["code"] == "E0304", result
            assert request("call " + handle)["value"] == 42
            run("lock", main, "-o", lock, env=OFFLINE)
            assert request("reload 1")["revision"] == 2
            assert request("call " + handle)["value"] == 40
            dep.write_text(DEP)
            write(lock, snapshot)
        finally:
            proc.stdin.close()
            proc.wait(timeout=10)


def watch():
    with subprocess.Popen([CC, "watch", main, *locked, "--call", "answer"],
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, bufsize=0) as proc:
        def read():
            assert select.select([proc.stdout], [], [], 10)[0]
            return json.loads(proc.stdout.readline())
        try:
            assert read()["revision"] == 1 and read()["value"] == 42
            write(lock, snapshot + b"x")
            r = read()
            assert not r["ok"] and r["revision"] == 1 and r["diagnostics"][0]["code"] == "E0304", r
            write(lock, snapshot)
            assert read()["revision"] == 2 and read()["value"] == 42
        finally:
            proc.terminate()
            proc.wait(timeout=10)


with tempfile.TemporaryDirectory(prefix="locked project ") as folder:
    base = Path(folder)
    project = base / "project"
    (project / "lib").mkdir(parents=True)
    main, dep = project / "main.c100", project / "shared.c100"
    main.write_text(ROOT)
    dep.write_text(DEP)
    for side in "ab":
        (project / "lib" / (side+".c100")).write_text(
            f"module lib.{side};import shared;pub i32 fetch(){{return shared.read();}}")
    lock, out = base / "app.lock", base / "app"
    locked = ["--locked", lock]
    run("check", main, *locked, status=2)
    run("lock", main, "-o", lock, env=OFFLINE)
    snapshot = lock.read_bytes()
    assert snapshot.startswith(b"C100-lock 1 ")
    assert snapshot.count(DEP.encode()) == 1 and Path("std/math.c100").read_bytes() in snapshot
    assert ROOT.encode() not in snapshot and os.fsencode(base) not in snapshot
    clone = base / "clone"
    shutil.copytree(project, clone)
    run("lock", clone/"main.c100", "-o", base/"other")
    assert (base/"other").read_bytes() == snapshot
    run("run", clone/"main.c100", *locked, env=OFFLINE)
    outside = base / "outside.c100"
    outside.write_text(ROOT)
    run("run", outside, "--root", project, *locked, env=OFFLINE)
    for verb in ("check", "prove", "doc", "index", "ir", "llvm", "status", "test"):
        run(verb, main, *locked, env=OFFLINE)
    assert run("eval", main, "answer", *locked, env=OFFLINE).strip() == b"42"
    # Execute a witness and an async schedule against their own locked graphs.
    other, witness = base/"trace.lock", base/"trace"
    bad = "examples/faulty_midpoint.c100"
    run("lock", bad, "-o", other)
    run("fuzz", bad, "midpoint", "--locked", other, "--save", witness, status=1)
    run("replay", bad, witness, "--locked", other)
    run("fuzz", bad, "midpoint", "--locked", other, "--save", other, status=2)
    task = "examples/async.c100"
    run("lock", task, "-o", other)
    run("schedule", task, "answer", "--locked", other)
    run("schedule", task, "answer", "--locked", other, "--save", other, status=2)
    for args in (("eval", main, "answer"), ("schedule", task, "answer"),
                 ("fuzz", bad, "midpoint"), ("replay", bad, witness)):
        run(*args, "--locked", other if args[0]=="eval" else lock, status=1)
    main.write_text(ROOT+"// work in progress\n")
    run("run", main, *locked, env=OFFLINE)
    for changed in [ROOT.replace("module app", "module changed"),
                    ROOT.replace("lib.a;\nimport lib.b;", "lib.b;\nimport lib.a;"),
                    ROOT.replace("import lib.a;", "import shared;import lib.a;")]:
        main.write_text(changed)
        run("check", main, *locked, status=1)
    main.write_text(ROOT)
    for invalid in (b"", snapshot[:-1], snapshot+b"\0", snapshot.replace(b"ABI=", b"abi="),
                    snapshot.replace(b"effects=", b"mangled="), snapshot.replace(b"21", b"22")):
        assert invalid != snapshot
        write(lock, invalid)
        r = json.loads(run("check", main, *locked, "--json", status=1))
        assert not r["ok"] and r["diagnostics"][0]["code"] == "E0304"
    write(lock, snapshot)
    for path in [main, dep, project]:
        run("lock", main, "-o", path, status=2)
    assert main.read_text() == ROOT and dep.read_bytes() == DEP.encode()
    alias = base/"link"
    alias.symlink_to(lock)
    fifo = base/"fifo"
    os.mkfifo(fifo)
    for path in (fifo, alias, base):
        run("lock", main, "-o", path, status=2)
        run("run", main, "--locked", path, status=2)
    run("build", main, "-o", str(base)+"/./app.lock", *locked, status=2)
    assert lock.read_bytes() == snapshot
    for args in [("lock", main), ("lock", main, *locked, "-o", lock),
                 ("run", main, *locked, *locked), ("tokens", main, *locked),
                 ("build", main, "-o", out, "--host", "bootstrap/host.c", *locked)]:
        run(*args, status=2)
    build = ["build", main, "-o", out, "--cache", base/"cache", *locked]
    run(*build)
    good = out.read_bytes()
    run(*build)
    assert out.read_bytes() == good
    dep.write_text(DEP+"\n")
    run(*build, status=1, env=OFFLINE)
    assert out.read_bytes() == good
    dep.write_text(DEP.replace("21", "bad"))
    run("lock", main, "-o", lock, status=1)
    assert lock.read_bytes() == snapshot
    dep.write_text(DEP)
    # Readers see full snapshots even during independent concurrent refreshes.
    def job(i):
        if i % 2:
            run("check", main, *locked, env=OFFLINE)
        else:
            run("lock", main, "-o", lock, env=OFFLINE)
        assert lock.read_bytes() == snapshot
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(job, range(16)))
    assert not list(base.glob("*.tmp.*"))
    live(False)
    live(True)
    watch()

print("Offline import locks, atomic refresh, cache rejection, live rollback and watch recovery passed")
