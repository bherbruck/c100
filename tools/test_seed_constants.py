"""Check scalar constant evaluation, emitted C and error spans at stages 0-3."""
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]
LIMITS = {}
for bits in (8, 16, 32, 64):
    LIMITS[f"i{bits}"] = (-(1 << (bits-1)), (1 << (bits-1))-1)
    LIMITS[f"u{bits}"] = (0, (1 << bits)-1)
LIMITS["isize"] = LIMITS["i64"]
LIMITS["usize"] = LIMITS["u64"]


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=40)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def check(path, code=None, stages=STAGES):
    results = set()
    for cc in stages:
        report = json.loads(run(cc, "check", path, "--json", status=int(bool(code))).stdout)
        assert report["ok"] == (not code), report
        if code:
            d = report["diagnostics"][0]
            assert d["code"] == code, (cc, path.read_text()[:500], d)
            results.add((report["revision"], d["file"], d["start"], d["end"]))
        else:
            results.add(report["revision"])
    assert len(results) == 1, (path.read_text()[:500], results)


def compare(path, out, text, trap=None):
    path.write_text(text)
    check(path)
    status = 101 if trap else 42
    vm = run(STAGES[0], "run", path, status=status)
    if trap:
        assert vm.stderr.startswith(trap), vm
    units = {run(cc, "emit-c", path).stdout for cc in STAGES[1:]}
    assert len(units) == 1
    for cc in STAGES:
        for level in ("0", "2"):
            run(cc, "build", path, "--opt", level, "-o", out)
            p = run(out, status=status)
            assert (p.stdout, p.stderr) == (vm.stdout, vm.stderr), (p, vm)
    return units.pop()


