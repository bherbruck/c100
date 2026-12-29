"""Self-hosted floating literals, representation, operations and checked casts."""
from fractions import Fraction
import json
import os
from pathlib import Path
from random import Random
import shutil
import tempfile

from test_decimal import DOUBLE, SINGLE, DOUBLE_ROUND, near
from test_seed_borrowed import BUILD, STAGES, NO_TOOLS, check, compare, run

ZERO, *SEEDS = STAGES

VALUES = """module values;
const f32 hard = 1.0000000596046448;
const f64 signed_zero = -0;
const f64 smallest = 5e-324;
const f64 other = -smallest;
const f32 minus = -0.0;
type Transform = fn(f32 x)->f32 #requires(finite(x));
struct Pair {f32 f32; f64 f64;};
f32 inc(f32 n) #requires(finite(n)) {return n+1;}
f64 product(f64 a,f64 b)
    #requires(finite(a) && abs(a)<=1000.0)
    #requires(finite(b) && abs(b)<=1000.0)
    #ensures(finite(result))
{ return a*b; }
T identity<T>(T x){return x;}
i32 main(){
    #check(f32_bits(hard)==1065353217);
    #check(f32_bits(cast<f32>(1.0000000596046448))==1065353217);
    #check(f32_bits(cast<f32>(cast<f64>(1.0000000596046448)))==1065353216);
    #check(f64_bits(signed_zero)==9223372036854775808);
    #check(f32_bits(minus)==2147483648);
    #check(f64_bits(other)==9223372036854775809);
    #check(f64_bits(-0.0e-1000)==9223372036854775808);
    #check(f32_bits(1e4096)==2139095040);
    #check(f64_bits(1.0e-4096)==0);
    #check(f32_bits(cast<f32>(16777217))==1266679808);
    #check(f64_bits(cast<f64>(18446744073709551615))==4895412794951729152);
    #check(cast<i64>(-9223372036854775808.0)==-9223372036854775808);
    #check(cast<u8>(-0.99)==0 && cast<i8>(-128.75)==-128);
    #check(f32_bits(abs(f32_from_bits(4294967295)))==2147483647);
    #check(f64_bits(abs(f64_from_bits(18446744073709551615)))==9223372036854775807);
    auto data=Pair{f32:1.25,f64:0.5};
    auto p=alloc(data);
    f32[3] a=[hard,(*p).f32,1];
    auto b=(*p).f64;
    free(p);
    Transform f=inc;
    auto g=fn[a,f](f32 n)->f32{return f(a[1]+n);};
    #check(g(0.75)==3.0 && b==identity::<f64>(0.5));
    return cast<i32>(product(-6,-7.0));
}
"""

# The innermost sum rounds to 16777216 in f32, but stays 16777217
# in the inferred f64 expression. Each fma has exactly one rounding.
NESTED = """module nested;
type Small=f32;
type G=fn(Small arg)->Small
    #requires(arg==abs(fma(1,2,3)))
    #ensures(result==fma(abs(-5.0),1.0,0.0));
Small guard(Small x)
    #requires(x==abs(fma(1,2,3)))
    #ensures(result==fma(abs(-5.0),1.0,0.0)){
    return x;
}
i32 main(){
    Small small=fma(abs(fma(16777216,1,1)),1,-16777216);
    auto wide=fma(abs(fma(16777216,1,1)),1,-16777216);
    #check(f32_bits(small)==0 && f64_bits(wide)==4607182418800017408);
    #check(f32_bits(abs(fma(1.0000000596046448,1,0)))==1065353217);
    G call=guard;
    Small y=call(abs(fma(1,2,3)));
    Small q=fma(abs(-1.0),y,0.0);
    auto z=fma(y,abs(fma(1,2,3)),12);
    return cast<i32>(q+z);
}
"""

