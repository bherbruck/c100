"""Cross-process replay, canonical lemma reuse, bounded storage and corruption recovery."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv)>1 else ROOT/"build/c100").resolve()
BASE = (ROOT/"examples/midpoint.c100").read_text()


def run(*args,status=0):
    p = subprocess.run([CC,*args,"--json"],env=dict(os.environ, PATH=""),
                       capture_output=True,timeout=30)
    assert p.returncode==status,(args,status,p.returncode,p.stdout[:300],p.stderr[:300])
    return json.loads(p.stdout)


def issue(src, name, art, expected=None, status=0):
    data=run("prove",src,"--certify",name,"--proof-cache",cache,"-o",art,status=status)
    if status:
        assert not data["ok"] and not data.get("checked")
        return
    if expected is not None:
        assert data["cacheHit"] is expected, data
    assert (data["derive_ns"]==0)==data["cacheHit"] and data["replay_ns"]>0
    assert data["checked"]==["sub-safe","divisor-nonzero","add-safe","range"]
    assert run("replay-proof",src,name,art)["certificate"]=="checked"


with tempfile.TemporaryDirectory(prefix="lemma cache ") as tmp:
    root=Path(tmp)
    cache=root/"proofs"
    src=root/"main.c100"
    src.write_text(BASE)
    art=root/"sample.cert"
    issue(src,"midpoint",art,False)
    slot,=cache.iterdir()
    original=slot.read_bytes()
    bound=art.read_bytes()
    assert original.startswith(b"C100-LEMMA 1\n")
    assert run("replay-proof",src,"midpoint",slot,status=1)["certificate"]=="rejected"
    issue(src,"midpoint",art,True)
    src.write_text("// unrelated\n"+BASE.replace("midpoint","lower").replace("demo","another"))
    issue(src,"lower",art,True)
    assert b"function lower\n" in art.read_bytes() and slot.read_bytes()==original
    src.write_text(BASE.replace("u32","u16"))
    issue(src,"midpoint",art,False)
    # K and K+64 compete for the same slot. They never share a derivation.
    src.write_text(BASE.replace("/ 2","/ 66"))
    issue(src,"midpoint",art,False)
    src.write_text(BASE)
    issue(src,"midpoint",art,False)
    assert art.read_bytes()==bound
    for bad in (original[:-2],original+b"trailing",original.replace(b"1 6 1",b"1 6 0",1),
                original.replace(b"linear-v1",b"linear-v0"),original.replace(b"u32",b"u64"),
                original+b"x"*8192):
        assert bad!=original
        slot.write_bytes(bad)
        issue(src,"midpoint",art,False)
        assert slot.read_bytes()==original and art.read_bytes()==bound
    issue(src,"midpoint",slot,status=2)
    slot.write_bytes(b"unrelated")
    issue(src,"midpoint",art,status=2)
    assert slot.read_bytes()==b"unrelated"
    slot.unlink()
    slot.symlink_to(src)
    issue(src,"midpoint",art,status=2)
    assert art.read_bytes()==bound and src.read_text()==BASE
    slot.unlink()
    cache.chmod(0o755)
    issue(src,"midpoint",art,status=2)
    cache.chmod(0o700)

    def concurrent(k):
        source=root/f"test{k}.c100"
        source.write_text(BASE.replace("/ 2",f"/ {k}"))
        issue(source,"midpoint",root/f"test{k}.cert")
    with ThreadPoolExecutor(max_workers=4) as group:
        list(group.map(concurrent,range(1,81)))
    assert len(list(cache.iterdir()))==64
    assert not any(".tmp." in f.name for f in root.rglob("*"))
    # An installed replay kernel and checked evidence suffice on a hit.
    # A miss still needs the separate, untrusted constructor.
    binary=root/"copy/build/c100"
    kernel=root/"copy/tools/cert.c100"
    for dest,source in ((binary,CC),(kernel,ROOT/"tools/cert.c100")):
        dest.parent.mkdir(parents=True)
        shutil.copy2(source,dest)
    issue(src,"midpoint",art)
    CC=binary
    issue(src,"midpoint",art,True)
    slot.write_bytes(original.replace(b"lin 4 1 1 1",b"lin 4 1 1 0"))
    issue(src,"midpoint",art,status=2)
    assert art.read_bytes()==bound
    assert run("replay-proof",src,"midpoint",art)["certificate"]=="checked"
print("Persistent integer lemmas, cross-function binding, replay on hits and concurrent replacement passed")
