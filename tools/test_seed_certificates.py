"""Exercise the standalone P1 issuer and checker against C100-CERT 1."""
import argparse
import json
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
    assert not list(isolated.iterdir())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream", type=Path, required=True)
    parser.add_argument("--zero", type=Path, default=ROOT / "build/c100")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="proof interchange ") as tmp:
        exercise(Path(tmp), args.stream.resolve(strict=True), args.zero.resolve(strict=True))
    print("standalone ordered quotient certificates passed")


if __name__ == "__main__":
    main()
