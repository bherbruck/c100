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


def check_graph(data):
    inv = data["inventory"]
    graph = inv["formulas"]
    terms, facts, roots = graph["terms"], graph["facts"], graph["roots"]
    assert graph["version"] == 1
    assert len(terms) + len(facts) <= graph["nodeLimit"]
    assert len(roots) == len(data["obligations"])
    assert graph["omitted"] == sum(not root["complete"] for root in roots)
    assert graph["truncated"] == bool(graph["omitted"])
    for i, term in enumerate(terms, 1):
        owner = term["functionId"]
        assert term["id"] == i
        fn = inv["functions"][owner-1]
        assert fn["id"] == owner
        op = term["op"]
        if op == "number":
            assert str(int(term["value"])) == term["value"]
        elif op == "var":
            assert "role" in term and "source" in term
            if term["role"] == "input":
                assert fn["inputs"][term["input"]]["type"]["name"] == term["type"]["name"]
            if "container" in term:
                parent = term["container"]
                assert 0 < parent < i and terms[parent-1]["functionId"] == owner
                assert term["role"] in ("tag", "payload", "error")
        elif op == "unrepresentable":
            assert "value" not in term
        else:
            assert op in ("add", "sub", "mul", "div", "rem", "le", "lt", "eq", "and", "or", "not")
            assert len(term["args"]) == (1 if op == "not" else 2)
            for n in term["args"]:
                assert 0 < n < i and terms[n-1]["functionId"] == owner
    for i, fact in enumerate(facts, 1):
        owner = fact["functionId"]
        assert fact["id"] == i and isinstance(fact["positive"], bool)
        assert fact["test"] and terms[fact["test"]-1]["functionId"] == owner
        n = fact["previous"]
        if n is not None:
            assert 0 < n < i and facts[n-1]["functionId"] == owner
        if fact["role"] in ("guard", "division-bound", "induction"):
            assert fact["source"] is None and fact["basis"]["module"] in data["dependencies"]
        else:
            assert fact["source"]["module"] in data["dependencies"]
    for root, g in zip(roots, data["obligations"]):
        assert root["obligationId"] == g["id"]
        if not root["complete"]:
            assert root["kind"] == "omitted" and root["predicate"] is root["facts"] is None
            assert root["reason"] in ("snapshot-limit", "node-limit", "label-limit")
            continue
        if root["facts"] is not None:
            assert facts[root["facts"]-1]["functionId"] == g["functionId"]
        if root["kind"] in ("predicate", "entry-refuted"):
            assert root["predicate"] and terms[root["predicate"]-1]["functionId"] == g["functionId"]
        else:
            assert root["predicate"] is None
            if root["kind"] == "termination-summary":
                assert g["kind"] == "termination" and root["facts"] is None
                assert root["obligationRange"] == [g["id"]-g["ordinal"]+1, g["id"]]
            elif root["kind"] == "thin-field-dispatch-v1":
                assert g["kind"] == "indirect call" and not g["mandatory"]
                assert g["analysis"] in ("decided","timeout")
            elif root["kind"] == "entry-infeasible":
                assert g["kind"] == "infeasible precondition"
            else:
                assert root["kind"] == g["analysis"] == "unsupported"


def chain(graph, root):
    n = root["facts"]
    while n is not None:
        fact = graph["facts"][n-1]
        yield fact
        n = fact["previous"]


def midpoint(data):
    graph = data["inventory"]["formulas"]
    assert not graph["truncated"]
    first, divisor, add, post, call, *rest = graph["roots"]
    facts = list(chain(graph, post))
    assert [f["role"] for f in facts] == ["guard", "division-bound", "division-bound",
                                          "guard", "guard", "source"]
    assert [f["test"] for f in facts if f["role"] == "guard"] == [
        add["predicate"], divisor["predicate"], first["predicate"]]
    # Reconstruct the specialized and unspecialized conditions independently.
    terms = graph["terms"]

    def expression(n):
        t = terms[n-1]
        if t["op"] == "number":
            return int(t["value"])
        if t["op"] == "var":
            return ("a","b")[t["input"]]
        return (t["op"], *map(expression, t["args"]))

    result = ("add", "a", ("div", ("sub", "b", "a"), 2))
    assert expression(first["predicate"]) == ("le", "a", "b")
    assert expression(facts[-1]["test"]) == ("le", "a", "b")
    assert expression(add["predicate"]) == ("and", ("le",0,result), ("le",result,2**32-1))
    assert expression(post["predicate"]) == ("and", ("le","a",result), ("le",result,"b"))
    assert expression(facts[1]["test"]) == ("le", result[2], ("sub","b","a"))
    assert all(expression(r["predicate"]) == 1 for r in [call,*rest])
    assert next(chain(graph, rest[-1]))["role"] == "callee-ensures"


