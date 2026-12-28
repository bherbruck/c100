"""Exercise installed live revisions on a tool-free PATH."""
import json
import os
from pathlib import Path
import subprocess
import tempfile


def live_commands(folder, edits=80):
    cli = folder / "bin/c100"
    base = """module hot;
const i32 cap=42;
i32 tick(i32 n){return n+1;}
i32 read(){return tick(cap);}
bool on(bool v){return !v;}
u64 wide(u64 n){return n;}
i32 main(){return read();}
"""
    with tempfile.TemporaryDirectory(dir=folder) as work:
        file = Path(work)/"hot $ input.c100"
        file.write_text(base)
        env = dict(PATH="", C100_LLC="/missing", C100_LD="/missing")
        with subprocess.Popen([cli, "live", file], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=env) as proc:
            def request(line):
                if line is not None:
                    proc.stdin.write(line.encode()+b"\n")
                    proc.stdin.flush()
                data = proc.stdout.readline()
                assert data, (line,proc.poll())
                return json.loads(data)

            try:
                before = request(None)
                assert before["ok"] and before["revision"] == 1
                handle = request("handle tick")["handle"]
                assert request("step "+handle)["value"] == 1
                assert request("call on true")["value"] is False
                assert request("call wide 18446744073709551615")["value"] == 2**64-1
                assert request("call tick 2147483647")["trap"] == "T0001"
                for bad in ("call tick -", "call wide -1", "call missing", "step on", "step tick 1",
                            "reload 2", "call @0", "call @9999", "call tick 1 2", "call tick\x001",
                            "reload 2147483648", "x"*40000, "quit now"):
                    response = request(bad)
                    assert not response["ok"] and response["revision"] == 1, (bad[:60], response)
                for invalid in ("module hot; i32 unfinished(",
                                base.replace("n+1", "true"),
                                base.replace("return n+1;", "#prove(false);return n+1;"),
                                base.replace("n+1", "n+2").replace("cap=42","cap=41"),
                                base.replace("tick(i32 n)", "tick(i32 n) #requires(n>0)"),
                                base.replace("module hot", "module other"),
                                base.replace("tick(i32 n){return n+1", "tick(i32 k){return k+1"),
                                base+"i32 other(){return 0;}"):
                    file.write_text(invalid)
                    response = request("reload 1")
                    assert not response["ok"] and response["revision"] == 1, (invalid,response)
                    assert request("call read")["value"] == 43
                file.unlink()
                assert not request("reload 1")["ok"]
                file.symlink_to(cli)
                assert not request("reload 1")["ok"]
                file.unlink()
                file.write_text(base.replace("n+1","1/(n-1)"))
                assert request("reload 1")["ok"]
                assert request("step tick")["trap"] == "T0002"
                assert not request("reload 1")["ok"]
                replace = file.with_suffix(".tmp")
                for i in range(edits):
                    replace.write_text(base.replace("n+1",f"n+{i}"))
                    os.replace(replace,file)
                    response = request(f"reload {i+2}")
                    assert response["ok"] and response["revision"] == i+3, response
                    assert request("call "+handle+" 2")["value"] == 2+i
                    assert request("call main")["value"] == 42+i
                assert request("step tick")["value"] == edits
                assert request("status")["revision"] == edits+2
                same = request(f"reload {edits+2}")
                assert same["semantic_reused"] == same["reused"] == 5 and not same["semantic_checked"]
                assert request("status") == same
                assert request("step tick")["value"] == 2*edits-1
                assert len(os.listdir(f"/proc/{proc.pid}/fd")) == 3
                proc.stdin.write(b"quit\n")
                proc.stdin.flush()
                assert proc.wait(timeout=5) == 0 and not proc.stdout.read() and not proc.stderr.read()
            finally:
                if proc.poll() is None:
                    proc.kill()
        file.write_text("module bad;i32 main(){return false;}")
        bad = subprocess.run([cli,"live",file], capture_output=True, env=env, timeout=10)
        assert bad.returncode == 1 and json.loads(bad.stdout)["diagnostics"]
    print(f"Standalone live session passed {edits} replacements, rollback, handles, traps and recovery")


