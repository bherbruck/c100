"""Check raw distributions, actual reuse, error recovery and source isolation."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv)>1 else ROOT / "build/c100").resolve()


def run(*args,status=0,env=None):
    p = subprocess.run([CC,"bench",*args],env=env if env is not None else dict(os.environ,PATH=""),timeout=30,capture_output=True)
    assert p.returncode==status,(args,p.returncode,p.stderr[:300],p.stdout[:200])
    if status:
        assert not p.stdout
        return p.stderr
    data = json.loads(p.stdout)
    times = sorted(data["times_us"])
    n = data["samples"]
    assert len(data["thread_cpu_ns"]) == n and min(data["thread_cpu_ns"]) >= 0
    phases = data["phases_ns"]
    assert set(phases) == {"parse","check","verify","lower","prepare","execute"}
    assert all(len(series) == n and min(series) >= 0 for series in phases.values())
    assert [sum(row)//1000 for row in zip(*phases.values())] == data["times_us"]
    assert n==len(times) and times[0]>=0 and data["peak_rss_kib"]>0
    assert times[(n-1)//2]==data["p50_us"] and times[(95*n-1)//100]==data["p95_us"]
    assert len(data["cold_us"])==2 and min(data["cold_us"])>=0
    return data


result = run(ROOT/"compiler/seed.c100","--replace","48 <= c","49 <= c","--samples","4",
             "--warmup","1","--call","digit","48")
totals = result["totals"]
assert totals["semantic_checked"]==4 and totals["semantic_reused"]==totals["ir_reused"]>400
# A real edit must retain all 80 unmodified functions in the language server,
# including the tagged JSON library and slice operations. Benchmark mode
# compares each answer against its own clean build before accepting the edit.
result = run(ROOT/"tools/lsp.c100", "--replace", " || c == 47", " ", "--samples", "4",
             "--warmup", "1", "--call", "simple_escape", "47")
totals = result["totals"]
assert totals["semantic_checked"] == 4, result
assert totals["semantic_reused"] == totals["ir_reused"] >= 320, result
assert totals["proof_reused"] >= 4 * 47, result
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
    # Adding Some changes a contextual constructor into a direct function
    # call. Removing it must restore the constructor, including in reused IR.
    src.write_text("""module variants;
Option<i32> value(){return Some(42);}
i32 entry(){match(value()){Some(x)=>{return x;} None=>{return -1;}}}
""")
    stats = run(src, "--replace", "i32 entry", "Option<i32> Some(i32 n){return None;} i32 entry",
                "--samples", "6", "--warmup", "0", "--call", "entry")["totals"]
    assert stats["semantic_checked"] == 9 and stats["semantic_reused"] == stats["ir_reused"] == 6
    # A helper can change the meaning of an intrinsic even with an
    # unchanged published signature. Alternate both legal resolutions.
    src.write_text("""module tasks;
#effects(external) async i32 entry(){if(cancelled()){return 11;}return 22;}
async i32 other(){await yield_now();return 1;}
""")
    stats=run(src,"--replace","#effects","bool cancelled(){return true;} #effects",
              "--samples","6","--warmup","0","--call","entry")["totals"]
    assert stats["semantic_checked"]==9 and stats["semantic_reused"]==6,stats
    # Only the independent task keeps its IR across both edits.
    assert stats["ir_reused"]==6,stats
    # An inserted async helper can move before all declarations. Toggle
    # the insertion and undo it while retaining both old task references.
    src.write_text("""module tasks;
async i32 child(){await yield_now();return 42;}
async i32 entry(){return await child();}
""")
    stats=run(src,"--replace","async i32 child","async i32 extra(){return 0;} async i32 child",
              "--samples","6","--warmup","0","--call","entry")["totals"]
    assert stats["semantic_checked"]==3 and stats["semantic_reused"]==stats["ir_reused"]==12,stats
    # An editor can undo a helper even before the first previously
    # specialized use. Keep the old caller and recheck the instance body
    # because the ordinary header set changed.
    src.write_text("""module generic;