# None and Err must bypass the following dangerous operand while
# still executing return contracts. The error type comes from mixed.
PROPAGATED = """module propagated;
type Small=f32;
Small danger(){#check(false);return 0;}
Option<i32> maybe(bool empty){
    if(empty){
        Small t=abs(None?) + danger();
        return Some(cast<i32>(t));
    }
    Small a=abs(Some(-2.0)?);
    Small[1] b=[Some(40)?];
    auto wide=abs(2.0)+Some(1.0)?;
    #check(f64_bits(wide)==4613937818241073152);
    return Some(cast<i32>(a+b[0]));
}
Result<i32,u8> mixed(bool fail) #ensures(fail || !fail){
    if(fail){
        Small skipped=fma(1,abs(Err(7)?),danger());
        return Ok(cast<i32>(skipped));
    }
    Small[2] a=[Ok(3)?,abs(Ok(-4.0)?)];
    Small x=fma(Ok(8)?,a[1],a[0]);
    Small y=fma(abs(Ok(-1.0)?),x,Ok(7)?);
    return Ok(cast<i32>(y));
}
i32 main(){
    match(maybe(false)){Some(n)=>{#check(n==42);}None=>{return 1;}}
    match(maybe(true)){Some(n)=>{return 2;}None=>{}}
    match(mixed(true)){Ok(n)=>{return 3;}Err(e)=>{#check(e==7);}}
    match(mixed(false)){Ok(n)=>{return n;}Err(e)=>{return 4;}}
}
"""

SHADOW = """module names;
i32 f32(i32 x){return x+1;}
i32 fma(i32 x){return x+2;}
i32 finite(i32 x){return x+3;}
i32 abs(i32 x){return x+4;}
i32 f32_from_bits(i32 x){return x+5;}
i32 f32_bits(i32 x){return x+6;}
i32 main(){
    f64 f64=21.0;
    return f32(fma(finite(abs(f32_from_bits(f32_bits(cast<i32>(f64)))))));
}
"""

TASK = """module tasks;
async f32 next(f32 x){await yield_now();return x;}
async i32 answer(){
    auto a=next(2.0);
    auto b=next(20.0);
    f32 resultValue=fma(await a,await b,await next(2));
    return cast<i32>(resultValue);
}
"""


def arithmetic(fmt):
    # The seed never sees host float literals in generated C. Compare
    # raw IEEE results, including negative zero and NaN payload copies.
    w = fmt.width
    f, u = f"f{w}", f"u{w}"
    checks = [
        ("x+y", lambda x,y,z: fmt.add(x,y)),
        ("x-y", lambda x,y,z: fmt.add(x,y ^ fmt.sign)),
        ("x*y", lambda x,y,z: fmt.mul(x,y)),
        ("x/y", lambda x,y,z: fmt.div(x,y)),
        ("fma(x,y,z)", fmt.fma),
        ("x*y+z", lambda x,y,z: fmt.add(fmt.mul(x,y),z)),
        ("-x", lambda x,y,z: x ^ fmt.sign),
        ("abs(x)", lambda x,y,z: fmt.mag(x)),
    ]
    names = [f"v{i}" for i in range(len(checks))]
    body = "\n".join(f"    #check({f}_bits({expr}) == {v});"
                     for (expr, _), v in zip(checks, names))
    params = ",".join(f"{u} {v}" for v in ["a", "b", "c", *names])
    tiny, one, inf, sign = 1, fmt.one, fmt.inf, fmt.sign
    shift = 13 if w == 32 else 27
    delta = Fraction(1, 2**shift)
    rows = [(fmt.rounded(1+delta), fmt.rounded(1-delta), sign|one),
            (one,0,0), (sign,0,inf), (tiny,tiny,one), (inf-1,inf-1,0),
            (inf,sign|inf,one), (inf|1,one,tiny), (fmt.nan|sign|47,inf,0),
            (fmt.unit-1,1,0), (sign|tiny,one,tiny), (0,sign|one,sign)]
    rng = Random(w)
    rows += [tuple(rng.getrandbits(w) for _ in range(3)) for _ in range(17)]
    calls = []
    for x,y,z in rows:
        args = [x,y,z,*(op(x,y,z) for _, op in checks)]
        calls.append(f"verify{w}("+",".join(map(str,args))+");")
    assert checks[4][1](*rows[0]) != checks[5][1](*rows[0])
    return f"""
void verify{w}({params}) {{
    {f} x={f}_from_bits(a);
    {f} y={f}_from_bits(b);
    {f} z={f}_from_bits(c);
    #check({f}_bits(x)==a);
{body}
}}
void samples{w}() {{
    {" ".join(calls)}
    auto nan={f}_from_bits({inf+1});
    #check(!finite(nan) && nan!=nan && !(nan==nan));
    #check(!(nan<1) && !(nan<=1) && !(nan>=1) && !(nan>1));
    #check({f}_from_bits({sign})==0 && {f}_from_bits({tiny})>0);
}}
"""


