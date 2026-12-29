"""Differential checks for the direct proof inventory. No replay oracle in the compiler."""
import argparse
from collections import Counter
import json
import re
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import test_inventory as checks
from test_intervals import ENDPOINTS, GUARD, SAFE, SIGNED_WRITES

ROOT = Path(__file__).resolve().parents[1]


def sites(d):
    return Counter((s["kind"], s["domain"], s["source"]["module"], s["source"]["start"],
                    s["source"]["end"], s["generated"]) for s in d["inventory"]["sites"])


def occurrences(d):
    # One call may have several requires clauses. Likewise a single
    # postcondition can be checked at several independent return sites.
    # Never let a proof at one exit compensate for a different one.
    return Counter((g["kind"], g["origin"], g["start"], g["end"], g["function"],
                    g["module"], g["mandatory"], json.dumps(g.get("clause"), sort_keys=True),
                    json.dumps(g.get("exit"), sort_keys=True)) for g in d["obligations"])


def linked_products(path, cli, zero, traps):
    """Mandatory numerical replay proves only the exact linked call."""
    caller = ROOT / "examples/numerical/product_add.c100"
    blend = caller.read_text()
    product = caller.with_name("accuracy.c100").read_text()
    dep = path.with_name("accuracy.c100")

    def strict(src, status=0):
        checks.CC = cli
        direct = checks.report(src, "--strict", status=status, floating=True)
        # Stage zero retains IEEE roots outside the standalone graph
        # vocabulary. Compare the obligations and sites independently.
        result = subprocess.run([zero, "prove", src, "--strict", "--json"],
                                timeout=30, capture_output=True)
        assert result.returncode == status
        other = json.loads(result.stdout)
        assert sites(direct) == sites(other) and occurrences(direct) == occurrences(other)
        def results(data):
            return Counter((g["function"], g["kind"], g["status"], g["enforcement"]) for g in data["obligations"])
        assert results(direct) == results(other)
        assert direct["proved"] == 6
        for data in (direct, other):
            goals = [g for g in data["obligations"] if g["kind"] == "requires" and g["function"] == "blend"]
            assert len(goals) == 2
            assert all(g["status"] == "proved" and g["clause"]["module"] == "accuracy" for g in goals)
            for g in goals:
                root = data["inventory"]["formulas"]["roots"][g["id"]-1]
                if data is direct:
                    assert not root["complete"] and root["verifier"] == "mandatory"
                else:
                    assert root["kind"] == "ieee-product-add-v1"
        return direct

    strict(caller)
    timed = checks.report(caller, "--timeout", "0", status=1, floating=True)
    assert timed["inventory"]["symbolic"]["timeout"] == 6 and not timed["proved"]

    # Different width, renamed function and the inclusive upper endpoint.
    dep.write_text(product.replace("f64", "f32").replace("product(", "area(").replace("1000000000", "32"))
    path.write_text(blend.replace("f64", "f32").replace("product(", "area(")
                    .replace("800.0", "1000.0").replace("8589934592", "16"))
    strict(path)

    # A second caller of the very same helper lacks finite and box
    # hypotheses. The call remains blocked and its runtime guard fires.
    dep.write_text(product)
    source = blend + """f64 other(f64 x,f64 y,f64 z){return accuracy.product(x,y)+z;}
        i32 main(){auto v=other(1001,1,1);return 0;}"""
    traps(source, b"T0004")
    rejected = strict(path, 1)
    unproved = [g for g in rejected["obligations"] if g["function"] == "other"]
    assert len(unproved) == 2 and all(g["enforcement"] == "blocked" for g in unproved)

    # Reusing a path cannot salvage malformed or refuted hypotheses.
    for source, helper, code in (
        (blend.replace("800.0", "1000.0000000000001"), product, b"E0700"),
        (blend.replace("product(x, y)", "product(y, x)"), product, b"E0700"),
        (blend, product.replace("1000.0", "700.0"), b"E0700"),
        (blend, product.replace("1000000000", "99999999999999999"), b"E0701"),
    ):
        path.write_text(source)
        dep.write_text(helper)
        for cc in (cli, zero):
            run = subprocess.run([cc, "prove", path, "--strict", "--json"], capture_output=True, timeout=30)
            assert run.returncode == 1 and code in run.stdout + run.stderr
            assert b'"inventory"' not in run.stdout
    dep.unlink()


def enum_and_cast_cases(path, compare, denied):
    for example, kind, count in [("seed_enums", "ensures", 3),
                                  ("callables", "cast", 1), ("cancel", "cast", 1)]:
        here = ROOT/"examples"/(example + ".c100")
        for data in compare(here):
            assert [g["status"] for g in data["obligations"] if g["kind"] == kind] == ["proved"]*count

    # The enum declaration, not the imported alias or its member name,
    # determines identity. Test both equality and inequality orientations.
    path.with_name("color.c100").write_text("module color;pub enum Hue{Red,White,Blue};")
    path.write_text("module palette;import color;type Signal=color.Hue;"
                    "Signal f(Signal x)#ensures(result!=x){"
                    "if(Signal.Red!=x){return Signal.Red;}return Signal.White;}"
                    "Signal g(Signal x)#ensures(x==result){"
                    "if(x==Signal.Blue){return Signal.Blue;}return x;}")
    direct, reference = compare(path, "--strict")
    assert direct["proved"] == reference["proved"] == 4
    def inputs(data):
        return [v["type"] for v in data["inventory"]["formulas"]["terms"] if v.get("role") == "input"]
    assert inputs(direct) == inputs(reference) and inputs(direct)[0]["declaration"]["module"] == "color"
    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not data["proved"]

    # Exhaust both exit paths, condition directions, operand orders and
    # equality polarities against all inhabitants of a three-member type.
    import itertools
    grid = "module grid;enum Hue{A,B,C};\n"
    exits = {}
    for op, swap, eq, member in itertools.product(("==","!="), (True,False), ("==","!="), "ABC"):
        name = f"f{len(exits)}"
        cond = f"Hue.A{op}x" if swap else f"x{op}Hue.A"
        grid += (f"Hue {name}(Hue x)#ensures(result{eq}x){{if({cond}){{return Hue.{member};}}"
                 f"return Hue.{member};}}\n")
        for branch in (True,False):
            reachable = [x for x in "ABC" if ((x=="A") == (op=="==")) == branch]
            exits[name,branch] = all((x==member) == (eq=="==") for x in reachable)
    path.write_text(grid)
    for data in compare(path, "--strict", status=1):
        actual = {(g["function"], g["path"][-1][2]): g["status"] == "proved" for g in data["obligations"]}
        assert actual == exits

    # Excluding Red permits Green. No other input can constrain x.
    # Check the exact failing return, since both exits share a clause.
    head = "module stop;enum Light{Red,Green,Amber};type Signal=Light;"
    for condition, value in [("Signal.Red!=x", "Green"), ("Signal.Red==y", "Green"),
                              ("Signal.Red==x", "Red")]:
        source = (head + "Light next(Light x,Signal y)#ensures(result!=x){if(" + condition +
                  "){return Light." + value + ";}return Light.Amber;}"
                  "i32 main(){auto z=next(Light." + value + ",Signal.Red);return 0;}")
        denied(source, "ensures", b"T0005")
        for data in compare(path, "--strict", status=1):
            first = next(g for g in data["obligations"] if g["exit"]["site"]["start"] == source.index("return"))
            assert first["enforcement"] == "blocked"
    for write in ("x=Signal.Green;", "auto p=&mut x;*p=Signal.Green;"):
        denied(head + "void f(Light x){if(x==Light.Red){" + write + "#check(x!=Light.Green);}}"
               "i32 main(){f(Signal.Red);return 0;}", "check", b"T0003")

    # Unknown match payloads cover their full source interval. Check all
    # 64 pairs of integer widths and signs against mathematical endpoints.
    ranges = {}
    for bits in (8, 16, 32, 64):
        ranges[f"u{bits}"] = (0, (1 << bits)-1)
        ranges[f"i{bits}"] = (-(1 << (bits-1)), (1 << (bits-1))-1)
    cases = "module pairs;\n"
    expected = {}
    for src, (lo, hi) in ranges.items():
        for dst, (low, high) in ranges.items():
            name = f"f{len(expected)}"
            expected[name] = low <= lo and hi <= high
            cases += (f"{dst} {name}(Option<{src}> x){{match(x){{Some(v)=>{{return cast<{dst}>(v);}}"
                      "None=>{return 0;}}}\n")
    path.write_text(cases)
    for data in compare(path, "--strict", status=1):
        goals = data["obligations"]
        assert len(goals) == len(expected)
        assert all(g["kind"] == "cast" for g in goals)
        assert {g["function"]: g["status"] == "proved" for g in goals} == expected

    denied("module conv;i32 main(){u16 x=256;auto f=fn[x]()->u8{return cast<u8>(x);};"
           "auto z=f();return 0;}", "cast", b"T0009")
    denied("module conv;u8 f(Option<i16> n){match(n){Some(x)=>{return cast<u8>(x);}None=>{return 0;}}}"
           "i32 main(){auto z=f(Some(-1));return 0;}", "cast", b"T0009")
    # A safe outer conversion cannot consume an overflow in its operand.
    denied("module conv;u32 f(Option<u8> n){match(n){Some(x)=>{return cast<u32>(x+1);}None=>{return 0;}}}"
           "i32 main(){auto z=f(Some(255));return 0;}", "overflow", b"T0001")


def tagged_records(path, cli, zero, compare):
    from test_semantic_cache import TAGGED

    # The cache fixture exercises Ok(record), Err, propagation, loans
    # and a separate ordinary trapping read in one checked module.
    path.write_text(TAGGED)
    report, _ = compare(path)
    head_goals = [g for g in report["obligations"] if g["function"] == "head"]
    assert [g["kind"] for g in head_goals] == ["index bounds", "termination"]
    assert all(g["mandatory"] and g["status"] == "proved" for g in head_goals)
    assert head_goals[0]["expression"] == "input[0]"
    root = report["inventory"]["formulas"]["roots"][head_goals[0]["id"] - 1]
    assert root["kind"] == "predicate" and root["complete"]
    terms = report["inventory"]["formulas"]["terms"]
    predicate = terms[root["predicate"]-1]
    assert predicate["op"] == "lt"
    bound = terms[predicate["args"][1]-1]
    assert bound["role"] == "input" and bound["type"]["model"] == "usize-length"

    head = TAGGED.split("#pure Result<i32,")[0]
    two = (head.replace("i32 field;", "i32 field; Option<i32> second;")
           .replace("input[0]", "input[0],second:Some(input[1])"))
    path.write_text(two.replace(">0", ">1"))
    direct, other = compare(path, "--strict")
    assert direct["proved"] == other["proved"] == 3
    assert [g["expression"] for g in direct["obligations"][:2]] == ["input[0]", "input[1]"]
    path.write_text(two.replace("#terminates ", ""))
    ordinary, other = compare(path)
    for result in (ordinary, other):
        assert all(not g["mandatory"] for g in result["obligations"])
        assert [g["status"] for g in result["obligations"]] == ["proved", "unknown"]

    # A length bound proves no element value, no larger index, and
    # nothing about a second slice or a shorter projection.
    conflict = head + ("i32 main(){auto a=[42];auto m=view_mut(a,0,1);"
                       "auto x=head(view(a,0,1));m[0]=0;return 0;}")
    for bad in (two, head.replace(">0", ">=0"), head.replace("input[0]", "input[1]"),
                head.replace("input) {", "input,slice<i32> other) {").replace("input[0]", "other[0]"),
                head.replace("input[0]", "view(input,0,0)[0]"), head.replace("input[0]", "input[0]+1"),
                head.replace("input[0]", "input[0]/-1"), head.replace("input[0]", "cast<i32>(cast<i8>(input[0]))"),
                conflict):
        path.write_text(bad)
        errors = []
        for cc in (cli, zero):
            result = subprocess.run([cc, "check", path, "--json"], timeout=15, capture_output=True)
            assert result.returncode == 1, (cc, bad)
            first = json.loads(result.stdout)["diagnostics"][0]
            errors.append((first["code"], first["start"], first["end"]))
        assert errors[0] == errors[1] and errors[0][0] == ("E0500" if bad == conflict else "E0700"), errors


def async_proofs(path, cli, zero):
    """A checked normal continuation depends on actual guard execution."""
    from test_async_metadata import PROGRAM, PROOF_CASES, PROOF_REFUSALS

    def invoke(*argv):
        return subprocess.run(argv, cwd=ROOT, timeout=30, capture_output=True)

    for source, answer in PROOF_CASES:
        path.write_text(source)
        oracle = invoke(zero, "run", path, "--async", "answer")
        trap = isinstance(answer, str)
        assert oracle.returncode == (101 if trap else answer)
        actual = invoke(cli, "eval", path, "answer")
        assert actual.stderr == oracle.stderr
        if trap:
            assert actual.returncode == 101 and actual.stderr.startswith(answer.encode())
        else:
            assert actual.returncode == 0 and actual.stdout == f"{answer}\n".encode()
        for level in ("0", "2"):
            native = invoke(cli, "run", path, "--async", "answer", "--opt", level)
            assert (native.returncode,native.stdout,native.stderr) == (
                oracle.returncode,oracle.stdout,oracle.stderr)

    for source, code in [*PROOF_REFUSALS,
                         (PROGRAM.replace("inc(x)", "inc(40)"), "E0700"),
                         (PROGRAM.replace("x=0;", "if(true){x=0;}"), "E0700"),
                         (PROGRAM.replace("x=0;", "while(false){x=0;}"), "E0700")]:
        path.write_text(source)
        refusal = invoke(cli, "check", path)
        assert refusal.returncode == 1 and code.encode() in refusal.stderr, (source,refusal)
        failure = invoke(cli, "prove", path, "--json")
        assert failure.returncode == 1 and b'"inventory"' not in failure.stdout

    path.write_text(PROGRAM.replace("y==42", "y==1"))
    out = path.parent/"kept"
    out.write_bytes(b"previous executable")
    refused = invoke(cli, "build", path, "--async", "answer", "-o", out)
    assert refused.returncode == 1 and out.read_bytes() == b"previous executable"



