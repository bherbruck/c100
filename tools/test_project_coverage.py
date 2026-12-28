"""Compare staged project coverage to checked modules under an empty PATH."""
from collections import Counter
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve(strict=True)
FLAGS = ("--certificate-coverage", "--json")


def run(*args, status=0):
    p = subprocess.run([driver, *args], cwd=work, env=offline, capture_output=True, timeout=60)
    assert p.returncode == status, (args, p.returncode, p.stderr[:500], p.stdout[:250])
    return p


def incomplete(*args, status=2):
    p = run(*args, status=status)
    assert not p.stdout and p.stderr, (args, p.stdout[:250], p.stderr)
    return p.stderr


def report(*args, status=0):
    p = run(*args, status=status)
    data = json.loads(p.stdout)
    assert data["schema"] == 1 and data["scope"] == "project-source-functions"
    assert data["ok"] == (status == 0) and not data["whole_program"] and not data["native_code"]
    paths, counts = [], Counter()
    for item in data["modules"]:
        paths.append(item["path"])
        unit = item["coverage"]
        assert unit["scope"] == "root-source-functions"
        assert not unit["whole_program"] and not unit["native_code"]
        last = 0
        for row in unit["functions"]:
            counts[row["certificate"]] += 1
            assert row["start"] >= last and row["end"] > row["start"]
            last = row["end"]
            assert bool(row["checked"]) == row["ok"] == (row["certificate"] == "checked")
            assert not row["whole_program"] and not row["native_code"]
    assert paths and len(paths) == len(set(paths))
    assert data["summary"] == dict(modules=len(paths), total=sum(counts.values()),
                                   checked=counts["checked"], rejected=counts["rejected"],
                                   failed=counts["tool failure"], unsupported=counts["unsupported"])
    return {m["path"]: m["coverage"] for m in data["modules"]}


def image():
    return {p.relative_to(work): (p.stat().st_mtime_ns, p.read_bytes()) if p.is_file() else None
            for p in work.rglob("*")}


def change_during_scan(target):
    # A Linux write lease blocks the driver's first read of the last root,
    # after earlier sections are staged. Wait for the kernel's lease break
    # signal so this test never races the compiler's execution speed.
    with late.open("r+b") as gate:
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGIO})
        try:
            fcntl.fcntl(gate, fcntl.F_SETLEASE, fcntl.F_WRLCK)
            with subprocess.Popen([driver, *locked], env=offline, cwd=work,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
                try:
                    assert signal.sigtimedwait({signal.SIGIO}, 30) is not None
                    before = target.read_bytes() if target.exists() else None
                    target.write_bytes(b"module changed;\n")
                    fcntl.fcntl(gate, fcntl.F_SETLEASE, fcntl.F_UNLCK)
                    out, err = proc.communicate(timeout=45)
                    assert proc.returncode == 2 and not out and b"incomplete" in err, (
                        proc.returncode, out[:100], err[:300])
                    if before is None:
                        target.unlink()
                    else:
                        target.write_bytes(before)
                finally:
                    if proc.poll() is None:
                        proc.kill()
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)


