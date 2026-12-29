"""Check separate and fused rounding claims, domains, evidence and publication."""
from fractions import Fraction as Q
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from test_live_certificate import CC, start
from test_numerical_profile import Binary
from test_proof_jobs import wait, quit_session

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/numerical/multiply_add.c100"
CHECKER = ROOT / "tools/rounding.c100"
RULES = ("ieee-fma-v1", "ieee-mul-add-v1")
BIG = (1000, 1000, 1000)
MAX = (1 << 64) - 1
FORMATS = (Binary(32, 23), Binary(64, 52))


def run(*args, status=0, cc=CC):
    result = subprocess.run([cc, *args], text=True, capture_output=True, timeout=45)
    assert result.returncode == status, (args, result.returncode, result.stdout[:700], result.stderr[:500])
    return result


def request(*args, **options):
    obj = json.loads(run(*args, "--json", **options).stdout)
    assert obj["ok"] == (options.get("status", 0) == 0), obj
    return obj


def evaluate(function, *args):
    return int(run("eval", CHECKER, function, "--root", ROOT, *map(str, args)).stdout)


def expected(fmt, rounds, box):
    a, b, c = box
    ab, total = a * b, a * b + c
    bp, bs = ab.bit_length() - 1, total.bit_length() - 1
    # Compute spacing from exact predecessor words, including the join
    # at one. A fused proof can reuse its older, wider product field
    # when the sum field did not change.
    hp = (ab - fmt.real(fmt.rounded(ab) - 1)) / 2
    hs = (total - fmt.real(fmt.rounded(total) - 1)) / 2
    assert hp.numerator == hs.numerator == 1
    ep = hp.denominator.bit_length() - 1
    es = hs.denominator.bit_length() - 1
    if rounds == 1 and es == fmt.f + 1 - bs:
        ep = fmt.f + 1 - bp
    error = hs + (hp if rounds == 2 else 0)
    return error, (ab, total, bp, bs, ep, es, error.numerator, error.denominator)


def program(fmt, rounds, box=BIG, ratio=None):
    a, b, c = box
    if ratio is None:
        exact, _ = expected(fmt, rounds, box)
        ratio = (exact.numerator, exact.denominator)
    result = "fma(x,y,z)" if rounds == 1 else "x * y + z"
    ty = f"f{fmt.width}"
    return f"""module calc;
pub #pure {ty} op({ty} x, {ty} y, {ty} z)
    #requires(finite(x) && finite(y) && finite(z))
    #requires(abs(x) <= {a}.0 && abs(y) <= {b}.0 && abs(z) <= {c}.0)
    #ensures(finite(result))
    #ensures(abs(real(result) - (real(x)*real(y) + real(z))) <= rational({ratio[0]}, {ratio[1]}))
{{
    return {result};
}}
"""


def issue(*args, **options):
    return request("prove", src, "--certify", "op", "-o", cert, *args, **options)


def replay(status=0):
    return request("replay-proof", src, "op", cert, status=status)


def pin(rounds, *values):
    return "op@" + RULES[rounds - 1] + "=" + ":".join(map(str, values))


def positive():
    info = request("prove", EXAMPLE, "--strict")
    assert all(site["status"] == "proved" for site in info["obligations"])
    assert [row["kind"] for row in info["inventory"]["formulas"]["roots"]] == [
        RULES[0], RULES[0], RULES[1], RULES[1]]
    coverage = request("prove", EXAMPLE, "--certificate-coverage")
    assert [row["rule"] for row in coverage["functions"]] == list(RULES)
    for fmt in FORMATS:
        for rounds in (1, 2):
            for box in (BIG, (1, 1, 1), (1, 1, 1000), (8, 7, 7), (8, 7, 8), (8, 7, 9),
                        (8, 8, 1), (512, 512, 1), (765, 685, 263), (13, 571, 642)):
                error, row = expected(fmt, rounds, box)
                ab, total, bp, bs, ep, es, n, d = row
                src.write_text(program(fmt, rounds, box))
                result = issue("--strict")
                assert result == replay()
                assert result["rule"] == RULES[rounds - 1]
                assert result["roundings"] == rounds and result["inputRadii"] == list(box)
                assert (result["productRadius"], result["sumRadius"]) == (ab, total)
                assert Q(result["errorEnclosure"]) == error
                assert not result["whole_program"] and not result["native_code"]
                assert ("rounded-product-range" in result["checked"]) == (rounds == 2)
                request("check", src, "--require-cert", pin(rounds, fmt.width, *box, n, d), cert)
                exponent = es if rounds == 1 else ep
                units = error * (1 << exponent)
                assert units.denominator == 1
                proof = [fmt.width, rounds, *box, n, d, ab, total, bp, bs, ep, es, int(units), exponent]
                assert evaluate("multiply_add_bound", *proof) == 1
                proof[6] += 1
                assert evaluate("multiply_add_bound", *proof) == 0
                if box == BIG:
                    for j in (*range(5), *range(7, 15)):
                        forged = proof[:]
                        forged[j] = MAX if j else 16
                        assert evaluate("multiply_add_bound", *forged) in (-1, -2)
                # Exercise exact ceiling and remainder arithmetic right up to u64::MAX.
                upper = (n * MAX + d - 1) // d
                src.write_text(program(fmt, rounds, box, (upper, MAX)))
                issue()
                src.write_text(program(fmt, rounds, box, (upper - 1, MAX)))
                fail = issue(status=1)
                assert fail["certificate"] in ("refuted", "unknown")