def wide_bounds(path, report, cli):
    """Find the exact last safe product and sum over an unconstrained u64."""
    maximum = (1 << 64) - 1
    source = "module bounds;\n"
    tests = []
    for exponent in (1, 8, 31, 32, 33, 52, 53, 63):
        divisor = 1 << exponent
        for op, high in (("%", divisor - 1), ("/", maximum // divisor)):
            # Both maxima have witnesses. For remainder take divisor-1.
            # For quotient take UINT64_MAX. Check both sides of each
            # representable threshold without wrapping the Python oracle.
            scale, tail = divmod(maximum, high)
            for factor, extra in ((scale, tail), (scale, tail+1), (scale+1, 0)):
                if factor > maximum:
                    continue
                index = len(tests)
                source += (f"u64 f{index}(u64 x){{return (x{op}{divisor})*{factor}+{extra};}}\n")
                tests.append((high*factor <= maximum, high*factor + extra <= maximum))
    path.write_text(source)
    result = report(cli, path)
    for i, (product, total) in enumerate(tests):
        goals = [g for g in result["obligations"] if g["function"] == f"f{i}"]
        assert [g["kind"] for g in goals] == ["nonzero divisor", "overflow", "overflow"]
        assert goals[0]["status"] == "proved"
        assert (goals[1]["status"] == "proved") == product, goals
        # Only a successful multiplication reaches addition.
        if product:
            assert (goals[2]["status"] == "proved") == total, goals


def unsigned_bounds(path, report, cli, zero):
    """Serialize std.ws lengths with exact wide endpoints, including field reads."""
    path.write_text("""module network;
        import std.ws;
        u32 upper(u64 x){return cast<u32>(x/4294967296);}
        u32 lower(u64 x){return cast<u32>(x%4294967296);}
        u8 first(u64 x){return cast<u8>(x/72057594037927936);}
        u8 second(u64 x){return cast<u8>(x/281474976710656%256);}
        u8 lowerByte(u64 x){return cast<u8>(x%256);}
        u16 lowWord(u64 x){return cast<u16>(x%65536);}
        u8 last(ws.Header h){return cast<u8>(h.payload_length%256);}
        u32 sizeHi(ws.Header h){return cast<u32>(h.payload_length/4294967296);}
        u8 tag(u64 x){return cast<u8>(x%128)+128;}
        u8 clipped(u64 x){return cast<u8>((x%128)+128);}
        u16 pair(u64 x){return cast<u16>((x/256%256)*256+(x%256));}
        u32 lengths(u32 a,u32 b) #requires(a<=65535 && b<=65535){return a+b;}
    """)
    direct, hosted = [report(cc, path, "--strict") for cc in (cli, zero)]
    assert sites(direct) == sites(hosted) and occurrences(direct) == occurrences(hosted)
    assert direct["proved"] == hosted["proved"] == len(direct["obligations"])
    timed = report(cli, path, "--timeout", "0", status=1)
    assert timed["timeout"] and timed["proved"] == 0
    # 255 * 256 + 255 = 65535. Either operand growing by one can trap.
    path.write_text("""module pairs;
        u16 full(u16 a,u16 b) #requires(a<=255 && b<=255){return a*256+b;}
        u16 equal(u16 a,u16 b) #requires(255==a && b==255){return a*256+b;}
        u16 neg(u16 a,u16 b){if(a>255 || b>255){return 0;}return a*256+b;}
    """)
    assert report(cli, path, "--strict")["proved"] == 6

    def traps(source, calls):
        path.write_text(source)
        direct, hosted = [report(cc, path, "--strict", status=1) for cc in (cli, zero)]
        assert sites(direct) == sites(hosted) and occurrences(direct) == occurrences(hosted)
        for args in calls:
            results = [subprocess.run([cc, "eval", path, *args.split()], capture_output=True,
                                      timeout=10) for cc in (cli, zero)]
            assert results[0].stderr == results[1].stderr
            assert all(r.returncode == 101 for r in results), results
            match = re.fullmatch(rb"(T000[19]) at \[(\d+),(\d+)\)", results[0].stderr.strip())
            assert match, results
            kind = "cast" if match[1] == b"T0009" else "overflow"
            for data in (direct, hosted):
                assert any(g["function"] == args.split()[0] and g["kind"] == kind
                           and g["enforcement"] == "blocked" and g["start"] == int(match[2])
                           and g["end"] == int(match[3]) for g in data["obligations"]), args

    traps("""module risky;
        u32 upper(u64 x){return cast<u32>(x/4294967295);}
        u32 lower(u64 x){return cast<u32>(x%4294967297);}
        u8 first(u64 x){return cast<u8>(x/72057594037927935);}
        u8 second(u64 x){return cast<u8>(x/281474976710656%257);}
        i8 signed(u64 x){return cast<i8>(x%256);}
        u8 wrong(u64 x){return cast<u8>((x%128)+129);}
        u16 pair(u64 x){return cast<u16>((x/256%256)*256+(x%257));}
        u32 links(u32 a,u32 b) #requires(a<=4294967290 && b<=6){return a+b;}
        u16 join(u16 a,u16 b) #requires(a<=255 && b<=256){return a*256+b;}
        u16 cross(u16 a,u16 b) #requires(a<=255 || b<=255){return a*256+b;}
        u16 neq(u16 a) #requires(a!=255){return a*256;}
        u16 other(u16 a,u16 b) #requires(b==255){return a*256;}
        u16 stale(u16 a,u16 b){u16 x=a;if(x>255){return 0;}x=b;return x*256;}
        u8 chain(u64 x){return cast<u8>((x*2)%256);}
    """, ["upper 18446744073709551615", "lower 4294967296", "first 18446744073709551615",
          "second 72057594037927936", "signed 128", "wrong 127", "pair 16842751",
          "links 4294967290 6", "join 255 256", "cross 256 1", "neq 256", "other 256 255",
          "stale 255 256", "chain 9223372036854775808"])

    # Both branches of the retained postcondition must constrain this
    # call result. The condition in this example depends on a pixel read.
    example = ROOT/"examples/seed_library.c100"
    direct, hosted = [report(cc, example) for cc in (cli, zero)]
    assert sites(direct) == sites(hosted) and occurrences(direct) == occurrences(hosted)
    goal, = [g for g in direct["obligations"] if g["kind"] == "cast" and "select_u32" in g["expression"]]
    assert goal["status"] == "proved"
    graph = direct["inventory"]["formulas"]
    facts = checks.chain(graph, graph["roots"][goal["id"]-1])
    post, = [f for f in facts if f["role"] == "callee-ensures" and f["basis"]["module"] == "std.core"]
    terms = graph["terms"]
    test = terms[post["test"]-1]
    assert test["op"] == "or" and post["positive"]
    arms = [terms[n-1] for n in test["args"]]
    assert all(a["op"] == "and" for a in arms)
    equal = [terms[a["args"][1]-1] for a in arms]
    assert all(e["op"] == "eq" for e in equal)
    assert equal[0]["args"][0] == equal[1]["args"][0]
    assert terms[equal[0]["args"][0]-1]["role"] == "call-result"
    assert {terms[e["args"][1]-1]["value"] for e in equal} == {"0", "255"}

    traps("""module choose;
        import std.core;
        u8 safe(bool c){return cast<u8>(core.select_u32(c,255,0));}
        u8 big(bool c){return cast<u8>(core.select_u32(c,256,0));}
        u8 pair(bool c){u32 a=core.select_u32(c,255,0);u32 b=core.select_u32(c,255,256);return cast<u8>(b);}
        i8 bad(bool c){return cast<i8>(core.select_u32(c,255,0));}
    """, ["big true", "pair false", "bad true"])

    # A similar implementation without the contract supplies no such
    # bounds. An invalid implementation fails before publishing a report.
    selector = """module select;
        #pure #terminates u32 pick(bool c,u32 x,u32 y)
            #ensures((c && result==x) || (!c && result==y))
            {if(c){return x;}return y;}
        u8 small(bool c){return cast<u8>(pick(c,255,0));}
    """
    path.write_text(selector)
    assert report(cli, path, "--strict")["proved"] == 4
    path.write_text(selector.replace("#ensures((c && result==x) || (!c && result==y))", ""))
    rejected = report(cli, path, "--strict", status=1)
    assert any(g["kind"] == "cast" and g["status"] == "unknown" for g in rejected["obligations"])
    path.write_text(selector.replace("return x;", "return y;"))
    failure = subprocess.run([cli, "prove", path, "--json"], capture_output=True, timeout=10)
    assert failure.returncode == 1 and b"E0700" in failure.stdout + failure.stderr
    assert b'"inventory"' not in failure.stdout


def signed_ranges(path, report, cli, zero):
    """Signed interval propagation and independently reachable endpoint failures."""
    import itertools
    import operator

    path.write_text("""module ranges;
        i32 prod(i16 x){return cast<i32>(x)* -65535;}
        i64 prod64(i32 x,i32 y){return cast<i64>(x)*cast<i64>(y);}
        i16 small(i8 x,i8 y){return cast<i16>(x)*cast<i16>(y);}
        i32 exact(i32 x){return x*1;}
        i64 exact64(i64 x){return x*1;}
        i64 prodshort(i32 x){return cast<i64>(x)*4294967296;}
        i8 cap64(i64 x) #requires(x>= -128 && x<=127){return cast<i8>(x);}
        i8 cap(i32 x) #requires(x>= -128 && x<=127){return cast<i8>(x);}
        i8 cap2(i32 x){if(x<= -129 || x>=128){return 0;}return cast<i8>(x);}
        i32 positive(i32 x) #requires(x<2147483646){return x+2;}
        i32 negative(i32 x) #requires(x> -2147483647){return x-2;}
        i32 negate(i32 x) #requires(x> -2147483648){return -x;}
    """)
    direct, hosted = [report(cc, path, "--strict") for cc in (cli, zero)]
    assert sites(direct) == sites(hosted) and occurrences(direct) == occurrences(hosted)
    assert direct["proved"] == hosted["proved"] == 18
    timed = report(cli, path, "--timeout", "0")
    assert timed["inventory"]["symbolic"]["timeout"] == 18

    path.write_text("""module risky;
        i64 square(i64 x) #requires(-3037000500<=x && x<=3037000499){return x*x;}
        i64 times(i64 x){return x * -1;}
        i64 wide(i32 x){return cast<i64>(x) * 4294967297;}
        i64 limit(i64 x){return x - -9223372036854775808;}
        i64 add(i64 x){return x + -9223372036854775808;}
        i64 shift(i64 x){return x+1;}
        i64 difference(i64 x){return x-1;}
        i64 smaller(i64 x) #requires(-1<=x && x<=1){return x * -9223372036854775808;}
        i32 asymmetric(i16 x){return cast<i32>(x)* -65536;}
        i8 disjoint(i32 x,i32 y) #requires(y==0 || (-128<=x && x<=127)){return cast<i8>(x);}
        i8 unchecked(i32 x,i32 y){if(x< -128 || x>127){return 0;}return cast<i8>(y);}
        i8 bypass(i32 x,i32 y){if(x< -128 && y>0){return 0;}if(x>127){return 0;}return cast<i8>(x);}
        i8 stale(i32 x,i32 y){i32 z=x;if(z< -128 || z>127){return 0;}z=y;return cast<i8>(z);}
        i64 grow(i32 x){return (cast<i64>(x)*4294967296)-1;}
    """)
    direct, hosted = [report(cc, path, "--strict", status=1) for cc in (cli, zero)]
    assert sites(direct) == sites(hosted) and occurrences(direct) == occurrences(hosted)
    calls = ["square -3037000500", "times -9223372036854775808", "wide -2147483648",
             "limit 0", "add -1", "shift 9223372036854775807", "difference -9223372036854775808",
             "smaller -1", "asymmetric -32768", "disjoint 128 0", "unchecked 0 -129",
             "bypass -129 0", "stale 0 128", "grow -2147483648"]

    def failures(data):
        blocked = {g["function"]: (g["kind"], g["start"], g["end"])
                   for g in data["obligations"] if g["enforcement"] == "blocked"}
        assert len(blocked) == data["unknown"] == len(calls)
        return blocked

    blocked = failures(direct)
    assert blocked == failures(hosted)
    for call in calls:
        name, *args = call.split()
        results = [subprocess.run([cc, "eval", path, name, *args], capture_output=True,
                                  timeout=10) for cc in (cli, zero)]
        kind, start, end = blocked[name]
        code = "T0009" if kind == "cast" else "T0001"
        message = f"{code} at [{start},{end})".encode()
        assert all(r.returncode == 101 and r.stderr.strip() == message for r in results), results

    # Exhaustively classify every pair of values reaching each guarded
    # operation. Vary the orientation, strictness and polarity of guards.
    intervals = ((-128, -1), (-127, 0), (-16, 7), (-8, 8), (0, 1), (0, 127))
    ops = {"+": operator.add, "-": operator.sub, "*": operator.mul}

    def bound(name, pair, reverse):
        lo, hi = pair
        if reverse and lo > -128 and hi < 127:
            return f"{name}>{lo-1} && {hi+1}>{name}"
        return f"{lo}<={name} && {name}<={hi}"

    source = "module grid;\n"
    expected = {}
    for i, (left, right, op) in enumerate(itertools.product(intervals, intervals, ops)):
        x = bound("x", left, i % 2)
        y = bound("y", right, i % 3)
        source += f"i8 f{i}(i8 x,i8 y){{"
        if i % 2:
            source += f"if(!({x}) || !({y})){{return 0;}}"
        else:
            source += f"if(!({x} && {y})){{return 0;}}"
        source += f"return x{op}y;}}\n"
        safe = all(-128 <= ops[op](a, b) <= 127
                   for a in range(left[0], left[1]+1) for b in range(right[0], right[1]+1))
        expected[f"f{i}"] = "proved" if safe else "unknown"
    path.write_text(source)
    data = report(cli, path)
    actual = {g["function"]: g["status"] for g in data["obligations"]}
    assert len(data["obligations"]) == len(expected) and actual == expected, {
        f: (v, actual.get(f)) for f, v in expected.items() if actual.get(f) != v}


def disjunctive_results(path, compare, cli, zero):
    """Only a proved alternative on this return can close the disjunction."""
    scalars = (ROOT / "tests/replay/scalars.c100").read_text()
    path.write_text(scalars.split("i32 sum", 1)[0])
    for flags, status in (((), 0), (("--strict",), 0), (("--strict", "--timeout", "0"), 1)):
        direct, cold = compare(path, *flags, status=status)
        assert len(direct["obligations"]) == 4
        for data in (direct, cold):
            assert data["proved"] == (0 if status else 4)
            assert len(occurrences(data)) == 4
            assert all(g["enforcement"] == ("blocked" if status else "static") for g in data["obligations"])
        assert proofs(direct) == proofs(cold)
        if not flags:
            graph = direct["inventory"]["formulas"]
            assert all(root["complete"] for root in graph["roots"])
            assert sum(term["op"] == "or" for term in graph["terms"]) == 4

    path.write_text("""module wrong;
i64 swapped(i64 x,i64 y)
    #ensures(result<=x&&result<=y&&(result==x||result==y)){
    if(x<y){return y;}return y;
}
void other(i64 x,i64 y,i64 z){#check(z==x || z==y);}
void guarded(i8 x){#check(x+1==0 || x==x);}
void uncertain(i64 x,i64 y) #requires(x<0 || y<0) {#check(x<0 || y>0);}
""")
    for flags, enforcement in (((), "guarded"), (("--strict",), "blocked")):
        direct, cold = compare(path, *flags, status=int(bool(flags)))
        assert proofs(direct) == proofs(cold)
        for data in (direct, cold):
            assert [(g["function"], g["kind"]) for g in data["obligations"]
                    if g["enforcement"] == enforcement] == [
                        ("swapped", "ensures"), ("other", "check"),
                        ("guarded", "overflow"), ("uncertain", "check")]
    # The true alternative does not discharge or bypass a trapping prefix.
    for function, values in (("guarded", ("127",)), ("swapped", ("0", "1"))):
        pair = [subprocess.run([cc, "eval", path, function, *values], capture_output=True, timeout=15)
                for cc in (cli, zero)]
        assert all(p.returncode == 101 for p in pair), pair
        assert pair[0].stderr == pair[1].stderr


def short_circuit_results(path, compare, cli, zero):
    """Visit the prefix even when only one result can reach the branch."""
    path.write_text("""module branch;
i8 never(bool x,i8 y){if (x && false){return y+1;}return 0;}
i8 always(bool x,i8 y){if (x || true){return 0;}return y+1;}
i8 notTaken(i8 y){if(y+1==0 && false){return y+2;}return 0;}
i8 taken(i8 y){if(y+1==0 || true){return y+2;}return 0;}
i8 once(i8 y){if(y+1==0 || false){return y+2;}return 0;}
i8 dead(i8 y){if(false && y+1==0){return y+2;}return 0;}
i32 main(){return 0;}
""")
    direct, cold = compare(path)
    expected = [("notTaken","y+1"), ("taken","y+1"), ("taken","y+2"),
                ("once","y+1"), ("once","y+2")]
    for data in (direct, cold):
        assert data["inventory"]["siteCounts"] == {"selected":10, "generated":5, "notGenerated":5}
        assert [(g["function"], g["expression"]) for g in data["obligations"]] == expected
        assert all(g["enforcement"] == "guarded" for g in data["obligations"])
    for function, arg, status in (("notTaken",127,101), ("notTaken",126,0),
                                  ("taken",126,101), ("dead",127,0)):
        pair = [subprocess.run([cc, "eval", path, function, str(arg)], capture_output=True, timeout=15)
                for cc in (zero, cli)]
        assert all(p.returncode == status for p in pair), pair
        assert pair[0].stdout == pair[1].stdout and pair[0].stderr == pair[1].stderr, pair
        if status:
            assert pair[0].stderr.startswith(b"T0001 at ")


def signed_induction(path, compare, report, cli, denied):
    # Bound arbitrary iteration headers. The initializer cannot replace
    # the current value and an overflowing increment still traps.
    source = ["module stride;"]
    for ty in ("i8", "i16", "i32", "i64"):
        for start, guard, step in ((-3, "<8", "+"), (8, ">= -3", "-")):
            source.append(f"void f{len(source)}(bool flag){{{ty} i= {start};while(i{guard}){{"
                          f"auto n=12*i;if(flag){{i=i{step}1;}}else{{i=i{step}2;}}}}}}")
    path.write_text("\n".join(source))
    data = report(cli, path, "--strict")
    assert data["proved"] == 24
    facts = [f for f in data["inventory"]["formulas"]["facts"] if f["role"] == "induction"]
    assert len(facts) == 8
    for fact in facts:
        spot = fact["basis"]
        assert path.read_bytes()[spot["start"]:spot["end"]] == b"while"
        assert fact["source"] is None and fact["positive"]
    timed = report(cli, path, "--timeout", "0", status=0)
    assert timed["proved"] == 0 and timed["timeout"]

    # A placeholder that always returns zero can make the entered loop
    # infeasible. Retain the ordinary proof of the increment from i < 0.
    # An inconsistent interval alone must never justify the multiplication.
    path.write_text("module stride;i32 limit(){return 0;}"
                    "void f(){i32 i=0;while(i<limit()){auto p=4*i;i=i+1;}}")
    data = report(cli, path)
    assert [(g["expression"], g["status"]) for g in data["obligations"]] == [
        ("4*i", "unknown"), ("i+1", "proved")]

    source = ("module stride;void reset(mut i8* p){*p= -100;}"
              "void f(bool flag){i8 i=0;while(i<8){auto n=12*i;BODY}}"
              "i32 main(){f(true);return 0;}")
    for body in ("if(flag){i= -100;}i=i+1;", "reset(&mut i);i=i+1;",
                 "if(flag){i=i-100;}else{i=i+1;}",
                 "while(i==0){i= -100;}i=i+1;", "i=i+1;if(flag){i=i-20;continue;}"):
        denied(source.replace("BODY", body), "overflow", b"T0001")
    for body in ("i8 i=0;while(i<12){auto n=12*i;i=i+1;}",
                 "i8 i=0;while(i<8){i=i+12;auto n=12*i;}",
                 "i8 i=0;while(i<8){i=i+12;break;}auto n=12*i;",
                 "i8 i=120;while(i<=127){i=i+8;}"):
        denied("module stride;i32 main(){" + body + "return 0;}", "overflow", b"T0001")

    for expr in ("x-y", "-x", "3*(x-y)"):
        path.write_text("module repeat;i32 f(i32 x,i32 y){auto n=" + expr + ";return " + expr + ";}")
        data, _ = compare(path)
        count = 2 if expr.startswith("3") else 1
        assert [g["status"] for g in data["obligations"]] == ["unknown"]*count + ["proved"]*count
    for body in ("if(flag){auto v= -x;}return -x;", "auto v=y-x;return x-y;"):
        args = "-128,0" if "flag" in body else "127,-1"
        denied("module repeat;i8 f(i8 x,i8 y,bool flag){" + body +
               "}i32 main(){auto n=f(" + args + ",false);return 0;}", "overflow", b"T0001")


def signed_constants(path, compare, report, cli, zero, denied):
    # Mathematical reference uses unbounded integers. A negative
    # remainder follows the dividend and / truncates toward zero.
    source = ["module arithmetic;"]
    expected = {}
    for x in (-128, -127, -10, -1, 0, 1, 10, 126, 127):
        for y in (-10, -3, -1, 1, 3, 10):
            q = abs(x)//abs(y)
            if (x < 0) != (y < 0):
                q = -q
            for op, n in (("+", x+y), ("-", x-y), ("*", x*y), ("/", q), ("%", x-y*q)):
                name = f"f{len(expected)}"
                invalid = n < -128 or n > 127 or (op in "/%" and x == -128 and y == -1)
                expression = "a"+op+"b"
                if invalid:
                    body = "return "+expression+";"
                else:
                    body = f"#check({expression}== {n});return 0;"
                source.append(f"i8 {name}(){{i8 a= {x};i8 b= {y};{body}}}")
                expected[name] = invalid
    # Signed and unsigned limits, including products wider than u64.
    for ty, lo, hi in (("i64", -(1<<63), (1<<63)-1), ("u64", 0, (1<<64)-1)):
        points = [0, 1, 2, (1<<32)-1, 1<<32, hi//2, hi//2+1, hi]
        if lo:
            points.extend([lo, lo+1, -1, -2, -(1<<32)])
        for x in points:
            for y in points:
                name = f"f{len(expected)}"
                source.append(f"{ty} {name}(){{{ty} a= {x};{ty} b= {y};return a*b;}}")
                expected[name] = not lo <= x*y <= hi
    path.write_text("\n".join(source))
    direct, cold = compare(path)
    for data in (direct, cold):
        failed = Counter()
        for g in data["obligations"]:
            assert g["status"] != "unknown", (g, source[int(g["function"][1:])+1])
            if g["status"] == "refuted":
                assert g["enforcement"] == "guarded"
                failed[g["function"]] += 1
        assert failed == Counter(k for k, v in expected.items() if v), (failed, expected)
    timed = report(cli, path, "--timeout", "0")
    assert timed["timeout"] and timed["proved"] == timed["refuted"] == 0
    denied("module product;i32 main(){i64 n= -4294967295;auto x=n*n;return 0;}",
           "overflow", b"T0001")
    denied("module negative;i32 main(){i32 n= -1;auto x=cast<u8>(n-48);return 0;}",
           "cast", b"T0009")


def exact_sum_overflow(path, compare, cli, zero):
    """Never evaluate MAX + 1 in the verifier's own integer type."""
    path.write_text("""module extreme;
const usize Last=18446744073709551615;
const i64 Top=9223372036854775807;
u64 next(){return 18446744073709551615+1;}
usize swapped(){return 1+Last;}
usize step(){return Last+0;}
u64 halfway(){return 9223372036854775808+9223372036854775808;}
i64 signed(){return Top+1;}
u32 narrow(){return 4294967295+1;}
i64 edge(){return Top+0;}
u64 exact(){return 9223372036854775808+9223372036854775807;}
i32 converted(){return cast<i32>(Top+0);}
""")
    failed = {"next", "swapped", "halfway", "signed", "narrow", "converted"}
    for flags, enforcement in (((), "guarded"), (("--strict",), "blocked")):
        for data in compare(path, *flags, status=int(bool(flags))):
            assert data["refuted"] == 6 and data["proved"] == 4 and not data["unknown"]
            assert {g["function"] for g in data["obligations"]
                    if g["status"] == "refuted" and g["enforcement"] == enforcement} == failed
    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not data["proved"] and not data["refuted"]
    for name in sorted(failed):
        pair = [subprocess.run([cc, "eval", path, name], capture_output=True, timeout=15) for cc in (cli, zero)]
        code = b"T0009" if name == "converted" else b"T0001"
        assert all(p.returncode == 101 and p.stderr.startswith(code) for p in pair), pair
        assert pair[0].stderr == pair[1].stderr


def example_guards(folder, compare, cli, zero):
    """Challenge stronger standalone decisions at the exact source occurrence."""
    folder.mkdir()

    def source(name):
        return (ROOT / "examples" / (name + ".c100")).read_text()

    def trap(name, code, function, kind, args=("main",), *, imported=False):
        if imported:
            (folder / "frames.c100").write_text(code)
            code = source("network/scripted")
        path = folder / (name + ".c100")
        path.write_text(code)
        pair = [subprocess.run([cc, "eval", path, *args], capture_output=True, timeout=20) for cc in (cli, zero)]
        assert all(p.returncode == 101 for p in pair) and pair[0].stderr == pair[1].stderr, pair
        error = {"overflow": 1, "check": 3, "view bounds": 6, "index bounds": 6,
                 "invariant entry": 8, "cast": 9}[kind]
        match = re.fullmatch(rb"T%04d at \[(\d+),(\d+)\)" % error, pair[0].stderr.strip())
        assert match, (name, pair[0].stderr)
        span = tuple(map(int, match.groups()))
        for data in compare(path, "--strict", status=1):
            g, = (g for g in data["obligations"] if g["function"] == function and g["kind"] == kind
                  and (g["start"], g["end"]) == span)
            assert g["enforcement"] == "blocked", (name, g)
            if name in ("scripted", "wire", "wire6"):
                assert g["status"] == "refuted", (name, g)

    # The old u8 product domain tops out at 225. Relaxing both caps to
    # 16 admits 256, while the concrete call from main still fits.
    trap("wider", source("finite").replace("<= 15", "<= 16"), "product", "overflow", ("product", "16", "16"))
    for module, fn, arg in (("frames", "respond", "request"), ("reply", "transform_main", "input")):
        code = source("network/" + module).replace("||", "&&", 1)
        call = f"\ni32 main(){{u8[1] a=[1];u8[1] b=[0];auto r={fn}(view(a,0,0),view_mut(b,0,1));return 0;}}"
        for suffix, kind in (("read", "index bounds"), ("step", "overflow")):
            if suffix == "step":
                # Isolate the subtraction from the earlier trapping read.
                code = code.replace("cast<usize>(" + arg + "[0])", "0")
            trap(module + suffix, code + call, fn, kind)
            if module == "frames":
                trap("import" + suffix, code, fn, kind, imported=True)

    # A write invalidates the loop test. None of these increments can
    # reuse the pre-write comparison.
    (folder / "frames.c100").write_text(source("network/frames"))
    trap("scripted", source("network/scripted").replace(
        "i = i + 1", "i = 18446744073709551615; i = i + 1"), "main", "overflow")
    for suffix, fn in (("6", "ipv6"), ("", "main")):
        tail = "i=i+1;\n    }\n    auto extra=dns.answer" + suffix + "("
        code = source("wire")
        assert code.count(tail) == 1
        trap("wire" + suffix, code.replace(tail, "i=18446744073709551615;" + tail), fn, "overflow")

    for value in (25, 4294967292):
        trap("quarter", source("quarter").replace(f"== {value}", f"== {value+1}"), "main", "check")
    trap("choice", source("seed_library").replace("cut, 255", "cut, 256"), "threshold", "cast")
    mutable = source("seed_mutable")
    trap("projection", mutable.replace("tail, 1", "tail, 3"), "main", "view bounds")
    for i in (0, 1):
        code = mutable.replace("values, 1", f"values, {3-i}").replace("tail, 1", "tail, 0")
        trap("index", code.replace("tail[0] == 31 && tail[1]", f"tail[{i}]"), "main", "index bounds")
    trap("tags", source("seed_tags").replace("usize i = 1", "usize i = 2").replace(
        "items, 0, 4", "items, 0, 1"), "insertion_index", "invariant entry")


def folded_constants(path, compare, report, cli, zero):
    # Forward and compound initializers must resolve completely. Endpoint
    # comparisons must keep mathematical signs, including the i64 minimum.
    body = """module folded;
const i32 Span=Stride*3+7;
const i32 Stride=280000000;
const i32 Debt= -25;
const i64 Lower= -9223372036854775808;
const i64 Below= -4294967297;
const i64 Upper=9223372036854775807;
const u64 Beyond=9223372036854775808+5;
const u64 Biggest=18446744073709551615;
const bool Gate=Span>0;
const i8 Narrow=120+7;
i32 arithmetic(){return Span+Debt;}
void assertions(){
  #check(Span==840000007);
  #check(Debt < 0);
  #check(Gate);
  #check(Beyond>9223372036854775808);
  #check(Upper==9223372036854775807);
  #check(Lower<0);
  #check(Lower==-9223372036854775808);
  #check(-9223372036854775807>Lower);
  #check(Below < -4294967296);
  #check(Below != -4294967296);
  #check(Below <= -4294967297);
  #check(Biggest==18446744073709551615);
}
i8 boundary(){return Narrow+1;}
i32 main(){assertions();return arithmetic();}"""
    path.write_text(body)
    direct, cold = compare(path)
    for data in (direct, cold):
        assert data["refuted"] == 1 and data["unknown"] == 0, data["inventory"]["symbolic"]
        failed, = (g for g in data["obligations"] if g["status"] == "refuted")
        assert failed["expression"] == "Narrow+1" and failed["enforcement"] == "guarded"
    results = [subprocess.run([cc, "eval", path, "boundary"], capture_output=True, timeout=15)
               for cc in (cli, zero)]
    assert all(p.returncode == 101 and p.stderr.startswith(b"T0001 at ") for p in results), results
    assert results[0].stderr == results[1].stderr
    for compiler in (cli, zero):
        timed = report(compiler, path, "--timeout", "0")
        assert timed["proved"] == timed["refuted"] == 0

    path.write_text(body.replace("120+7", "120+6").replace("Stride*3+7", "Stride*3+6"))
    direct, cold = compare(path)
    for data in (direct, cold):
        assert data["refuted"] == 1
        failed, = (g for g in data["obligations"] if g["status"] == "refuted")
        assert failed["expression"] == "#check(Span==840000007);"

    # The caller's variable and the local constant are not global
    # initializers, even when a token with a similar name was folded.
    path.write_text("""module folded; const i32 Base=10;
        void f(i32 arg){const i32 local=arg; #check(local==Base);}""")
    for data in compare(path):
        assert data["proved"] == data["refuted"] == 0 and data["unknown"] == 1

    # Independent Python comparisons at both signed endpoints and at
    # the boundary between bounded arithmetic and full-width terms.
    import operator
    edges = [-2**63, -2**63+1, -2**32-1, -2**32, -2**32+1, -1, 0, 1,
             2**32-1, 2**32, 2**32+1, 2**63-2, 2**63-1]
    program = ["module ordering;"] + [f"const i64 V{i}={n};" for i,n in enumerate(edges)]
    expected = {}
    for i, left in enumerate(edges):
        for j, right in enumerate(edges):
            for op, test in (("==",operator.eq), ("<",operator.lt), ("<=",operator.le)):
                name = f"case{len(expected)}"
                expected[name] = "proved" if test(left, right) else "refuted"
                program.append(f"void {name}(){{#check(V{i}{op}V{j});}}")
    path.write_text("\n".join(program))
    for data in compare(path):
        rows = data["obligations"]
        assert len(rows) == len(expected)
        assert {g["function"]:g["status"] for g in rows} == expected


def signed_distances(path, report, cli, zero):
    """A distance fact applies only to the two values that established it."""
    forms = (
        ("x<y", lambda x, y: x < y),
        ("!(y<=x)", lambda x, y: not y <= x),
        ("x<=y", lambda x, y: x <= y),
        ("x==y", lambda x, y: x == y),
        ("y-x>=7", lambda x, y: y-x >= 7),
        ("6<y-x", lambda x, y: 6 < y-x),
        ("x-y<= -7", lambda x, y: x-y <= -7),
        ("-6>x-y", lambda x, y: -6 > x-y),
        ("y-x==7", lambda x, y: y-x == 7),
        ("-7==x-y", lambda x, y: -7 == x-y),
        ("!(y-x<7)", lambda x, y: not y-x < 7),
        ("y-x!=7", lambda x, y: y-x != 7),
        ("y-x>=7 || x==y", lambda x, y: y-x >= 7 or x == y),
    )
    source = "module distances;\n"
    expected = {}
    for text, predicate in forms:
        # Ignore pairs that trap in the condition. The difference itself
        # must still carry a separate unresolved overflow obligation.
        pairs = [(x, y) for x in range(-128, 128) for y in range(-128, 128)
                 if ("x-y" not in text or -128 <= x-y <= 127)
                 and ("y-x" not in text or -128 <= y-x <= 127)
                 and predicate(x, y)]
        assert pairs
        for delta in (1, 7, 8):
            for op in ("x+", "y-"):
                name = f"distance{len(expected)}"
                source += f"i8 {name}(i8 x,i8 y){{if({text}){{return {op}{delta};}}return 0;}}\n"
                safe = all(x+delta <= 127 if op == "x+" else y-delta >= -128 for x, y in pairs)
                prior = ["unknown"] if "-" in text else []
                expected[name] = prior + ["proved" if safe else "unknown"]
    path.write_text(source)
    direct = report(cli, path)
    reference = report(zero, path)
    assert sites(direct) == sites(reference) and occurrences(direct) == occurrences(reference)
    actual = {}
    for goal in direct["obligations"]:
        assert goal["kind"] == "overflow"
        actual.setdefault(goal["function"], []).append(goal["status"])
    assert actual == expected, {f: (want, actual.get(f)) for f, want in expected.items()
                                if actual.get(f) != want}

    path.write_text("""module endpoints;
        i32 keyword(i32 x,i32 y){i32 n=y-x;if(n==10 && x+9<y){return y-5;}return 0;}
        i64 wide(i64 x,i64 y){if(x<y){return x+1;}return 0;}
        i16 stale(i16 x,i16 y,i16 z){if(x<y){x=z;return x+1;}return 0;}
        i32 unrelated(i32 x,i32 y,i32 z){if(y-x>=10){return z+9;}return 0;}
        i8 narrow(i8 x,i16 y){if(cast<i16>(x)<y){return x+1;}return 0;}
        i32 reversed(i32 x,i32 y){if(y-x>=10){return y+9;}return 0;}
    """)
    direct = report(cli, path, "--strict", status=1)
    rows = {}
    for goal in direct["obligations"]:
        if goal["kind"] == "overflow":
            rows.setdefault(goal["function"], []).append(goal["status"])
    assert rows == {"keyword": ["unknown", "proved", "proved"], "wide": ["proved"],
                    "stale": ["unknown"], "unrelated": ["unknown"]*2, "narrow": ["unknown"],
                    "reversed": ["unknown"]*2}, rows
    expired = report(cli, path, "--timeout", "0")
    assert occurrences(expired) == occurrences(direct)
    # Reassignment now has a formula even though its old range is lost.
    assert all(g["analysis"] == "timeout" for g in expired["obligations"])
    for call in ("keyword -2147483648 1", "stale 1 2 32767", "unrelated 0 10 2147483647",
                 "narrow 127 128", "reversed 0 2147483647"):
        results = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True, timeout=15)
                   for cc in (cli, zero)]
        assert all(p.returncode == 101 and p.stderr.startswith(b"T0001 at ") for p in results), results
        assert results[0].stderr == results[1].stderr


def shifted_branches(path, compare, cli, zero):
    # Selected x+k==c fixes only this snapshot. Keep the guard on x+k.
    # A later equality can fail without evaluating a dangerous suffix.
    path.write_text("""module inverse;
i32 zero(){return 0;}
i32 gate(i32 t,bool a,bool b) {
 if(a || zero()!=t+15){return 0;}
 i32 i=t+2;
 if(b || zero()!=i || t+3==0){return 0;}
 return t+6;
}
i32 simple(i32 t) {
 if(0!=t+15){return 0;}
 i32 i=t+2;
 if(0!=i){return 0;}
 return t+6;
}
i32 chain(i32 t,bool a) {
 i32 i=t+2;
 i32 j=t+6;
 if(a || 0!=j || 0!=i || t+4==0){return 0;}
 return t+6;
}
i32 changed(i32 x){
 if(x+1!=10){return 0;}
 x=12;
 if(x+2==14){return x+2147483647;}
 return 0;
}
i32 other(i32 x,i32 y){
 if(x+1!=10){return 0;}
 if(y+2==14){return y+2147483647;}
 return 0;
}
i32 either(i32 x,bool a){
 if(x+1!=10 && a){return 0;}
 if(x+2==14){return x+2147483647;}
 return 0;
}
i32 equal(i32 x) {
 if(10==x+1 && x+2==11){return x+2147483647;}
 return 0;
}
i32 offset(i32 x) {
 if(10!=x-1){return 0;}
 if(x-3!=8){return x+2147483647;}
 return 0;
}
i32 swapped(i32 x) {
 if(10!=1+x){return 0;}
 if(3+x!=12){return x+2147483647;}
 return 0;
}
i64 widest(i64 x) {
 if(x+4294967295!= -4294967295){return 0;}
 if(x-4294967295!=0){return x-9223372036854775807;}
 return 0;
}
i32 outside(i32 x){
 if(x<4 || x-1!=0 || x+5==0){return 0;}
 return x+7;
}
i32 edge(i32 x){
 if(x<1 || x-1!=0){return 0;}
 return x+2147483647;
}
""")
    for flags, state in (((), "guarded"), (("--strict",), "blocked")):
        reports = compare(path, *flags, status=int(bool(flags)))
        for data in reports:
            groups = {}
            for g in data["obligations"]:
                assert g["kind"] == "overflow"
                groups.setdefault(g["function"], []).append((g["expression"], g["status"]))
            assert groups["gate"] == groups["simple"] == [("t+15", "unknown"), ("t+2", "proved")]
            assert groups["chain"] == [("t+2", "unknown"), ("t+6", "unknown")]
            assert groups["outside"] == [("x-1", "proved")]
            assert groups["offset"][-1] == ("x-3", "proved")
            assert groups["swapped"][-1] == ("3+x", "proved")
            assert groups["widest"][1] == ("x-4294967295", "proved")
            assert all(g["enforcement"] == state for g in data["obligations"]
                       if g["status"] != "proved")
    # Zero budget selects more occurrences. Neither checker may use the
    # relation to prune a suffix or discharge the first addition.
    for data in compare(path, "--timeout", "0"):
        assert not data["proved"] and not data["refuted"]
        gate = [g["expression"] for g in data["obligations"] if g["function"] == "gate"]
        assert gate == ["t+15", "t+2", "t+3", "t+6"]
    # Check the active guard, a changed binding, a distinct parameter,
    # a disjunctive path, matching equalities and both range endpoints.
    for args in ("gate 2147483647 false false", "changed 9", "other 9 12",
                 "either 12 false", "equal 9", "widest -8589934590", "edge 1"):
        calls = [subprocess.run([cc, "eval", path, *args.split()], capture_output=True,
                                timeout=15) for cc in (cli, zero)]
        assert all(call.returncode == 101 for call in calls) and calls[0].stderr == calls[1].stderr
        trap = re.fullmatch(rb"T0001 at \[(\d+),(\d+)\)", calls[0].stderr.strip())
        assert trap, (args, calls)
        for data in reports:
            assert any(g["function"] == args.split()[0] and g["enforcement"] == "blocked"
                       and (g["start"], g["end"]) == tuple(map(int, trap.groups()))
                       for g in data["obligations"]), args


def linked_signed_sums(path, compare, cli, zero):
    """Propagate exactly one input comparison. Keep each checked operation."""
    sample = ROOT / "tests/replay/scalars.c100"
    direct, cold = compare(sample, "--strict")
    assert proofs(direct) == proofs(cold) == occurrences(cold)
    assert direct["proved"] == 23
    graph = direct["inventory"]["formulas"]
    steps = [g for g in direct["obligations"] if g["function"] == "sum"]
    assert [g["kind"] for g in steps] == ["overflow"] * 3 + ["ensures"]
    assert all(graph["roots"][g["id"] - 1]["complete"] for g in steps)

    path.write_text("""module guarded;
i8 small(i8 a,i8 b) #requires(-30<=a && a<=20) #requires(a<b && b<=100)
 #ensures(-59<=result && result<=120) {auto t=a+b;return (t-a)+a;}
i8 reverse(i8 a,i8 b) #requires(-30<=a && a<=20) #requires(b<=100)
 #ensures(-59<=result && result<=120) {if(b<=a){return 0;}auto t=b+a;return (t-a)+a;}
i8 loose(i8 a,i8 b) #requires(-65<=a && a<=20) #requires(a<b && b<=100) {return a+b;}
i8 bad(i8 a,i8 b) #requires(-30<=a && a<=20) #requires(a<b && b<=100)
 #ensures(-58<=result && result<=120) {auto t=a+b;return (t-a)+a;}
i8 changed(i8 a,i8 b,i8 z) #requires(-30<=a && a<=20) #requires(a<b && b<=100)
 {auto t=a+b; a=z; return t-a;}
i8 either(i8 a,i8 b) #requires(-30<=a && a<=20) #requires(a<b || b<=100)
 {return a+b;}
i64 wide(i64 a,i64 b) #requires(a<b) {return a+b;}
i64 cancel(i64 a,i64 b){return (a+b)-a;}
""")
    # Enumerate all pairs to check both inclusive endpoints and the
    # intermediate arithmetic independently of either proof engine.
    values = []
    for a in range(-30, 21):
        for b in range(a + 1, 101):
            t = a + b
            assert all(-128 <= n <= 127 for n in (t, t-a, (t-a)+a))
            values.append((t-a)+a)
    assert (min(values), max(values)) == (-59, 120)

    for flags, enforcement in (((), "guarded"), (("--strict",), "blocked")):
        for data in compare(path, *flags, status=int(bool(flags))):
            # The first operation in changed may be conservatively
            # undecided after a parameter is marked mutable.
            assert [(g["function"], g["expression"]) for g in data["obligations"]
                    if g["enforcement"] == enforcement and
                    not (g["function"] == "changed" and g["expression"] == "a+b")] == [
                        ("loose", "a+b"), ("bad", "#ensures(-58<=result && result<=120)"),
                        ("changed", "t-a"), ("either", "a+b"), ("wide", "a+b"), ("cancel", "a+b")]
            assert all(g["status"] == "proved" for g in data["obligations"]
                       if g["function"] in ("small", "reverse"))
    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not proofs(data)

    for call in ("loose -65 -64", "changed 20 100 -128", "either -30 -128",
                 "bad -30 -29", "wide 1 9223372036854775807", "cancel 1 9223372036854775807"):
        trap = b"T0005 at " if call.startswith("bad ") else b"T0001 at "
        pair = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True, timeout=15)
                for cc in (cli, zero)]
        assert all(p.returncode == 101 and p.stderr.startswith(trap) for p in pair), pair
        assert pair[0].stderr == pair[1].stderr


def signed_peers(path, report, cli, zero):
    """Only a completed operation bounds the input on a selected strict edge."""
    forms = (("y+3", lambda y: y+3), ("y-3", lambda y: y-3), ("y*3", lambda y: y*3))
    source = "module peers;\n"
    expected = {}
    for peer, evaluate in forms:
        for lower in (True, False):
            for reverse in (True, False):
                for strict in (True, False):
                    # Exhaust all i8 pairs, keeping traps in the peer
                    # independent of the subsequent one-unit update.
                    relation = "<" if lower else ">"
                    if not strict:
                        relation += "="
                    cond = "x" + relation + peer
                    if reverse:
                        cond = "!(" + peer + relation + "x)"
                    reached = []
                    for y in range(-128, 128):
                        p = evaluate(y)
                        if not -128 <= p <= 127:
                            continue
                        for x in range(-128, 128):
                            a, b = (p, x) if reverse else (x, p)
                            if not lower:
                                a, b = b, a
                            if ((a < b) if strict else (a <= b)) != reverse:
                                reached.append(x+1 if lower else x-1)
                    assert reached
                    step = "+1" if lower else "-1"
                    name = f"peer{len(expected)}"
                    source += f"i8 {name}(i8 x,i8 y){{if({cond}){{return x{step};}}return 0;}}\n"
                    selected = strict != reverse
                    if selected:
                        assert min(reached) >= -128 and max(reached) <= 127
                    expected[name] = ["unknown", "proved" if selected else "unknown"]
    source += """
        i8 stale(i8 x,i8 y,i8 z){if(x<y*3){x=z;return x+1;}return 0;}
        i8 wide(i8 x,i16 y){if(cast<i16>(x)<y+3){return x+1;}return 0;}
        i8 either(i8 x,i8 y){if(x<y+3 || x==127){return x+1;}return 0;}
        i16 below(i16 x,i16 y){if(x<y-2){return x+1;}return 0;}
        i32 triple(i32 start){i32 i=start;while(i<start+3){i=i+1;}return i;}
        i64 above(i64 x,i64 y){if(x>y*2){return x-1;}return 0;}
    """
    for name in ("stale", "wide", "either"):
        expected[name] = ["unknown", "unknown"]
    for name in ("below", "triple", "above"):
        expected[name] = ["unknown", "proved"]
    path.write_text(source)
    direct = report(cli, path, "--strict", status=1)
    cold = report(zero, path)
    assert sites(direct) == sites(cold) and occurrences(direct) == occurrences(cold)
    rows = {}
    for g in direct["obligations"]:
        if g["kind"] == "overflow":
            rows.setdefault(g["function"], []).append(g["status"])
    assert rows == expected, {k: (v, rows.get(k)) for k, v in expected.items() if v != rows.get(k)}
    expired = report(cli, path, "--timeout", "0")
    assert occurrences(expired) == occurrences(direct)
    assert not proofs(expired)
    for call in ("stale 0 1 127", "wide 127 126", "either 127 0", "triple 2147483647",
                 "above 1 9223372036854775807", "below 0 -32768"):
        results = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True, timeout=15)
                   for cc in (cli, zero)]
        assert all(p.returncode == 101 and p.stderr.startswith(b"T0001 at ") for p in results), results
        assert results[0].stderr == results[1].stderr


def signed_parameters(path, report, cli, zero):
    """Entry values, arbitrary iterations and loop exits must stay distinct."""
    source = """module cursors;
        i8 up(i8 i,i8 end){while(i<end){i=i+1;}return i;}
        i16 down(i16 i,i16 start){while(i>start){i=i-1;}return i;}
        i32 both(i32 i,i32 j){while(i<j){i=i+1;j=j-1;}return i;}
        i64 step(i64 i,i64 top){while(i<top){if(i<0){i=i+1;continue;}i=i+1;}return i;}
        i8 loose(i8 i){while(i<=127){i=i+1;}return i;}
        i8 update(i8 i,i8 n,i8 z){while(i<n){i=z;i=i+1;}return i;}
        i8 merge(i8 i,i8 n,i8 z){while(i<n){if(n>0){i=z;}i=i+1;}return i;}
        i8 leave(i8 i,i8 z){while(i<0){i=z;break;}return i+1;}
        i8 inner(i8 i,i8 z){while(i<0){while(i<0){i=z;}i=i+1;}return i;}
        i8 post(i8 i)#ensures(i==1){while(i<1){i=1;}return i;}
        void overwrite(mut i8* p){*p=127;}
        i8 loan(i8 i){while(i<1){overwrite(&mut i);i=i+1;}return i;}
    """
    path.write_text(source)
    direct = report(cli, path, "--strict", status=1)
    cold = report(zero, path)
    assert sites(direct) == sites(cold) and occurrences(direct) == occurrences(cold)
    for run in (direct, cold):
        results = Counter((g["function"], g["status"]) for g in run["obligations"])
        expected = Counter((name, "proved") for name in ("up", "down", "both", "both", "step", "step"))
        expected.update((name, "unknown") for name in ("loose", "update", "merge", "leave", "inner", "post", "loan"))
        assert results == expected, results
    expired = report(cli, path, "--timeout", "0")
    assert occurrences(expired) == occurrences(direct) and not proofs(expired)
    for call in ("loose 127", "update 0 1 127", "merge 0 1 127", "leave -1 127",
                 "inner -1 127", "post 0", "loan 0"):
        trap = b"T0005 at " if call == "post 0" else b"T0001 at "
        results = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True, timeout=15)
                   for cc in (cli, zero)]
        assert all(r.returncode == 101 and r.stderr.startswith(trap) for r in results), results
        assert results[0].stderr == results[1].stderr


def signed_quotients(path, report, cli, zero):
    """Exhaust i8 dividend values with an independent truncation oracle."""
    declarations = ["module quotients;"]
    bounds = {}
    for d in (1, 2, 3, 7, 63, 64, 126, 127):
        for op in ("/", "%"):
            values = []
            for x in range(-128, 128):
                q = (abs(x)//d) * (-1 if x < 0 else 1)
                values.append(q if op == "/" else x-q*d)
            for delta in (127-max(values), -128-min(values)):
                for step in (0, 1):
                    amount = delta + (step if delta>=0 else -step)
                    if not -128<=amount<=127:
                        continue
                    name = f"bound{len(bounds)}"
                    bounds[name] = all(-128<=v+amount<=127 for v in values)
                    declarations.append(f"i8 {name}(i8 x){{return x{op}{d} + ({amount});}}")
    path.write_text("\n".join(declarations))
    data = report(cli, path)
    for name, fits in bounds.items():
        goals = [g for g in data["obligations"] if g["function"]==name]
        assert [g["kind"] for g in goals] == ["nonzero divisor","division overflow","overflow"], goals
        assert all(g["status"]=="proved" for g in goals[:2]), goals
        assert (goals[2]["status"]=="proved") == fits, goals
        if not fits:
            assert goals[2]["enforcement"]=="guarded"

    path.write_text("""module quotients;
        const i32 WINDOW=32768;
        i32 deflate(i32 pair){i32 length=pair/WINDOW;
            if(length<258){return 254+length;}return 0;}
        i64 page(i64 word){return word/2 + 4611686018427387904;}
        i64 outside(i64 word){return word/2 + 4611686018427387905;}
        i8 unknown(i8 x,i8 d){return x/d + 1;}
        i8 negative(i8 x){return x/(-1) + 1;}
        i8 stale(i8 x,i8 y){i8 r=x%2;r=y;return r+1;}
    """)
    data = report(cli, path)
    for g in data["obligations"]:
        if g["kind"]=="overflow":
            assert (g["status"]=="proved") == (g["function"] in ("deflate","page")), g
    for call in ("outside 9223372036854775807", "negative -128", "unknown 1 0",
                 "unknown 127 1", "stale 1 127"):
        results = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True, timeout=15)
                   for cc in (cli, zero)]
        assert all(p.returncode == 101 for p in results), results
        assert results[0].stderr == results[1].stderr


