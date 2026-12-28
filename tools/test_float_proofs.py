"""Check typed IEEE bounds, witness replay and fail-closed publication."""
from fractions import Fraction
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from test_numerical_profile import Binary

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
INSTALL = CC.parent.parent
PRODUCT = ROOT / "examples/numerical/accuracy.c100"
INCREMENT = ROOT / "examples/numerical/increment_delta.c100"
ORIGINAL = PRODUCT.read_text()
RULE = "ieee-product-v1"
PIN = "product@" + RULE + "=64:1:1000000000"
NORUN = dict(os.environ, PATH="", C100_CLANG="/no/compiler")


def run(*cmd, status=0, env=None):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, env=env, timeout=30)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:700], p.stderr[:500])
    return p


def request(*args, status=0, cc=CC):
    p = run(cc, *args, "--json", status=status, env=NORUN)
    data = json.loads(p.stdout)
    assert data["ok"] == (status == 0), data
    return data


def prove(src, cert, *args, name="product", **options):
    return request("prove", src, "--certify", name, "-o", cert, *args, **options)


def replay(src, cert, **options):
    return request("replay-proof", src, "product", cert, **options)


def issuance(tmp):
    data = request("prove", PRODUCT, "--strict")
    sites = {o["kind"]: o for o in data["obligations"]}
    for kind in ("ensures", "accuracy"):
        assert sites[kind]["status"] == "proved", sites
    assert sites["accuracy"]["mandatory"]
    coverage = request("prove", PRODUCT, "--certificate-coverage")
    assert coverage["functions"][0]["rule"] == RULE
    cert = tmp / "product.proof"
    result = prove(PRODUCT, cert, "--strict")
    assert result == replay(PRODUCT, cert)
    assert result["profile"] == "strict-ieee-v1" and result["rule"] == RULE
    assert result["width"] == 64 and result["halfGap"] == "1/17179869184"
    assert result["absoluteError"] == {"numerator": "1", "denominator": "1000000000"}
    assert "absolute-error" in result["checked"] and "finite-result" in result["checked"]
    assert not result["whole_program"] and not result["native_code"]
    request("check", PRODUCT, "--require-cert", PIN, cert)
    original = cert.read_bytes()
    for a, b in [(b"strict-ieee-v1", b"strict-ieee-v2"), (b"f64", b"f32"),
                 (b"finite(y)", b"finite(x)"), (b"1000&&", b"1001&&"),
                 (b"mul-rne", b"mul-rtz"), (b"1000000000", b"1000000001"),
                 (b"prd 1000", b"prd 999"), (b"1000000 19", b"1000000 18"),
                 (b"52 1023", b"53 1023"), (b"33 34", b"32 33")]:
        assert a in original
        cert.write_bytes(original.replace(a, b, 1))
        assert replay(PRODUCT, cert, status=1)["certificate"] == "rejected"
    for data in (original + b"\0", original[:-1], original[:-18], b""):
        cert.write_bytes(data)
        assert replay(PRODUCT, cert, status=1)["checked"] == []
    cert.write_bytes(original)
    cache = tmp / "lemmas"
    assert not prove(PRODUCT, cert, "--proof-cache", cache)["cacheHit"]
    assert prove(PRODUCT, cert, "--proof-cache", cache)["cacheHit"]
    slot, = list(cache.iterdir())
    slot.write_bytes(slot.read_bytes().replace(b"33 34", b"32 33"))
    assert not prove(PRODUCT, cert, "--proof-cache", cache)["cacheHit"]
    assert cert.read_bytes() == original
    changed = tmp / "changed.c100"
    changed.write_text(ORIGINAL.replace("1000000000", "999999999"))
    assert replay(changed, cert, status=1)["checked"] == []
    assert not prove(changed, cert, "--proof-cache", cache)["cacheHit"]
    request("check", changed, "--require-cert", "product@" + RULE, cert)
    request("check", changed, "--require-cert", PIN, cert, status=1)
    for invalid in ("64:01:1", "64:1:0", "16:1:2", "64:1:18446744073709551616"):
        run(CC, "check", changed, "--require-cert", "product@" + RULE + "=" + invalid,
            cert, status=2)
    for width, n, d in [(32, 1, 32), (64, 1, 1 << 34),
                         (64, (1 << 64) - 1, (1 << 64) - 1)]:
        changed.write_text(ORIGINAL.replace("f64", f"f{width}")
                           .replace("1, 1000000000", f"{n}, {d}"))
        assert prove(changed, cert)["width"] == width
        replay(changed, cert)


def replay_witness(data):
    assert data["certificate"] == "refuted" and data["diagnostics"][0]["code"] == "E0701"
    witness = data["witness"]
    args = [int(x) for x in witness["args"]]
    tool = INSTALL / witness["file"]
    assert tool == INSTALL / "tools/rounding.c100"
    assert witness["function"] in ("replay_increment", "replay_product")
    command = (CC, "eval", tool, witness["function"], "--root", INSTALL)
    assert run(*command, *map(str, args), env=NORUN).stdout == "1\n"
    fmt = Binary(args[0], 23 if args[0] == 32 else 52)
    x, second, result = args[-3:]
    if witness["function"] == "replay_product":
        assert fmt.mul(x, second) == result
        error = abs(fmt.real(x) * fmt.real(second) - fmt.real(result))
        assert error == Fraction(1, 32 if fmt.width == 32 else 1 << 34)
        assert error > Fraction(args[1], args[2])
    else:
        assert x == fmt.rounded(1 << (fmt.f + 1))
        assert fmt.add(x, fmt.one) == second
        assert fmt.add(second, x | fmt.sign) == result == 0
    for word in (result ^ 1, fmt.inf, fmt.nan):
        assert run(*command, *map(str, args[:-1]), str(word), env=NORUN).stdout != "1\n"


