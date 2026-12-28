"""Addendum 003 P2 body-to-bits conformance on hosted Linux x86-64.

Run python3 tools/test_float.py [build/c100]. No Python or C floating
arithmetic supplies the expected results. The same integer words reach
the checked C100 reference, interpreter, and both native builds.
"""
from itertools import product
import json
import os
from pathlib import Path
from random import Random
import subprocess
import sys
import tempfile

from test_ieee import FORMATS, answers, less, pow2, witnesses

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
FIELDS = ("a", "b", "c", "sum", "difference", "product", "quotient", "fused",
          "separate", "sum_then_add", "negated", "equal", "below", "above", "normal_or_tiny")


def run(*cmd, status=0, env=None):
    p = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=90, env=env)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:800])
    return p


def paths(work, text, *, trap=None):
    source, exe = work / "probe.c100", work / "app"
    source.write_text(text)
    run(CC, "check", source, "--root", ROOT)
    status = 101 if trap else 0
    for mode in ("interpreter", "O0", "O2"):
        if mode == "interpreter":
            p = run(CC, "run", source, "--root", ROOT, "--print-result", status=status)
        else:
            run(CC, "build", source, "--root", ROOT, "--print-result",
                "--opt", mode[1], "-o", exe)
            p = run(exe, status=status)
        if trap:
            assert not p.stdout and p.stderr.startswith(trap + " at ["), (mode, p.stdout, p.stderr)
        else:
            assert not p.stderr, (mode, p.stderr)
        yield mode, p


