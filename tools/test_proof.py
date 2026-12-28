"""Proof, live invalidation and replay integration tests against the real driver."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
CC = Path(sys.argv[1]).resolve(strict=True)
GOOD = EXAMPLES / "midpoint.c100"
BAD = EXAMPLES / "faulty_midpoint.c100"
COUNT = EXAMPLES / "count.c100"


def run(*args, status=0):
    result = subprocess.run([CC, *args], capture_output=True, text=True, timeout=20)
    assert result.returncode == status, (args, status, result)
    return result


def report(*args, status=0):
    result = run(*args, "--json", status=status)
    obj = json.loads(result.stdout)
    assert obj["schema"] == 1 and obj["ok"] == (status == 0), obj
    return obj


def verify(directory):
    for module in ("math", "search", "slice", "core", "text", "mem", "io", "utf8", "csv", "json"):
        lib = report("prove", ROOT / "std" / (module + ".c100"), "--strict")
        assert lib["proved"] > 0 and lib["termination"]["proved"] == lib["termination"]["functions"]
    safe = report("prove", GOOD, "--strict")
    assert safe["dependencies"] == ["demo"] and safe["termination"]["functions"] == 2
    assert safe["obligations"][0]["expression"] == "b - a"
    assert safe["proved"] >= 4 and safe["unknown"] == safe["refuted"] == 0
    assert any(o["kind"] == "ensures" and o["path"] for o in safe["obligations"])
    bad = report("prove", BAD, "--strict", status=1)
    assert any(o["kind"] == "overflow" and o["enforcement"] == "blocked"
               for o in bad["obligations"])
    timed = report("prove", GOOD, "--timeout", "0")
    assert timed["timeout"] and timed["unknown"] > 0
    assert all(o["enforcement"] == "guarded" for o in timed["obligations"])
    assert "T0004" in run("eval", GOOD, "midpoint", "4", "3", status=101).stderr

    loop = report("prove", COUNT, "--strict")
    kinds = {o["kind"] for o in loop["obligations"] if o["status"] == "proved"}
    assert {"decreases", "termination", "invariant entry", "invariant preservation"} <= kinds
    assert report("prove", COUNT, "--timeout", "0", status=1)["timeout"]
    run("run", COUNT)

    src = directory / "proof.c100"
    # Both paths can leave identical empty binding lists after a break.
    # An incoming constant then says nothing about the value at the join.
    step = "while(true){k=1;break;}"
    for param, choice, argument in [
        ("i32 x", "if(x==0){"+step+"}else{"+step+"}", "1"),
        ("Option<i32> x","match(x){Some(v)=>{"+step+"}None=>{"+step+"}}","Some(1)"),
    ]:
        body = "i32 worker("+param+"){i32 k=0;"+choice
        invoke = "return k;}i32 main(){return worker("+argument+");}"
        src.write_text("module exits;#terminates "+body+"while(k!=0){}"+invoke)
        data = report("prove", src, status=1)
        assert data["termination"]["proved"] == 0 and any(
            o["kind"]=="loop termination" and o["mandatory"] for o in data["obligations"]), data
        src.write_text("module exits;"+body+"#prove(k==0);"+invoke)
        run("check", src, status=1)
        src.write_text("module exits;"+body+"#check(k==0);"+invoke)
        data=report("prove",src)
        assert any(o["kind"]=="check" and o["status"]!="proved" for o in data["obligations"])
        assert "T0003" in run("run",src,status=101).stderr
    # A total caller must establish the runtime guard of a specialized
    # helper before relying on it, even if its return is a plain argument.
    leaf = "module helpers; i32 f(i32 x) #ensures(PRED){return x;}"
    caller = "#terminates i32 g(){return f(1);} i32 main(){return g();}"
    for pred in ("false", "result == 0", "x > 1"):
        src.write_text(leaf.replace("PRED", pred) + caller)
        data = report("prove", src, status=1)
        assert data["termination"]["proved"] == 0
        assert any(o["function"] == "g" and o["kind"] == "ensures"
                   and o["status"] == "refuted" and o["mandatory"] for o in data["obligations"])
        run("check", src, status=1)
    src.write_text(leaf.replace("PRED", "result == x") + caller)
    run("check", src)
    src.write_text(leaf.replace("PRED", "false") + caller.replace("#terminates", ""))
    assert "T0005" in run("run", src, status=101).stderr

    for body in [
        "void f() {u8[1] a=[1]; auto prev=a[0]; a[0]=2; auto x=a[0]; #prove(prev==x);}",
        # Memory loads get fresh values. A pointer or call may change the index.
        "void f(slice_mut<u8> b) { if (b.len == 0) {return;} auto old=b[0]; "
        "b[0]=1; auto x=b[0]; #prove(old==x); }",
        "void f() { usize i=0; auto p=&mut i; *p=1; #prove(i==0); }",
        "u8 change(mut usize* p){ *p=1; return 0; } void f(slice_mut<u8> b) { "
        "if(b.len==0){return;} usize i=0; b[0]=change(&mut i); #prove(i==0); }",
        "i32 main() { #prove(false); return 0; }",
        # A disequality in the interior permits values on either side.
        "void f(i32 x) { if (x==0) {return;} #prove(x>0); }",
        "void f(u32 x) { if (x==1) {return;} #prove(x>0); }",
        "void f(i8 x) { if (x!=-127) { #prove(x<127); } }",
        "void f(u32 x,bool b) { if (b && x==0) {return;} #prove(x>0); }",
        "void f(u32 x,u32 y) { if (x==0) {return;} x=y; #prove(x>0); }",
        "void f(u64 x) { if (x==0) {return;} #prove(x+1>x); }",
        "i32 f(u32 x) { #prove(x / 2 < x); return 0; }",
        "i32 f(u32 x) { #prove(x / 1 < x); return 0; }",
        "i32 f(u32 x) { #prove(x - 1 < x); return 0; }",
        "i32 f(bool x) { #prove(x && true); return 0; }",
        "i32 f(bool x) { #prove(!(x || false)); return 0; }",
        "i32 f(i32 x) { #prove(x < 3); return 0; }",
        "i32 f(i32 x) { #prove(x+1 == x+1); return 0; }",
        "i32 f(i32 x) { #check(x > 0); x = 0; #prove(x > 0); return 0; }",
        "i32 f(bool x) { i32 z = 1; if (x) { z = 0; } #prove(z > 0); return z; }",
        "i32 f(u32 x) { while(x > 0) #decreases(x) { continue; } return 0; }",
        "#terminates i32 f() { return f(); }",
        "#terminates i32 f() { if(false){return f();} return 0; }",
        "#terminates i32 f() { return g(); } #terminates i32 g() { return f(); }",
        "#terminates i32 f(bool x) { while(true) { if(x) { break; } continue; } return 0; }",
        "i32 f() { auto g = fn() -> i32 { #prove(false); return 1; }; return g(); }",
        "i32 f() { #prove(1/0 == 0); return 0; }",
    ]:
        src.write_text("module p; " + body)
        obj = report("check", src, status=1)
        assert any(d["code"] in ("E0700", "E0701") for d in obj["diagnostics"]), (body, obj)
    for body in [
        "void f(usize i) { u8[2] a=[0,0]; if (i<2) { a[i]=1; #prove(i<2); } }",
        "void f(slice_mut<u8> b,usize i) { if(i>=b.len){return;} auto n=b.len; "
        "b[i]=0; #prove(i<n && n==b.len); }",
        "void f(slice_mut<u8> b,usize i) { if(i>=b.len){return;} while(i<b.len) "
        "#invariant(i<=b.len) #decreases(b.len-i) { b[i]=1; i=i+1; } #prove(i==b.len); }",
        "i32 f(i32 x) { #check(x > 0); #prove(x > 0); return x; }",
        "i32 f(i32 x) { if (x < 0) { return 0; } #prove(x >= 0); return x; }",
        "i32 f(u64 x) { #prove(x <= 18446744073709551615); return 0; }",
        "#terminates i32 g(i32 x){ i32 a=x; return a; } #terminates i32 f(){ return g(0); }",
        "i32 f() { #prove(true || 1/0 == 0); return 0; }",
        "i32 f(u32 x) { #check(x != 0); #prove(x != 0); return 0; }",
    ]:
        src.write_text("module p; " + body)
        report("check", src)

    src.write_text("module p; i32 f(i32 n) #requires(n > 0) #requires(n <= 0) { return n; }")
    empty = report("prove", src, "--strict", status=1)
    assert any(o["kind"] == "infeasible precondition" for o in empty["obligations"])

    src.write_text("""module p;
        i32 div(i32 x, i32 y) #requires(0!=x && y>=0) { return y/x; }
        bool read(usize i) #requires(i < 2) { auto x=[true, false]; return x[i]; }
        u64 inc(u64 x) #requires(x < 18446744073709551615) { return x+1; }
        i64 neg(i64 x) #requires(x > -9223372036854775808) { return -x; }
    """)
    report("prove", src, "--strict")

    # Both endpoint directions work at full width, including reversed
    # comparisons. A mandatory assertion can still depend on a runtime guard.
    src.write_text("""module endpoints;
        u64 inc(u64 x) { if (18446744073709551615==x) {return x;}
            #prove(x<18446744073709551615); return x+1; }
        i64 pred(i64 x) { if (x!=-9223372036854775808) {
            #prove(x>-9223372036854775808); return x-1; } return x; }
        i8 step(i8 x) { if (127!=x) { #prove(x<127); return x+1; } return x; }
        #terminates u32 sub(u32 x) { if (x==0) {return 0;} #prove(x>0); return x-1; }
    """)
    report("prove", src, "--strict")
    src.write_text("""module guard;
        u32 sub(u32 x) { #check(0!=x); #prove(x>0); return x-1; }
        i32 main() { auto ignored=sub(0); return 0; }
    """)
    obj = report("prove", src)
    assert any(o["kind"] == "check" and o["enforcement"] == "guarded"
               for o in obj["obligations"])
    expected = run("run", src, status=101).stderr
    assert expected.startswith("T0003")
    for opt in ("0", "2"):
        exe = directory / ("endpoint " + opt)
        run("build", src, "--opt", opt, "-o", exe)
        actual = subprocess.run([exe], capture_output=True, text=True, timeout=10)
        assert actual.returncode == 101 and actual.stderr == expected, actual

    # Entry holds. The invariant fails after one trip round the loop.
    src.write_text("module p; i32 main(){ i32 x=0; while(x<1) #invariant(x==0) { x=x+1; } return x; }")
    ordinary = report("prove", src)
    assert any(o["kind"] == "invariant preservation" and o["enforcement"] == "guarded"
               for o in ordinary["obligations"])
    assert "T0008" in run("run", src, status=101).stderr
    for opt in ("0", "2"):
        exe = directory / ("invariant " + opt)
        run("build", src, "--opt", opt, "-o", exe)
        child = subprocess.run([exe], capture_output=True, text=True, timeout=10)
        assert child.returncode == 101 and "T0008" in child.stderr, child


def exhaustive(directory):
    src = directory / "finite.c100"
    src.write_text("""module finite;
        #pure u8 product(u8 a, u8 b) #requires(a<=15 && b<=15) { return a*b; }
        #pure u8 bad(u8 a) { return a+1; }
        #pure i32 none(bool flag) #requires(false) { return 0; }
        #pure i32 loops() { while(true){} return 0; }
    """)
    def check(name, *args, status=0):
        return report("prove", src, "--strict", "--exhaustive", name, *args, status=status)

    good = check("product")
    assert good["domain"] == 65536 and good["accepted"] == 256 and good["rejected"] == 65280
    assert good["termination"] == good["status"] == "proved"
    bad = check("bad", status=1)
    assert bad["status"] == "refuted" and bad["witness"]["args"] == [255]
    assert check("none", status=1)["status"] == "infeasible"
    unknown = check("loops", status=1)
    assert unknown["limit"] and unknown["status"] == "unknown"
    assert check("product", "--timeout", "0", status=1)["timeout"]
    run("prove", GOOD, "--exhaustive", "midpoint", status=2)


def fuzz(directory):
    clean = report("fuzz", GOOD, "midpoint", "--seed", "84", "--runs", "500")
    assert clean["accepted"] and clean["rejected"]
    assert clean["accepted"] + clean["rejected"] == 500
    assert clean == report("fuzz", GOOD, "midpoint", "--seed", "84", "--runs", "500")
    path = directory / "new witness.json"
    data = report("fuzz", BAD, "midpoint", "--save", path, "--seed", "84", status=1)
    saved = json.loads(path.read_text())
    assert data["reductions"] > 0 and data["witness"] == saved
    assert saved["trap"] == "T0001" and saved["args"] == [1, 4294967295]
    assert report("replay", BAD, path)["reproduced"]
    prior = report("fuzz", BAD, "midpoint", "--runs", "1", "--from", path, status=1)
    assert prior["witness"]["args"] == saved["args"]
    run("replay", GOOD, path, status=2)
    run("fuzz", BAD, "midpoint", "--save", path, status=2)
    assert saved == json.loads(path.read_text())
    assert saved["target"] == "x86_64-pc-linux-gnu" and saved["vm"] == "c100-ir64-v4"
    for field, wrong in (("target", "other"), ("vm", "c100-ir64-v3"), ("vm", "c100-ir64-v1")):
        path.write_text(json.dumps({**saved, field: wrong}, separators=(",", ":")))
        run("replay", BAD, path, status=2)
    path.write_bytes(b'{"schema":1,"revision":null}\x00')
    run("replay", BAD, path, status=2)

    src = directory / "fuzz.c100"
    src.write_text("module f; #pure i32 none(i32 x) #requires(false) { return x; }")
    empty = report("fuzz", src, "none", "--runs", "7", status=1)
    assert empty["vacuous"] and empty["rejected"] == 7 and not empty["witness"]
    src.write_text("module f; #pure i32 loop(){ while(true){} return 0; }")
    assert report("fuzz", src, "loop", "--fuel", "40", status=1)["witness"]["trap"] == "T0010"
    src.write_text("module f; #pure i32 rec(i32 x) #requires(x > 0) { return rec(0); }")
    assert report("fuzz", src, "rec", status=1)["witness"]["trap"] == "T0004"
    src.write_text("module f; #pure i64 abs(i64 n){ if(n<0){return -n;} return n; }")
    signed = directory / "signed.json"
    failure = report("fuzz", src, "abs", "--save", signed, status=1)
    assert failure["witness"]["args"] == [-(2**63)] and report("replay", src, signed)["reproduced"]
    witness = failure["witness"]
    witness["path"] ^= 1
    signed.write_text(json.dumps(witness, separators=(",", ":")))
    assert not report("replay", src, signed, status=1)["reproduced"]


def live(directory):
    src = directory / "live.c100"
    initial = ("module l; i32 f(i32 x) #requires(x >= 0) { #prove(x >= 0); return x; }"
               " u32 dec(u32 n){if(n==0){return 0;}#prove(n>0);return n-1;}"
               " i32 main() { return 1; }")
    src.write_text(initial)
    with subprocess.Popen([CC, "live", src], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True) as process:
        def request(line):
            print(line, file=process.stdin, flush=True)
            return json.loads(process.stdout.readline())

        assert json.loads(process.stdout.readline())["ok"]
        changed = initial.replace("return 1;", "return 2;")
        src.write_text(changed)
        assert request("reload 1")["proof_reused"] == 2
        assert request("call main")["value"] == 2
        # Changing a premise, or the theorem itself, must defeat reuse.
        for candidate in [changed.replace("#requires(x >= 0)", "#requires(x >= -1)"),
                          changed.replace("#prove(x >= 0)", "#prove(x > 0)"),
                          changed.replace("n==0", "n==1"),
                          changed.replace("#prove(n>0)", "n=0;#prove(n>0)"),
                          changed.replace("#prove(n>0)", "#prove(n>1)")]:
            src.write_text(candidate)
            fresh = report("check", src, status=1)
            update = request("reload 2")
            assert update["diagnostics"] == fresh["diagnostics"], update
            assert not update["ok"] and update["revision"] == 2
            assert request("call main")["value"] == 2
        src.write_text(changed.replace("n==0", "0==n"))
        fresh = report("check", src)
        recovered = request("reload 2")
        assert recovered["ok"] and recovered["diagnostics"] == fresh["diagnostics"]
        assert recovered["proof_reused"] == 1 and recovered["revision"] == 3
        print("quit", file=process.stdin, flush=True)
        assert process.wait(timeout=10) == 0

    # An unchanged total caller still depends on the bodies and guards
    # of all specialized helpers. Reject a bad edit before activating it.
    leaf = "i32 leaf(i32 x) #ensures(result==x){return x;}"
    chain = ("module nested; " + leaf + " i32 relay(i32 x){return leaf(x);}"
             "#terminates i32 top(){return relay(42);}i32 main(){return top();}")
    src.write_text(chain)
    with subprocess.Popen([CC, "live", src], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True) as process:
        assert json.loads(process.stdout.readline())["ok"]
        for bad in ("return x+1;", "return relay(x);", "return x/0;"):
            src.write_text(chain.replace("return x;", bad))
            fresh = report("check", src, status=1)
            update = request("reload 1")
            assert not update["ok"] and update["revision"] == 1, update
            assert update["diagnostics"] == fresh["diagnostics"]
            assert request("call main")["value"] == 42
        src.write_text(chain.replace("return x;", "return x+0;"))
        assert request("reload 1")["ok"]
        assert request("call main")["value"] == 42
        print("quit", file=process.stdin, flush=True)
        assert process.wait(timeout=10) == 0


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="c100 proof ") as tmp:
        for suite in (verify, exhaustive, fuzz, live):
            suite(Path(tmp))
    print("Proof, finite domains, invariant guards, fuzzing, replay and live proof invalidation passed")
