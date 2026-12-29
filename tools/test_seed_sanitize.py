"""Instrument a fresh translation of the C100 compiler and its host bridge."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from test_seed_async_expressions import FLOW as EXP_FLOW, TYPED as EXP_TYPED, HANDLES
from test_seed_aggregate_ownership import ARRAYS, IMMEDIATE, ORDER, PROJECTIONS, RECORDS
from test_seed_loan_captures import LOCAL, NAMED, NESTED
from test_seed_projected_loans import FIELDS, ORDER as LOAN_ORDER, SLICES, SLICE_ORDER
from test_seed_projected_views import RECORDS as VIEW_RECORDS, POINTERS, ORDER as VIEW_ORDER
from test_seed_ownership import ARENAS, FLOW, LOANS, OWNER_AGGREGATE, OWNER_CALLBACKS, TRANSFERS, TYPED
from test_seed_propagation import ERRORS as TRY_ERRORS, LOANS as TRY_LOANS, OWNERS as TRY_OWNERS
from test_seed_slice_captures import CALLBACKS, LOCAL as VIEWS, MATRIX, PARAMS, PROJECTED
from test_seed_tagged_ownership import IMMEDIATE as TAG_READS
from test_seed_tagged_ownership import BRANCHES as TAG_BRANCHES, FIELDS as TAG_FIELDS, OWNERS as TAG_OWNERS

ROOT = Path(__file__).resolve().parents[1]
ENV = dict(os.environ, ASAN_OPTIONS="detect_leaks=1", LSAN_OPTIONS="exitcode=96")


def run(*argv, cwd=ROOT, expected=0, timeout=60):
    result = subprocess.run(argv, cwd=cwd, capture_output=True, env=ENV, timeout=timeout)
    assert result.returncode == expected, (argv, result.returncode, result.stderr[:1000])
    assert b"Sanitizer" not in result.stderr and b"runtime error:" not in result.stderr, result.stderr
    return result.stdout


with tempfile.TemporaryDirectory(prefix="seed checks ", dir=ROOT/"build") as tmp:
    work = Path(tmp)
    src = work / "seed.c"
    (work / "build").mkdir()
    shutil.copytree(ROOT / "std", work / "std")
    compiler = work / "build/instrumented"
    args = ["emit-c", "compiler/seed.c100", "--host", "bootstrap/host.c"]
    src.write_bytes(run("build/stage3", *args))
    run(os.environ.get("CC", "cc"), "-std=c99", "-O1", "-g", "-D_XOPEN_SOURCE=700",
        "-DC100_HOST", "-fno-pie", "-no-pie", "-fno-omit-frame-pointer",
        "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
        "-include", "compiler/seed_rt.h", src, "bootstrap/host.c", "-o", compiler, timeout=240)
    assert run(compiler, *args) == src.read_bytes()
    # Exercise the generated programs too. The instrumented compiler
    # checks the sources and emits each translation without any backend.
    owner = work / "owner.c100"
    unit = work / "owner.c"
    app = work / "owner"
    examples = [(ROOT/f"examples/{name}.c100").read_text() for name in ("ownership", "regions")]
    for text in [*examples, TRANSFERS, FLOW, LOANS, ARENAS, TYPED, OWNER_CALLBACKS, OWNER_AGGREGATE,
                 ARRAYS, IMMEDIATE, ORDER, PROJECTIONS, RECORDS, FIELDS, LOAN_ORDER, SLICES, SLICE_ORDER,
                 VIEW_RECORDS, POINTERS, VIEW_ORDER, TAG_OWNERS, TAG_BRANCHES, TAG_FIELDS, TAG_READS,
                 TRY_OWNERS, TRY_LOANS, TRY_ERRORS, LOCAL, NAMED, NESTED,
                 CALLBACKS, VIEWS, MATRIX, PARAMS, PROJECTED]:
        owner.write_text(text)
        unit.write_bytes(run(compiler, "emit-c", owner))
        for opt in ("-O0", "-O2"):
            run(os.environ.get("CC", "cc"), "-std=c99", "-pedantic-errors", "-fstrict-aliasing", opt, "-fno-pie", "-no-pie",
                "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                "-include", "compiler/seed_rt.h", unit, "-o", app)
            run(app, expected=0 if text in examples else 42)
    # Instrument both sides of the task ABI. Exercise typed continuations,
    # cancellation, a padded union payload and unwinding with a live child.
    flags = ("-std=c99", "-fno-pie", "-fno-omit-frame-pointer",
             "-fsanitize=address,undefined", "-fno-sanitize-recover=all")
    cc = os.environ.get("CC", "cc")
    objects = [work / "task.o", work / "trap.o"]
    for obj in objects:
        run(cc, *flags, "-O1", "-c", f"runtime/{obj.stem}.c", "-o", obj)
    fault = work / "fault.c100"
    fault.write_text("module fault; async i32 child(){await yield_now();return 1/0;}"
                     "async i32 answer(){return await child();}")
    polls = []
    for i, program in enumerate((HANDLES, EXP_TYPED, EXP_FLOW)):
        path = work / f"expressions{i}.c100"
        path.write_text(program)
        polls.append((path, "answer", "", 42))
    for source, entry, data, status in [
        *polls,
        ("examples/async.c100", "answer", "", 42),
        ("examples/cancel.c100", "race", "2a", 42),
        ("examples/stream.c100", "packet", "02ff00", 2),
        ("examples/packets.c100", "example", "034331300100", 4),
        (fault, "answer", "", 101),
    ]:
        unit.write_bytes(run(compiler, "emit-c", source, "--async", entry, "--input-hex", data))
        for opt in ("-O0", "-O2"):
            run(cc, *flags, opt, "-no-pie", "-DC100_ASYNC", "-iquote", "runtime",
                "-include", "compiler/seed_rt.h", unit, *objects, "-o", app)
            run(app, expected=status)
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
    module.write_bytes(b" "*(4*1024*1024))
    run(compiler, "check", "main.c100", cwd=work, expected=2)
print("Sanitized self-host translation, async tasks, imports, rejection and size limits passed")