def endpoints():
    # Both fields end on an exact join. The smaller half-gap is only
    # available on the closed side. Even a consistent set of proposed
    # exponents and a looser rational cannot manufacture another join.
    for fmt in FORMATS:
        p = fmt.f + 1
        for rounds in (1, 2):
            n = 1 if rounds == 1 else 3
            e = p if rounds == 1 else p + 1
            args = [fmt.width, rounds, 1, 1, 1, n, 1 << e, 1, 2, 0, 1, p+1, p, n, e]
            assert evaluate("multiply_add_bound", *args) == 1
            for i in (11, 12):
                forged = args[:]
                forged[i] += 1
                assert evaluate("multiply_add_bound", *forged) == -2
            # S=3 lies beyond the join, even though it has the same
            # exponent as 2. Likewise P=3 cannot use the field below 2.
            for box, row in [((1, 1, 2), (1, 3, 0, 1)), ((1, 3, 1), (3, 4, 1, 2))]:
                gap = p - row[2]
                forged = [fmt.width, rounds, *box, 1, 1, *row, gap+1, gap, n, gap+rounds-1]
                assert evaluate("multiply_add_bound", *forged) == -2
            # Preserve the original v1 evidence if the coarser bound
            # already meets the source contract.
            old = (n, 1 << (e-1))
            src.write_text(program(fmt, rounds, (1, 1, 1), old))
            issue()
            tag = b"fma" if rounds == 1 else b"mad"
            assert cert.read_bytes().splitlines()[-1].split() == [
                tag, *[str(v).encode() for v in (p, p-1, n, e-1)]]
            old_rows = cert.read_bytes().splitlines(keepends=True)[-3:]
            src.write_text(program(fmt, rounds, (1, 1, 1), (n, 1 << e)))
            result = issue("--strict")
            assert Q(result["errorEnclosure"]) == Q(n, 1 << e)
            tight = cert.read_bytes().splitlines(keepends=True)
            cert.write_bytes(b"".join(tight[:-3] + old_rows))
            assert replay(1)["checked"] == []