def signed_divisions(path, report, cli, zero):
    """Discharge / and % independently and preserve the checked continuations."""
    import itertools
    import operator

    safe = """module guards;
        i8 coupled(i8 a,i8 b){if(a== -128 || b==0){return 0;}return a/b;}
        i16 negative(i16 a,i16 b){if(b>= -1){return 0;}return a%b;}
        i32 below(i32 a,i32 b) #requires(b!=0 && a> -2147483648){return a%b;}
        i64 minus(i64 a) #requires(a!= -9223372036854775808){return a / -1;}
        i64 nonnegative(i64 a,i64 b) #requires(a>=0 && b!=0){return a/b;}
        i64 positive(i64 a,i64 b) #requires(b>0){return a%b;}
        i64 literal(i64 a){return a / -2;}
    """
    path.write_text(safe)
    for cc in (cli, zero):
        proved = report(cc, path, "--strict")
        assert proved["proved"] == len(proved["obligations"]) == 14
        timed = report(cc, path, "--timeout", "0")
        assert timed["inventory"]["symbolic"]["timeout"] == 14

    # Check the published i64 overflow formula, including the exact
    # minimum. A missing predicate cannot justify a successful proof.
    direct = report(cli, path)
    graph = direct["inventory"]["formulas"]

    def expr(n):
        term = graph["terms"][n-1]
        if term["op"] == "var":
            return term["input"]
        if term["op"] == "number":
            return term["value"]
        return (term["op"], *(expr(k) for k in term["args"]))

    root = next(r for g, r in zip(direct["obligations"], graph["roots"])
                if g["function"] == "positive" and g["kind"] == "division overflow")
    assert expr(root["predicate"]) == (
        "not", ("and", ("eq", 0, "-9223372036854775808"), ("eq", 1, ("sub", "0", "1"))))

    path.write_text(safe + """
        i32 opp(i32 a,i32 b) #requires(b<0){return a%b;}
        i32 zero(i32 a,i32 b) #requires(b!= -1){return a/b;}
        i32 trick(i32 a,i32 b) #requires(a==0 || b>0){return a/b;}
        i8 casted(i32 a) #requires(a!= -2147483648){return cast<i8>(a) / -1;}
        i32 reassigned(i32 a,i32 b,i32 c){i32 d=b;if(d<=0){return 0;}d=c;return a/d;}
        i32 bad(){return -2147483648 % -1;}
    """)
    direct, other = [report(cc, path, "--strict", status=1) for cc in (cli, zero)]
    assert sites(direct) == sites(other) and occurrences(direct) == occurrences(other)

    def outcomes(data):
        return {(g["function"], g["kind"]): g["status"] for g in data["obligations"]}

    outcomes_by_site = outcomes(direct)
    assert outcomes_by_site == outcomes(other)
    assert outcomes_by_site["bad", "division overflow"] == "refuted"
    for call, code in [("opp -2147483648 -1", b"T0001"), ("zero 1 0", b"T0002"),
                       ("trick 0 0", b"T0002"), ("casted -128", b"T0001"),
                       ("reassigned 5 1 0", b"T0002")]:
        kind = "nonzero divisor" if code == b"T0002" else "division overflow"
        assert outcomes_by_site[call.split()[0], kind] == "unknown"
        results = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True,
                                  timeout=10) for cc in (cli, zero)]
        assert all(r.returncode == 101 and r.stderr.startswith(code) for r in results)
        assert results[0].stderr == results[1].stderr

    # For any x the sole disallowed y for the first obligation is 0.
    # For the second take x = -128 and test y = -1. Exercise both
    # operand orders and polarities around each relevant boundary.
    ops = {"<": operator.lt, "<=": operator.le, "==": operator.eq, "!=": operator.ne}
    source = "module bounds;\n"
    expected = {}
    plan = itertools.product(ops, (-2, -1, 0, 1), (False, True), (False, True))
    for i, (op, n, swap, negate) in enumerate(plan):
        a, b = (n, "y") if swap else ("y", n)
        cond = f"{'!' if negate else ''}({a} {op} {b})"
        math = "%" if i % 2 else "/"
        source += f"i8 f{i}(i8 x,i8 y){{if({cond}){{return x{math}y;}}return 0;}}\n"
        for kind, target in [("nonzero divisor", 0), ("division overflow", -1)]:
            holds = ops[op](n, target) if swap else ops[op](target, n)
            expected[f"f{i}", kind] = "unknown" if holds != negate else "proved"
    path.write_text(source)
    assert outcomes(report(cli, path)) == expected


def signed_guards(path, report, cli):
    """Check every i8 pair that can reach an addition under 96 guard shapes."""
    import itertools
    import operator

    ops = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}
    plan = itertools.product(("x", "y"), ("x", "y"), ops, ("", "!"),
                             ("x>=0 && y>=0", "x>=0", "true"))
    source = "module pairs;\n"
    checks_by_start = {}
    for i, (left, right, op, negate, sign) in enumerate(plan):
        cond = f"{sign} && {negate}({left}{op}127-{right})"
        source += f"i8 add_{i}(i8 x,i8 y){{if({cond}){{return "
        # 127 - a negative operand traps before reaching the addition.
        unsafe = False
        for x in range(-128 if sign == "true" else 0, 128):
            for y in range(0 if sign == "x>=0 && y>=0" else -128, 128):
                if -128 <= x + y <= 127:
                    continue
                a = x if left == "x" else y
                b = x if right == "x" else y
                if b >= 0 and ops[op](a, 127-b) != bool(negate):
                    unsafe = True
                    break
            if unsafe:
                break
        checks_by_start[len(source)] = unsafe
        source += "x+y;}return 0;}\n"
    path.write_text(source)
    data = report(cli, path)
    proved = 0
    assert len(checks_by_start) == 96 and any(checks_by_start.values())
    for g in data["obligations"]:
        if g["start"] in checks_by_start:
            unsafe = checks_by_start.pop(g["start"])
            if g["status"] == "proved":
                assert not unsafe, g
                proved += 1
    assert not checks_by_start and proved >= 8


def slice_results(path, compare, denied):
    # An exact result bound belongs to one particular successful call.
    # Keep both nonempty binary searches and the unchecked read open.
    for module, origin in (("seed_slices", "seed_slices"), ("modules", "std.search")):
        source = ROOT / "examples" / (module + ".c100")
        direct, other = compare(source)
        def proved(d):
            return occurrences({"obligations": [g for g in d["obligations"] if g["status"] == "proved"]})
        assert proved(direct) == proved(other)
        goals = direct["obligations"]
        empty, = [g for g in goals if g["kind"] == "check" and
                  "lower_bound(view(sorted, 0, 0)" in g["expression"]]
        assert empty["status"] == "proved"
        graph = direct["inventory"]["formulas"]
        terms = graph["terms"]
        root = graph["roots"][empty["id"] - 1]
        fact = next(checks.chain(graph, root))
        assert fact["role"] == "callee-ensures" and fact["basis"]["module"] == origin
        result, extent = terms[fact["test"] - 1]["args"]
        assert terms[result - 1]["role"] == "call-result" and terms[extent - 1]["value"] == "0"
        assert terms[root["predicate"] - 1]["args"][0] == result
        if module == "seed_slices":
            assert [g["status"] for g in goals if g["kind"] == "overflow"] == ["proved"] * 3
            assert [g["kind"] for g in goals if g["status"] != "proved"] == [
                "index bounds", "ensures", "check", "check"]
            timed, _ = compare(source, "--timeout", "0")
            assert timed["timeout"] and not timed["proved"]

    # Different parameter position, reversed comparison and a nonzero
    # start offset. The second call must not inherit the first bound.
    source = """module slices;
#pure usize size(slice<u8> a,slice<u8> b) #ensures(b.len>=result) {
    usize n=b.len;return n;
}
i32 main(){
    u8[1] data=[7];
    auto empty=view(data,1,1);
    auto full=view(data,0,1);
    #check(0==size(full,empty));
    return 0;
}
"""
    path.write_text(source)
    direct, other = compare(path)
    assert all(r["obligations"][-1]["status"] == "proved" for r in (direct, other))
    denied(source.replace("return 0;", "#check(size(empty,full)==0);return 0;"), "check", b"T0003")
    denied(source.replace("b.len>=result", "b.len<=result").replace("n=b.len", "n=1"), "check", b"T0003")
    # A normal-return bound cannot certify the callee's own postcondition.
    denied(source.replace("n=b.len", "n=1"), "ensures", b"T0005")


def midpoint_bounds(path, report, cli, denied):
    # Exhaust all u8 endpoint pairs for each expression. Track the
    # subtraction, midpoint and successor sites separately.
    import itertools
    import operator
    source = "module splits;\n"
    expected = {}
    pairs = itertools.product((("<", operator.lt), ("<=", operator.le)), (1, 2, 3, 255), (False, True))
    for i, ((op, ordered), d, swap) in enumerate(pairs):
        source += f"u8 split_{i}(u8 a,u8 b){{if(a{op}b){{u8 m="
        source += f"(b-a)/{d}+a" if swap else f"a+(b-a)/{d}"
        source += ";return "
        expected[len(source)] = max(a+(b-a)//d for a in range(256)
                                    for b in range(256) if ordered(a, b)) < 255
        source += ("1+m" if swap else "m+1")+";}return 0;}\n"
    path.write_text(source)
    direct = report(cli, path)
    successor = [g for g in direct["obligations"] if g["start"] in expected]
    assert len(successor) == len(expected)
    assert all((g["status"] == "proved") == expected[g["start"]] for g in successor)
    assert all(g["status"] == "proved" for g in direct["obligations"] if g["start"] not in expected)

    # A checked cast can make the quotient fit without bounding hi.
    denied("module narrow;u8 f(u8 x,u16 y){if(cast<u16>(x)<y){"
           "return x+cast<u8>((y-cast<u16>(x))/2);}return 0;}"
           "i32 main(){auto v=f(254,258);return 0;}", "overflow", b"T0001")
    denied("module extra;usize f(usize a,usize b){if(a<b){"
           "usize m=a+(b-a)/2;return m+2;}return 0;}"
           "i32 main(){auto v=f(18446744073709551614,18446744073709551615);return 0;}",
           "overflow", b"T0001")
    for condition, delta, d, args in [
            ("a<=b", "b-a", 2, "255,255,0"),
            ("a<b", "b-a", 1, "254,255,0"),
            ("a<b", "b-c", 2, "254,255,251")]:
        denied(f"module split;u8 f(u8 a,u8 b,u8 c){{if({condition}){{"
               f"u8 m=a+({delta})/{d};return m+1;}}return 0;}}"
               f"i32 main(){{auto v=f({args});return 0;}}", "overflow", b"T0001")


def byte_offsets(path, report, cli):
    """Enumerate every potentially trapping pair for 216 guarded u8 updates."""
    import itertools
    import operator
    ops = {"<": operator.lt, "<=": operator.le, ">": operator.gt,
           ">=": operator.ge, "==": operator.eq, "!=": operator.ne}
    plan = itertools.product((-2, 0, 2), (-1, 0, 1), ops, (3, 254), (1, -1))
    source = "module relationships;\n"
    checks_by_start = {}
    for j, (dx, dy, op, limit, sign) in enumerate(plan):
        a = f"x{dx:+d}" if dx else "x"
        b = f"y{dy:+d}" if dy else "y"
        cond = f"{a}{op}{b} && y<={limit}" if sign > 0 else f"!({a}{op}{b} || y>{limit})"
        source += f"u8 pick_{j}(u8 x,u8 y){{if({cond}){{return "
        # Only x in these two-element sets can fail the final operation.
        # A trapping guard has no continuation into the body.
        xs = range(254, 256) if sign > 0 else range(2)
        unsafe = any(0 <= x + dx <= 255 and 0 <= y + dy <= 255 and
                     ops[op](x + dx, y + dy) == (sign > 0)
                     for x in xs for y in range(limit + 1))
        checks_by_start[len(source)] = unsafe
        source += f"x{sign * 2:+d};}}return 0;}}\n"
    path.write_text(source)
    data = report(cli, path)
    proved = 0
    assert sum(checks_by_start.values()) == 119
    for goal in data["obligations"]:
        if goal["start"] in checks_by_start:
            unsafe = checks_by_start.pop(goal["start"])
            if goal["status"] == "proved":
                assert not unsafe, goal
                proved += 1
    assert not checks_by_start and proved >= 56


def guard_and_entry_cases(path, compare, cli, zero):
    def differential(calls):
        normal = compare(path)
        strict = compare(path, "--strict", status=1)
        expired = compare(path, "--timeout", "0")
        for data in expired:
            assert data["timeout"] and not data["proved"] and not data["refuted"]
            assert all(g["enforcement"] == "guarded" for g in data["obligations"])
        for call in calls:
            runs = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True,
                                   timeout=15) for cc in (cli, zero)]
            assert all(r.returncode == 101 for r in runs) and runs[0].stderr == runs[1].stderr
            trap = re.fullmatch(rb"(T0001|T0009) at \[(\d+),(\d+)\)", runs[0].stderr.strip())
            assert trap, call
            expected = "overflow" if trap[1] == b"T0001" else "cast"
            for docs, mode in ((normal, "guarded"), (strict, "blocked"), (expired, "guarded")):
                for data in docs:
                    assert any(g["function"] == call.split()[0] and g["enforcement"] == mode
                               and g["kind"] == expected and g["start"] == int(trap[2])
                               and g["end"] == int(trap[3]) for g in data["obligations"]), call
        return normal, expired

    # Guards retained after a successful pure helper call must identify
    # the same operand snapshots. The preceding call can still trap.
    helper = path.with_name("layout.c100")
    helper.write_text("""module layout;
pub i32 field(i32 row,i32 lane){return 80+4*row+lane;}
pub i32 twice(i32 x){return x+x;}
pub bool optional(bool run,i32 x){return !run || x+x>1;}
""")
    path.write_text("""module calls;
import layout;
void reset(mut i32* x){*x=1073741824;}
i32 same(i32 r){i32 a=layout.field(r,2);return layout.field(r,2);}
i32 lane(i32 r){i32 a=layout.field(r,3);return layout.field(r,4);}
i32 loan(i32 x){i32 a=layout.twice(x);reset(&mut x);return layout.twice(x);}
i32 write(i32 x){i32 a=layout.twice(x);x=1073741824;return layout.twice(x);}
i32 other(i32 x,i32 y){i32 a=layout.twice(x);return layout.twice(y);}
i32 conditional(i32 x,bool run){if(run){i32 a=layout.twice(x);}return layout.twice(x);}
i32 short(i32 x,bool run){bool a=run && layout.twice(x)>1;return layout.twice(x);}
i32 skip(i32 x){bool a=layout.optional(false,x);return layout.twice(x);}
i32 loop(i32 x,bool run){while(run){i32 a=layout.twice(x);run=false;}return layout.twice(x);}
i32 cell(){
 i32[1] a=[1];
 i32 first=layout.twice(a[0]);
 a[0]=1073741824;
 return layout.twice(a[0]);
}
i32 adjusted(i32 r){i32 a=layout.field(r+1,2);return layout.field(r+1,2);}
i32 identity(i32 r){return layout.field(r,0);}
""")
    normal, _ = differential(("same 536870912", "lane 536870891", "write 1", "loan 1",
                              "other 1 1073741824", "conditional 1073741824 false",
                              "short 1073741824 false", "skip 1073741824",
                              "loop 1073741824 false", "cell", "adjusted 2147483647"))
    for data in normal:
        def verdicts(name):
            return [g["status"] for g in data["obligations"] if g["function"] == name]

        # After 80+4*row succeeds, the largest possible value ends
        # three units below INT32_MAX. Adding 2 or 3 fits, 4 can trap.
        assert verdicts("same") == ["unknown"] * 2 + ["proved"] * 4
        assert verdicts("adjusted") == ["unknown"] * 3 + ["proved"] * 5
        assert verdicts("lane") == ["unknown"] * 2 + ["proved"] * 3 + ["unknown"]
        assert verdicts("identity") == ["unknown", "unknown", "proved"]
        graph = data["inventory"]["formulas"]
        roots = [graph["roots"][g["id"] - 1] for g in data["obligations"] if g["function"] == "same"]
        guards = list(checks.chain(graph, roots[3]))
        assert [f["test"] for f in guards] == [r["predicate"] for r in reversed(roots[:3])]
        assert all(f["role"] == "guard" and f["basis"]["module"] == "layout" for f in guards)
    helper.unlink()

    # A zero-trip loop can have an impossible arbitrary header. The
    # signed cast is still visited on reachable and uncertain iterations.
    path.write_text("""module entry;
i32 zero(){return 0;}
void reset(mut i32* i){*i= -1;}
i32 empty(){
 i32 n=zero();
 i32 i=0;
 while(i<n){u32 v=cast<u32>(i);i=i+1;}
 return i;
}
i32 less(){
 i32 n=zero();
 i32 i=1;
 while(i<=n){u32 v=cast<u32>(i);i=i+1;}
 return i;
}
i32 inclusive(i32 x){
 i32 n=zero();
 i32 i=0;
 while(i<=n){return x+1;}
 return 0;
}
i32 write(){
 i32 n=zero();
 i32 i=0;
 i= -1;
 while(i<n){u32 v=cast<u32>(i);i=i+1;}
 return i;
}
i32 loan(){
 i32 n=zero();
 i32 i=0;
 reset(&mut i);
 while(i<n){u32 v=cast<u32>(i);i=i+1;}
 return i;
}
i32 branch(bool choose){
 i32 n=zero();
 i32 i=0;
 if(choose){i= -1;}
 while(i<n){u32 v=cast<u32>(i);i=i+1;}
 return i;
}
i32 outer(){
 i32 n=zero();
 i32 i=0;
 i32 j=0;
 while(j<2){
  while(i<n){u32 v=cast<u32>(i);i=i+1;}
  i= -1;
  j=j+1;
 }
 return i;
}
i32 side(i32 x){
 i32 n=1;
 i32 i=1;
 while(i<n+x){i=i+1;}
 return i;
}
""")
    normal, expired = differential(("inclusive 2147483647", "write", "loan", "branch true",
                                    "outer", "side 2147483647"))
    for docs, expected in ((normal, 0), (expired, 4)):
        for data in docs:
            assert sum(g["function"] in ("empty", "less") for g in data["obligations"]) == expected

    # A previous false comparison must not bypass a mandatory claim
    # after an assignment or a possible write through an exclusive loan.
    for change in ("i=0;", "reset(&mut i);", "if(b){i=0;}"):
        path.write_text("module stale;void reset(mut i32* p){*p=0;}"
                        "void f(bool b){i32 n=1;i32 i=1;" + change +
                        "while(i<n){#prove(false);i=i+1;}}")
        for cc in (cli, zero):
            run = subprocess.run([cc, "prove", path, "--json"], capture_output=True, timeout=15)
            assert run.returncode == 1
            data = json.loads(run.stdout)
            diag, = data["diagnostics"]
            assert not data["ok"] and diag["code"] in ("E0700", "E0701")
            assert diag["start"] == path.read_bytes().index(b"#prove")

    # Selecting either side of an equality constrains one exact snapshot.
    # Neither another invocation nor a changed input has that identity.
    path.write_text("""module equal;
i32 read(i32 x){i32 y=x;return y;}
void reset(mut i32* p){*p=1;}
i32 same(i32 t,i32 x){if(0!=t || t==0){return 0;}return x+1;}
i32 other(i32 t,i32 u,i32 x){if(0!=t || u==0){return 0;}return x+1;}
i32 chain(i32 a,i32 b,i32 x){if(a<0 || a>=b || b> -1){return 0;}return x+1;}
i32 boundary(i32 a,i32 b,i32 x){if(a<0 || a>=b || b>1){return 0;}return x+1;}
i32 captured(i32 t,i32 x){i32 v=read(t);if(v==0 || v!=0){return 0;}return x+1;}
i32 separate(i32 t,i32 x){if(read(t)==0 || read(0)!=0){return 0;}return x+1;}
i32 mutable(i32 t,i32 x){if(t!=0){return 0;}t=1;if(t==0){return 0;}return x+1;}
i32 borrowed(i32 t,i32 x){if(t!=0){return 0;}reset(&mut t);if(t==0){return 0;}return x+1;}
""")
    normal, expired = differential(("other 0 1 2147483647", "boundary 0 1 2147483647",
                                    "separate 1 2147483647", "mutable 0 2147483647",
                                    "borrowed 0 2147483647"))
    for docs, expected in ((normal, 0), (expired, 3)):
        for data in docs:
            assert sum(g["function"] in ("same", "chain", "captured")
                       for g in data["obligations"]) == expected


def guarded_paths(path, compare, cli, zero, traps):
    # A false conversion guard must not justify an unrelated claim.
    # Keep the suffix visible even though ordinary execution traps first.
    source = """module guards;
i32 negative(i32 t){u8 v=cast<u8>(-1);return t+1;}
i32 high(i32 t){u8 v=cast<u8>(256);return t+1;}
i32 narrow(i32 t){i8 v=cast<i8>(128);return t+1;}
i32 conditional(i32 x){u8 v=cast<u8>(x);return x+1;}
u64 suffix(u64 x){
 u64 d=cast<u64>(-1);
 if(x>(18446744073709551615-d)/10){return 0;}
 return x*10+d;
}
i32 zero(){return 0;}
i32 part(i32 t,i32 n){
 i32 v=0;
 while(t<n){v=t;t=t+1;}
 if(v==0 || zero()!=v){return 0;}
 return t+2;
}
i32 branch(bool ready,i32 t){
 if(ready){return 0;}
 if(ready){return t+1;}
 return 0;
}
i32 change(bool ready,i32 t){
 if(ready){return 0;}
 ready=true;
 if(ready){return t+1;}
 return 0;
}
i32 gate(i32 t){
 bool stop=false;
 if(t>0){stop=true;}else{return 0;}
 if(!stop){return t+1;}
 return 0;
}
void reset(mut bool* p){*p=false;}
i32 loan(i32 t){
 bool stop=false;
 if(t>0){stop=true;}else{return 0;}
 reset(&mut stop);
 if(!stop){return t+1;}
 return 0;
}
i32 back(i32 t){
 bool flag=false;
 while(true){
  if(flag){return t+1;}
  flag=true;
 }
 return 0;
}
i32 diff(i32 p,i32 q,i32 a,i32 b,i32 t){
 if(p<=q || a-p!=b-q){return 0;}
 if(a==b){return t+1;}
 return 0;
}
i32 weak(i32 p,i32 q,i32 a,i32 b,i32 t){
 if(p<q || a-p!=b-q){return 0;}
 if(a==b){return t+1;}
 return 0;
}
i32 rewritten(i32 p,i32 q,i32 a,i32 b,i32 t){
 if(p<=q || a-p!=b-q){return 0;}
 a=b;
 if(a==b){return t+1;}
 return 0;
}
"""
    path.write_text(source)

    def rows(data, name):
        return [g for g in data["obligations"] if g["function"] == name]

    for flags, mode in (((), "guarded"), (("--strict",), "blocked")):
        results = compare(path, *flags, status=int(bool(flags)))
        for data in results:
            graph = data["inventory"]["formulas"]
            for fn in ("negative", "high", "narrow"):
                cast, add = rows(data, fn)
                assert (cast["kind"], cast["status"], cast["enforcement"]) == ("cast", "refuted", mode)
                assert (add["expression"], add["status"], add["enforcement"]) == ("t+1", "unknown", mode)
                assert not list(checks.chain(graph, graph["roots"][add["id"]-1]))
            # A nonconstant cast still guards normal continuation.
            cast, add = rows(data, "conditional")
            assert cast["status"] == "unknown"
            assert any(f["role"] == "guard" and f["basis"]["start"] == cast["start"]
                       for f in checks.chain(graph, graph["roots"][add["id"]-1]))
            assert [g["expression"] for g in rows(data, "suffix")][-2:] == ["x*10", "x*10+d"]
            assert not rows(data, "branch") and not rows(data, "gate")
            assert [g["expression"] for g in rows(data, "part")] == ["t+1"]
            assert [g["expression"] for g in rows(data, "diff")] == ["a-p", "b-q"]
            for name in ("change", "loan", "back", "weak", "rewritten"):
                last = rows(data, name)[-1]
                assert (last["expression"], last["enforcement"]) == ("t+1", mode)

    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not data["proved"] and not data["refuted"]
        for fn in ("branch", "gate", "part", "diff"):
            assert rows(data, fn)[-1]["expression"] == ("t+2" if fn == "part" else "t+1")

    # A strict rejection must identify the same site as both VMs.
    for call in ("negative 0", "high 0", "narrow 0", "conditional -1", "suffix 0",
                 "change false 2147483647", "loan 2147483647", "back 2147483647",
                 "weak 1 1 5 5 2147483647", "rewritten 2 1 4 3 2147483647",
                 "diff 1 0 -2147483648 1 0", "diff 1 -1 0 2147483647 0"):
        fn = call.split()[0]
        runs = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True,
                               timeout=15) for cc in (cli, zero)]
        assert all(r.returncode == 101 for r in runs) and runs[0].stderr == runs[1].stderr, call
        expected = "cast" if fn in ("negative", "high", "narrow", "conditional", "suffix") else "overflow"
        code = b"T0009" if expected == "cast" else b"T0001"
        trap = re.fullmatch(code + rb" at \[(\d+),(\d+)\)", runs[0].stderr.strip())
        assert trap, call
        for data in results:
            assert any(g["kind"] == expected and g["enforcement"] == "blocked" and
                       (g["start"], g["end"]) == tuple(map(int, trap.groups())) for g in rows(data, fn)), call

    # The refuted literal conversion used to let stage zero discharge
    # an arbitrary mandatory theorem on the next line.
    path.write_text("module uncertain;void f(i32 t){u8 d=cast<u8>(-1);#prove(t==0);}")
    for cc in (cli, zero):
        run = subprocess.run([cc, "prove", path, "--json"], capture_output=True, timeout=15)
        assert run.returncode == 1
        data = json.loads(run.stdout)
        diag, = data["diagnostics"]
        assert not data["ok"] and diag["code"] == "E0700"
        assert path.read_bytes()[diag["start"]:diag["end"]] == b"#prove(t==0);"
        if "obligations" in data:
            cast, proof = data["obligations"]
            assert cast["status"] == "refuted" and cast["enforcement"] == "guarded"
            assert proof["status"] == "unknown" and proof["enforcement"] == "blocked"

    for expr, code, site in (("negative(0)", b"T0009", "cast<u8>(-1)"),
                             ("back(2147483647)", b"T0001", "t+1")):
        start = source.index(site, source.index("i32 " + expr.split("(")[0] + "("))
        result = traps(source + "i32 main(){return " + expr + ";}", code)
        assert result.strip() == code + f" at [{start},{start+len(site)})".encode()


def nested_casts(path, compare, cli, zero, traps):
    # Specialization stops before the body of atom. Its result is
    # fresh, typed and attributed to a call site in the helper file.
    helper = path.with_name("castlib.c100")
    helper.write_text("""module castlib;
i32 atom(i32 v){i32 x=v;return x;}
pub u64 pack(i32 a,i32 b){return cast<u64>(atom(a))*4294967296+cast<u64>(atom(b));}
pub i64 upper(u64 x){return -1-cast<i64>(x);}
pub u64 bad(i32 a,i32 b){return cast<u64>(atom(a))*8589934596+cast<u64>(atom(b));}
pub i64 lower(u64 x){return -2-cast<i64>(x);}
pub i32 same(i32 a,i32 b){return atom(a)+atom(b);}
""")
    source = """module castcheck;
import castlib;
u64 packed(i32 a,i32 b){return castlib.pack(a,b);}
u64 large(i32 a,i32 b){return castlib.bad(a,b);}
i64 upperCall(u64 x){return castlib.upper(x);}
i64 lowerCall(u64 x){return castlib.lower(x);}
i32 independent(i32 a,i32 b){return castlib.same(a,b);}
u64 plus(i32 x){return 9223372036854775807+cast<u64>(x);}
i32 different(i32 x,i32 y){u64 a=cast<u64>(x);return y-1;}
i64 skip(u64 x,bool run){if(run){i64 a=cast<i64>(x);}return -2-cast<i64>(x);}
i64 narrow(u64 x){i64 v=cast<i64>(x);return -1-v;}
i32 leak(i64 x){u32 a=cast<u32>(x);return cast<i32>(x);}
u64 huge(i32 x){return cast<u64>(x)*8589934597;}
i32 saved(i32 a,i32 b,i32 n){
 i32 total=castlib.same(a,b);
 if(n<0 || n>total){return 0;}
 return total-n;
}
i32 stale(i32 a,i32 b,i32 n){
 i32 total=castlib.same(a,b);
 if(n<0 || n>total){return 0;}
 total= -2147483648;
 return total-n;
}
"""
    path.write_text(source)

    def rows(data, fn):
        return [g for g in data["obligations"] if g["function"] == fn]

    for flags, mode in (((), "guarded"), (("--strict",), "blocked")):
        results = compare(path, *flags, status=int(bool(flags)))
        for data in results:
            first, product, second, total = rows(data, "packed")
            assert first["enforcement"] == second["enforcement"] == mode
            assert product["kind"] == total["kind"] == "overflow"
            assert product["status"] == "proved"
            assert [g["status"] for g in rows(data, "saved")] == ["unknown", "proved"]
            assert total["status"] == "proved"
            assert all(row["origin"] == "castlib" for row in rows(data, "packed"))
            calls = [t for t in data["inventory"]["formulas"]["terms"]
                     if t["functionId"] == first["functionId"] and t.get("role") == "call-result"]
            assert len(calls) == 2 and calls[0]["id"] != calls[1]["id"]
            for term, expr in zip(calls, (b"atom(a)", b"atom(b)")):
                site = term["source"]
                assert site["module"] == "castlib"
                assert helper.read_bytes()[site["start"]:site["end"]] == expr
            for fn in ("upperCall", "plus", "narrow"):
                cast, op = rows(data, fn)
                assert cast["enforcement"] == mode and op["status"] == "proved"
            for fn in ("large", "lowerCall", "independent", "different", "skip", "leak", "huge", "stale"):
                assert rows(data, fn)[-1]["enforcement"] == mode, fn

    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not data["proved"] and not data["refuted"]

    # 2147483647 * 8589934596 is UINT64_MAX - 3. Both casts
    # succeed but a low part of 4 still overflows.
    for call in ("packed -1 0", "packed 1 -1", "large 2147483647 4", "lowerCall 9223372036854775807",
                 "upperCall 9223372036854775808", "independent 2147483647 1", "plus -1",
                 "different 0 -2147483648", "skip 9223372036854775807 false", "leak 2147483648",
                 "huge 2147483647", "saved 2147483647 1 0", "stale 1 1 1"):
        runs = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True, timeout=15)
                for cc in (cli, zero)]
        assert all(r.returncode == 101 for r in runs) and runs[0].stderr == runs[1].stderr, call
        trap = re.fullmatch(rb"(T0001|T0009) at \[(\d+),(\d+)\)", runs[0].stderr.strip())
        assert trap, call
        for data in results:
            assert any(g["enforcement"] == "blocked" and (g["start"], g["end"]) == (int(trap[2]), int(trap[3]))
                       and g["kind"] == ("cast" if trap[1] == b"T0009" else "overflow")
                       for g in rows(data, call.split()[0])), call

    for expr, code, site in (("packed(-1,1)", b"T0009", "cast<u64>(atom(a))"),
                             ("large(2147483647,4)", b"T0001", "cast<u64>(atom(a))*8589934596+cast<u64>(atom(b))")):
        start = helper.read_text().index(site)
        result = traps(source + "i32 main(){u64 x=" + expr + ";return 0;}", code)
        assert result.strip() == code + f" at [{start},{start+len(site)})".encode()
    helper.unlink()


