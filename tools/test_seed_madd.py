"""Cross-stage mandatory proofs for fused, separate and imported multiply-add."""
from fractions import Fraction
import json
from pathlib import Path
import sys
import tempfile

from test_float_madd import BIG, EXAMPLE, FORMATS, MAX, expected, program
from test_seed_borrowed import BUILD, NO_TOOLS, ROOT, STAGES, check, compare, run
from test_seed_float_proofs import goal, refuse

ZERO = STAGES[0]
IMPORT = ROOT / "examples/numerical/product_add.c100"
BOXES = (BIG, (1, 1, 1), (1, 1, 1000), (8, 7, 8), (768, 769, 1), (769, 768, 1),
         (3, 683, 1), (4, 775, 997))


def proposal(src, fmt, rounds, box, n, d, *, imported=False):
    source = program(fmt, rounds, box, (n, d))
    if imported:
        source = source.replace("module calc;", "module calc; import accuracy;")
        source = source.replace("x * y + z", "accuracy.product(x,y) + z")
    src.write_text(source)
    limit, _ = expected(fmt, rounds, box)
    requested = Fraction(n, d)
    if requested >= limit:
        check(src)
        return None
    # The two narrow binary32 boxes can only reach the final half-gap
    # with this witness. All other fixtures must attain the enclosure.
    if fmt.width == 32 and rounds == 2 and box in ((3, 683, 1), (4, 775, 997)):
        limit = expected(fmt, 1, box)[0]
    violation = limit > requested
    code = "E0701" if violation else "E0700"
    check(src, code)
    report = json.loads(run(ZERO, "check", src, "--json", status=1)[0])
    if violation:
        assert report["certificate"] == "refuted"
        args = list(map(int, report["witness"]["args"]))
        assert args[:7] == [fmt.width, rounds, *box, n, d]
        x, y, z, product, out = args[7:]
        a, b, c = map(fmt.real, (x, y, z))
        assert all(abs(v) <= lim for v, lim in zip((a, b, c), box))
        assert product == (fmt.mul(x, y) if rounds == 2 else 0)
        assert out == (fmt.fma(x, y, z) if rounds == 1 else fmt.add(product, z))
        assert abs(fmt.real(out) - (a * b + c)) == limit > requested
    else:
        assert report["certificate"] == "unknown" and "witness" not in report
    return code


def boundaries(src, out):
    check(EXAMPLE)
    for fmt in FORMATS:
        for rounds in (1, 2):
            for box in BOXES:
                exact, _ = expected(fmt, rounds, box)
                n, d = exact.numerator, exact.denominator
                threshold = (n * MAX + d - 1) // d
                for ratio in ((n, d), (MAX, MAX), (threshold, MAX), (threshold - 1, MAX)):
                    proposal(src, fmt, rounds, box, *ratio)
                assert proposal(src, fmt, rounds, box, 0, 1) == "E0701"
            refuse(src, out)
            assert proposal(src, fmt, rounds, (1, 1, 2), 1, 1 << (fmt.f + 1)) == "E0701"
            refuse(src, out)
            # A maximum numerator and small denominator remain a valid loose bound.
            assert proposal(src, fmt, rounds, BIG, MAX, 1) is None
            renamed = src.read_text().replace("pub #pure", "pub #pure #terminates")
            renamed = renamed.replace("real(x)*real(y)", "((real(x))*(real(y)))")
            renamed = renamed.replace("z)", "third)").replace("+ z;", "+ third;")
            src.write_text(renamed.replace("1000.0", "1e3"))
            check(src)


