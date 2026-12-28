"""Replay slice equality using the actual, independently checked comparison."""
from itertools import product
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from test_live_certificate import CC, REJECTED, run, start
from test_proof_jobs import quit_session, wait

ROOT = Path(__file__).resolve().parents[1]
MEM = ROOT/"std/mem.c100"
ISOLATED = dict(os.environ, PATH="")
GOALS = ["comparison-replayed", "argument-binding", "unequal-length-exit",
         "equal-length-call", "termination", "true-implies-equal-lengths", "slice-equality"]
CMP = """pub #pure #terminates i32 cmp(slice<u8> a, slice<u8> b)
    #ensures(-1<=result && result<=1)
    #ensures(result!=0 || a.len==b.len) {
    usize i=0;
    while(i<a.len && i<b.len) #invariant(i<=a.len && i<=b.len) #decreases(a.len-i) {
        u8 x=a[i];
        u8 y=b[i];
        if(x<y){return -1;}
        if(x>y){return 1;}
        i=i+1;
    }
    if(a.len<b.len){return -1;}
    if(a.len>b.len){return 1;}
    return 0;
}
"""
EQUAL = """#pure #terminates bool same(slice<u8> a,slice<u8> b)
    #ensures(!result || a.len==b.len) {
    if(a.len!=b.len){return false;}
    return cmp(a,b)==0;
}
"""
LOCAL = "module local;\n"+CMP+EQUAL
LIB = "module order;\n"+CMP
UPDATE = LIB.replace("i=i+1", "i=1+i")
APP = "module app;\nimport order;\n"+EQUAL.replace("cmp(", "order.cmp(")
PROBE = """
i32 probe(){
    u8[3] x=[1,1,2];
    if(same(view(x,0,2),view(x,1,3))){return 0;}
    return 42;
}
i32 main(){return probe();}
"""


def issue(status=0, cache=None):
    option = [] if cache is None else ["--proof-cache", cache]
    return report("prove", app, "--certify", "same", "-o", proof, *option, status=status)


def replay(status=0):
    return report("replay-proof", app, "same", proof, status=status)


def report(*args, status=0):
    data = json.loads(run(*args, "--json", status=status, env=ISOLATED))
    assert data["ok"] == (status == 0), data
    if not status:
        assert data["rule"] == "slice-equal-v1" and data["checked"] == GOALS, data
        assert data["scope"] == "typed-ast" and data["profile"] == "checked-slice-v1"
        assert not data["whole_program"] and not data["native_code"]
        assert {"slice-compare-v1", "lexicographic-induction-v1",
                "equality-substitution-v1"} <= set(data["trusted"])
        child, = data["dependencies"]
        assert child["rule"] == "slice-compare-v1", child
    else:
        assert not data.get("checked"), data
    return data


def typed():
    d = report("prove", MEM, "--strict", "--certify", "equal", "-o", proof)
    assert d["dependencies"] == [dict(module="std.mem", function="compare", rule="slice-compare-v1")]
    assert d == report("replay-proof", MEM, "equal", proof)
    run("check", MEM, "--require-cert", "equal", proof)
    run("replay-proof", MEM, "compare", proof, status=1)
    for sign, width, guard, args, reverse in product(
            "iu", (8,16,32,64), ("a.len!=b.len", "b.len!=a.len"), ("a,b", "b,a"), (0,1)):
        call = f"cmp({args})"
        source = LOCAL.replace("a.len!=b.len", guard).replace(
            "cmp(a,b)==0", "0=="+call if reverse else call+"==0")
        app.write_text(source.replace("u8", sign+str(width)))
        d = issue()
        assert d["width"] == width and d["signed"] == (sign == "i") and d == replay()
        assert d["dependencies"][0]["module"] == "local"
    # Exercise empty, overlapping, identical, prefix and differing views
    # through both call orders. Compare each result to Python list equality.
    for kind, low, high, args in (("i64",-2**63,2**63-1,"a,b"), ("u64",0,2**64-1,"b,a")):
        buf = [low,high,low,high,high]
        views = [(0,0),(5,5),(0,1),(0,2),(2,4),(0,4),(2,5),(3,5)]
        code = [LOCAL.replace("u8",kind).replace("cmp(a,b)",f"cmp({args})"),
                "i32 main(){", f"{kind}[5] buf={buf};"]
        for (a,b),(c,d) in product(views,repeat=2):
            want = str(buf[a:b] == buf[c:d]).lower()
            code.append(f"#check(same(view(buf,{a},{b}),view(buf,{c},{d}))=={want});")
        app.write_text("\n".join(code)+"return 0;}")
        issue()
        run("run", app, *flags)
        for level in ("0","2"):
            run("build", app, *flags, "--opt", level, "-o", folder/"program")
            subprocess.run([folder/"program"], check=True, timeout=5)