def reuse(exe, edits=80):
    """Check relocation, cache invalidation, hash collisions and rollback."""
    import re
    import random
    rng = random.Random(68)
    # Find two valid identifiers in the same top-level bucket.
    names = {}
    for n in range(63002):
        name = f"f{n}"
        bucket = 0
        for c in name.encode():
            bucket = (bucket*131+c)%63001
        if bucket in names:
            a,b = names[bucket],name
            break
        names[bucket] = name
    base = """module edits;
i32 outer(i32 x){return tick(x)+sum(3);}
i32 A(){return 20;}
i32 tick(i32 x){return EXPR;}
i32 B(){return 22;}
i32 sum(i32 n){
    i32 i=0;i32 total=0;
    while(i<n){
        i=i+1;
        if(i==2){continue;}
        if(i>8){break;}
        total=total+tick(i);
    }
    return total;
}
i32 recur(i32 n){if(n==0){return 0;}return recur(n-1)+tick(n);}
i32 divide(i32 n){return 42/n;}
i32 guard(i32 n){#check(n==0 || 10/n>0);return cast<i32>(cast<i8>(n));}
i32 main(){return A()+B();}
""".replace("A()",a+"()").replace("B()",b+"()")
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp)/"entry.c100"
        source.write_text(base.replace("EXPR","x+1"))
        env = {"PATH":""}
        with subprocess.Popen([exe, "--live", source],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              env=env,text=True) as proc:
            def query(line):
                print(line,file=proc.stdin,flush=True)
                return json.loads(proc.stdout.readline())

            def compare(name, *args):
                actual = query("call " + " ".join([name,*args]))
                with source.open() as src:
                    ref = subprocess.run([exe,"--eval",name,*args],stdin=src,
                                         capture_output=True,env=env,text=True,timeout=10)
                if ref.returncode == 101:
                    trap, start, end = re.fullmatch(r"(T\d+) at \[(\d+),(\d+)\)\n",ref.stderr).groups()
                    assert (actual["trap"],actual["start"],actual["end"]) == (trap,int(start),int(end)),actual
                else:
                    assert ref.returncode == 0 and actual["value"] == int(ref.stdout), (ref,actual)

            try:
                assert json.loads(proc.stdout.readline())["semantic_checked"] == 9
                for rev in range(1,edits+1):
                    expr = rng.choice(["x+N", "x-N*3", "(N+x)/2", "x+N/(x-1)", "-N"])
                    text = base.replace("EXPR",expr.replace("N",str(rev+10)))
                    source.write_text(text)
                    info = query(f"reload {rev}")
                    assert info["ok"] and info["semantic_reused"] == 8 and info["semantic_checked"] == 1,info
                    compare("main")
                    compare("outer","4")
                    compare("divide","0")
                    compare("recur","5")
                    compare("guard",rng.choice(["0","1","-1","256"]))
                for broken in (text.replace("i32 "+a+"()", "i32 "+b+"()"),
                               text.replace("return 22;", "auto p=alloc(22);auto x=*p;free(p);return x;"),
                               text.replace("return 22;", "i32 x=22;i32* p=&x;return *p;"),
                               text.replace("return 22;", "arena a{auto p=alloc(a,22);return *p;}"),
                               text.replace("i32 "+a+"()", "async i32 "+a+"()"),
                               text+"type Async=async fn()->i32;",
                               text.replace("return 22;","return false;"),
                               text.replace("return 22;","return unknown;"),
                               text.replace("return 22;","#prove(false);return 22;")):
                    source.write_text(broken)
                    info = query(f"reload {edits+1}")
                    assert not info["ok"] and info["diagnostics"],info
                    assert query("call main")["value"] == 42
                source.write_text(text.replace("return 22;", "i32[1] xs=[22];return xs[0];"))
                full = query(f"reload {edits+1}")
                assert full["ok"] and full["semantic_checked"] == 9,full
                compare("main")
                print("quit",file=proc.stdin,flush=True)
                assert proc.wait(timeout=5) == 0
            finally:
                if proc.poll() is None:
                    proc.kill()
    print(f"Checked {edits} live edits against fresh calls with shifted loops, guards and recursion")


def guarded_live(folder):
    """Re-read evidence even if the source is unchanged. Publish only on success."""
    cli = folder / "bin/c100"
    data = (Path(__file__).resolve().parents[1]/"examples/midpoint.c100").read_bytes()
    with tempfile.TemporaryDirectory(dir=folder) as work:
        src = Path(work)/"proof input.c100"
        proof = Path(work)/"live proof"
        src.write_bytes(data)
        issue = [cli,"prove",src,"--certify","midpoint","-o",proof]
        live = [cli,"live",src,"--require-cert","midpoint",proof]
        subprocess.run(issue,check=True)
        good = proof.read_bytes()
        with subprocess.Popen(live,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE,env={"PATH":""}) as proc:
            def request(line=None):
                if line:
                    proc.stdin.write(line.encode()+b"\n")
                    proc.stdin.flush()
                return json.loads(proc.stdout.readline())

            def reject(revision):
                result = request(f"reload {revision}")
                assert not result["ok"] and result["revision"] == revision, result
                assert request("call midpoint 4 10")["value"] == 7
            try:
                assert request()["revision"] == 1
                proof.write_bytes(good[:-1])
                reject(1)
                proof.unlink()
                reject(1)
                real = Path(work)/"real"
                real.write_bytes(good)
                proof.symlink_to(real)
                reject(1)
                proof.unlink()
                proof.write_bytes(good)
                same = request("reload 1")
                assert same["revision"] == 2 and same["semantic_checked"] == 2, same
                src.write_bytes(data.replace(b"/ 2",b"/ 3"))
                reject(2)
                subprocess.run(issue,check=True)
                assert request("reload 2")["revision"] == 3
                assert request("call midpoint 4 10")["value"] == 6
                proc.stdin.write(b"quit\n")
                proc.stdin.flush()
                assert proc.wait(timeout=5) == 0 and not proc.stdout.read() and not proc.stderr.read()
            finally:
                if proc.poll() is None:
                    proc.kill()
        proof.write_bytes(good)
        bad = subprocess.run(live,capture_output=True,timeout=10)
        assert bad.returncode == 1 and not json.loads(bad.stdout)["ok"]
    print("Guarded live reload passed stale, truncated, missing and redirected evidence checks")
