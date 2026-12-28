"""Independent slice induction, artifact binding, cache repair and live publication."""
import itertools
import json
import operator
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from test_live_certificate import start
from test_proof_jobs import quit_session, wait

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
MEM = ROOT / "std/mem.c100"
BOUNDS = ["invariant-entry", "variant-bounds", "index-safe", "invariant-step",
          "add-safe", "strict-decrease", "early-bound", "exit-bound", "termination"]
GOALS = BOUNDS + ["prefix-exclusion", "first-match", "absence"]
OPS = {"==": operator.eq, "!=": operator.ne, "<": operator.lt, "<=": operator.le,
       ">": operator.gt, ">=": operator.ge}
BASE = """module scan;
#pure #terminates usize seek(slice<u8> data,u8 value)
    #ensures(result<=data.len) {
    usize i=0;
    while(i<data.len) #invariant(i<=data.len) #decreases(data.len-i) {
        if(data[i]==value){return i;}
        i=i+1;
    }
    return data.len;
}
"""
ENTRY = """
i32 probe(){
    u8[6] raw=[3,1,2,3,4,3];
    #check(seek(view(raw,1,1),3)==0);
    return cast<i32>(seek(view(raw,1,5),3));
}
i32 main(){return probe();}
"""

# Frozen v1 artifact for BASE. Do not synthesize from the new header.
LEGACY = b"""C100-CERT 1
profile checked-slice-v1 x86_64-pc-linux-gnu
rule slice-scan-v1
module scan
function seek
forall a slice<u8> v u8 cursor usize64
requires true
i=0
while i<a.len
invariant i<=a.len
decreases a.len-i
if a[i]==v return i
i=i+1
return a.len
ensures result<=a.len
goals invariant-entry variant-bounds index-safe invariant-step add-safe strict-decrease early-bound exit-bound termination
dependencies shared-slice-usize-v1 linear-induction-v1
ind 1 1 6 0
ind 2 1 3 1
ind 5 1 6 0
ind 10 1 6 0
ind 11 1 2 1
ind 11 1 6 0
ind 10 1 6 1
ind 4 1 7 1
"""


def run(*args, status=0, cc=CC, native=False):
    p = subprocess.run([cc, *args], cwd=folder, capture_output=True, timeout=20,
                       env=None if native else dict(os.environ, PATH=""))
    assert p.returncode == status, (args, p.returncode, p.stdout[:500], p.stderr[:500])
    return p.stdout


def report(*args, status=0, cc=CC):
    d = json.loads(run(*args, "--json", status=status, cc=cc))
    assert d["ok"] == (status == 0), d
    if status == 0 and d.get("rule"):
        assert d["rule"] == "slice-scan-v2" and d["checked"] == GOALS, d
        assert {"integer-total-order-v1", "first-match-induction-v1", "linear-induction-v1",
                "shared-slice-usize-v1"} <= set(d["trusted"])
        assert d["predicate"] in {f"a[i]{op}v" for op in OPS}
        assert d["scope"] == "typed-ast" and not d["whole_program"] and not d["native_code"]
    if status:
        assert not d.get("checked") and "predicate" not in d
    return d


