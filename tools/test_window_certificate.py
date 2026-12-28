"""Guarded byte windows, exact sequence and membership proofs, publication and reuse."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from test_live_certificate import CC, REJECTED, start

ROOT = Path(__file__).resolve().parents[1]
LITERAL = "byte-literal-v1"
ALL = "byte-range-v1"
CLAIMS = {
    LITERAL: ["invalid-range-false", "sub-safe", "offset-safe", "index-safe", "exact-length",
              "exact-literal", "termination"],
    ALL: ["invalid-range-false", "empty-range-true", "index-safe", "add-safe", "invariant-step",
          "strict-decrease", "exact-accepted-set", "all-members", "termination"],
}
BYTE = set(range(256))
TEXT = BYTE - (set(range(32)) - {9}) - {127}
STD = {"options_method": b"OPTIONS", "connect_method": b"CONNECT", "text_bytes": TEXT}
MODULE = "module app;\n"
SIG = "bool test(slice<u8> a,usize s,usize e){\n"
LOOP = SIG+"""    if(e>a.len || s>e){return false;}
    usize i=s;
    while(i<e) #invariant(i<=e && e<=a.len) #decreases(e-i) {
        u8 x=a[i];
        if(x<48 || x>57){return false;}
        i=i+1;
    }
    return true;
}
"""
LEAF = "module leaf;\npub bool at_least(u8 x){return x>=48;}\n"
DIGITS = set(range(48, 58))
APP = MODULE+"""import leaf;
bool allowed(u8 x){return leaf.at_least(x) && x<=57;}
""" + LOOP.replace("x<48 || x>57", "!allowed(x)")
ENTRY = """i32 probe(){
    u8[3] a=[48,49,50];
    if(test(view(a,0,3),0,3)){return 7;}
    return 0;
}
i32 main(){#check(probe()==7);return 0;}
"""


def literal(data):
    tests = [f"a[s]=={data[0]}"] + [f"a[s+{i}]=={data[i]}" for i in range(1, len(data))]
    return SIG+f"    if(e>a.len || s>e || e-s!={len(data)}){{return false;}}\n"+(
        "    return "+" && ".join(tests)+";\n}\n")


def request(*args, status=0, driver=CC, native=False):
    proc = subprocess.run([driver, *args], cwd=tmp, capture_output=True, timeout=45,
                          env=None if native else dict(os.environ, PATH=""))
    assert proc.returncode == status, (args, proc.returncode, proc.stderr[:400], proc.stdout[:400])
    return proc.stdout


def report(*args, **kw):
    row = json.loads(request(*args, "--json", **kw))
    assert row["ok"] == (kw.get("status", 0) == 0), row
    if not row["ok"] and "rule" in row:
        assert row["checked"] == [] and not {"literalHex", "windowLength", "acceptedMask",
                                             "acceptedBytes"} & row.keys()
    return row


def exact(row, expected):
    is_set = isinstance(expected, set)
    rule = ALL if is_set else LITERAL
    assert row["rule"] == rule and row["checked"] == CLAIMS[rule], row
    assert row["scope"] == "typed-ast" and row["profile"] == "checked-slice-v1"
    assert not row["whole_program"] and not row["native_code"]
    assert row["width"] == 8 and not row["signed"]
    assert {"integer-total-order-v1", "shared-slice-usize-v1"} <= set(row["trusted"])
    if is_set:
        code = f"{sum(1 << i for i in expected):064x}"
        assert row["acceptedBytes"] == sorted(expected) and row["acceptedMask"] == code
        assert "literalHex" not in row
    else:
        code = expected.hex()
        assert row["literalHex"] == code and row["windowLength"] == len(expected)
        assert "acceptedMask" not in row
    return f'{row["function"]}@{rule}={code}'


def execute(flags):
    request("run", src, *flags)
    for level in ("0", "2"):
        exe = tmp / "checked"
        request("build", src, *flags, "-o", exe, "--opt", level, native=True)
        request(driver=exe)


def examples():
    path = ROOT / "std/http.c100"
    rows = report("prove", path, "--certificate-coverage")["functions"]
    checked = {r["function"]: r for r in rows if r["rule"] in CLAIMS}
    assert checked.keys() == STD.keys()
    raw = path.read_bytes()
    parts, flags, code = [], [], []
    for name, expected in STD.items():
        artifact = tmp / name
        row = report("prove", path, "--certify", name, "-o", artifact)
        assert row == report("replay-proof", path, name, artifact) == checked[name]
        flags.extend(["--require-cert", exact(row, expected), artifact])
        parts.append(raw[row["start"]:row["end"]].decode())
        # Test every byte at every possible position in both literals
        # and inside a longer accepted sequence, using a nonzero start.
        if name == "text_bytes":
            code.append("bool[256] valid=["+",".join("true" if x in TEXT else "false"
                                                       for x in range(256))+"];")
            data, answer = [65, 9, 128], "valid[x]"
        else:
            data, answer = list(expected), "cast<u8>(x)==original"
        n = len(data)
        a, view = f"a_{name}", f"view(a_{name},0,{n+2})"
        code.append(f"""u8[{n+2}] {a}=[0,{','.join(map(str, data))},0];
    #check({name}({view},1,{n+1}));
    #check({name}(view({a},1,{n+1}),0,{n}));
    #check(!{name}({view},1,{n+2}));
    #check(!{name}({view},2,1));
    #check(!{name}({view},0,18446744073709551615));
    #check(!{name}({view},18446744073709551615,0));
    #check({name}(view({a},1,1),0,0)=={'true' if name=='text_bytes' else 'false'});
    j=1;
    while(j<={n}){{
        u8 original={a}[j];
        x=0;
        while(x<256){{
            {a}[j]=cast<u8>(x);
            #check({name}({view},1,{n+1})==({answer}));
            x=x+1;
        }}
        {a}[j]=original;
        j=j+1;
    }}""")
    report("check", path, *flags)
    src.write_text("\n".join([MODULE, *parts, "i32 main(){usize j=0;usize x=0;",
                              *code, "return 0;}"]))
    for name in STD:
        report("prove", src, "--certify", name, "-o", tmp / name)
    execute(flags)


def generated():
    for n in range(1, 17):
        data = bytes((i*43+n*31) % 256 for i in range(n))
        src.write_text(MODULE+literal(data))
        row = report(*issue)
        assert row == report(*replay)
        flags = ["--require-cert", exact(row, data), cert]
        report("check", src, *flags)
        assert cert.read_text().count("\nlit ") == 13+n
    for pred, accepted in (("x<48 || x>57", DIGITS), ("x<0", BYTE), ("x<=255", set()),
                           ("x!=128", {128}), ("!(x<2 || x>=254)", {0, 1, 254, 255}),
                           (" || ".join(f"x=={i}" for i in range(16)), BYTE-set(range(16)))):
        src.write_text(MODULE+LOOP.replace("x<48 || x>57", pred))
        row = report(*issue)
        assert row == report(*replay)
        report("check", src, "--require-cert", exact(row, accepted), cert)
    src.write_text(MODULE+literal(bytes(17)))
    assert report(*issue, status=1)["certificate"] == "unsupported"
    src.write_text(MODULE+LOOP.replace("x<48 || x>57", " || ".join(f"x=={i}" for i in range(17))))
    assert report(*issue, status=1)["certificate"] == "unsupported"


def bad_sources():
    for base in (LOOP, literal(b"012")):
        src.write_text(MODULE+base)
        report(*issue)
        saved = cert.read_bytes()
        invalid = [("s>e", "s>=e"), ("e>a.len", "e>=a.len"), ("s>e", "s==e"),
                   ("e>a.len", "e<a.len"), ("return false;", "return true;")]
        unsupported = [("s>e", "s>a.len"), ("e>a.len || s>e", "s>e || e>a.len"),
                       ("slice<u8>", "slice_mut<u8>"), ("usize e){", "usize e) #requires(s<=e){")]
        if base == LOOP:
            invalid += [("i<e", "i<=e"), ("i=i+1", "i=i+2"),
                        ("return true;", "return false;"), ("57){return false", "57){return true")]
            unsupported += [("a[i]", "a[s]"), ("a[i]", "a[i+1]"), ("i=s", "i=0"),
                            ("i=i+1", "s=s+1;i=i+1"), ("e-i", "a.len-i"),
                            ("x<48", "a[s]<48"), ("i<=e && e<=a.len", "e<=a.len && i<=e"), ("u8 x=", "u8 x=0; x=")]
        else:
            invalid += [("e-s!=3", "e-s==3"), ("e-s!=3", "e-s!=2"), ("e-s!=3", "e-s!=4"),
                        ("s+1", "s+0"), ("s+1", "s+2"), ("s+2", "s+3"), ("==49", "!=49")]
            unsupported += [("a[s]", "a[e]"), ("a[s+1]", "a[1]"), ("s+1", "1+s"),
                            ("s+2", "e-1"), ("&&", "||"), ("e-s", "s-e"),
                            ("==49", "==a[s]"), ("a[s]", "a[s+0]")]
        for reason, mutations in (("rejected", invalid), ("unsupported", unsupported)):
            for old, new in mutations:
                altered = base.replace(old, new)
                assert altered != base
                src.write_text(MODULE+altered)
                failed = report(*issue, status=1)
                assert failed.get("certificate") == reason, (reason, altered, failed)
                assert cert.read_bytes() == saved


def tamper():
    for body, tag, expected in ((literal(b"012"), "lit ", 16), (LOOP, "rng ", 24)):
        src.write_text(MODULE+body)
        report(*issue)
        good = cert.read_text()
        lines = good.splitlines(keepends=True)
        assert len([r for r in lines if r.startswith(tag)]) == expected

        def deny(modified):
            assert modified != good
            cert.write_text(modified)
            assert report(*replay, status=1)["certificate"] == "rejected"

        deny("".join(lines[:-1]))
        deny(good+lines[-1])
        deny(good.replace("invalid-range-false", "unchecked"))
        deny(good.replace("shared-slice-usize-v1", "shared-slice-usize-v2"))
        for index in range(-expected, 0):
            bad = lines.copy()
            fields = lines[index].split()
            j = 1+index%4
            fields[j] = str(int(fields[j])+1)
            bad[index] = " ".join(fields)+"\n"
            deny("".join(bad))
        # Rebind the canonical header to each edited body. Replay must
        # reject even if the old order evidence is made to claim the
        # new operator, since E==L must allow a match.
        src.write_text(MODULE+body.replace("e>a.len", "e>=a.len"))
        edited = good.replace("e>a.len", "e>=a.len")
        for rank in range(3):
            edited = edited.replace(f"{tag}0 {rank} 2 ", f"{tag}0 {rank} 3 ")
        deny(edited)
        if body == LOOP:
            src.write_text(MODULE+body.replace("i=i+1", "i=i+2"))
            deny(good.replace("i=i+1", "i=i+2"))
            src.write_text(MODULE+body.replace("x<48", "x<49"))
            deny(good.replace("x<48", "x<49"))
            src.write_text(MODULE+body)
            deny(good.replace("rng 0 0 0 1023", "rng 0 0 0 2147483647"))
        else:
            src.write_text(MODULE+body.replace("s+2", "s+1"))
            deny(good.replace("s+2", "s+1").replace("lit 2 2 0 50", "lit 2 1 1 50"))
            src.write_text(MODULE+body.replace("==49", "==50"))
            deny(good.replace("==49", "==50"))
            src.write_text(MODULE+body.replace("==49", "!=49"))
            deny(good.replace("==49", "!=49"))


def reuse():
    leaf.write_text(LEAF)
    src.write_text(APP)
    cache = tmp / "shared"
    cached = [*issue, "--proof-cache", cache]
    cold = report(*cached)
    exact(cold, DIGITS)
    assert cold["lemmas"] == 3 and cold["lemmaHits"] == 0
    assert cold["derive_ns"] > 0 and cold["replay_ns"] > 0
    assert [r["function"] for r in cold["dependencies"]] == ["at_least", "allowed"]
    saved = cert.read_bytes()
    src.write_text("// leading comment\n"+APP)
    warm = report(*cached)
    assert warm["cacheHit"] and warm["derive_ns"] == 0 and warm["replay_ns"] > 0
    assert cert.read_bytes() == saved
    # Corrupt the child only. Both dependent cache entries must still
    # be replayed after regeneration against the independently checked set.
    slot, = [p for p in cache.iterdir() if "return bool postfix x>=48\n" in p.read_text()
             and "C100-DEPENDENCY" not in p.read_text()]
    data = slot.read_text()
    slot.write_text(data.replace("set 0 ", "set 1 ", 1))
    assert data != slot.read_text()
    fixed = report(*cached)
    assert slot.read_text() == data and cert.read_bytes() == saved
    assert fixed["lemmaHits"] == 2 and not fixed["dependencies"][0]["cacheHit"]
    # One loop may call the same predicate on multiple short-circuit
    # paths. Preserve both bindings, share only the underlying definition.
    src.write_text(APP.replace("!allowed(x)", "!allowed(x) && !allowed(x)"))
    repeated = report(*cached)
    assert repeated["lemmas"] == 3 and repeated["lemmaHits"] == 2
    exact(repeated, DIGITS)
    leaf.write_text(LEAF.replace(">=48", ">=49"))
    assert report(*replay, status=1)["certificate"] == "rejected"
    edited = report(*cached)
    assert edited["lemmaHits"] == 0
    exact(edited, DIGITS-{48})
    # Refuse helper arguments unrelated to the local load, calls with
    # unverified effects, and extra reachability obligations.
    leaf.write_text(LEAF)
    for text in (APP.replace("allowed(x)", "allowed(48)"),
                 APP.replace("allowed(x)", "allowed(a[i])"),
                 APP.replace("return leaf", "#check(false);return leaf"),
                 APP.replace("return leaf.at_least(x)", "return allowed(x)")):
        src.write_text(text)
        assert report(*issue, status=1).get("certificate") == "unsupported"


def publication():
    for text, expected, change in ((MODULE+literal(b"012"), b"012", "literal"), (APP, DIGITS, "range")):
        leaf.write_text(LEAF)
        src.write_text(text+ENTRY)
        bound = exact(report(*issue), expected)
        flags = ["--require-cert", bound, cert]
        gate = bound.split("=")[0]
        assert report("check", src, *flags)["requiredRule"] == bound.split("@")[1]
        for value in ("", "a", "0"*33, "0"*65, "00AB", "x"*64, '00"0'):
            request("check", src, "--require-cert", gate+"="+value, cert, status=2)
        for wrong in (bound[:-1]+"f", "test@byte-predicate-v1="+"0"*64,
                      "test@byte-prefix-v1=bounded:"+"0"*64):
            assert report("check", src, "--require-cert", wrong, cert, status=1)["certificate"] == "rejected"
        for derived in (False, True):
            leaf.write_text(LEAF)
            src.write_text(text+ENTRY)
            report(*issue)
            options = ["--derive-cert", bound] if derived else flags
            with start("live", src, *options) as (proc, read):
                assert read()["activeCertificate"]["requiredRule"] == bound.split("@")[1]
                if change == "literal":
                    src.write_text(MODULE+literal(b"021")+ENTRY)
                else:
                    leaf.write_text(LEAF.replace(">=48", ">=49"))
                # The old proof is stale and even a fresh proof of the
                # modified behavior cannot satisfy the exact pin.
                assert report(*replay, status=1)["certificate"] == "rejected"
                report(*issue)
                request("check", src, "--require-cert", gate, cert)
                assert read("reload 1")["error"] == REJECTED
                assert read("call probe")["value"] == 7
                leaf.write_text(LEAF.replace(">=48", ">47"))
                src.write_text(text+ENTRY.replace("return 7", "return 8").replace("==7", "==8"))
                report(*issue)
                assert read("reload 1")["revision"] == 2
                assert read("call probe")["value"] == 8
                proc.stdin.write(b"quit\n")
                assert proc.wait(timeout=10) == 0


def independent():
    tools = tmp / "install/tools"
    driver = tmp / "install/build/c100"
    tools.mkdir(parents=True)
    driver.parent.mkdir()
    shutil.copy2(CC, driver)
    shutil.copy2(ROOT / "tools/cert.c100", tools)
    source = (ROOT / "tools/derive.c100").read_text()
    for body, old, new in ((literal(b"012"), "n-1-j,io_goal(12+3*j)", "n-1-j,0"),
                           (LOOP, "65535-stack[0]", "stack[0]")):
        src.write_text(MODULE+body)
        report(*issue)
        saved = cert.read_bytes()
        assert report(*replay, driver=driver)["certificate"] == "checked"
        forged = source.replace(old, new)
        assert forged != source
        (tools / "derive.c100").write_text(forged)
        assert report(*issue, driver=driver, status=1)["certificate"] == "rejected"
        assert cert.read_bytes() == saved
        (tools / "derive.c100").unlink()


with tempfile.TemporaryDirectory(prefix="guarded window ") as folder:
    tmp = Path(folder)
    src, leaf, cert = tmp / "app.c100", tmp / "leaf.c100", tmp / "proof"
    issue = ["prove", src, "--certify", "test", "-o", cert]
    replay = ["replay-proof", src, "test", cert]
    examples()
    generated()
    bad_sources()
    tamper()
    reuse()
    publication()
    independent()
    print("Guarded byte windows checked HTTP methods, text ranges, literal and set pins, forged rows and rollback")