with tempfile.TemporaryDirectory(prefix="project proof ") as tmp:
    work = Path(tmp)
    install = work / "toolchain"
    (install / "build").mkdir(parents=True)
    (install / "tools").mkdir()
    driver = Path(shutil.copy2(CC, install / "build/c100"))
    for name in ("accept", "lock", "derive", "cert"):
        shutil.copy2(ROOT / f"tools/{name}.c100", install / "tools")
    shutil.copytree(ROOT / "std", install / "std")
    hook = work / "clang"
    hook.write_text("#!/bin/sh\n: > invoked\nexit 2\n")
    hook.chmod(0o755)
    offline = dict(os.environ, PATH="", TMPDIR="/unavailable", C100_CLANG=str(hook))
    assert b"prove --project DIR --certificate-coverage --json" in run("--help").stdout
    example = report("prove", "--project", ROOT / "examples/project", *FLAGS)
    assert [r["function"] for r in example["support/range.c100"]["functions"]] == [
        "distance", "remaining"]
    assert not example["support/limits.c100"]["functions"]
    root = work / "tree $(touch invoked)"
    tests = root / "tests"
    tests.mkdir(parents=True)
    pins = work / "reviewed pins"
    base = ("prove", "--project", root.name)
    args = (*base, *FLAGS)
    locked = (*args, "--locked", pins)
    for bad in (base[:2], (*base[:2], "", *FLAGS), base, args[:4], (*base, "--json"),
                (*args, "--strict"), (*args, "--locked"), (*args, "--locked", ""),
                (*args, "--proof-cache", work), (*args, "--certify", "mid", "-o", pins),
                (*args, "--json"), (*args, FLAGS[0]), (*locked, "--locked", pins)):
        incomplete(*bad)
    assert b"no .c100" in incomplete(*args)
    first = tests / 'a "$fake" \\name.c100'
    first.write_text("module suite;")
    assert not next(iter(report(*args).values()))["functions"]
    (root / "ignored.c100").write_text("invalid")
    shutil.copy2(hook, tests / "prove.sh")
    shared = tests / "shared.c100"
    shared.write_text("module tests.shared; pub i32 one(){return 1;}")
    os.link(shared, tests / "copy.c100")
    leaf = root / "leaf.c100"
    leaf.write_text("""module leaf;
// π
pub #pure u32 mid(u32 a,u32 b) #requires(a<=b)
#ensures(a<=result && result<=b){return a+(b-a)/2;}
""")
    dep = root / "dep.c100"
    dep.write_text("""module dep;
import leaf;
pub T identity<T>(T x){return x;}
#pure u32 private_range(u32 a,u32 b) #requires(a<=b)
#ensures(a<=result && result<=b){return leaf.mid(a,leaf.mid(a,b));}
""")
    first.write_text("""module suite;
import dep;
import tests.shared;
import std.math;
i32 main(){#check(false);return dep.identity::<i32>(shared.one());}
""")
    second = tests / "b.c100"
    second.write_text("module suite;import dep;import leaf;u8 other(){return dep.identity::<u8>(5);}")
    # Exercise rule-specific fields via local modules, without assuming a
    # particular library census or a fixed version of a scan rule.
    order = [first, dep, leaf, shared, second]
    for name in ("io", "mem", "search"):
        local = tests / f"{name}.c100"
        local.write_text((ROOT / f"std/{name}.c100").read_text().replace(
            f"module std.{name};", f"module tests.{name};", 1))
        order.append(local)
    before = image()
    result = report(*args)
    assert list(result) == [str(p.relative_to(root)) for p in order]
    for path, unit in result.items():
        standalone = run("prove", root / path, "--root", root, *FLAGS)
        assert unit == json.loads(standalone.stdout), path
    lower = next(r for r in result["tests/search.c100"]["functions"]
                 if r["function"] == "lower_bound")
    assert lower["conditional"]["assumption"] == "nondecreasing(a)"
    assert "first-position" in lower["conditional"]["checked"]
    assert "first-position" not in lower["checked"]
    generic, private = result["dep.c100"]["functions"]
    assert generic["function"] == "identity" and generic["certificate"] == "unsupported"
    assert private["function"] == "private_range" and private["certificate"] == "checked"
    assert private["dependencies"][0]["module"] == "leaf"
    assert image() == before
    assert result == report("prove", "--project", str(root) + "/", *reversed(FLAGS))

    run("lock", "--project", root, "-o", pins)
    (pins / "unrelated").write_text("ignored")
    before = image()
    assert result == report(*locked) == report(*base, "--locked", pins, *FLAGS)
    assert image() == before
    # Source and lock failures discard all previous rows.
    pin = pins / (second.name + ".lock")
    original = pin.read_bytes()
    pin.write_bytes(original[:-1])
    assert b"E0304" in incomplete(*locked, status=1)
    pin.unlink()
    incomplete(*locked)
    os.mkfifo(pin)
    incomplete(*locked)
    pin.unlink()
    pin.write_bytes(original)
    original = leaf.read_bytes()
    leaf.write_bytes(original + b" ")
    assert b"E0304" in incomplete(*locked, status=1)
    leaf.write_bytes(original)
    late = tests / "z.c100"
    late.write_text("module invalid;i32 f(){return missing;}")
    assert b"E0301" in incomplete(*args, status=1)
    late.write_text("module bad;void f(){#prove(false);}")
    assert b"E0701" in incomplete(*args, status=1)
    late.write_text("module late;\n")
    run("lock", late, "--root", root, "-o", pins / (late.name + ".lock"))
    for target in (pin, leaf, tests / "new.c100"):
        change_during_scan(target)
    late.unlink()
    assert result == report(*locked)

    # Rejected evidence is an explicit failed row, unlike unsupported syntax.
    late.write_text("""module rejected;
i32 bad(i32 x,i32 a,i32 b) #requires(a<=b) #ensures(a<=result&&result<=b){
    if(x<a){return x;}if(x>b){return b;}return x;
}
""")
    rows = report(*args, status=1)
    assert rows["tests/z.c100"]["functions"][0]["certificate"] == "rejected"
    assert rows["dep.c100"] == result["dep.c100"]
    for missing in ("derive", "cert"):
        tool = install / f"tools/{missing}.c100"
        tool.rename(work / "saved")
        failed = report(*args, status=2)
        assert failed["leaf.c100"]["functions"][0]["certificate"] == "tool failure"
        assert not any(row["checked"] for unit in failed.values() for row in unit["functions"])
        (work / "saved").rename(tool)
    late.unlink()
    planner = install / "tools/accept.c100"
    planner.write_text(planner.read_text().replace("auto status = io_check(id);", "auto status = 0;"))
    incomplete(*args)
    assert not (work / "invoked").exists()

print("Per-module coverage parity, private and generic rows, proof failures and stale reports passed")