def provenance(path):
    path.write_text("""module sites;
        void origin(slice<u8> data, usize i) {
            if(i>=data.len){return;}
            u8 x=data[i]; u8 y=data[i];
            #check(x==y);
        }
        i64 div(i64 x,i64 y){return x/y;}
        void rem(u64 x){#check(x%3<3);}
        void big(u64 x){u64 y=18446744073709551615; #check(y+1==x);}
        async i32 timer(u32 n){await sleep_ticks(n);return 1;}
    """)
    d = report(path)
    graph = d["inventory"]["formulas"]
    terms = graph["terms"]
    goals = d["obligations"]
    roots = graph["roots"]
    assert not graph["truncated"]
    assert {"-9223372036854775808","18446744073709551615"} <= {
        t["value"] for t in terms if t["op"] == "number"}
    assert {"unrepresentable","not","and","rem"} <= {t["op"] for t in terms}
    assert any(t.get("role") == "clock" and t["type"]["bits"] == 64 for t in terms)
    assert any(t.get("type") and t["type"].get("model") == "usize-length" for t in terms)
    assert roots[0]["facts"] == roots[1]["facts"] == roots[2]["facts"]
    assert next(chain(graph, roots[2]))["positive"] is False
    left, right = terms[roots[2]["predicate"]-1]["args"]
    assert left != right and all(terms[i-1]["role"] == "element" for i in (left,right))
    assert goals[2]["status"] == "unknown"
    # Aliased subterms remain shared, including after many assignments.
    # A recursive expansion would require more than 2**1000 leaves.
    path.write_text("module sites; void f(u64 x){" + "x=x+x;"*1000 + "#check(x>0);}")
    d = report(path,"--timeout","0")
    graph = d["inventory"]["formulas"]
    assert not graph["truncated"] and len(graph["terms"]) < 7000
    sums = [t for t in graph["terms"] if t["op"] == "add"]
    assert len(sums) == 1000 and all(t["args"][0] == t["args"][1] for t in sums)
    assert len(list(chain(graph,graph["roots"][-1]))) == 1000
    assert d["obligations"][-1]["path"] == []


def limits(path):
    # Exceed the retained arena budget with many small definitions, then
    # the node budget with deep chains built by successive statements.
    # Repeated type labels can exceed the byte budget before node count
    # or snapshot size runs out. Use one long name and many fresh values.
    name = "M" * 65536
    labels = ("void first(){#check(true);}enum " + name + " {A,B};void f(" + name
              + "* p){#check(" + " && ".join(["*p == *p"]*40) + ");}")
    cases = [
        ("snapshot-limit", "".join(f"void f{i}(bool x){{#check(x);}}" for i in range(520))),
        ("node-limit", "".join(f"void f{i}(bool x){{"+("x="+"!"*32+"x;")*132+"#check(x);}"
                               for i in range(16))),
        ("label-limit", labels),
    ]
    for reason, text in cases:
        path.write_text("module large;"+text+"void last(){#prove(false);}")
        d = report(path,"--timeout","0",status=1)
        graph = d["inventory"]["formulas"]
        assert graph["truncated"] and graph["omitted"] > 0
        assert graph["roots"][0]["complete"] and graph["roots"][-1]["reason"] == reason
        assert d["timeout"] and d["unknown"] == len(d["obligations"])
        assert d["obligations"][-1]["enforcement"] == "blocked"
        assert d["diagnostics"][-1]["code"] == "E0700"
        # The same true refutation must still block with inspection exhausted.
        if reason != "node-limit":
            d = report(path, status=1)
            assert d["inventory"]["formulas"]["roots"][-1]["reason"] == reason
            assert d["obligations"][-1]["status"] == "refuted"
            assert d["obligations"][-1]["enforcement"] == "blocked"
            assert d["diagnostics"][-1]["code"] == "E0701"


def report(path, *args, status=0, floating=False, timeout=30):
    run = subprocess.run([CC, "prove", path, "--json", *args], cwd=ROOT,
                         capture_output=True, timeout=timeout)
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
    omitted = {"domain-libraries"} if floating else {"floating-point", "domain-libraries"}
    assert {k for k, d in domains.items() if d["coverage"] == "omitted"} == omitted
    if floating:
        assert domains["floating-point"]["coverage"] == "partial"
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
    check_graph(data)
    return data