def tamper():
    fmt = FORMATS[-1]
    ratio = (1, 1000000)
    for rounds in (1, 2):
        original = program(fmt, rounds, BIG, ratio)
        src.write_text(original)
        result = issue("--proof-cache", cache)
        assert not result["cacheHit"]
        assert issue("--proof-cache", cache)["cacheHit"]
        evidence = cert.read_bytes()
        assert sum(line.startswith((b"mad ", b"fma ")) for line in evidence.splitlines()) == 3
        for old, new in [(b"strict-ieee-v1", b"strict-ieee-v2"), (b"abs(z)<=1000", b"abs(z)<=999"),
                         (b"real(z)", b"real(y)"), (b"finite(z)", b"finite(x)"),
                         (b"return ", b"return negate "), (b"f64 result", b"f32 result"),
                         (b"rational(1,", b"rational(2,"), (b"grid", b"fake")]:
            assert old in evidence
            cert.write_bytes(evidence.replace(old, new, 1))
            assert replay(1)["checked"] == []
        lines = evidence.splitlines(keepends=True)
        for i in range(-3, 0):
            for j in range(1, 5):
                row = lines[i].split()
                row[j] = b"4294967295"
                forged = lines.copy()
                forged[i] = b" ".join(row) + b"\n"
                cert.write_bytes(b"".join(forged))
                assert replay(1)["checked"] == []
        for forged in (evidence + b"\x00", evidence[:-1], b"".join(lines[:-1])):
            cert.write_bytes(forged)
            assert replay(1)["certificate"] == "rejected"
        cert.write_bytes(evidence)
        exact_pin = pin(rounds, 64, *BIG, *ratio)
        for wrong in [pin(3 - rounds, 64, *BIG, *ratio), pin(rounds, 32, *BIG, *ratio),
                      pin(rounds, 64, 999, 1000, 1000, *ratio), pin(rounds, 64, *BIG, 2, 2000000),
                      "op@ieee-product-v1=64:1:1000000"]:
            request("check", src, "--require-cert", wrong, cert, status=1)
        for bad in ("64:1:1", "64:0:1:1:1:1", "64:1001:1:1:1:1",
                    "64:1:1:1:1:0", "64:1:01:1:1:1", f"64:1:1:1:{MAX+1}:1"):
            run("check", src, "--require-cert", pin(rounds, bad), cert, status=2)
        src.write_text(original + "// no semantic change\n")
        request("check", src, "--require-cert", exact_pin, cert)
        assert issue("--proof-cache", cache)["cacheHit"]
        for changed in (program(fmt, 3 - rounds, BIG, ratio),
                        program(fmt, rounds, (998, 999, 1000), ratio),
                        program(fmt, rounds, BIG, (1, 999999))):
            src.write_text(changed)
            assert replay(1)["certificate"] == "rejected"
        src.write_text(program(fmt, rounds, (997, 996, 995), ratio))
        assert not issue("--proof-cache", cache)["cacheHit"]
        src.write_text(original)
        issue("--proof-cache", cache)
        matched = [slot for slot in cache.iterdir() if slot.read_bytes().endswith(b"".join(lines[-3:]))]
        assert matched
        for slot in matched:
            slot.write_bytes(slot.read_bytes().replace(b"34 34", b"33 34"))
        assert not issue("--proof-cache", cache)["cacheHit"]
        assert cert.read_bytes() == evidence


def tie_domain():
    """Optional count of two-tie candidates across all admitted boxes.

    For given A,B, the product candidate is fixed. Partition C by
    the first power of two in the last sum binade. Over such a group
    a candidate passes the addend limit above one integer threshold.
    The count concerns this construction, not tightness of other boxes.
    """
    for t, expected_count in ((24, 998889037), (53, 1000000000)):
        count = 0
        for a in range(1,1001):
            left = t//2 + 1 - a.bit_length()
            for b in range(1,1001):
                product = a*b
                p = t+1-(product-1).bit_length()
                right = p-left
                lower = ((a << left)-1)*((b << right)-1)-1
                if lower < (1 << t):
                    continue
                first = 1
                while first <= 1000:
                    top = (product+first-1).bit_length()-1
                    last = min(1000,(2 << top)-product)
                    # In units of the product half-gap the lower word
                    # must be even on both grids. For the second tie
                    # we need C >= 2^top - lower/2^p + 2^(top-t).
                    jump = 1 << (top+p-t)
                    if lower % (4*jump) == 0:
                        required = ((1 << (top+p))-lower+jump+(1 << p)-1) >> p
                        count += max(0,last-max(first,required)+1)
                    first = last+1
        assert count == expected_count, (t,count)
        print(f"precision {t}: {count} of 1000000000 boxes admit this two-tie construction")