def shape(src, out):
    for rounds in (1, 2):
        base = program(FORMATS[1], rounds)
        result = "fma(x,y,z)" if rounds == 1 else "x * y + z"
        for old, new in (
            ("finite(y) && finite(z)", "(finite(y) && finite(z))"),
            ("finite(z)", "finite(y)"), ("abs(z)", "abs(x)"),
            ("abs(z) <= 1000.0", "abs(z) < 1000.0"),
            ("finite(result)", "finite(x)"), ("finite(result)", "true"),
            ("1000.0", "1001.0"), ("1000.0", "1.5"), ("1000.0", "0.0"),
            ("1000.0", "1e400"), ("1000.0", "1000.0+0.0"),
            (result + ";", ("fma(x,z,y)" if rounds == 1 else "y*x + z") + ";"),
            (result + ";", "x*(y+z);"), (result + ";", "x*y - z;"),
            ("return ", "#check(true); return "), ("return ", "z = 0; return "),
            ("#requires(finite", "#requires(true) #requires(finite"),
        ):
            assert old in base
            src.write_text(base.replace(old, new, 1))
            check(src, "E0700")
        refuse(src, out)
        for old, new in (
            ("(real(x)*real(y) + real(z))", "real(x)*real(y) + real(z)"),
            ("(real(x)*real(y) + real(z))", "(real(x)*(real(y) + real(z)))"),
            ("real(z)", "real(x)"), ("real(result)", "real(z)"),
            ("real(z)", "real(z,z)"), ("real(z)", "real(z)+0"),
            ("pub #pure", "pub async"), ("pub #pure", "i32 real(i32 n){return n;} pub #pure"),
        ):
            assert old in base
            src.write_text(base.replace(old, new, 1))
            for cc in STAGES:
                run(cc, "check", src, status=1, env=NO_TOOLS)
        for invalid in ("1,0", "1+1,1", f"{MAX+1},1", "1,-1"):
            pos = base.index("rational(")+9
            src.write_text(base[:pos] + invalid + base[base.index(")", pos):])
            check(src, "E0400")
    # A direct call to a function named fma does not fuse operations.
    function = "f64 fma(f64 a,f64 b,f64 c){return a*b+c;}"
    src.write_text(program(FORMATS[1], 1).replace("pub #pure", function+" pub #pure"))
    check(src, "E0700")


def dependencies(src, out):
    check(IMPORT)
    dep = src.with_name("accuracy.c100")
    for fmt in FORMATS:
        scale = 1 << (fmt.f - 18)
        leaf = goal(fmt.width, 1, scale)
        dep.write_text(leaf)
        box = (768, 769, 1)
        assert proposal(src, fmt, 2, box, 2, scale, imported=True) is None
        assert proposal(src, fmt, 2, box, 1, scale, imported=True) == "E0701"
        assert proposal(src, fmt, 2, (1, 1, 1), 1, 1 << (fmt.f + 1), imported=True) == "E0701"
        assert proposal(src, fmt, 2, (1, 1, 1), 3, 1 << (fmt.f + 2), imported=True) is None
        assert proposal(src, fmt, 2, box, 2, scale, imported=True) is None
        caller = src.read_text()
        # Ordinary helper inference follows the exact product replay.
        # It cannot bypass a refuted imported proof or a guard mismatch.
        marked = caller.replace("#pure", "#pure #terminates")
        src.write_text(marked)
        check(src)
        dep.write_text(goal(fmt.width, 1, scale + 1))
        check(src, "E0701")
        dep.write_text(leaf)
        src.write_text(marked.replace("product(x,y)", "product(x,z)"))
        check(src, "E0700")
        src.write_text(marked)
        dep.write_text(leaf.replace("#pure", "#pure #terminates"))
        check(src)
        dep.write_text(leaf)
        compare(src, out, caller + "i32 main(){#check(op(4,5,-1)==19);return 42;}")
        compare(src, out, caller + "i32 main(){auto x=op(769,5,1);return 42;}", b"T0004")
        for args in ("y,x", "x,x", "x,z", "x+0,y"):
            src.write_text(caller.replace("product(x,y)", f"product({args})"))
            check(src, "E0700")
        src.write_text(caller)
        dep.write_text(goal(fmt.width, 1, scale + 1))
        check(src, "E0701")
        refuse(src, out)
        dep.write_text(leaf.replace("x * y;", "x + y;"))
        # The proposed edge needs a product-shaped leaf. Report the
        # importing claim, with no witness for the invalid proof shape.
        for cc in STAGES:
            data = json.loads(run(cc, "check", src, "--json", status=1)[0])
            diagnostic = data["diagnostics"][0]
            assert diagnostic["code"] == "E0700" and diagnostic["file"] == str(src), data
            assert diagnostic["start"] == src.read_text().index("#ensures(abs(real")
            assert "witness" not in data
        dep.write_text(leaf[:leaf.index("#ensures(abs(real")] + "{return x*y;}")
        check(src, "E0700")
        # Forward local helper and direct binding after a harmless rename.
        local = caller.replace("import accuracy;", "").replace("accuracy.product", "mul")
        local += leaf[leaf.index("pub #pure"):].replace("product", "mul")
        src.write_text(local)
        check(src)
        alias = local.replace("return mul(", "auto callback = mul; return callback(")
        src.write_text(alias)
        check(src, "E0700")


