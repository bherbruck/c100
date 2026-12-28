"""The compressed distribution uses our own writer and preserves prior output on failure."""
from concurrent.futures import ThreadPoolExecutor
import gzip
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv)>1 else ROOT / "build/c100").resolve()
CLANG = shutil.which(os.environ.get("C100_CLANG","clang"))
assert CLANG


def run(*args, env=None, status=0):
    p = subprocess.run(["build/c100","package",*args],cwd=root,capture_output=True,
                       env=env or normal,timeout=90,text=True)
    assert p.returncode==status,(args,p.returncode,p.stderr,p.stdout)
    if not status:
        return root/p.stdout.strip()
    assert not p.stdout


with tempfile.TemporaryDirectory(prefix="compressed package ") as tmp:
    root = Path(tmp)/"trusted source"
    build = root/"build"
    build.mkdir(parents=True)
    tools = root/"tools"
    tools.mkdir()
    host = root/"runtime"
    host.mkdir()
    path = root/"host tools"
    path.mkdir()
    for name in ("ld","as"):
        (path/name).symlink_to(shutil.which(name))
    normal = dict(os.environ,PATH=str(path),C100_CLANG=CLANG)
    shutil.copyfile(ROOT/"runtime/host.h",host/"host.h")
    for name in ("package.c100","gzip.c100","gzip_host.c"):
        shutil.copyfile(ROOT/"tools"/name,tools/name)
    shutil.copy(CC,build/"c100")
    shutil.copy(ROOT/"build/host.o",build/"host.o")
    names = ("c100","stage1","stage2","stage3","host.o","runtime.o","shared.o","task.o")
    for name in names[1:]:
        if name!="host.o":
            (build/name).write_bytes(b"stage"*256)
            if name.startswith("stage"):
                (build/name).chmod(0o755)
    manifest = tools/"distribution.txt"
    manifest.write_text("".join(("- " if n.endswith(".o") else "+ ")+"build/"+n+"\n" for n in sorted(names)))
    raw = run()
    original = raw.read_bytes()
    raw.unlink()
    out = run("--gzip")
    assert not raw.exists()
    saved = out.read_bytes()
    assert gzip.decompress(saved)==original and out.name==raw.name+".gz"
    with ThreadPoolExecutor(max_workers=3) as pool:
        for file in pool.map(lambda _:run("--gzip"),range(3)):
            assert file.read_bytes()==saved
    run("--gzip",env=dict(normal,C100_CLANG="/nonexistent"),status=2)
    assert out.read_bytes()==saved
    run("--gzip","bad",status=2)
    (tools/"gzip.c100").write_text("module broken; i32 main(){return no_such_name;}")
    run("--gzip",status=2)
    assert out.read_bytes()==saved
    (tools/"gzip.c100").write_text("module broken; i32 main(){return 0;}")
    run("--gzip",status=2)
    assert out.read_bytes()==saved and not list(build.glob(".package-*"))
print("C100 package --gzip passed independent decoding, restricted PATH, concurrency and rollback")
