"""Mandatory stored-product bounds and executable floating guards on all stages."""
from fractions import Fraction
import json
from pathlib import Path
from random import Random
import tempfile

from test_numerical_profile import Binary
from test_seed_borrowed import BUILD, NO_TOOLS, ROOT, STAGES, check, compare, run

ZERO, *SEEDS = STAGES
EXAMPLES = ROOT / "examples" / "numerical"
PRODUCT = (EXAMPLES / "accuracy.c100").read_text()
INCREMENT = (EXAMPLES / "increment_delta.c100").read_text()
MAX = 2**64 - 1


def goal(w, n, d):
    return PRODUCT.replace("f64", f"f{w}").replace("1, 1000000000", f"{n}, {d}")


def refuse(src, out):
    out.write_bytes(b"previous")
    for cc in SEEDS:
        run(cc, "build", src, "-o", out, status=1, env=NO_TOOLS)
        assert out.read_bytes() == b"previous"
        assert not run(cc, "emit-c", src, status=1, env=NO_TOOLS)[0]


def grid(src, out):
    # Use exact rational arithmetic to classify proposals independently
    # of the C100 proof algorithm. Include both sides of rounded divisions.
    rng = Random(1327)
    for width, fraction_bits in [(32, 23), (64, 52)]:
        fmt = Binary(width, fraction_bits)
        half = Fraction(1, 2**(fraction_bits - 18))
        ratios = [(0, 1), (1, half.denominator), (1, half.denominator+1),
                  (1, half.denominator-1), (MAX, MAX), (MAX, 1)]
        for d in [MAX, MAX-1, *(rng.randrange(1, MAX) for _ in range(6))]:
            floor = d // half.denominator
            ratios.extend([(floor, d), (floor+1, d)])
        for n, d in ratios:
            proposal = Fraction(n, d)
            src.write_text(goal(width, n, d))
            if proposal >= half:
                check(src)
            else:
                check(src, "E0701")
                data = json.loads(run(ZERO, "check", src, "--json", status=1)[0])
                args = [int(x) for x in data["witness"]["args"]]
                assert args[:3] == [width, n, d]
                x, y, z = args[3:]
                assert fmt.real(x) == 768 and y == x + 2
                assert fmt.real(y) < 1000 and fmt.mul(x, y) == z and z % 2 == 0
                assert abs(fmt.real(x)*fmt.real(y)-fmt.real(z)) == half > proposal
        src.write_text(goal(width,1,half.denominator+1)+"i32 main(){return 0;}")
        refuse(src, out)


def shape(src, out):
    # Parentheses are transparent. Parameter bindings and order matter.
    renamed = PRODUCT.replace("f64 x", "f64 lhs").replace("f64 y", "f64 rhs")
    renamed = renamed.replace("(x)", "(lhs)").replace("(y)", "(rhs)").replace("x * y;", "lhs * rhs;")
    renamed = renamed.replace("finite", "((finite))").replace("abs", "(abs)")
    renamed = renamed.replace("real(lhs) * real(rhs)", "((real)((lhs)) * real(rhs))")
    renamed = renamed.replace("rational(1, 1000000000)", "((rational)((01), (1000000000)))")
    renamed = renamed.replace("1000.0", "1e3").replace("lhs * rhs;", "((lhs) * (rhs));")
    renamed = renamed.replace("#pure", "#pure #terminates")
    src.write_text(renamed)
    check(src)
    src.write_text(goal(32, 1, 32).replace("1000.0","1000.000001"))
    check(src)
    src.write_text(PRODUCT.replace("pub #pure", "type Real=f64; pub #pure")
                   .replace("f64 product(f64 x, f64 y)", "Real product(Real x, Real y)"))
    check(src)
    for old, new in [
        ("finite(x) && finite(y)", "true"), ("finite(x)", "finite(y)"),
        ("finite(x) && finite(y)", "finite(x) || finite(y)"),
        ("abs(x)", "abs(y)"), ("1000.0", "1001.0"), ("1000.0", "999.0"),
        ("1000.0", "1000.0+0.0"), ("abs(y) <=", "abs(y) <"),
        ("finite(result)", "true"), ("finite(result)", "finite(y)"),
        ("#ensures(finite(result))", ""), ("#requires(finite(x) && finite(y))", ""),
        ("#ensures(finite(result))", "#ensures(true) #ensures(finite(result))"),
        ("return x * y;", "return x + y;"), ("x * y;", "y * x;"),
        ("x * y;", "fma(x,y,0);"), ("x * y;", "x * y + 0.0;"),
        ("return x * y;", "x = x*y; return x;"),
        ("return x * y;", "if (x==0) {return 1;} return x*y;"),
        ("return x * y;", "#check(true); return x*y;"),
    ]:
        assert old in PRODUCT
        src.write_text(PRODUCT.replace(old,new,1))
        check(src, "E0700")
    for fraction in ["1, 0", "-0, 1", "1, -1", "1+1, 2", "1.0, 2",
                     f"{MAX+1}, 1", f"1, {MAX+1}"]:
        src.write_text(PRODUCT.replace("1, 1000000000", fraction))
        check(src, "E0400")
    for old, new in [
        ("real(x)", "real(y)"), ("real(x)", "x"), ("real(result)", "real(x)"),
        ("real(x) * real(y)", "real(y) * real(x)"), ("real(x)", "real(0/0)"),
        ("real(x)", "real(x+0)"), ("real(x)", "real(x,x)"),
        ("real(result) - real(x)", "(real(result) - real(x))"),
        (" <= rational", " < rational"), ("rational(1,", "rational(1,1,"),
        ("pub #pure", "i32 real(i32 x){return x;} pub #pure"),
        ("pub #pure", "i32 rational(i32 x){return x;} pub #pure"),
        ("pub #pure", "i32 abs(i32 x){return x;} pub #pure"),
        ("pub #pure", "pub async"), ("#ensures(abs(real", "#requires(abs(real"),
    ]:
        assert old in PRODUCT
        src.write_text(PRODUCT.replace(old,new,1))
        for cc in STAGES:
            run(cc, "check", src, status=1, env=NO_TOOLS)
    src.write_text(PRODUCT.replace("return x * y;", "return x+y;")+"i32 main(){return 0;}")
    refuse(src, out)


