"""Instrument a fresh translation of the C100 compiler and its host bridge."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from test_seed_ownership import ARENAS, FLOW, LOANS, TRANSFERS

ROOT = Path(__file__).resolve().parents[1]
ENV = dict(os.environ, ASAN_OPTIONS="detect_leaks=1", LSAN_OPTIONS="exitcode=96")


def run(*argv, cwd=ROOT, expected=0):
    result = subprocess.run(argv, cwd=cwd, capture_output=True, env=ENV, timeout=60)
    assert result.returncode == expected, (argv, result.returncode, result.stderr[:1000])
    assert b"Sanitizer" not in result.stderr and b"runtime error:" not in result.stderr, result.stderr
    return result.stdout


with tempfile.TemporaryDirectory(prefix="seed checks ", dir=ROOT/"build") as tmp:
    work = Path(tmp)
    src = work / "seed.c"
    compiler = work / "instrumented"
    args = ["emit-c", "compiler/seed.c100", "--host", "bootstrap/host.c"]
    src.write_bytes(run("build/stage3", *args))
    run(os.environ.get("CC", "cc"), "-std=c99", "-O1", "-g", "-D_XOPEN_SOURCE=700",
        "-DC100_HOST", "-fno-pie", "-no-pie", "-fno-omit-frame-pointer",
        "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
        "-include", "compiler/seed_rt.h", src, "bootstrap/host.c", "-o", compiler)
    assert run(compiler, *args) == src.read_bytes()
    # Exercise the generated programs too. The instrumented compiler
    # checks the sources and emits each translation without any backend.
    owner = work / "owner.c100"
    unit = work / "owner.c"
    app = work / "owner"
    examples = [(ROOT/f"examples/{name}.c100").read_text() for name in ("ownership", "regions")]
    for text in [*examples, TRANSFERS, FLOW, LOANS, ARENAS]:
        owner.write_text(text)
        unit.write_bytes(run(compiler, "emit-c", owner))
        for opt in ("-O0", "-O2"):
            run(os.environ.get("CC", "cc"), "-std=c99", opt, "-fno-pie", "-no-pie",
                "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                "-include", "compiler/seed_rt.h", unit, "-o", app)
            run(app, expected=0 if text in examples else 42)
    # A basename with no parent used to leak its strdup buffer.
    report = run(compiler, "check", "main.c100", "--json", cwd=ROOT/"examples/project")
    assert json.loads(report)["ok"]
    module = work/"values.c100"
    module.write_text("module values; pub const i32 X=42;")
    (work/"main.c100").write_text("module app;import values;i32 main(){return values.X;}")
    run(compiler, "build", "main.c100", "-o", "values.c100", cwd=work, expected=2)
    assert module.read_text() == "module values; pub const i32 X=42;"
    run(compiler, "lock", "main.c100", "-o", "project.lock", cwd=work)
    run(compiler, "check", "main.c100", "--locked", "project.lock", cwd=work)
    module.write_text(module.read_text() + " ")
    bad = run(compiler, "check", "main.c100", "--json", "--locked", "project.lock", cwd=work, expected=1)
    assert json.loads(bad)["diagnostics"][0]["code"] == "E0304"
    module.write_bytes(b"module values;\xff")
    bad = run(compiler, "check", "main.c100", "--json", cwd=work, expected=1)
    assert json.loads(bad)["diagnostics"][0]["code"]=="E0001"
    module.write_bytes(b" "*(2*1024*1024))
    run(compiler, "check", "main.c100", cwd=work, expected=2)
print("Sanitized self-host translation, basename imports, rejection and size limits passed")