def oracle():
    d = report("prove", MEM, "--certify", "find_byte", "-o", proof, "--strict")
    assert d == report("replay-proof", MEM, "find_byte", proof)
    assert d["predicate"] == "a[i]==v"
    rows = report("prove", MEM, "--certificate-coverage")["functions"]
    assert d == next(row for row in rows if row["function"] == "find_byte")
    for name in ("fill", "compare", "equal"):
        assert report("replay-proof", MEM, name, proof, status=1)["certificate"] == "rejected"
    for sign, width, op, end in itertools.product("iu", (8,16,32,64), OPS, ("i","data.len")):
        typed = BASE.replace("u8", sign+str(width)).replace("==", op)
        source.write_text(typed.replace("return data.len;", f"return {end};"))
        checked = report(*issue)
        assert checked["width"] == width and checked["signed"] == (sign == "i")
        assert checked["predicate"] == f"a[i]{op}v"
        assert checked == report(*replay)
    # Exercise duplicate matches, empty and offset views, and absence
    # at signed and unsigned extremes with all twelve certificates active.
    text = ["module scan;"]
    body, required = [], []
    count = 0
    for sign in "iu":
        t = sign+"64"
        lo,hi = (-(2**63),2**63-1) if sign=="i" else (0,2**64-1)
        raw = [hi,lo,1,1,hi,lo,hi]
        body.append(f"{t}[7] a{sign}={raw};")
        for j,(op,compare) in enumerate(OPS.items()):
            name = f"scan_{sign}{j}"
            fn = BASE.split("\n",1)[1].replace("seek",name).replace("u8",t).replace("==",op)
            if j%2:
                fn = fn.replace("return data.len;", "return i;")
            text.append(fn)
            for a,b,value in [(0,7,hi),(1,5,1),(2,4,1),(4,6,lo),(6,6,1),(1,4,hi)]:
                expected = next((i for i,v in enumerate(raw[a:b]) if compare(v,value)), b-a)
                body.append(f"#check({name}(view(a{sign},{a},{b}),{value})=={expected});")
                count += 1
            required.extend(["--require-cert",name,folder/name])
    source.write_text("\n".join(text+["i32 main(){",*body,"return 0;}"]))
    for j in range(0,len(required),3):
        report("prove",source,"--certify",required[j+1],"-o",required[j+2])
    run("run",source,*required)
    for level in ("0", "2"):
        exe = folder / "scan"
        run("build",source,*required,"--opt",level,"-o",exe,native=True)
        run(cc=exe)
    return count


def legacy():
    source.write_text(BASE+ENTRY)
    args = [*issue,"--proof-cache",folder/"v2"]
    assert not report(*args)["cacheHit"]
    new = proof.read_bytes()
    slot, = (folder/"v2").iterdir()
    # Even a valid old lemma in the new slot must miss, never upgrade.
    slot.write_bytes(LEGACY.replace(b"C100-CERT",b"C100-LEMMA")
                     .replace(b"module scan",b"module *").replace(b"function seek",b"function *"))
    assert not report(*args)["cacheHit"] and proof.read_bytes() == new
    assert report(*args)["cacheHit"]
    proof.write_bytes(LEGACY)
    old = json.loads(run(*replay,"--json"))
    assert old["checked"] == BOUNDS and old["rule"] == "slice-scan-v1"
    assert "predicate" not in old and "first-match-induction-v1" not in old["trusted"]
    run("check",source,*flags)
    run("run",source,*flags,status=2)
    old_header,old_body = LEGACY.split(b"\nind ",1)
    new_header,new_body = new.split(b"\nind ",1)
    for forged in (old_header+b"\nind "+new_body, new_header+b"\nind "+old_body,
                   LEGACY.replace(b"scan-v1",b"scan-v2"), new.replace(b"scan-v2",b"scan-v1"),
                   LEGACY.replace(b"termination",b"termination first-match"),
                   LEGACY.replace(b"ind 1 1 6 0",b"ind 1 1 6 1")):
        proof.write_bytes(forged)
        assert report(*replay,status=1)["certificate"] == "rejected"
        run("check",source,*flags,status=1)
    proof.write_bytes(LEGACY)
    # The background job must replay the frozen legacy evidence against
    # the candidate, with no fallback to newly derived v2 evidence.
    with start("live",source,*flags,cc=CC) as (p,read):
        assert read()["activeCertificate"]["revision"] == 1
        source.write_text(BASE.replace("==","!=")+ENTRY)
        assert read("prepare 1")["proofJob"]["ticket"] == 1
        wait(read,1,"rejected")
        assert read("commit 1")["error"] == "certificate rejected"
        assert read("call probe")["value"] == 2
        quit_session(p)
    assert report(*replay,status=1)["certificate"] == "rejected"
    assert proof.read_bytes() == LEGACY


