"""Unconditional bisection safety and conditional first-position proofs."""
from bisect import bisect_left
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
SEARCH = ROOT / "std/search.c100"
BASE = SEARCH.read_text().replace("module std.search;", "module lookup;")
NAME = "lower_bound"
GOALS = ["invariant-entry", "variant-bounds", "divisor-nonzero", "midpoint-safe", "index-safe",
         "increment-safe", "both-invariant-steps", "both-strict-decreases", "exit-bound", "termination"]
CONDITIONAL = {"assumption": "nondecreasing(a)", "predicate": "a[i]>=v",
               "checked": ["prefix-less", "suffix-at-least", "first-position", "absence"]}
OPS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
       "==": operator.eq, "!=": operator.ne}
PROBE = """
i32 probe() {
    i32[7] data = [-8, 1, 3, 3, 5, 7, 12];
    #check(lower_bound(view(data,2,2),3) == 0);
    return cast<i32>(lower_bound(view(data,1,6),3));
}
i32 main() { return probe(); }
"""

# Frozen v1 artifact for the example in module lookup.
LEGACY = b"""C100-CERT 1
profile checked-slice-v1 x86_64-pc-linux-gnu
rule slice-bisect-v1
module lookup
function lower_bound
forall a slice<i32> v i32 cursor usize64
requires true
lo=0 hi=a.len
while lo<hi
invariant lo<=hi&&hi<=a.len
decreases hi-lo
mid=lo+(hi-lo)/2
if a[mid]<v set lo=mid+1 continue
hi=mid
return lo
ensures result<=a.len
goals invariant-entry variant-bounds divisor-nonzero midpoint-safe index-safe increment-safe both-invariant-steps both-strict-decreases exit-bound termination
dependencies shared-slice-usize-v1 integer-bisection-v1
bis 1 1 7 0
bis 2 1 5 1
bis 11 1 3 1
bis 9 1 8 0
bis 13 1 6 1
bis 14 2 7 1
bis 15 1 5 1
bis 15 1 11 1
bis 15 1 7 0
bis 18 1 11 1
bis 8 1 7 0
bis 16 1 7 1
bis 5 1 4 1
"""


def run(*args, cc=CC, status=0, native=False):
    p = subprocess.run([cc, *args], cwd=folder, capture_output=True, timeout=30,
                       env=None if native else dict(os.environ, PATH=""))
    assert p.returncode == status, (args, p.returncode, p.stdout[:500], p.stderr[:500])
    return p.stdout


def report(*args, cc=CC, status=0):
    data = json.loads(run(*args, "--json", cc=cc, status=status))
    assert data["ok"] == (status == 0), data
    if status:
        assert not data.get("checked") and "conditional" not in data, data
    elif "rule" in data:
        assert data["checked"] == GOALS, data
        if data["rule"] == "slice-bisect-v2":
            assert data["conditional"] == CONDITIONAL
            assert {"sorted-interval-induction-v1","integer-total-order-v1"} <= set(data["trusted"])
        else:
            assert data["rule"] == "slice-bisect-v1" and "conditional" not in data
            assert "sorted-interval-induction-v1" not in data["trusted"]
        assert {"shared-slice-usize-v1", "integer-bisection-v1", "natural-division-v1",
                "nonnegative-linear-v1"} <= set(data["trusted"])
        assert data["scope"] == "typed-ast" and not data["whole_program"] and not data["native_code"]
    return data


