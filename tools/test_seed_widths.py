"""Differential tests for 8-, 16- and 32-bit seed integers."""
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]
RANGES = {}
for bits in (8, 16, 32):
    RANGES[f"i{bits}"] = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1)
    RANGES[f"u{bits}"] = (0, (1 << bits) - 1)


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=20)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def compare(path, out, source, trap=None):
    path.write_text("module widths;\n" + source)
    status = 101 if trap else 42
    vm = run(STAGES[0], "run", path, status=status)
    if trap:
        assert vm.stderr.startswith(trap), (source, vm.stderr)
    translations = {run(cc, "emit-c", path).stdout for cc in STAGES[1:]}
    assert len(translations) == 1, source
    for cc, opt in zip(STAGES[2:], ("0", "2")):
        run(cc, "build", path, "--opt", opt, "-o", out)
        native = run(out, status=status)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (source, vm, native)


def reject(path, source, code):
    path.write_text("module widths;\n" + source)
    errors = []
    for cc in STAGES:
        data = json.loads(run(cc, "check", path, "--json", status=1).stdout)
        assert not data["ok"]
        d = data["diagnostics"][0]
        errors.append((d["code"], d["start"], d["end"]))
    assert errors[0][0] == code and len(set(errors)) == 1, (source, errors)


def byte_pairs(path, out):
    # Compare every byte pair with widened arithmetic. A separate corpus
    # checks operations that must trap instead of yielding a value.
    source = ["module byte_pairs;"]
    for ty, low, high in (("i8", -128, 127), ("u8", 0, 255)):
        source.append(f"""#pure void pairs_{ty}() {{
            i32 i = {low};
            while (i <= {high}) {{
                i32 j = {low};
                while (j <= {high}) {{
                    {ty} a = cast<{ty}>(i);
                    {ty} b = cast<{ty}>(j);""")
        for op in ("<", ">", "<=", ">=", "==", "!="):
            source.append(f"    #check((a {op} b) == (i {op} j));")
        for op in ("+", "-", "*"):
            source.append(f"""if ({low} <= i {op} j && i {op} j <= {high}) {{
                #check(cast<i32>(a {op} b) == i {op} j);
            }}""")
        source.append("""
                    if (j != 0 && !(i == -128 && j == -1)) {
                        #check(cast<i32>(a / b) == i / j);
                        #check(cast<i32>(a % b) == i % j);
                    }
                    j = j + 1;
                }
                i = i + 1;
            }
        }""")
    source.append("i32 main() { pairs_i8(); pairs_u8(); return 0; }")
    path.write_text("\n".join(source))
    run(STAGES[0], "run", path)
    for cc in STAGES:
        for opt in ("0", "2"):
            run(cc, "build", path, "--opt", opt, "-o", out)
            run(out)


def conversions():
    # Both endpoints of the common range for every source and destination,
    # including cases that cross the sign boundary without losing a bit.
    functions = []
    calls = []
    for src, (lo, hi) in RANGES.items():
        body = []
        for dest, (dlo, dhi) in RANGES.items():
            for i, v in enumerate((max(lo, dlo), min(hi, dhi))):
                var = f"v_{dest}_{i}"
                body.append(f"{src} {var}={v}; #check(cast<{dest}>({var})=={v});")
        functions.append(f"void check_{src}(){{{' '.join(body)}}}")
        calls.append(f"check_{src}();")
    return "\n".join(functions) + f"i32 main(){{{' '.join(calls)}return 42;}}"


BOUNDS = """
const i8 LOW8=-000128;
const i16 LOW16=-32768;
const u8 HIGH8=000255;
const u16 HIGH16=65535;
i32 main(){
    auto a=LOW8;
    const auto b=HIGH16;
    i8 x=127;
    i16 y=32767;
    #check(-128==a && a < x && y > LOW16);
    #check(x+LOW8 == -1 && LOW16+y == -1);
    #check(254+1==HIGH8 && 1+(65532+2)==b);
    #check(LOW16/3 == -10922 && LOW16%3 == -2);
    #check(LOW8/-3 == 42 && LOW8%-3 == -2);
    #check(HIGH16/HIGH16==1 && HIGH16%2==1);
    #check(HIGH8*1==255 && 65535-b==0);
    #check(true || LOW8/-1==0);
    #check(!(false && b+1==0));
    u8 zero=0;
    zero=-zero;
    #check(zero==0);
    auto next=1+(HIGH8-214);
    return cast<i32>(next);
}
"""