def triples(fmt):
    yield from witnesses(fmt)
    rng = Random(0xF100 + fmt.width)
    one, unit, inf, sign = fmt.one, fmt.unit, fmt.inf, fmt.sign
    # Both quiet and signaling NaNs with distinct signs and payloads.
    edges = (0, sign, 1, sign | 1, unit - 1, unit, one, sign | one, inf - 1,
             inf, sign | inf, inf + 1, sign | fmt.nan | 0x123)
    for x, y in product(edges, repeat=2):
        yield x, y, rng.choice(edges)
    # Both tie directions and neighboring values, including a carry to infinity.
    for lo in (unit * 2, one, one + 1, inf - 1):
        half = fmt.rounded(pow2(lo // unit - fmt.bias - fmt.f - 1))
        for shift in (-1, 0, 1):
            yield lo, half + shift, sign | lo
            yield sign | lo, sign | (half + shift), lo
    for i in (1, 3, 5, unit - 1):
        yield i, fmt.decimal("0.5"), i
        yield sign | i, fmt.decimal("2"), 1
    for _ in range(32):
        yield tuple(rng.getrandbits(fmt.width) for _ in range(3))
        x, y = one + rng.randrange(unit), one + rng.randrange(unit)
        yield x, y, sign | fmt.mul(x, y)


def row(fmt, a, b, c):
    add, sub, mul, div, fused, eq, lt = answers(fmt, a, b, c)
    return (a, b, c, add, sub, mul, div, fused, fmt.add(mul, c), fmt.add(add, c), a ^ fmt.sign,
            int(eq), int(lt), int(less(fmt, b, a)), int(fmt.mag(a) < fmt.inf))


def comparisons(w):
    # Test every relation directly. Ordered <= and >= cannot be reduced
    # to the negation of their opposites in the presence of NaNs.
    return [
        (f"ieee.add{w}(a,b)", "sum"), (f"ieee.sub{w}(a,b)", "difference"),
        (f"ieee.mul{w}(a,b)", "product"), (f"ieee.div{w}(a,b)", "quotient"),
        (f"ieee.fma{w}(a,b,c)", "fused"),
        (f"ieee.add{w}(ieee.mul{w}(a,b),c)", "separate"),
        (f"ieee.add{w}(ieee.add{w}(a,b),c)", "sum_then_add"),
        (f"ieee.equal{w}(a,b)", "eq"), (f"ieee.less{w}(a,b)", "lt"),
        (f"ieee.less{w}(b,a)", "gt"),
        (f"f{w}_bits(copy{w}(x))", "a"), (f"f{w}_bits(x)", "a"),
        (f"f{w}_bits(-x)", "negated"), (f"f{w}_bits(x+y)", "sum"),
        (f"f{w}_bits(x-y)", "difference"), (f"f{w}_bits(x*y)", "product"),
        (f"f{w}_bits(x/y)", "quotient"), (f"f{w}_bits(fma(x,y,z))", "fused"),
        (f"f{w}_bits(x*y+z)", "separate"), (f"f{w}_bits((x+y)+z)", "sum_then_add"),
        ("finite(x)", "normal_or_tiny==1"),
        ("x==y", "eq"), ("x!=y", "!eq"), ("x<y", "lt"), ("x>y", "gt"),
        ("x<=y", "lt||eq"), ("x>=y", "gt||eq"),
    ]


def batch(fmt, rows):
    w = fmt.width
    names = ",".join(f"u{w} {field}" for field in FIELDS)
    checks = "\n".join(f"    if (({expr}) != ({want})) {{ return {i}; }}"
                       for i, (expr, want) in enumerate(comparisons(w), 1))
    args = ",".join(f"data[i+{j}]" for j in range(len(FIELDS)))
    # Keep constant initializers and frame size bounded. A single long
    # initializer makes the optimizer do costly memory-dependency work.
    blocks, calls = [], []
    for first in range(0, len(rows), 16):
        part = rows[first:first + 16]
        words = ",\n".join(",".join(map(str, data)) for data in part)
        blocks.append(f"""i32 block_{first}(){{
    u{w}[{len(part) * len(FIELDS)}] values=[
{words}];
    return scan(view(values,0,values.len),{first});
}}""")
        calls.append(f"failed=block_{first}(); if(failed!=0){{return failed;}}")
    return f"""
f{w} copy{w}(f{w} input) {{
    f{w}[2] pair = [input, input];
    f{w} local = pair[1];
    return local;
}}
i32 probe{w}({names}) {{
    auto x=f{w}_from_bits(a);
    auto y=f{w}_from_bits(b);
    auto z=f{w}_from_bits(c);
    bool eq=equal==1;
    bool lt=below==1;
    bool gt=above==1;
{checks}
    return 0;
}}
i32 scan(slice<u{w}> data,i32 base) {{
    usize i=0;
    while(i<data.len) {{
        i32 failed=probe{w}({args});
        if(failed!=0){{return (base+cast<i32>(i/{len(FIELDS)}))*100+failed;}}
        i=i+{len(FIELDS)};
    }}
    return 0;
}}
{" ".join(blocks)}
i32 main() {{
    i32 failed=0;
    {" ".join(calls)}
    return 0;
}}
"""


def arithmetic(work, fmt):
    rows = [row(fmt, *triple) for triple in triples(fmt)]
    # Fixed encodings pin the Addendum's contraction example independently
    # of both arithmetic evaluators and the differential harness.
    assert rows[2][7:9] == ((0xB2800000, 0) if fmt.width == 32 else (0xBC90000000000000, 0))
    # For x=2^(f+1), (x+1)-x rounds to zero. Reassociating the
    # additions or simplifying them over the reals changes the answer.
    assert rows[0][9] == 0
    code = "module probe;\nimport tools.ieee;\n" + batch(fmt, rows)
    for mode, p in paths(work, code):
        if int(p.stdout):
            index, operation = divmod(int(p.stdout), 100)
            actual, want = comparisons(fmt.width)[operation - 1]
            inputs = tuple(map(hex, rows[index][:3]))
            raise AssertionError((mode, fmt.width, index, actual, want, inputs,
                                  dict(zip(FIELDS, map(hex, rows[index])))))
    # Negative control. Change a low bit in the expected product.
    # The checked integer evaluator must report this specific mismatch.
    corrupted = list(rows[0])
    corrupted[FIELDS.index("product")] ^= 1
    tiny = "module probe;\nimport tools.ieee;\n" + batch(fmt, [corrupted])
    for mode, p in paths(work, tiny):
        assert int(p.stdout) == 3, (fmt.width, mode, p.stdout)
    print(f"binary{fmt.width}: {len(rows)} triples, {len(comparisons(fmt.width))} "
          "checks each on the interpreter and native O0/O2")


def decimal_text(x):
    """An exact terminating decimal for a nonnegative dyadic rational."""
    places = x.denominator.bit_length() - 1
    assert x >= 0 and (1 << places) == x.denominator
    if not places:
        return f"{x.numerator}.0"
    digits = str(x.numerator * 5**places).zfill(places + 1)
    return digits[:-places] + "." + digits[-places:]


def expect(work, title, functions, probes):
    statements = "\n".join(f"    if (!({test})) {{return {code};}}"
                           for code, test in enumerate(probes, 1))
    source = f"module probe;\n{functions}\ni32 main(){{\n{statements}\n    return 0;\n}}\n"
    for mode, p in paths(work, source):
        code = int(p.stdout)
        if code:
            raise AssertionError((mode, title, code, probes[code - 1]))
    print(f"{title}: {len(probes)} checks passed on all three execution paths")


def decimals(work):
    functions = "u64 inferred(){auto x=0.1;return f64_bits(x);}\n"
    probes = [f"inferred()=={FORMATS[1].decimal('0.1')}"]
    for fmt in FORMATS:
        w, f = fmt.width, fmt.f
        tiny = fmt.real(1)
        ulp = pow2(-f)
        maxulp = fmt.real(fmt.inf - 1) - fmt.real(fmt.inf - 2)
        # A binary64 staging conversion of the binary32 midpoint plus
        # 2^-80 loses the distinction between a tie and a strict round up.
        hard = decimal_text(1 + ulp / 2 + pow2(-2 * f - 34))
        functions += f"""
u{w} argument{w}(f{w} x) {{return f{w}_bits(x);}}
f{w} returned{w}() {{return {hard};}}
u{w} assigned{w}() {{f{w} x=0.0; x={hard}; return f{w}_bits(x);}}
"""
        probes += [f"f{w}_bits(returned{w}())=={fmt.one + 1}",
                   f"assigned{w}()=={fmt.one + 1}"]
        texts = ["0.0", "-0.0", "0.1", "-1.25", "2e3", "3.14159E+00", "1e-400",
                 "-1e-400", "1.0e400", "-1e400", "1.40129846e-45", "4.94065646e-324",
                 decimal_text(1 + ulp / 2), hard, decimal_text(1 + 3 * ulp / 2),
                 decimal_text(tiny / 2), decimal_text(3 * tiny / 2),
                 decimal_text(fmt.real(fmt.unit) - tiny / 2),
                 decimal_text(fmt.real(fmt.inf - 1) + maxulp / 2)]
        probes += [f"argument{w}({t})=={fmt.decimal(t)}" for t in texts]
    expect(work, "Nearest-even literal conversion", functions, probes)


def conversions(work):
    functions, probes = [], []
    for fmt in FORMATS:
        w = fmt.width
        for signed in (False, True):
            for size in (8, 16, 32, 64, "size"):
                ty = ("i" if signed else "u") + str(size)
                bits = 64 if size == "size" else size
                upper = 1 << (bits - int(signed))
                lower = -upper if signed else 0
                functions.append(f"u{w} to{w}_{ty}({ty} x){{return f{w}_bits(cast<f{w}>(x));}}")
                functions.append(f"{ty} from{w}_{ty}(f{w} x){{return cast<{ty}>(x);}}")
                inputs = [lower, upper - 1]
                if bits == 64 and not signed:
                    # Just above an integer-to-float halfway boundary.
                    inputs.append((1 << 63) + (1 << (62 - fmt.f)) + 1)
                for n in inputs:
                    probes.append(f"to{w}_{ty}({n})=={fmt.rounded(n)}")
                for x in (fmt.sign, fmt.decimal("-0.875"), fmt.decimal("42.875"),
                          fmt.rounded(lower), fmt.rounded(upper) - 1):
                    result = int(fmt.real(x))  # exact truncation towards zero
                    probes.append(f"from{w}_{ty}(f{w}_from_bits({x}))=={result}")
        other = FORMATS[1 if w == 32 else 0]
        target = other.width
        functions.append(f"u{target} cross{w}(f{w} x){{return f{target}_bits(cast<f{target}>(x));}}")
        values = [0, fmt.sign, 1, fmt.unit - 1, fmt.unit, fmt.one, fmt.one + 1,
                  fmt.inf - 1, fmt.inf, fmt.sign | fmt.inf, fmt.inf + 1, fmt.sign | fmt.nan | 42]
        if w == 64:
            values += [fmt.rounded(pow2(-150)), fmt.rounded(1 + pow2(-24)),
                       fmt.rounded(1 + pow2(-24)) + 1]
        for x in values:
            sign = other.sign if x & fmt.sign else 0
            if fmt.mag(x) > fmt.inf:
                want = other.nan
            elif fmt.mag(x) == fmt.inf:
                want = other.inf | sign
            else:
                want = other.rounded(fmt.real(x), sign)
            probes.append(f"cross{w}(f{w}_from_bits({x}))=={want}")
    expect(work, "Explicit integer and cross-width conversions", "\n".join(functions), probes)


def guards(work):
    single, double = FORMATS
    # Conversion of a finite operand checks the truncated integer, not
    # whether its encoding resembles an integer of the requested width.
    for fmt, bits, ty in [
        (single, single.inf + 1, "i32"),
        (single, single.inf, "u32"),
        (single, single.decimal("-129.0"), "i8"),
        (double, double.decimal("-1.0"), "u64"),
        (double, double.rounded(1 << 63), "i64"),
        (double, double.rounded(1 << 64), "usize"),
    ]:
        text = f"""module probe;
{ty} convert(f{fmt.width} x){{return cast<{ty}>(x);}}
i32 main(){{auto z=convert(f{fmt.width}_from_bits({bits}));return 0;}}"""
        results = {p.stderr for _, p in paths(work, text, trap="T0009")}
        assert len(results) == 1, (text, results)

    # Deliberately make the incorrect contraction claim. A compiler that
    # contracts ordinary operations or drops the guard cannot pass.
    text = """module probe;
void bad(f64 a,f64 b,f64 c){#check(f64_bits(a*b+c)==f64_bits(fma(a,b,c)));}
i32 main(){bad(f64_from_bits(4607182418833571840),
    f64_from_bits(4607182418732908544),-1.0);return 0;}"""
    results = {p.stderr for _, p in paths(work, text, trap="T0003")}
    assert len(results) == 1, results
    print("Six invalid casts and a deliberately false contraction check trapped identically")


def rejection(work):
    src, out = work / "invalid.c100", work / "keep"
    out.write_bytes(b"previous")
    env = dict(os.environ, C100_CLANG="/missing/c100-clang")
    bad = [
        "f32 x=1.0; f64 y=2.0; auto z=x+y;",
        "f32 x=1.0; f64 y=2.0; auto z=x<y;",
        "f32 x=1.0; auto z=x%x;",
        "f32 x=1.0; auto z=f64_bits(x);",
        "u64 x=1; auto z=f32_from_bits(x);",
        "auto z=f64_from_bits(false);",
        "auto z=finite(true);",
        "f32 x=1.0; auto z=fma(x,x);",
        "f32 x=1.0; f64 y=2.0; auto z=fma(x,y,x);",
        "auto z=cast<bool>(1.5);",
        "f64 z=1.0e+;", "f64 z=1e;", "f64 z=1.0suffix;",
    ]
    for body in bad:
        src.write_text("module invalid;i32 main(){" + body + "return 0;}")
        reply = json.loads(run(CC, "check", src, "--json", status=1, env=env).stdout)
        assert not reply["ok"] and reply["diagnostics"], (body, reply)
        run(CC, "build", src, "-o", out, status=1, env=env)
        assert out.read_bytes() == b"previous"
    print(f"{len(bad)} malformed or mistyped inputs rejected before publication")


def main():
    if not __debug__:
        raise SystemExit("Run without Python optimization")
    with tempfile.TemporaryDirectory(dir=ROOT / "build", prefix="float checks ") as tmp:
        work = Path(tmp)
        run(CC, "check", ROOT / "tools/ieee.c100")
        for fmt in FORMATS:
            arithmetic(work, fmt)
        decimals(work)
        conversions(work)
        guards(work)
        rejection(work)


if __name__ == "__main__":
    main()