def oracle():
    d = report("prove", SEARCH, "--strict", "--certify", NAME, "-o", proof)
    assert d["conditional"] == CONDITIONAL
    assert report("replay-proof", SEARCH, NAME, proof) == d
    assert report("prove", SEARCH, "--certificate-coverage")["functions"] == [d]
    report("check", SEARCH, *flags)
    # Exercise the extreme mathematical cursor range without materializing
    # large arrays. Check both backedges independently of all data values.
    maximum = (1 << 64) - 1
    for divisor in (2, 3, 2147483647):
        for length in (*range(12), maximum-1, maximum):
            for hi in (1, length//2, length):
                if not 0 < hi <= length:
                    continue
                for lo in (0, hi//2, hi-1):
                    mid = lo + (hi-lo)//divisor
                    assert lo <= mid < hi <= length and mid+1 <= maximum
                    for a, b in ((mid+1, hi), (lo, mid)):
                        assert a <= b <= length and b-a < hi-lo
        source.write_text(BASE.replace("/ 2;", f"/ {divisor};"))
        assert report(*issue) == report(*replay)
        assert f"bis 9 1 8 {divisor-2}\n" in proof.read_text()
    for sign, bits, op, end in itertools.product("iu", (8, 16, 32, 64), OPS, ("lo", "hi")):
        typed = BASE.replace("i32", sign+str(bits)).replace("] < key", f"] {op} key")
        source.write_text(typed.replace("return lo;", f"return {end};"))
        d = report(*issue)
        assert d["width"] == bits and d["signed"] == (sign == "i")
        assert ("conditional" in d) == (op == "<")
        assert d == report(*replay)
    # The safe loop may compare in any direction. A nonmonotone test
    # still has to terminate and match the two-way reference execution.
    values = [1, 3, 3, 5, 7]
    for op, compare in OPS.items():
        source.write_text(BASE.replace("] < key", f"] {op} key") + PROBE)
        report(*issue)
        lo, hi = 0, len(values)
        while lo < hi:
            mid = lo + (hi-lo)//2
            if compare(values[mid], 3):
                lo = mid+1
            else:
                hi = mid
        run("run", source, *flags, status=lo)
        for level in ("0", "2"):
            exe = folder / "run"
            run("build", source, *flags, "--opt", level, "-o", exe, native=True)
            run(cc=exe, status=lo)


def positions():
    # Compare directly with a first-position oracle. Deliberately keep
    # out-of-order sentinels outside the sorted subview.
    text = ["module lookup;"]
    checks, required = [], []
    count = 0
    for sign in "iu":
        low,high = (-(2**63),2**63-1) if sign == "i" else (0,2**64-1)
        raw = [high,low,low,1,1,5,high,high,low]
        checks.append(f"{sign}64[9] a{sign}={raw};")
        for div,end in itertools.product((2,3,2147483647),("lo","hi")):
            name = f"seek_{sign}_{div}_{end}"
            fn = BASE.split("module lookup;",1)[1].replace("i32",sign+"64").replace(NAME,name)
            text.append(fn.replace("/ 2;",f"/ {div};").replace("return lo;",f"return {end};"))
            for a,b,key in ((1,8,low),(1,8,high),(1,8,1),(1,8,2),(2,6,1),(3,5,1),
                            (3,5,low),(3,5,high),(4,4,5),(4,6,2),(5,6,5)):
                expected = bisect_left(raw[a:b],key)
                checks.append(f"#check({name}(view(a{sign},{a},{b}),{key})=={expected});")
                count += 1
            required.extend(["--require-cert",name,folder/name])
    # This unsorted input has its first qualifying value at 0, but the
    # search returns length 3. Bounds and termination still apply. No
    # runtime sort check or unconditional position assertion is inserted.
    checks.extend(["i64[3] unsorted=[9,1,2];",
                   "#check(seek_i_2_lo(view(unsorted,0,3),8)==3);"])
    source.write_text("\n".join(text+["i32 main(){",*checks,"return 0;}"]))
    for j in range(0,len(required),3):
        d = report("prove",source,"--certify",required[j+1],"-o",required[j+2])
        assert d["conditional"] == CONDITIONAL
    run("run",source,*required)
    for level in ("0","2"):
        exe = folder / "positions"
        run("build",source,*required,"--opt",level,"-o",exe,native=True)
        run(cc=exe)
    return count


def legacy():
    source.write_text(BASE+PROBE)
    args = [*issue,"--proof-cache",folder/"v2"]
    assert not report(*args)["cacheHit"]
    new = proof.read_bytes()
    slot, = (folder/"v2").iterdir()
    slot.write_bytes(LEGACY.replace(b"C100-CERT",b"C100-LEMMA").replace(b"module lookup",b"module *")
                     .replace(b"function lower_bound",b"function *"))
    assert not report(*args)["cacheHit"] and proof.read_bytes() == new
    assert report(*args)["cacheHit"]
    pin = ["--require-cert", NAME+"@slice-bisect-v2", proof]
    assert report("check",source,*pin)["requiredRule"] == "slice-bisect-v2"
    proof.write_bytes(LEGACY)
    assert report("check",source,*pin,status=1)["certificate"] == "rejected"
    assert report(*replay)["rule"] == "slice-bisect-v1"
    run("check",source,*flags)
    run("run",source,*flags,status=1)
    old_header,old_body = LEGACY.split(b"\nbis ",1)
    new_header,new_body = new.split(b"\nbis ",1)
    for forged in (old_header+b"\nbis "+new_body, new_header+b"\nbis "+old_body,
                   LEGACY.replace(b"bisect-v1",b"bisect-v2"), new.replace(b"bisect-v2",b"bisect-v1"),
                   LEGACY.replace(b"termination",b"termination first-position"),
                   LEGACY.replace(b"bis 14 2 7 1",b"bis 14 1 7 1")):
        proof.write_bytes(forged)
        assert report(*replay,status=1)["certificate"] == "rejected"
        run("check",source,*flags,status=1)
    proof.write_bytes(LEGACY)
    with start("live",source,*flags,cc=CC) as (p,read):
        assert read()["activeCertificate"]["revision"] == 1
        source.write_text(BASE.replace("] < key","] <= key")+PROBE)
        assert read("prepare 1")["proofJob"]["ticket"] == 1
        wait(read,1,"rejected")
        assert read("commit 1")["error"] == "certificate rejected"
        assert read("call probe")["value"] == 1
        quit_session(p)
    assert report(*replay,status=1)["certificate"] == "rejected"
    assert proof.read_bytes() == LEGACY


def mutate():
    source.write_text(BASE)
    report(*issue)
    original = proof.read_bytes()

    def reject(data):
        assert original != data
        proof.write_bytes(data)
        assert report(*replay, status=1)["certificate"] == "rejected"

    rows = [line for line in original.splitlines(keepends=True) if line.startswith(b"bis ")]
    assert len(rows) == len(set(rows)) == 29
    for row in rows:
        reject(original.replace(row, b""))
        for field in range(1, 5):
            words = row.split()
            words[field] = str(int(words[field])+1).encode()
            reject(original.replace(row, b" ".join(words)+b"\n"))
    reject(original.replace(rows[0]+rows[1], rows[1]+rows[0]))
    reject(original + rows[-1])
    reject(original[:-1])
    reject(original + b"\x00")
    reject(original.ljust(8193, b" "))
    for old, new in ((b"usize64", b"usize32"), (b"bisect-v2", b"bisect-v3"),
                     (b"sorted-interval-induction-v1", b"trust"),
                     (b"conditional 1 nondecreasing(a)\n", b""),
                     (b"nondecreasing(a)", b"nonincreasing(a)"),
                     (b"then result", b"ensures result"), (b"first i",b"last i"),
                     (b"suffix-at-least", b""), (b"a[j]>=v", b"a[j]>v"),
                     (b"a[i]>=v", b"a[i]==v"), (b"requires true", b"requires sorted"),
                     (b"signature 11",b"signature 10"), (b"index-safe", b""),
                     (b"bis ", b"ind "), (b"bis 1 ", b"bis 01 "), (b"bis 1 ", b"bis -1 "),
                     (b"bis 1 ", b"bis 2147483648 "), (b"bis 1 ", b"bis 2147483647 "),
                     (b"bis 14 2 7 1", b"bis 15 2 7 1")):
        reject(original.replace(old, new, 1))
    # Equal pivots must extend the suffix, including at a duplicate.
    # A rank excluded by sortedness cannot be used to infer a bound.
    reject(original.replace(rows[22],b"bis 1 1 1 3\n"))
    reject(original.replace(rows[22],b"bis 1 1 0 0\n"))
    reject(original.replace(rows[19],b"bis 0 1 1 3\n"))
    reject(original.replace(rows[21],rows[22]))
    reject(original.replace(rows[21]+rows[22],rows[22]+rows[21]))
    source.write_text(BASE.replace("i32","u32"))
    reject(original.replace(b"i32",b"u32"))
    source.write_text(BASE.replace("return lo;","return hi;"))
    reject(original.replace(b"return lo",b"return hi").replace(rows[12],b"bis 5 1 4 0\n"))
    source.write_text(BASE.replace("] < key","] <= key"))
    reject(original.replace(b"a[mid]<v",b"a[mid]<=v").replace(rows[13],b"bis 1 32 1 1\n"))
    # Rebind the actual changed goal and try to repair the witness too.
    # Replay skips ordinary symbolic search, so the kernel must catch this.
    for old, new, text, forged in (
        ("lo = 0;", "lo = 1;", b"lo=0", b"lo=1"),
        ("while (lo < hi)", "while (lo <= hi)", b"while lo<hi", b"while lo<=hi"),
        ("/ 2;", "/ 0;", b"(hi-lo)/2", b"(hi-lo)/0"),
        ("/ 2;", "/ 1;", b"(hi-lo)/2", b"(hi-lo)/1"),
        ("mid + 1", "mid + 0", b"mid+1", b"mid+0"),
        ("mid + 1", "mid + 2", b"mid+1", b"mid+2"),
        ("mid + 1", "mid + 2147483647", b"mid+1", b"mid+2147483647"),
    ):
        assert old in BASE
        source.write_text(BASE.replace(old, new, 1))
        amended = original.replace(text, forged)
        if new == "mid + 0":  # succeeds on preservation but fails strict decrease
            amended = amended.replace(rows[8], b"bis 15 1 7 1\n")
        if new == "mid + 2":
            amended = amended.replace(rows[10], b"bis 8 1 7 1\n")
        reject(amended)
    proof.write_bytes(original)
    for old, new in (
        ("#pure ", ""), ("#terminates", ""), ("result <=", "result <"),
        ("#ensures", "#requires(false) #ensures"), ("lo = 0;", "lo = 2147483648;"),
        ("hi = values.len;", "hi = lo;"), ("lo <= hi && ", ""), ("hi <=", "lo <="),
        ("#decreases(hi - lo)", "#decreases(hi)"), ("lo + (hi - lo)", "(lo + hi)"),
        ("(hi - lo) /", "(lo - hi) /"), ("/ 2;", "/ 2147483648;"),
        ("values[mid] < key","key > values[mid]"), ("values[mid] < key","values[mid] < values[mid]"),
        ("hi = mid;", "key = 0;hi = mid;"), ("continue;", "key = 0;continue;"),
        ("values[mid]", "values[hi]"), ("values[mid]", "values[mid + 1]"),
        ("lo = mid", "hi = mid"), ("continue;", "break;"), ("continue;", ""),
        ("hi = mid;", "hi = lo;"), ("hi = mid;", "hi = mid + 1;"),
        ("hi = mid;", "hi = mid; #check(false);"), ("return lo;", "return values.len;"),
    ):
        assert old in BASE
        source.write_text(BASE.replace(old, new, 1))
        assert report(*replay, status=1).get("certificate") == "unsupported", new
    for elem in ("usize", "isize"):
        source.write_text(BASE.replace("i32", elem))
        assert report(*replay, status=1)["certificate"] == "unsupported"
    source.write_text(BASE.replace("slice<i32>", "slice_mut<i32>"))
    assert report(*replay, status=1)["diagnostics"][0]["code"] == "E0600"
    source.write_text(BASE.replace("mid + 1", "mid + 0"))
    report(*issue, status=1)
    assert proof.read_bytes() == original


def cache():
    cached = [*issue, "--proof-cache", folder / "cache"]
    source.write_text(BASE)
    assert not report(*cached)["cacheHit"]
    bound = proof.read_bytes()
    source.write_text("// offset\n" + BASE.replace("values", "items"))
    assert report(*cached)["cacheHit"] and proof.read_bytes() == bound
    slot, = (folder / "cache").iterdir()
    lemma = slot.read_bytes()
    slot.write_bytes(lemma.replace(b"bis 14 2 7 1", b"bis 14 1 7 1"))
    assert not report(*cached)["cacheHit"] and slot.read_bytes() == lemma
    slot.write_bytes(lemma.replace(b"bis 1 1 2 4", b"bis 1 1 0 0"))
    assert not report(*cached)["cacheHit"] and slot.read_bytes() == lemma
    for old, new in (("] < key", "] <= key"), ("i32", "u32"), ("/ 2;", "/ 3;"),
                     ("return lo;", "return hi;")):
        source.write_text(BASE.replace(old, new))
        assert report(*replay, status=1)["certificate"] == "rejected"
        assert not report(*cached)["cacheHit"] and report(*cached)["cacheHit"]
    # A constructor with a bogus integer cut has no authority. Independent
    # replay and a cache hit both work with the constructor removed.
    cc = folder / "install/build/c100"
    tools = folder / "install/tools"
    cc.parent.mkdir(parents=True)
    tools.mkdir()
    shutil.copy2(CC, cc)
    shutil.copy2(ROOT / "tools/cert.c100", tools)
    maker = tools / "derive.c100"
    maker.write_text((ROOT / "tools/derive.c100").read_text().replace(
        "io_offer(14,2,7,1)", "io_offer(14,1,7,1)"))
    bound = proof.read_bytes()
    assert report(*issue, cc=cc, status=1)["certificate"] == "rejected"
    assert proof.read_bytes() == bound
    maker.write_text((ROOT / "tools/derive.c100").read_text().replace(
        "io_offer(pivot,rank,left,right)", "io_offer(pivot,rank,0,0)"))
    assert report(*issue, cc=cc, status=1)["certificate"] == "rejected"
    assert proof.read_bytes() == bound
    maker.unlink()
    assert report(*replay, cc=cc)["certificate"] == "checked"
    assert report(*cached, cc=cc)["cacheHit"]


def live(native):
    source.write_text(BASE + PROBE)
    report(*issue)
    option = ["--native"] if native else []
    with start("live",source,*flags,*option,cc=CC) as (p,read):
        assert read()["activeCertificate"]["function"] == NAME
        slot = read("handle probe")["handle"]
        assert read("call " + slot)["value"] == 1
        good = proof.read_bytes()
        proof.write_bytes(good.replace(b"bis 1 1 2 4",b"bis 1 1 1 3"))
        assert read("reload 1")["error"] == "certificate rejected"
        proof.write_bytes(good)
        source.write_text(BASE.replace("] < key", "] <= key") + PROBE)
        stale = read("reload 1")
        assert stale["revision"] == 1 and stale["error"] == "certificate rejected"
        assert read("call " + slot)["value"] == 1
        assert report(*issue)["rule"] == "slice-bisect-v1"
        good = proof.read_bytes()
        proof.write_bytes(good.replace(b"bis 9 1 8 0", b"bis 9 1 8 1"))
        assert read("reload 1")["error"] == "certificate rejected"
        assert read("call " + slot)["value"] == 1
        proof.write_bytes(good)
        assert read("reload 1")["activeCertificate"]["revision"] == 2
        assert read("call " + slot)["value"] == 3
        quit_session(p)
    source.write_text(BASE+PROBE)
    with start("live",source,"--derive-cert",NAME+"@slice-bisect-v2",*option,cc=CC) as (p,read):
        active = read()["activeCertificate"]
        assert active["evidence"] == "derived" and active["requiredRule"] == "slice-bisect-v2"
        # A valid safety-only proof of a different partition cannot meet
        # a first-position policy, even when the code remains compatible.
        source.write_text(BASE.replace("] < key", "] <= key")+PROBE)
        assert read("reload 1")["error"] == "certificate rejected"
        assert read("call probe")["value"] == 1
        source.write_text(BASE.replace("/ 2;","/ 3;")+PROBE)
        assert read("prepare 1")["proofJob"]["ticket"] == 1
        wait(read,1)
        assert read("commit 1")["revision"] == 2
        source.write_text(BASE.replace("return lo;","return values.len;")+PROBE)
        assert read("prepare 2")["proofJob"]["ticket"] == 2
        wait(read,2,"rejected")
        assert read("commit 2")["error"] == "certificate rejected"
        assert read("call probe")["value"] == 1
        quit_session(p)


with tempfile.TemporaryDirectory(prefix="checked bisection ") as tmp:
    folder = Path(tmp)
    source, proof = folder / "lookup.c100", folder / "lookup.cert"
    flags = ["--require-cert", NAME, proof]
    issue = ["prove", source, "--certify", NAME, "-o", proof]
    replay = ["replay-proof", source, NAME, proof]
    oracle()
    count = positions()
    legacy()
    mutate()
    cache()
    live(False)
    live(True)
print(f"Bisection replay passed 96 typed loops, {count} sorted searches, unsorted input, v1, forgeries and live edits")
