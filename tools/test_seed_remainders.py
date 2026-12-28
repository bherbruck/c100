"""Cross-check the unsigned forward proof, including the rational comparator."""
from pathlib import Path
import random
import tempfile

from test_seed_borrowed import BUILD, ROOT, STAGES, check, compare


def program(source):
    # Use exact Python integers for the independent ordering oracle. Values
    # near the u64 limit catch implementations that multiply in that width.
    limit = (1 << 64) - 1
    vectors = [
        (0, 1, 0, limit), (0, 1, 1, limit), (limit, 1, limit, limit),
        (3, 6, 1, 2), (1, 2, 2, 3), (7, 3, 2, 1),
        (limit - 1, limit, limit - 2, limit - 1),
        # Consecutive Fibonacci numbers give a long sequence of reciprocals.
        (12200160415121876738, 7540113804746346429,
         7540113804746346429, 4660046610375530309),
    ]
    rng = random.Random(9182)
    vectors += [(rng.getrandbits(64), rng.randint(1, limit),
                 rng.getrandbits(64), rng.randint(1, limit)) for _ in range(16)]
    checks = []
    for a, b, c, d in vectors:
        sign = (a * d > b * c) - (a * d < b * c)
        checks.append(f"#check(compare({a},{b},{c},{d})=={sign});")
        checks.append(f"#check(compare({c},{d},{a},{b})=={-sign});")
    for ty, width in [("u8", 8), ("u16", 16), ("u32", 32), ("u64", 64), ("usize", 64)]:
        source += f"""
#pure #terminates {ty} euclid_{ty}({ty} a, {ty} d) {{
    while (d > 0) #decreases(d) {{
        {ty} next = a % d;
        a = d; d = next;
    }}
    return a;
}}
void bounds_{ty}({ty} x, {ty} d) #requires(d != 0) {{
    #prove(x / d <= x);
    #prove(x % d <= x);
    #prove(x % d < d);
    {ty} previous = d;
    d = 0;
    #prove(x % previous < previous);
}}
"""
        checks += [f"bounds_{ty}(0,1);", f"bounds_{ty}({(1 << width) - 1},1);",
                   f"#check(euclid_{ty}(126,84)==42);", f"#check(euclid_{ty}(1,0)==1);"]
    source += """
void midpoint(u64 lo, u64 hi, u64 divisor) #requires(lo<=hi && divisor>0) {
    u64 m=lo+(hi-lo)/divisor;
    #prove(m<=hi);
}
void offset(usize n,slice<u8> bytes) #requires(bytes.len>0) {
    usize i=n%bytes.len;
    #prove(i<bytes.len);
}
i32 main(){
"""
    checks += [f"midpoint(0,{limit},1);", "u8[3] a=[1,2,3];",
               f"offset({limit},view(a,0,3));", "return 42;", "}"]
    return source + "\n".join(checks) + "\n"


MUTATIONS = [
    ("b = x;", "b = left;"),             # quotient can exceed divisor
    ("x = a % b;", "x = a % d;"),       # bound from the wrong operand
    ("d = y;", "d = 0;"),                # invariant preservation
    ("right = c / d;", "right = c / a;"),
    ("return 1;", "return 2;"),           # result contract still checked
    ("#invariant(d > 0)", ""),
    ("if (y < 1)", "if (y < 0)"),
    ("while (b > 0)", "while (b >= 0)"),
]

UNKNOWN = [
    # Neither bound against the numerator is strict. The quotient may
    # be larger than the divisor. Signed MIN / -1 also needs an overflow proof.
    "void f(u64 x,u64 d) #requires(d>0){#prove(x/d<x);}",
    "void f(u64 x,u64 d) #requires(d>0){#prove(x%d<x);}",
    "void f(u64 x,u64 d) #requires(d>0){#prove(x/d<d);}",
    "void f(i32 x,i32 d) #requires(d!=0){#prove(x/d==x/d);}",
    # A positive dynamic midpoint divisor may equal one.
    "void f(u64 l,u64 h,u64 d) #requires(l<=h && d>0){"
    "if(l<h){u64 m=l+(h-l)/d; #prove(m<h);}}",
    "#terminates u64 f(u64 l,u64 h,u64 d) #requires(l<=h && d>0){"
    "while(l<h) #invariant(l<=h) #decreases(h-l){h=l+(h-l)/d;}return h;}",
    # Positivity must hold on all live paths, for the current snapshot.
    "void f(u64 x,u64 d){if(d>0 || x>0){#prove(x%d<d);}}",
    "void f(u64 x,u64 d) #requires(d>0){u64 n=d; if(x>0){n=0;} #prove(x%n<n);}",
    "void f(u64 x,u64 d) #requires(d>0){u64 r=x%d; d=r; #prove(x/d<=x);}",
    "#terminates u64 f(u64 a,u64 n){while(n>0) #decreases(n){n=0;n=a%n;}return a;}",
]


def main():
    module = ROOT / "std/proof.c100"
    check(module)
    # Rename only the module so that the test can add a main and mutate
    # individual proof obligations without changing the installed library.
    source = module.read_text().replace("module std.proof;", "module sample;")
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed remainders ") as tmp:
        src, out = Path(tmp) / "sample.c100", Path(tmp) / "app"
        compare(src, out, program(source))
        compare(src, out, source + "\ni32 main(){return compare(1,1,2,0);}\n",
                trap=b"T0004")
        bad = []
        for before, after in MUTATIONS:
            assert before in source, before
            bad.append((source.replace(before, after, 1), "E0700"))
        bad.extend(("module sample; " + text, "E0700") for text in UNKNOWN)
        bad.append(("module sample; void f(u64 x,u64 d){if(d!=0){d=0;#prove(x%d<d);}}",
                    "E0701"))
        for text, code in bad:
            src.write_text(text)
            # Stage zero can diagnose a narrower subexpression than seed.
            check(src, code, STAGES[:1])
            check(src, code, STAGES[1:])
    print(f"Unsigned division and remainder across five widths, 48 rational comparisons "
          f"and {len(bad)} rejected proofs passed")


if __name__ == "__main__":
    main()