def mutations():
    app.write_text(APP)
    leaf.write_text(LIB)
    issue()
    original = proof.read_text()
    rows = original.splitlines(keepends=True)
    lex = [r for r in rows if r.startswith("lex ")]
    equ = [r for r in rows if r.startswith("equ ")]
    assert len(lex) == 20 and len(equ) == 6

    def reject(data):
        assert data != original
        proof.write_text(data)
        assert replay(1)["certificate"] == "rejected"

    for row in lex+equ:
        reject(original.replace(row,""))
        for at in range(1,5):
            words = row.split()
            words[at] = str(int(words[at])+1)
            reject(original.replace(row, " ".join(words)+"\n"))
    for old, changed in (
        ("module order", "module alt"), ("function cmp", "function other"),
        ("call order order cmp", "call order order fake"), ("slice<u8>", "slice<i8>"),
        ("C100-DEPENDENCY 1","C100-DEPENDENCY 2"), ("signature 11", "signature 3"),
        ("slice-compare-v1", "slice-scan-v1"), ("equality-substitution-v1", "trusted"),
        ("ensures !result", "ensures result"), ("i=i+1", "i=i+2"),
        (equ[0], "equ 011 0 1 8\n"), (equ[0], "equ 2147483648 0 1 8\n"),
        (equ[1]+equ[2], equ[2]+equ[1]), (lex[-1]+equ[0], equ[0]+lex[-1]),
    ):
        reject(original.replace(old,changed,1))
    reject(original.split("C100-DEPENDENCY")[0]+"".join(equ))
    reject(original+equ[-1])
    # Rebind the wrapper and forge matching execution traces. In particular
    # comparing a slice with itself would accept every equal-length pair.
    for old, new, header, changed, fake in (
        ("cmp(a,b)", "cmp(a,a)", "cmp a b", "cmp a a", {0:"11 0 0 8",3:"1 1 1 1",5:"1 1 1 1"}),
        ("cmp(a,b)", "cmp(b,b)", "cmp a b", "cmp b b", {0:"11 1 1 8",3:"1 1 1 1",5:"1 1 1 1"}),
        ("return false", "return true", "return false", "return true", {1:"0 3 0 1",2:"2 3 0 1"}),
        ("a.len!=b.len", "a.len<b.len", "a.len!=b.len", "a.len<b.len", {2:"2 2 1 0"}),
        ("==0", "!=0", "order==0", "order!=0", {3:"1 0 1 1",4:"1 1 1 0",5:"1 2 1 1"}),
        ("==0", "==1", "order==0", "order==1", {4:"1 1 1 0",5:"1 2 1 1"}),
    ):
        assert old in APP and header in original
        app.write_text(APP.replace(old,new))
        forged = original.replace(header, changed)
        for i, fields in fake.items():
            forged = forged.replace(equ[i], "equ "+fields+"\n")
        reject(forged)
        data = issue(1)
        if old == "return false":
            # This edit refutes the declared postcondition. Ordinary proof
            # checking blocks issuance before the constructor is invoked.
            assert [d["code"] for d in data["diagnostics"]] == ["E0700", "E0701"], data
        else:
            assert data["certificate"] == "rejected", data
        assert proof.read_text() == forged
    app.write_text(APP)
    # The callee satisfies its written clauses even after returning +1
    # on a smaller element. Reconstruct the new dependency and edit the
    # affected row to agree with the wrong sign. The wrapper cannot rely
    # on a claim of successful replay or a proof of just the contract.
    leaf.write_text(LIB.replace("x<y){return -1", "x<y){return 1"))
    forged = original.replace("x<y return -1","x<y return 1").replace(lex[15],"lex 0 0 0 2\n")
    reject(forged)
    data = issue(1)
    assert data.get("certificate") == "rejected" and proof.read_text() == forged, data
    proof.write_text(original)
    # This implementation also meets both declared clauses. It never
    # returns zero and cannot establish the required comparison theorem.
    leaf.write_text(LIB[:LIB.index("    usize i")]+"    return 1;\n}\n")
    run("prove", leaf, "--strict")
    assert replay(1)["certificate"] == "unsupported"
    leaf.write_text(LIB)
    for old, new in (
        ("#pure ", ""), ("#terminates ", ""), ("!result","result"),
        ("a.len==b.len","b.len==b.len"), ("#ensures", "#requires(false) #ensures"),
        ("#ensures", "#ensures(true) #ensures"), ("return false;", "return a.len==b.len;"),
        ("if(", "#check(true); if("), ("return order", "#check(false); return order"),
        ("return order.cmp(a,b)==0;", "return false;"),
        ("order.cmp(a,b)==0", "order.cmp(a,b)==order.cmp(a,b)"),
        ("order.cmp(a,b)==0", "order.cmp(a,b)+0==0"),
        ("return order.cmp", "auto f=order.cmp; return f"),
    ):
        assert old in APP
        app.write_text(APP.replace(old,new))
        assert replay(1).get("certificate") == "unsupported", (old,new)


