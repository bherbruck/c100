"""Reproduce numeric context and diagnostic order probes against the C99 checker.

Run after bootstrap with --zero build/c100 and --stream pointing to c100-ir.
The programs use no modules or host input. Every accepted program is also
executed with both interpreters, including guards and checked conversion traps.
"""

import argparse
import hashlib
from pathlib import Path
from random import Random
import tempfile

from test_seed_parity import check, compare_vm


PREFIX = ("module x;type Small=f32;const f32 A=1.0;const f64 B=1.0;"
          "const i32 I=1;const bool K=true;")


def nested():
    for arg in ("fma(1,2,3)", "abs(-1.0)", "-abs(-1.0)", "1+abs(-1.0)",
                "abs(-A)", "abs(-B)", "abs(-I)", "abs(-1)", "abs(2147483648)",
                "fma(1,2,A)", "fma(1,2,B)"):
        for expr in (f"abs({arg})", f"fma(1,{arg},0.5)", f"fma(A,{arg},1.0)",
                     f"fma({arg},A,0.0)", f"fma({arg},B,0.0)"):
            yield "i32 main(){Small x=" + expr + ";return cast<i32>(f32_bits(x)%10000);}"
            yield "i32 main(){f64 x=" + expr + ";return cast<i32>(f64_bits(x)%10000);}"
            yield "i32 main(){auto x=" + expr + ";return cast<i32>(x);}"
            yield "i32 main(){#check(A==" + expr + ");return 42;}"
            yield "i32 main(){#check(" + expr + "==A);return 42;}"


def propagated():
    for arg in ("Some(-2.0)?", "None?", "Some(1)?", "Some(A)?", "Some(B)?", "Some(true)?"):
        for pattern in ("abs(@)", "fma(@,1.0,1.0)", "fma(1.0,@,1.0)", "fma(A,@,0.0)",
                        "fma(@,A,0.0)", "abs(fma(@,1.0,1.0))", "fma(abs(@),1.0,1.0)",
                        "abs(-(@))", "abs((@+1.0))", "abs((@+A))", "abs(1.0+@)",
                        "abs(1+@)", "abs(A+@)", "abs(fma(1.0,@,A))", "fma(abs(1.0),@,0.0)"):
            expr = pattern.replace("@", arg)
            for ty in ("f32", "f64", "i32", "auto"):
                yield ("Option<i32> g(){" + ty + " v=" + expr + ";return Some(cast<i32>(v));}"
                       "i32 main(){match(g()){Some(n)=>{return n;}None=>{return 87;}}}")


def expression(rng, depth):
    if not depth or rng.randrange(5) == 4:
        return rng.choice(("1", "-1", "0.0", "1.5", "1.0", "-0", "-0.0", "16777217",
                           "1.0e50", "1.0000000596046448", "2147483648", "1.0e-47",
                           "A", "B", "A", "I"))

    def child():
        return expression(rng, depth - 1)

    op = rng.choice(("fma", "abs", "neg", "fma", "+", "-", "*", "/", "+", "-",
                     "cast", "A+", "+A", "*I", "abs"))
    if op == "fma":
        return f"fma({child()},{child()},{child()})"
    if op == "abs":
        return f"abs({child()})"
    if op == "neg":
        return f"-({child()})"
    if op == "cast":
        dest = rng.choice(("f32", "f64", "i32"))
        return f"cast<{dest}>({child()})"
    if op == "A+":
        return f"(A+{child()})"
    if op in ("+A", "*I"):
        return f"({child()}{op})"
    return f"({child()}{op}{child()})"


def mixed():
    rng = Random(417)
    seen = set()
    while len(seen) < 620:
        expr = expression(rng, rng.choice((2, 3, 4)))
        dest = rng.choice(("f32", "f64", "auto", "const", "variable", "array", "guard"))
        if (dest, expr) in seen:
            continue
        seen.add((dest, expr))
        if dest == "guard":
            yield "i32 main(){#check(A==" + expr + ");return 42;}"
        elif dest == "const":
            yield "const bool F=false && (A==" + expr + ");i32 main(){#prove(!F);return 42;}"
        elif dest == "array":
            yield "i32 main(){Small[2] a=[" + expr + ",A];return cast<i32>(f32_bits(a[0])%10000);}"
        elif dest == "variable":
            yield "Small g(Small x){return x;} i32 main(){return cast<i32>(f32_bits(g(" + expr + "))%10000);}"
        else:
            yield "i32 main(){" + dest + " a=" + expr + ";return cast<i32>(a);}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zero", type=Path, default=Path("build/c100"))
    parser.add_argument("--stream", type=Path, default=Path("build/c100-ir-linux-x86_64/bin/c100-ir"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "x.c100"
        for cases, count, expected in ((nested, 275, 140), (propagated, 360, 112), (mixed, 620, 272)):
            accepted = 0
            digest = hashlib.sha256()
            for index, body in enumerate(cases(), 1):
                source = (PREFIX + body).encode()
                digest.update(source + b"\n")
                path.write_bytes(source)
                origin = (cases.__name__, index, source)
                _, cold = check([args.zero, "check", path, "--json"])
                warm = check([args.stream, "--check"], source)
                assert cold == warm, (origin, cold, warm)
                if cold is None:
                    compare_vm(args.zero, args.stream, path, source, origin, hashlib.sha256(source).hexdigest())
                    accepted += 1
            assert (index, accepted) == (count, expected), (cases.__name__, index, accepted)
            if cases is mixed:
                # Detect changes to RNG sampling even when the counts still match.
                assert digest.hexdigest() == "6497c72bf6c354e0b90faa6ea2b5b3fe55fae45b6ead503fff8200408ebe2d39"
            print(f"{cases.__name__}: {index} matched checks, {accepted} executions")


if __name__ == "__main__":
    main()