def pinned():
    source.write_text(BASE+ENTRY)
    report(*issue)
    original=proof.read_bytes()
    v1=["--require-cert","seek@slice-scan-v1",proof]
    v2=["--require-cert","seek@slice-scan-v2",proof]
    for name in ("@slice-scan-v1","seek@","seek@@slice-scan-v2",
                 "seek@unsupported","seek@slice-scan","seek@slice-scan-v3"):
        run("check",source,"--require-cert",name,proof,status=2)
    run("check",source,*v2,*v1,status=2)
    run("check",source,*flags,*v2,status=2)
    assert report("check",source,*v2)["requiredRule"]=="slice-scan-v2"
    failed=report("check",source,*v1,status=1)
    assert failed["certificate"]=="rejected" and failed["requiredRule"]=="slice-scan-v1"
    assert report("check",source,"--require-cert","seek@slice-fill-v1",proof,
                  status=1)["certificate"]=="rejected"
    # A populated native cache cannot satisfy a policy on the caller's
    # behalf. Keep both the old executable and its cache on rejection.
    out=folder/"pinned"
    build=["build",source,"--cache",folder/"build-cache","-o",out]
    run(*build,*v2,native=True)
    binary=out.read_bytes()
    def cache_records():
        return {f:f.read_bytes() for f in (folder/"build-cache").glob("*/*.bin")}
    before=cache_records()
    assert before
    proof.write_bytes(LEGACY)
    run(*build,*v2,status=1)
    assert out.read_bytes()==binary and cache_records()==before
    assert report("check",source,*v1)["certificate"]=="checked"
    assert report("check",source,*v2,status=1)["certificate"]=="rejected"
    run("run",source,*v2,status=1)
    # The second item is not attempted after a wrong root rule.
    result=report("check",source,*v2,"--require-cert","probe",folder/"missing",status=1)
    assert result["certificates"]==[
        {"function":"seek","status":"rejected","requiredRule":"slice-scan-v2"},
        {"function":"probe","status":"skipped"}]
    for native in (False,True):
        source.write_text(BASE+ENTRY)
        proof.write_bytes(original)
        with start("live",source,*v2,*(["--native"] if native else []),cc=CC) as (p,read):
            assert read()["activeCertificate"]["requiredRule"]=="slice-scan-v2"
            source.write_text(BASE+ENTRY.replace("return cast","return 1+cast"))
            proof.write_bytes(LEGACY)
            assert read("reload 1")["error"]=="certificate rejected"
            assert read("prepare 1")["proofJob"]["ticket"]==1
            proof.write_bytes(original)
            wait(read,1,"rejected")
            assert read("commit 1")["error"]=="certificate rejected"
            assert read("call probe")["value"]==2
            assert read("prepare 1")["proofJob"]["ticket"]==2
            wait(read,2)
            assert read("commit 2")["activeCertificate"]["revision"]==2
            assert read("call probe")["value"]==3
            quit_session(p)
    # In-memory issuance always constructs the current rule.
    with start("live",source,"--derive-cert",v2[1],cc=CC) as (p,read):
        row=read()["activeCertificate"]
        assert row["requiredRule"]=="slice-scan-v2" and row["evidence"]=="derived"
        quit_session(p)
    with start("live",source,"--derive-cert",v1[1],cc=CC) as (p,read):
        row=read()
        assert row["revision"]==0 and row["error"]=="certificate rejected",row
        assert p.wait(timeout=15)==1