def failures(tmp):
    src, out = tmp / "bad.c100", tmp / "saved"
    out.write_bytes(b"previous")
    for width, denominator in [(32, 1000000000), (64, 17179869185)]:
        text = ORIGINAL.replace("f64", f"f{width}").replace("1000000000", str(denominator))
        src.write_text(text)
        replay_witness(prove(src, out, status=1))
        limit = request("prove", src, "--timeout", "0", status=1)
        assert limit["timeout"] and limit["certificate"] == "unknown" and "witness" not in limit
        run(CC, "build", src, "-o", out, status=1, env=NORUN)
        assert out.read_bytes() == b"previous"
        src.write_text(INCREMENT.read_text().replace("f64", f"f{width}"))
        replay_witness(prove(src, out, name="increment_delta", status=1))
        assert out.read_bytes() == b"previous"
    src.write_text(INCREMENT.read_text().replace("(x + 1.0) - x", "1.0"))
    report = prove(src, out, name="increment_delta", status=1)
    assert "witness" not in report
    # Dynamic guards cannot stand in for unsupported proof-only clauses.
    for old, new in [
        ("finite(x) && finite(y)", "true"), ("finite(x)", "finite(y)"),
        ("abs(x)", "abs(y)"), ("1000.0", "1001.0"), ("finite(result)", "true"),
        ("return x * y;", "return x + y;"), ("return x * y;", "x = x * y; return x;"),
        ("x * y;", "fma(x, y, 0.0);"), ("real(x)", "real(y)"),
        ("real(x)", "real(1.0 / 0.0)"), ("real(x)", "x"),
        ("1, 1000000000", "1, 0"), ("1, 1000000000", "1, 18446744073709551616"),
        ("1, 1000000000", "-1, 1"), ("pub #pure", "i32 real(i32 a){return a;} pub #pure"),
    ]:
        assert old in ORIGINAL
        src.write_text(ORIGINAL.replace(old, new, 1))
        data = request("check", src, status=1)
        assert "witness" not in data and data["diagnostics"]
        run(CC, "build", src, "-o", out, status=1, env=NORUN)
        assert out.read_bytes() == b"previous"
    # Imported functions go through the same mandatory check.
    src.write_text("module client; import accuracy; i32 main(){return 0;}")
    (tmp / "accuracy.c100").write_text(ORIGINAL.replace("1000000000", "17179869185"))
    replay_witness(request("check", src, status=1))


def missing(tmp):
    package = tmp / "partial"
    for folder in ("build", "tools", "std"):
        (package / folder).mkdir(parents=True)
    cc = package / "build/c100"
    shutil.copy2(CC, cc)
    out = tmp / "protected"
    out.write_bytes(b"prior evidence")

    def unavailable():
        for src, name in [(PRODUCT, "product"), (INCREMENT, "increment_delta")]:
            report = prove(src, out, cc=cc, name=name, status=2)
            assert report["certificate"] == "unknown" and "witness" not in report, report
            assert report["diagnostics"][0]["code"] == "E0700"
            assert out.read_bytes() == b"prior evidence"

    for file in ("tools/rounding.c100", "tools/ieee.c100", "std/proof.c100"):
        unavailable()
        shutil.copy2(INSTALL / file, package / file)
    prove(PRODUCT, tmp / "local.proof", cc=cc)
    # A checker that refuses the trace cannot grant a refutation.
    kernel = package / "tools/rounding.c100"
    kernel.write_text(kernel.read_text().replace("return 1;", "return 0;"))
    unavailable()


def execution(tmp):
    src, out = tmp / "invoke.c100", tmp / "native"
    for program, statement, expected in [
        (ORIGINAL, "#check(product(1.5,2.0)==3.0);", ""),
        (ORIGINAL, "auto z=product(1.0/0.0,0.0);", "T0004"),
        (ORIGINAL, "auto z=product(0.0/0.0,1.0);", "T0004"),
        (ORIGINAL, "auto z=product(1001.0,0.0);", "T0004"),
        (INCREMENT.read_text(), "auto z=increment_delta(9007199254740992.0);", "T0005"),
    ]:
        src.write_text(program + "i32 main(){" + statement + "return 0;}\n")
        status = 101 if expected else 0
        vm = run(CC, "run", src, status=status)
        assert vm.stderr.startswith(expected)
        for opt in ("0", "2"):
            run(CC, "build", src, "--opt", opt, "-o", out)
            assert run(out, status=status).stderr == vm.stderr


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=ROOT / "build", prefix="product proofs ") as folder:
        tmp = Path(folder)
        issuance(tmp)
        failures(tmp)
        missing(tmp)
        execution(tmp)
    print("IEEE product bounds, exact error pins, checked refutations, guards and rollback passed")