CALLBACK = """
type Mix=fn(i8 x,u8 y,i16 offset)->u16 #pure #requires(x>=-100) #ensures(result==42);
#pure u16 mix(i8 a,u8 b,i16 bias) #requires(a>=-100) #ensures(result==42) {
    auto sum=cast<i16>(a)+cast<i16>(b)+bias;
    return cast<u16>(sum);
}
#pure u16 apply(Mix f){return f(-100,255,-113);}
i32 main(){return cast<i32>(apply(mix));}
"""

with tempfile.TemporaryDirectory(dir=BUILD) as directory:
    path = Path(directory) / "widths.c100"
    out = path.with_suffix(".out")
    byte_pairs(path, out)
    compare(path, out, conversions())
    compare(path, out, BOUNDS)
    compare(path, out, CALLBACK)
    compare(path, out, CALLBACK.replace("f(-100", "f(-101"), "T0004")
    compare(path, out, CALLBACK.replace("255,-113", "255,-112"), "T0005")

    for ty in ("i8", "u8", "i16", "u16"):
        lo, hi = RANGES[ty]
        for bad, code in [(lo - 1, "E0401" if lo else "E0400"), (hi + 1, "E0401")]:
            reject(path, f"i32 main(){{{ty} x={bad};return 0;}}", code)
            reject(path, f"const {ty} x={bad};i32 main(){{return 0;}}", code)
        reject(path, f"i32 main(){{{ty} x=1;return x;}}", "E0400")
        reject(path, f"i32 main(){{{ty} x=1;#check({hi+1}==x);return 0;}}", "E0401")
        setup = f"i32 main(){{{ty} low={lo};{ty} high={hi};"
        cases = ["high+1", "low-1", "high*high", "-low" if lo else "-high"]
        if lo:
            cases += ["low/-1", "low%-1"]
        for expr in cases:
            compare(path, out, setup + f"auto z={expr};return 42;}}", "T0001")
        compare(path, out, setup + "auto z=high%0;return 42;}", "T0002")
        # A cast's input evaluates before the destination check.
        compare(path, out, setup + "auto z=cast<i32>(high+1);return 42;}", "T0001")
        for bad in (lo - 1, hi + 1):
            compare(path, out, f"i32 main(){{auto x=cast<{ty}>({bad});return 42;}}", "T0009")

    for src, value, dst in [("i8", -1, "u16"), ("u16", 32768, "i16"),
                            ("u32", 4294967295, "u8"), ("i16", -129, "i8")]:
        compare(path, out, f"i32 main(){{{src} x={value};auto y=cast<{dst}>(x);return 42;}}",
                "T0009")
    for statement in ["i8 x=1;u8 y=x;", "i16 x=1;u16 y=x;", "i16 x=1;i8 y=1;x=x+y;",
                      "u8 x=-0;", "i8 x=cast<i8>(false);", "u16 x=1;auto y=cast<bool>(x);"]:
        reject(path, "i32 main(){" + statement + "return 0;}", "E0400")
    for signature in ("fn(u8)->i16", "fn(i8)->u16", "fn(i16)->i16"):
        reject(path, f"type F={signature}; i16 grow(i8 x){{return cast<i16>(x);}}"
               "i32 main(){F f=grow;return 0;}", "E0400")
    for stub in ("i8 io_mode(){return 0;}", "i32 io_read(u16 n){return 0;}"):
        path.write_text("module host; " + stub + "i32 main(){return 0;}")
        for cc in STAGES:
            run(cc, "build", path, "--host", "bootstrap/host.c", "-o", out, status=1)
print("Seed integer widths, literal ranges, casts, callbacks, traps and diagnostics passed")
