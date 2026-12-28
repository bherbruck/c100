"""Check raw distributions, actual reuse, error recovery and source isolation."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv)>1 else ROOT / "build/c100").resolve()


def run(*args,status=0):
    p = subprocess.run([CC,"bench",*args],env=dict(os.environ,PATH=""),timeout=30,capture_output=True)
    assert p.returncode==status,(args,p.returncode,p.stderr[:300],p.stdout[:200])
    if status:
        assert not p.stdout
        return p.stderr
    data = json.loads(p.stdout)
    times = sorted(data["times_us"])
    n = data["samples"]
    assert n==len(times) and times[0]>=0 and data["peak_rss_kib"]>0
    assert times[(n-1)//2]==data["p50_us"] and times[(95*n-1)//100]==data["p95_us"]
    assert len(data["cold_us"])==2 and min(data["cold_us"])>=0
    return data


result = run(ROOT/"compiler/seed.c100","--replace","48 <= c","49 <= c","--samples","4",
             "--warmup","1","--call","digit","48")
totals = result["totals"]
assert totals["semantic_checked"]==4 and totals["semantic_reused"]==totals["ir_reused"]>400
with tempfile.TemporaryDirectory(prefix="compiler bench ") as tmp:
    src = Path(tmp)/"input.c100"
    text = "module demo; i32 f(i32 x){return x+5;} bool flag(){return true;}"
    src.write_text(text)
    # Insert a helper before a function referenced through a thin callback.
    # Every cached call must hit the same declaration as its cold equivalent.
    linked = """module demo;
type Fn=fn(i32)->i32;
i32 target(i32 n){return n+1;}
i32 apply(Fn cb){return cb(41);}
i32 answer(){return apply(target);}
"""
    src.write_text(linked)
    totals=run(src,"--replace","i32 target","i32 extra(){return 3;} i32 target",
               "--samples","6","--warmup","0","--call","answer")["totals"]
    assert totals["ir_reused"]==18 and totals["semantic_checked"]==3, totals
    # A constant operand can change through an unchanged initializer.
    # A dependency appearing only in a contract must also refresh its guard.
    src.write_text("""module demo;
const i32 bias=40;
const i32 offset=bias+1;
i32 identity(i32 n) #requires(n==offset) #ensures(result==offset) { return n; }
i32 current(){return offset;}
i32 answer(){return identity(current());}
""")
    totals=run(src,"--replace","bias=40","bias=20","--samples","6","--warmup","0",
               "--call","answer")["totals"]
    assert totals["ir_reused"]==6 and totals["semantic_reused"]==12, totals
    src.write_text(text)
    cmd = [src,"--replace","x+5","x+4"]
    for n in (1,2,5,256):
        d=run(*cmd,"--samples",str(n),"--warmup","0","--call","f","-3")
        assert d["samples"]==n and d["totals"]["semantic_checked"]==n
    for args in (["--samples","0"],["--samples","257"],["--warmup","65"],
                 ["--samples","1","--samples","1"],["--warmup","-1"],["--samples","2x"]):
        run(*cmd,*args,"--call","f","0",status=2)
    for old,new in (("","1"),("i32","u32"),("absent","3"),("5","5")):
        run(src,"--replace",old,new,"--call","f","2",status=2)
    run(*cmd,"--call","f",status=2)
    run(*cmd,"--call","unknown",status=2)
    run(*cmd,"--call","f","true",status=2)
    assert b"T0002" in run(src,"--replace","x+5","x/0","--call","f","1",status=101)
    assert b"E0301" in run(src,"--replace","x+5","bad","--call","f","1",status=1)
    run(src,"--replace","i32 x","i32 y","--call","f","1",status=1)
    run(src,"--replace","bool flag","bool other","--call","f","1",status=2)
    assert src.read_text()==text and list(Path(tmp).iterdir())==[src]
print("C100 edit benchmark, raw timings, clean evaluations, bounds and failure modes passed")
