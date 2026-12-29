"""Strict scalar IEEE operations in direct LLVM, without libm or a C frontend."""
import json
from pathlib import Path
from random import Random
import tempfile

from test_seed_cast_native import domains
from test_seed_float import BAD, DOUBLE, NESTED, PROPAGATED, SHADOW, SINGLE, TRAPS, VECTORS
from test_seed_native import BUILD, ROOT, SEEDS, ZERO, run, tool_env
from test_seed_stream import command, compile_module


def casts():
    # Typed integer operands cannot take the literal conversion shortcut.
    parts = ["module casts;"]
    body = ["i32 main(){"]
    for source, (lo, hi) in domains().items():
        parts.append(f"void from_{source}({source} x,u32 a,u64 b){{"
                     "#check(f32_bits(cast<f32>(x))==a);"
                     "#check(f64_bits(cast<f64>(x))==b);}")
        values = {lo, lo+1, hi-1, hi, 0, 1}
        for fmt in (SINGLE, DOUBLE):
            for exponent in (fmt.f+1, 62, 63):
                # Ties, odd/even lower neighbors and both adjacent integers.
                for delta in (-1, 0, 1):
                    for odd in (1, 3):
                        x = (1 << exponent) + (odd << (exponent-fmt.f-1)) + delta
                        values.update((x, -x))
        for x in sorted(values):
            if lo <= x <= hi:
                body.append(f"from_{source}({x},{SINGLE.rounded(x)},{DOUBLE.rounded(x)});")
        for fmt in (SINGLE, DOUBLE):
            for raw in (fmt.rounded(lo), fmt.rounded(hi)-1, fmt.rounded(hi), fmt.sign | 1):
                n = int(fmt.real(raw))
                if lo <= n <= hi:
                    body.append(f"#check(cast<{source}>(f{fmt.width}_from_bits({raw}))=={n});")
    body.extend(["#check(f32_bits(cast<f32>(1.0000000596046448))==1065353217);",
                 "#check(f32_bits(cast<f32>(cast<f64>(1.0000000596046448)))==1065353216);",
                 "#check(f32_bits(cast<f32>(f64_from_bits(9218868437227405313)))==2143289344);",
                 "#check(f64_bits(cast<f64>(f32_from_bits(2143289345)))==9221120237041090560);",
                 "#check(cast<u8>(-0.99)==0 && cast<i8>(-128.75)==-128);",
                 "return 42;}"])
    return "\n".join(parts + body)


def fused():
    # All arguments are raw words. Cover special classes, cancellation
    # of a rounded product, and the subnormal and overflow transitions.
    parts = ["module fused;"]
    body = ["i32 main(){"]
    for fmt in (SINGLE, DOUBLE):
        w = fmt.width
        f, u = f"f{w}", f"u{w}"
        parts.append(f"void verify{w}({u} a,{u} b,{u} c,{u} expected){{"
                     f"{f} x={f}_from_bits(a);{f} y={f}_from_bits(b);{f} z={f}_from_bits(c);"
                     f"#check({f}_bits(fma(x,y,z))==expected);}}")
        one, inf, sign = fmt.one, fmt.inf, fmt.sign
        half = fmt.one - fmt.unit
        triples = [(0,inf,one), (one,inf,inf|sign), (sign,one,sign),
                   (1,half,0), (3,half,0), (fmt.unit-1,one,1),
                   (inf-1,one+fmt.unit,(inf-1)|sign),
                   (one+1,one+1,sign|(one+2)), (inf,0,fmt.nan|sign),
                   (sign|one,one,one), (one,one,inf|sign),
                   (one,one,inf+1), (one,sign|1,0)]
        rng = Random(w+1)
        for i in range(96):
            a, b, c = (rng.getrandbits(w) for _ in range(3))
            if i % 2:
                c = fmt.mul(a,b) ^ sign
            triples.append((a,b,c))
        for x, y, z in triples:
            body.append(f"verify{w}({x},{y},{z},{fmt.fma(x,y,z)});")
    return "\n".join(parts + body + ["return 42;}"])


