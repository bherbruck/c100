"""Project proof reporting uses one offline entry graph and the pinned inputs."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("compiler", nargs="?", type=Path, default=ROOT / "build/c100")
parser.add_argument("--standalone", action="store_true")
opts = parser.parse_args()
CC = opts.compiler.resolve(strict=True)


def run(*args, status=0):
    # The installed lock publisher and JSON file inventory use filesystem
    # utilities. Neither entry proofs nor the hosted driver need any PATH.
    staging = args[0] == "lock" or (args[1] != "--project" and "--json" in args)
    path = str(utilities) if installed and staging else ""
    p = subprocess.run([CC,*args], cwd=temp, text=True, capture_output=True,
                       env=dict(os.environ, PATH=path), timeout=45)
    assert p.returncode==status, (args,p.returncode,p.stdout[:400],p.stderr[:400])
    return p.stdout


def report(*args, status=0):
    data = json.loads(run(*args,"--json",status=status))
    assert data["ok"] == (status==0),data
    return data


with tempfile.TemporaryDirectory(prefix="proof planner ") as temp:
    with CC.open("rb") as executable:
        installed = executable.read(10) == b"#!/bin/sh\n" and all(
            CC.with_name(name).is_file() for name in ("c100-plan", "c100-ir"))
    if opts.standalone:
        assert installed, CC
    utilities = Path(temp)/"file utilities"
    if installed:
        utilities.mkdir()
        for name in ("mktemp", "mkdir", "cp", "cmp", "cat", "mv", "rm"):
            (utilities/name).symlink_to(shutil.which(name))
    root = Path(temp)/"proof project"
    shutil.copytree(ROOT/"examples/project",root)
    main = root/"main.c100"
    args = ("prove","--project",root,"--entry")
    single = ("prove",main,"--root",root)
    locks = Path(temp)/"pins"
    (root/"tests"/"broken.c100").write_text("module broken; this is invalid")
    (root/"prove.sh").write_text("exit 42")
    run("lock","--project",root,"--entry","-o",locks)
    expected = report(*single)
    assert expected["obligations"]
    assert report(*args)==expected
    assert report(*args,"--locked",locks)==expected
    text = run(*args,"--locked",locks)
    assert text == run(*single)
    summary = "{proved} proved, {unknown} unknown, {refuted} refuted\n".format(**expected)
    assert text.endswith(summary) and len(text.splitlines()) == len(expected["obligations"]) + 1, text
    assert str(root/"support/range.c100") in text
    assert report(*args,"--timeout","0")["timeout"]
    for flags in [("--root",root),("--entry",),("--strict","--strict"),
                  ("--timeout","-1"),("--timeout","0","--timeout","0"),
                  ("--locked",locks,"--locked",locks),("--json","--json"),
                  ("--certify","main","-o","artifact"),("--certificate-coverage","--json"),
                  ("--host",root/"prove.sh")]:
        assert not run(*args,*flags,status=2)
    assert not (Path(temp)/"artifact").exists()
    helper = root/"support"/"range.c100"
    helper.write_text(helper.read_text()+"\n// input changed\n")
    rejected = report(*args,"--locked",locks,status=1)
    assert rejected["diagnostics"] and "obligations" not in rejected
    assert report(*args)==report(*single)
    main.write_text("module demo;i32 main(){#check(3+4==7);return 0;}")
    assert report(*args,"--strict")["proved"]
    main.write_text("module demo;i32 main(){#prove(false);return 0;}")
    bad = report(*args,status=1)
    assert bad["refuted"] == 1 and bad==report(*single,status=1)
    assert bad["diagnostics"][0]["code"] == "E0701"
    if installed:
        assert bad["partial"] is True and "inventory" not in bad
    main.write_text("module demo;void check_input(bool x){#prove(x);}i32 main(){return 0;}")
    pending = report(*args,status=1)
    assert pending["diagnostics"][0]["code"] == "E0700"
    assert not pending.get("refuted") and "partial" not in pending
    main.write_text("module demo;i32 other(){return 0;}")
    assert report(*args,status=1)["diagnostics"]
    main.unlink()
    assert report(*args,status=2)["ok"] is False
print("Offline project proof entry, lock invalidation, diagnostics and single-file parity passed")
