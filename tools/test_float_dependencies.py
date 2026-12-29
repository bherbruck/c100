"""Check typed product lemma reuse, caller coverage and stale publication."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from test_live_certificate import CC, start
from test_proof_jobs import quit_session, wait

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples/numerical"
CALLER = (EXAMPLES / "product_add.c100").read_text()
LEAF = (EXAMPLES / "accuracy.c100").read_text()
UPDATED = LEAF.replace("1000000000", "999999999")
RULE = "ieee-product-add-v1"
PIN = f"blend@{RULE}=64:800:800:12:1:8589934592:1:1000000000"
NO_HOST = dict(os.environ, PATH="", C100_CLANG="/no/clang")


def run(*args, status=0, cc=CC, env=NO_HOST):
    p = subprocess.run([cc, *args], capture_output=True, text=True, timeout=45, env=env)
    assert p.returncode == status, (args, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def report(*args, **options):
    data = json.loads(run(*args, "--json", **options).stdout)
    assert data["ok"] == (options.get("status", 0) == 0), data
    return data


def issue(*, library=None, destination=None, **options):
    flags = ["--proof-cache", library] if library else []
    return report("prove", src, "--strict", "--certify", "blend",
                  "-o", destination or cert, *flags, **options)


def replay(status=0, proof=None):
    return report("replay-proof", src, "blend", proof or cert, status=status)


def cached(hits, helper):
    data = issue(library=cache)
    leaf, = data["dependencies"]
    assert (data["lemmas"], data["lemmaHits"]) == (2, hits), data
    assert data["cacheHit"] == (hits == 2)
    assert leaf["cacheHit"] == helper
    assert 0 < leaf["replay_ns"] < data["replay_ns"]
    assert 0 <= leaf["cache_ns"] <= data["cache_ns"]
    assert data["issue_ns"] >= data["derive_ns"] + data["replay_ns"] + data["cache_ns"]
    if helper:
        assert leaf["derive_ns"] == 0
    if hits == 2:
        assert data["derive_ns"] == 0
    assert replay()["certificate"] == "checked"
    return data


def library():
    src.write_text(CALLER)
    dep.write_text(LEAF)
    info = report("prove", src, "--strict")
    claims = [row for row in info["obligations"] if row["function"] == "blend"]
    assert [row["kind"] for row in claims] == ["requires", "requires", "ensures", "accuracy"]
    assert all(row["status"] == "proved" for row in claims)
    formulas = info["inventory"]["formulas"]["roots"]
    assert all(formulas[row["id"]-1]["kind"] == RULE for row in claims)
    # Preload the product lemma independently before issuing any caller.
    run("prove", dep, "--certify", "product", "--proof-cache", cache, "-o", work / "leaf")
    first = cached(1, True)
    assert first["rule"] == RULE
    assert "callee-preconditions" in first["checked"] and "product-replayed" in first["checked"]
    expected = cert.read_bytes()
    cached(2, True)
    # Identical imported semantics survive relabeling and trivia.
    dep.write_text("// comment\n" + LEAF + "\ni32 unused(){return 9;}\n")
    src.write_text("// line\n" + CALLER)
    cached(2, True)
    assert cert.read_bytes() == expected
    run("check", src, "--require-cert", PIN, cert)
    src.write_text(CALLER.replace("800.0", "801.0", 1))
    replay(1)
    cached(1, True)
    assert expected != cert.read_bytes()
    dep.write_text(UPDATED)
    replay(1)
    changed = cached(0, False)
    assert changed["dependencies"][0]["absoluteError"]["denominator"] == "999999999"
    cached(2, True)
    dep.write_text(LEAF)
    src.write_text(CALLER)
    cached(2, True)
    assert cert.read_bytes() == expected
    # Corrupt only the helper slot. A warm caller cannot hide a bad proof.
    slot, = [p for p in cache.iterdir() if p.read_bytes().endswith(b"prd 52 1023 33 34\n")
             and b"1000000000)" in p.read_bytes()]
    prior = slot.read_bytes()
    slot.write_bytes(prior.replace(b"33 34", b"32 33"))
    cached(1, False)
    assert prior == slot.read_bytes() and expected == cert.read_bytes()
    parent, = [p for p in cache.iterdir() if b"pad 800 800" in p.read_bytes()]
    parent.write_bytes(parent.read_bytes().replace(b"pad 1 0 1 2", b"pad 1 1 0 2"))
    cached(1, True)
    assert expected == cert.read_bytes()
    # Cache usage must not authorize replacing the imported source.
    issue(library=cache, destination=dep, status=2)
    assert dep.read_text() == LEAF
    # Concurrent writers of the same two lemmas publish complete files.
    racing = work / "shared"
    def writer(i):
        out = work / f"proof-{i}"
        issue(library=racing, destination=out)
        assert out.read_bytes() == expected
        replay(proof=out)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(writer, range(4)))
    assert issue(library=racing)["cacheHit"]


def forged():
    original = cert.read_bytes()
    for old, new in [
        (b"call p accuracy product x y", b"call p accuracy product y x"),
        (b"product-add-v1", b"mul-add-v1"), (b"dyadic-product-link-v1", b"dyadic-grid-v1"),
        (b"module accuracy", b"module attacker"), (b"signature 3 0 0", b"signature 0 0 0"),
        (b"mul-rne", b"mul-rtz"), (b"ieee-product-v1", b"ieee-product-v2"),
        (b"1000000000)", b"999999999)"), (b"8589934592)", b"8589934593)"),
        (b"prd 52 1023 33 34", b"prd 52 1023 33 35"),
        (b"pad 1 0 1 2", b"pad 2 0 1 2"), (b"pad 1 0 1 2", b"pad 1 1 0 2"),
        (b"pad 34 34 2 34", b"pad 34 34 1 34"),
    ]:
        assert old in original
        cert.write_bytes(original.replace(old, new))
        assert replay(1)["checked"] == []
    start = original.index(b"C100-DEPENDENCY ")
    rows = original.index(b"prd ")
    parent = original.index(b"pad ")
    for edit in (original[:start] + original[parent:], original[:rows] + original[parent:],
                 original[:parent], original[:rows] + original[rows:parent] + original[rows:],
                 original[:rows] + original[parent:] + original[rows:parent]):
        cert.write_bytes(edit)
        assert replay(1)["checked"] == []
    cert.write_bytes(original)
    for text in ("64:800:800:12:1:8589934592", "64:800:800:12:1:1:1:0",
                 "64:800:800:12:1:0:1:1", "64:800:800:12:1:1:01:2"):
        run("check", src, "--require-cert", f"blend@{RULE}={text}", cert, status=2)
    for wrong in (PIN.replace("1000000000", "999999999"), PIN.replace("800", "700"),
                  PIN.replace("8589934592", "8589934591"), "blend@ieee-mul-add-v1"):
        run("check", src, "--require-cert", wrong, cert, status=1)
    # The direct checker rejects out-of-scope links independently.
    values = [64, 64, 1000, 1000, 34, 1, 1000000000, 800, 800, 12, 2, 1, 0, 1, 2]
    def link(args):
        return int(run("eval", ROOT / "tools/rounding.c100", "product_add_link",
                       "--root", ROOT, *map(str, args)).stdout)
    assert link(values) == 1
    for index, bad in enumerate((16, 32, 999, 999, 33, 0, 0, 1001, 0, 1001, 1, 2, 1, 0, 1)):
        changed = values[:]
        changed[index] = bad
        assert link(changed) < 0


def changes():
    dep.write_text(UPDATED)
    assert replay(1)["certificate"] == "rejected"
    issue()
    run("check", src, "--require-cert", PIN, cert, status=1)
    run("check", src, "--require-cert", PIN.replace("1000000000", "999999999"), cert)
    dep.write_text(LEAF)
    issue()
    dep.write_text(LEAF.replace("pub #pure", "pub"))
    replay(1)
    report("check", src)
    dep.write_text(LEAF)
    src.write_text(CALLER.replace("accuracy.product(x, y)", "x * y"))
    assert replay(1)["certificate"] == "rejected"
    assert issue()["rule"] == "ieee-mul-add-v1"
    src.write_text(CALLER)
    plain = "module accuracy; pub #pure f64 product(f64 x, f64 y){return x*y;}"
    # A helper with no evidence, a different operation or missing guard
    # cannot satisfy an already cached caller.
    for text in (plain, LEAF.replace("x * y;", "x + y;"), LEAF.replace("finite(y)", "true"),
                 LEAF.replace("1000.0", "999.0"), LEAF.replace("x * y;", "product(x,y);")):
        dep.write_text(text)
        old = cert.read_bytes()
        issue(library=cache, status=1)
        assert cert.read_bytes() == old
    dep.write_text(LEAF.replace("1000000000", "17179869185"))
    bad_leaf = issue(status=1)
    assert bad_leaf["function"] == "product" and bad_leaf["certificate"] == "refuted"
    dep.write_text(LEAF)
    src.write_text(CALLER.replace("8589934592", "8589934593"))
    bad_parent = issue(status=1)
    assert bad_parent["rule"] == RULE and bad_parent["certificate"] == "refuted"
    assert bad_parent["witness"]["function"] == "replay_multiply_add"
    for edit in ("accuracy.product(y,x) + z", "accuracy.product(x,x) + z",
                 "accuracy.product(x,y) + x", "accuracy.product(x,y+z)",
                 "accuracy.product(accuracy.product(x,y),y) + z"):
        src.write_text(CALLER.replace("accuracy.product(x, y) + z", edit))
        issue(library=cache, status=1)
    src.write_text(CALLER.replace("800.0", "1001.0"))
    issue(library=cache, status=1)
    # Direct local declarations also bind by identity, in either order.
    src.write_text(CALLER.replace("import accuracy;", "").replace("accuracy.product", "product") +
                   LEAF.replace("module accuracy;", ""))
    assert issue()["dependencies"][0]["module"] == "product_add"
    src.write_text(CALLER.replace("f64", "f32").replace("8589934592", "16"))
    dep.write_text(LEAF.replace("f64", "f32").replace("1000000000", "32"))
    assert issue()["errorEnclosure"] == "2/32"
    replay()
    dep.write_text(LEAF)
    src.write_text(CALLER)
    issue()


def closed_box():
    # The child has a wider domain and a looser bound. Apply the
    # tighter grid only to the verified caller with unit input radii.
    cap = 1 << 54
    narrow = CALLER.replace("800.0", "1.0").replace("12.0", "1.0").replace(
        "1, 8589934592", f"3, {cap}")
    pin = f"blend@{RULE}=64:1:1:1:3:{cap}:1:1000000000"
    library = work / "endpoint"
    src.write_text(narrow)
    assert issue(library=library)["errorEnclosure"] == f"3/{cap}"
    assert issue(library=library)["lemmaHits"] == 2
    prior = cert.read_bytes()
    assert b"prd 52 1023 33 34" in prior and b"pad 54 53 3 54" in prior
    run("check", src, "--require-cert", pin, cert)
    # Expanding the sum domain by one crosses a spacing boundary.
    # The stale proof, warm cache and matching leaf must not help.
    src.write_text(narrow.replace("abs(z) <= 1.0", "abs(z) <= 2.0"))
    failure = issue(library=library, status=1)
    assert failure["certificate"] == "refuted" and failure["rule"] == RULE
    witness = failure["witness"]
    assert witness["function"] == "replay_multiply_add"
    assert list(map(int, witness["args"][:7])) == [64, 2, 1, 1, 2, 3, cap]
    assert run("eval", ROOT / witness["file"], witness["function"], "--root", ROOT,
               *witness["args"]).stdout == "1\n"
    assert cert.read_bytes() == prior
    run("check", src, "--require-cert", pin, cert, status=1)
    # A checked certificate keeps the stricter runtime guards.
    src.write_text(narrow + "i32 main(){auto q=blend(1,1,2);return 0;}")
    vm = run("run", src, "--require-cert", pin, cert, status=101)
    assert vm.stderr.startswith("T0004")
    for opt in ("0", "2"):
        binary = work / "narrow"
        run("build", src, "--require-cert", pin, cert, "--opt", opt, "-o", binary, env=os.environ)
        result = subprocess.run([binary], text=True, capture_output=True, timeout=15)
        assert result.returncode == 101 and result.stderr == vm.stderr
    src.write_text(CALLER)
    issue()


def execution():
    dest = work / "binary"
    for body, status in [("#check(blend(2.0,3.0,1.0)==7.0);", 0),
                         ("auto q=blend(801.0,1.0,1.0);", 101),
                         ("auto q=accuracy.product(1001.0,1.0);", 101)]:
        src.write_text(CALLER + "i32 main(){" + body + "return 0;}")
        data = report("prove", src)
        ordinary = [o for o in data["obligations"] if o["function"] == "main" and o["kind"] == "requires"]
        assert ordinary and all(o["status"] == "unknown" for o in ordinary)
        vm = run("run", src, "--require-cert", PIN, cert, status=status)
        if status:
            assert vm.stderr.startswith("T0004")
        for opt in ("0", "2"):
            run("build", src, "-o", dest, "--require-cert", PIN, cert, "--opt", opt, env=os.environ)
            result = subprocess.run([dest], text=True, capture_output=True, timeout=15)
            assert result.returncode == status and result.stderr == vm.stderr


def stale():
    main = CALLER + "i32 answer(){return 7;}"
    for flags in (["--require-cert", PIN, cert], ["--derive-cert", PIN]):
        src.write_text(main)
        dep.write_text(LEAF)
        with start("live", src, *flags, env=NO_HOST) as (proc, read):
            assert read()["revision"] == 1
            src.write_text(main.replace("7;", "8;"))
            assert read("prepare 1")["proofJob"]["ticket"] == 1
            # Same width of text does not exempt a changed helper from
            # the full byte check after worker completion.
            before = dep.stat()
            dep.write_text(LEAF.replace("1000000000", "1000000001"))
            os.utime(dep, ns=(before.st_atime_ns, before.st_mtime_ns))
            wait(read, 1)
            result = read("commit 1")
            assert result["error"] == "stale inputs" and result["revision"] == 1, result
            assert read("call answer")["value"] == 7
            dep.write_text(LEAF)
            assert read("prepare 1")["proofJob"]["ticket"] == 2
            wait(read, 2)
            assert read("commit 2")["revision"] == 2
            assert read("call answer")["value"] == 8
            quit_session(proc)
    src.write_text(CALLER)


def missing_checker():
    partial = work / "isolated"
    cc = partial / "build/c100"
    cc.parent.mkdir(parents=True)
    shutil.copy2(CC, cc)
    for file in ("std/proof.c100", "tools/ieee.c100", "tools/rounding.c100"):
        target = partial / file
        target.parent.mkdir(exist_ok=True)
        shutil.copy2(CC.parent.parent / file, target)
    cached(2, True)
    checker = partial / "tools/rounding.c100"
    checker.write_text(checker.read_text().replace("i32 product_add_link(", "i32 missing("))
    prior = cert.read_bytes()
    result = issue(library=cache, status=2, cc=cc)
    assert result["certificate"] == "unknown" and cert.read_bytes() == prior


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="numerical dependencies ") as directory:
        work = Path(directory)
        src, dep = work / "product_add.c100", work / "accuracy.c100"
        cache, cert = work / "cache", work / "bound"
        library()
        forged()
        changes()
        closed_box()
        execution()
        stale()
        missing_checker()
    print("Checked numerical lemma reuse, dependency edits, cache timing and rollback passed")