def limits(src, out):
    decl = PRODUCT[PRODUCT.index("pub #pure"):]
    # A second accuracy-bearing declaration cannot replace an existing
    # callable, even when its numeric bound looks identical.
    src.write_text(PRODUCT+decl.replace("product", "other")+
                   "i32 main(){auto fun=product; fun=other; return 0;}")
    check(src, "E0400")
    header = "module many; T id<T>(T x){return x;} i32 main(){return id::<i32>(42);}\n"
    src.write_text(header+"".join(decl.replace("product",f"f{i}") for i in range(64)))
    check(src)
    src.write_text(src.read_text() + decl.replace("product","last"))
    check(src, "E0700")
    imported = src.with_name("accuracy.c100")
    imported.write_text(PRODUCT)
    src.write_text("module importer; import accuracy; i32 main(){return 0;}")
    check(src)
    imported.write_text(goal(32, 1, 33))
    check(src, "E0701")
    refuse(src, out)


def guards(src, out):
    def main(body):
        return "i32 main(){" + body + "return 42;}"

    compare(src, out, PRODUCT+main("#check(product(-1000, 1000)==-1000000);"))
    for w, n, d, args in [(64,1,10**9,"0,0.0/0.0"), (32,1,32,"-1001,1")]:
        compare(src, out, goal(w,n,d)+main("auto p=product("+args+");"), b"T0004")
    # Executable postconditions outside the proof-only fragment still run.
    compare(src, out, INCREMENT+main("auto d=increment_delta(9007199254740992.0);"), b"T0005")
    # Comparison is IEEE equality. A bit predicate can distinguish both
    # signs of zero and NaN payloads, unlike numeric comparisons.
    source = "module signed;"
    calls = ""
    for w, nan in [(32, 2143289345), (64, 9221120237041090561)]:
        f = f"f{w}"
        source += f"""
{f} z{w}({f} x) #requires(x == 0.0) #ensures(result == -0.0)
    #ensures({f}_bits(result) == {f}_bits(x)) {{ return x; }}
{f} n{w}({f} x) #requires(x != x) #ensures(!(result == x))
    #ensures({f}_bits(result) == {nan}) {{ return x; }}
"""
        calls += f"#check({f}_bits(z{w}(-0.0))=={1 << (w-1)} && z{w}(0)==-0.0);"
        calls += f"#check(!finite(n{w}({f}_from_bits({nan}))));"
        for a,b in [("-0.0","0.0"), ("-0","0"),
                    (f"{f}_from_bits({nan})", f"{f}_from_bits({nan+1})")]:
            src.write_text(f"""module contracts;
type F=fn({f} x)->{f} #requires({f}_bits(x)=={f}_bits({a}));
{f} handle({f} x) #requires({f}_bits(x)=={f}_bits({b})) {{return x;}}
i32 main(){{ F callback=handle;return 0; }}""")
            check(src, "E0400")
    compare(src, out, source+main(calls))


def main():
    with tempfile.TemporaryDirectory(dir=BUILD) as directory:
        root = Path(directory)
        src, out = root / "case.c100", root / "app"
        grid(src, out)
        shape(src, out)
        limits(src, out)
        guards(src, out)
    print("Seed product replay, counterexamples, exact shape and runtime guards passed")


if __name__ == "__main__":
    main()