def ties(fmt):
    probes = []
    for rank in (0, fmt.unit-1, fmt.one, fmt.one+1):
        midpoint = (fmt.real(rank)+fmt.real(rank+1))/2
        # At 1.0 put the deciding digit at the final permitted byte.
        extra = 1199-midpoint.denominator.bit_length() if rank == fmt.one else 1
        for raw in near(midpoint,extra):
            text = raw.decode()
            probes.append(f"#check(f{fmt.width}_bits({text})=={fmt.decimal(text)});")
    return f"void ties{fmt.width}(){{" + "".join(probes) + "}\n"


VECTORS = "module tests;\n"+"".join(arithmetic(fmt)+ties(fmt) for fmt in (SINGLE,DOUBLE))+"""
i32 main(){samples32();samples64();ties32();ties64();return 42;}
"""

TRAPS = [
    ("T0009", "return cast<i32>(1.0/0);"),
    ("T0009", "return cast<i32>(f32_from_bits(2143289345));"),
    ("T0009", "auto n=cast<u64>(18446744073709551616.0);return 1;"),
    ("T0009", "auto n=cast<i8>(-129.0);return 1;"),
    ("T0004", "return cast<i32>(guard(1.0/0));"),
    ("T0005", "return cast<i32>(guard(-2.0));"),
    ("T0003", "#check(finite(0.0/0));return 0;"),
]

BAD = [
    "f32 x=1;f64 y=2;auto z=x+y;", "f32 x=1;f64 y=2;auto z=x==y;",
    "f32 x=1;auto y=x%2;", "f32 z=2%1;", "f32 x=1;auto y=f64_bits(x);",
    "u32 x=1;auto y=f64_from_bits(x);", "auto y=f32_from_bits(4294967296);",
    "auto x=finite(true);", "auto x=abs(false);", "auto x=fma(1,2);",
    "f32 x=1;f64 y=1;auto z=fma(x,y,1);", "auto x=cast<bool>(1.0);",
    "f32 y=5;auto z=fma(abs(-1.0),y,0.0);", "f32 y=5;f64 z=fma(abs(-1.0),y,0.0);",
    "f64 y=5;f32 z=fma(abs(-1.0),y,0.0);", "f32 y=5;auto z=abs(fma(1,2,3))==y;",
    "f32 z=0e4097;", "f64 z=1e-4097;", "f32 z=0."+"0"*1199+";",
    "f32 z=.5;", "f64 z=1.;", "f64 z=1e+;", "f32 z=1.2suffix;",
]


def invalid(src, out):
    # These rejections include diagnostics at the offending operand,
    # independently of Clang and with no replacement of an existing file.
    out.write_bytes(b"previous")
    for body in BAD:
        src.write_text("module invalid;i32 main(){" + body + "return 0;}")
        report = json.loads(run(ZERO, "check", src, "--json", status=1)[0])
        check(src,report["diagnostics"][0]["code"])
        for cc in SEEDS:
            run(cc, "build", src, "-o", out, status=1, env=NO_TOOLS)
            assert out.read_bytes() == b"previous"

    for text in ["const f32 value=1.0+2.0;",
                 "const f64 value=f64_from_bits(1);",
                 "type f32=i32;", "struct f64{ i32 n; };",
                 "type S=fn(f32 n)->f32 #requires(n>=1.0);"
                 "f32 f(f32 n) #requires(n>=2.0){return n;}"
                 "i32 main(){S x=f;return 0;}",
                 "type S=fn(f32 n)->f32 #requires(fma(n,1.0,0.0)>=0);"
                 "f32 f(f32 n) #requires(fma(n,1.0,1.0)>=0){return n;}"
                 "i32 main(){S x=f;return 0;}"]:
        src.write_text("module invalid;"+text)
        for cc in STAGES:
            run(cc, "check", src, status=1, env=NO_TOOLS)
    src.write_text("module proof;void claim(f64 x){#prove(x==x);}")
    for cc in SEEDS:
        result = json.loads(run(cc,"check",src,"--json",status=1,env=NO_TOOLS)[0])
        assert result["diagnostics"][0]["code"] == "E0700", result


