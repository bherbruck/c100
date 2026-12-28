"""Exercise the standalone P1 issuer and checker against C100-CERT 1."""
import argparse
from itertools import product
import json
import operator
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "examples/midpoint.c100").read_bytes()


def run(folder, *cmd, data=b"", status=0):
    # The standalone commands run with no tools on PATH and no project files.
    p = subprocess.run(cmd, cwd=folder, input=data, capture_output=True,
                       timeout=20, env={"PATH": ""})
    assert p.returncode == status, (cmd, status, p.returncode, p.stdout[:300], p.stderr[:300])
    if status:
        assert not p.stdout, (cmd, p.stdout[:300])
        return p.stderr
    assert not p.stderr, p.stderr[:300]
    return p.stdout


OPS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
       "==": operator.eq, "!=": operator.ne}


def pair(rule, test, exits="xy", ty="i32", otherwise=False):
    selector = rule == "select"
    if selector:
        claim = "(c && result==x) || (!c && result==y)"
    else:
        op = "<=" if rule == "min" else ">="
        claim = f"result{op}x && result{op}y && (result==x || result==y)"
    suffix = f"return {exits[1]};"
    if otherwise:
        suffix = "else {" + suffix + "}"
    prefix = "bool c," if selector else ""
    return (f"module choose; {ty} f({prefix}{ty} x,{ty} y) #ensures({claim})"
            f"{{if({test}){{return {exits[0]};}} {suffix}}}").encode()


def clamp(first="x<a", second="x>b", exits="abx", ty="i32"):
    return (f"module choose; {ty} f({ty} x,{ty} a,{ty} b)"
            "#requires(a<=b)#ensures(a<=result && result<=b){"
            f"if({first}){{return {exits[0]};}} if({second}){{return {exits[1]};}}"
            f"return {exits[2]};}}").encode()