def field_dispatch(path):
    """Proving dispatch imports no facts from an implementation."""
    head="""module table;
        type Op=fn(i32)->i32;
        struct Driver{Op op;};
        i32 run(Driver d){return d.op(1);}
    """
    program=head+"""
        i32 read(i32 n){return n;}
        i32 main(){return run(Driver{op:read});}
    """
    path.write_text(program)
    for options in (("--strict",),("--timeout","0")):
        data=report(path,*options)
        assert len(data["obligations"])==1
        g=data["obligations"][0]
        root=data["inventory"]["formulas"]["roots"][0]
        assert g["kind"]=="indirect call" and g["expression"]=="d.op(1)",g
        assert root["kind"]=="thin-field-dispatch-v1" and root["predicate"] is None
        assert g["analysis"]==("timeout" if options[0]=="--timeout" else "decided")
    for src in (program.replace("return n;", "#check(false); return n;"),
                program.replace("return n;", "return n/0;"),
                program.replace("return d.op(1);", "return d.op(1)+1;"),
                program.replace("return d.op(1);", "return d.op(1/0);"),
                program.replace("return d.op(1);", "#check(d.op(1)==d.op(1));return 0;")):
        path.write_text(src)
        data=report(path,"--strict",status=1)
        assert any(g["kind"]!="indirect call" and g["enforcement"]=="blocked"
                   for g in data["obligations"]),data["obligations"]
    # Other paths keep an unresolved obligation, even when the target
    # happens to be a pure, safe function.
    for src in (head.replace("d.op(1)", "d.op(true)").replace("fn(i32)", "fn(bool)"),
                head.replace("return d.op(1);","auto f=d.op;return f(1);"),
                head.replace("fn(i32)->i32;", "fn(i32 x)->i32 #requires(x>0);"),
                head.replace("fn(i32)->i32;", "fn(i32)->bool;").replace("i32 run", "bool run")):
        path.write_text(src)
        data=report(path,"--strict",status=1)
        assert any(g["kind"]=="indirect call" and g["enforcement"]=="blocked"
                   for g in data["obligations"]),data["obligations"]


def exercise(folder):
    field_dispatch(folder / "table.c100")
    good = ROOT / "examples/midpoint.c100"
    safe = report(good, "--strict")
    assert safe == report(good, "--strict")
    midpoint(safe)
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
    graph = paths["inventory"]["formulas"]
    tags = [next(chain(graph,root)) for root in graph["roots"][:2]]
    assert tags[0]["test"] == tags[1]["test"]
    assert [t["positive"] for t in tags] == [False,True]
    assert graph["terms"][tags[0]["test"]-1]["role"] == "tag"
    conflict = graph["roots"][-1]
    assert conflict["kind"] == "entry-refuted"
    assert len(list(chain(graph, conflict))) == 1  # Contradicted clause excluded.

    (folder / "dep.c100").write_text("""module dep;
        pub u8 inc(u8 a) #requires(a>=1) #requires(a<255){return a+1;}
    """)
    path.write_text("module sites;import dep;i32 main(){return cast<i32>(dep.inc(3));}")
    imported = report(path, "--strict")
    req = [g for g in imported["obligations"] if g["kind"] == "requires"]
    assert len(req) == 2 and req[0]["siteId"] == req[1]["siteId"]
    assert all(g["clause"]["module"] == "dep" for g in req)
    assert req[0]["clause"] != req[1]["clause"]
    graph = imported["inventory"]["formulas"]
    premise = next(chain(graph, graph["roots"][req[1]["id"]-1]))
    assert premise["role"] == "callee-requires" and premise["basis"] == req[0]["clause"]
    assert premise["source"]["module"] == "sites"

    path.write_text("module sites;void f(){" + "#check(true);" * 66 + "}")
    full = report(path)
    graph = full["inventory"]["formulas"]
    assert len(list(chain(graph, graph["roots"][-1]))) == 65
    paths = full["obligations"]
    assert not paths[64]["pathTruncated"] and paths[65]["pathTruncated"]
    path.write_text("module sites;i32 zero(){return 0;}")
    assert report(path)["inventory"]["siteCounts"]["selected"] == 0
    provenance(path)
    limits(path)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))
    print("Symbolic inventory, source sites, domain gaps and missing replay evidence passed")
