"""Check the symbolic inventory independently of certificate replay."""
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()


def tally(goals):
    status = Counter(g["status"] for g in goals)
    detail = Counter(g["analysis"] for g in goals)
    assert status["unknown"] == sum(detail[k] for k in ("unsupported", "timeout", "inconclusive"))
    return {"total": len(goals), **{k: status[k] for k in ("proved", "refuted", "unknown")},
            **{k: detail[k] for k in ("unsupported", "timeout", "inconclusive")}}


def report(path, *args, status=0):
    run = subprocess.run([CC, "prove", path, "--json", *args], cwd=ROOT,
                         capture_output=True, timeout=30)
    assert run.returncode == status, (path, args, run.stderr[:500], run.stdout[:500])
    data = json.loads(run.stdout)
    assert data["schema"] == 1 and data["ok"] == (status == 0)
    goals = data["obligations"]
    inv = data["inventory"]
    assert inv["version"] == inv["obligationVersion"] == 1
    assert inv["selection"] == "concrete-functions"
    assert inv["profile"]["integers"] == "checked"
    assert inv["symbolic"] == tally(goals)
    assert all(data[k] == inv["symbolic"][k] for k in ("proved", "unknown", "refuted"))
    assert inv["replay"] == {"status": "not-run", "checked": 0, "missing": len(goals)}
    assert set(inv["omitted"]) >= {"ownership-and-loans", "scheduler-progress", "native-code"}
    modes = Counter(g["enforcement"] for g in goals)
    assert inv["enforcement"] == {k: modes[k] for k in ("static", "guarded", "blocked")}
    domains = {d["domain"]: d for d in inv["domains"]}
    assert {k for k, d in domains.items() if d["coverage"] == "omitted"} == {
        "floating-point", "domain-libraries"}
    for key, d in domains.items():
        assert d["symbolic"] == tally([g for g in goals if g["domain"] == key])
    funcs = {f["id"]: f for f in inv["functions"]}
    assert len(funcs) == len(inv["functions"]) == data["termination"]["functions"]
    sites = {s["id"]: s for s in inv["sites"]}
    assert len(sites) == len(inv["sites"])
    seen = Counter()
    counts = Counter()
    for i, g in enumerate(goals, 1):
        assert g["id"] == i and g["scope"] == inv["scope"] == "typed-ast"
        assert g["certificate"] == "missing"
        assert (g["analysis"] == "decided") == (g["status"] != "unknown")
        assert len(g["pathOrigins"]) == len(g["path"]) <= 64
        assert set(g["pathOrigins"]) <= set(data["dependencies"])
        if g["pathTruncated"]:
            assert len(g["path"]) == 64
        if g["mandatory"] and g["status"] != "proved":
            assert g["enforcement"] == "blocked"
        f = funcs[g["functionId"]]
        assert g["function"] == f["function"] and g["module"] == f["source"]["module"]
        counts[f["id"]] += 1
        assert counts[f["id"]] == g["ordinal"]
        site = sites[g["siteId"]]
        assert site["kind"] == g["kind"] and site["domain"] == g["domain"] in domains
        assert site["source"] == dict(module=g["origin"], start=g["start"], end=g["end"])
        seen[site["id"]] += 1
    for k, s in sites.items():
        assert s["owner"] is None or s["owner"] in funcs
        assert s["generated"] == seen[k]
        assert s["coverage"] == ("generated" if seen[k] else "not-generated")
    assert all(f["obligations"] == counts[k] for k, f in funcs.items())
    assert inv["siteCounts"] == dict(selected=len(sites), generated=len(seen),
                                    notGenerated=len(sites) - len(seen))
    return data


