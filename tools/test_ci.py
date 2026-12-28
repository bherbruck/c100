"""Check the C100 validation plan without relying on host build tools."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv)>1 else ROOT/"build/c100").resolve()
PLAN = (ROOT/"tools/ci.c100").read_text()
EXPECTED = """manifest rebuild incremental instrument sanitize bootstrap
rounding-c100 rounding-stage1 rounding-stage2 rounding-stage3 acceptance
examples fuzz issue replay distribution reproduce""".split()


def run(*args, cwd=None, status=0):
    proc = subprocess.run([binary,"ci",*args], cwd=cwd or work, capture_output=True,
                          text=True, env=dict(os.environ,PATH=""), timeout=45)
    assert proc.returncode == status,(args,proc.returncode,proc.stdout[:300],proc.stderr[:300])
    return proc


with tempfile.TemporaryDirectory(prefix="ci checks ") as folder:
    work=Path(folder)
    build=work/"build"
    build.mkdir()
    binary=build/"c100"
    shutil.copy2(CC,binary)
    planner=work/"tools/ci.c100"
    planner.parent.mkdir()
    planner.write_text(PLAN)
    assert run("--plan").stdout.splitlines()==EXPECTED
    run("--plan",cwd=build,status=2)
    run("--plan","--plan",status=2)
    run("--host",status=2)
    for bad in [
        PLAN.replace("stage <= 3","stage <= 2"),
        PLAN.replace("io_enqueue(ACCEPT)", "io_enqueue(REPLAY)"),
        PLAN.replace("io_enqueue(EXAMPLES)", "io_enqueue(FUZZ)"),
        PLAN.replace("io_enqueue(REPRODUCE)", "io_enqueue(17)"),
        PLAN.replace("io_enqueue(REPRODUCE)", "0"),
        PLAN.replace("return io_enqueue(REPRODUCE);",
                     "io_enqueue(REPRODUCE); io_enqueue(-1); return 0;"),
    ]:
        assert bad != PLAN
        planner.write_text(bad)
        assert "invalid or incomplete" in run(status=2).stderr
        assert not run("--plan",status=2).stdout
    planner.write_text(PLAN)
    # A missing manifest tool must fail at the first job with no compiler,
    # stage, certificate, or temporary directory left behind.
    failed=run(status=2)
    assert "[1/17] manifest" in failed.stderr and "[2/17]" not in failed.stderr
    assert list(build.iterdir())==[binary]
print("C100 CI plan, prerequisites, rejected jobs and failure cleanup passed")
