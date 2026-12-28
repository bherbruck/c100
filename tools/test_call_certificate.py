"""Replay direct calls with shared premises, imported contracts and live edits."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from test_live_certificate import REJECTED, run, start
from test_proof_jobs import wait, quit_session


def fn(name, expr):
    return (f"#pure u32 {name}(u32 a,u32 b) #requires(a<=b) "
            f"#ensures(a<=result&&result<=b) {{return {expr};}}\n")


def issue(hits=None, status=0):
    args = ["--proof-cache", cache] if hits is not None else []
    obj = json.loads(run("prove", app, "--certify", "range", "-o", art, "--json",
                         *args, status=status, env=dict(os.environ, PATH="")))
    assert obj["ok"] == (status == 0), obj
    if not status:
        assert obj["checked"] == ["callee-ranges", "call-preconditions", "range"]
        if hits is not None:
            assert obj["lemmaHits"] == hits and obj["lemmas"] == 4, obj
            assert obj["cacheHit"] == (hits == 4) == (obj["derive_ns"] == 0)
            assert obj["replay_ns"] > 0
    return obj


def replay(status=0):
    obj = json.loads(run("replay-proof", app, "range", art, "--json",
                         status=status, env=dict(os.environ, PATH="")))
    assert obj["ok"] == (status == 0), obj
    return obj


def published(reply, rev, error=None):
    assert reply["revision"] == rev and reply["ok"] == (error is None), reply
    assert reply.get("error") == error, reply
    assert reply["activeCertificate"] == dict(function="range", revision=rev,
                                               scope="typed-ast", status="checked"), reply


def live(native):
    leaf.write_text(original)
    issue()
    with start("live", app, "--require-cert", "range", art,
               *(["--native"] if native else [])) as (p, read):
        published(read(), 1)
        handle = read("handle range")["handle"]
        call = f"call {handle} 0 100"
        assert read(call)["value"] == 40
        leaf.write_text(updated)
        published(read("reload 1"), 1, REJECTED)
        assert read("prepare 1")["proofJob"]["ticket"] == 1
        issue()
        wait(read, 1, "rejected")
        published(read("commit 1"), 1, REJECTED)
        assert read("prepare 1")["proofJob"]["ticket"] == 2
        wait(read, 2)
        leaf.write_text(updated + "// equivalent\n")
        published(read("commit 2"), 1, "stale inputs")
        assert read(call)["value"] == 40
        assert read("prepare 1")["proofJob"]["ticket"] == 3
        wait(read, 3)
        published(read("commit 3"), 2)
        assert read(call)["value"] == 28
        quit_session(p)


def imports():
    leaf.write_text(original)
    middle = root/"middle.c100"
    module = "module middle;\nimport mathbase;\npub " + fn(
        "prefix", "mathbase.between(a,mathbase.between(a,b))")
    middle.write_text(module)
    (root/"side.c100").write_text("module side;\npub " + fn("fixed", "a+(b-a)/5"))
    source = ("module app;\nimport middle;\nimport side;\n" +
              fn("range", "middle.prefix(side.fixed(a,b),b)") +
              "i32 main(){return cast<i32>(range(0,100));}\n")
    app.write_text(source)
    issue(0)
    bound = art.read_text()
    assert issue(4)["rule"] == "ordered-calls-v1" and art.read_text() == bound
    assert [d["function"] for d in replay()["dependencies"]] == ["fixed", "between", "prefix"]
    assert bound.count("C100-DEPENDENCY 1") == 3 and bound.count("use ") == 4
    # Corrupt each slot separately. Even intact parent hits cannot hide invalid child rows.
    for slot in list(cache.iterdir()):
        data = slot.read_text()
        slot.write_text(data[:-2]+"9\n")
        issue(3)
        assert slot.read_text() == data and art.read_text() == bound
    for before, after in [
        ("ordered-calls-v1", "ordered-calls-v2"), ("C100-DEPENDENCY 1", "C100-DEPENDENCY 2"),
        ("module mathbase", "module elsewhere"), ("signature 3", "signature 1"),
        ("call 3 middle prefix 2 1", "call 3 middle prefix 0 1"),
        ("bound-substitution-v1", "bound-substitution-v2"), ("/2", "/3"),
        ("lin 4 1 1 1", "lin 4 1 1 0"), ("use 2", "use 1"),
        ("use 1 0 2 3", "use 1 0 3 3"), ("use 1 0 2 3\n", ""),
        ("use 1 0 1 2", "use 1 1 0 2"), ("use 1 0 1 2", "use 1 0 1 3"),
        ("use 2 2 1 3", "use 2 2 1 3\nuse 2 2 1 3")
    ]:
        assert before in bound
        art.write_text(bound.replace(before, after, 1))
        assert replay(1)["certificate"] == "rejected"
    art.write_text(bound)
    leaf.write_text("// moved\n" + original + "u32 other(){return 3;}\n")
    issue(4)
    assert art.read_text() == bound
    leaf.write_text(original.replace("#pure ", ""))
    replay(1)
    leaf.write_text(original + "pub " + fn("other", "a+(b-a)/2"))
    middle.write_text(module.replace("mathbase.between", "mathbase.other"))
    replay(1)
    middle.write_text(module)
    leaf.write_text(original.replace("a<=b", "a<b"))
    assert issue(status=1)["certificate"] == "unsupported"
    assert art.read_text() == bound
    leaf.write_text(updated)
    replay(1)
    obj = issue(1)
    assert [d["cacheHit"] for d in obj["dependencies"]] == [True, False, False]
    issue(4)
    replay()
    live(False)
    live(True)


def local():
    base = "module local;\n" + fn("half", "a+(b-a)/2")
    for width in (8, 16, 32):
        for expr in ("half(a,half(a,b))", "half(half(a,b),b)",
                     "half(half(a,a),half(b,b))", "half(b,b)"):
            app.write_text((base + fn("range", expr)).replace("u32", f"u{width}"))
            assert issue() == replay()
    app.write_text(base + fn("range", "half(a,b)"))
    issue()
    # A typed header AND a matching proof row cannot assume b <= a.
    bad = art.read_text().replace("half 0 1", "half 1 0").replace("use 1 0 1 2", "use 1 1 0 2")
    art.write_text(bad)
    app.write_text(base + fn("range", "half(b,a)"))
    assert replay(1)["certificate"] == issue(status=1)["certificate"] == "rejected"
    assert art.read_text() == bad
    for expr in ("half(half(b,b),half(a,a))", "half(b,half(a,b))", "half(half(a,b),a)"):
        app.write_text(base + fn("range", expr))
        assert issue(status=1)["certificate"] == "rejected"
    for expr in ("range(a,b)", "half(a,b)+1", "half(a+1,b)", "a"):
        app.write_text(base + fn("range", expr))
        assert issue(status=1)["certificate"] == "unsupported"
    # Two wrappers share one premise. A single proof of half suffices.
    app.write_text(base + fn("lo", "half(a,a)") + fn("hi", "half(b,b)") +
                   fn("range", "half(lo(a,a),hi(b,b))"))
    assert len(issue()["dependencies"]) == 3
    replay()
    for n in (8, 9):
        app.write_text(base + fn("range", "half(a," * n + "b" + ")" * n))
        issue(status=int(n > 8))
    for n, count, rc in [(16, 1, 0), (17, 1, 1), (16, 8, 2)]:
        chain = "module module_name;\n" + fn("fn0", "a+(b-a)/2")
        for i in range(1, n):
            chain += fn("range" if i == n-1 else f"fn{i}", f"fn{i-1}(a," * count + "b" + ")" * count)
        app.write_text(chain)
        issue(status=rc)
        if rc:
            assert art.read_bytes() == saved
        else:
            replay()
            saved = art.read_bytes()


def quarter():
    src = Path("examples/quarter.c100")
    run("prove", "std/math.c100", "--certify", "midpoint", "-o", art, "--proof-cache", root/"std")
    obj = json.loads(run("prove", src, "--certify", "lower_quarter", "-o", art,
                         "--proof-cache", root/"std", "--json"))
    assert obj["lemmas"] == 2 and obj["lemmaHits"] == 1 and obj["dependencies"][0]["cacheHit"]
    args = [src, "--require-cert", "lower_quarter", art]
    run("check", *args)
    run("run", *args)
    for level in ("0", "2"):
        run("build", *args, "--opt", level, "-o", root/"quarter")
        subprocess.run([root/"quarter"], timeout=5, check=True)


with tempfile.TemporaryDirectory(prefix="proof dependencies ") as tmp:
    root = Path(tmp)
    app, art, cache = root/"app.c100", root/"proof", root/"cache"
    leaf = root/"mathbase.c100"
    original = "module mathbase;\npub " + fn("between", "a+(b-a)/2")
    updated = original.replace("/2", "/3")
    imports()
    local()
    quarter()
print("Ordered call replay passed imported dependencies, cache repair, substitution and live rollback")