def exercise(folder):
    good = ROOT / "examples/midpoint.c100"
    safe = report(good, "--strict")
    assert safe == report(good, "--strict")
    assert safe["proved"] == 9 and safe["inventory"]["siteCounts"]["generated"] == 6
    assert safe["inventory"]["functions"][0]["inputs"][0] == {
        "name": "a", "type": {"name": "u32", "bits": 32, "signed": False}}
    timed = report(good, "--timeout", "0")
    assert timed["timeout"] and timed["inventory"]["symbolic"]["timeout"] == len(timed["obligations"])
    count = report(ROOT / "examples/count.c100", "--timeout", "0", status=1)
    assert any(g["mandatory"] and g["analysis"] == "timeout" for g in count["obligations"])
    async_report = report(ROOT / "examples/async.c100")
    assert async_report["progress"]["status"] == "unknown"
    assert any(g["domain"] == "tasks-resources" and g["analysis"] == "unsupported"
               for g in async_report["obligations"])

    path = folder / "sites.c100"
    path.write_text("""module sites;
        type Op=fn(i32)->i32;
        i32 apply(Op f, i32 x){return f(x);}
        i32 allocate(){auto p=alloc(3);auto x=*p;free(p);return x;}
        i32 square(i32 x){return x*x;}
        void fail(){#check(false);}
        void pruned(){if(false){#prove(false);} #check(true || 1/0==2);}
    """)
    ordinary = report(path)
    strict = report(path, "--strict", status=1)
    assert ordinary["inventory"]["symbolic"] == strict["inventory"]["symbolic"]
    assert strict["inventory"]["enforcement"]["blocked"] == 4
    assert ordinary["inventory"]["symbolic"] == {
        "total": 5, "proved": 1, "refuted": 1, "unknown": 3,
        "unsupported": 2, "inconclusive": 1, "timeout": 0}
    assert {s["kind"] for s in ordinary["inventory"]["sites"] if s["generated"] == 0} == {
        "prove", "nonzero divisor", "division overflow"}

    path.write_text("""module sites;
        T unused<T>(T n){return n;}
        T inc<T>(T n){return n+1;}
        i32 main(){auto f=fn()->i32{#check(true);return 0;};
                   auto x=inc::<u8>(1);return inc::<i32>(f());}
    """)
    generic = report(path)["inventory"]
    assert {t["function"] for t in generic["templates"]} == {"unused", "inc"}
    assert [d["function"] for d in generic["functions"]].count("<lambda>") == 1
    instances = [d for d in generic["functions"] if d["function"] == "inc"]
    assert len(instances) == 2 and {d["resultType"]["name"] for d in instances} == {"u8", "i32"}
    assert all("firstUse" in d for d in instances)

    path.write_text("""module sites;
        Result<i32,u8> test(bool gate, Result<i32,u8> r) #ensures(gate) {
            i32 n=r?; return Ok(n);
        }
        i32 impossible(i32 n) #requires(n > 0) #requires(n <= 0){return n;}
    """)
    paths = report(path)
    exits = [g for g in paths["obligations"] if g["kind"] == "ensures"]
    assert len(exits) == 2 and len({g["siteId"] for g in exits}) == 1
    assert {g["exit"]["kind"] for g in exits} == {"propagation", "return"}
    assert paths["inventory"]["functions"][1]["entry"] == "infeasible"

    (folder / "dep.c100").write_text("""module dep;
        pub u8 inc(u8 a) #requires(a>=1) #requires(a<255){return a+1;}
    """)
    path.write_text("module sites;import dep;i32 main(){return cast<i32>(dep.inc(3));}")
    imported = report(path, "--strict")
    req = [g for g in imported["obligations"] if g["kind"] == "requires"]
    assert len(req) == 2 and req[0]["siteId"] == req[1]["siteId"]
    assert all(g["clause"]["module"] == "dep" for g in req)
    assert req[0]["clause"] != req[1]["clause"]

    path.write_text("module sites;void f(){" + "#check(true);" * 66 + "}")
    paths = report(path)["obligations"]
    assert not paths[64]["pathTruncated"] and paths[65]["pathTruncated"]
    path.write_text("module sites;i32 zero(){return 0;}")
    assert report(path)["inventory"]["siteCounts"]["selected"] == 0


with tempfile.TemporaryDirectory() as tmp:
    exercise(Path(tmp))
print("Symbolic inventory, source sites, domain gaps and missing replay evidence passed")