def paired_guards(path, compare, cli, zero, traps):
    source = """module paths;
i32 read(i32 x){i32 v=x;return v;}
i32 counter(i32 n){
 i32 end=read(n);
 if(end<2 || end>4){return 0;}
 i32 i=0;
 while(i<end){i32 field=680+(2+i);i=i+1;}
 return i;
}
i32 revised(i32 n,i32 bad,i32 start){
 i32 end=read(n);
 if(end<2 || end>4){return 0;}
 end=bad;
 i32 i=start;
 while(i<end){i32 field=680+(2+i);i=i+1;}
 return i;
}
i32 label(i32 n){i32 first=640+(3+3*n);return 4+3*n;}
i32 signed(i32 n){i32 first=640+(3+3*n);return 3*n-3;}
i32 over(i32 n){i32 first=640+(3+3*n);return 646+3*n;}
i32 other(i32 n,i32 k){i32 first=640+(3+3*n);return 4+3*k;}
i32 repeated(i32 x,i32 y){i32 q=x/y;return x%y;}
i32 different(i32 x,i32 y,i32 z){i32 q=x/y;return z%y;}
i32 wider(i32 x,i32 y){i64 q=cast<i64>(x)/cast<i64>(y);return x%y;}
i32 changed(i32 x,i32 y){i32 q=x/y;y=0;return x%y;}
i32 branch(i32 x,i32 y,bool run){if(run){i32 q=x/y;}return x%y;}
i32 digit(u64 n,u64 d){return 48+cast<i32>(n/d%10);}
i32 wide(u64 n,u64 d){return cast<i32>(n/d%4294967295);}
u64 sign(i64 n){return cast<u64>(n%10);}
"""
    path.write_text(source)

    def rows(data, fn):
        return [g for g in data["obligations"] if g["function"] == fn]

    for flags, mode in (((), "guarded"), (("--strict",), "blocked")):
        results = compare(path, *flags, status=int(bool(flags)))
        for data in results:
            assert [g["status"] for g in rows(data, "counter")] == ["proved"] * 3
            assert [g["status"] for g in rows(data, "label")] == ["unknown"] * 3 + ["proved"] * 2
            assert [g["status"] for g in rows(data, "repeated")] == ["unknown"] * 2 + ["proved"] * 2
            assert [g["status"] for g in rows(data, "digit")] == ["unknown"] + ["proved"] * 3
            assert rows(data, "revised")[0]["enforcement"] == mode
            for fn in ("signed", "over", "other", "different", "wider", "branch", "wide", "sign"):
                assert rows(data, fn)[-1]["enforcement"] == mode, fn
            for fn in ("different", "wider"):
                assert rows(data, fn)[-2]["status"] == "proved", fn
            assert rows(data, "changed")[-2]["enforcement"] == mode
    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not data["proved"] and not data["refuted"]

    for call in ("revised 3 2147483647 2147483646", "signed -715827882", "over 715827668", "other 0 715827882",
                 "repeated 1 0", "different 0 -1 -2147483648", "wider -2147483648 -1", "changed 1 1",
                 "branch -2147483648 -1 false", "digit 1 0", "wide 2147483648 1", "sign -1"):
        runs = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True, timeout=15)
                for cc in (cli, zero)]
        assert all(r.returncode == 101 for r in runs) and runs[0].stderr == runs[1].stderr, call
        trap = re.fullmatch(rb"(T0001|T0002|T0009) at \[(\d+),(\d+)\)", runs[0].stderr.strip())
        assert trap, call
        for data in results:
            assert any(g["enforcement"] == "blocked" and (g["start"], g["end"]) == (int(trap[2]), int(trap[3]))
                       for g in rows(data, call.split()[0])), call

    for expr, code, fn, site in (("repeated(1,0)", b"T0002", "repeated", "x/y"),
                                 ("wider(-2147483648,-1)", b"T0001", "wider", "x%y"),
                                 ("over(715827668)", b"T0001", "over", "646+3*n")):
        start = source.index(site, source.index("i32 " + fn + "("))
        result = traps(source + "i32 main(){return " + expr + ";}", code)
        assert result.strip() == code + f" at [{start},{start+len(site)})".encode()

    # Enumerate every multiplication and signed shift in evaluation
    # order. A later step can rely only on the preceding successful ones.
    import itertools
    cases = list(itertools.product((3, 8, 13), (-19, -1, 0, 2, 15), (-17, 0, 16), (-20, -2, 1, 6, 21)))
    path.write_text("module chains;\n" + "".join(
        f"i8 f{i}(i8 x){{i8 prior=({m}*x{a:+d}){b:+d};return {m}*x{c:+d};}}\n"
        for i, (m, a, b, c) in enumerate(cases)))
    for index, data in enumerate(compare(path)):
        for i, (m, a, b, c) in enumerate(cases):
            checks = rows(data, f"f{i}")
            assert len(checks) == 5
            for x in range(-128, 128):
                for g, n in zip(checks, (m*x, m*x+a, m*x+a+b, m*x, m*x+c)):
                    if not -128 <= n <= 127:
                        assert g["enforcement"] == "guarded", (g, x)
                        break
            if index == 0 and min(0, a+b) <= c <= max(0, a+b):
                assert checks[-1]["status"] == "proved", (m, a, b, c)


def failed_cast_results(path, compare, cli, zero, traps):
    source = """module uncertain;
u8 negative(){u8 d=cast<u8>(-1);return 255-d;}
u8 high(){u8 d=cast<u8>(256);return 254-d;}
u64 digit(i32 v){u64 d=cast<u64>(-49);return 18446744073709551615-d;}
u64 adjacent(i32 v){u64 d=cast<u64>(-49);return 18446744073709551614-d;}
u8 unrelated(u8 x){u8 d=cast<u8>(-1);return d-x;}
u8 separate(){u8 x=cast<u8>(-1);u8 y=cast<u8>(-1);return x-y;}
u8 sibling(){u8 d=cast<u8>(-1);return d+1;}
i8 signed(){i8 d=cast<i8>(128);return d-1;}
u8 grouped(bool run,u8 x){if(run){u8 d=cast<u8>(-1);}return x+1;}
"""
    path.write_text(source)

    def rows(data, fn):
        return [g for g in data["obligations"] if g["function"] == fn]

    for flags, mode in (((), "guarded"), (("--strict",), "blocked")):
        for data in compare(path, *flags, status=int(bool(flags))):
            graph = data["inventory"]["formulas"]
            for fn in ("negative", "digit", "high", "adjacent", "unrelated", "separate", "sibling", "signed", "grouped"):
                *casts, last = rows(data, fn)
                assert casts and all(c["status"] == "refuted" and c["enforcement"] == mode for c in casts)
                if fn in ("negative", "digit"):
                    assert last["status"] == "proved"
                else:
                    assert last["status"] == "unknown" and last["enforcement"] == mode
                root = graph["roots"][last["id"]-1]
                assert not list(checks.chain(graph, root))
                if fn == "grouped":
                    continue
                # A fresh arbitrary value of the destination type is
                # the only fact about each failed result. The source
                # value and other evaluations cannot fix its value.
                refs = {t["id"] for t in graph["terms"] if t.get("role") == "expression" and
                        (t["source"]["start"], t["source"]["end"]) in
                        {(c["start"], c["end"]) for c in casts}}
                assert len(refs) == len(casts)
                if fn in ("negative", "digit"):
                    test = graph["terms"][root["predicate"]-1]
                    assert test["op"] == "le" and test["args"][0] in refs
                    atom = graph["terms"][test["args"][0]-1]
                    assert atom["type"]["name"] == ("u8" if fn == "negative" else "u64")
    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not data["proved"] and not data["refuted"]

    for expr, site in (("negative()", "cast<u8>(-1)"), ("digit(0)", "cast<u64>(-49)")):
        start = source.index(site)
        result = traps(source + "i32 main(){return cast<i32>(" + expr + ");}", b"T0009")
        assert result.strip() == f"T0009 at [{start},{start+len(site)})".encode()

    path.write_text("module uncertain;void f(){u8 x=cast<u8>(-1);u8 y=cast<u8>(-1);#prove(x==y);}")
    for cc in (cli, zero):
        r = subprocess.run([cc, "prove", path, "--json"], capture_output=True, timeout=15)
        assert r.returncode == 1
        diag, = json.loads(r.stdout)["diagnostics"]
        assert diag["code"] == "E0700" and path.read_bytes()[diag["start"]:diag["end"]] == b"#prove(x==y);"


def entry_guards(path, compare, cli, zero, traps):
    source = """module pre;
i32 both(i32 x,i32 y) #requires(x>=0 && y>=0){return x;}
i32 same(i32 x,i32 y){i32 a=both(x,y);return both(x+3,y);}
i32 reversed(i32 x,i32 y){i32 a=both(x,y);return both(3+y,x);}
i32 opposite(i32 x,i32 y){i32 a=both(x,y);return both(x-1,y);}
i32 other(i32 x,i32 y,i32 z){i32 a=both(x,y);return both(z,y);}
i32 branch(bool run,i32 x,i32 y){if(run){i32 a=both(x,y);}return both(x,y);}
i32 write(i32 x,i32 y){i32 a=both(x,y);x= -1;return both(x,y);}
i32 weak(i32 x,i32 y) #requires(x>=0 || y>=0){return y;}
i32 choice(i32 x,i32 y){i32 a=weak(x,y);return both(x,y);}
u64 ordered(i32 x,i32 y){if(y<x){return 0;}return cast<u64>(y-x);}
u64 wrong(i32 x,i32 y){if(y<x){return 0;}return cast<u64>(x-y);}
u64 revised(i32 x,i32 y){if(y<x){return 0;}y=0;return cast<u64>(y-x);}
i32 division(i32 x,i32 y){if(y<x){return 0;}return 5/(y-x);}
i32 strict(i32 x,i32 y){if(y<=x){return 0;}return 5/(y-x);}
i32 triple(i32 x){return -(-(-x));}
i8 narrow(i16 x){return -cast<i8>(-x);}
"""
    path.write_text(source)

    def rows(data, fn):
        return [g for g in data["obligations"] if g["function"] == fn]

    for flags, mode in (((), "guarded"), (("--strict",), "blocked")):
        results = compare(path, *flags, status=int(bool(flags)))
        for data in results:
            for fn in ("same", "reversed"):
                entry, addition, next_call = rows(data, fn)
                assert entry["enforcement"] == addition["enforcement"] == mode
                assert next_call["status"] == "proved"
                graph = data["inventory"]["formulas"]
                facts = checks.chain(graph, graph["roots"][next_call["id"]-1])
                assert any(f["role"] == "callee-requires" and f["source"]["start"] == entry["start"]
                           and f["basis"] == entry["clause"] for f in facts)
            for fn in ("opposite", "other", "branch", "write", "choice", "wrong", "revised", "narrow"):
                assert rows(data, fn)[-1]["enforcement"] == mode, fn
            assert [g["status"] for g in rows(data, "ordered")] == ["unknown", "proved"]
            assert rows(data, "division")[1]["enforcement"] == mode
            assert rows(data, "strict")[1]["status"] == "proved"
            assert [g["status"] for g in rows(data, "triple")] == ["unknown", "proved", "proved"]
    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not data["proved"] and not data["refuted"]

    for call in ("same -1 0", "same 2147483647 0", "opposite 0 0", "other 1 1 -1",
                 "branch false -1 1", "write 1 1", "choice 1 -1", "wrong 1 2", "ordered -2147483648 1",
                 "revised 1 2", "division 1 1", "triple -2147483648", "narrow 128"):
        runs = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True, timeout=15)
                for cc in (cli, zero)]
        assert all(r.returncode == 101 for r in runs) and runs[0].stderr == runs[1].stderr, call
        trap = re.fullmatch(rb"(T0001|T0002|T0004|T0009) at \[(\d+),(\d+)\)", runs[0].stderr.strip())
        assert trap, call
        for data in results:
            spans = [g["clause"] if trap[1] == b"T0004" and g["kind"] == "requires" else g
                     for g in rows(data, call.split()[0]) if g["enforcement"] == "blocked"]
            assert any((s["start"], s["end"]) == (int(trap[2]), int(trap[3])) for s in spans), call

    for expr, code, fn, site in (("same(-1,1)", b"T0004", "both", "#requires(x>=0 && y>=0)"),
                                 ("triple(-2147483648)", b"T0001", "triple", "-x")):
        start = source.index(site, source.index("i32 " + fn + "("))
        result = traps(source + "i32 main(){return " + expr + ";}", code)
        assert result.strip() == code + f" at [{start},{start+len(site)})".encode()


def returned_guards(path, compare, cli, zero, traps):
    source = """module costs;
i32 both(i32 x,i32 y) #requires(x>=0 && y>=0){return x;}
i32 kept(i32 x,i32 y){i32 a=both(x+3,y);return both(x+4,y);}
i32 same(i32 x,i32 y){i32 a=both(x+3,y);return both(3+x,y);}
i32 earlier(i32 x,i32 y){i32 a=both(x+3,y);return both(x+2,y);}
i32 less(i32 x,i32 y){i32 a=both(x+3,y);return both(x,y);}
i32 skip(i32 x,i32 y,bool run){if(run){i32 a=both(x+3,y);}return both(x+4,y);}
i32 stale(i32 x,i32 y,i32 z){i32 a=both(x+3,y);x=z;return both(x+4,y);}
i32 staleY(i32 x,i32 y,i32 z){i32 a=both(x+3,y);y=z;return both(x+4,y);}
i32 short(i32 x,i32 y,bool run){if(run && both(x+3,y)>0){return 0;}return both(x+4,y);}
i32 weak(i32 x,i32 y) #requires(x>=0 || y>=0){return x;}
i32 disj(i32 x,i32 y){i32 a=weak(x+3,y);return both(x+4,y);}
i64 low(u64 u){return -1-cast<i64>(u);}
i64 lift(u64 u,i64 n){if(n<1){return 0;}return low(u)+n;}
i64 wrong(u64 u,i64 n){if(n< -1){return 0;}return low(u)+n;}
i64 bare(u64 u,i64 n,bool run){if(n<1){return 0;}if(run){i64 a=low(u);}return cast<i64>(u)+n;}
i64 newval(u64 u,u64 v,i64 n){if(n<1){return 0;}i64 a=low(u);return cast<i64>(v)+n;}
"""
    path.write_text(source)

    def rows(data, fn):
        return [g for g in data["obligations"] if g["function"] == fn]

    for flags, mode in (((), "guarded"), (("--strict",), "blocked")):
        results = compare(path, *flags, status=int(bool(flags)))
        for data in results:
            graph = data["inventory"]["formulas"]
            for fn in ("kept", "same"):
                first, entry, second, later = rows(data, fn)
                assert first["enforcement"] == entry["enforcement"] == mode
                assert later["status"] == "proved"
                if fn == "kept":
                    assert second["enforcement"] == mode
                facts = checks.chain(graph, graph["roots"][later["id"]-1])
                assert any(f["role"] == "callee-requires" and f["source"]["start"] == entry["start"]
                           and f["basis"] == entry["clause"] for f in facts)
            for fn in ("earlier", "less", "skip", "stale", "staleY", "short", "disj", "wrong", "bare", "newval"):
                assert rows(data, fn)[-1]["enforcement"] == mode, fn
            cast, inner, total = rows(data, "lift")
            assert cast["enforcement"] == mode and total["status"] == "proved"
            facts = checks.chain(graph, graph["roots"][total["id"]-1])
            guards = {(f["basis"]["start"], f["basis"]["end"]) for f in facts if f["role"] == "guard"}
            assert all((g["start"], g["end"]) in guards for g in (cast, inner))
            for fn in ("bare", "newval"):
                assert rows(data, fn)[-2]["enforcement"] == mode
    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not data["proved"] and not data["refuted"]

    for call in ("kept -4 0", "kept 2147483644 0", "earlier -3 0", "less -1 0",
                 "skip -5 0 false", "stale 1 1 -5", "staleY 1 1 -1", "short -5 1 false",
                 "disj 0 -1", "lift 9223372036854775808 1", "wrong 9223372036854775807 -1",
                 "bare 9223372036854775808 1 false", "newval 0 9223372036854775808 1"):
        runs = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True, timeout=15)
                for cc in (cli, zero)]
        assert all(r.returncode == 101 for r in runs) and runs[0].stderr == runs[1].stderr, call
        trap = re.fullmatch(rb"(T0001|T0002|T0004|T0009) at \[(\d+),(\d+)\)", runs[0].stderr.strip())
        assert trap, call
        for data in results:
            spans = [g["clause"] if trap[1] == b"T0004" and g["kind"] == "requires" else g
                     for g in rows(data, call.split()[0]) if g["enforcement"] == "blocked"]
            assert any((s["start"], s["end"]) == (int(trap[2]), int(trap[3])) for s in spans), call

    for expr, code, site in (("kept(-4,0)", b"T0004", "#requires(x>=0 && y>=0)"),
                             ("kept(2147483644,0)", b"T0001", "x+4"),
                             ("cast<i32>(lift(9223372036854775808,1))", b"T0009", "cast<i64>(u)")):
        start = source.index(site)
        result = traps(source + "i32 main(){return " + expr + ";}", code)
        assert result.strip() == code + f" at [{start},{start+len(site)})".encode()


def extra_bounds(path, compare, cli, zero, traps):
    source = """module extra;
i32 matched(i32 x,i32 y,i32 z){i32 d=y-z;if(x+d>500){return 0;}return x+d+1;}
i32 different(i32 x,i32 y,i32 z){i32 d=y-z;if(x+d>500){return 0;}return x+z+1;}
i32 weaker(i32 x,i32 y,i32 z){i32 d=y-z;if(x+d>2147483647){return 0;}return x+d+1;}
i32 reverse(i32 x,i32 y,i32 z){i32 d=y-z;if(x+d<= -2147483647){return 0;}return x+d-2;}
i32 weaklow(i32 x,i32 y,i32 z){i32 d=y-z;if(x+d< -2147483647){return 0;}return x+d-2;}
i32 negative(i32 x){i32 a=x-1;return -x;}
i32 raised(i32 x){i32 a=x+1;return -x;}
i8 width(i8 x){i32 a=cast<i32>(x)-1;return -x;}
i8 magnitude(i8 x){return cast<i8>(cast<u8>(-x)+1);}
u8 safe(i8 x){return cast<u8>(-x)+1;}
u64 wider(i64 x){return cast<u64>(-(x+1))+1;}
u8 outside(i16 x){return cast<u8>(-x)+1;}
i64 quo(i64 x,i32 y){if(x<cast<i64>(y)){return 0;}return x/cast<i64>(y);}
i64 neg(i64 x,i32 y){if(x>cast<i64>(y)){return 0;}return x/cast<i64>(y);}
i64 sum(i64 x,i64 y){return (x+1)%y;}
i64 minus(i64 x,i64 y){return (x-1)%y;}
u64 scale(u64 x,i32 y){if(x>cast<u64>(y)){return 0;}return 2*x;}
u64 over(u64 x,i32 y){if(x<cast<u64>(y)){return 0;}return 2*x;}
u8 next(u8 x,u8 y,u8 z){u8 d=x-y;if(z<=d){return 0;}return d+1;}
u8 equal(u8 x,u8 y,u8 z){u8 d=x-y;if(z<d){return 0;}return d+1;}
u8 reload(u8 x,u8 y,u8 z){u8 d=x-y;if(z<=d){return 0;}d=x;return d+1;}
u64 order(u64 x,u64 y,u64 k){if(x==0||x>y){return 0;}return k%y;}
u64 unproven(u64 x,u64 y,u64 k){if(x==0||y>x){return 0;}return k%y;}
u64 each(u64 x,u64 y,u64 k){return k%(x/y+1);}
i64 signed(i64 x,i64 y,i64 k){return k%(x/y+1);}
"""
    # The first relation walk runs out of work before the outer
    # comparison. The second needs to check both ends of the sum.
    for fn, upper in (("deep", 4), ("loose", 2147483647)):
        source += f"i32 {fn}(i32 n,i32 i,i32 z){{if(n<2||n>{upper}||i>=n||i<0){{return 0;}}"
        source += "".join(f"if(z=={j}){{return 0;}}" for j in range(16))
        source += "return n+i;}\n"
    path.write_text(source)

    def rows(data, fn):
        return [g for g in data["obligations"] if g["function"] == fn]

    for flags, mode in (((), "guarded"), (("--strict",), "blocked")):
        results = compare(path, *flags, status=int(bool(flags)))
        for data in results:
            for fn in ("matched", "reverse", "negative", "safe", "wider", "quo", "sum", "scale", "next", "order", "each", "deep"):
                assert rows(data, fn)[-1]["status"] == "proved", fn
            for fn in ("different", "weaker", "weaklow", "raised", "width", "magnitude", "outside",
                       "neg", "minus", "over", "equal", "reload", "unproven", "loose"):
                assert rows(data, fn)[-1]["enforcement"] == mode, fn
            for fn in ("matched", "reverse", "negative", "sum", "each", "scale", "next", "safe", "wider"):
                assert rows(data, fn)[0]["enforcement"] == mode, fn
            assert rows(data, "signed")[-2]["enforcement"] == mode
            assert rows(data, "magnitude")[-2]["status"] == "proved"
            assert rows(data, "each")[1]["enforcement"] == mode
            assert rows(data, "safe")[1]["enforcement"] == mode
    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not data["proved"] and not data["refuted"]

    cases = {b"T0001": ("loose 2147483647 2 20", "matched 2147483647 1 0", "different 0 2147483647 2147483647",
                        "weaker 2147483647 0 0", "weaklow -2147483647 0 0", "negative -2147483648",
                        "raised -2147483648", "width -128", "safe -128", "wider 9223372036854775807",
                        "outside -255", "neg -9223372036854775808 -1", "sum 9223372036854775807 1",
                        "minus -9223372036854775807 -1", "over 18446744073709551615 1",
                        "next 0 1 0", "equal 255 0 255", "reload 255 1 255", "each 18446744073709551615 1 0"),
             b"T0002": ("quo 0 0", "sum 1 0", "unproven 1 0 4", "each 1 0 1", "signed -1 1 1"),
             b"T0009": ("scale 0 -1", "safe 1", "magnitude -127")}
    for code, calls in cases.items():
        for call in calls:
            runs = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True,
                                   timeout=15) for cc in (cli, zero)]
            assert all(r.returncode == 101 for r in runs) and runs[0].stderr == runs[1].stderr, call
            site = re.fullmatch(code + rb" at \[(\d+),(\d+)\)", runs[0].stderr.strip())
            assert site, call
            for data in results:
                assert any(g["enforcement"] == "blocked" and (g["start"], g["end"]) == tuple(map(int, site.groups()))
                           for g in rows(data, call.split()[0])), call

    for expr, fn, site, code in (("negative(-2147483648)", "negative", "x-1", b"T0001"),
                             ("cast<i32>(safe(1))", "safe", "cast<u8>(-x)", b"T0009"),
                             ("cast<i32>(each(1,0,0))", "each", "x/y", b"T0002")):
        start = source.index(site, source.index(" " + fn + "("))
        result = traps(source + "i32 main(){return " + expr + ";}", code)
        assert result.strip() == code + f" at [{start},{start+len(site)})".encode()


def signed_steps(path, compare, cli, zero, traps):
    source = """module relations;
i32 moved(i32 x,i32 y,i32 z,i32 w,i32 end){if(w<=0||x<=w||y<=x||end<=y){return 0;}return x+(z-end);}
i32 later(i32 x,i32 y,i32 z,i32 w,i32 end){if(w<=0||x<=w||y<=x||end<=y){return 0;}return y+(z-end);}
i32 missing(i32 x,i32 y,i32 z,i32 w,i32 end){if(x<=w||y<=x||end<=y){return 0;}return x+(z-end);}
i32 large(i32 x,i32 y,i32 z,i32 w,i32 end){if(w<=0||x<=w||y<=x||end>=y){return 0;}return y+(z-end);}
i32 diff(i32 a,i32 b,i32 c){if(b>=2 && b<=a-c){return a-b;}return 0;}
i32 flip(i32 a,i32 b,i32 c){if(b>=2 && b>=a-c){return a-b;}return 0;}
i32 unbounded(i32 a,i32 b,i32 c){if(b<=a-c){return a-b;}return 0;}
i32 step(i32 x,i32 y,i32 z){i32 n=y+z;if(n>=2*y||x>n){return 0;}return x+1;}
i32 equal(i32 x,i32 y,i32 z){i32 n=y+z;if(n>z||x>n){return 0;}return x+1;}
i32 guard(i32 i,i32 n){i32 a=n+2;if(i<n){return i+2;}return 0;}
i32 weak(i32 i,i32 n){i32 a=n+1;if(i<=n){return i+2;}return 0;}
i32 stale(i32 i,i32 n,i32 z){i32 a=n+2;n=z;if(i<n){return i+2;}return 0;}
i32 scaled(i32 n){i32 a=704+4*n;return 4*(n+1);}
i32 edge(i32 n){i32 a=3+4*n;return 4*(n+1);}
i32 earlier(i32 n){i32 a=704+4*n;return 4*(n-1);}
i32 mismatch(i32 n){i32 a=704+4*n;return 5*(n+1);}
"""
    path.write_text(source)

    def rows(data, fn):
        return [g for g in data["obligations"] if g["function"] == fn]

    for flags, mode in (((), "guarded"), (("--strict",), "blocked")):
        results = compare(path, *flags, status=int(bool(flags)))
        for data in results:
            for fn in ("moved", "later", "diff", "step", "guard", "scaled"):
                checks = rows(data, fn)
                assert checks[0]["enforcement"] == mode and checks[-1]["status"] == "proved", fn
            for fn in ("missing", "large", "flip", "unbounded", "equal", "weak", "stale",
                       "edge", "earlier", "mismatch"):
                assert rows(data, fn)[-1]["enforcement"] == mode, fn
    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not data["proved"] and not data["refuted"]

    for call in ("moved 2 3 -2147483648 1 4", "missing -1 0 -2147483647 -2 1",
                 "large 2 3 2147483647 1 0", "diff -2147483648 2 1", "flip -2147483648 2 0",
                 "unbounded 2147483647 -1 0", "step 0 2147483647 0", "equal 2147483647 0 2147483647",
                 "guard 0 2147483647", "weak 2147483646 2147483646", "stale 2147483646 0 2147483647",
                 "scaled 536870911", "edge 536870911", "earlier -536870912", "mismatch 429496729"):
        runs = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True,
                               timeout=15) for cc in (cli, zero)]
        assert all(r.returncode == 101 for r in runs) and runs[0].stderr == runs[1].stderr, call
        site = re.fullmatch(rb"T0001 at \[(\d+),(\d+)\)", runs[0].stderr.strip())
        assert site, call
        for data in results:
            assert any(g["enforcement"] == "blocked" and (g["start"], g["end"]) == tuple(map(int, site.groups()))
                       for g in rows(data, call.split()[0])), call

    for expr, site in (("scaled(536870911)", "704+4*n"),
                       ("weak(2147483646,2147483646)", "i+2"),
                       ("moved(2,3,-2147483648,1,4)", "z-end")):
        start = source.index(site, source.index(" " + expr.split("(")[0] + "("))
        result = traps(source + "i32 main(){return " + expr + ";}", b"T0001")
        assert result.strip() == f"T0001 at [{start},{start+len(site)})".encode()

    # Exhaust the signed byte range for the scaled index. Every
    # intermediate operation has to be checked in execution order.
    import itertools
    cases = list(itertools.product((2, 3, 5), (1, 2, 3), (0, 2, 3, 5, 7, 15)))
    path.write_text("module stride;\n" + "".join(
        f"i8 f{i}(i8 x){{i8 old={h}+{k}*x;return {k}*(x+{a});}}\n"
        for i, (k, a, h) in enumerate(cases)))
    for n, data in enumerate(compare(path)):
        for i, (k, a, h) in enumerate(cases):
            goals = rows(data, f"f{i}")
            assert len(goals) == 4
            for x in range(-128, 128):
                for g, value in zip(goals, (k*x, h+k*x, x+a, k*(x+a))):
                    if not -128 <= value <= 127:
                        assert g["enforcement"] == "guarded", (g, x)
                        break
            if n == 0 and k*a <= h:
                assert goals[-1]["status"] == "proved", (k, a, h)


def checked_children(path, compare, cli, zero, traps):
    source = """module checked;
i32 before(i32 x,i32 y){if(y<=0){return 0;}return x+y-1;}
i32 stale(i32 x,i32 y){if(y<0){return 0;}return x+y-1;}
i32 norm(i32 x){i32 offset=x-262144;if(offset>=32768){return 0;}return 327680+offset;}
i32 unrelated(i32 x,i32 y){i32 offset=x-262144;if(offset>=32768){return 0;}return 327680+y;}
i32 around(i32 x){i32 p=1-x;return -p;}
i32 below(i32 x){i32 p=x-1;return -p;}
i32 choose(u64 n,i32 count){return cast<i32>(n%cast<u64>(count));}
i8 narrow(u64 n,i32 count){return cast<i8>(n%cast<u64>(count));}
u64 positive(i32 x){if(x<2){return 0;}return cast<u64>((0+x)%2);}
u64 negative(i32 x){if(x>=0){return 0;}return cast<u64>((0+x)%2);}
i64 fold(i64 m,i32 radix){if(radix<2){return 0;}return m/cast<i64>(radix-1);}
i64 zero(i64 m,i32 radix){if(radix<1){return 0;}return m/cast<i64>(radix-1);}
i64 minimum(i64 m,i32 radix){if(radix<0){return 0;}return m/cast<i64>(radix-1);}
i32 bounded(i32 a,i32 n){i32[4] data=[0,1,2,3];if(a<0||a>=n||n>4){return 0;}return data[cast<usize>(a)];}
i32 weak(i32 a,i32 n){i32[4] data=[0,1,2,3];if(a<0||a>n||n>4){return 0;}return data[cast<usize>(a)];}
i32 changed(i32 a,i32 n,i32 y){i32[4] data=[0,1,2,3];if(a<0||a>=n||n>4){return 0;}a=y;return data[cast<usize>(a)];}
i32 wrong(i32 a,i32 n){i32[3] data=[0,1,2];if(a<0||a>=n||n>4){return 0;}return data[cast<usize>(a)];}
i32 limit(){return 0;}
void impossible(){i32 i=0;while(i<limit()){auto n=2+i*2;i=i+1;}}
void impossibleEq(){i32 i=1;while(i<=limit()){auto n=80+32*i;i=i+1;}}
i64 largeOffset(i64 x,i64 y){if(y<=0){return 0;}return x+y-1;}
"""
    path.write_text(source)

    def rows(data, fn):
        return [g for g in data["obligations"] if g["function"] == fn]

    for flags, mode in (((), "guarded"), (("--strict",), "blocked")):
        results = compare(path, *flags, status=int(bool(flags)))
        for data in results:
            for fn in ("before", "norm", "around"):
                first, second = rows(data, fn)
                assert first["enforcement"] == mode and second["status"] == "proved", fn
            for fn in ("positive", "fold", "bounded"):
                assert rows(data, fn) and all(g["status"] == "proved" for g in rows(data, fn)), fn
            for fn in ("stale", "unrelated", "below", "narrow", "negative", "minimum", "weak", "changed", "wrong"):
                assert rows(data, fn)[-1]["enforcement"] == mode, fn
            assert rows(data, "zero")[-2]["enforcement"] == mode
            assert rows(data, "choose")[0]["enforcement"] == rows(data, "choose")[1]["enforcement"] == mode
        assert rows(results[0], "choose")[-1]["status"] == "proved"
        # The entered loop contradicts induction. Intersecting its
        # source-only interval with the product's checked range would
        # incorrectly justify a second, vacuous proof.
        for fn in ("impossible", "impossibleEq"):
            assert [g["status"] for g in rows(results[0], fn)] == ["unknown", "unknown", "proved"]
    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not data["proved"] and not data["refuted"]

    cases = {b"T0001": ("before 2147483647 1", "stale -2147483648 0", "norm -2147483648",
                        "unrelated 262144 2147483647", "below -2147483647",
                        "minimum -9223372036854775808 0", "largeOffset 9223372036854775807 1"),
             b"T0002": ("choose 4 0", "zero 4 1"),
             b"T0006": ("weak 4 4", "wrong 3 4", "changed 0 4 4"),
             b"T0009": ("negative -1", "choose 4 -1", "narrow 128 129", "changed 0 4 -1")}
    for code, calls in cases.items():
        for call in calls:
            runs = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True,
                                   timeout=15) for cc in (cli, zero)]
            assert all(r.returncode == 101 for r in runs) and runs[0].stderr == runs[1].stderr, call
            site = re.fullmatch(code + rb" at \[(\d+),(\d+)\)", runs[0].stderr.strip())
            assert site, call
            for data in results:
                assert any(g["enforcement"] == "blocked" and (g["start"], g["end"]) == tuple(map(int, site.groups()))
                           for g in rows(data, call.split()[0])), call

    for expr, site, code in (("norm(-2147483648)", "x-262144", b"T0001"),
                             ("wrong(3,4)", "data[cast<usize>(a)]", b"T0006"),
                             ("choose(4,0)", "n%cast<u64>(count)", b"T0002")):
        start = source.index(site, source.index(" " + expr.split("(")[0] + "("))
        result = traps(source + "i32 main(){return " + expr + ";}", code)
        assert result.strip() == code + f" at [{start},{start+len(site)})".encode()