T id<T>(T x){return x;}
i32 answer(){return id::<i32>(42);}
""")
    stats=run(src,"--replace","i32 answer","i32 extra(){return id::<i32>(7);} i32 answer",
              "--samples","6","--warmup","0","--call","answer")["totals"]
    assert stats["semantic_checked"]==9 and stats["semantic_reused"]==stats["ir_reused"]==6,stats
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
    opts = ["--native"]
    if len(sys.argv)>2:
        opts.extend(["--llvm-lib",str(Path(sys.argv[2]).resolve(strict=True))])
    ready = dict(os.environ)
    engine = "llvm" if len(opts)>1 else "clang"
    if engine == "llvm":
        ready["C100_CLANG"] = "/no/clang"
    for x in ("-9", "4"):
        data=run(*cmd,*opts,"--samples","4","--warmup","1","--call","f",x,env=ready)
        assert data["engine"] == engine and data["totals"] == {
            "semantic_checked":4,"semantic_reused":4,"ir_reused":4,"proof_reused":0,
            "native_emitted":4,"native_compacted":0,"native_full":0,"peak_images":2},data
    # Comment-only changes cannot trigger an unnecessary native image.
    data=run(src,*opts,"--replace","x+5","x + 5","--samples","3","--warmup","0",
             "--call","f","8",env=ready)
    assert data["totals"]["native_emitted"]==0 and data["totals"]["peak_images"]==1,data
    data=run(src,*opts,"--replace","true","false","--samples","2","--call","flag",env=ready)
    assert data["totals"]["native_emitted"]==2
    assert b"T0002" in run(src,*opts,"--replace","x+5","x/0","--call","f","1",env=ready,status=101)
    assert b"E0301" in run(src,*opts,"--replace","x+5","bad","--call","f","1",status=1)
    assert b"native build failed" in run(*cmd,"--native","--call","f","1",status=2,
                                         env=dict(os.environ,C100_CLANG="/no/clang"))
    for options in (["--llvm-lib","/no/lib"], ["--native","--llvm-lib","relative"],
                    ["--native","--native"],["--native","--llvm-lib","/no/lib"]):
        run(*cmd,*options,"--call","f","1",status=2)
    assert b"interface" in run(src,*opts,"--replace","i32 f","i32 extra(){return 3;} i32 f",
                                "--samples","1","--call","f","1",status=2,env=ready)
    src.write_text("module single; u64 f(u64 x){return x - 1;}")
    data=run(src,*opts,"--replace","x - 1","x - 2","--samples","2","--warmup","0",
             "--call","f","18446744073709551615",env=ready)
    assert data["totals"]["native_full"]==2 and data["totals"]["peak_images"]==1,data
    tasks = (ROOT/"examples/async.c100").read_text() + "\ni32 scale(i32 n){return n+5;}\n"
    src.write_text(tasks)
    for flags in ([], opts):
        env = ready if flags else dict(os.environ, PATH="")
        for before, after, call in [("return x;", "return x+2;", ["answer"]),
                                    ("n+5", "n+6", ["scale", "2"])]:
            trial=run(src,*flags,"--replace",before,after,"--samples","4","--warmup","1",
                      "--call",*call,env=env)
            counts=trial["totals"]
            assert counts["semantic_checked"]==4 and counts["semantic_reused"]==8, trial
            if flags:
                assert counts["native_emitted"]==4 and counts["native_full"]==0, trial
                assert counts["peak_images"]==2, trial
        edits=("--replace","return x;","return x / 0;","--call")
        run(src,*flags,*edits,"identity","2",status=2,env=env)
        bad=tasks.replace("return x;", "return x / 0;")
        start=bad.index("x / 0")
        trap=run(src,*flags,*edits,"answer",status=101,env=env)
        assert f"T0002 at [{start},{start+5})".encode() in trap, trap
    src.write_text(text)
    assert src.read_text()==text and list(Path(tmp).iterdir())==[src]
print("C100 edit benchmark, raw timings, clean evaluations, bounds and failure modes passed")