def cache_and_binding():
    cache = folder/"lemmas"
    app.write_text(APP)
    leaf.write_text(LIB)

    def expect(hits, child):
        data = issue(cache=cache)
        assert data["lemmas"] == 2 and data["lemmaHits"] == hits, data
        assert data["cacheHit"] == (hits == 2) == (data["derive_ns"] == 0)
        assert data["dependencies"][0]["cacheHit"] == child
        assert data["replay_ns"] > 0

    expect(0,False)
    bound = proof.read_bytes()
    expect(2,True)
    # A caller hit cannot hide corrupted dependency rows and vice versa.
    for slot in list(cache.iterdir()):
        saved = slot.read_bytes()
        slot.write_bytes(saved[:-2]+b"9\n")
        expect(1,b"rule slice-equal-v1" in saved)
        assert slot.read_bytes() == saved and proof.read_bytes() == bound
    leaf.write_text("// moved\n"+LIB+"i32 unused(){return 3;}")
    expect(2,True)
    assert proof.read_bytes() == bound
    leaf.write_text(UPDATE)
    assert replay(1)["certificate"] == "rejected"
    expect(0,False)
    expect(2,True)
    app.write_text(APP.replace("cmp(a,b)", "cmp(b,a)"))
    assert replay(1)["certificate"] == "rejected"
    expect(1,True)
    # Retarget the call to an equivalent declaration. A universal child
    # lemma can be reused but the artifact still names the actual target.
    (folder/"other.c100").write_text(UPDATE.replace("module order", "module other"))
    app.write_text(APP.replace("order", "other").replace("cmp(a,b)", "cmp(b,a)"))
    assert replay(1)["certificate"] == "rejected"
    expect(1,True)
    assert replay()["dependencies"][0]["module"] == "other"
    driver, tools = folder/"install/build/c100", folder/"install/tools"
    driver.parent.mkdir(parents=True)
    tools.mkdir()
    shutil.copy2(CC, driver)
    shutil.copy2(ROOT/"tools/cert.c100", tools/"cert.c100")
    maker = (ROOT/"tools/derive.c100").read_text()
    # A defective constructor substitutes a duplicated first argument.
    (tools/"derive.c100").write_text(maker.replace("io_offer(11,io_goal(7),io_goal(8),",
                                                  "io_offer(11,io_goal(7),io_goal(7),"))
    old = proof.read_bytes()
    bad = subprocess.run([driver,"prove",app,"--certify","same","-o",proof,"--json"],
                         capture_output=True,env=ISOLATED,timeout=10)
    assert bad.returncode == 1 and json.loads(bad.stdout)["certificate"] == "rejected"
    assert proof.read_bytes() == old
    (tools/"derive.c100").unlink()
    subprocess.run([driver,"replay-proof",app,"same",proof], check=True,env=ISOLATED,timeout=10,
                   capture_output=True)


def live(native):
    app.write_text(APP+PROBE)
    leaf.write_text(LIB)
    issue()
    with start("live",app,*flags,*(["--native"] if native else [])) as (p, read):
        assert read()["activeCertificate"]["function"] == "same"
        assert read("call probe")["value"] == 42
        leaf.write_text(UPDATE)
        assert read("reload 1")["error"] == REJECTED
        assert read("prepare 1")["proofJob"]["ticket"] == 1
        issue()
        wait(read,1,"rejected")
        assert read("commit 1")["error"] == REJECTED
        app.write_text(APP+PROBE.replace("42","43"))
        assert read("prepare 1")["proofJob"]["ticket"] == 2
        wait(read,2)
        leaf.write_text(UPDATE+"// edited while pending\n")
        assert read("commit 2")["error"] == "stale inputs"
        assert read("call probe")["value"] == 42
        assert read("reload 1")["activeCertificate"]["revision"] == 2
        assert read("call probe")["value"] == 43
        quit_session(p)


with tempfile.TemporaryDirectory(prefix="slice equality ") as tmp:
    folder = Path(tmp)
    app, leaf, proof = folder/"app.c100", folder/"order.c100", folder/"proof"
    flags = ["--require-cert", "same", proof]
    typed()
    mutations()
    cache_and_binding()
    live(False)
    live(True)
print("Equality replay passed 64 typed wrappers, imported comparison, forged paths, cache and live edits")