def check_orders(issue, replay, interchange):
    # Use the matrix sources with ordinary module names. Standard modules
    # can only claim their namespace under the installed project loader.
    scalars = (ROOT / "tests/replay/scalars.c100").read_bytes()
    interchange(scalars, "least")
    interchange(scalars, "greatest")
    for module, name in (("math", "clamp"), ("core", "select_u32")):
        source = (ROOT / f"std/{module}.c100").read_bytes().replace(b"module std.", b"module ")
        interchange(source, name)
    for ty in ("i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "isize"):
        interchange(pair("min", "((y) >= (x))", ty=ty, otherwise=True), "f")
        interchange(pair("max", "x<y", "yx", ty), "f")
        interchange(pair("select", "!(c)", "yx", ty, True), "f")
        interchange(clamp("b<=x", "a>=x", "bax", ty), "f")

    def check(program, valid):
        result = issue(program, "f", int(not valid))
        if valid:
            assert json.loads(replay(program, result, "f"))["ok"]
        else:
            assert result.startswith(b"E0700"), (program, result)
        return int(valid)

    # Compare independently with concrete inputs, including ties, signed
    # extremes, swapped binders and duplicate reads of the same operand.
    domain = (-2**31, -3, 0, 2**31-1)
    pairs = list(product("xy", repeat=2))
    accepted = 0
    for rule, operation in (("min", min), ("max", max)):
        for op, (l, r), exits in product(OPS, pairs, pairs):
            valid = True
            for x, y in product(domain, repeat=2):
                values = dict(x=x, y=y)
                selected = exits[0] if OPS[op](values[l], values[r]) else exits[1]
                if values[selected] != operation(x, y):
                    valid = False
                    break
            accepted += check(pair(rule, l+op+r, exits), valid)
    assert accepted == 16
    for negated, exits in product((False, True), pairs):
        valid = all(exits[int(c == negated)] == ("x" if c else "y") for c in (False, True))
        accepted += check(pair("select", "!c" if negated else "c", exits), valid)
    assert accepted == 18
    for first, second in (("x<a", "x>b"), ("b<x", "a>=x"), ("x==a", "b!=x"), ("x<x", "a==b")):
        for exits in product("xab", repeat=3):
            valid = True
            for x, a, b in product(domain, repeat=3):
                if a > b:
                    continue
                v = dict(x=x, a=a, b=b)
                chosen = exits[2]
                for i, predicate in enumerate((first, second)):
                    if OPS[predicate[1:-1]](v[predicate[0]], v[predicate[-1]]):
                        chosen = exits[i]
                        break
                if not a <= v[chosen] <= b:
                    valid = False
                    break
            check(clamp(first, second, exits), valid)

    for program, tag, count in ((clamp(), b"ord ", 8), (pair("min", "x<y"), b"ext ", 3),
                                (pair("max", "x>y"), b"ext ", 3), (pair("select", "c"), b"sel ", 2)):
        good = interchange(program, "f")
        rows = [line for line in good.splitlines(True) if line.startswith(tag)]
        assert len(rows) == count

        def reject(proof, src=program):
            assert proof != good or src != program
            assert replay(src, proof, "f", 1).startswith(b"E0700")

        for row in rows:
            reject(good.replace(row, b""))
            for field in range(1, 5):
                words = row.split()
                words[field] = b"0" if words[field] != b"0" else b"1"
                reject(good.replace(row, b" ".join(words) + b"\n"))
        reject(good.replace(rows[0]+rows[1], rows[1]+rows[0]))
        reject(good.replace(rows[0], rows[1]))
        reject(good+rows[-1])
        reject(good.replace(tag, b"lin ", 1))
        reject(good.replace(b"i32", b"u32"))
        for old, new in ((b"i32", b"usize"), (b"return x;", b"return (x+0);"),
                         (b"return x;", b"#check(true);return x;"),
                         (b"#ensures", b"#requires(true)#ensures"),
                         (b"if(", b"x=x;if(")):
            changed = program.replace(old, new)
            assert issue(changed, "f", 1).startswith(b"E0700")
            reject(good, changed)
        # A different exit with all corresponding rows updated is a
        # consistent trace of an invalid claim. The checker must reject it.
        changed = program.replace(b"return x;", b"return y;")
        forged = good.replace(b"return x", b"return y")
        if tag == b"ord ":
            changed = program.replace(b"return a;", b"return x;")
            forged = good.replace(b"return a", b"return x")
        else:
            for row in rows:
                if row.endswith(b" 0 0\n"):
                    forged = forged.replace(row, row[:-2]+b"1\n")
            reject(good, program.replace(b"return y;", b"else {return y;}"))
        reject(forged, changed)

    for changed in (pair("min", "x<y").replace(b"result==y", b"result==x"),
                    pair("max", "x>y").replace(b" && (result==x || result==y)", b""),
                    pair("select", "c==true"), pair("select", "c").replace(b"!c &&", b"c &&"),
                    pair("min", "x<y && x==x"), clamp().replace(b"a<=b", b"a<b"),
                    clamp().replace(b"result<=b", b"result<=a")):
        assert issue(changed, "f", 1).startswith(b"E0700")


def exercise(folder, stream, zero):
    isolated = folder / "empty"
    isolated.mkdir()
    src = folder / "input.c100"
    proof = folder / "proof.cert"

    def issue(data, name="midpoint", status=0):
        return run(isolated, stream, "--certify", name, data=data, status=status)

    def replay(data, evidence, name="midpoint", status=0):
        return run(isolated, stream, "--replay-proof", name, data=data+b"\0"+evidence, status=status)

    def interchange(data, name="midpoint"):
        # Each issuer must produce the other's accepted artifact. The
        # interpreter and the standalone implementation differ in trust.
        src.write_bytes(data)
        run(folder, zero, "prove", src, "--certify", name, "-o", proof, "--json")
        reference = proof.read_bytes()
        checked = json.loads(replay(data, reference, name))
        candidate = issue(data, name)
        assert candidate == reference
        proof.write_bytes(candidate)
        baseline = json.loads(run(folder, zero, "replay-proof", src, name, proof, "--json"))
        assert "C100 stream checker" in checked.pop("trusted")
        assert "C100 checker and interpreter" in baseline.pop("trusted")
        assert checked == baseline, (checked, baseline)
        assert checked["checked"]
        if name == "midpoint":
            assert checked["checked"] == ["sub-safe", "divisor-nonzero", "add-safe", "range"]
        assert not checked["whole_program"] and not checked["native_code"]
        return candidate

    good = interchange(SOURCE)
    remapped = b"// moved\n" + SOURCE.replace(b"u32 a", b"u32 low").replace(b"(a ", b"(low ").replace(
        b"return a ", b"return low ").replace(b"- a)", b"- low)")
    assert interchange(remapped) == good
    template = (b"module local . /* join */ math; pub #pure u32 span(u32 lo,u32 hi) "
                b"#requires(lo<=hi) #ensures(lo<=result && result<=hi) "
                b"{return (lo+((hi-lo)/2));}")
    for width in (8, 16, 32):
        for divisor in (1, 2, 3, min(2**width - 1, 2147483647)):
            source = template.replace(b"u32", f"u{width}".encode()).replace(b"/2", f"/{divisor}".encode())
            certificate = interchange(source, "span")
            if divisor == 1:
                # The fixed reference is required even when multiplied by zero.
                forged = certificate.replace(b"lin 7 1 6 0", b"lin 7 1 5 0")
                assert replay(source, forged, "span", 1).startswith(b"E0700")
    name_span = b"E0700 at [24,32)\n"
    # All header bytes, including line endings, are binding. Parsing
    # accepts exactly five rows with four canonical i32 fields each.
    for i in range(len(good)):
        forged = good[:i]+bytes([good[i] ^ 1])+good[i+1:]
        assert replay(SOURCE, forged, status=1) == name_span, (i, forged)
    for bad in (b"", b"\0"+good, good+b"\0", good[:-1], good+b"lin 4 1 9 1\n",
                good.replace(b"\n", b"\r\n"), b"a"*8193, good.replace(b"lin 4", b"lin 12"),
                good.replace(b"lin 4", b"lin 04"), good.replace(b"lin 4", b"lin -1"),
                good.replace(b"lin 4", b"lin 2147483648"), good.replace(b"lin 4", b"lin 4294967300"),
                good.replace(b"lin 4", b"lin 4 "), good.replace(b"lin 7 1 6 1", b"lin 6 1 7 1")):
        assert replay(SOURCE, bad, status=1) == name_span
    assert run(isolated, stream, "--replay-proof", "midpoint", data=SOURCE, status=1) == name_span
    assert issue(SOURCE+b"\0"+good, status=1).startswith(b"E0001")
    for old, new in ((b"demo", b"test"), (b"/ 2", b"/ 3"), (b"u32", b"u16")):
        assert replay(SOURCE.replace(old, new), good, status=1) == name_span
    for old, new in (
        (b"a <= b", b"a < b"), (b"a <= b", b"b <= a"), (b"a <= b", b"a <= a"),
        (b"#ensures", b"#requires(a <= b) #ensures"),
        (b"#ensures", b"#ensures(result == result) #ensures"),
        (b"a <= result", b"b <= result"), (b"result <= b", b"result <= a"),
        (b"result <= b", b"result < b"), (b"&&", b"||"),
        (b"return a", b"return b"), (b"b - a", b"a - b"),
        (b"return a", b"#check(true); return a"), (b"/ 2", b"/ 0"),
        (b"/ 2", b"/ 2147483648"), (b"/ 2", b"/ (1 + 1)"),
        (b"u32", b"i32"), (b"u32", b"u64"),
    ):
        changed = SOURCE.replace(old, new)
        expected = issue(changed, status=1)
        assert expected.startswith(b"E0700 at [14,"), (old, new, expected)
        assert replay(changed, good, status=1) == expected
    # Matching a name in a monomorphized body cannot select a generic
    # declaration. This instance has the exact supported shape and types.
    generic = SOURCE.replace(b"u32", b"T").replace(b"midpoint(T", b"midpoint<T>(T")
    generic = generic.replace(b"midpoint(40", b"midpoint::<u32>(40")
    assert issue(generic, status=1) == replay(generic, good, status=1) == b"E0700 at [0,0)\n"
    # Force the issuer past the artifact size cap, after a partial header.
    huge = b"x"*8192
    assert issue(SOURCE.replace(b"midpoint", huge), huge, 1).startswith(b"E0700")
    for mode in ("--certify", "--replay-proof"):
        run(isolated, stream, mode, data=SOURCE, status=2)
        run(isolated, stream, mode, "midpoint", "extra", data=SOURCE, status=2)
    for data, name in ((SOURCE, "missing"), (SOURCE, "main"),
                       (b"module m; async u32 f(u32 n){return n;}", "f"),
                       (b"module m; T f<T>(T x){return x;} i32 main(){return f::<i32>(0);}", "f")):
        expected = issue(data, name, 1)
        assert expected.startswith(b"E0700"), expected
        assert replay(data, good, name, 1) == expected
    # A rejected candidate must not publish a certificate even if the
    # selected declaration is valid and every supplied byte is correct.
    for suffix in (b"i32 later(){return true;}", b"void later(){#prove(false);}"):
        bad = SOURCE+suffix
        expected = run(isolated, stream, "--check", data=bad, status=1)
        assert issue(bad, status=1) == replay(bad, good, status=1) == expected
    assert issue(SOURCE) == good
    assert run(isolated, stream, "--eval", "midpoint", "40", "44", data=SOURCE) == b"42\n"
    check_orders(issue, replay, interchange)
    assert not list(isolated.iterdir())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream", type=Path, required=True)
    parser.add_argument("--zero", type=Path, default=ROOT / "build/c100")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="proof interchange ") as tmp:
        exercise(Path(tmp), args.stream.resolve(strict=True), args.zero.resolve(strict=True))
    print("standalone quotient, clamp, extrema and Boolean certificates passed")


if __name__ == "__main__":
    main()
