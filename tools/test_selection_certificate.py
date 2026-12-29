"""Exhaustive pair/selector shape oracle, artifact binding and independent replay."""
from itertools import product
import json
import operator
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT/"build/c100").resolve()
OPS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
       "==": operator.eq, "!=": operator.ne}
RULES = {"min": "integer-minimum-v1", "max": "integer-maximum-v1",
         "pick": "boolean-selection-v1"}


def run(*args, status=0, cc=CC):
    p = subprocess.run([cc, *args, "--json"], cwd=folder, env=dict(os.environ, PATH=""),
                       capture_output=True, timeout=10)
    assert p.returncode == status, (args, p.returncode, p.stdout[:400], p.stderr[:300])
    d = json.loads(p.stdout)
    assert d["ok"] == (status == 0), d
    return d


def source(rule, test, exits="xy", ty="i32", otherwise=False):
    if rule == "pick":
        prefix = "bool c,"
        claim = "(c && result==x) || (!c && result==y)"
    else:
        prefix = ""
        cmp = "<=" if rule == "min" else ">="
        claim = f"result{cmp}x && result{cmp}y && (result==x || result==y)"
    final = f"return {exits[1]};"
    if otherwise:
        final = "else {" + final + "}"
    return (f"module choice; {ty} f({prefix}{ty} x,{ty} y) #ensures({claim})"
            f"{{if({test}){{return {exits[0]};}} {final}}}")


def exercise(rule, program, valid):
    src.write_text(program)
    old = art.read_bytes()
    d = run(*issue, status=int(not valid))
    assert d["rule"] == RULES[rule], (program, d)
    if valid:
        assert run(*replay) == d and d["checked"]
    else:
        assert d["certificate"] == "rejected" and not d["checked"]
        assert art.read_bytes() == old
    return int(valid)


def oracle():
    # Check every comparison, left/right binder pair and pair of exits.
    # The independent oracle evaluates concrete negative, equal and extreme
    # inputs and compares the actual result against Python min/max.
    values = list(product((-2**31, -7, 0, 2**31 - 1), repeat=2))
    exits = list(product("xy", repeat=2))
    accepted = 0
    for rule, bounds in (("min", min), ("max", max)):
        for op, (l, r), ret in product(OPS, exits, exits):
            valid = True
            for x, y in values:
                v = dict(x=x, y=y)
                chosen = ret[0] if OPS[op](v[l], v[r]) else ret[1]
                if v[chosen] != bounds(x, y):
                    valid = False
                    break
            accepted += exercise(rule, source(rule, l + op + r, ret), valid)
    assert accepted == 16
    for negated, ret in product((False, True), exits):
        valid = all(ret[int(c == negated)] == ("x" if c else "y") for c in (False, True))
        accepted += exercise("pick", source("pick", "!c" if negated else "c", ret), valid)
    assert accepted == 18