def signed_paths(path, compare, cli, zero, traps):
    source = """module selected;
i32 scaled(i32 x,i32 end){if(x>=end/8){return 0;}return x+2;}
i32 cut(i32 x,i32 end){if(x>=end/8){return 0;}return x+1879048193;}
i32 extra(i32 x,i32 end){if(x>=end/8){return 0;}return x+1879048194;}
i32 weak(i32 x,i32 end){if(x>end/8){return 0;}return x+1879048193;}
i32 guard(bool b,i32 x,i32 y){if(b&&x+3<y){return x+4;}return 0;}
i32 fail(bool b,i32 x,i32 y){if(b||x+3<y){return x+4;}return 0;}
i32 equal(bool b,i32 x,i32 y){if(b&&x+3<=y){return x+4;}return 0;}
i32 prior(bool b,i32 x,i32 y){if(!b||y!=x+35){return 0;}return x+15;}
i32 stale(bool b,i32 x,i32 y){if(!b||y!=x+35){return 0;}x=y;return x+15;}
i32 lower(bool b,i32 x,i32 y){if(b&&y<x-3){return x-4;}return 0;}
i32 lowError(bool b,i32 x,i32 y){if(b&&y<=x-3){return x-4;}return 0;}
i32 widened(bool b,i32 x,i64 y){if(b&&cast<i64>(x+3)<y){return x+4;}return 0;}
i32 mid(i32 x,i32 y){return x+(y-x)/2;}
i32 next(i32 x,i32 y){if(x>=y){return 0;}return x+(y-x)/2+1;}
i32 same(i32 x,i32 y){if(x>y){return 0;}return x+(y-x)/2+1;}
i32 divOne(i32 x,i32 y){if(x>=y){return 0;}return x+(y-x)/1+1;}
i32 changed(i32 x,i32 y,i32 z){return z+(y-x)/2;}
i32 minus(i32 x,i32 y){return x+(y-x)/ -2;}
i32 flip(i64 x){return -1-cast<i32>(x);}
i32 flipGuard(i32 x,i32 y){return -1-(x-y);}
i32 crop(i32 x){return -2-x;}
"""
    path.write_text(source)

    def rows(data, fn):
        return [g for g in data["obligations"] if g["function"] == fn]

    for flags, mode in (((), "guarded"), (("--strict",), "blocked")):
        results = compare(path, *flags, status=int(bool(flags)))
        for data in results:
            for fn in ("guard", "prior", "lower", "next", "flip", "flipGuard"):
                goals = rows(data, fn)
                assert goals[0]["enforcement"] == mode and goals[-1]["status"] == "proved", fn
            for fn in ("extra", "weak", "fail", "equal", "stale", "lowError", "widened", "same",
                       "divOne", "changed", "minus", "crop"):
                assert rows(data, fn)[-1]["enforcement"] == mode, fn
        # The bootstrap lacks signed quotient endpoint propagation
        # through a variable order and unordered midpoint bounds.
        for fn in ("scaled", "cut", "mid"):
            assert rows(results[0], fn)[-1]["status"] == "proved", fn
    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not data["proved"] and not data["refuted"]

    for call in ("extra 268435454 2147483647", "weak 268435455 2147483647",
                 "fail true 2147483647 0", "equal true 2147483644 2147483647",
                 "stale true 2147483612 2147483647", "lowError true -2147483645 -2147483648",
                 "widened true 2147483644 2147483648", "mid -2147483648 2147483647",
                 "same 2147483647 2147483647", "divOne 2147483646 2147483647",
                 "changed 0 2 2147483647", "minus 2147483647 2147483645", "crop 2147483647"):
        runs = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True,
                               timeout=15) for cc in (cli, zero)]
        assert all(r.returncode == 101 for r in runs) and runs[0].stderr == runs[1].stderr, call
        site = re.fullmatch(rb"T0001 at \[(\d+),(\d+)\)", runs[0].stderr.strip())
        assert site, call
        for data in results:
            assert any(g["enforcement"] == "blocked" and (g["start"], g["end"]) == tuple(map(int, site.groups()))
                       for g in rows(data, call.split()[0])), call

    for expr, site in (("mid(-2147483648,2147483647)", "y-x"), ("extra(268435454,2147483647)", "x+1879048194"),
                       ("divOne(2147483646,2147483647)", "x+(y-x)/1+1")):
        start = source.index(site)
        result = traps(source + "i32 main(){return " + expr + ";}", b"T0001")
        assert result.strip() == f"T0001 at [{start},{start+len(site)})".encode()

    # Exhaust signed byte endpoints. Truncate toward zero in both
    # directions. The first failing operation must still be guarded.
    path.write_text("module midpoint;\n" + "".join(
        f"i8 f{d}(i8 x,i8 y){{return x+(y-x)/{d};}}\n"
        f"i8 g{d}(i8 x,i8 y){{if(x>=y){{return 0;}}return x+(y-x)/{d}+1;}}\n"
        for d in (1,2,3,127)))
    direct, _ = compare(path)
    for d in (1,2,3,127):
        mid = rows(direct, f"f{d}")
        step = rows(direct, f"g{d}")
        assert mid[-1]["status"] == "proved" and step[-2]["status"] == "proved"
        assert (step[-1]["status"] == "proved") == (d >= 2)
        for x in range(-128,128):
            for y in range(-128,128):
                gap = y-x
                if not -128 <= gap <= 127:
                    assert mid[0]["enforcement"] == step[0]["enforcement"] == "guarded"
                    continue
                v = x + (abs(gap)//d if gap>=0 else -(abs(gap)//d))
                assert -128 <= v <= 127
                if gap>0 and v==127:
                    assert step[-1]["enforcement"] == "guarded"


def unsigned_paths(path, compare, cli, zero, traps):
    source = """module bounds;
u64 span(u64 hi,u64 lo,u64 v){if(v<=lo||hi<=v){return 0;}return v-lo;}
u64 spanHigh(u64 hi,u64 lo,u64 v){if(v<=lo||hi<=v){return 0;}return hi-v;}
u64 inside(u64 hi,u64 lo,u64 v){if(lo<=v&&v<=hi){return v-lo;}return 0;}
u64 either(u64 hi,u64 lo,u64 v){if(lo<=v||v<=hi){return v-lo;}return 0;}
u64 wrong(u64 hi,u64 lo,u64 v){if(v<=lo||hi<=v){return 0;}return lo-v;}
u64 change(u64 hi,u64 lo,u64 v){if(v<=lo||hi<=v){return 0;}lo=hi;return v-lo;}
u64 upper(u64 a){if(a>=9223372036854775808){return a-9223372036854775808;}return 0;}
u64 weak(u64 a){if(a>=9223372036854775808){return a-9223372036854775809;}return 0;}
u64 next(i32 n){u64 a=cast<u64>(n);if(n>0){return a-1;}return 0;}
u64 zero(i32 n){u64 a=cast<u64>(n);if(n>=0){return a-1;}return 0;}
u64 room(u64 n,u64 a,u64 b){if(n-a<b){return 0;}return a+b;}
u64 lowRoom(u64 n,u64 a,u64 b){if(n-a<b){return 0;}return a+b+1;}
u64 reflect(i32 x){return 18446744073709551615-cast<u64>(x-48);}
u64 even(u64 x){return x*2+1;}
u64 edge(u64 x){return 3+4*x;}
u64 beyond(u64 x){return x*2+2;}
u8 badSize(u8 x){return cast<u8>(cast<u16>(x)*2+2);}
u8 odd(u8 x){return x*3+1;}
u8 mixed(u8 x){return x*12+3;}
u8 extra(u8 x){return x*12+4;}
"""
    path.write_text(source)

    def rows(data, fn):
        return [g for g in data["obligations"] if g["function"] == fn]

    for flags, mode in (((), "guarded"), (("--strict",), "blocked")):
        results = compare(path, *flags, status=int(bool(flags)))
        for data in results:
            for fn in ("span", "spanHigh", "inside", "upper", "next", "room", "reflect", "even", "edge", "mixed"):
                assert rows(data, fn)[-1]["status"] == "proved", fn
            for fn in ("even", "edge", "mixed", "room", "next"):
                assert rows(data, fn)[0]["enforcement"] == mode, fn
            for fn in ("either", "wrong", "change", "weak", "zero", "lowRoom", "beyond", "badSize", "odd", "extra"):
                assert rows(data, fn)[-1]["enforcement"] == mode, fn
    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not data["proved"] and not data["refuted"]

    for call in ("either 3 2 1", "wrong 3 1 2", "change 3 1 2", "weak 9223372036854775808", "zero 0",
                 "lowRoom 18446744073709551615 1 18446744073709551614", "even 9223372036854775808",
                 "beyond 9223372036854775807", "odd 85", "extra 21", "badSize 127"):
        runs = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True,
                               timeout=15) for cc in (cli, zero)]
        assert all(r.returncode == 101 for r in runs) and runs[0].stderr == runs[1].stderr, call
        code = b"T0009" if call.startswith("badSize ") else b"T0001"
        site = re.fullmatch(code + rb" at \[(\d+),(\d+)\)", runs[0].stderr.strip())
        assert site, call
        for data in results:
            assert any(g["enforcement"] == "blocked" and (g["start"], g["end"]) == tuple(map(int, site.groups()))
                       for g in rows(data, call.split()[0])), call

    for expr, site in (("even(9223372036854775808)", "x*2"), ("extra(21)", "x*12+4")):
        start = source.index(site)
        result = traps(source + "i32 main(){return cast<i32>(" + expr + ");}", b"T0001")
        assert result.strip() == f"T0001 at [{start},{start+len(site)})".encode()

    # If k*x passed, the highest possible product is 255-255%k.
    # Check each side of this boundary and keep the original product guard.
    factors = (1,2,3,4,5,6,7,8,9,12,16,31,63,64,127,128,254,255)
    cases = [(k, 255%k + extra) for k in factors for extra in (0,1)]
    path.write_text("module residue;\n" + "".join(
        f"u8 f{i}(u8 x){{return x*{k}+{d};}}\n" for i,(k,d) in enumerate(cases)))
    for data in compare(path):
        for i,(k,d) in enumerate(cases):
            product, offset = rows(data, f"f{i}")
            for x in range(256):
                if k*x>255:
                    assert product["enforcement"] == "guarded", (x,k,d)
                elif k*x+d>255:
                    assert offset["enforcement"] == "guarded", (x,k,d)
            if d<=255%k:
                assert offset["status"] == "proved", (k,d)


def guarded_intervals(path, compare, cli, zero, traps):
    source = """module interval;
i32 rowIndex(i32 x){if(x<512||8704<=x){return 0;}return 270336+2*(x-512);}
i32 byteIndex(i32 x){if(512<=x&&x<8704){return 270336+2*(x-512);}return 0;}
i32 offset(i32 x,i32 y){return 704+4*(3*x+y)+3;}
i32 under(i32 x,i32 y){return -701+4*(3*x-y)-3;}
i32 overflow(i32 x,i32 y){return 704+4*(3*x+y)+4;}
i32 negative(i32 x,i32 y){return -701+4*(3*x-y)-4;}
i32 coprime(i32 x,i32 y){return 704+4*x+3*y+1;}
i32 low(i32 x){if(x< -1073741824 || x>=1073741824){return 0;}return x*2;}
i32 weak(i32 x){if(x<= -1073741824 || x>1073741824){return 0;}return x*2;}
i32 tooLow(i32 x){if(x< -1073741825 || x>=1073741824){return 0;}return x*2;}
i32 weakOr(i32 x){if(512<=x || x<8704){return 270336+2*(x-512);}return 0;}
i32 skipped(i32 x,bool run){if(run){if(x<512||x>=8704){return 0;}}return 270336+2*(x-512);}
i32 stale(i32 x,i32 y){if(x<512||x>=8704){return 0;}x=y;return 270336+2*(x-512);}
i32 half(i32 x,i32 y){if(x>=y||y>1073741824||x< -1073741824){return 0;}return 2*x;}
i32 weakLink(i32 x,i32 y){if(x>y||y>1073741824||x< -1073741824){return 0;}return 2*x;}
i32 opposite(i32 x,i32 y){if(x<=y||y< -1073741825||x>=1073741824){return 0;}return 2*x;}
i32 unsafe(i32 x,i32 y){if(x<y||y< -1073741825||x>=1073741824){return 0;}return 2*x;}
i32 linked(i32 i,i32 end){if(i<0 || i>=end || end>8){return 0;}return 100+2*i;}
i32 badLink(i32 i,i32 end,i32 fresh){if(end>8){return 0;}end=fresh;if(i<0 || i>=end){return 0;}return 100+2*i;}
i32 inverse(i32 x){if(x>= -1073741823&&x<=1073741824){return x*(-2);}return 0;}
i32 below(i32 x){if(x>= -1073741824&&x<=1073741824){return x*(-2);}return 0;}
i8 narrow(i64 x,i64 d){return cast<i8>(x/d%128);}
i8 large(i64 x,i64 d){return cast<i8>(x/d% -129);}
i8 badWidth(i64 x,i64 d){return cast<i8>(x/d% -4294967296);}
i8 minWidth(i64 x,i64 d){return cast<i8>(x/d% -9223372036854775808);}
i8 one(i64 x){return cast<i8>(x% -1);}
u8 neg(i64 x){return cast<u8>(x% -128);}
i32 hiword(i64 x){if(x<0||x>4294967295){return 0;}return cast<i32>(x/65536);}
i8 sbyte(i64 x){if(x< -1289||x>1279){return 0;}return cast<i8>(x/10);}
i8 high(i64 x){if(x< -1289||x>1280){return 0;}return cast<i8>(x/10);}
i8 lower(i64 x){if(x< -1290||x>1279){return 0;}return cast<i8>(x/10);}
i8 replace(i64 x,i64 y){if(x< -1289||x>1279){return 0;}x=y;return cast<i8>(x/10);}
i8 negativeQuot(i64 x){if(x< -1289||x>1279){return 0;}return cast<i8>(x/ -10);}
usize matrix(usize i,u8 d,usize j){usize dim=cast<usize>(d);if(i>=dim||j>=dim){return 0;}return 2+i*dim+j;}
usize staleDim(usize i,u8 d,usize other){usize dim=cast<usize>(d);if(i>=dim){return 0;}dim=other;return 2+i*dim;}
usize staleI(usize i,u8 d,usize other){usize dim=cast<usize>(d);if(i>=dim){return 0;}i=other;return 2+i*dim;}
usize wideDim(usize i,usize dim){if(i>=dim){return 0;}return 2+i*dim;}
usize weakDim(usize i,u8 d,bool run){usize dim=cast<usize>(d);if(run&&i>=dim){return 0;}return 2+i*dim;}
u8 byteStep(usize i,u8 d){if(i>=cast<usize>(d)){return 0;}return cast<u8>(i+1);}
u8 weakStep(usize i,u8 d){if(i>cast<usize>(d)){return 0;}return cast<u8>(i+1);}
i8 signed(i64 x,i64 d){return cast<i8>(x/d% -128);}
i8 trap(i64 x,i64 d){return cast<i8>(x/d%129);}
u64 wide(u64 x){if(x>=9223372036854775808){return 0;}return x*2;}
u64 wideBad(u64 x){if(x>9223372036854775808){return 0;}return x*2;}
"""
    path.write_text(source)

    def rows(data, fn):
        return [g for g in data["obligations"] if g["function"] == fn]

    for flags, mode in (((), "guarded"), (("--strict",), "blocked")):
        results = compare(path, *flags, status=int(bool(flags)))
        for data in results:
            for fn in ("rowIndex", "byteIndex", "low", "inverse", "wide", "half", "opposite"):
                expected = 3 if fn in ("rowIndex", "byteIndex") else 1
                assert [g["status"] for g in rows(data, fn)] == ["proved"] * expected, fn
            for fn in ("under", "offset", "narrow"):
                goals = rows(data, fn)
                assert goals[0]["enforcement"] == mode and goals[-1]["status"] == "proved", fn
            for fn in ("overflow", "negative", "coprime", "weak", "tooLow", "weakOr", "weakLink", "unsafe",
                       "skipped", "stale", "badLink", "below", "trap", "wideBad"):
                assert rows(data, fn)[-1]["enforcement"] == mode, fn
            assert [g["status"] for g in rows(data, "linked")] == ["proved", "proved"]
            assert [g["status"] for g in rows(data, "matrix")] == ["proved"] * 4
            assert [g["status"] for g in rows(data, "byteStep")] == ["proved"] * 3
            for fn in ("staleDim", "staleI", "weakDim", "wideDim", "weakStep"):
                assert rows(data, fn)[-1]["enforcement"] == mode, fn
            for fn in ("signed", "one", "hiword", "sbyte"):
                assert rows(data, fn)[-1]["status"] == "proved", fn
            assert rows(data, "one")[1]["enforcement"] == mode
            for fn in ("large", "badWidth", "minWidth", "neg", "high", "lower", "replace", "negativeQuot"):
                assert rows(data, fn)[-1]["enforcement"] == mode, fn

    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not data["proved"] and not data["refuted"]

    for call in ("overflow 0 536870735", "negative 0 536870736", "coprime 536870735 1",
                 "weakLink 1073741824 1073741824", "unsafe -1073741825 -1073741825",
                 "weak 1073741824", "tooLow -1073741825", "weakOr 1073742336",
                 "skipped 1073742336 false", "stale 512 1073742336", "badLink 1073741824 1 2147483647",
                 "staleDim 2 3 9223372036854775808", "staleI 1 2 9223372036854775808",
                 "weakDim 9223372036854775808 2 false", "wideDim 2 9223372036854775808", "weakStep 255 255",
                 "one -9223372036854775808", "large 128 1", "badWidth 128 1", "minWidth 128 1",
                 "neg -1", "high 1280", "lower -1290", "replace 0 1280", "negativeQuot -1280",
                 "below -1073741824", "trap 128 1", "wideBad 9223372036854775808",
                 "narrow 1 0", "narrow -9223372036854775808 -1"):
        runs = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True,
                               timeout=15) for cc in (cli, zero)]
        assert all(r.returncode == 101 for r in runs) and runs[0].stderr == runs[1].stderr, call
        cast_traps = ("weakStep", "trap", "large", "badWidth", "minWidth", "neg", "high", "lower", "replace", "negativeQuot")
        code = b"T0009" if call.split()[0] in cast_traps else b"T0002" if call == "narrow 1 0" else b"T0001"
        trap = re.fullmatch(code + rb" at \[(\d+),(\d+)\)", runs[0].stderr.strip())
        assert trap, call
        for data in results:
            assert any(g["enforcement"] == "blocked" and (g["start"], g["end"]) == tuple(map(int, trap.groups()))
                       for g in rows(data, call.split()[0])), call

    for expr, site, code in (("overflow(0,536870735)", "704+4*(3*x+y)+4", b"T0001"),
                             ("cast<i32>(narrow(1,0))", "x/d", b"T0002"),
                             ("cast<i32>(one(-9223372036854775808))", "x% -1", b"T0001"),
                             ("cast<i32>(negativeQuot(-1280))", "cast<i8>(x/ -10)", b"T0009"),
                             ("cast<i32>(weakStep(255,255))", "cast<u8>(i+1)", b"T0009"),
                             ("cast<i32>(trap(128,1))", "cast<i8>(x/d%129)", b"T0009")):
        start = source.rindex(site) if "weakStep(" in expr else source.index(site)
        result = traps(source + "i32 main(){return " + expr + ";}", code)
        assert result.strip() == code + f" at [{start},{start+len(site)})".encode()

    # Exhaust both signed byte inputs, accepting the first trap alone.
    # Coefficients include matching, mixed and coprime magnitudes. Both
    # positive and negative offsets can cross a signed endpoint.
    cases = [(a,b,d) for a,b in [(4,12), (-6,4), (-3,-9), (3,-2)] for d in (-3,-1,1,3,4)]
    path.write_text("module lattice;\n" + "".join(
        f"i8 f{i}(i8 x,i8 y){{return x* {a}+y* {b}{d:+d};}}\n" for i,(a,b,d) in enumerate(cases)))
    for data in compare(path):
        for i, (a,b,d) in enumerate(cases):
            goals = rows(data, f"f{i}")
            assert len(goals) == 4
            for x in range(-128,128):
                for y in range(-128,128):
                    for g, v in zip(goals, (a*x, b*y, a*x+b*y, a*x+b*y+d)):
                        if not -128 <= v <= 127:
                            assert g["enforcement"] == "guarded", (g, x, y)
                            break


def guarded_offsets(path, compare, cli, zero, traps):
    # A guard can cross a pure helper boundary in either direction, but
    # needs the same range and operands on every path reaching its use.
    source = """module guards;
i32 sub(i32 x){return x-1;}
i32 next(i32 x){return x-1;}
i32 before(i32 x){i32 first=x-1;return sub(x);}
i32 after(i32 x){i32 first=sub(x);return x-1;}
i32 sibling(i32 x){i32 first=sub(x);return next(x);}
i32 other(i32 x,i32 y){i32 first=sub(x);return next(y);}
i32 branch(bool run,i32 x){if(run){i32 first=sub(x);}return next(x);}
i32 rewrite(i32 x){i32 first=sub(x);x= -2147483648;return next(x);}
i32 borrow(slice_mut<i32> a){i32 first=sub(a[0]);a[0]= -2147483648;return next(a[0]);}
i16 half(i16 x){return x*x;}
i16 mixed(i16 x){i32 first=cast<i32>(x)*cast<i32>(x);return half(x);}
i32 forward(i32 x){return 12*x+7;}
i32 beyond(i32 x){return 12*x+8;}
i32 below(i32 x){return x*12-8;}
i32 under(i32 x){return x*12-9;}
i32 slots(i32 x){return 704+4*x+3;}
i32 danger(i32 x){return 704+4*x+4;}
i32 adjust(i32 x){return (x+7)-6;}
i32 outside(i32 x){return (x+7)-8;}
i32 flipped(i32 x){return 5+(x-7);}
i32 large(i32 x){return 8+(x-7);}
i32 narrowed(i32 x){return cast<i32>(cast<i64>(x)*12+7);}
i64 high(i64 x){return 12*x+7;}
i64 low(i64 x){return 12*x-8;}
i64 topError(i64 x){return 12*x+8;}
i64 baseError(i64 x){return 12*x-9;}
i64 maxFactor(i64 x){return x*4294967295+2147483647;}
i64 tooMuch(i64 x){return x*4294967295+2147483648;}
i64 tooLow(i64 x){return x*4294967295-2147483649;}
i32 offset(i32 x){return x+3;}
i32 inside(i32 x){i32 cap=7+x;return offset(x);}
i32 belowZero(i32 x){i32 cap=x-19;return -3+x;}
i32 exhausted(i32 x){i32 cap=x+2;return offset(x);}
i32 tooFar(i32 x){i32 cap=x-4;return x-5;}
i32 contrary(i32 x){i32 cap=x+7;return x-1;}
i32 skipped(i32 x,bool run){if(run){i32 cap=x+7;}return offset(x);}
i32 mismatched(i32 x){i64 cap=cast<i64>(x)+7;return offset(x);}
i32 disjoint(i32 x,i32 y){i32 cap=x+7;return offset(y);}
i32 stale(i32 x){i32 cap=x+7;x=2147483647;return offset(x);}
i32 switched(i32 x){i32 cap=10-x;return x-12;}
"""
    path.write_text(source)

    def rows(data, fn):
        return [g for g in data["obligations"] if g["function"] == fn]

    for flags, mode in (((), "guarded"), (("--strict",), "blocked")):
        results = compare(path, *flags, status=int(bool(flags)))
        for data in results:
            for fn in ("before", "after", "sibling", "forward", "below", "adjust", "flipped",
                       "high", "low", "inside", "belowZero"):
                first, last = rows(data, fn)
                assert (first["enforcement"], last["status"]) == (mode, "proved"), fn
            assert [g["status"] for g in rows(data, "slots")] == ["unknown", "unknown", "proved"]
            for fn in ("other", "branch", "rewrite", "borrow", "mixed", "beyond", "under", "danger",
                       "outside", "large", "narrowed", "topError", "baseError", "tooMuch", "tooLow",
                       "exhausted", "tooFar", "contrary", "skipped", "mismatched", "disjoint", "stale", "switched"):
                assert rows(data, fn)[-1]["enforcement"] == mode, fn
        # UINT32_MAX is the largest multiplier accepted by the direct
        # residue rule. The bootstrap linearizer has a lower limit.
        assert [g["status"] for g in rows(results[0], "maxFactor")] == ["unknown", "proved"]

    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not data["proved"] and not data["refuted"]

    # Keep the first guard, both signed endpoints and a narrower cast.
    for call in ("before -2147483648", "other 5 -2147483648", "branch false -2147483648", "rewrite 5",
                 "forward 178956971", "beyond 178956970", "under -178956970", "danger 536870735",
                 "outside -2147483648", "large 2147483647", "narrowed 2147483647",
                 "topError 768614336404564650", "baseError -768614336404564650",
                 "tooMuch 2147483648", "tooLow -2147483648",
                 "inside 2147483641", "exhausted 2147483645", "tooFar -2147483644", "contrary -2147483648",
                 "skipped 2147483647 false", "mismatched 2147483647", "disjoint 1 2147483647", "stale 0",
                 "switched -2147483637"):
        fn = call.split()[0]
        runs = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True,
                               timeout=15) for cc in (cli, zero)]
        assert all(r.returncode == 101 for r in runs) and runs[0].stderr == runs[1].stderr, call
        code = b"T0009" if fn == "narrowed" else b"T0001"
        trap = re.fullmatch(code + rb" at \[(\d+),(\d+)\)", runs[0].stderr.strip())
        assert trap, call
        for data in results:
            assert any(g["enforcement"] == "blocked" and (g["start"], g["end"]) == tuple(map(int, trap.groups()))
                       for g in rows(data, fn)), call

    for expr, site in (("forward(178956971)", "12*x"), ("danger(536870735)", "704+4*x+4"),
                       ("cast<i32>(mixed(182))", "x*x"), ("inside(2147483641)", "7+x")):
        start = source.index(site)
        result = traps(source + "i32 main(){return " + expr + ";}", b"T0001")
        assert result.strip() == f"T0001 at [{start},{start+len(site)})".encode()

    # Being representable does not imply a tighter user assertion.
    # At x=536870891, v+3 is exactly INT32_MAX.
    path.write_text("module assertion;i32 f(i32 x){i32 v=80+4*x;#prove(v+3<=2147483646);return v;}")
    for cc in (cli, zero):
        run = subprocess.run([cc, "prove", path, "--json"], capture_output=True, timeout=15)
        assert run.returncode == 1
        diag, = json.loads(run.stdout)["diagnostics"]
        assert diag["code"] == "E0700" and diag["start"] == path.read_bytes().index(b"#prove")

    # Exhaust every input for each i8 expression. A later obligation
    # only needs to hold if the earlier arithmetic actually succeeded.
    import itertools
    factors = (-127, -16, -12, -5, -3, -2, -1, 1, 2, 3, 8, 12, 16, 31, 127)
    cases = list(itertools.product(factors, (-15, -1, 0, 1, 14), (-8, -1, 0, 1, 8)))
    path.write_text("module residue;\n" + "".join(
        f"i8 f{i}(i8 x){{return x* {m}{base:+d}{d:+d};}}\n" for i, (m, base, d) in enumerate(cases)))
    for data in compare(path):
        proved = 0
        for i, (m, base, d) in enumerate(cases):
            goals = rows(data, f"f{i}")
            assert len(goals) == 3
            for x in range(-128, 128):
                for g, v in zip(goals, (m*x, m*x + base, m*x + base + d)):
                    if not -128 <= v <= 127:
                        assert g["enforcement"] == "guarded", (g, x)
                        break
            if d and goals[-1]["status"] == "proved":
                proved += 1
        assert proved >= 100, proved

    # A successful x+a permits x+b for exactly those b between zero
    # and a. Enumerate all i8 inputs to check both directions.
    steps = (-128, -127, -7, -1, 1, 5, 7, 127)
    pairs = list(itertools.product(steps, repeat=2))
    path.write_text("module reuse;\n" + "".join(
        f"i8 f{i}(i8 x){{i8 prior=x+ {a};return x+ {b};}}\n" for i, (a, b) in enumerate(pairs)))
    for data in compare(path):
        for i, (a, b) in enumerate(pairs):
            first, last = rows(data, f"f{i}")
            bad = [x for x in range(-128, 128) if -128 <= x+a <= 127 and not -128 <= x+b <= 127]
            assert first["enforcement"] == "guarded"
            assert (last["status"] == "proved") == (not bad), (a, b, bad[:1], last)


def reachable_arms(path, compare, cli, zero):
    # A by-value enum cannot alias a local. A loop can fall through
    # after a break, a changed condition or a write through a loan.
    # After a branch, only a unique continuing arm supplies its facts.
    path.write_text("""module paths;
enum Phase {First,Last};
i32 zero(){return 0;}
void tick(){auto storage=alloc(1);free(storage);}
void reset(mut i32* p){*p=2;}
i32 choose(Phase phase,i32 t){
 bool active=phase==Phase.Last && zero()==1;
 tick();
 if(active){return t+1;}
 return 0;
}
i32 write(Phase phase,i32 t){
 i32 n=zero();
 if(phase==Phase.Last){n=2;}
 tick();
 if(n==2){return t+1;}
 return 0;
}
i32 loan(Phase phase,i32 t){
 i32 n=zero();
 if(phase==Phase.Last){reset(&mut n);}
 tick();
 if(n==2){return t+1;}
 return 0;
}
i32 first(i32 t){
 i32 i=0;
 while(zero()==0){
  if(zero()==0){return t+1;}
  i=i+1;
 }
 return t+2;
}
i32 leaves(i32 t,bool stop){
 while(zero()==0){
  if(stop){break;}
  return 0;
 }
 return t+1;
}
i32 steps(i32 t){
 i32 i=zero();
 while(i==0){i=1;}
 return t+1;
}
i32 stepLoan(i32 t){
 i32 i=zero();
 while(i==0){reset(&mut i);}
 return t+1;
}
i32 gate(i32 t){
 i32 op=zero();
 if(op==1){op=2;}
 if(op==2){return t+1;}
 return 0;
}
i32 live(i32 t){
 i32 op=zero();
 if(op==0){op=2;}else{op=1;}
 if(op==1){return t+1;}
 return t+2;
}
i32 unknown(bool flip,i32 t){
 i32 op=zero();
 if(flip){op=2;}
 if(op==2){return t+1;}
 return 0;
}
i32 disjoint(i32 s,i32 t){
 if(s<=0 || s>=0){return 0;}
 return t+1;
}
i32 cover(i32 s,i32 t){
 if(s>=0 || s<0 || t+2>0){return 0;}
 return t+1;
}
i32 rewrite(i32 s,i32 t){
 if(s<=0){return 0;}
 s= -1;
 if(s>=0){return 0;}
 return t+1;
}
i32 other(i32 s,i32 x,i32 t){
 if(s<=0 || x>=0){return 0;}
 return t+1;
}
i32 borrowed(i32 s,i32 t){
 if(s>=0){return 0;}
 reset(&mut s);
 if(s<0){return 0;}
 return t+1;
}
i32 checkWrite(i32 t){return write(Phase.Last,t);}
i32 checkLoan(i32 t){return loan(Phase.Last,t);}
i32 one(i32 t,bool arm){
 i32 a=t+9;
 if(arm){
  if(t+4!=0){return 0;}
  a=t+7;
 }else{
  if(t+4!=0 || t+5!=0){return 0;}
 }
 if(a-1!=0 || t+3==0){return 0;}
 return t+11;
}
i32 none(i32 t,bool arm){
 if(t+2!=0){return 0;}
 if(arm){if(t+4!=0){return 0;}}
 else{if(t+5!=0){return 0;}}
 return t+6;
}
i32 right(i32 t,bool arm,i32 x){
 i32 a=t+3;
 if(arm){if(t+4!=0 || t+5!=0){return 0;}}
 else{if(t+6!=0){return 0;}a=t+7;}
 if(a-1!=0){return 0;}
 return x+1;
}
i32 stale(i32 t,bool arm,i32 x){
 i32 a=t+3;
 if(arm){if(t+4!=0 || t+5!=0){return 0;}}
 else{if(t+6!=0){return 0;}a=t+7;}
 reset(&mut a);
 if(a-1!=1){return 0;}
 return x+1;
}
i32 dynamic(i32 t,bool arm,i32 x){
 i32 a=t+3;
 if(arm){if(t+4!=0){return 0;}}
 else{if(t+6!=0){return 0;}a=t+7;}
 if(a-1!=0){return 0;}
 return x+1;
}
""")
    step = 4294967295
    shifts = "x" + f"+{step}" * 8
    with path.open("a") as out:
        out.write("i32 deep(i64 x,i32 t){if(" + shifts + "!= -4294967295){return 0;}"
                  "if(x+7==0){return t+1;}return t+2;}\n")

    def expressions(data, name):
        return [g["expression"] for g in data["obligations"] if g["function"] == name]

    for flags, state in (((), "guarded"), (("--strict",), "blocked")):
        reports = compare(path, *flags, status=int(bool(flags)))
        for data in reports:
            assert all(g["enforcement"] == state for g in data["obligations"]
                       if g["status"] != "proved")
            for fn in ("choose", "gate", "disjoint", "cover"):
                assert not expressions(data, fn)
            assert expressions(data, "first") == ["t+1"]
            assert expressions(data, "live") == ["t+2"]
            assert expressions(data, "none") == ["t+2", "t+4", "t+5"]
            assert expressions(data, "one") == ["t+9", "t+4", "t+7", "t+4", "t+5", "a-1"]
            assert expressions(data, "deep")[-3:] == [shifts, "x+7", "t+2"]
            assert all(expressions(data, fn)[-1] == "x+1" for fn in ("right", "stale", "dynamic"))

    # At zero budget even a constant predicate cannot suppress a visit.
    for data in compare(path, "--timeout", "0"):
        assert data["timeout"] and not data["proved"] and not data["refuted"]
        assert all(g["enforcement"] == "guarded" for g in data["obligations"])
        assert expressions(data, "first") == ["t+1", "i+1", "t+2"]
        assert expressions(data, "live") == ["t+1", "t+2"]
        assert expressions(data, "cover") == ["t+2", "t+1"]
        assert all(expressions(data, fn) for fn in ("choose", "gate", "disjoint"))
        assert expressions(data, "none")[-1] == "t+6"
        assert expressions(data, "deep")[-3:] == ["x+7", "t+1", "t+2"]

    for call in (f"deep {2**63-1-7*step} 0", f"deep {-9*step} 2147483647",
                 "checkWrite 2147483647", "checkLoan 2147483647", "first 2147483647",
                 "leaves 2147483647 true", "steps 2147483647", "stepLoan 2147483647",
                 "live 2147483647", "unknown true 2147483647", "rewrite 1 2147483647",
                 "borrowed -1 2147483647", "other 1 -1 2147483647", "one 2147483647 true",
                 "right -6 false 2147483647", "stale -6 false 2147483647", "dynamic -6 false 2147483647"):
        runs = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True,
                               timeout=15) for cc in (cli, zero)]
        assert all(r.returncode == 101 for r in runs) and runs[0].stderr == runs[1].stderr
        trap = re.fullmatch(rb"T0001 at \[(\d+),(\d+)\)", runs[0].stderr.strip())
        assert trap, call
        for data in reports:
            assert any(g["kind"] == "overflow" and g["enforcement"] == "blocked" and
                       (g["start"], g["end"]) == tuple(map(int, trap.groups()))
                       for g in data["obligations"]), call

    # Mandatory claims are checked separately. A checker may decline
    # one before building the inventory, but cannot accept any of them.
    for body in ("while(true){if(stop){break;}return;}#prove(false);",
                 "i32 i=0;while(i==0){i=1;}#prove(i==0);",
                 "i32 i=0;while(i==0){reset(&mut i);}#prove(i==0);",
                 "i32 i=0;if(stop){i=1;}#prove(i==0);",
                 "i32 i=0;if(stop){reset(&mut i);}#prove(i==0);",
                 "if(x<=0 || y>=0){return;}#prove(false);",
                 "if(x<=0){return;}x= -1;if(x>=0){return;}#prove(false);"):
        path.write_text("module mandatory;void reset(mut i32* p){*p=1;}"
                        "void f(bool stop,i32 x,i32 y){" + body + "}")
        for cc in (cli, zero):
            run = subprocess.run([cc, "prove", path, "--json"], capture_output=True, timeout=15)
            assert run.returncode == 1
            data = json.loads(run.stdout)
            diag, = data["diagnostics"]
            assert not data["ok"] and diag["code"] in ("E0700", "E0701")
            assert diag["start"] == path.read_bytes().index(b"#prove")
            if "obligations" in data:
                assert any(g["kind"] == "prove" and g["enforcement"] == "blocked"
                           for g in data["obligations"])


