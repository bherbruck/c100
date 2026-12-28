"""Check first rejection, complete predicate binding and exact publication policies."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from test_live_certificate import CC, REJECTED, start

ROOT = Path(__file__).resolve().parents[1]
RULE = "byte-prefix-v1"
PRED = "byte-predicate-v1"
CLAIMS = ["predicate-replayed", "exact-accepted-set", "start-bound", "index-safe",
          "add-safe", "invariant-step", "strict-decrease", "result-bounds",
          "first-rejected", "exhaustion", "termination"]
DIGITS = set(range(48, 58))
BYTE = set(range(256))
BOUNDED = """usize test(slice<u8> a, usize s)
    #requires(s<=a.len) #ensures(s<=result && result<=a.len) {
    usize i=s;
    while(i<a.len && p(a[i])) #invariant(s<=i && i<=a.len) #decreases(a.len-i) {
        i=i+1;
    }
    return i;
}
"""
CLAMPED = """usize test(slice<u8> a, usize i) {
    if(i>a.len){return a.len;}
    while(i<a.len && p(a[i])) #invariant(i<=a.len) #decreases(a.len-i) {
        i=i+1;
    }
    return i;
}
"""
MODULE = "module app;\n"
LOCAL = MODULE+"bool p(u8 x){return x>=48 && x<=57;}\n"
IMPORTED = MODULE+"import leaf;\nbool p(u8 x){return leaf.part(x) && x<=57;}\n"
LEAF = "module leaf; pub bool part(u8 x){return x>=48;}\n"
PROBE = """i32 probe(){u8[3] a=[48,49,20];return cast<i32>(test(view(a,0,3),0));}
i32 main(){#check(probe()==2);return 0;}
"""


def request(*args, status=0, driver=CC, native=False):
    p = subprocess.run([driver, *args], cwd=tmp, capture_output=True, timeout=40,
                       env=None if native else dict(os.environ, PATH=""))
    assert p.returncode == status, (args, p.returncode, p.stdout[:400], p.stderr[:400])
    return p.stdout


def report(*args, **kw):
    d = json.loads(request(*args, "--json", **kw))
    assert d["ok"] == (kw.get("status", 0) == 0), d
    if not d["ok"] and "rule" in d:
        assert not d["checked"] and not {"acceptedBytes", "acceptedMask", "startPolicy"} & d.keys()
    return d


def mask(values):
    return f"{sum(1 << x for x in values):064x}"


def exact(row, mode, values, predicate, negate=False):
    assert row["ok"] and row["rule"] == RULE and row["checked"] == CLAIMS
    assert row["scope"] == "typed-ast" and not row["whole_program"] and not row["native_code"]
    assert row["profile"] == "checked-slice-v1" and row["width"] == 8 and not row["signed"]
    assert row["startPolicy"] == mode and row["predicate"] == predicate
    assert row["predicateNegated"] == negate and row["acceptedBytes"] == sorted(values)
    assert row["acceptedMask"] == mask(values)
    assert {child["rule"] for child in row["dependencies"]} == {PRED}
    assert {"byte-prefix-induction-v1", "boolean-table-substitution-v1"} <= set(row["trusted"])
    return f'{row["function"]}@{RULE}={mode}:{mask(values)}'


def examples():
    for module, name, predicate, mode, values in (
        ("json", "digits", "digit", "bounded", DIGITS),
        ("http", "skip_space", "ows", "clamped", {9, 32}),
    ):
        path = ROOT / f"std/{module}.c100"
        rows = report("prove", path, "--certificate-coverage")["functions"]
        scan, = [r for r in rows if r["rule"] == RULE]
        issued = report("prove", path, "--certify", name, "-o", cert)
        assert scan == issued == report("replay-proof", path, name, cert)
        pin = exact(scan, mode, values, f"std.{module}.{predicate}")
        assert report("check", path, "--require-cert", pin, cert)["requiredRule"] == pin.split("@")[1]
        # Run the unchanged private declarations over every possible
        # byte both at offset zero and after an accepted prefix.
        code = path.read_bytes()
        body = [code[r["start"]:r["end"]].decode() for r in rows
                if r["function"] in (name, predicate)]
        table = ",".join("true" if x in values else "false" for x in range(256))
        good = min(values)
        extra = ""
        if mode == "clamped":
            extra = f"#check({name}(view(a,0,4),18446744073709551615)==4);"
        src.write_text(MODULE+"\n".join(body)+f"""
i32 main(){{
    bool[256] known=[{table}];
    u8[4] a=[{good},0,{good},0];
    usize n=0;
    while(n<256){{
        a[1]=cast<u8>(n);
        usize end=1;
        if(known[n]){{end=3;}}
        #check({name}(view(a,0,4),0)==end);
        #check({name}(view(a,0,4),1)==end);
        #check({name}(view(a,1,4),0)==end-1);
        #check({name}(view(a,0,4),2)==3);
        #check({name}(view(a,0,4),3)==3);
        #check({name}(view(a,0,4),4)==4);
        #check({name}(view(a,1,1),0)==0);
        #check({name}(view(a,0,1),0)==1);
        {extra}
        n=n+1;
    }}
    return 0;
}}
""")
        report("prove", src, "--certify", name, "-o", cert)
        flags = ["--require-cert", pin, cert]
        request("run", src, *flags)
        exe = tmp / "probe"
        for level in ("0", "2"):
            request("build", src, *flags, "-o", exe, "--opt", level, native=True)
            request(driver=exe)


def varieties():
    for body in (BOUNDED, CLAMPED, CLAMPED.replace("i>a.len", "i>=a.len")):
        mode = "bounded" if body == BOUNDED else "clamped"
        for pred, expected in (("x>=48 && x<=57", DIGITS), ("x!=0", BYTE-{0}),
                               ("x>=0", BYTE), ("x>255", set())):
            for negate in (False, True):
                root = body.replace("p(a[i])", "!p(a[i])") if negate else body
                src.write_text(MODULE+f"bool p(u8 x){{return {pred};}}\n"+root)
                issued = report(*issue)
                assert issued == report(*replay)
                pin = exact(issued, mode, BYTE-expected if negate else expected, "app.p", negate)
                request("check", src, "--require-cert", pin, cert)
    src.write_text(LOCAL+BOUNDED+PROBE.replace("),0)", "),4)"))
    report(*issue)
    # A valid proof never erases the caller's contract guard.
    args = ["--require-cert", "test@"+RULE, cert]
    result = subprocess.run([CC, "run", src, *args], capture_output=True, timeout=20)
    assert result.returncode == 101 and b"T0004" in result.stderr, result


def tamper():
    src.write_text(LOCAL+BOUNDED)
    report(*issue)
    good = cert.read_text()
    rows = good.splitlines(keepends=True)
    assert len([r for r in rows if r.startswith("pfx ")]) == 20
    assert len([r for r in rows if r.startswith("set ")]) == 4

    def reject(altered):
        assert altered != good
        cert.write_text(altered)
        assert report(*replay, status=1)["certificate"] == "rejected"

    # Every induction equation, order case, interval witness and
    # alphabet limb is replayed, including the child predicate rows.
    for i in range(-24, 0):
        fields = rows[i].split()
        j = 1+i%4
        fields[j] = str(int(fields[j])+1)
        bad = rows.copy()
        bad[i] = " ".join(fields)+"\n"
        reject("".join(bad))
    reject("".join(rows[:-1]))
    reject(good+rows[-1])
    reject(good.replace(" 1023\n", " 1022\n"))
    reject(good.replace("first-rejected", "some-rejection"))
    reject(good.replace("bind P app p", "bind P app alternate"))
    reject(good.replace("pfx 1 1 6 0", "pfx 1 1 6 2147483647"))
    reject(good.replace("byte-prefix-induction-v1", "byte-prefix-induction-v2"))
    for old, new, old_header, new_header in (
        ("x>=48", "x>=49", "x>=48", "x>=49"),
        ("i=i+1", "i=i+2", "i=i+1", "i=i+2"),
        ("i<a.len", "i<=a.len", "i<a.len", "i<=a.len"),
        ("p(a[i])", "!p(a[i])", " P(a[", " !P(a["),
    ):
        # Match the new header exactly while retaining old evidence.
        src.write_text((LOCAL+BOUNDED).replace(old, new))
        reject(good.replace(old_header, new_header))
    cert.write_text(good)
    for text in (BOUNDED.replace("+1", "+2"), BOUNDED.replace("i<a.len", "i<=a.len"),
                 CLAMPED.replace("i>a.len", "i==a.len"), CLAMPED.replace("i>a.len", "i!=a.len")):
        src.write_text(LOCAL+text)
        assert report(*issue, status=1)["certificate"] == "rejected"
        assert cert.read_text() == good
    for text in (BOUNDED.replace("return i;", "return a.len;"),
                 BOUNDED.replace("i=s;", "i=0;"),
                 BOUNDED.replace("s<=result && ", ""),
                 BOUNDED.replace("a[i]", "a[s]"),
                 BOUNDED.replace("i=i+1;", "s=s+1;i=i+1;"),
                 BOUNDED.replace("p(a[i])", "p(0)"),
                 BOUNDED.replace("s<=i && ", ""),
                 BOUNDED.replace("slice<u8>", "slice_mut<u8>"),
                 BOUNDED.replace("i<a.len && p(a[i])", "p(a[i]) && i<a.len"),
                 CLAMPED.replace("return a.len;", "return i;"),
                 CLAMPED.replace("i=i+1;", "#check(false);i=i+1;")):
        src.write_text(LOCAL+text)
        result = report(*issue, status=1)
        assert result.get("certificate") == "unsupported", (text, result)
        assert cert.read_text() == good
    src.write_text(LOCAL+BOUNDED.replace("+1", "+0"))
    assert report(*issue, status=1)["diagnostics"][0]["code"] == "E0701"


def reuse():
    leaf.write_text(LEAF)
    src.write_text(IMPORTED+BOUNDED)
    cache = tmp / "lemmas"
    cached = [*issue, "--proof-cache", cache]
    first = report(*cached)
    assert first["lemmas"] == 3 and first["lemmaHits"] == 0
    assert first["derive_ns"] > 0 and first["replay_ns"] > 0
    saved = cert.read_bytes()
    src.write_text("// source offset changes\n"+IMPORTED+BOUNDED)
    warm = report(*cached)
    assert warm["cacheHit"] and warm["derive_ns"] == 0 and warm["replay_ns"] > 0
    assert warm["lemmaHits"] == 3 and cert.read_bytes() == saved
    # Changing just the loop's polarity invalidates the caller. Both
    # predicate proofs are still independently replayed.
    src.write_text(IMPORTED+BOUNDED.replace("p(a[i])", "!p(a[i])"))
    negated = report(*cached)
    exact(negated, "bounded", BYTE-DIGITS, "app.p", True)
    assert negated["lemmaHits"] == 2 and all(r["cacheHit"] for r in negated["dependencies"])
    # Edit the grandchild. The proof of the direct predicate and the
    # proof of the loop must both be reissued against that definition.
    leaf.write_text(LEAF.replace(">=48", ">=49"))
    assert report(*replay, status=1)["certificate"] == "rejected"
    changed = report(*cached)
    assert changed["lemmaHits"] == 0
    exact(changed, "bounded", BYTE-(DIGITS-{48}), "app.p", True)
    src.write_text(IMPORTED+BOUNDED)
    leaf.write_text(LEAF)
    report(*cached)
    assert report(*cached)["cacheHit"]
    # Corrupt the grandchild without touching the two parent slots.
    bad, = [p for p in cache.iterdir() if "return bool postfix x>=48\n" in p.read_text()
            and "C100-DEPENDENCY" not in p.read_text()]
    good = bad.read_text()
    bad.write_text(good.replace("set 0 ", "set 1 ", 1))
    assert good != bad.read_text()
    repaired = report(*cached)
    assert repaired["lemmaHits"] == 2 and not repaired["dependencies"][0]["cacheHit"]
    assert bad.read_text() == good and cert.read_bytes() == saved
    # A supplied bundle needs only the kernel, even after deleting the
    # constructor. A dishonest constructor cannot change the predicate.
    driver = tmp / "isolated/build/c100"
    tools = tmp / "isolated/tools"
    driver.parent.mkdir(parents=True)
    tools.mkdir()
    shutil.copy2(CC, driver)
    shutil.copy2(ROOT / "tools/cert.c100", tools)
    assert report(*replay, driver=driver)["certificate"] == "checked"
    maker = (ROOT / "tools/derive.c100").read_text()
    forged = maker.replace("= bits;", "= 0;")
    assert forged != maker
    (tools / "derive.c100").write_text(forged)
    assert report(*issue, driver=driver, status=1)["certificate"] == "rejected"
    assert cert.read_bytes() == saved


def publication():
    src.write_text(IMPORTED+BOUNDED+PROBE)
    leaf.write_text(LEAF)
    bound = exact(report(*issue), "bounded", DIGITS, "app.p")
    pin = bound.split("@")[1]
    for wrong in (bound.replace("bounded", "clamped"), bound.replace(mask(DIGITS), mask(BYTE)),
                  f"test@{PRED}={mask(DIGITS)}", "test@slice-scan-v2"):
        assert report("check", src, "--require-cert", wrong, cert, status=1)["certificate"] == "rejected"
    for invalid in (bound[:-1], bound+"0", bound[:-1]+'"', bound.replace("bounded:", ""),
                    bound.replace("bounded", "unchecked"), bound.replace(RULE, PRED)):
        request("check", src, "--require-cert", invalid, cert, status=2)
    for derived in (False, True):
        leaf.write_text(LEAF)
        src.write_text(IMPORTED+BOUNDED+PROBE)
        report(*issue)
        policy = ["--derive-cert", bound] if derived else ["--require-cert", bound, cert]
        with start("live", src, *policy) as (proc, read):
            assert read()["activeCertificate"]["requiredRule"] == pin
            # Fresh and valid evidence for a new predicate is still
            # ineligible under the active exact-set policy.
            leaf.write_text(LEAF.replace(">=48", ">=49"))
            exact(report(*issue), "bounded", DIGITS-{48}, "app.p")
            request("check", src, "--require-cert", "test@"+RULE, cert)
            assert read("reload 1")["error"] == REJECTED
            assert read("call probe")["value"] == 2
            # Same set, different input domain. Direct replay rejects
            # the pin and live compatibility blocks the contract change
            # before a new candidate can reach certificate replay.
            leaf.write_text(LEAF)
            src.write_text(IMPORTED+CLAMPED+PROBE)
            exact(report(*issue), "clamped", DIGITS, "app.p")
            assert report("check", src, "--require-cert", bound, cert,
                          status=1)["certificate"] == "rejected"
            assert read("reload 1")["error"] == "incompatible interface, restart required"
            assert read("call probe")["value"] == 2
            leaf.write_text(LEAF.replace(">=48", ">47"))
            src.write_text(IMPORTED+BOUNDED+PROBE.replace("48,49,20", "48,49,50"))
            report(*issue)
            assert read("reload 1")["revision"] == 2
            assert read("call probe")["value"] == 3
            proc.stdin.write(b"quit\n")
            assert proc.wait(timeout=10) == 0


def limits():
    def chain(n):
        defs = ["bool f0(u8 x){return x==255;}"]
        defs.extend(f"bool f{i}(u8 x){{return f{i-1}(x);}}" for i in range(1, n))
        return MODULE+"\n".join(defs)+"\n"+BOUNDED.replace("p(a", f"f{n-1}(a")

    src.write_text(chain(15))
    row = report(*issue)
    exact(row, "bounded", {255}, "app.f14")
    assert len(row["dependencies"]) == 15 and row == report(*replay)
    good = cert.read_bytes()
    src.write_text(chain(16))
    assert report(*issue, status=1)["certificate"] == "unsupported"
    assert cert.read_bytes() == good
    src.write_text(LOCAL+BOUNDED.replace("p(a[i])", "q(a[i])")+
                   "bool q(u8 x){return r(x);} bool r(u8 x){return q(x);}\n")
    assert report(*issue, status=1)["certificate"] == "unsupported"


with tempfile.TemporaryDirectory(prefix="prefix proof ") as directory:
    tmp = Path(directory)
    src, cert, leaf = tmp / "app.c100", tmp / "proof", tmp / "leaf.c100"
    issue = ["prove", src, "--certify", "test", "-o", cert]
    replay = ["replay-proof", src, "test", cert]
    examples()
    varieties()
    tamper()
    reuse()
    publication()
    limits()
    print("Prefix scans checked both standard helpers, 24 variants, dependency edits and rollback")
