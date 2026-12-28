"""Check frozen numerical proofs and publication in an isolated installation."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from test_live_certificate import CC, start
from test_proof_jobs import quit_session, wait

ROOT = Path(__file__).resolve().parents[1]
PRODUCT = (ROOT / "examples/numerical/accuracy.c100").read_text()
SOURCE = PRODUCT.replace("pub #pure", "#pure") + """
pub #pure i32 answer(){return cast<i32>(product(2.0,3.0));}
i32 main(){return answer()-6;}
"""
PIN = "product@ieee-product-v1=64:1:1000000000"
KERNEL = ("tools/rounding.c100", "tools/ieee.c100", "std/proof.c100")
TOOLS = (*KERNEL, "tools/cert.c100", "tools/derive.c100", "tools/lock.c100")


def run(*args, status=0, env=None):
    result = subprocess.run([cc, *args], text=True, capture_output=True, env=env, timeout=40)
    assert result.returncode == status, (args, result.returncode, result.stdout[:500], result.stderr[:500])
    return result


def install():
    cc.parent.mkdir(parents=True)
    shutil.copy2(CC, cc)
    for name in (*TOOLS, "build/runtime.o", "build/shared.o"):
        path = package / name
        path.parent.mkdir(exist_ok=True)
        shutil.copy2(CC.parent.parent / name, path)
    shutil.copytree(CC.parent.parent / "runtime", package / "runtime")
    src.write_text(SOURCE)
    run("prove", src, "--certify", "product", "-o", art)


def delayed(flags):
    src.write_text(SOURCE)
    with start("live", src, *flags, cc=cc) as (process, read):
        assert read()["revision"] == 1
        assert read("call answer")["value"] == 6
        src.write_text(SOURCE.replace("2.0,3.0", "4.0,3.0"))
        for i, name in enumerate(KERNEL, 1):
            file = package / name
            prior = file.read_bytes()
            st = file.stat()
            assert read("prepare 1")["proofJob"]["ticket"] == i
            # Same inode, size and timestamp. A worker has the old checked
            # IR even if this edit arrives before it processes its proof.
            file.write_bytes(b"!" + prior[1:])
            os.utime(file, ns=(st.st_atime_ns, st.st_mtime_ns))
            wait(read, i)
            result = read(f"commit {i}")
            assert result.get("error") == "stale inputs" and result["revision"] == 1, result
            assert result["activeCertificate"]["revision"] == 1
            assert read("call answer")["value"] == 6
            file.write_bytes(prior)
        # Byte identity is sufficient even after an atomic replacement.
        assert read("prepare 1")["proofJob"]["ticket"] == 4
        wait(read, 4)
        swap = package / "replacement"
        swap.write_bytes(prior)
        swap.replace(file)
        assert read("commit 4")["revision"] == 2
        assert read("call answer")["value"] == 12
        quit_session(process)
    src.write_text(SOURCE)


def watching():
    with start("watch", src, "--call", "answer", cc=cc) as (_, read):
        assert read()["revision"] == 1
        assert read()["value"] == 6
        for rev, name in enumerate(KERNEL, 1):
            file = package / name
            prior = file.read_bytes()
            file.write_bytes(b"!" + prior[1:])
            result = read()
            assert not result["ok"] and result["revision"] == rev, result
            file.write_bytes(prior)
            result = read()
            assert result["ok"] and result["revision"] == rev + 1, result
            assert read()["value"] == 6


def linking():
    wrapper = folder / "slow compiler"
    wrapper.write_text('#!/bin/sh\nset -eu\n"$REAL_CLANG" "$@"\nprintf "\\n" >> "$EDIT"\n')
    wrapper.chmod(0o700)
    dest = folder / "binary"
    cache = folder / "cache"
    dest.write_bytes(b"previous")
    api = folder / "api"
    for name in KERNEL:
        file = package / name
        prior = file.read_bytes()
        env = dict(os.environ, C100_CLANG=str(wrapper), EDIT=str(file),
                   REAL_CLANG=os.environ.get("C100_CLANG", "clang"))
        for out, flags in [(dest, ["--cache", cache, "--require-cert", PIN, art]),
                           (api, ["--c-api", "--export", "answer"])]:
            result = run("build", src, "-o", out, *flags, status=2, env=env)
            assert "stale" in result.stderr and file.read_bytes() == prior + b"\n", result
            assert dest.read_bytes() == b"previous" and not api.exists()
            assert not any(p.is_file() for p in cache.rglob("*"))
            file.write_bytes(prior)
    run("build", src, "-o", api, "--c-api", "--export", "answer")
    assert (api / "c100.h").is_file()
    run("build", src, "-o", dest, "--cache", cache)
    subprocess.run([dest], check=True, timeout=10)
    record, = cache.rglob("*.bin")
    # The installed path itself can be a symlink to an otherwise
    # replaceable mismatched cache record. No hard link count warns us.
    file = package / KERNEL[0]
    prior = file.read_bytes()
    record.write_bytes(prior)
    file.unlink()
    file.symlink_to(record)
    result = run("build", src, "-o", dest, "--cache", cache, status=2)
    assert "cannot open build cache" in result.stderr and record.read_bytes() == prior
    file.unlink()
    file.write_bytes(prior)
    run("lock", src, "-o", record)
    lock = record.read_bytes()
    result = run("build", src, "-o", dest, "--cache", cache, "--locked", record, status=2)
    assert "cannot open build cache" in result.stderr and record.read_bytes() == lock

    # An empty slot at lookup can acquire a protected alias during the link.
    wrapper.write_text('#!/bin/sh\nset -eu\n"$REAL_CLANG" "$@"\n'
                       'if [ -n "$SLOT" ]; then ln "$EDIT" "$SLOT"; fi\n')
    cache = folder / "late"
    env["SLOT"] = ""
    run("build", src, "-o", dest, "--cache", cache, env=env)
    record, = cache.rglob("*.bin")
    record.unlink()
    dest.write_bytes(b"previous")
    env["SLOT"] = str(record)
    result = run("build", src, "-o", dest, "--cache", cache, status=2, env=env)
    assert "failed to stage" in result.stderr and record.samefile(env["EDIT"])
    assert dest.read_bytes() == b"previous"
    record.unlink()


def protected():
    source = ROOT / "examples/midpoint.c100"
    alias = folder / "output"
    for name in TOOLS:
        path = package / name
        prior = path.read_bytes()
        for kind in ("direct", "link", "hard"):
            if kind == "link":
                alias.symlink_to(path)
            if kind == "hard":
                os.link(path, alias)
            out = path if kind == "direct" else alias
            for mod, fn in [(src, "product"), (source, "midpoint")]:
                run("prove", mod, "--certify", fn, "-o", out, status=2)
            run("build", source, "-o", out, "--cache", folder / "objects", status=2)
            run("lock", source, "-o", out, status=2)
            assert out.samefile(path) and prior == path.read_bytes()
            if out == alias:
                alias.unlink()
    lock = folder / "lock"
    run("lock", src, "-o", lock)
    os.link(lock, alias)
    run("build", src, "--locked", lock, "-o", alias, status=2)
    assert lock.samefile(alias)


def mismatched_kernel():
    # An installed checker with an unexpected dependency or a changed
    # scalar signature must fail before it can receive raw evaluator cells.
    file = package / KERNEL[0]
    prior = file.read_text()
    (package / "extra.c100").write_text("module extra;")
    for changed in (prior.replace("import tools.ieee;", "import tools.ieee;\nimport extra;"),
                    prior.replace("i32 product_bound(", "i32 extra_bound(") +
                    "\ni32 product_bound(i32[8] x){ return 1; }\n"):
        assert changed != prior
        file.write_text(changed)
        result = json.loads(run("check", src, "--json", status=2).stdout)
        assert result["certificate"] == "unknown" and not result["checked"], result
        file.write_text(prior)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="numerical snapshot ") as tmp:
        folder = Path(tmp)
        package = folder / "install"
        cc = package / "build/c100"
        src, art = folder / "input.c100", folder / "product.proof"
        install()
        delayed(["--require-cert", PIN, art])
        delayed(["--derive-cert", PIN])
        watching()
        linking()
        protected()
        mismatched_kernel()
    print("Numerical snapshots, stale commits, watch recovery and protected outputs passed")
