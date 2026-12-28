"""Check replay against the elaborated goal, not the symbolic status."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv)>1 else ROOT / "build/c100").resolve()
SOURCE = (ROOT / "examples/midpoint.c100").read_text()


def run(*args, status=0, report=True):
    cmd = [CC, *args]
    if report:
        cmd.append("--json")
    p = subprocess.run(cmd, cwd=folder, env=dict(os.environ, PATH=""), capture_output=True, timeout=10)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:300], p.stderr[:300])
    if report:
        result = json.loads(p.stdout)
        assert result["ok"] == (status == 0)
        return result


with tempfile.TemporaryDirectory(prefix="replay evidence ") as tmp:
    folder = Path(tmp)
    src = folder / "input.c100"
    art = folder / "proof.txt"
    create = ["prove", src, "--certify", "midpoint", "-o", art]
    replay = ["replay-proof", src, "midpoint", art]
    src.write_text(SOURCE)
    baseline = run("prove", src, "--strict")
    issued = run(*create, "--strict")
    assert issued == run(*replay)
    assert issued["certificate"] == "checked" and issued["scope"] == "typed-ast"
    assert issued["checked"] == ["sub-safe", "divisor-nonzero", "add-safe", "range"]
    assert not issued["whole_program"] and not issued["native_code"] and issued["trusted"]
    assert run("prove", src, "--strict") == baseline
    evidence = art.read_bytes()
    src.write_text("// remap spans\n" + SOURCE)
    assert run(*replay)["start"] > issued["start"]
    run(*create)
    assert art.read_bytes() == evidence

    # Corrupt the profile, domain, proposition, external rules and inference edges.
    for old, new in [
        (b"CERT 1", b"CERT 2"), (b"unsigned-v1", b"unsigned-v2"), (b"u32", b"i32"),
        (b"x<=y", b"x>=y"), (b"y-x", b"x-y"), (b"result<=y", b"result<y"),
        (b"add-safe", b"add-fast"), (b"demo", b"other"), (b"midpoint", b"helper"),
        (b"natural-division-v1", b"assume"), (b"lin ", b"axiom "),
        (b"lin 4", b"lin 8"), (b"lin 4", b"lin 12"), (b"lin 4", b"lin 04"),
        (b"lin 4", b"lin 4294967300"), (b"lin 4", b"lin -1"),
        (b"lin 7 1 6 1", b"lin 7 1 6 2"), (b"lin 8 1 9 1", b"lin 8 1 9 0"),
    ]:
        assert old in evidence
        art.write_bytes(evidence.replace(old, new, 1))
        assert run(*replay, status=1)["certificate"] == "rejected"
    for data in (b"", evidence[:-1], evidence + b"\x00", evidence + b"lin 1 1 1 1\n",
                 b"a"*8193, evidence.replace(b"\n", b"\r\n")):
        art.write_bytes(data)
        assert not run(*replay, status=1)["checked"]
    art.write_bytes(evidence)
    for old, new in [
        ("a <= b", "a >= b"), ("a <= b", "a < b && b < a"),
        ("a <= result", "a < result"), ("result <= b", "result <= a"),
        ("a + (b - a)", "b + (b - a)"), ("b - a", "a - b"), ("/ 2", "/ 0"),
        ("return a", "#check(false);return a"), ("u32", "i32"),
    ]:
        src.write_text(SOURCE.replace(old,new))
        assert run(*replay,status=1)["certificate"] == "unsupported"
        run(*create,status=1)
        assert art.read_bytes() == evidence
    src.write_text(SOURCE.replace("/ 2","/ 3"))
    assert run(*replay,status=1)["certificate"] == "rejected"
    src.write_text(SOURCE)
    assert run("prove",src,"--certify","main","-o",art,status=1)["certificate"] == "unsupported"
    run("prove",src,"--certify","midpoint","-o",src,status=2)
    link = folder / "alias"
    os.link(src,link)
    run("prove",src,"--certify","midpoint","-o",link,status=2)
    assert src.read_text() == SOURCE
    link.unlink()
    # Exercise output alias protection in a private, disposable installation.
    installed = folder / "install"
    for sub in ("build","tools"):
        (installed / sub).mkdir(parents=True,exist_ok=True)
    driver = installed / "build/c100"
    kernel = installed / "tools/cert.c100"
    shutil.copy2(CC,driver)
    shutil.copy2(ROOT/"tools/cert.c100",kernel)
    maker = installed / "tools/derive.c100"
    shutil.copy2(ROOT/"tools/derive.c100",maker)
    previous,CC = CC,driver
    run(*create)
    for output in (kernel,driver,maker):
        original = output.read_bytes()
        run("prove",src,"--certify","midpoint","-o",output,status=2)
        assert output.read_bytes()==original
    CC = previous
    link.symlink_to(art)
    run("replay-proof",src,"midpoint",link,status=2)
    run("prove",src,"--certify","midpoint","-o",link,status=2)
    assert art.read_bytes() == evidence
    run(*create,"--timeout","0",status=2,report=False)
    run(*create,"--exhaustive","midpoint",status=2,report=False)
    # Symbolic failure in an unrelated mandatory obligation prevents new
    # issuance. Independent replay remains scoped to the selected function.
    src.write_text(SOURCE + "\nvoid broken(){#prove(false);}")
    run(*create,status=1)
    run(*replay)
    for width in (8,16,32):
        for k in (1,2,3,min(2**width-1,2**31-1)):
            src.write_text(SOURCE.replace("u32",f"u{width}").replace("/ 2",f"/ {k}"))
            assert run(*create)["divisor"] == k
            assert run(*replay)["width"] == width
            if k == 1:
                art.write_bytes(art.read_bytes().replace(b"7 1 6 0",b"7 1 5 0"))
                run(*replay,status=1)
    assert not list(folder.glob("*.tmp.*"))
print("Typed midpoint replay, exact coefficients, binding, malformed evidence and atomic publication passed")