def boundaries():
    # Derive extrema by arithmetic and compare casts against Python integers.
    declarations, checks, calls = [], [], []
    for ty, (lo, hi) in LIMITS.items():
        declarations += [f"const {ty} H{ty}=2*{hi//2}+1;", f"const {ty} L{ty}={lo+1}-1;",
                         f"const {ty} Z{ty}=H{ty}-H{ty};",
                         f"const bool B{ty}=({hi-1}+1==H{ty} && L{ty}<H{ty} && "
                         f"L{ty}<=L{ty} && H{ty}>=Z{ty} && H{ty}>L{ty});"]
        body = [f"#check(B{ty} && L{ty}=={lo} && H{ty}=={hi} && Z{ty}==0);"]
        if lo:
            # Signed division rounds towards zero. Remainder follows dividend.
            q = -((-lo)//3)
            for name, expr, value in (("Q", f"L{ty}/3", q), ("R", f"L{ty}%3", lo-3*q),
                                      ("P", f"L{ty}/-3", -q), ("N", f"-H{ty}", -hi),
                                      ("D", f"L{ty}-L{ty}", 0), ("F", f"L{ty}*1", lo)):
                declarations.append(f"const {ty} {name}{ty}={expr};")
                body.append(f"#check({name}{ty}=={value});")
        for dst, (low, high) in LIMITS.items():
            for j, val in enumerate((max(low, lo), min(high, hi))):
                name = f"X{ty}_{dst}_{j}"
                declarations += [f"const {ty} A{name}={val};",
                                 f"const {dst} {name}=cast<{dst}>(A{name}+0);"]
                body.append(f"#check({name}=={val});")
        checks.append(f"void test_{ty}(){{{''.join(body)}}}")
        calls.append(f"test_{ty}();")
    return "\n".join(["module bounds;", *declarations, *checks,
                      f"i32 main(){{{''.join(calls)}return 42;}}"])


LIB = """module lib;
pub enum Color { Red, Green };
pub type Byte=u8;
pub const Color GOOD=Color.Green;
pub const Byte SIZE=BASE*2;
const Byte BASE=20;
pub const bool FLAG=SIZE==40;
"""

APP = """module app;
import lib;
const i32 ANSWER=cast<i32>(COUNT);
const lib.Color PICK=lib.GOOD;
const bool STOP=false && STOP;
const bool YES=(!STOP && lib.FLAG && PICK!=lib.Color.Red) || (1/0==2);
const bool SKIP=YES || (cast<u8>(-2)==0 && 2147483647+1>0);
const lib.Byte COUNT=2+lib.SIZE;
const u8 ZERO=-(1-1);
const i64 NEG=-0009223372036854775808;
const bool ORDER=NEG < -1 && -1 > NEG && NEG + 1 == -9223372036854775807;
const bool SAME=(SKIP==YES) && YES!=STOP;
i32 score(i32 n) #requires(YES && n==ANSWER) #ensures(result==ANSWER){return n;}
i32 main(){
    #prove(SAME && ZERO==0 && COUNT==42);
    #check(SAME && ORDER && -ZERO==0);
    return score(ANSWER);
}
"""

with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed constants ") as folder:
    work = Path(folder)
    path, out = work / "app.c100", work / "out"
    (work / "lib.c100").write_text(LIB)
    unit = compare(path, out, APP)
    assert b"INT64_MIN" in unit and b"=42;" in unit
    compare(path, out, APP.replace("score(ANSWER)", "score(0)"), b"T0004")
    unit = compare(path, out, boundaries())
    assert b"18446744073709551615ULL" in unit

    def source(decl):
        path.write_text("module app; /* λ */ " + decl + " i32 main(){return 0;}")

    # Resolve signed comparisons against the full evaluated initializer.
    # In particular, neither MIN nor a negative expression may be copied
    # into the unsigned order graph as a nonnegative magnitude.
    for ty, (lo, hi) in LIMITS.items():
        if lo >= 0:
            continue
        constants = (f"const {ty} Low={lo + 1}-1;const {ty} High={hi - 1}+1;"
                     f"const {ty} Mid=Low+High;")
        source(constants + f"void test(){{#prove(Low=={lo});#prove(High=={hi});"
               "#prove(Mid==-1);#prove(Low<Mid && Mid<High);}")
        check(path)
        for claim in ("Low>0", f"High<{hi}", "Mid!=-1"):
            source(constants + f"void test(){{#prove({claim});}}")
            check(path, "E0701")

    # Keep the signed snapshot of a copied value. A write invalidates
    # its old bounds, and a local const can still be an unknown parameter.
    for body, code in [
        ("i32 a=Rate;#prove(a<0);a=2;#prove(a>0);", None),
        ("i32 a=Rate;#prove(a<0);a=2;#prove(a<0);", "E0701"),
        ("if(x<Rate){#prove(x<0);}", None),
        ("if(x<Rate){#prove(x>0);}", "E0701"),
        ("if(x<Rate){x=3;#prove(x<0);}", "E0701"),
        ("const i32 X=x;#prove(X==Rate);", "E0700"),
    ]:
        source("const i32 Rate=0-2; void f(i32 x){" + body + "}")
        check(path, code)

    for ty, (lo, hi) in LIMITS.items():
        for expr in [f"{hi}+1", f"{lo}-1", f"{hi}*2", "1/0", "0%0"] + (
                [f"{lo}/-1", f"{lo}%-1", f"-({lo})", f"{lo}*-1"] if lo else ["-(1)"]):
            source(f"const {ty} BAD={expr};")
            check(path, "E0401")

    for decl, code in [
        ("const bool BAD=false || (1/0==0);", "E0401"),
        ("const bool BAD=true && (2147483647+1>0);", "E0401"),
        ("const bool BAD=true || 2147483648>0;", "E0401"),
        ("const bool BAD=false && cast<u8>(256)==256;", "E0401"),
        ("const i32 BAD=cast<i32>(4294967296);", "E0401"),
        ("const u64 MAX=18446744073709551615;const i64 BAD=cast<i64>(MAX);", "E0401"),
        ("const i64 LOW=-9223372036854775808;const u64 BAD=cast<u64>(LOW);", "E0401"),
        ("const u8 BAD=cast<u8>(-1);", "E0401"),
        ("const i32 BAD=1+(2147483647+1)-1;", "E0401"),
        ("const u8 BAD=-0;", "E0400"),
        ("const i32 BAD=-(true);", "E0400"),
        ("const i64 BAD=false-1;", "E0400"),
        ("const i32 BAD=3>=!(0);", "E0400"),
        ("const u8 B=1; const u8 BAD=B/(true<!(B));", "E0400"),
        ("const bool BAD=2147483648 && false;", "E0401"),
        ("const bool BAD=false && 3;", "E0400"),
        ("const bool BAD=true || !3;", "E0400"),
        ("const bool BAD=true || missing;", "E0301"),
        ("const bool BAD=true || missing();", "E0400"),
        ("const bool BAD=true || f();bool f(){return true;}", "E0400"),
        ("const i32 BAD=f;i32 f(){return 42;}", "E0400"),
        ("const i32 BAD=cast<i32>(true);", "E0400"),
        ("const u32 A=1;const i32 BAD=A;", "E0400"),
        ("const u32 A=1;const bool BAD=cast<i32>(1)==A;", "E0400"),
        ("const u8 BAD=BAD;", "E0400"),
        ("pub const bool A=!B;const bool B=A;", "E0400"),
        ("const bool A=false || B;const bool B=A;", "E0400"),
        ("const i32 A=1;const i32 A=2;", "E0302"),
        ("import lib;const u8 BAD=lib.BASE;", "E0301"),
        ("const u8 X=0+1;void f(){#prove(X==0);}", "E0701"),
        ("const bool X=true && false;void f(){#prove(X);}", "E0701"),
    ]:
        source(decl)
        check(path, code)

    # This DAG would take 2**60 leaf visits without sharing the evaluated values.
    chain = "".join(f"const u64 A{i}=A{i+1}+A{i+1};" for i in range(60))
    compare(path, out, f"module app;{chain}const u64 A60=1;"
                       "i32 main(){#check(A0==1152921504606846976);return 42;}")
    # Count only dependencies actually visited. Each identifier adds
    # one evaluator node and each initializer one pending declaration.
    for count in (141, 256, 257):
        source("".join(f"const u64 A{i}=A{i+1};" for i in range(count - 1)) +
               f"const u64 A{count-1}=1;")
        check(path, "E0400" if count > 256 else None)
    for extra in (0, 1):
        chain = "".join(f"const i32 N{i}=N{i+1}" + "+1" * 63 + ";" for i in range(7))
        source(chain + "const i32 N7=0" + "+1" * (63 + extra) + ";")
        check(path, "E0400" if extra else None)
    # Cycle behind a skipped right arm must not consume an extra frame.
    source("".join(f"const bool X{i}=X{i+1};" for i in range(255)) +
           "const bool X255=true || X0;")
    check(path)
    source("const u64 BAD=18446744073709551615+1;")
    out.write_bytes(b"previous")
    for cc in STAGES:
        run(cc, "build", path, "-o", out, status=1)
        assert out.read_bytes() == b"previous"

print("Seed scalar constant evaluation, widths, lazy dependencies and rejection spans passed")