def chains():
    """A payload can escape through a sign, bit cast, call or stored result."""
    code = ["module chains;"]
    calls = ["i32 main(){"]
    for fmt in (SINGLE, DOUBLE):
        w = fmt.width
        f, u = f"f{w}", f"u{w}"
        code.append(f"""
{u} observe{w}({f} a){{return {f}_bits(a);}}
void chain{w}({u} a,{u} b,{u} c,{u} flipped,{u} product,{u} negative,{u} final){{
    {f} x={f}_from_bits(a);
    {f} y={f}_from_bits(b);
    {f} z={f}_from_bits(c);
    {f} value=((x*y+z)/(y-z))-x;
    #check({f}_bits(value)==final);
    #check(observe{w}(x*y)==product);
    #check({f}_bits(-(x*y))==negative);
    #check({f}_bits(-x)==flipped);
    #check(((x*y+z)/(y-z)-x!=value)==(value!=value));
    #check(((x*y+z)/(y-z)-x<z)==(value<z));
}}""")
        one, inf, sign = fmt.one, fmt.inf, fmt.sign
        special = (0, sign, 1, sign|1, fmt.unit-1, one, inf-1, inf, inf|sign,
                   inf+1, sign|fmt.nan|37)
        rng = Random(945+w)
        cases = [(x, y, rng.choice(special)) for x in special for y in special]
        cases += [(one+1,one+1,sign|(one+2)), (one,one,one), (inf,0,one)]
        cases.extend(tuple(rng.getrandbits(w) for _ in range(3)) for _ in range(64))
        for i, (x, y, z) in enumerate(cases):
            if i % 48 == 0:
                calls.append(f"batch{w}_{i}();")
                code.append(f"void batch{w}_{i}(){{")
            product = fmt.mul(x,y)
            quotient = fmt.div(fmt.add(product,z),fmt.add(y,z^sign))
            final = fmt.add(quotient,x^sign)
            code.append(f"chain{w}({x},{y},{z},{x^sign},{product},{product^sign},{final});")
            if i % 48 == 47 or i == len(cases)-1:
                code.append("}")
    return "\n".join(code + calls + ["return 42;}"])


def proof_example():
    proof = (ROOT / "examples/numerical/multiply_add.c100").read_text()
    return proof + "\ni32 main(){return cast<i32>(fused(2,10,1)+separate(2,10,1));}"


CELLS = """module payloads;
type Small = f32[2];
type Window = slice_mut<f64>;
struct Packet { f32 ratio; f64 number; Small pair; f64[3] wide; };
#effects(external) void update(Window w){
    #check(w.len == 2);
    w[0] = w[1];
    w[1] = 42.0;
}
Packet change(Packet p){
    p.pair[1] = p.ratio;
    p.number = p.wide[0];
    update(view_mut(p.wide,1,3));
    return p;
}
i32 main(){
    f32 a = f32_from_bits(2143289345);
    f64 b = f64_from_bits(18444492273895866434);
    Packet p = Packet{ratio:a,number:1.0,pair:[-0.0,2.0],wide:[b,3.0,-0.0]};
    Packet q = change(p);
    #check(f32_bits(q.ratio)==2143289345);
    #check(f64_bits(q.number)==18444492273895866434);
    #check(f32_bits(q.pair[0])==2147483648);
    #check(f32_bits(q.pair[1])==2143289345);
    #check(f64_bits(q.wide[1])==9223372036854775808);
    #check(p.number==1.0 && p.wide[1]==3.0 && p.pair[1]==2.0);
    return cast<i32>(q.wide[2]);
}
"""


SKIPPED_FLOATS = """module guards;
type Real=f32;
const Real P=1.25;
const Real N=-P;
const bool ENABLE=false;
const bool LOWER=ENABLE && (N+1.0<P);
const bool UPPER=!LOWER || (cast<i32>(N)==0);
i32 main(){
    #prove(!LOWER && UPPER);
    #check(UPPER && !LOWER && f32_bits(N)==3214934016);
    return 42;
}
"""