def private_snapshots(path, compare, cli, zero):
    # A call with an external effect need not reach a private scalar.
    # An assignment, a loan or a backedge can still change its value.
    path.write_text("""module snapshot;
void tick(){auto storage=alloc(1); free(storage);}
i32 zero(){return 0;}
i32 gate(bool direct,bool call,i32 t){
 i32 child=zero();
 if(call){tick();}
 if(!direct || child==0){return 0;}
 return t+1;
}
i32 live(bool call,i32 t){
 i32 child=zero();
 if(call){tick();}
 if(child==0){return t+1;}
 return t+2;
}
void reset(mut i32* p){*p=7;}
i32 loan(bool call,i32 t){
 i32 child=zero();
 if(call){reset(&mut child);}
 if(child==0){return 0;}
 return t+1;
}
i32 assign(bool call,i32 t){
 i32 child=zero();
 if(call){child=7;tick();}
 if(child==0){return 0;}
 return t+1;
}
i32 loop(bool call,i32 t){
 i32 child=zero();
 while(call){tick();child=7;call=false;}
 if(child==0){return 0;}
 return t+1;
}
""")
    active = ("live", "loan", "assign", "loop")
    for flags, state in (((), "guarded"), (("--strict",), "blocked")):
        for report in compare(path, *flags, status=int(bool(flags))):
            overflow = [g for g in report["obligations"] if g["kind"] == "overflow"]
            assert [(g["function"], g["expression"]) for g in overflow] == [(fn, "t+1") for fn in active]
            assert all(g["status"] == "unknown" and g["enforcement"] == state for g in overflow)
            assert report["inventory"]["siteCounts"]["notGenerated"] == 2
    for cc in (cli, zero):
        checks.CC = cc
        timed = checks.report(path, "--timeout", "0")
        assert timed["timeout"] and not timed["proved"] and not timed["refuted"]
        assert all(g["enforcement"] == "guarded" for g in timed["obligations"])
        assert {(g["function"], g["expression"]) for g in overflow} <= {
            (g["function"], g["expression"]) for g in timed["obligations"]}
        ok = subprocess.run([cc, "eval", path, "gate", "true", "true", "2147483647"],
                            capture_output=True, timeout=15)
        assert ok.returncode == 0 and ok.stdout.strip() == b"0"
        for g in overflow:
            run = subprocess.run([cc, "eval", path, g["function"], "true", "2147483647"],
                                 capture_output=True, timeout=15)
            assert run.returncode == 101
            assert run.stderr.strip() == b"T0001 at [%d,%d)" % (g["start"], g["end"])


def specialized_fields(path, compare, cli, zero):
    # Separate calls retain distinct atoms and the helper's module.
    dep = path.with_name("coords.c100")
    dep.write_text("""module coords;
pub struct Pair { i32 x; i32 y; };
pub Pair diff(Pair p,Pair q){return Pair{x:p.x-q.x,y:p.y-q.y};}
""")
    path.write_text("""module sample;
import coords;
type Pair=coords.Pair;
i32 first(Pair a,Pair b){auto d=coords.diff(a,b);auto e=coords.diff(a,b);return e.x;}
i32 bad(){return first(Pair{x:2147483647,y:0},Pair{x:-1,y:0});}
""")
    for flags, state in (((), "guarded"), (("--strict",), "blocked")):
        direct, reference = compare(path, *flags, status=int(bool(flags)))
        for data in (direct, reference):
            goals = data["obligations"]
            assert Counter(g["function"] for g in goals) == {"first": 4, "diff": 2}
            assert all(g["analysis"] == "inconclusive" and g["origin"] == "coords"
                       and g["enforcement"] == state for g in goals)
        caller = next(g["functionId"] for g in direct["obligations"] if g["function"] == "first")
        graph = direct["inventory"]["formulas"]
        fields = [v for v in graph["terms"] if v.get("role") == "field" and
                  v["functionId"] == caller and v["source"]["module"] == "coords"]
        assert len({v["id"] for v in fields}) == 8
        src = dep.read_bytes()
        assert Counter(src[v["source"]["start"]:v["source"]["end"]] for v in fields) == {
            b"p.x": 2, b"q.x": 2, b"p.y": 2, b"q.y": 2}
    start = src.index(b"p.x-q.x")
    for cc in (cli, zero):
        run = subprocess.run([cc, "eval", path, "bad"], capture_output=True, timeout=15)
        assert run.returncode == 101 and run.stderr.strip() == b"T0001 at [%d,%d)" % (start, start + 7)
    dep.unlink()


def record_return_calls(path, compare, cli, zero):
    # Only the checked field expressions specialize. A projected record
    # field remains opaque, and the body keeps its own guarded occurrence.
    path.write_text("""module literal;
struct Pair { i32 a; i32 b; };
Pair sums(i32 x,i32 y){return Pair{a:x+1,b:y-1};}
Pair diff(Pair a,Pair b){return Pair{a:a.a-b.a,b:a.b-b.b};}
i32 first(){
 auto x=sums(3,8);
 auto y=sums(9,5);
 auto z=diff(x,y);
 return z.a;
}
i32 wrong(){return sums(2147483647,0).a;}
i32 last(){return sums(0,-2147483648).b;}
i32 main(){return first();}
Pair wrap(i32 x){return Pair{a:sums(x,0).a,b:sums(8,0).b};}
i32 limit(){return wrap(2147483647).a;}
i32 write(mut i32* p){*p=3;return 5;}
Pair touch(mut i32* p,i32 x){return Pair{a:write(p),b:x+1};}
i32 effect(){i32 p=0;return touch(&mut p,4).b;}
""")
    for flags, state in (((), "guarded"), (("--strict",), "blocked")):
        for data in compare(path, *flags, status=int(bool(flags))):
            goals = data["obligations"]
            assert len(goals) == 19 and all(g["kind"] == "overflow" for g in goals)

            def verdicts(fn):
                return Counter(g["status"] for g in goals if g["function"] == fn)

            assert verdicts("sums") == verdicts("diff") == {"unknown": 2}
            assert verdicts("first") == {"proved": 4, "unknown": 2}
            assert verdicts("wrong") == verdicts("last") == {"proved": 1, "refuted": 1}
            assert verdicts("wrap") == {"proved": 3, "unknown": 1}
            assert verdicts("touch") == {"unknown": 1}
            # A second inline level and an effectful call contribute no
            # additional occurrences. Their lexical checks are retained.
            assert not verdicts("limit") and not verdicts("effect")
            for goal in goals:
                if goal["status"] != "proved":
                    assert goal["enforcement"] == state
    for fn, expr in (("wrong", b"x+1"), ("last", b"y-1")):
        start = path.read_bytes().index(expr)
        for cc in (cli, zero):
            result = subprocess.run([cc, "eval", path, fn], capture_output=True, timeout=15)
            assert result.returncode == 101
            assert result.stderr.strip() == b"T0001 at [%d,%d)" % (start, start + len(expr))


def guarded_calls(path, compare):
    # An inferred helper is safe on the checked incoming edge. It has no
    # declaration-level guarantee and may overflow on an unrelated call.
    for caller in ("#terminates i32 g(){return f(42);}",
                   "#terminates i32 g(i32 n)#requires(n<2147483647){return f(n);}"):
        path.write_text("module app; i32 f(i32 x){return x+1;}" + caller)
        for data in compare(path, "--strict", status=1):
            goals = [(g["function"], g["kind"], g["status"], g["mandatory"])
                     for g in data["obligations"]]
            assert goals == [("f", "overflow", "unknown", False),
                             ("g", "overflow", "proved", True),
                             ("g", "termination", "proved", True)], goals


def nested_calls(path, compare):
    # Each use specializes a fresh set of arguments. A helper's checks
    # keep their lexical owner even when generated in another module.
    child = path.with_name("worker.c100")
    child.write_text("""module worker;
        pub i32 f(i32 x)#requires(x<2147483647)#ensures(result==x+1){return x+1;}
    """)
    relay = ("module app; import worker; "
             "i32 h(i32 y)#requires(y<2147483647){return worker.f(y);}")
    entry = "i32 g(){auto a=h(1);return h(3);}"
    for marked in (True, False):
        path.write_text(relay + ("#terminates " if marked else "") + entry)
        for data in compare(path, "--strict"):
            rows = [g for g in data["obligations"] if g["function"] == "g"]
            # Ordinary callers visit both sets of contracts. Only total
            # callers also visit the nested body and prove its exit guard.
            expected = ["requires", "requires", "overflow"]
            if marked:
                expected += ["overflow", "ensures"]
            assert [g["kind"] for g in rows] == expected*2 + ["termination"]*marked
            assert all(g["mandatory"] == marked and g["status"] == "proved" for g in rows)
            assert not any("exit" in g for g in rows)
            for g in rows:
                if g["kind"] in ("overflow", "ensures"):
                    assert g["origin"] == "worker"
                    site = data["inventory"]["sites"][g["siteId"]-1]
                    assert data["inventory"]["functions"][site["owner"]-1]["function"] == "f"
        if marked:
            for data in compare(path, "--timeout", "0", status=1):
                assert data["timeout"] and not data["proved"]
    child.unlink()

    # A non-total helper's arithmetic can be unknown globally, proved
    # twice under the marked caller and refuted at an unrelated call.
    path.write_text("""module app;
        i32 f(i32 n){return n+1;}
        i32 h(){return f(1);}
        #terminates i32 g(){auto a=h();return h();}
        i32 other(){return f(2147483647);}
    """)
    for data in compare(path, "--strict", status=1):
        rows = [(g["function"], g["status"], g["mandatory"])
                for g in data["obligations"] if g["kind"] == "overflow"]
        assert rows == [("f", "unknown", False), ("h", "proved", False),
                        ("g", "proved", True), ("g", "proved", True),
                        ("other", "refuted", False)], rows

    # The enclosing guard justifies its repeated use inside h, never
    # a same-spelled parameter in g or the converse bound.
    path.write_text("""module app;
        i32 f(i32 x)#requires(x>0){return x;}
        i32 h(i32 x)#requires(x>0){return f(x);}
        i32 g(i32 y,i32 x)#requires(y>0){return h(x);}
    """)
    for data in compare(path, "--strict", status=1):
        rows = [g["status"] for g in data["obligations"] if g["function"] == "g"]
        assert rows == ["unknown", "proved"], rows

    # Equal arithmetic on distinct input snapshots is not an identity.
    path.write_text("""module app;
        i32 f(i32 x,i32 y)#requires(x<2147483647)#requires(y<2147483647)
            #ensures(result==x+1){return y+1;}
    """)
    for data in compare(path, "--strict", status=1):
        assert data["obligations"][-1]["kind"] == "ensures"
        assert data["obligations"][-1]["enforcement"] == "blocked"


def mutation_calls(path, compare, cli, zero):
    # The body uses the last assignment. Both entry guards still execute.
    prefix = ("module app; i32 f(i32 x)#requires(x>0){return x;} "
              "i32 h(i32 x)#requires(x>0){return f(x);} ")
    def source(body, params="i32 x", pre="x>0", post=""):
        return prefix + f"i32 g({params})#requires({pre}){post}{{{body}}}"

    for program, verdicts in (
        (source("x=0;return h(x);"), ["refuted"]*2),
        (source("auto old=x;x=0;auto a=h(old);return h(x);"), ["proved"]*2 + ["refuted"]*2),
        (source("x=3;x=0;return h(x);"), ["refuted"]*2),
        (source("x=0;x=3;return h(x);"), ["proved"]*2),
        (source("x=1;x=x-1;return h(x);"), ["proved"] + ["refuted"]*2),
        (source("x=y;return h(x);", "i32 x,i32 y", "y>0"), ["proved"]*2),
        (source("x=y;return h(x);", "i32 x,i32 y"), ["unknown", "proved"]),
        (source("x=0;return x;", post="#ensures(x>0)"), ["proved"]),
        (source("auto old=x;x=0;return old;", post="#ensures(result==x)"), ["proved"]),
    ):
        path.write_text(program)
        for flags in ((), ("--strict",)):
            blocked = bool(flags) and any(v!="proved" for v in verdicts)
            direct, hosted = compare(path, *flags, status=int(blocked))
            assert direct["obligations"] == hosted["obligations"], program
            assert direct["diagnostics"] == hosted["diagnostics"], program
            rows = [g for g in direct["obligations"] if g["function"] == "g"]
            assert [g["status"] for g in rows] == verdicts
        if "refuted" in verdicts:
            # Optional guards allow ordinary checking. The failing guard
            # traps at the callee clause, distinct from the caller site.
            guard = "#requires(x>0)"
            start = prefix.index(guard, prefix.index("i32 h"))
            for cc in (cli, zero):
                check = subprocess.run([cc, "check", path, "--json"], capture_output=True,
                                       timeout=30, check=True)
                assert json.loads(check.stdout) == dict(schema=1, revision=direct["revision"],
                                                        ok=True, diagnostics=[])
                p = subprocess.run([cc, "eval", path, "g", "42"], capture_output=True, timeout=30)
                assert p.returncode == 101 and p.stderr.strip() == f"T0004 at [{start},{start+len(guard)})".encode()

    for body, expected in (
        ("if(x==2){x=0;}return h(x);", ["unknown", "proved"]),
        ("if(x==2){x=0;return h(x);}return 1;", ["refuted", "refuted"]),
    ):
        path.write_text(source(body,"i32 x,bool y"))
        for data in compare(path, "--strict", status=1):
            rows = [g for g in data["obligations"] if g["function"] == "g"]
            assert [g["status"] for g in rows] == expected, (body, rows)
            assert rows[0]["enforcement"] == "blocked"

    for body in (
        "x=1;auto p=&mut x;*p=0;return h(x);",
        "x=0;auto p=&mut x;*p=1;return h(x);",
        "x=0;auto b=y && h(x)>0;return x;",
    ):
        path.write_text(source(body,"i32 x,bool y"))
        direct, _ = compare(path, "--strict", status=1)
        rows = [g for g in direct["obligations"] if g["function"] == "g"]
        assert rows and all(g["status"] == "unknown" for g in rows), body

    # The post-loop x is a fresh value. Calling h still needs its
    # precondition, but on entry to h that same guard suffices for f.
    path.write_text(source("while(x>1){x=0;}return h(x);", "i32 x,bool y"))
    for data in compare(path, "--strict", status=1):
        rows = [g for g in data["obligations"] if g["function"] == "g"]
        assert [(g["status"], g["enforcement"]) for g in rows] == [
            ("unknown", "blocked"), ("proved", "static")]
    for cc in (cli, zero):
        run = subprocess.run([cc, "eval", path, "g", "2", "true"], capture_output=True, timeout=15)
        guard = "#requires(x>0)"
        start = prefix.index(guard, prefix.index("i32 h"))
        assert run.returncode == 101 and run.stderr.strip() == f"T0004 at [{start},{start+len(guard)})".encode()

    # The new variable value must never replace the entry snapshot.
    path.write_text(source("x=0;return x;", post="#ensures(result==x)"))
    for d in compare(path, "--strict", status=1):
        assert d["obligations"][-1]["enforcement"] == "blocked"


def branch_values(path, compare, cli, zero):
    # Only reaching arms contribute to a join. The entry term remains
    # available to ensures, independently of assignment in either arm.
    path.write_text("""module join;
        i32 h(i32 x)#requires(x>0){return x;}
        i32 returned(i32 x,bool pick){if(pick){x=0;return 0;}else{x=1;}return h(x);}
        i32 other(i32 x,bool pick){if(pick){x=1;}else{x=0;return 0;}return h(x);}
        i32 joined(i32 x,bool pick){if(pick){x=0;}return h(x);}
        i32 killed(i32 x,bool pick){if(pick){x=0;}else{x=1;}return h(x);}
        i32 saved(i32 x,bool pick)#ensures(result==x){auto a=x;if(pick){x=0;}return a;}
        i32 lost(i32 x,bool pick)#ensures(result==x){if(pick){x=0;}return x;}
        i32 local(bool pick){i32 n=1;if(pick){n=0;}return h(n);}
        i32 nested(i32 x,bool a,bool b){if(a){if(b){x=0;}else{return 1;}}else{x=2;}return h(x);}
        i32 left(i32 x,Option<i32> y){match(y){Some(z)=>{x=0;}None=>{return 1;}}return h(x);}
        i32 right(i32 x,Option<i32> y){match(y){None=>{return 1;}Some(z)=>{x=0;}}return h(x);}
        i32 maybe(i32 x,Option<i32> y){match(y){Some(z)=>{x=0;}None=>{x=1;}}return h(x);}
        i32 main(){return maybe(1,Some(1));}
    """)
    for run in compare(path, "--strict", status=1):
        verdicts = [(g["function"], g["status"]) for g in run["obligations"]]
        assert verdicts == [
            ("returned", "proved"), ("other", "proved"), ("joined", "unknown"),
            ("killed", "unknown"), ("saved", "proved"), ("lost", "unknown"),
            ("local", "unknown"), ("nested", "unknown"), ("left", "refuted"),
            ("right", "refuted"), ("maybe", "unknown")], verdicts
    for call in ("joined 1 true", "killed 1 true", "local true", "nested 1 true true",
                 "lost 1 true", "main"):
        trap = b"T0005 at " if call.startswith("lost") else b"T0004 at "
        results = [subprocess.run([cc, "eval", path, *call.split()], capture_output=True, timeout=15)
                   for cc in (cli, zero)]
        assert all(r.returncode == 101 and r.stderr.startswith(trap) for r in results), results
        assert results[0].stderr == results[1].stderr


def inventory_diagnostics(folder, compare, cli):
    # Include escaped bytes in both source paths. Import resolution
    # must still use the granted directories and the original pin.
    project = folder / 'work "quoted" ö'
    sub = project / "sub"
    sub.mkdir(parents=True)
    path = project / "entry.c100"
    child = sub / "bad.c100"
    child.write_text("""module sub.bad;
        pub i32 h(i32 x)#requires(x>0){return x;}
        pub i32 inc(i32 n){return n+1;}
    """)
    path.write_text("""module app; import sub.bad;
        i32 g(i32 x)#requires(x>0){x=0;return bad.h(x);}
    """)
    direct, hosted = compare(path, "--strict", status=1)
    assert direct["diagnostics"] == hosted["diagnostics"]
    assert [(d["file"], d["code"]) for d in direct["diagnostics"]] == [
        (str(path), "E0701"), (str(child), "E0700")]
    pin = project / "project.pin"
    subprocess.run([cli,"lock",path,"-o",pin],check=True)
    checked = subprocess.run([cli,"prove",path,"--locked",pin,"--strict","--json"],
                             capture_output=True,timeout=30)
    assert checked.returncode == 1 and json.loads(checked.stdout) == direct

    # Direct metadata is optional. Changing it may only relabel paths.
    stream = cli.with_name("c100-ir")
    def raw(*args):
        with path.open("rb") as source:
            return subprocess.run(["sh", "-c",
                                   'exec 3<"$1" 4<"$2" 5<"$3"; shift 3; exec "$0" --inventory-strict-locked "$@"',
                                   stream, project, cli.parent.parent, pin, *args],
                                  stdin=source, capture_output=True, timeout=30)
    old = raw()
    assert old.returncode == 1 and json.loads(old.stdout) == dict(direct, diagnostics=[])
    named = raw("0","private.c100","other","missing")
    labelled = json.loads(named.stdout)
    assert named.returncode == 1
    assert [d["file"] for d in labelled["diagnostics"]] == ["other/sub/bad.c100","private.c100"]
    assert dict(labelled, diagnostics=[]) == json.loads(old.stdout)
    # A blocked strict check must preserve the complete failure
    # report even when the caller requested a compact success receipt.
    blocked = raw("1","private.c100","other","missing")
    assert blocked.returncode == 1 and not blocked.stderr and blocked.stdout == named.stdout
    for args in [("2","entry","root","lib"), ("1","entry","root"), ("1","entry","","lib"),
                 ("1",bytes([255]),"root","lib"), ("0","entry","root"), ("0","entry","","lib"),
                 ("0",bytes([255]),"root","lib")]:
        invalid = raw(*args)
        assert invalid.returncode == 2 and not invalid.stdout

    for source, options, count in (
        ("T inc<T>(T x){return x+1;}i32 main(){return inc::<i32>(42);}", ["--strict"], 2),
        ("#terminates void f(){#check(true);}", ["--timeout", "0"], 2),
        ("void f(){" + "#check(false);"*102 + "}", ["--strict"], 100),
    ):
        path.write_text("module app; " + source)
        direct, hosted = compare(path, *options, status=1)
        assert len(direct["diagnostics"]) == count
        assert direct["diagnostics"] == hosted["diagnostics"]


def library_inventory(folder, cli, zero):
    # Include all installed declarations. Every import must resolve
    # from the corresponding installation, never a project shadow.
    graph=folder/"catalog.c100"
    imports="".join(f"import std.{module.stem};\n"
                    for module in sorted((ROOT/"std").glob("*.c100")))
    graph.write_text("module catalog;\n"+imports)
    reports=[]
    for compiler in (cli,zero):
        proc=subprocess.run([compiler,"prove",graph,"--strict","--json"],
                            capture_output=True,timeout=60)
        assert proc.returncode==0,(compiler,proc.stderr[:200],proc.stdout[:300])
        d=json.loads(proc.stdout)
        assert d["ok"] and d["strict"] and not d["timeout"]
        assert d["proved"]==len(d["obligations"])==2059
        assert sum(o["module"]=="std.dns" for o in d["obligations"])==229
        assert sum(o["module"]=="std.net" for o in d["obligations"])==99
        assert sum(o["module"]=="std.workers" for o in d["obligations"])==114
        for helper, count in (("continuation", 2), ("ascii_end", 10), ("punctuation", 1)):
            assert sum(o["function"]==helper for o in d["obligations"])==count
        assert sum(o["function"]=="with_connection" for o in d["obligations"])==8
        assert sum(o["function"]=="with_datagrams" for o in d["obligations"])==6
        for helper, count in (("serve_batch", 6), ("serve_session", 1), ("with_peer", 3),
                              ("serve", 3), ("next_peer", 1), ("file_key", 2), ("read_file", 2), ("fill", 6),
                              ("poll", 5), ("tls_budget", 0), ("tls_read_exact", 8), ("tls_write_all", 8),
                              ("tls_step", 1), ("tls_pair_wait", 4), ("duplex", 16), ("duplex_wait", 1)):
            assert sum(o["module"]=="std.net" and o["function"]==helper for o in d["obligations"])==count
        # Both the blocking and TLS paths share poll. A successful wait
        # must consult the clock a second time before allowing I/O.
        assert [(o["kind"], o["expression"]) for o in d["obligations"]
                if o["module"]=="std.net" and o["function"]=="poll"] == [
            ("indirect call", "io.clock()"), ("overflow", "until-now"),
            ("cast", "cast<i32>(remaining)"),
            ("indirect call", "io.wait(key,budget.timer,direction,timeout)"),
            ("indirect call", "io.clock()")]
        assert d["unknown"]==d["refuted"]==0
        assert all(g["status"]=="proved" for g in d["obligations"])
        reports.append(d)
    assert sites(reports[0])==sites(reports[1])
    assert occurrences(reports[0])==occurrences(reports[1])


