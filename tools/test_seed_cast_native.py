"""Boundary oracles for all 100 integer conversions in the self-hosted LLVM path."""
from pathlib import Path
import tempfile

from test_seed_native import BUILD, SEEDS, oracle, run, tool_env


def domains():
    limits = {}
    for prefix in ("i", "u"):
        for size in ("8", "16", "32", "64", "size"):
            width = 64 if size == "size" else int(size)
            modulus = 1 << width
            lo = -(modulus // 2) if prefix == "i" else 0
            limits[prefix + size] = lo, lo + modulus - 1
    return limits


def matrix():
    """Embed exact decimal endpoints. A cast must preserve the mathematical value."""
    functions, calls = [], []
    for source, (left, right) in domains().items():
        body = [f"void try_{source}() {{", f"    {source} x = 0;"]
        for dest, (bottom, top) in domains().items():
            lo, hi = max(left, bottom), min(right, top)
            for n in sorted({lo, hi, 0, 1, max(-1, lo)}):
                body.append(f"    x = {n}; #check(cast<{dest}>(x) == {n});")
        functions.append("\n".join(body + ["}"]))
        calls.append(f"    try_{source}();")
    return "\n".join(["module limits;", *functions, "i32 main() {", *calls, "    return 42;", "}"])


def failures():
    # The first value outside an endpoint can still have the same low
    # bits as an accepted input. Test signed range, high bits and sign
    # changes, including equal-width and widening conversions.
    bounds = domains()
    for source, dest, side in (
        ("i16", "i8", -1), ("i16", "i8", 1), ("i64", "u8", 1),
        ("i32", "u64", -1), ("i8", "u8", -1), ("u8", "i8", 1),
        ("u32", "i16", 1), ("u64", "u32", 1), ("u64", "i64", 1),
        ("usize", "isize", 1), ("isize", "usize", -1),
    ):
        lo, hi = bounds[dest]
        invalid = lo - 1 if side < 0 else hi + 1
        valid = invalid - side
        assert bounds[source][0] <= invalid <= bounds[source][1]
        # Invoke the same checked narrowing site once on a legal boundary
        # and once on its neighbor. The outer cast cannot mask a trap.
        expr = f"cast<{dest}>(x)"
        yield f"""module invalid;
const {source} legal = {valid};
const {source} illegal = {invalid};
{source} roundtrip({source} x){{return cast<{source}>({expr});}}
i32 main(){{
    #check(roundtrip(legal) == legal);
    auto unused = roundtrip(illegal);
    return 42;
}}
""", ("T0009", expr)
    # An already-trapping operand has priority over any cast guard.
    yield """module prior;
i32 main(){i64 x=9223372036854775807;return cast<i32>(x+1);}
""", ("T0001", "x+1")


def main():
    env = tool_env()
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed cast ") as tmp:
        out = Path(tmp) / "run"
        for i, (text, expected) in enumerate([(matrix(), 42), *failures()]):
            src = Path(tmp) / f"cast{i}.c100"
            src.write_text(text)
            status, streams = oracle(src, text, expected)
            ir = {run(cc, "emit-llvm", src, env=env)[0] for cc in SEEDS}
            assert len(ir) == 1, (i, "stage disagreement")
            for opt in ("0", "2"):
                cc = SEEDS[(i + int(opt)) % len(SEEDS)]
                run(cc, "build", src, "--native", "--opt", opt, "--print-result",
                    "-o", out, env=env)
                got = run(out, status=status)
                assert got == streams, (cc, opt, text, got, streams)
                out.unlink()
    print("Seed LLVM integer casts, 100 endpoint pairs, sign changes and trap precedence passed")


if __name__ == "__main__":
    main()