def mutate(rule, test):
    original = source(rule, test)
    src.write_text(original)
    d = run(*issue)
    assert d["rule"] == RULES[rule] and d["certificate"] == "checked"
    evidence = art.read_bytes()
    rows = [row for row in evidence.splitlines(keepends=True) if row.startswith((b"ext ", b"sel "))]
    assert len(rows) == (2 if rule == "pick" else 3)

    def reject(data):
        assert data != evidence
        art.write_bytes(data)
        failure = run(*replay, status=1)
        assert failure["certificate"] == "rejected" and failure["checked"] == []

    # Alter every row and field in turn, even the binder selected on ties.
    for row in rows:
        reject(evidence.replace(row, b""))
        for field in range(1, 5):
            words = row.split()
            words[field] = b"0" if words[field] == b"1" else b"1"
            reject(evidence.replace(row, b" ".join(words) + b"\n"))
    reject(evidence.replace(rows[0], rows[1]))
    reject(evidence.replace(rows[0] + rows[1], rows[1] + rows[0]))
    reject(evidence + rows[-1])
    for old, new in ((RULES[rule], "unknown-v1"), ("i32", "u32"), ("true", "false"),
                     ("if ", "if !"), ("return x", "return y"), ("result", "x"),
                     (d["trusted"][-1], "untrusted-v1"), ("\n"+rows[0].decode()[:3], "\nlin")):
        reject(evidence.replace(old.encode(), new.encode(), 1))
    # Rebind both the header and every case to a function that always
    # returns Y. This is an accurate trace of a false theorem.
    src.write_text(original.replace("return x;", "return y;"))
    forged = evidence.replace(b"return x", b"return y")
    for row in rows:
        if row.endswith(b" 0 0\n"):
            forged = forged.replace(row, row[:-2] + b"1\n")
    reject(forged)
    art.write_bytes(evidence)

    # None of these typed functions have the exact claimed shape.
    changes = [("#ensures", "#requires(false) #ensures"), ("i32", "usize"),
               ("if(", "x=y; if("), ("return x;", "return x+0;"),
               ("return x;", "#check(true); return x;"),
               ("return y;", "auto z=y; return z;"), ("i32 f", "async i32 f"),
               ("return y;", "else {#check(true);return y;}")]
    if rule == "pick":
        changes += [("!c &&", "c &&"), ("result==y", "result==x"), ("if(c)", "if(c==true)")]
    else:
        changes += [(" && (result==x || result==y)", ""), ("result==y", "result==x"),
                    (test, test[:-1] + "0"), (test, test + " && x==x")]
    for old, new in changes:
        changed = original.replace(old, new)
        assert changed != original
        src.write_text(changed)
        result = run(*replay, status=1)
        assert result.get("certificate") == "unsupported", (changed, result)
    src.write_text(source(rule, test, otherwise=True))
    assert run(*replay, status=1)["certificate"] == "rejected"
    assert art.read_bytes() == evidence


def pack_cases():
    original = ("module job; #pure #terminates u64 f(u16 x,u8 y,u32 z){"
                "return cast<u64>(x)*281474976710656+cast<u64>(y)*4294967296+cast<u64>(z);}")
    src.write_text(original)
    args = [*issue,"--proof-cache",folder/"pack-cache"]
    assert not run(*args)["cacheHit"] and run(*args)["cacheHit"]
    proof = art.read_bytes()
    gate = ("check",src,"--require-cert")
    pin = "f@unsigned-pack-v1="
    layout = "64:16:48:8:32:32"
    assert run(*gate,pin+layout,art)["requiredRule"]==pin[2:]+layout
    for other in ("64:16:47:8:32:32","64:16:48:8:33:32","64:8:48:8:32:32","32:8:16:8:8:8"):
        refused = run(*gate,pin+other,art,status=1)
        assert refused["certificate"]=="rejected" and not refused.get("checked")
    for bad in ("64:16:49:8:32:32","64:16:48:8:31:32","64:16:39:8:32:32","64:16:048:8:32:32",
                "64:16:48:0:32:32","64:16:48:8::32","64:16:48:8:32","64:16:48:8:32:32:",
                "64:16:-1:8:32:32","64:16:4294967344:8:32:32","16:8:8:8:0:8"):
        invalid = subprocess.run([CC,*gate,pin+bad,art],cwd=folder,capture_output=True,timeout=10)
        assert invalid.returncode==2,invalid
    slot, = (folder/"pack-cache").iterdir()
    cached = slot.read_bytes()
    assert b"pck 0 0 0 0" in cached
    slot.write_bytes(cached.replace(b"pck 0 0 0 0",b"pck 1 0 0 0"))
    assert not run(*args)["cacheHit"] and art.read_bytes()==proof
    for old,new in (("281474976710656","281474976710655"),("4294967296","2147483648")):
        src.write_text(original.replace(old,new))
        refused = run(*args,status=1)
        assert refused["certificate"]=="rejected" and not refused["checked"]
        assert "inputWidths" not in refused and "bitOffsets" not in refused
        assert art.read_bytes()==proof
        art.write_bytes(proof.replace(old.encode(),new.encode()))
        assert run(*replay,status=1)["certificate"]=="rejected"
        art.write_bytes(proof)
    src.write_text(original.replace("281474976710656","140737488355328"))
    assert run(*replay,status=1)["certificate"]=="rejected"
    assert not run(*args)["cacheHit"] and art.read_bytes()!=proof
    assert run(*gate,pin+layout,art,status=1)["certificate"]=="rejected"
    assert run(*gate,pin+"64:16:47:8:32:32",art)["ok"]