def exercise(folder, cli, zero):
    library_inventory(folder,cli,zero)
    def report(cc, path, *args, status=0, floating=False):
        checks.CC = cc
        return checks.report(path, *args, status=status, floating=floating)

    def compare(path, *args, status=0, floating=False):
        native = report(cli, path, *args, status=status, floating=floating)
        ref = report(zero, path, *args, status=status, floating=floating)
        assert sites(native) == sites(ref), (path, sites(native)-sites(ref), sites(ref)-sites(native))
        assert occurrences(native) == occurrences(ref), (path, occurrences(native)-occurrences(ref),
                                                         occurrences(ref)-occurrences(native))
        return native, ref

    guard_and_entry_cases(folder/"guardcalls.c100", compare, cli, zero)
    reachable_arms(folder/"arms.c100", compare, cli, zero)
    private_snapshots(folder/"snapshots.c100", compare, cli, zero)
    specialized_fields(folder/"fields.c100", compare, cli, zero)
    shifted_branches(folder/"shift.c100", compare, cli, zero)
    record_return_calls(folder/"records.c100", compare, cli, zero)
    guarded_calls(folder/"guarded.c100", compare)
    nested_calls(folder/"nested.c100", compare)
    mutation_calls(folder/"mutate.c100", compare, cli, zero)
    branch_values(folder/"branches.c100", compare, cli, zero)
    inventory_diagnostics(folder, compare, cli)
    checks.CC=cli
    checks.field_dispatch(folder/"table.c100")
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
    counted, _ = compare(count, "--strict")
    assert counted["proved"] == 10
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

    assert calls["proved"] == 37
    assert report(cli, ROOT/"examples/quarter.c100", "--strict")["proved"] == 37

    path = folder/"source.c100"
    narrow = ("module signed;#terminates i8 f(i32 n){"
              "if(n>127 || n < -128){return -1;}return cast<i8>(n);}")
    for source, total in (
        (SAFE, 44),
        (ENDPOINTS, 9),
        (narrow, 2),
        ("module p; i32 f(i32 x) #requires(x>=0){#prove(x>=0);return x;}"
         "u32 dec(u32 n){if(n==0){return 0;}#prove(n>0);return n-1;}", 3),
    ):
        path.write_text(source)
        direct, other = compare(path, "--strict")
        assert direct["proved"] == other["proved"] == total
        exhausted, _ = compare(path, "--timeout", "0", status=1)
        assert exhausted["timeout"] and not exhausted["proved"]

    def traps(source, code):
        path.write_text(source)
        oracle = subprocess.run([zero,"run",path], capture_output=True, timeout=30)
        assert oracle.returncode == 101 and oracle.stderr.startswith(code)
        for args in (("interpret",path), ("run",path,"--opt","0"), ("run",path,"--opt","2")):
            result = subprocess.run([cli,*args], capture_output=True, timeout=30)
            assert (result.returncode,result.stderr) == (101,oracle.stderr), result
        return oracle.stderr

    guarded_paths(path, compare, cli, zero, traps)
    failed_cast_results(path, compare, cli, zero, traps)
    returned_guards(path, compare, cli, zero, traps)
    extra_bounds(path, compare, cli, zero, traps)
    signed_steps(path, compare, cli, zero, traps)
    checked_children(path, compare, cli, zero, traps)
    signed_paths(path, compare, cli, zero, traps)
    unsigned_paths(path, compare, cli, zero, traps)
    guarded_intervals(path, compare, cli, zero, traps)
    guarded_offsets(path, compare, cli, zero, traps)
    nested_casts(path, compare, cli, zero, traps)
    paired_guards(path, compare, cli, zero, traps)
    entry_guards(path, compare, cli, zero, traps)

    # An exact array extent, the lengths of its projected views and
    # fresh payloads from each read are distinct pieces of evidence.
    word = """module words;
        u32 word(slice<u8> data) {
            if(data.len<4){return 0;}
            u32 a=cast<u32>(data[0])*256+cast<u32>(data[1]);
            u32 b=cast<u32>(data[2])*256+cast<u32>(data[3]);
            return a*65536+b;
        }
        u8 high(u16 n){return cast<u8>(n/256);}
        u8 low(u32 n){return cast<u8>(n%256);}
    """
    path.write_text(word)
    direct, other = compare(path, "--strict")
    assert direct["proved"] == other["proved"] == 18
    assert direct == report(cli, path, "--strict")
    terms = direct["inventory"]["formulas"]["terms"]
    reads = [t for t in terms if t.get("role") == "element"]
    assert len(reads) == 4 and all(t["type"]["name"]=="u8" for t in reads)
    assert [word[t["source"]["start"]:t["source"]["end"]] for t in reads] == [
        "data[0]", "data[1]", "data[2]", "data[3]"]
    timed, _ = compare(path, "--timeout", "0")
    assert timed["timeout"] and not timed["proved"]
    path.write_text(word + """i32 main(){
        u8[4] data=[255,255,255,255];
        #check(word(view(data,0,4))==4294967295);
        #check(high(65535)==255 && low(4294967295)==255);
        return 42;
    }""")
    assert subprocess.check_output([cli,"interpret",path], timeout=30) == b"42\n"
    for args in ((zero,"run",path), (cli,"run",path,"--opt","0"),
                 (cli,"run",path,"--opt","2")):
        assert subprocess.run(args, capture_output=True, timeout=30).returncode == 42

    nested = ("module sub;i32 main(){i32[3] a=[11,22,33];auto b=view(a,1,a.len);"
              "auto c=view(b,1,2);return c[0];}")
    path.write_text(nested)
    direct, other = compare(path, "--strict")
    assert direct["proved"] == other["proved"] == 3
    stale = ("module changed;i32 main(){u8[2] a=[1,2];auto b=view_mut(a,0,2);"
             "u8 old=b[0];b[0]=2;#check(old==b[0]);return 0;}")
    traps(stale, b"T0003")
    direct, other = compare(path, "--strict", status=1)
    assert direct["inventory"]["symbolic"] == other["inventory"]["symbolic"]
    terms = direct["inventory"]["formulas"]["terms"]
    reads = [t for t in terms if t.get("role")=="element"]
    assert len(reads) == 2 and reads[0]["id"] != reads[1]["id"]
    assert direct["obligations"][-1]["enforcement"] == "blocked"

    def denied(source, kind, trap, *, floating=False):
        # Require a block at the actual trapping expression. Another
        # unknown index or overflow in this function is insufficient.
        failure = traps(source, trap)
        span = re.search(rb"\[(\d+),(\d+)\)", failure)
        assert span, failure
        site = tuple(map(int, span.groups()))
        for result in compare(path, "--strict", status=1, floating=floating):
            assert any(g["kind"] == kind and g["enforcement"] == "blocked"
                       and (g["start"], g["end"]) == site
                       for g in result["obligations"]), (kind, site, source)

    # Reusing a successful arithmetic guard requires the same reaching
    # values and width. A branch, a write, or a fresh load breaks that link.
    repeated = """module repeat;
        usize product(usize a,usize b) {
            auto first=8*(a+b);
            return 8*(a+b);
        }
    """
    path.write_text(repeated)
    direct, _ = compare(path)
    assert [g["status"] for g in direct["obligations"]] == ["unknown"]*2 + ["proved"]*2
    timed = report(cli,path,"--timeout","0")
    assert not timed["proved"]
    for body in (
        "if(run){auto first=x*x;}return x*x;",
        "auto first=x*x;x=256;return x*x;",
        "auto first=cast<u32>(x)*cast<u32>(x);return x*x;",
    ):
        initial = 1 if "x=256" in body else 256
        denied("module repeat;u16 f(u16 x,bool run){" + body + "}"
               f"i32 main(){{return cast<i32>(f({initial},false));}}", "overflow", b"T0001")
    denied("module repeat;u16 f(slice_mut<u16> a){auto first=a[0]*a[0];"
           "a[0]=256;return a[0]*a[0];}"
           "i32 main(){u16[1] a=[1];return cast<i32>(f(view_mut(a,0,1)));}",
           "overflow", b"T0001")

    for real in ("f32","f64"):
        path.write_text("module lengths;void walk(slice<"+real+"> data){"
                        "usize i=0;while(i<data.len){auto v=data[i];i=i+1;}}")
        direct, _ = compare(path, floating=True)
        assert direct["proved"] == 2
        terms = direct["inventory"]["formulas"]["terms"]
        assert [t["type"]["element"] for t in terms if t.get("role")=="input"] == [real]
    denied("module lengths;f64 get(slice<f64> a,slice<f64> b,usize i){"
           "if(i<a.len){return b[i];}return 0.0;}"
           "i32 main(){f64[1] v=[1.0];auto x=get(view(v,0,1),view(v,0,0),0);return 1;}",
           "index bounds", b"T0006", floating=True)

    # More than eight mutable locals. Reuse the outer comparison through
    # the nested loop only if no nested path can assign the counter.
    updates = "".join(f"usize k{i}=0;k{i}=1;" for i in range(9))
    body = ("module loops;void walk(slice<u8> a,usize i,bool change){" + updates +
            "while(i<a.len){usize j=0;while(j<2){auto x=a[i];WRITE j=j+1;}i=i+1;}}"
            "i32 main(){u8[2] a=[1,2];walk(view(a,0,2),0,true);return 0;}")
    path.write_text(body.replace("WRITE",""))
    direct, _ = compare(path)
    assert [g["status"] for g in direct["obligations"] if g["expression"]=="a[i]"] == ["proved"]
    denied(body.replace("WRITE","if(change){i=a.len;}"),"index bounds",b"T0006")
    denied(body.replace("WRITE j=j+1;", "i=a.len;j=j+1;continue;"),"index bounds",b"T0006")


    enum_and_cast_cases(path, compare, denied)
    denied(nested.replace("view(b,1,2)", "view(b,1,3)"), "view bounds", b"T0006")
    denied(nested.replace("c[0]", "c[1]"), "index bounds", b"T0006")
    for stmt, kind, trap in [
            ("u16 n=cast<u16>(x)*258;", "overflow", b"T0001"),
            ("u8 n=cast<u8>(cast<u16>(x)+1);", "cast", b"T0009")]:
        denied("module scale;void f(u8 x){" + stmt + "}i32 main(){f(255);return 0;}", kind, trap)
    denied("module divide;u8 f(u16 n){return cast<u8>(n/255);}"
           "i32 main(){auto x=f(65535);return 0;}", "cast", b"T0009")
    denied("module remainder;u8 f(u16 n){return cast<u8>(n%257);}"
           "i32 main(){auto x=f(256);return 0;}", "cast", b"T0009")

    # The symbolic engine checks the integer operations inside sqrt.
    # It does not assume any numerical result for floating-point calls.
    path.write_text("module realcheck;import std.real;")
    for result in compare(path, "--strict", floating=True):
        assert result["proved"] == 32 and not result["unknown"]
    direct = report(cli, path, "--timeout", "0", floating=True)
    assert direct["timeout"] and not direct["proved"]
    radical = report(cli, ROOT/"examples/radical.c100", floating=True)
    assert [g["kind"] for g in radical["obligations"] if g["status"] != "proved"] == ["check"] * 4

    linked_products(path, cli, zero, traps)
    wide_bounds(path, report, cli)
    for value, expr in [
            (1 << 63, "(n%9223372036854775809)*2"),
            ((1 << 52)-1, "(n%4503599627370496)*4096+4096"),
            ((1 << 64)-1, "(n/2)*2+2"),
            (1 << 63, "n*2")]:
        guard = "if(n>9223372036854775808){return 0;}" if expr == "n*2" else ""
        denied("module wide;u64 f(u64 n){" + guard + "return " + expr + ";}"
               "i32 main(){auto value=f(" + str(value) + ");return 0;}", "overflow", b"T0001")
    denied("module wide;u64 f(f64 x){return f64_bits(x)*2;}"
           "i32 main(){auto value=f(-0.0);return 0;}", "overflow", b"T0001", floating=True)
    denied("module wide;u64 f(u64 x,u64 y){u64 a=(x%4503599627370496)*4+1;"
           "u64 b=(y%4503599627370496)*4;if(b<a){return 0;}return b-(a+4);}"
           "i32 main(){auto value=f(0,1);return 0;}", "overflow", b"T0001")

    # The guarded deadline belongs to one uninterrupted poll and one
    # delay term. Even a conditional suspension invalidates the clock.
    wait = ("module timed;async i32 f(u32 n,u32 m,bool change){"
            "if(now_ticks()>18446744073709551615-cast<u64>(n)){return 0;}"
            "PAUSE await sleep_ticks(TICKS);return 1;}")
    path.write_text(wait.replace("PAUSE", "").replace("TICKS", "n"))
    compare(path, "--strict")
    for pause, ticks in [("await yield_now();", "n"), ("await sleep_ticks(0);", "n"),
                         ("auto byte=await read_byte();", "n"), ("", "m"),
                         ("if(change){await yield_now();}", "n")]:
        path.write_text(wait.replace("PAUSE", pause).replace("TICKS", ticks))
        for result in compare(path, "--strict", status=1):
            timer = [g for g in result["obligations"] if g["kind"] == "timer deadline"][-1]
            assert timer["enforcement"] == "blocked"

    # Match joins retain only fallthrough values. A break can skip
    # the invariant guard and must discard any final false-test fact.
    chooser = ("module choose;void run(Option<u8> item,slice<u8> a){usize i=0;"
               "while(i<a.len)#invariant(i<=a.len){match(item){ARMS}"
               "auto x=a[i];i=i+1;}}i32 main(){u8[1] a=[3];"
               "run(Some(0),view(a,0,1));return 0;}")
    for arms in ("Some(x)=>{i=a.len;}None=>{break;}",
                 "None=>{break;}Some(x)=>{i=a.len;}",
                 "Some(x)=>{i=a.len;}None=>{i=0;}"):
        denied(chooser.replace("ARMS", arms), "index bounds", b"T0006")
    denied(chooser.replace("ARMS", "Some(x)=>{i=a.len;break;}None=>{i=0;}")
           .replace("auto x=a[i];i=i+1;}", "i=i+1;}auto x=a[i];"),
           "index bounds", b"T0006")

    # The selected index must refer to the guarded slice on every path.
    read = ("module inputs;u8 read(slice<u8> a,slice<u8> b){BODY}"
            "i32 main(){u8[2] x=[1,2];auto n=read(view(x,0,2),view(x,0,1));return 0;}")
    for body in [
            "if(a.len<2){return 0;}return b[1];",
            "if(a.len<2 && b.len<2){return 0;}return b[1];",
            "if(b.len>1){}return b[1];",
            "if(a.len<2){return 0;}usize i=a.len-2;return b[i+1];",
            "if(a.len<2){return 0;}usize i=a.len-2;return a[i+2];"]:
        denied(read.replace("BODY",body), "index bounds", b"T0006")
    path.write_text(read.replace("BODY","if(a.len<2){return 0;}usize i=a.len-2;return a[i+1];"))
    direct, other = compare(path, "--strict")
    assert direct["proved"] == other["proved"] == 5


    slice_results(path, compare, denied)
    midpoint_bounds(path, report, cli, denied)
    byte_offsets(path, report, cli)
    unsigned_bounds(path, report, cli, zero)
    signed_ranges(path, report, cli, zero)
    disjunctive_results(path, compare, cli, zero)
    short_circuit_results(path, compare, cli, zero)
    exact_sum_overflow(path, compare, cli, zero)
    example_guards(folder/"extra", compare, cli, zero)
    folded_constants(path, compare, report, cli, zero)
    signed_constants(path, compare, report, cli, zero, denied)
    signed_induction(path, compare, report, cli, denied)
    signed_distances(path, report, cli, zero)
    linked_signed_sums(path, compare, cli, zero)
    signed_peers(path, report, cli, zero)
    signed_parameters(path, report, cli, zero)
    signed_quotients(path, report, cli, zero)
    signed_divisions(path, report, cli, zero)
    signed_guards(path, report, cli)
    # Only the captured value is guarded. A later call, element or
    # field access has a different identity even inside the same body.
    direct_call = """module opaque;
        i32 pick(i32 x){if(x==0){return 90;}return x;}
        i32 use(i32 x){i32 y=pick(x);if(y>126 || y < -128){return 0;}
            return cast<i32>(cast<i8>(y+1));}
        i32 main(){return use(5);}"""
    field = """module field;struct Pair {i8 x;i8 y;};
        i8 next(Pair p){i8 n=p.x;if(n>125){return 0;}return n+2;}
        i32 main(){auto n=next(Pair{x:125,y:126});return 0;}"""
    item = """module element;
        i8 next(slice<i8> s){if(s.len<2){return 0;}i8 n=s[0];if(n>125){return 0;}return n+2;}
        i32 main(){i8[2] a=[125,127];auto n=next(view(a,0,2));return 0;}"""
    for src in (direct_call, field, item):
        path.write_text(src)
        direct, other = compare(path, "--strict")
        assert direct["proved"] == other["proved"] and not direct["unknown"]
    second = direct_call.replace("y+1", "pick(127)+1")
    denied(second, "cast", b"T0009")
    graph = report(cli, path)["inventory"]["formulas"]
    calls = [t for t in graph["terms"] if t.get("role") == "call-result"]
    assert [t["source"]["start"] for t in calls] == [
        second.index("pick(x)"), second.index("pick(127)"), second.index("use(5)")]
    assert len({t["id"] for t in calls}) == 3
    assert not any(f["role"] == "callee-ensures" for f in graph["facts"])
    denied(field.replace("return n+2", "return p.y+2"), "overflow", b"T0001")
    denied(item.replace("return n+2", "return s[1]+2"), "overflow", b"T0001")
    indirect_unsigned = """module call;
        type Pick=fn(bool)->u8;
        u8 get(bool flag){if(flag){return 255;}return 0;}
        u8 next(Pick f){u8 n=f(false);if(n>=255){return 0;}return n+1;}
        i32 main(){auto n=next(get);return 0;}"""
    path.write_text(indirect_unsigned)
    for data in compare(path, "--strict", status=1):
        assert [(g["kind"], g["enforcement"]) for g in data["obligations"]] == [
            ("indirect call", "blocked"), ("overflow", "static")]
    denied(indirect_unsigned.replace("n+1", "f(true)+1"), "overflow", b"T0001")

    # A verified interval justifies both endpoints, not an arbitrary
    # postcondition, another call or a tighter type. The input may be
    # unknown. Each return is checked by the mandatory pass.
    clamp = """module bands;
        #pure #terminates i32 clamp(i32 n,i32 lo,i32 hi)
            #requires(lo<=hi) #ensures(lo<=result && result<=hi) {
            if(n<lo){return lo;} if(n>hi){return hi;} return n;
        }
        u8 index(i32 n){auto byte=cast<u8>(127+clamp(n,-127,128));return byte;}
        i32 main(){auto n=index(400);return 0;}
    """
    path.write_text(clamp)
    direct, other = compare(path, "--strict")
    assert direct["proved"] == other["proved"] and not direct["unknown"]
    graph = direct["inventory"]["formulas"]
    clamp_call, outer_call = [t for t in graph["terms"] if t.get("role") == "call-result"]
    assert clamp_call["source"]["start"] == clamp.index("clamp(n,-127")
    assert outer_call["source"]["start"] == clamp.index("index(400)")
    result_id = clamp_call["id"]
    cast, = [g for g in direct["obligations"] if g["kind"] == "cast"]
    facts = checks.chain(graph, graph["roots"][cast["id"]-1])
    band, = [f for f in facts if f["role"] == "callee-ensures"]
    terms = graph["terms"]
    a, b = terms[band["test"]-1]["args"]
    assert terms[a-1]["args"][1] == terms[b-1]["args"][0] == result_id
    denied(clamp.replace("128)", "129)"), "cast", b"T0009")
    denied(clamp.replace("-127,128", "-128,128").replace("400", "-500"), "cast", b"T0009")
    # Reversing the bounds violates the premise. The standalone pass
    # must not import an inconsistent range from the failed call.
    path.write_text(clamp.replace("-127,128", "128,-127"))
    direct, other = compare(path, "--strict", status=1)
    for result in (direct, other):
        assert any(g["kind"] == "requires" and g["status"] == "refuted"
                   for g in result["obligations"])
    assert not any(f["role"] == "callee-ensures"
                   for f in direct["inventory"]["formulas"]["facts"])
    assert all(g["status"] == "unknown" for g in direct["obligations"]
               if g["kind"] in ("cast", "overflow"))
    # Changing the implementation invalidates the theorem before any
    # caller can borrow it. No partial inventory escapes the failed check.
    path.write_text(clamp.replace("return hi;", "return n;"))
    failed = subprocess.run([cli, "prove", path, "--json"], capture_output=True, timeout=30)
    assert failed.returncode == 1 and b'"inventory"' not in failed.stdout
    assert b"E0700" in failed.stdout + failed.stderr

    # An indirect call remains a separate obligation. A successful
    # signed result can be narrowed only on its own guarded path.
    callback = """module callback;
        type Read=fn(i32)->i64;
        i64 get(i32 n){if(n==1){return -1;}return 2;}
        usize size(Read pick){i64 n=pick(0);if(n<0){return 0;}return cast<usize>(n);}
        i32 main(){auto n=size(get);return 0;}
    """
    space = """module space;
        type Read=fn(i32)->i64;
        i64 get(i32 x){if(x==0){return 9223372036854775807;}return 1;}
        i64 add(Read read){
            i64 a=read(0);i64 b=read(1);
            if(a<0 || b<0){return 0;}
            if(a>9223372036854775807-b){return 0;}
            return a+b;
        }
        i32 main(){auto n=add(get);return 0;}
    """
    for src, calls in ((callback, 1), (space, 2)):
        path.write_text(src)
        direct, other = compare(path, "--strict", status=1)
        for result in (direct, other):
            blocked = [g["kind"] for g in result["obligations"] if g["enforcement"] == "blocked"]
            assert blocked == ["indirect call"] * calls
        results = [t for t in direct["inventory"]["formulas"]["terms"]
                   if t.get("role") == "call-result"]
        assert len(results) == len({t["id"] for t in results}) == calls+1
        assert results[-1]["source"]["start"] == src.index("size(get)" if calls == 1 else "add(get)")
    denied(callback.replace("usize>(n)", "usize>(pick(1))"), "cast", b"T0009")
    denied(space.replace("5807-b", "5807-0"), "overflow", b"T0001")
    denied(space.replace("5807-b", "5807-a").replace("a>922", "0>922"), "overflow", b"T0001")

    # Only a whole constant declaration may supply the exact limit.
    limit = ("module limits;const u64 Maximum=18446744073709551615;"
             "u64 distance(u64 n){return Maximum-n;}"
             "i32 main(){auto n=distance(18446744073709551615);return 0;}")
    path.write_text(limit)
    direct, other = compare(path, "--strict")
    assert direct["proved"] == other["proved"] == 2
    denied(limit.replace("615;", "615-1;"), "overflow", b"T0001")
    divisor = ("module divisor;u64 f(u64 n,u64 by){if(by<=0){return 0;}return n/by;}"
               "i32 main(){auto n=f(1,0);return 0;}")
    path.write_text(divisor)
    compare(path, "--strict")
    denied(divisor.replace("by<=0", "by>0"), "nonzero divisor", b"T0002")

    # A freshly checked dynamic projection gets its own length. The
    # preceding assertion and projection can still trap at runtime.
    views = ("module slices;u8 last(slice<u8> a,usize n){auto part=view(a,0,n);"
             "#check(part.len==2);return part[1];}"
             "i32 main(){u8[3] x=[1,2,3];auto n=last(view(x,0,3),2);return 0;}")
    path.write_text(views)
    direct, other = compare(path, "--strict", status=1)
    for result in (direct, other):
        assert [g["kind"] for g in result["obligations"] if g["enforcement"] == "blocked"] == [
            "view bounds", "check"]
    assert any(t.get("role") == "view" and t["type"]["model"] == "usize-length"
               for t in direct["inventory"]["formulas"]["terms"])
    denied(views.replace("part[1]", "part[2]"), "index bounds", b"T0006")
    denied(views.replace("part[1]", "view(a,0,1)[1]"), "index bounds", b"T0006")
    byte_read = ("module bytes;u8 fold(slice<u8> a){if(a.len==0){return 0;}"
            "u8 n=a[0];if(n>=32){n=n-32;}return n;}"
            "i32 main(){u8[1] x=[32];auto n=fold(view(x,0,1));return 0;}")
    path.write_text(byte_read)
    assert report(cli, path, "--strict")["unknown"] == 0
    denied(byte_read.replace("n=n-32", "n=0;n=n-32"), "overflow", b"T0001")

    # Keep the extent of a successfully constructed view, without
    # hiding the endpoint arithmetic, bounds or precondition checks.
    exact = """module window;
        void use(slice<u8> x)#requires(x.len==2){}
        void run(slice<u8> a,usize n,usize m){
            if(n>4 || m>4 || a.len<8){return;}
            usize end=n+3;
            use(view(a,n+1,end));
        }
        i32 main(){u8[8] a=[0,1,2,3,4,5,6,7];run(view(a,0,8),1,2);return 0;}
    """
    for prefix in ("", "_mut"):
        valid = exact.replace("slice<u8>", "slice"+prefix+"<u8>").replace("view(", "view"+prefix+"(")
        path.write_text(valid)
        compare(path, "--strict")
        for wrong in (valid.replace("end=n+3", "end=n+4"),
                      valid.replace("end=n+3", "end=m+3"),
                      valid.replace("end=n+3;", "end=n+3;n=m;")):
            traps(wrong, b"T0004")
            for result in compare(path, "--strict", status=1):
                assert any(g["kind"] == "requires" and g["enforcement"] == "blocked"
                           and g["expression"].startswith("use(view") for g in result["obligations"])
        denied(valid.replace("n>4 || ", "").replace(",1,2);return", ",18446744073709551615,2);return"),
               "overflow", b"T0001")
        denied(valid.replace("a.len<8", "a.len<1").replace(",0,8),1,2", ",0,2),1,2"),
               "view bounds", b"T0006")

    # Both installed modules are admitted via the ordinary public import
    # path. Keep the strict scope identical to stage zero's.
    path.write_text("module services; import std.dns; import std.net;")
    direct, other = compare(path, "--strict")
    assert direct["proved"] == other["proved"] and not direct["unknown"]
    assert {g["module"] for g in direct["obligations"]} == {"std.dns", "std.net"}
    timeout, _ = compare(path, "--timeout", "0")
    assert timeout["timeout"] and not timeout["proved"]

    # The trailing width must fit after the chosen offset. Moving the
    # limit one byte back leaves the last element outside the view.
    tail = ("module narrow;u8 at(slice<u8> data,usize i)"
            "#requires(i<=data.len && data.len-i>=4){return data[i+3];}"
            "i32 main(){u8[4] x=[1,2,3,4];auto c=at(view(x,0,4),0);return 0;}")
    path.write_text(tail)
    compare(path, "--strict")
    denied(tail.replace(">=4",">=3").replace("0,4),0","0,4),1"), "index bounds", b"T0006")

    # Checked end = base + count admits end-1 and i<end for this slice
    # only. Keep underflow, overflow and the index as separate guards.
    block = ("module block;u8 last(slice<u8> a,slice<u8> b,usize base,usize count){"
             "if(base>a.len || count<1 || count>a.len-base){return 0;}"
             "usize end=base+count;usize i=base;while(i<end){auto c=a[i];i=i+1;}"
             "return a[end-1];}"
             "i32 main(){u8[2] x=[1,2];auto c=last(view(x,0,2),view(x,0,1),0,2);return 0;}")
    path.write_text(block)
    compare(path, "--strict")
    for before, after in [("a[end-1]", "b[end-1]"), ("a[end-1]", "a[end]"),
                          ("c=a[i]", "c=b[i]"), ("i<end", "i<=end")]:
        denied(block.replace(before, after), "index bounds", b"T0006")
    denied(block.replace("count<1 || ", "").replace("1),0,2", "1),0,0"),
           "overflow", b"T0001")
    denied("module limits;usize f(usize i,u8 n){if(i>=18446744073709551614){return 0;}"
           "return i+1+cast<usize>(n);}i32 main(){auto v=f(18446744073709551613,255);return 0;}",
           "overflow", b"T0001")

    # A checked unsigned field cast keeps its sign on normal return.
    # The length itself may be too large. Prove the two subsequent
    # operations without treating the preceding cast as infallible.
    for result in compare(ROOT/"examples/packets.c100"):
        local = {g["expression"]:g["status"] for g in result["obligations"]
                 if g["module"] == "packets"}
        assert local["cast<i32>(message.size)"] == "unknown"
        assert local["2147483647 - length"] == local["total + length"] == "proved"
    packet = ("module packet;struct Frame{usize size;usize extra;};"
              "i32 sum(i32 total,Frame frame){i32 n=cast<i32>(frame.size);"
              "if(total>2147483647-n){return 0;}return total+n;}"
              "i32 main(){return sum(2147483647,Frame{size:0,extra:1});}")
    denied(packet.replace("total+n", "total+cast<i32>(frame.extra)"), "overflow", b"T0001")
    denied(packet.replace("size:0", "size:2147483648"), "cast", b"T0009")
    denied(packet.replace("return total+n", "total=2147483647;return total+n")
           .replace("sum(2147483647,Frame{size:0", "sum(0,Frame{size:1"), "overflow", b"T0001")
    # An upper bound alone cannot justify adding two negative values.
    denied("module under;i32 sum(i32 x,i32 y){if(x>0-y){return 0;}return x+y;}"
           "i32 main(){return sum(-2147483648,-1);}", "overflow", b"T0001")
    # Re-entering the loop loses the initial zero and any prior guard.
    denied("module again;i32 sum(i32 n){i32 x=0;while(x<2147483647){x=x+n;}return x;}"
           "i32 main(){return sum(2147483646);}", "overflow", b"T0001")

    # The two bracketed guards apply to one immutable snapshot. An
    # unrelated field cannot borrow them, even on the same record.
    delay = ("module wait;struct Time{i64 until;i64 other;};"
             "i32 delay(Time clock,i64 now){if(now<0){return 0;}"
             "i64 until=clock.until;if(now>=until){return 0;}"
             "i64 left=until-now;if(left<1 || left>2147483647){return 0;}"
             "return cast<i32>(left);}i32 main(){"
             "auto n=delay(Time{until:2147483649,other:-9223372036854775808},1);return 0;}")
    path.write_text(delay)
    compare(path, "--strict")
    denied(delay.replace("=until-now", "=clock.other-now"), "overflow", b"T0001")
    denied(delay.replace(">2147483647", ">2147483648"), "cast", b"T0009")

    # A checked loop header applies at the final false condition, never
    # after break. A continuing arm may change either tracked coordinate.
    cursors = ("module cursors;void overwrite(mut usize* p,usize n){*p=n;}"
               "u8 first(slice<u8> x,bool flip){if(x.len<1){return 0;}"
               "usize i=0;usize label=0;while(i<x.len)#invariant(i<=x.len && label<x.len){"
               "BODY}return x[label];}"
               "i32 main(){u8[2] x=[1,2];auto c=first(view(x,0,2),true);return 0;}")
    for body in ("label=x.len;break;",
                 "if(flip){label=x.len;}auto c=x[label];i=i+1;",
                 "if(!flip){}else{label=x.len;}auto c=x[label];i=i+1;",
                 "if(flip){overwrite(&mut label,x.len);}auto c=x[label];i=i+1;"):
        denied(cursors.replace("BODY", body), "index bounds", b"T0006")

    # The explicit continue fails preservation while the fallthrough
    # backedge satisfies both conjuncts on every iteration.
    paired = ("module bad;void scan(usize n,bool flip){usize i=0;usize j=0;"
              "while(i<n)#invariant(i<=n && j<=i){"
              "if(flip){j=n;i=i+1;continue;}i=i+1;}}"
              "i32 main(){scan(2,true);return 0;}")
    traps(paired, b"T0008")
    for result in compare(path, "--strict", status=1):
        edges = [g["enforcement"] for g in result["obligations"]
                 if g["kind"] == "invariant preservation"]
        assert edges == ["blocked", "static"]

    # An arbitrary iteration has a fresh counter. A strict guard proves
    # both the access and the successor, regardless of the input length.
    counter = ("module f;void f(slice<u8> a,slice<u8> b){"
               "if(b.len<a.len){return;}usize i=0;"
               "while(i<a.len)#invariant(i<=a.len){auto byte=b[i];i=i+1;}}")
    path.write_text(counter)
    direct, other = compare(path, "--strict")
    assert direct["proved"] == other["proved"] == 4
    graph = direct["inventory"]["formulas"]
    snapshot, = [t for t in graph["terms"] if t.get("role") == "counter"]
    assert snapshot["type"]["name"] == "usize"
    assert counter[snapshot["source"]["start"]:snapshot["source"]["end"]] == "i"
    goals = direct["obligations"]
    assert [g["kind"] for g in goals] == [
        "invariant entry", "index bounds", "overflow", "invariant preservation"]
    assert all(root["complete"] for root in graph["roots"])
    access = graph["terms"][graph["roots"][1]["predicate"]-1]
    assert access["op"] == "lt" and access["args"][0] == snapshot["id"]
    assert direct == report(cli, path, "--strict")
    timed = report(cli, path, "--timeout", "0")
    assert timed["timeout"] and not timed["proved"]

    for source in (
        "module f;void f(slice<u8> a,usize n){if(a.len<4||n>a.len-4){return;}auto x=a[n+3];}",
        "module f;void f(slice<u8> a){usize i=0;while(i<a.len){auto b=view(a,0,i);i=i+1;}}",
        "module f;void f(u32 n){u32 i=0;while(i<n)#invariant(i<=n){i=i+1;}}",
    ):
        path.write_text(source)
        for result in compare(path, "--strict"):
            assert result["proved"] and not result["unknown"]

    # The length guard protects this offset only after its own addition
    # returned normally. A later index proof must never erase that guard.
    path.write_text("module f;void f(slice<u8> a,usize n){if(a.len!=n+4){return;}auto x=a[n+3];}")
    direct, other = compare(path, "--strict", status=1)
    for result in (direct, other):
        assert [(g["kind"], g["status"]) for g in result["obligations"]] == [
            ("overflow", "unknown"), ("overflow", "proved"), ("index bounds", "proved")]

    # No assignment, exit, alias or nested loop may carry the guard into
    # a later read of a different value. The inner loop examples trap on
    # the second trip around the loop, even before another write.
    loop = ("module f;void overwrite(mut usize* p,usize n){*p=n;}"
            "void f(slice<u8> a,slice<u8> b,bool change){usize i=0;BODY}"
            "i32 main(){u8[2] x=[1,2];f(view(x,0,2),view(x,0,1),true);return 0;}")
    for body in (
        "while(i<a.len){i=a.len;auto x=a[i];}",
        "while(i<a.len){if(change){i=a.len;}auto x=a[i];i=i+1;}",
        "while(i<a.len){usize j=0;while(j<2){auto x=a[i];i=a.len;j=j+1;}return;}",
        "while(i<a.len){usize j=0;while(j<2 && a[i]!=0){i=a.len;j=j+1;}return;}",
        "while(i<a.len){overwrite(&mut i,a.len);auto x=a[i];i=i+1;}",
        "while(i<a.len){auto x=b[i];i=i+1;}",
        "while(i<=a.len){auto x=a[i];i=i+1;}",
        "while(i<a.len){auto x=a[i+1];i=i+1;}",
        "while(i<a.len){i=i+1;}auto x=a[i];",
        "while(i<a.len){i=a.len;break;}auto x=a[i];",
        "if(a.len>b.len && !change){return;}usize k=1;auto x=b[k];",
        "if(a.len!=b.len+1){return;}auto x=a[b.len+1];",
        "if(a.len<b.len+1 || !change){return;}auto x=a[b.len+1];",
    ):
        denied(loop.replace("BODY", body), "index bounds", b"T0006")

    denied("module f;void f(u64 n){u64 i=n;while(i<=n){i=i+1;}}"
           "i32 main(){f(18446744073709551615);return 0;}", "overflow", b"T0001")
    denied("module f;void f(u16 n){if(n>256){return;}auto x=cast<u8>(n);}"
           "i32 main(){f(256);return 0;}", "cast", b"T0009")

    # A changed starting value fails the base case. A non-unit jump
    # can violate preservation on continue even if fallthrough is safe.
    invariant = ("module f;void f(u32 n){u32 i=0;while(i<n)#invariant(i<=n){"
                 "if(i==1){i=i+2;continue;}i=i+1;}}")
    for source, kind in ((invariant, "invariant preservation"),
                         (invariant.replace("i=0", "i=1"), "invariant entry")):
        path.write_text(source)
        for result in compare(path, "--strict", status=1):
            assert any(g["kind"] == kind and g["enforcement"] == "blocked"
                       for g in result["obligations"])

    # These premises are stronger than the old inventory could retain.
    # A callee can rewrite a mutable slice's elements but not its length.
    projected = ROOT/"examples/seed_mutable.c100"
    direct, _ = compare(projected)
    checks_by_expr = {g["expression"]:g["status"] for g in direct["obligations"]}
    for expression in ("view_mut(tail, 1, tail.len)", "tail[0]", "tail[1]"):
        assert checks_by_expr[expression] == "proved"
    for cc in (zero, cli):
        subprocess.run([cc,"run",projected], capture_output=True, check=True, timeout=30)

    # A false disjunction excludes the empty input. Changing it to a
    # conjunction leaves that input possible, as a concrete call shows.
    guard = read.replace("BODY","if(a.len==0 || a.len>b.len){return 0;}usize p=a.len-1;return a[0];")
    path.write_text(guard)
    direct, _ = compare(path)
    assert direct["proved"] == 4 and not direct["unknown"]
    denied(guard.replace("||", "&&").replace("view(x,0,2)", "view(x,0,0)"), "overflow", b"T0001")

    path.write_text(narrow + "i32 main(){return 0;}")
    unit = subprocess.check_output([cli,"emit-llvm",path], timeout=30)
    start = narrow.index("cast<i8>(n)")
    end = start + len("cast<i8>(n)")
    assert f"i32 9, i32 {start}, i32 {end})".encode() in unit

    for guard, n in (("n>127 || n< -129", -129), ("n>128 || n< -128", 128)):
        source = ("module signed;i8 f(i32 n){if(" + guard +
                  "){return -1;}return cast<i8>(n);}i32 main(){auto x=f(" + str(n) + ");return 0;}")
        traps(source, b"T0009")
        blocked, _ = compare(path, "--strict", status=1)
        assert any(g["kind"] == "cast" and g["enforcement"] == "blocked"
                   for g in blocked["obligations"])

    traps(SIGNED_WRITES.replace("guarded(42)", "guarded(0)"), b"T0003")
    direct, reference = compare(path)
    # The inventory can omit a formula for the mutated formal, while
    # the mandatory snapshot proof still establishes both assertions.
    for data in (direct, reference):
        assert [(g["kind"],g["status"],g["enforcement"]) for g in data["obligations"]] == [
            ("check","unknown","guarded"), ("prove","proved","static"), ("prove","proved","static")]
    timed, _ = compare(path, "--timeout", "0", status=1)
    assert timed["timeout"] and not timed["proved"]
    stale = SIGNED_WRITES.replace("old>0", "x>0")
    path.write_text(stale)
    start = stale.index("#prove(x>0);")
    for cc in (zero, cli):
        rejected = subprocess.run([cc,"check",path,"--json"], capture_output=True, timeout=30)
        assert rejected.returncode == 1
        first = json.loads(rejected.stdout)["diagnostics"][0]
        assert (first["code"],first["start"],first["end"]) == ("E0701",start,start+len("#prove(x>0);"))

    traps(GUARD, b"T0003")
    guarded, _ = compare(path)
    assert guarded["proved"] == 2
    assert any(g["kind"] == "check" and g["enforcement"] == "guarded" for g in guarded["obligations"])
    # An unrelated disequality, different width, mutation or alias can
    # leave the true upper endpoint reachable on the success path.
    for premise, write, value in [
            ("x!=126", "", 127), ("x!=-128", "", 127), ("cast<i16>(x)!=32767", "", 127),
            ("x!=127", "x=127;", 0), ("x!=127", "auto p=&mut x;*p=127;", 0)]:
        source = ("module endpoints; i8 inc(i8 x){if(" + premise + "){" + write +
                  "return x+1;}return x;} i32 main(){auto y=inc(" + str(value) + ");return 0;}")
        traps(source, b"T0001")
        blocked, _ = compare(path, "--strict", status=1)
        assert any(g["kind"] == "overflow" and g["enforcement"] == "blocked"
                   for g in blocked["obligations"]), source
    # A proved constructor or single-return callee fixes the exit only
    # when no nested propagation can change the tag. At zero budget
    # neither exit is pruned. Compare exact source paths and ordinals.
    path.write_text("""module tag;
        #terminates Option<u8> no() {return None;}
        #terminates Option<u8> hop() #ensures(true){return Some(no()?);}
        #terminates Option<u8> hidden() {return Some(None?);}
        #terminates Option<u8> opaque() #ensures(true){return Some(hidden()?);}
        #terminates Option<u8> present() #ensures(true){return Some(Some(1)?);}
        #terminates Option<u8> absent() #ensures(true){return Some(None?);}
        #terminates Result<u8,bool> error() #ensures(true){return Ok(Err(false)?);}
        #terminates Result<u8,bool> success() #ensures(true){return Ok(Ok(42)?);}
        #terminates Result<u8,bool> pass(Result<u8,bool> x,bool g)
            #requires(g) #ensures(g){return Ok(x?);}
    """)
    for flags, exits, status in [(("--strict",),18,0), (("--timeout","0"),23,1)]:
        actual, expected = compare(path, *flags, status=status)
        assert len(actual["obligations"]) == exits
        assert actual["obligations"] == expected["obligations"]
        assert [f["exits"] for f in actual["inventory"]["functions"]] == [
            f["exits"] for f in expected["inventory"]["functions"]]

    # The ordinary profiles retain payload traps and failure epilogues.
    def run(*args):
        return subprocess.run(args, capture_output=True, timeout=30)

    for clause, body, code in [("#ensures(false)", "None?", "T0005"),
                               ("", "Some(1/0)?", "T0002")]:
        path.write_text("module guard;Option<i32> f()" + clause + "{return Some(" + body +
                        ");}i32 main(){auto v=f();return 0;}")
        ref = run(zero, "run", path)
        assert ref.returncode == 101 and ref.stderr.startswith(code.encode())
        for args in [("eval", path, "main"), ("run", path, "--opt", "0"), ("run", path, "--opt", "2")]:
            emitted = run(cli, *args)
            assert (emitted.returncode, emitted.stdout, emitted.stderr) == (101, b"", ref.stderr)
        path.write_text(path.read_text().replace("Option<i32>", "#terminates Option<i32>"))
        for cc in (zero, cli):
            refused = run(cc, "check", path)
            assert refused.returncode == 1 and b"E0700" in refused.stderr
        denied = run(cli, "prove", path, "--json")
        assert denied.returncode == 1 and b'"inventory"' not in denied.stdout

    # Direct construction and propagation bind immutable payloads.
    # Mutating the Boolean parameter must not change its entry snapshot.
    tagged = """module flow;
        #terminates i32 payload(){
            Result<i32,bool> r=Ok(41);
            match(r) {
                Ok(x)=>{#prove(x==41);return x+1;}
                Err(e)=>{#prove(false);return 0;}
            }
        }
        #terminates Option<i32> copy(Option<i32> r, bool g) #requires(g) #ensures(g) {
            g=false;
            i32 a=r?;
            match(r) {
                Some(b)=>{#prove(a==b);return Some(a);}
                None=>{#prove(false);return None;}
            }
        }
        Option<bool> short_circuit(bool b) #ensures(!b) {
            bool result_value=b && None?;
            return Some(result_value);
        }
    """
    path.write_text(tagged)
    for flags, status in [((),0), (("--strict",),1), (("--timeout","0"),1)]:
        actual, expected = compare(path, *flags, status=status)
        # Site numbering can differ because the seed selects ungenerated
        # sites immediately. Check site content above and path details here.
        def paths(result):
            return [{k:v for k,v in row.items() if k!="siteId"} for row in result["obligations"]]
        assert paths(actual) == paths(expected)
        assert actual["proved"] == (0 if "--timeout" in flags else 8)
    # Rewriting a matched value creates a fresh snapshot. A saved copy
    # of either payload still denotes the old value on this continuation.
    revised = (tagged.replace("#prove(x==41);", "x=0;#prove(x==0);")
               .replace("#prove(a==b);", "i32 old=a;a=0;#prove(old==b);"))
    path.write_text(revised)
    actual, expected = compare(path)
    assert actual["proved"] == expected["proved"] == 8
    assert all(g["status"] == "proved" for g in actual["obligations"]
               if g["function"] in ("copy","payload"))
    path.write_text(revised + "i32 main(){auto saved=copy(Some(9),true);return payload()+41;}")
    for cc in (zero, cli):
        assert run(cc,"run",path).returncode == 42

    app = tagged + "i32 main(){auto a=copy(None,true);return payload();}"
    path.write_text(app)
    assert run(zero,"run",path).returncode == 42
    for level in ("0","2"):
        assert run(cli,"run",path,"--opt",level).returncode == 42
    edits = [
        ("Ok(41)", "Ok(43)"), ("Ok(41)", "Err(false)"),
        ("x==41", "x==42"), ("return x+1", "return x+2147483647"),
        ("match(r) {", "r=Err(false);match(r) {"),
        ("#prove(x==41);", "x=42;#prove(x==41);"),
        ("#prove(x==41);", "x=2147483647;#prove(x==2147483647);"),
        ("#prove(x==41);", "auto ref=&mut x; *ref=42;#prove(x==41);"),
        ("i32 a=r?;", "i32 a=r?;r=None;"),
        ("i32 a=r?;", "i32 a=r?;a=0;"),
        ("i32 a=r?;", "i32 a=1; if(g){i32 discarded=r?;}"),
        ("g=false;", "g=false;#prove(g);"),
        ("#requires(g)", "#requires(!g)"), ("#ensures(g)", "#ensures(!g)"),
        ("#prove(a==b);", "{i32 a=1;#prove(a==b);}"),
        ("#prove(a==b);", "{i32 b=1;#prove(a==b);}"),
        ("#prove(a==b);", "auto ref=&mut b; *ref=1;#prove(a==b);"),
        ("#prove(a==b);", "b=0;#prove(a==b);"),
        ("#prove(a==b);", "if(a>0){a=0;}#prove(a==b);"),
        ("#prove(a==b);", "#prove(a!=b);"),
    ]
    with subprocess.Popen([cli.with_name("c100-ir"),"--live",path], text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, env={"PATH":""}) as child:
        def request(command):
            print(command, file=child.stdin, flush=True)
            return json.loads(child.stdout.readline())

        try:
            assert json.loads(child.stdout.readline())["ok"]
            for old, new in edits:
                path.write_text(app.replace(old,new,1))
                diagnostics = []
                for cc in (zero, cli):
                    result = run(cc,"check",path,"--json")
                    assert result.returncode == 1, (cc,old,new)
                    diagnostics.append(json.loads(result.stdout)["diagnostics"][0]["code"])
                assert diagnostics[0] == diagnostics[1]
                report_error = run(cli,"prove",path,"--json")
                assert report_error.returncode == 1 and b'"inventory"' not in report_error.stdout
                failure = request("reload 1")
                assert not failure["ok"] and failure["diagnostics"][0]["code"] == diagnostics[0]
                assert request("call main")["value"] == 42
            path.write_text(app.replace("41","42"))
            assert request("reload 1")["revision"] == 2
            assert request("call main")["value"] == 43
            print("quit", file=child.stdin, flush=True)
            assert child.wait(timeout=5) == 0
        finally:
            if child.poll() is None:
                child.kill()

    # A continue reaches the same clauses as a normal iteration end.
    # A break or return does not. Sites are selected in both cases.
    def ordered(data):
        return [(g["kind"],g["start"],g["mandatory"]) for g in data["obligations"]]

    for body, edges in [("if(side){continue;}",2), ("if(side){continue;}else{continue;}",2),
                        ("if(true){continue;}",1), ("if(false){continue;}",1),
                        ("continue;",1), ("break;",0), ("return i;",0)]:
        path.write_text("""module sites;
            #pure #terminates u32 via(u32 n,bool side){
                u32 i=0;
                while(i<n)#invariant(i<=n)#decreases(n-i){
                    i=i+1;
            """ + body + "}return i;}")
        direct, other = compare(path, "--strict")
        assert ordered(direct) == ordered(other)
        for kind in ("invariant preservation","decreases"):
            selected = [s for s in direct["inventory"]["sites"] if s["kind"] == kind]
            assert len(selected) == 1 and selected[0]["generated"] == edges
            if edges == 2:
                goals = [g for g in direct["obligations"] if g["siteId"] == selected[0]["id"]]
                assert [g["path"][0][2] for g in goals] == [True, False]
        assert direct["inventory"]["siteCounts"]["notGenerated"] == (2 if not edges else 0)
        if edges == 2:
            timed, _ = compare(path, "--timeout", "0", status=1)
            assert timed["inventory"]["symbolic"]["timeout"] == len(direct["obligations"])

    # The header and entry both evaluate checked invariant expressions.
    # Preserve source order and restore the enclosing loop on inner exit.
    path.write_text("""module sites;
        u32 nested(u32 n,bool inner,bool outer) {
            u32 i=0;
            while(i<n)#invariant(i<=n)#invariant(i+1<=n) {
                i=i+1;
                while(i<n)#invariant(i<=n) {
                    i=i+1;
                    if(inner){continue;}
                }
                if(outer){continue;}
            }
            return i;
        }
    """)
    direct, other = compare(path)
    assert ordered(direct) == ordered(other)
    steps = [s for s in direct["inventory"]["sites"] if s["kind"] == "invariant preservation"]
    assert [s["generated"] for s in steps] == [2,2,2]
    assert any(s["kind"] == "overflow" and s["generated"] == 4
               for s in direct["inventory"]["sites"])

    # A scoped allocation can exhaust resources even when ownership
    # guarantees that every exit releases the arena.
    regions = ROOT/"examples/regions.c100"
    direct, _ = compare(regions)
    allocation, = [g for g in direct["obligations"] if g["kind"] == "allocation"]
    assert allocation["analysis"] == "unsupported" and allocation["enforcement"] == "guarded"
    strict = report(cli, regions, "--strict", status=1)
    assert strict["obligations"][allocation["id"]-1]["enforcement"] == "blocked"

    # Keep the opaque call separate from the corresponding equality.
    graph = counted["inventory"]["formulas"]
    premise = next(checks.chain(graph, graph["roots"][-1]))
    assert premise["role"] == "callee-ensures"
    left, right = graph["terms"][premise["test"]-1]["args"]
    assert graph["terms"][left-1]["role"] == "call-result"
    assert graph["terms"][right-1]["value"] == "17"
    for bad in (count.read_text().replace("== 17", "== 18"),
                count.read_text().replace("== 17", "== count_to(18)"),
                count.read_text().replace("result == n", "result <= n"),
                count.read_text().replace(" #terminates", "")):
        path.write_text(bad)
        failure = report(cli, path, "--strict", status=1)
        assert failure["obligations"][-1]["enforcement"] == "blocked"
    path.write_text(count.read_text().replace("return i;", "return 0;"))
    failed = subprocess.run([cli,"prove",path,"--json"],capture_output=True)
    assert failed.returncode == 1 and b'"inventory"' not in failed.stdout

    # Check both nesting orders, exact divisors and independent floors.
    # For K=3, q(q(0,2),2) is 0. Rounding only at the end gives 1.
    source = """module sites;
        #pure u32 q(u32 a,u32 b) #requires(a<=b) #ensures(a<=result && result<=b) {
            return a+(b-a)/3;
        }
        #pure u32 part(u32 a,u32 b) #requires(a<=b) #ensures(a<=result && result<=b) {
            return q(q(a,b),b);
        }
        void verify(){#check(part(0,2)==0);}
    """
    for bits, divisor in [(8,1), (8,3), (16,5), (32,2), (32,3), (32,2147483647)]:
        maximum = (1 << bits)-1
        for upper in [False, True]:
            assertions = []
            for lo, hi in [(0,2), (2,12), (maximum,maximum), (maximum-7,maximum), (0,maximum)]:
                mid = lo+(hi-lo)//divisor
                value = mid+(hi-mid)//divisor if upper else lo+(mid-lo)//divisor
                assertions.append(f"#check(part({lo},{hi})=={value});")
            body = source.replace("u32",f"u{bits}").replace("/3",f"/{divisor}")
            if not upper:
                body = body.replace("q(q(a,b),b)","q(a,q(a,b))")
            path.write_text(body.replace("#check(part(0,2)==0);","".join(assertions)))
            checked = report(cli, path, "--strict")
            assert checked["proved"] == len(checked["obligations"])
    for original, changed, target in (
            ("==0","==1","check"), ("a+(b-a)/3","a+((b-a)+2)/3","check"),
            ("q(q(a,b),b)","q(q(b,a),b)","requires"), ("/3","/0","nonzero divisor"),
            ("q(q(a,b),b)","q(q(a,b),a)","requires"),
            ("result<=b) {\n            return q","result==b) {\n            return q","ensures")):
        path.write_text(source.replace(original,changed))
        failure = report(cli, path, "--strict", status=1)
        assert any(g["kind"] == target and g["enforcement"] == "blocked"
                   for g in failure["obligations"]), changed
    path.write_text("""module sites;
        i32 wide(){u32 n=4294967295; auto square=n*n; return cast<i32>(n);}
    """)
    for wide in compare(path, "--strict", status=1):
        assert [(g["kind"],g["status"],g["enforcement"]) for g in wide["obligations"]] == [
            ("overflow","refuted","blocked"), ("cast","refuted","blocked")]

    tagged_records(path, cli, zero, compare)
    async_proofs(path, cli, zero)
    # Each return evaluates its own copy of the postcondition.
    # The nested overflow and the predicate must share the exit span.
    exits = ("module exits;i32 choose(i32 n,bool b)#ensures(result+1>0){"
             "if(b){return n;}return 3;}")
    path.write_text(exits)
    for result in compare(path):
        for kind in ("overflow", "ensures"):
            issued = [g["exit"]["site"] for g in result["obligations"] if g["kind"] == kind]
            assert sorted(exits[g["start"]:g["end"]] for g in issued) == ["return 3;", "return n;"]

    # A cold call establishes its entry guards only. On successful
    # completion the postcondition refers to this handle's snapshot.
    from test_async_metadata import PROGRAM, PRIVATE, FORWARD, CANCELLED
    for task, count, blocked in [(PROGRAM,7,4), (PRIVATE,3,0), (FORWARD,7,1), (CANCELLED,2,1)]:
        path.write_text(task)
        direct, other = compare(path, "--strict", status=int(bool(blocked)))
        assert direct["progress"] == other["progress"]
        assert direct["inventory"]["symbolic"] == other["inventory"]["symbolic"]
        assert direct["proved"] == count
        assert direct["inventory"]["enforcement"]["blocked"] == blocked
        exhausted, reference = compare(path, "--timeout", "0", status=1)
        assert exhausted["proved"] == 0 and exhausted["timeout"]
        assert exhausted["inventory"]["symbolic"] == reference["inventory"]["symbolic"]
        assert all(g["enforcement"] == "blocked" for g in exhausted["obligations"] if g["mandatory"])
        if task == PROGRAM:
            graph = direct["inventory"]["formulas"]
            premise, = [f for f in graph["facts"] if f["role"] == "callee-ensures"]
            source, basis = premise["source"], premise["basis"]
            assert task[source["start"]:source["end"]] == "await child"
            assert task[basis["start"]:basis["end"]] == "#ensures(result==x+1)"
            timer = next(g for g in direct["obligations"] if g["kind"] == "timer deadline")
            assert premise not in checks.chain(graph, graph["roots"][timer["id"]-1])
            assert premise in checks.chain(graph, graph["roots"][-1])

    worker = folder/"job.c100"
    worker.write_text("""module job;
        pub async i32 id(i32 n) #requires(n==41) #ensures(result==n+1) {
            await yield_now();return n+1;
        }
    """)
    path.write_text("""module sites;
        import job;
        async i32 answer(){
            scope {
                auto child=spawn job.id(41);
                i32 z=await child;
                #prove(z==42);
                return z;
            }
        }
    """)
    direct, other = compare(path)
    assert direct["inventory"]["symbolic"] == other["inventory"]["symbolic"]
    graph = direct["inventory"]["formulas"]
    fact, = [f for f in graph["facts"] if f["role"] == "callee-ensures"]
    assert fact["source"]["module"] == "sites" and fact["basis"]["module"] == "job"
    worker.write_text(worker.read_text().replace("result==n+1", "result==n+2"))
    rejected = subprocess.run([cli,"check",path],capture_output=True)
    assert rejected.returncode == 1 and b"E0701" in rejected.stderr

    path.write_text("""module sites;
        async i32 id(i32 n) #ensures(result==n) {await yield_now();return n;}
        async i32 answer() {
            auto a=id(41); auto b=id(1);
            i32 first=await a; i32 last=await b;
            #prove(first==41); #prove(last==1);
            #check(first==41); #check(last==1);
            return first;
        }
    """)
    direct, other = compare(path)
    assert all(g["status"] == "proved" for g in direct["obligations"] if g["kind"] in ("check","prove"))
    assert direct["inventory"]["symbolic"] == other["inventory"]["symbolic"]
    path.write_text(path.read_text().replace("#prove(first==41)", "#prove(first==1)"))
    rejected = subprocess.run([cli,"check",path],capture_output=True)
    assert rejected.returncode == 1 and b"E0701" in rejected.stderr

    path.write_text("""module sites;
        type Op=fn(i32)->i32;
        i32 apply(Op f, i32 x){return f(x);}
        i32 allocate(){auto p=alloc(3);auto x=*p;free(p);return x;}
        i32 square(i32 x){return x*x;}
        void fail(){#check(false);}
        void pruned(){if(false){#prove(false);} #check(true || 1/0==2);}
    """)
    ordinary, other = compare(path)
    assert ordinary["inventory"]["symbolic"] == other["inventory"]["symbolic"]
    strict, _ = compare(path, "--strict", status=1)
    assert strict["inventory"]["enforcement"]["blocked"] == 4
    assert ordinary["inventory"]["symbolic"] == strict["inventory"]["symbolic"]
    assert {s["kind"] for s in strict["inventory"]["sites"] if not s["generated"]} == {
        "prove", "nonzero divisor", "division overflow"}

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
    for args in (["--strict","--strict"],["--timeout","01"],["--timeout","0","--timeout","0"],
                 ["--strict","--timeout","-1"],["--timeout","0","--strict","--strict"],
                 ["--certify","zero","-o",pin,"--strict","--timeout","0"],
                 ["--certificate-coverage","--strict","--strict"],
                 ["--certify","zero","-o",pin,"--timeout","0"]):
        p = subprocess.run([cli,"prove",path,"--json",*args],capture_output=True)
        assert p.returncode==2 and not p.stdout, args
    # An accounting limit cannot silently drop the suffix of the report.
    path.write_text("module sites;void f(){" + "#check(true);"*21001 + "}")
    too_large = subprocess.run([cli,"prove",path,"--json"],capture_output=True,timeout=30)
    assert too_large.returncode and b'"inventory"' not in too_large.stdout
    print("Standalone obligation inventory, strict and zero budgets, typed sites, formulas and locked imports passed")