def emission(src, exe):
    cc = os.environ.get("CC", "cc")
    flags = [cc, "-std=c99", "-pedantic-errors", "-D_XOPEN_SOURCE=700", "-DC100_STRICT",
             "-iquote", "runtime", "-include", "compiler/seed_rt.h"]
    unit = src.with_suffix(".c")
    src.write_text("module env;i32 main(){auto x=1.0;return cast<i32>(x+1);}")
    unit.write_bytes(run(SEEDS[-1], "emit-c", src, env=NO_TOOLS)[0])
    run(*flags, "-O2", "-ffast-math", unit, "-lm", "-o", exe)
    start = src.read_text().index("x+1")
    assert run(exe,status=101,env=NO_TOOLS)[1] == f"T0014 at [{start},{start+3})\n".encode()
    if os.environ.get("C100_SEED_FLOAT_SANITIZE") == "1":
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-pie", "-no-pie"]
    for source in (VALUES,VECTORS):
        src.write_text(source)
        unit.write_bytes(run(SEEDS[-1], "emit-c", src, env=NO_TOOLS)[0])
        for opt in ("-O0", "-O2"):
            run(*flags, opt, unit, "-lm", "-o", exe)
            assert run(exe,status=42,env=NO_TOOLS) == (b"", b"")


def standalone(work, src, exe):
    # Verify compiler-local strict header lookup, including output
    # aliases and a missing header. Never edit the actual installation.
    root = work / "standalone"
    for name in ["build/stage3", "compiler/seed_rt.h", "runtime/codes.h", "runtime/strict.h"]:
        (root/name).parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(BUILD.parent/name, root/name)
    cc = root/"build/stage3"
    src.write_text("module test;i32 main(){f32 n=21;return cast<i32>(n+n);}")
    run(cc, "build", src, "-o", exe)
    run(exe, status=42)
    prior = exe.read_bytes()
    strict = root/"runtime/strict.h"
    saved = strict.read_bytes()
    alias = root/"output"
    os.link(strict, alias)
    run(cc,"build",src,"-o",alias,status=2)
    assert strict.read_bytes() == saved
    strict.unlink()
    run(cc,"build",src,"-o",exe,status=2)
    strict.symlink_to(alias)
    run(cc,"build",src,"-o",exe,status=2)
    assert exe.read_bytes()==prior
    src.write_text("module test;i32 main(){return 42;}")
    run(cc, "build", src, "-o", exe)
    run(exe, status=42)


def main():
    if not __debug__:
        raise SystemExit("Run without Python optimization")
    with tempfile.TemporaryDirectory(dir=BUILD,prefix="float seed ") as directory:
        folder = Path(directory)
        src, exe = folder/"unit.c100", folder/"program"
        src.write_bytes(b"1.0 2e-3 09E+3 1.abc .5 f32 f64 -0.42 " + DOUBLE_ROUND)
        assert len({run(cc,"tokens",src,env=NO_TOOLS)[0] for cc in STAGES}) == 1
        invalid(src, exe)
        for source in (SHADOW, VALUES, VECTORS, NESTED, PROPAGATED):
            compare(src,exe,source)
        for trap, body in TRAPS:
            compare(src,exe,"module safety;f64 guard(f64 x) #requires(finite(x))"
                    "#ensures(result>=0){return x;}i32 main(){"+body+"}",trap=trap.encode())
        from test_seed_async import execute
        src.write_text(TASK)
        execute(src,exe,"answer",42)
        emission(src,exe)
        standalone(folder,src,exe)
    print("Seed floating literals, arithmetic, casts, contracts, async and traps passed")


if __name__ == "__main__":
    main()