def fixtures():
    yield "propagated", PROPAGATED, None
    yield "trap_propagated_post", PROPAGATED.replace("fail || !fail", "!fail"), "T0005"
    yield "nested", NESTED, None
    yield "trap_nested_pre", NESTED.replace("call(abs(fma(1,2,3)))", "call(4)"), "T0004"
    yield "trap_nested_post", NESTED.replace("return x;", "return x+1;"), "T0005"
    yield "skipped", SKIPPED_FLOATS, None
    yield "storage", CELLS, None
    yield "bounds", CELLS.replace("view_mut(p.wide,1,3)", "view_mut(p.wide,2,4)"), "T0006"
    yield "array", ("module array; i32 main(){f32[2] pair=[41,42];"
                    "return cast<i32>(pair[1]);}"), None
    yield "field", ("module single;struct Unused{f32 x;};"
                    "i32 main(){f32[1] a=[1];return cast<i32>(a[0])+41;}"), None
    yield "vectors", VECTORS, None
    yield "shadow", SHADOW, None
    yield "casts", casts(), None
    yield "fused", fused(), None
    yield "chains", chains(), None
    yield "proof", proof_example(), None
    for i, (trap, text) in enumerate(TRAPS):
        yield f"trap{i}", ("module safety;f64 guard(f64 x) #requires(finite(x))"
                           "#ensures(result>=0){return x;}i32 main(){"+text+"}"), trap


def environment(folder, tools):
    # Introduce an incompatible MXCSR or x87 control word in the test
    # entry point only. The first checked operation must trap, even when
    # the operands are constants and llc could fold the arithmetic.
    src = folder / "environment.c100"
    source = "module env; i32 main(){f64 x=1;return cast<i32>(x+1);}"
    src.write_text(source)
    ir = command([SEEDS[-1], "emit-llvm", src])
    mark = b"define void @c100_start() noreturn {\n"
    assert ir.count(mark) == 1
    start = source.index("x+1")
    expected = f"T0014 at [{start},{start+3})\n".encode()
    for op, word in (("ldmxcsr", 0x9f80), ("ldmxcsr", 0x1fc0), ("fldcw", 0x77f)):
        patch = (f"%ctl = alloca i32\nstore i32 {word}, ptr %ctl\n"
                 f'call void asm sideeffect "{op} ($0)", "r,~{{memory}}"(ptr %ctl)\n')
        for level in (0, 2):
            _, exe = compile_module(folder, "mode", ir.replace(mark, mark+patch.encode()), level, tools)
            assert command([exe], status=101) == expected


def negative(src, stream):
    proof = proof_example()
    cases = ["module invalid;i32 main(){"+bad+"return 0;}" for bad in BAD]
    cases.append(proof.replace("17179869184", "17179869185"))
    for text in cases:
        src.write_text(text)
        raw, errors = run(SEEDS[-1], "check", src, "--json", status=1)
        assert not errors
        d, = json.loads(raw)["diagnostics"]
        if text == cases[-1]:
            assert d["code"] == "E0701"
        expected = f"{d['code']} at [{d['start']},{d['end']})\n".encode()
        assert command([stream], text.encode(), 1) == expected


def main():
    tools = tool_env()
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="FP native ") as tmp:
        folder = Path(tmp)
        src = folder / "test.c100"
        compiler = command([SEEDS[-1], "emit-llvm", ROOT / "compiler/seed.c100", "--compiler"])
        _, stream = compile_module(folder, "stream", compiler, 0, tools)
        for name, text, trap in fixtures():
            src.write_text(text)
            status = 101 if trap else 0
            expected = run(ZERO, "run", src, "--print-result", status=status)
            if trap:
                assert expected[0] == b"" and expected[1].startswith(trap.encode()+b" at [")
            else:
                assert expected == (b"42\n", b""), (name, expected)
            ir = command([stream, "--print-result"], text.encode())
            if name == "chains":
                # One stored result, one call argument and one sign
                # operand per width. Comparisons need no payload.
                assert ir.count(b"fcmp uno") == 6
            for cc in SEEDS:
                assert command([cc, "emit-llvm", src, "--print-result"]) == ir, (name, cc)
            for level in (0, 2):
                _, exe = compile_module(folder, "result", ir, level, tools)
                assert run(exe, status=status) == expected, (name, level)
        negative(src, stream)
        environment(folder, tools)
    print("Direct IEEE vectors, fused rounding, conversions, guards, control modes and diagnostics passed")


if __name__ == "__main__":
    main()
