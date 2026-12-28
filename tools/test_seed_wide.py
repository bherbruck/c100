"""Differential tests of full-width integers, address types and decimal limits."""
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]
LIMITS = {}
for bits in (8, 16, 32, 64):
    LIMITS[f"i{bits}"] = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1)
    LIMITS[f"u{bits}"] = (0, (1 << bits) - 1)
LIMITS["isize"] = LIMITS["i64"]
LIMITS["usize"] = LIMITS["u64"]


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def compare(path, out, source, trap=None):
    path.write_text("module wide;\n" + source)
    status = 101 if trap else 42
    vm = run(STAGES[0], "run", path, status=status)
    if trap:
        assert vm.stderr.startswith(trap), (source, vm.stderr)
    assert len({run(cc, "emit-c", path).stdout for cc in STAGES[1:]}) == 1
    for cc, opt in zip(STAGES[2:], ("0", "2")):
        run(cc, "build", path, "--opt", opt, "-o", out)
        p = run(out, status=status)
        assert (p.stdout, p.stderr) == (vm.stdout, vm.stderr), (source, vm, p)


def reject(path, source, code):
    path.write_text("module wide;\n" + source)
    errors = []
    for cc in STAGES:
        data = json.loads(run(cc, "check", path, "--json", status=1).stdout)
        assert not data["ok"]
        d = data["diagnostics"][0]
        errors.append((d["code"], d["start"], d["end"]))
    assert errors[0][0] == code and len(set(errors)) == 1, (source, errors)


def cast_pairs():
    # Include both endpoints of the common range for all 100 ordered pairs.
    functions, calls = [], []
    for src, (lo, hi) in LIMITS.items():
        body = []
        for dst, (dlo, dhi) in LIMITS.items():
            for i, value in enumerate((max(lo, dlo), min(hi, dhi))):
                v = f"v_{dst}_{i}"
                body.append(f"{src} {v}={value}; #check(cast<{dst}>({v})=={value});")
        functions.append(f"void from_{src}(){{{' '.join(body)}}}")
        calls.append(f"from_{src}();")
    return "\n".join(functions) + f"i32 main(){{{' '.join(calls)}return 42;}}"


def products():
    # Compare representable products with independent Python integer results.
    functions, calls = [], []
    for ty in ("i64", "u64"):
        lo, hi = LIMITS[ty]
        functions.append(f"#pure void test_{ty}({ty} a,{ty} b,{ty} z){{#check(a*b==z);}}")
        points = {lo, lo + 1, hi, hi - 1, 0, 1, 2, 3, 3037000499, 4294967295, 4294967296}
        if lo:
            points.update([-1, -2, -3037000499, lo // 2, hi // 2])
        for x in sorted(points):
            for y in sorted(points):
                if lo <= x * y <= hi:
                    calls.append(f"test_{ty}({x},{y},{x*y});")
    return "\n".join(functions) + f"i32 main(){{{' '.join(calls)}return 42;}}"


LIMIT_CASES = """
const i64 MIN=-0009223372036854775808;
const u64 MAX=00018446744073709551615;
const isize LAST=9223372036854775807;
const usize END=18446744073709551615;
i32 main(){
    i64 n=9223372036854775807;
    #check(MIN+1==-n && MIN+n==-1);
    #check(MIN-MIN==0 && n-n==0);
    #check(MIN/3==-3074457345618258602 && MIN%3==-2);
    #check(MIN/-2==4611686018427387904);
    #check(1+18446744073709551614==MAX);
    #check(18446744073709551615-MAX==0);
    #check(MAX/4294967296==4294967295 && MAX%4294967296==4294967295);
    #check(MAX>9223372036854775808 && n==cast<i64>(LAST));
    #check(END==cast<usize>(MAX) && cast<u64>(END)==MAX);
    #check(false && MIN%-1==0 || true);
    #check(true || END+1==0);
    auto offset=END-18446744073709551573;
    return cast<i32>(offset);
}
"""

GUARDS = """
type Op=fn(i64 x,usize n)->u64 #pure
    #requires(x==-9223372036854775808) #ensures(result==18446744073709551615);
#pure u64 invoke(Op f,i64 x,usize n){return f(x,n);}
u64 take(i64 a,usize b)
    #requires(a==-0009223372036854775808) #ensures(result==00018446744073709551615)
{ return cast<u64>(b); }
i32 main(){
    auto value=invoke(take,-9223372036854775808,18446744073709551615);
    #check(value==18446744073709551615);
    return 42;
}
"""

with tempfile.TemporaryDirectory(dir=BUILD) as directory:
    path = Path(directory) / "wide integers.c100"
    out = path.with_suffix(".out")
    compare(path, out, LIMIT_CASES)
    compare(path, out, cast_pairs())
    compare(path, out, products())
    compare(path, out, GUARDS)
    compare(path, out, GUARDS.replace("take,-9223372036854775808", "take,0"), "T0004")
    compare(path, out, GUARDS.replace("take,-9223372036854775808,18446744073709551615",
                                     "take,-9223372036854775808,0"), "T0005")
    reject(path, GUARDS.replace("a==-0009223372036854775808", "a==-9223372036854775807"), "E0400")
    reject(path, GUARDS.replace("usize b", "u64 b"), "E0400")
    reject(path, GUARDS.replace(")->u64 #pure", ")->u64"), "E0600")

    for ty in ("i64", "u64", "isize", "usize"):
        lo, hi = LIMITS[ty]
        for value, code in ((hi + 1, "E0401"), (lo - 1, "E0401" if lo else "E0400")):
            reject(path, f"const {ty} X={value};i32 main(){{return 0;}}", code)
            reject(path, f"i32 main(){{{ty} x={value};return 0;}}", code)
        setup = f"i32 main(){{{ty} low={lo};{ty} high={hi};"
        ops = ["high+1", "low-1", "high*high", "low/-1", "low%-1", "-low"] if lo else [
            "high+1", "low-1", "high*high", "-high"]
        if ty == "i64":
            ops += ["low*-1", "-1*low", "high-low", "low+low", "high*(-2)"]
        for expr in ops:
            compare(path, out, setup + f"auto z={expr};return 42;}}", "T0001")
        compare(path, out, setup + "auto z=high/0;return 42;}", "T0002")
        compare(path, out, setup + "auto z=low%0;return 42;}", "T0002")
    for src, value, dst in [
        ("u64", 2**63, "i64"), ("u64", 2**64 - 1, "u32"), ("usize", 2**63, "isize"),
        ("i64", -(2**63), "u64"), ("i64", -(2**31)-1, "i32"), ("isize", -1, "usize"),
        ("i8", -1, "u64"), ("usize", 2**64 - 1, "i8"),
    ]:
        compare(path, out, f"i32 main(){{{src} a={value};auto b=cast<{dst}>(a);return 42;}}",
                "T0009")
    for statement in [
        "u64 x=1;usize y=x;", "usize x=1;u64 y=x;", "isize x=1;i64 y=x;",
        "i64 x=1;isize y=x;", "u64 x=1;usize y=1;#check(x==y);", "u64 x=-0;",
    ]:
        reject(path, "i32 main(){" + statement + "return 0;}", "E0400")
    for expr in ["18446744073709551615", "cast<u64>(4294967296)", "9" * 500]:
        reject(path, "i32 main(){auto x=" + expr + ";return 0;}", "E0401")
    reject(path, "i32 main(){u64 x=" + "0"*500 + "18446744073709551616;return 0;}", "E0401")
print("Seed full-width arithmetic, decimal bounds, address types, casts and callbacks passed")