def failures():
    prior = b"protected"
    cert.write_bytes(prior)
    for fmt in FORMATS:
        for rounds in (1, 2):
            for box in (BIG, (2, 3, 4)):
                error, _ = expected(fmt, rounds, box)
                den = error.denominator + 1 if box == BIG else 1
                n = 1 if box == BIG else 0
                src.write_text(program(fmt, rounds, box, (n, den)))
                failure = issue(status=1)
                assert failure["certificate"] == "refuted" and failure["diagnostics"][0]["code"] == "E0701"
                witness = failure["witness"]
                args = [int(arg) for arg in witness["args"]]
                assert args[:7] == [fmt.width, rounds, *box, n, den]
                assert witness["function"] == "replay_multiply_add"
                assert evaluate(witness["function"], *args) == 1
                x, y, z, mid, out = args[7:]
                assert (mid, out) == ((0, fmt.fma(x, y, z)) if rounds == 1 else
                                      (fmt.mul(x, y), fmt.add(fmt.mul(x, y), z)))
                actual = abs(fmt.real(out) - (fmt.real(x) * fmt.real(y) + fmt.real(z)))
                assert actual > Q(n, den)
                if box == BIG:
                    assert actual == error
                for j, changed in [(7, fmt.inf), (8, fmt.nan), (9, fmt.decimal("1001")),
                                   (10, mid ^ 1), (11, out ^ 1)]:
                    forged = args[:]
                    forged[j] = changed
                    assert evaluate(witness["function"], *forged) < 0
                assert cert.read_bytes() == prior
                timeout = request("prove", src, "--timeout", "0", status=1)
                assert timeout["timeout"] and "witness" not in timeout
            # Exercise both sides of an exact join, the largest
            # alignment and binary32 fallback cases. Replay both
            # the strict violation and the same trace at equality.
            for box in ((1, 1, 1), (1, 1, 1000), (8, 7, 7), (8, 7, 8),
                        (8, 7, 9), (512, 512, 1), (765, 685, 263),
                        (769, 768, 1), (3, 683, 1), (4, 775, 997)):
                error, _ = expected(fmt, rounds, box)
                fallback = rounds == 2 and fmt.width == 32 and box in (
                    (512, 512, 1), (3, 683, 1), (4, 775, 997))
                attained = expected(fmt, 1, box)[0] if fallback else error
                n = (attained * MAX) // 1
                src.write_text(program(fmt, rounds, box, (n, MAX)))
                failure = issue(status=1)
                assert failure["certificate"] == "refuted" and cert.read_bytes() == prior
                args = list(map(int, failure["witness"]["args"]))
                assert args[:7] == [fmt.width, rounds, *box, n, MAX]
                x, y, z, mid, out = args[7:]
                a, b, c = map(fmt.real, (x, y, z))
                assert all(abs(v) <= cap for v, cap in zip((a, b, c), box))
                assert (mid, out) == ((0, fmt.fma(x, y, z)) if rounds == 1 else
                                      (fmt.mul(x, y), fmt.add(fmt.mul(x, y), z)))
                assert abs(a*b+c-fmt.real(out)) == attained > Q(n, MAX)
                assert evaluate("replay_multiply_add", *args) == 1
                args[5:7] = [attained.numerator, attained.denominator]
                assert evaluate("replay_multiply_add", *args) == 0
                for field in (10, 11):
                    forged = args[:]
                    forged[field] ^= 1
                    assert evaluate("replay_multiply_add", *forged) == -2
                if fallback:
                    src.write_text(program(fmt, rounds, box, tuple(args[5:7])))
                    unknown = issue(status=1)
                    assert unknown["certificate"] == "unknown" and "witness" not in unknown
                    assert cert.read_bytes() == prior

    source = program(FORMATS[-1], 1)
    for old, new in [
        ("finite(z)", "true"), ("finite(z)", "finite(y)"), ("abs(z)", "abs(x)"),
        ("1000.0", "1000.5"), ("1000.0", "999.75"), ("1000.0", "0.0"),
        ("1000.0", "1001.0"), ("1000.0", "1.0/0.0"), ("1000.0", "-1.0"),
        ("real(z)", "real(x)"), ("finite(result)", "true"), ("real(y)", "real(1.0/0.0)"),
        ("*real(y) +", "*real(y) -"), ("fma(x,y,z)", "fma(x,z,y)"),
        ("fma(x,y,z)", "x*(y+z)"), ("fma(x,y,z)", "x*y+z"),
        ("return fma", "z = 0.0; return fma"),
        ("pub #pure", "f64 fma(f64 a,f64 b,f64 c){return a;} pub #pure"),
    ]:
        assert old in source
        src.write_text(source.replace(old, new, 1))
        issue(status=1)
        run("build", src, "--shared", "-o", cert, status=1)
        assert cert.read_bytes() == prior