def mutate():
    source.write_text(BASE)
    report(*issue)
    original = proof.read_bytes()

    def reject(data):
        assert data != original
        proof.write_bytes(data)
        d = report(*replay, status=1)
        assert d.get("certificate") == "rejected" and d["checked"] == [], d

    rows = [r for r in original.splitlines(keepends=True) if r.startswith(b"ind ")]
    assert len(set(rows)) == len(rows) == 15
    for row in rows:
        reject(original.replace(row, b""))
        for field in range(1,5):
            words = row.split()
            words[field] = str(int(words[field]) + 1).encode()
            reject(original.replace(row, b" ".join(words) + b"\n"))
    reject(original.replace(rows[1]+rows[2], rows[2]+rows[1]))
    reject(original + rows[0])
    for a,b in ((b"usize64", b"usize32"), (b"ind ", b"lin "), (b"scan-v2", b"scan-v3"),
                (b"first-match-induction-v1", b"guess"), (b"ind 1 ", b"ind 01 "),
                (b"ind 1 ", b"ind 2147483648 "), (b"ind 1 ", b"ind 2147483647 "),
                (b"index-safe ", b""), (b"result<=", b"result<"),
                (b"absence", b""), (b"first j", b"last j"), (b"[0,a.len)",b"[1,a.len)"),
                (b"a[j]==v",b"a[j]!=v"), (b"signature 10",b"signature 11")):
        reject(original.replace(a, b, 1))
    # Rebind every source-dependent header field to a different typed
    # test. Even a trace with the correct new operator IDs must check
    # the truth table, actual element type, and final return.
    source.write_text(BASE.replace("==","!="))
    changed = original.replace(b"==v",b"!=v")
    for row in rows[11:14]:
        changed = changed.replace(row,row.replace(b" 4 ",b" 5 "))
    reject(changed)
    source.write_text(BASE.replace("u8","i8"))
    reject(original.replace(b"u8",b"i8"))
    source.write_text(BASE.replace("return data.len;","return i;"))
    reject(original.replace(b"return a.len",b"return i").replace(rows[7],b"ind 4 1 7 0\n"))
    source.write_text(BASE)
    reject(original.replace(rows[11]+rows[12],rows[12]+rows[11]))
    reject(original.replace(rows[12],rows[13]))
    # Rebind the exact header AND adapt the evidence to an unsafe loop.
    # Replay must reject each typed counterexample without symbolic search.
    for old, new, text, amended in (
        ("i=0;", "i=1;", b"i=0\n", b"i=1\n"),
        ("i<data.len", "i<=data.len", b"while i<a.len", b"while i<=a.len"),
        ("i=i+1", "i=i+0", b"i=i+1", b"i=i+0"),
        ("i=i+1", "i=i+2", b"i=i+1", b"i=i+2"),
        ("i=i+1", "i=i+2147483647", b"i=i+1", b"i=i+2147483647"),
    ):
        source.write_text(BASE.replace(old, new, 1))
        forged = original.replace(text, amended)
        if new == "i=i+0":  # invariant preserved, variant unchanged
            forged = forged.replace(rows[3], b"ind 10 1 6 1\n")
        reject(forged)
    proof.write_bytes(original)
    for old,new in (
        ("#pure ", ""), ("#terminates ", ""), ("slice<u8>", "slice_mut<u8>"),
        ("#ensures", "#requires(false) #ensures"), ("result<=", "result<"),
        ("#invariant(i<=data.len)", ""), ("i<=data.len", "i<data.len"),
        ("data.len-i", "data.len"), ("data[i]", "data[i+1]"), ("data[i]", "value"),
        ("data[i]==value","value==data[i]"), ("data[i]==value","data[i]==data[i]"),
        ("i=i+1;", "value=0;i=i+1;"), ("i=i+1;", "if(i==0){return i;}i=i+1;"),
        ("return i;", "return data.len;"), ("i=i+1;", "i=i+1;continue;"),
        ("i=i+1;", "break;"), ("i=i+1;", "i=1+i;"), ("return data.len;", "return 0;"),
        ("{return i;}", "{return i;}else{}"), ("usize i=0;", "usize i=0;#check(true);"),
    ):
        assert old in BASE
        source.write_text(BASE.replace(old,new,1))
        d = report(*replay, status=1)
        if new == "slice_mut<u8>":
            assert d["diagnostics"][0]["code"] == "E0600", d
        else:
            assert d.get("certificate") == "unsupported", (new,d)
    source.write_text(BASE.replace("i=i+1","i=i+0"))
    report(*issue, status=1)
    assert proof.read_bytes() == original