def sum_cases():
    original = ("module sums; #pure #terminates Option<u8> f(u8 x,u8 y){"
                "if(x>255-y){return None;}return Some(x+y);}")
    src.write_text(original)
    args = [*issue,"--proof-cache",folder/"sum-cache"]
    assert not run(*args)["cacheHit"] and run(*args)["cacheHit"]
    proof = art.read_bytes()
    gate = ("check",src,"--require-cert","f@unsigned-sum-v1",art)
    assert run(*gate)["requiredRule"]=="unsigned-sum-v1"
    slot, = (folder/"sum-cache").iterdir()
    slot.write_bytes(slot.read_bytes().replace(b"sum 2 2 0 0",b"sum 2 1 0 0"))
    assert not run(*args)["cacheHit"] and art.read_bytes()==proof
    def rejected(row):
        if "diagnostics" in row:
            assert row["diagnostics"][0]["code"].startswith("E070")
        else:
            assert row["certificate"]=="rejected" and not row["checked"]

    for old,new in (("x>","x>="),("-y","-x"),("+y","+x"),("255-","254-")):
        src.write_text(original.replace(old,new))
        rejected(run(*args,status=1))
        assert art.read_bytes()==proof
        # Forge the header to match a false theorem. For the cutoff
        # also forge the first witness so it names that same literal.
        bad = proof.replace(old.encode(),new.encode(),1)
        art.write_bytes(bad.replace(b"sum 255",b"sum 254") if old=="255-" else bad)
        rejected(run(*replay,status=1))
        art.write_bytes(proof)
    src.write_text(original.replace("x+y","y+x"))
    assert run(*replay,status=1)["certificate"]=="rejected"
    assert not run(*args)["cacheHit"] and art.read_bytes()!=proof
    assert run(*gate)["ok"]


def field_cases():
    original = "module packed; #pure #terminates u8 f(u64 x){return cast<u8>((x/4294967296)%256);}"
    src.write_text(original)
    args = [*issue,"--proof-cache",folder/"bit-cache"]
    assert not run(*args)["cacheHit"] and run(*args)["cacheHit"]
    proof = art.read_bytes()
    report = run(*replay)
    assert (report["inputWidth"],report["bitOffset"],report["width"])==(64,32,8)
    gate = ("check",src,"--require-cert")
    selector = "f@unsigned-field-v1="
    assert run(*gate,selector+"64:32:8",art)["requiredRule"]==selector[2:]+"64:32:8"
    for layout in ("64:31:8","64:32:16","32:23:8"):
        assert run(*gate,selector+layout,art,status=1)["certificate"]=="rejected"
    for layout in ("64:032:8","64:57:8","64:32","64:8:8:","16:0:16","64:-1:8","64:0:0"):
        invalid = subprocess.run([CC,*gate,selector+layout,art],cwd=folder,capture_output=True,timeout=10)
        assert invalid.returncode==2,invalid
    slot, = (folder/"bit-cache").iterdir()
    slot.write_bytes(slot.read_bytes().replace(b"bit 0 0 255 0",b"bit 0 0 254 0"))
    assert not run(*args)["cacheHit"] and art.read_bytes()==proof
    for old,new in (("4294967296","4294967297"),("4294967296","9223372036854775808"),
                    ("%256","%255"),("u8","u16")):
        src.write_text(original.replace(old,new))
        result = run(*args,status=1)
        assert result["certificate"]=="rejected" and "bitOffset" not in result
        assert art.read_bytes()==proof
        # A matching replacement header cannot establish the bit identity.
        art.write_bytes(proof.replace(old.encode(),new.encode()))
        assert run(*replay,status=1)["certificate"]=="rejected"
        art.write_bytes(proof)
    src.write_text(original.replace("4294967296","65536"))
    assert run(*replay,status=1)["certificate"]=="rejected"
    assert not run(*args)["cacheHit"] and run(*replay)["bitOffset"]==16
    assert run(*gate,selector+"64:32:8",art,status=1)["certificate"]=="rejected"


