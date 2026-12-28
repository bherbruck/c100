"""Exercise the standalone stage-zero launcher in a source-only checkout."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = ("runtime.o", "host.o", "shared.o", "task.o", "c100")


def run(cwd, env, *cmd, status=0):
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=120)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:1000])
    return p


def snapshot(build):
    return {f: ((build / f).stat().st_ino, (build / f).read_bytes()) for f in OUTPUTS}


with tempfile.TemporaryDirectory(prefix="c100 bootstrap ") as tmp:
    root = Path(tmp) / "clean source $1"
    root.mkdir()
    tools = Path(tmp) / "host tools"
    tools.mkdir()
    # No Make, Python, Clang backend or prebuilt C100 files in the test PATH.
    for name in ("sh", "cc", "as", "ld", "mkdir", "mv", "rm", "rmdir"):
        (tools / name).symlink_to(shutil.which(name))
    env = dict(os.environ, PATH=str(tools), LC_ALL="C")
    env.pop("CC", None)
    for folder in ("bootstrap", "runtime", "std", "examples"):
        shutil.copytree(ROOT / folder, root / folder)
    (root / "tools").mkdir()
    for name in ("format", "doc", "accept", "discover", "schedule", "mcp", "lsp"):
        shutil.copyfile(ROOT / f"tools/{name}.c100", root / f"tools/{name}.c100")
    shutil.copytree(ROOT / "tests", root / "tests")
    for name in ("midpoint", "async"):
        shutil.copyfile(ROOT / f"examples/{name}.c100", root / f"{name}.c100")
    (root / "bootstrap/host.c").write_text("#error host bridge must be excluded\n")
    (root / "bootstrap/name with spaces.c").write_text("int extra_translation_unit;\n")
    launcher = ("sh", "bootstrap/stage0.sh")
    run(root, env, *launcher)
    build = root / "build"
    assert set(p.name for p in build.iterdir()) == set(OUTPUTS)
    before = snapshot(build)
    assert all(data for _, data in before.values())
    run(root, env, "build/c100", "check", "midpoint.c100")
    run(root, env, "build/c100", "test", "midpoint.c100")
    initialize = b'{"jsonrpc":"2.0","id":1,"method":"initialize"}'
    frame = b"Content-Length: %d\r\n\r\n" % len(initialize) + initialize
    response = subprocess.check_output(["build/c100","lsp"],cwd=root,env=env,input=frame,timeout=10)
    assert b'"positionEncoding":"utf-16"' in response
    run(root, env, "build/c100", "status", "midpoint.c100")
    run(root, env, "build/c100", "test", "--lint")
    assert "std.math" in run(root, env, "build/c100", "status").stdout
    assert "std.slice.is_empty" in run(root, env, "build/c100", "search", "empty slice").stdout
    run(root, env, "build/c100", "schedule", "async.c100", "answer", "--save", "trace.json")
    run(root, env, "build/c100", "schedule", "async.c100", "answer", "--replay", "trace.json")
    assert "## midpoint" in run(root, env, "build/c100", "doc", "midpoint.c100").stdout
    formatted = run(root, env, "build/c100", "fmt", "tools/format.c100")
    assert formatted.stdout == (root / "tools/format.c100").read_text()
    result = run(root, env, "build/c100", "eval", "midpoint.c100", "midpoint", "40", "44")
    assert result.stdout.strip() == "42"
    run(root, env, "build/c100", "run", "async.c100", "--async", "answer", status=42)

    # A real compiler error after building the runtime must preserve the entire
    # previous toolchain. Use an explicit CC path containing spaces this time.
    marker = build / "user file"
    marker.write_text("keep")
    compiler = tools / "C compiler"
    compiler.symlink_to(tools / "cc")
    main = root / "bootstrap/main.c"
    main.write_text("#error simulated_late_failure\n")
    failed = run(root, dict(env, CC=str(compiler)), *launcher, status=1)
    assert "simulated_late_failure" in failed.stderr, failed.stderr
    assert snapshot(build) == before

    # A tool returning success without writing output also fails safely.
    fake = tools / "silent compiler"
    fake.write_text("#!/bin/sh\nexit 0\n")
    fake.chmod(0o755)
    failed = run(root, dict(env, CC=str(fake)), *launcher, status=1)
    assert "compiler did not produce" in failed.stderr
    assert snapshot(build) == before and marker.read_text() == "keep"
    assert not list(build.glob(".stage0.*"))
    run(root, env, "build/c100", "run", "midpoint.c100")
print("Source-only stage zero, spaced paths, interpreter and failed rebuild safety passed")