def altered_kernel():
    package = work / "partial"
    driver = package / "build/c100"
    driver.parent.mkdir(parents=True)
    shutil.copy2(CC, driver)
    for name in ("tools/rounding.c100", "tools/ieee.c100", "std/proof.c100"):
        target = package / name
        target.parent.mkdir(exist_ok=True)
        shutil.copy2(CC.parent.parent / name, target)
    src.write_text(program(FORMATS[1], 1))
    issue("--proof-cache", cache, cc=driver)
    prior = cert.read_bytes()
    evaluator = package / "tools/ieee.c100"
    old = evaluator.read_text()
    evaluator.write_text(old.replace("return fused(double_width(), a, b, c);", "return 0;"))
    failure = issue("--proof-cache", cache, cc=driver, status=2)
    assert failure["certificate"] == "unknown" and "witness" not in failure
    assert cert.read_bytes() == prior
    evaluator.write_text(old)
    # A product witness cannot be repurposed as a multiply-add witness
    # when the installed trace routine is absent.
    kernel = package / "tools/rounding.c100"
    kernel.write_text(kernel.read_text().replace("i32 replay_multiply_add(", "i32 missing("))
    src.write_text(program(FORMATS[1], 2, BIG, (1, 1 << 34)))
    failure = issue(status=2, cc=driver)
    assert failure["certificate"] == "unknown" and "witness" not in failure
    assert cert.read_bytes() == prior


def live():
    fmt = FORMATS[1]
    ratio = (1, 1000000)
    original = program(fmt, 1, BIG, ratio) + "i32 answer(){return 7;}"
    edited = program(fmt, 2, BIG, ratio) + "i32 answer(){return 9;}"
    bound = pin(1, 64, *BIG, *ratio)
    for flags in (["--require-cert", bound, cert], ["--derive-cert", bound]):
        src.write_text(original)
        issue()
        with start("live", src, *flags) as (proc, read):
            assert read()["revision"] == 1
            src.write_text(edited)
            assert read("prepare 1")["proofJob"]["ticket"] == 1
            wait(read, 1, "rejected")
            result = read("commit 1")
            assert result.get("error") == "certificate rejected" and result["revision"] == 1, result
            assert read("call answer")["value"] == 7
            src.write_text(original.replace("7;", "8;"))
            assert read("prepare 1")["proofJob"]["ticket"] == 2
            wait(read, 2)
            src.write_text(edited)
            assert read("commit 2")["error"] == "stale inputs"
            assert read("call answer")["value"] == 7
            src.write_text(original.replace("7;", "9;"))
            assert read("reload 1")["revision"] == 2
            assert read("call answer")["value"] == 9
            quit_session(proc)


def execution():
    for fmt in FORMATS:
        code = program(fmt, 1).replace(" op(", " fused(")
        code += program(fmt, 2).replace("module calc;", "").replace(" op(", " separate(")
        w, one, sign = fmt.width, fmt.one, fmt.sign
        high = fmt.decimal("1000")
        x = fmt.decimal("768")
        z = fmt.rounded(Q(1, 1 << (fmt.f - 18)))
        vectors = [(one+1, one-2, sign | one), (x, x+2, z | sign), (x, x+2, 0),
                   (0, sign, sign), (1, one, 1), (high, high, high), (high | sign, high, high | sign)]
        checks = []
        for a, b, c in vectors:
            fused, separate = fmt.fma(a, b, c), fmt.add(fmt.mul(a, b), c)
            if a == one + 1:
                assert fused != separate
            args = ",".join(f"f{w}_from_bits({v})" for v in (a, b, c))
            checks += [f"#check(f{w}_bits(fused({args}))=={fused});",
                       f"#check(f{w}_bits(separate({args}))=={separate});"]
        for body, status in [("".join(checks), 0), ("auto t=fused(0.0,0.0,1001.0);", 101),
                             ("auto t=separate(0.0,0.0,0.0/0.0);", 101)]:
            src.write_text(code + "i32 main(){" + body + "return 0;}")
            vm = run("run", src, status=status)
            if status:
                assert vm.stderr.startswith("T0004"), vm
            for opt in ("0", "2"):
                run("build", src, "--opt", opt, "-o", exe)
                native = subprocess.run([exe], capture_output=True, text=True, timeout=15)
                assert native.returncode == status and native.stderr == vm.stderr


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="verified multiply add ") as tmp:
        work = Path(tmp)
        src, cert = work / "calc.c100", work / "certificate"
        cache, exe = work / "proof cache", work / "program"
        positive()
        endpoints()
        tamper()
        failures()
        altered_kernel()
        live()
        execution()
    print("Exact fused and separate enclosures, replay, pins, counterexamples and execution passed")