def proofs(doc):
    return occurrences({"obligations": [g for g in doc["obligations"] if g["status"] == "proved"]})


def compare_tool(path, cold, new):
    # Both must select the same operations, even when their
    # branch traversal generates different numbers of checks.
    def selected(doc):
        return Counter(row[:-1] for row in sites(doc).elements())
    assert selected(cold) == selected(new), (path, selected(cold)-selected(new),
                                             selected(new)-selected(cold))
    for established, peer in ((cold, new), (new, cold)):
        denied = occurrences({"obligations": [g for g in peer["obligations"]
                                              if g["status"] == "refuted"]})
        overlap = proofs(established) & denied
        assert not overlap, (path, "proved and refuted", overlap)
    return {
        "stageZeroOnly": sum((occurrences(cold)-occurrences(new)).values()),
        "standaloneOnly": sum((occurrences(new)-occurrences(cold)).values()),
        "stageZeroOnlyProved": sum((proofs(cold)-proofs(new)).values()),
        "standaloneOnlyProved": sum((proofs(new)-proofs(cold)).values()),
    }


def compiler_report(cli, zero):
    """Check source-level joins at scale, including the upper VM bank columns."""
    checks.CC = cli
    path = ROOT/"compiler/seed.c100"
    new = checks.report(path, timeout=120)
    inv = new["inventory"]
    result = subprocess.run([zero, "prove", path, "--json"], cwd=ROOT, capture_output=True, timeout=120)
    assert result.returncode == 0, (result.stderr[:300], result.stdout[:300])
    cold = json.loads(result.stdout)
    assert cold["inventory"]["symbolic"] == checks.tally(cold["obligations"])
    delta = compare_tool(path, cold, new)
    graph = inv["formulas"]
    assert graph["nodeLimit"] == 308000 and graph["omitted"] == 0
    assert len(graph["terms"]) > 131072 and len(graph["facts"]) > 0
    assert inv["siteCounts"]["generated"] and inv["symbolic"]["total"]
    print(json.dumps({"tree": "compiler as ordinary source", "sites": inv["siteCounts"],
                      "terms": len(graph["terms"]), "facts": len(graph["facts"]),
                      "standalone": inv["symbolic"], "stageZero": cold["inventory"]["symbolic"],
                      "changes": delta}))
    fact_capacity(cli)


def fact_capacity(cli):
    # A full final row must preserve its predecessor, polarity and
    # context even above the former 43,000-row boundary.
    check = "#check(" + " && ".join(["x"]*10) + ");"
    last = "#check(" + " || ".join(["x"]*10) + ");"
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/"capacity.c100"
        # Each call has a fresh result. Searching all earlier unrelated
        # comparisons on every visit used to exhaust the analysis budget.
        clause = "if(opaque(x)==0){return 1;}"
        path.write_text("module capacity;i32 opaque(i32 x){i32 y=x;return y;}" +
                        "".join(f"i32 f{i}(i32 x){{{clause*180}return 0;}}" for i in range(46)))
        checks.CC = cli
        data = checks.report(path, timeout=120)
        assert not data["obligations"] and len(data["inventory"]["functions"]) == 47
        source = "module capacity;" + "".join(
            f"void f{i}(bool x){{{check*50}}}" for i in range(103))
        source += f"void tail(bool x){{{check*49}{last}}}"
        path.write_text(source)
        checks.CC = cli
        data = checks.report(path, timeout=120)
        graph = data["inventory"]["formulas"]
        facts = graph["facts"]
        assert len(facts) == 52000 and graph["omitted"] == 0
        for i, fact in enumerate(facts[-10:], 51991):
            assert fact["id"] == i and fact["functionId"] == 104
            assert fact["previous"] == 51990 and fact["role"] == "source"
            assert fact["positive"] == (i == 52000)

    # 86,000 events plus 998 assignments, one check and a closing
    # brace. The final token is well above 2**18. Keep the exact
    # source slice and the unknown guard after unpacking the tag.
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/"events.c100"
        prefix = "module events;" + "".join(
            f"void f{i}(bool x){{" + "x=x;"*999 + "}" for i in range(86))
        source = prefix + "void g(bool x){" + "x=x;"*998 + "#check(x);}"
        path.write_text(source)
        data = checks.report(path, timeout=120)
        goal, = data["obligations"]
        assert goal["function"] == "g" and goal["status"] == "unknown"
        assert goal["enforcement"] == "guarded"
        assert source[goal["start"]:goal["end"]] == "#check(x);"

    # Reach each limit independently and require atomic failure.
    cases = [("events", 87000, 87, "x=x;"*999 + "#check(x);"),
             ("terms", 256000, 65, ("#check(" + "!"*32 + "x);")*128),
             ("facts", 52000, 105, check*50)]
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/"overflow.c100"
        for resource, limit, functions, body in cases:
            path.write_text("module overflow;"+"".join(
                f"void f{i}(bool x){{{body}}}" for i in range(functions)))
            run = subprocess.run([cli, "prove", path, "--json"], capture_output=True, timeout=120)
            assert run.returncode == 1, (run.stderr[:500], run.stdout[:500])
            rejected = json.loads(run.stdout)
            assert not rejected["ok"] and "inventory" not in rejected and "obligations" not in rejected
            error, = rejected["diagnostics"]
            assert error["code"] == "E0200" and error["resource"] == "inventory-"+resource
            assert error["limit"] == limit and error["requested"] == limit+1


def tooling_report(cli, zero, baseline):
    """Compare tool inventories, retaining differences in path multiplicity."""
    paths = sorted((ROOT/"tools").rglob("*.c100")) + [ROOT/"compiler/build.c100"]
    compilers = {"stageZero": zero, "standalone": cli}
    if baseline:
        compilers["baseline"] = baseline
    counts = {name: Counter() for name in compilers}
    changes = Counter()
    files = {}

    with TemporaryDirectory() as tmp:
        # Only rounding imports a local tool. Exposing the checkout as
        # the project root would also shadow the installed std directory.
        imports = Path(tmp)/"tools"
        imports.mkdir()
        (imports/"ieee.c100").write_bytes((ROOT/"tools/ieee.c100").read_bytes())
        for path in paths:
            reports = {}
            for name, compiler in compilers.items():
                args = ["--root", tmp] if path == ROOT/"tools/rounding.c100" else []
                result = subprocess.run([compiler, "prove", path, "--json", *args], cwd=ROOT,
                                        capture_output=True, timeout=90)
                assert result.returncode == 0, (path, name, result.stderr[:300], result.stdout[:300])
                data = json.loads(result.stdout)
                if name != "stageZero":
                    checks.check_graph(data)
                tally = data["inventory"]["symbolic"]
                assert tally == checks.tally(data["obligations"])
                counts[name].update(tally)
                counts[name]["selected"] += data["inventory"]["siteCounts"]["selected"]
                reports[name] = data
            cold = reports["stageZero"]
            new = reports["standalone"]
            delta = compare_tool(path, cold, new)
            if baseline:
                old = reports["baseline"]
                prior, current = proofs(old), proofs(new)
                lost = prior - current
                # The key includes the enclosing function, source and
                # exit, but repeated visits can follow different paths.
                # Report a lower bound without assuming path identity.
                decreased = occurrences(old) - occurrences(new)
                delta.update(gained=sum((current-prior).values()), lost=sum(lost.values()),
                             lostBeyondPruning=sum((lost-decreased).values()))
            changes.update(delta)
            if any(delta.values()):
                files[str(path.relative_to(ROOT))] = delta
    print(json.dumps({"tree": "tools and bootstrap coordinator", "entries": len(paths),
                      "totals": counts, "changes": changes, "files": files}, indent=2))


def coverage(cli, zero, baseline, tree='examples'):
    """Compare symbolic decisions only where every compiler issued an inventory."""
    compilers = {"after": cli, "stageZero": zero}
    if baseline:
        compilers["before"] = baseline
    paths = sorted((ROOT/tree).rglob("*.c100"))
    totals = {name: Counter() for name in compilers}
    missing = {name: [] for name in compilers}
    changes = []
    differences = {}
    unknown = Counter()

    def proved(data):
        return occurrences({"obligations": [g for g in data["obligations"] if g["status"] == "proved"]})

    def compare_proofs(name, left, right):
        # Count source occurrences with multiplicity, independently of
        # obligation IDs and the order of branch traversal.
        delta = proved(left) - proved(right)
        differences.setdefault(name, Counter()).update(k[0] for k in delta.elements())

    for path in paths:
        reports = {}
        refusals = {}
        project = ROOT/"examples/project"
        root = ["--root", project] if project in path.parents else []
        for name, cc in compilers.items():
            run = subprocess.run([cc,"prove",path,"--json",*root],cwd=ROOT,capture_output=True,timeout=30)
            assert run.returncode in (0,1), (name,path,run.stderr[:300])
            data = json.loads(run.stdout) if run.stdout else {}
            if "inventory" not in data:
                assert run.returncode == 1
                missing[name].append(str(path.relative_to(ROOT)))
                if name == "before":
                    continue
                # The ordinary proof command cannot authorize a foreign
                # implementation. Refuse to count a missing inventory for
                # any other reason, even if both compilers fail together.
                assert data.get("schema") == 1 and data.get("ok") is False, (path, run.stderr[:400])
                diag, = data["diagnostics"]
                assert diag["code"] == "E0600", (path, diag)
                span = diag["start"], diag["end"]
                assert path.read_bytes()[span[0]:span[1]].startswith(b"#extern_c "), (path, span)
                refusals[name] = span
                continue
            if name != "stageZero":
                checks.check_graph(data)
            assert data["inventory"]["symbolic"] == checks.tally(data["obligations"])
            reports[name] = data
        if "after" not in reports or "stageZero" not in reports:
            assert "after" in refusals and refusals["after"] == refusals.get("stageZero"), (path, refusals)
            continue
        new, reference = reports["after"], reports["stageZero"]
        assert sites(reference) == sites(new), path
        assert occurrences(reference) == occurrences(new), path
        # The earlier installation is optional and can lack a feature.
        # Enforce this release gate even when it issued no report.
        lost = proved(reference) - proved(new)
        if lost:
            raise AssertionError((path, "stage-zero-only proofs", lost))
        if len(reports) < len(compilers):
            continue
        for name, data in reports.items():
            totals[name].update(data["inventory"]["symbolic"])
            totals[name]["reports"] += 1
            totals[name]["selected"] += data["inventory"]["siteCounts"]["selected"]
        compare_proofs("stageZeroOnly", reference, new)
        compare_proofs("standaloneOnly", new, reference)
        if baseline:
            compare_proofs("gained", new, reports["before"])
            compare_proofs("lost", reports["before"], new)
        unknown.update(g["kind"] for g in new["obligations"] if g["status"] == "unknown")
        if baseline and reports["before"]["inventory"]["symbolic"] != new["inventory"]["symbolic"]:
            changes.append(str(path.relative_to(ROOT)))
    assert missing["stageZero"] == missing["after"] and totals["after"]["reports"]
    if tree == "bench":
        # An unexpected adapter requirement cannot silently shrink the
        # compiler comparison, even when both tools agree on refusal.
        adapters = ["bench/mesh_run.c100", "bench/worker_sample.c100"]
        assert missing["after"] == adapters, missing
        assert totals["after"]["reports"] == len(paths) - len(adapters)
    print(json.dumps({"tree":tree,"entries":len(paths),"withoutInventory":missing,
                      "common":totals,"changed":changes,"provedDifferences":differences,
                      "standaloneUnknown":unknown},indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--zero", type=Path, required=True)
    parser.add_argument("--examples", action="store_true", help="compare all example sites and occurrences")
    parser.add_argument("--tools", action="store_true", help="compare tool and coordinator proof inventories")
    parser.add_argument("--benchmarks", action="store_true", help="also compare standalone benchmark proofs")
    parser.add_argument("--baseline", type=Path, help="compare example coverage with an earlier installation")
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        exercise(Path(folder),args.cli.resolve(),args.zero.resolve())
    if args.examples or args.baseline:
        coverage(args.cli.resolve(), args.zero.resolve(), args.baseline.resolve() if args.baseline else None)
    if args.benchmarks:
        coverage(args.cli.resolve(), args.zero.resolve(), None, "bench")
    if args.tools:
        compiler_report(args.cli.resolve(), args.zero.resolve())
        tooling_report(args.cli.resolve(), args.zero.resolve(), args.baseline.resolve() if args.baseline else None)
