"""Check replay before interpretation, native compilation and cache restore."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
LIB = """module sample;
#pure u32 midpoint(u32 a,u32 b)
    #requires(a <= b)
    #ensures(a <= result && result <= b) {
    return a + (b - a) / 2;
}
"""
BASE = LIB + "i32 main(){return cast<i32>(midpoint(40,46));}\n"
UPDATE = BASE.replace("/ 2", "/ 3")


def run(*args, status=0, env=None):
    p = subprocess.run(args, input=b"", env=env, capture_output=True, timeout=30)
    assert p.returncode == status, (args, p.returncode, p.stdout[:500], p.stderr[:500])
    return p.stdout


def issue():
    data = json.loads(run(CC, "prove", src, "--certify", "midpoint", "-o", proof, "--json"))
    assert data["certificate"] == "checked"
    return proof.read_bytes()


def check(*extra, status=0, name="midpoint"):
    result = json.loads(run(CC, "check", src, "--json", "--require-cert", name, proof,
                            *extra, status=status, env=dict(os.environ, PATH="")))
    assert result["ok"] == (status == 0) and result["function"] == name, result
    assert result["scope"] == "typed-ast" and not result["whole_program"] and not result["native_code"]
    assert result["certificate"] == ("checked", "rejected", "tool failure")[status]
    assert [d["code"] for d in result["diagnostics"]] == (["E0700"] if status else [])
    return result["revision"]


def build(*args, dest=None, status=0, require=True):
    run(CC, "build", src, "-o", dest or out, *(flags if require else ()), *args,
        status=status, env=env)


def calls():
    return log.read_bytes().count(b"compiled") if log.exists() else 0


def gating():
    src.write_text(BASE)
    assert "certificate" not in json.loads(run(CC, "check", src, "--json"))
    for data, status in ((None, 2), (b"broken evidence", 1)):
        if data:
            proof.write_bytes(data)
        check(status=status)
        run(CC, "run", src, *flags, status=status)
        build(*cached, status=status)
        assert not cache.exists() and not calls() and not out.exists()
    original = issue()
    revision = check()
    check(name="main", status=1)
    check(name="absent", status=1)
    run(CC, "run", src, *flags, status=43, env=dict(os.environ, PATH=""))
    src.write_text("// moved\n" + BASE)
    assert check() != revision
    src.write_text(LIB)
    check()
    run(CC, "run", src, *flags, status=1)  # main is still mandatory
    src.write_text(BASE)
    lock = tmp / "project.lock"
    run(CC, "lock", src, "-o", lock)
    check("--locked", lock)
    lock.write_bytes(lock.read_bytes()[:-1])
    for text, error in ((BASE + "i32 bad(){#prove(false);return 1;}", "E0701"),
                        (BASE.replace("return cast", "return unknown + cast"), "E0301"),
                        ("// changed\n" + BASE, "E0304")):
        src.write_text(text)
        extra = ["--locked", lock] if error == "E0304" else []
        # Normal errors win even when the evidence cannot be read.
        proof.unlink()
        data = json.loads(run(CC, "check", src, "--json", *flags, *extra, status=1))
        assert "certificate" not in data and data["diagnostics"][0]["code"] == error, data
        proof.write_bytes(original)
        build(*extra, status=1)
    assert not calls() and not out.exists()
    src.write_text(BASE)
    for bad in (["--require-cert"], ["--require-cert", "midpoint"], [*flags, *flags],
                ["--require-cert", "bad.name", proof], ["--require-cert", 'bad"', proof],
                ["--require-cert", "midpoint", ""], [*flags, "--proof-cache", cache]):
        run(CC, "check", src, *bad, status=2)
    for tail in (["--host", src], ["--freestanding", "--target", "aarch64-linux-gnu"]):
        build(*tail, status=2)
    run(CC, "check", src, *flags, "--freestanding", "--target", "aarch64-linux-gnu", status=2)
    assert not calls() and not out.exists()


def native_cache():
    # An ungated executable can be reused only after fresh successful replay.
    build(*cached, require=False)
    assert calls() == 1
    first = out.read_bytes()
    record, = cache.glob("*/*.bin")
    previous = record.read_bytes()
    out.write_bytes(b"keep")
    original = proof.read_bytes()
    for data, status in ((original[:-1], 1), (None, 2), (original + b"\x00", 1)):
        if data is None:
            proof.unlink()
        else:
            proof.write_bytes(data)
        build(*cached, status=status)
        assert out.read_bytes() == b"keep" and record.read_bytes() == previous and calls() == 1
    proof.write_bytes(original)
    build(*cached)
    assert out.read_bytes() == first and calls() == 1
    run(out, status=43)
    src.write_text(UPDATE)
    check(status=1)
    run(CC, "run", src, *flags, status=1)
    build(status=1)
    build(*cached, status=1)
    assert out.read_bytes() == first and calls() == 1
    assert issue() != original
    build(*cached)
    assert calls() == 2
    run(out, status=42)
    out.unlink()
    build(*cached)
    assert calls() == 2
    run(out, status=42)
    # A failed backend after successful replay must also leave the old files intact.
    old = out.read_bytes(), proof.read_bytes()
    run(CC, "build", src, *flags, "-o", out, "--opt", "2", *cached, status=2,
        env=dict(env, REAL_CLANG="/missing/clang"))
    assert old == (out.read_bytes(), proof.read_bytes())
    assert len(list(cache.glob("*/*.bin"))) == 2
    src.write_text(BASE)
    proof.write_bytes(original)
    # A valid artifact placed at the exact native cache key is still an input.
    record.write_bytes(original)
    before = calls()
    run(CC, "build", src, "--require-cert", "midpoint", record, *cached, "-o", out,
        env=env, status=2)
    assert calls() == before and record.read_bytes() == original and out.read_bytes() == old[0]


def outputs():
    before = calls()
    original = proof.read_bytes()
    sub = tmp / "sub"
    sub.mkdir()
    link = tmp / "link"
    link.symlink_to(proof)
    hard = tmp / "hard"
    os.link(proof, hard)
    for dest in (proof, link, hard, sub / ".." / proof.name):
        build(dest=dest, status=2)
        build(*cached, dest=dest, status=2)
        assert proof.read_bytes() == original and dest.samefile(proof) and calls() == before
    hard.unlink()
    build("--opt", "2")
    run(out, status=43)
    build("--shared")
    check("--freestanding", "--target", "x86_64-pc-linux-gnu")
    build("--freestanding")
    src.write_text(LIB + "async u32 answer(){await yield_now();return midpoint(40,46);}")
    run(CC, "run", src, *flags, "--async", "answer", status=43)
    build("--async", "answer")
    run(out, status=43)
    assert proof.read_bytes() == original
    assert not list(tmp.glob(".c100-*")) and not list(cache.glob("*/.pending-*"))


with tempfile.TemporaryDirectory(prefix="build certificate ") as directory:
    tmp = Path(directory)
    src, proof, out = tmp / "input.c100", tmp / "active proof", tmp / "program"
    cache, log, wrapper = tmp / "cache", tmp / "log", tmp / "backend"
    wrapper.write_text('#!/bin/sh\necho compiled >> "$LOG"\nexec "$REAL_CLANG" "$@"\n')
    wrapper.chmod(0o700)
    env = dict(os.environ, LOG=str(log), C100_CLANG=str(wrapper),
               REAL_CLANG=os.environ.get("C100_CLANG", "clang"))
    flags = ["--require-cert", "midpoint", proof]
    cached = ["--cache", cache]
    gating()
    native_cache()
    outputs()

print("Required replay passed standalone checks, execution, cache hits, failure recovery and aliases")