def share_cases():
    original = ("module workers; #pure #terminates usize f(usize n,usize p){if(p<1){return 1;}"
                "usize q=n/p;if(q==0){return 1;}return q;}")
    src.write_text(original)
    args = [*issue,"--proof-cache",folder/"share-cache"]
    assert not run(*args)["cacheHit"] and run(*args)["cacheHit"]
    proof = art.read_bytes()
    for old,new in (("n/p","p/p"),("return q","return n"),("q==0","q<=1"),
                    ("p<1","p<=1"),("return 1;","return 0;")):
        src.write_text(original.replace(old,new))
        assert run(*args,status=1)["certificate"]=="rejected"
        assert art.read_bytes()==proof
        assert run(*replay,status=1)["certificate"]=="rejected"
    # Forge a new header and preserve every rank in the derivation.
    src.write_text(original.replace("n/p","p/p"))
    art.write_bytes(proof.replace(b"q=n/p",b"q=p/p"))
    assert run(*replay,status=1)["certificate"]=="rejected"
    src.write_text(original)
    slot, = (folder/"share-cache").iterdir()
    slot.write_bytes(slot.read_bytes().replace(b"shr 0 3 0 1",b"shr 0 0 0 1"))
    assert not run(*args)["cacheHit"] and art.read_bytes()==proof


def status_cases():
    original = ("module close; i64 f(i64 x,i64 y){if(x>0){return -5;}if(x<0){return x;}"
                "if(y>0){return -5;}return y;}")
    src.write_text(original)
    args = [*issue,"--proof-cache",folder/"status-cache"]
    assert not run(*args)["cacheHit"]
    proof = art.read_bytes()
    assert run(*args)["cacheHit"]
    assert run(*replay)["rule"] == "status-selection-v1"
    slot, = (folder/"status-cache").iterdir()
    damaged = slot.read_bytes().replace(b"sts 0 0 1 0",b"sts 0 0 1 1")
    assert damaged != slot.read_bytes()
    slot.write_bytes(damaged)
    assert not run(*args)["cacheHit"] and art.read_bytes()==proof
    lines = proof.splitlines(keepends=True)
    for i in range(-9,0):
        for j in range(1,5):
            fields = lines[i].split()
            fields[j] = str(int(fields[j]) ^ 1).encode()
            forged = lines.copy()
            forged[i] = b" ".join(fields)+b"\n"
            art.write_bytes(b"".join(forged))
            assert run(*replay,status=1)["certificate"] == "rejected"
    src.write_text(original.replace("return x;", "return y;"))
    forged = proof.replace(b"return x",b"return y")
    for y in range(3):
        forged = forged.replace(f"sts 0 {y} 1 0".encode(),f"sts 0 {y} 1 1".encode())
    art.write_bytes(forged)
    assert run(*replay,status=1)["certificate"] == "rejected"
    art.write_bytes(proof)
    for old,new,state in (("return x;","return y;","rejected"),("return y;","return x;","rejected"),
                          ("x>0","x<0","rejected"),("y>0","y<0","rejected"),
                          ("y>0","x>0","unsupported"),("y>0","y>=0","unsupported"),
                          ("-5","-6","unsupported"),("i64","isize","unsupported"),
                          ("i64 f","async i64 f","unsupported"),("y){if","y)#requires(x<=0){if","unsupported"),
                          ("return x;","return x+0;","unsupported")):
        src.write_text(original.replace(old,new))
        for cmd in (args,replay):
            result = run(*cmd,status=1)
            assert result.get("certificate")==state and not result["checked"], (old,new,result)
        assert art.read_bytes()==proof
    src.write_text(original.replace("if(x>0){return -5;}if(x<0){return x;}",
                                    "if(x<0){return x;}if(x>0){return -5;}"))
    assert run(*replay,status=1)["certificate"]=="rejected"
    assert not run(*args)["cacheHit"] and art.read_bytes()!=proof