def guards(src, out):
    for fmt in FORMATS:
        f = f"f{fmt.width}"
        x = fmt.one + 1
        y = fmt.one - 2
        z = fmt.one | fmt.sign
        fused = fmt.fma(x, y, z)
        separate = fmt.add(fmt.mul(x, y), z)
        assert fused != separate
        both = program(fmt, 1).replace("op(", "fused(")
        both += program(fmt, 2).split("module calc;")[1].replace("op(", "separate(")
        values = ",".join(f"{f}_from_bits({a})" for a in (x, y, z))
        compare(src, out, both + f"""i32 main(){{
            #check({f}_bits(fused({values}))=={fused});
            #check({f}_bits(separate({values}))=={separate});
            return 42;
        }}""")
        compare(src, out, both+"i32 main(){auto x=fused(1,1,0.0/0.0);return 42;}", b"T0004")
        compare(src, out, both+"i32 main(){auto x=separate(1,1,1001);return 42;}", b"T0004")


def benchmark_replay(before, after):
    """Measure whole stream checks over multiple linked users of one product."""
    import resource
    import statistics
    import subprocess
    import time

    def measure(stream, data):
        first = resource.getrusage(resource.RUSAGE_CHILDREN)
        start = time.perf_counter_ns()
        result = subprocess.run([stream, "--check"], input=data, capture_output=True, timeout=30)
        wall = time.perf_counter_ns() - start
        last = resource.getrusage(resource.RUSAGE_CHILDREN)
        assert (result.returncode, result.stdout, result.stderr) == (0, b"", b""), result
        cpu = (last.ru_utime - first.ru_utime) + (last.ru_stime - first.ru_stime)
        return cpu * 1000, wall / 1e6

    base = IMPORT.read_text().split("pub #pure", 1)[1].replace("accuracy.product", "product")
    product = goal(64, 1, 1000000000).split("pub #pure", 1)[1]
    for count in (1, 32, 63):
        callers = "".join("pub #pure" + base.replace("blend", f"b{i}") for i in range(count))
        data = ("module demo;\n" + callers + "pub #pure" + product).encode()
        streams = (before, after)
        samples = [[], []]
        for iteration in range(10):
            for index in ((0, 1) if iteration % 2 == 0 else (1, 0)):
                sample = measure(streams[index], data)
                if iteration:
                    samples[index].append(sample)
        for stream, times in zip(streams, samples):
            cpu, wall = map(statistics.median, zip(*times))
            print(f"{stream} callers={count} bytes={len(data)} cpu_ms={cpu:.3f} wall_ms={wall:.3f}")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--benchmark-replay":
        benchmark_replay(*sys.argv[2:])
        sys.exit(0)
    with tempfile.TemporaryDirectory(dir=BUILD) as temp:
        src, out = Path(temp)/"case.c100", Path(temp)/"app"
        boundaries(src, out)
        shape(src, out)
        dependencies(src, out)
        guards(src, out)
    print("Seed binary32 and binary64 fused, separate and imported product bounds, ties and unknowns passed")