def cache():
    cache_dir = folder / "proofs"
    args = [*issue, "--proof-cache", cache_dir]
    source.write_text(BASE)
    assert not report(*args)["cacheHit"]
    original = proof.read_bytes()
    source.write_text("// moved\n" + BASE.replace("data","items"))
    assert report(*args)["cacheHit"] and proof.read_bytes() == original
    slot, = cache_dir.iterdir()
    slot.write_bytes(slot.read_bytes().replace(b"ind 11 1 6 0", b"ind 11 1 6 1"))
    assert not report(*args)["cacheHit"] and proof.read_bytes() == original
    slot.write_bytes(slot.read_bytes().replace(b"ind 1 4 1 14", b"ind 1 4 2 11"))
    assert not report(*args)["cacheHit"] and proof.read_bytes() == original
    for changed in (BASE.replace("==","!="), BASE.replace("u8","i8"),
                    BASE.replace("return data.len;", "return i;")):
        source.write_text(changed)
        assert report(*replay, status=1)["certificate"] == "rejected"
        assert not report(*args)["cacheHit"] and report(*args)["cacheHit"]
    driver = folder/"install/build/c100"
    tools = folder/"install/tools"
    driver.parent.mkdir(parents=True)
    tools.mkdir()
    shutil.copy2(CC, driver)
    shutil.copy2(ROOT/"tools/cert.c100", tools/"cert.c100")
    maker = (ROOT/"tools/derive.c100").read_text()
    (tools/"derive.c100").write_text(maker.replace("io_offer(base+11,1,base+6,drop)", "io_offer(base+11,1,base+6,1)"))
    before = proof.read_bytes()
    assert report(*issue, cc=driver, status=1)["certificate"] == "rejected"
    assert proof.read_bytes() == before
    (tools/"derive.c100").write_text(maker.replace("io_offer(rank,op,1,14)", "io_offer(rank,op,2,11)"))
    assert report(*issue, cc=driver, status=1)["certificate"] == "rejected"
    assert proof.read_bytes() == before
    (tools/"derive.c100").unlink()
    assert report(*replay, cc=driver)["certificate"] == "checked"


def live(native):
    source.write_text(BASE + ENTRY)
    report(*issue)
    option = ["--native"] if native else []
    with start("live",source,*flags,*option,cc=CC) as (p,read):
        assert read()["activeCertificate"]["function"] == "seek"
        assert read("call probe")["value"] == 2
        source.write_text(BASE.replace("==","!=") + ENTRY)
        old = read("reload 1")
        assert old["revision"] == 1 and old["error"] == "certificate rejected", old
        assert read("call probe")["value"] == 2
        report(*issue)
        good = proof.read_bytes()
        for bad in (good.replace(b"ind 5 1 6 0",b"ind 5 1 6 1"),
                    good.replace(b"ind 1 5 2 11",b"ind 1 5 1 14")):
            assert good != bad
            proof.write_bytes(bad)
            assert read("reload 1")["error"] == "certificate rejected"
            assert read("call probe")["value"] == 2
        proof.write_bytes(good)
        assert read("reload 1")["activeCertificate"]["revision"] == 2
        assert read("call probe")["value"] == 0
        quit_session(p)
    source.write_text(BASE+ENTRY)
    with start("live",source,"--derive-cert","seek",*option,cc=CC) as (p,read):
        assert read()["activeCertificate"]["evidence"] == "derived"
        source.write_text(BASE.replace("==",">")+ENTRY)
        assert read("prepare 1")["proofJob"]["ticket"] == 1
        wait(read,1)
        assert read("commit 1")["revision"] == 2
        assert read("call probe")["value"] == 3
        source.write_text(BASE.replace("return i;", "return data.len;")+ENTRY)
        assert read("prepare 2")["proofJob"]["ticket"] == 2
        wait(read,2,"rejected")
        assert read("commit 2")["error"] == "certificate rejected"
        assert read("call probe")["value"] == 3
        quit_session(p)


with tempfile.TemporaryDirectory(prefix="scan certificate ") as tmp:
    folder = Path(tmp)
    source, proof = folder/"scan.c100", folder/"seek.cert"
    issue = ["prove",source,"--certify","seek","-o",proof]
    replay = ["replay-proof",source,"seek",proof]
    flags = ["--require-cert","seek",proof]
    count = oracle()
    legacy()
    pinned()
    mutate()
    cache()
    live(False)
    live(True)
print(f"First-match replay passed 96 typed scans, {count} cases, v1 compatibility, forgeries, cache and live checks")
