"""Differential checks for the direct proof inventory. No replay oracle in the compiler."""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import test_inventory as checks

ROOT = Path(__file__).resolve().parents[1]


def sites(d):
    return Counter((s["kind"], s["domain"], s["source"]["module"], s["source"]["start"],
                    s["source"]["end"], s["generated"]) for s in d["inventory"]["sites"])


def occurrences(d):
    return Counter((g["kind"], g["origin"], g["start"], g["end"], g["function"],
                    g["module"], g["mandatory"]) for g in d["obligations"])


def exercise(folder, cli, zero):
    def report(cc, path, *args, status=0):
        checks.CC = cc
        return checks.report(path, *args, status=status)

    def compare(path, *args, status=0):
        native = report(cli, path, *args, status=status)
        ref = report(zero, path, *args, status=status)
        assert sites(native) == sites(ref), (path, sites(native)-sites(ref), sites(ref)-sites(native))
        assert occurrences(native) == occurrences(ref), (path, occurrences(native)-occurrences(ref),
                                                         occurrences(ref)-occurrences(native))
        return native, ref

    sample = ROOT/"examples/midpoint.c100"
    direct, reference = compare(sample, "--strict")
    assert direct == report(cli, sample, "--strict")
    assert direct["obligations"] == reference["obligations"]
    for key in ("functions", "sites", "symbolic", "domains", "enforcement", "replay"):
        assert direct["inventory"][key] == reference["inventory"][key]
    checks.midpoint(direct)
    timed, _ = compare(sample, "--timeout", "0")
    assert timed["timeout"] and timed["inventory"]["symbolic"]["timeout"] == 9
    count = ROOT/"examples/count.c100"
    counted, _ = compare(count)
    assert counted["termination"]["proved"] == 1
    assert counted["inventory"]["formulas"]["truncated"]
    assert any(c.get("verifier") == "mandatory" for c in counted["inventory"]["formulas"]["roots"])
    exhausted = report(cli, count, "--timeout", "0", status=1)
    assert exhausted["inventory"]["enforcement"]["blocked"]
    async_report, other = compare(ROOT/"examples/async.c100")
    assert async_report["progress"] == other["progress"]
    assert async_report["inventory"]["symbolic"] == other["inventory"]["symbolic"]
    assert async_report["inventory"]["siteCounts"]["notGenerated"] == 2
    calls, _ = compare(ROOT/"examples/quarter.c100")
    assert set(calls["dependencies"]) == {"quarter", "std.math"}
    assert any(g["module"] != g["origin"] for g in calls["obligations"])

    path = folder/"source.c100"
    path.write_text("""module sites;
        type Op=fn(i32)->i32;
        i32 apply(Op f, i32 x){return f(x);}
        i32 allocate(){auto p=alloc(3);auto x=*p;free(p);return x;}
        i32 square(i32 x){return x*x;}
        void fail(){#check(false);}
        void pruned(){if(false){#check(false);} #check(true || 1/0==2);}
    """)
    ordinary, other = compare(path)
    assert ordinary["inventory"]["symbolic"] == other["inventory"]["symbolic"]
    strict, _ = compare(path, "--strict", status=1)
    assert strict["inventory"]["enforcement"]["blocked"] == 4
    assert ordinary["inventory"]["symbolic"] == strict["inventory"]["symbolic"]
    assert {s["kind"] for s in strict["inventory"]["sites"] if not s["generated"]} == {
        "check", "nonzero divisor", "division overflow"}

    # A guard or dead continuation in one match arm cannot justify
    # pruning another arm or proving a bound there or after the join.
    for body, kind, arg in [
            ("match(arg){Some(v)=>{if(true){return 0;}} None=>{#check(false);}} return 0;", "check", "None"),
            ("match(arg){Some(v)=>{if(x<255){}else{return 0;}} None=>{return x+1;}} return 0;", "overflow", "None"),
            ("match(arg){Some(v)=>{} None=>{if(x<255){}else{return 0;}}} return x+1;", "overflow", "Some(1)")]:
        path.write_text("module sites;u8 f(Option<u8> arg,u8 x){" + body + "}")
        for cc in (cli, zero):
            rejected = report(cc, path, "--strict", status=1)
            assert any(g["kind"] == kind and g["enforcement"] == "blocked"
                       for g in rejected["obligations"])
        path.write_text(path.read_text() + "i32 main(){Option<u8> y=" + arg +
                        ";return cast<i32>(f(y,255));}")
        reference = subprocess.run([zero, "run", path], capture_output=True, timeout=10)
        result = subprocess.run([cli, "interpret", path], capture_output=True, timeout=10)
        assert result.returncode == reference.returncode == 101
        assert result.stderr == reference.stderr and result.stderr.startswith(b"T")


    path.write_text("""module sites;
        T inc<T>(T n){return n+1;}
        i32 main(){auto f=fn()->i32{#check(true);return 0;};
                   auto x=inc::<u8>(1);return inc::<i32>(f());}
    """)
    direct, other = compare(path)
    defs = direct["inventory"]["functions"]
    assert [f["function"] for f in defs].count("<lambda>") == 1
    assert [f["firstUse"] for f in defs if f["function"]=="inc"] == [
        f["firstUse"] for f in other["inventory"]["functions"] if f["function"]=="inc"]
    assert direct["inventory"]["templates"] == other["inventory"]["templates"]

    path.write_text("""module sites;
        Result<i32,u8> test(bool gate, Result<i32,u8> r) #ensures(gate) {
            i32 n=r?; return Ok(n);
        }
        i32 impossible(i32 n)#requires(n>0)#requires(n<=0){return n;}
    """)
    direct, _ = compare(path)
    posts = direct["obligations"][:2]
    graph = direct["inventory"]["formulas"]
    tags = [next(checks.chain(graph, root)) for root in graph["roots"][:2]]
    assert [tag["positive"] for tag in tags] == [False, True]
    assert tags[0]["test"] == tags[1]["test"] and graph["terms"][tags[0]["test"]-1]["role"]=="tag"
    assert direct["inventory"]["functions"][1]["entry"] == "infeasible"
    conflict = graph["roots"][-1]
    assert conflict["kind"] == "entry-refuted" and len(list(checks.chain(graph, conflict))) == 1
    assert len({g["siteId"] for g in posts}) == 1
    assert {g["exit"]["kind"] for g in posts} == {"propagation","return"}

    dep = folder/"dep.c100"
    dep.write_text("module dep;pub u8 inc(u8 x)#requires(x>=1)#requires(x<255){return x+1;}")
    path.write_text("module sites;import dep;i32 main(){return cast<i32>(dep.inc(3));}")
    direct, _ = compare(path, "--strict")
    requirements = [g for g in direct["obligations"] if g["kind"]=="requires"]
    first, second = requirements
    assert first["siteId"] == second["siteId"] and first["clause"] != second["clause"]
    formulas = direct["inventory"]["formulas"]
    fact = next(checks.chain(formulas, formulas["roots"][second["id"]-1]))
    assert fact["role"] == "callee-requires" and fact["basis"] == first["clause"]
    assert fact["source"]["module"] == "sites"
    pin = folder/"graph.pin"
    subprocess.run([cli,"lock",path,"-o",pin],check=True)
    assert direct == report(cli,path,"--locked",pin,"--strict")
    dep.write_text(dep.read_text()+"\n")
    stale = subprocess.run([cli,"prove",path,"--locked",pin,"--json"],capture_output=True)
    assert stale.returncode==1
    failure = json.loads(stale.stdout)
    assert not failure["ok"] and failure["diagnostics"][0]["code"]=="E0304" and "inventory" not in failure

    path.write_text("module sites;void f(){" + "#check(true);"*66 + "}")
    full, _ = compare(path)
    assert not full["obligations"][64]["pathTruncated"] and full["obligations"][65]["pathTruncated"]
    path.write_text("module sites;i32 zero(){return 0;}")
    assert report(cli,path)["inventory"]["siteCounts"]["selected"] == 0
    for args in (["--strict","--strict"],["--timeout","1"],["--timeout","0","--strict"],
                 ["--certificate-coverage","--strict"],["--certify","zero","-o",pin,"--strict"]):
        p = subprocess.run([cli,"prove",path,"--json",*args],capture_output=True)
        assert p.returncode==2 and not p.stdout, args
    # An accounting limit cannot silently drop the suffix of the report.
    path.write_text("module sites;void f(){" + "#check(true);"*21001 + "}")
    too_large = subprocess.run([cli,"prove",path,"--json"],capture_output=True,timeout=30)
    assert too_large.returncode and b'"inventory"' not in too_large.stdout
    print("Standalone obligation inventory, strict and zero budgets, typed sites, formulas and locked imports passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--zero", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        exercise(Path(folder),args.cli.resolve(),args.zero.resolve())