def cache_and_constructor():
    src.write_text(source("min", "x<y"))
    args = [*issue, "--proof-cache", folder/"proofs"]
    assert not run(*args)["cacheHit"]
    first = art.read_bytes()
    src.write_text("// moved\n" + source("min", "x<y"))
    assert run(*args)["cacheHit"] and art.read_bytes() == first
    slot, = (folder/"proofs").iterdir()
    slot.write_bytes(slot.read_bytes().replace(b"ext 0 0 1 1", b"ext 0 0 1 0"))
    assert not run(*args)["cacheHit"] and art.read_bytes() == first
    assert run(*args)["cacheHit"]
    for rule, test in (("min", "x<=y"), ("max", "x>=y"), ("pick", "c")):
        src.write_text(source(rule, test))
        assert run(*replay, status=1)["certificate"] == "rejected"
        assert not run(*args)["cacheHit"]
        assert run(*replay)["rule"] == RULES[rule]
    # A faulty constructor offers the opposite binder for each true exit.
    # Replay and mandatory checks never need to execute that constructor.
    driver, tools = folder/"install/build/c100", folder/"install/tools"
    driver.parent.mkdir(parents=True)
    tools.mkdir()
    shutil.copy2(CC, driver)
    shutil.copy2(ROOT/"tools/cert.c100", tools/"cert.c100")
    maker = (ROOT/"tools/derive.c100").read_text()
    (tools/"derive.c100").write_text(maker.replace("io_goal(4)", "io_goal(5)")
                                    .replace("io_goal(6)", "io_goal(7)"))
    for rule, test in (("min", "x<y"), ("max", "x>y"), ("pick", "c")):
        src.write_text(source(rule, test))
        run(*issue)
        proof = art.read_bytes()
        assert run(*issue, cc=driver, status=1)["certificate"] == "rejected"
        assert art.read_bytes() == proof
        assert run(*replay, cc=driver)["certificate"] == "checked"
        run("check", src, "--require-cert", "f", art, cc=driver)


with tempfile.TemporaryDirectory(prefix="selection proofs ") as tmp:
    folder = Path(tmp)
    src, art = folder/"example.c100", folder/"proof.cert"
    issue = ["prove", src, "--certify", "f", "-o", art]
    replay = ["replay-proof", src, "f", art]
    std = ROOT/"std/core.c100"
    d = run("prove", std, "--certify", "select_u32", "--strict", "-o", art)
    assert d == run("replay-proof", std, "select_u32", art)
    assert d["checked"] == ["false", "true", "selected-binder"]
    assert not d["native_code"] and not d["whole_program"] and d["scope"] == "typed-ast"
    for sign, width in product("iu", (8, 16, 32, 64)):
        for rule, test in (("min", "y>=x"), ("max", "y<=x"), ("pick", "!c")):
            src.write_text(source(rule, test, "yx" if rule == "pick" else "xy",
                                  sign + str(width), otherwise=True))
            d = run(*issue)
            assert d["width"] == width and d["signed"] == (sign == "i")
            assert d["rule"] == RULES[rule] and run(*replay) == d
    oracle()
    for rule, test in (("min", "x<y"), ("max", "x>y"), ("pick", "c")):
        mutate(rule, test)
    pack_cases()
    sum_cases()
    field_cases()
    share_cases()
    status_cases()
    cache_and_constructor()
print("Selection certificates passed 8 integer types, 200 branch programs, mutation and independent replay")
