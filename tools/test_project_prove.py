"""Project proof reporting uses one offline entry graph and the pinned inputs."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv)>1 else ROOT / "build/c100").resolve(strict=True)


def run(*args, status=0):
    p = subprocess.run([CC,*args], cwd=temp, text=True, capture_output=True,
                       env=dict(os.environ, PATH=""), timeout=45)
    assert p.returncode==status, (args,p.returncode,p.stdout[:400],p.stderr[:400])
    return p.stdout


def report(*args, status=0):
    data = json.loads(run(*args,"--json",status=status))
    assert data["ok"] == (status==0),data
    return data


with tempfile.TemporaryDirectory(prefix="proof planner ") as temp:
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
    assert run(*args,"--locked",locks)==run(*single)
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
    assert bad["refuted"] and bad==report(*single,status=1)
    main.write_text("module demo;i32 other(){return 0;}")
    assert report(*args,status=1)["diagnostics"]
    main.unlink()
    assert report(*args,status=2)["ok"] is False
print("Offline project proof entry, lock invalidation, diagnostics and single-file parity passed")
