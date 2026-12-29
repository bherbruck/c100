"""Cross-mode deterministic witnesses, entry checks and races at publication."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--standalone", action="store_true", help="require an installed C100 toolchain")
parser.add_argument("compiler", type=Path, nargs="?")
options = parser.parse_args()
default = "build/c100-ir-linux-x86_64/bin/c100" if options.standalone else "build/c100"
CC = (options.compiler or ROOT / default).resolve(strict=True)
ENTRY = """module app;
import lib;
import std.math;
#pure u32 midpoint(u32 a,u32 b) #requires(a<=b) #ensures(a<=result && result<=b){return a+(b-a)/2;}
#pure u32 third(u32 a,u32 b) #requires(a<=b) #ensures(a<=result && result<=b){return a+(b-a)/3;}
#pure u32 hazard(u32 a,u32 b) #requires(a<=b){return lib.sum(a,b)/2;}
#pure u32 impossible(u32 x) #requires(false){return x;}
#pure i32 broken(i32 x){#check(false);return x;}
#pure i32 loop(){while(true){}return 0;}
#pure T identity<T>(T x){return x;}
#pure i32 bytes(slice<u8> data){return 0;}
i32 main(){#check(false);return 0;}
"""


def invoke(*args, status=0):
    p = subprocess.run([driver, *args], env=offline, cwd=work,
                       timeout=60, capture_output=True, text=True)
    assert p.returncode == status, (args, p.returncode, p.stdout, p.stderr)
    return p


def report(*args, status=0):
    p = invoke(*args, status=status)
    assert not p.stderr, p
    data = json.loads(p.stdout)
    verdict = "reproduced" if installed and args[0] == "replay" else "ok"
    assert data["schema"] == 1 and data[verdict] == (status == 0), data
    return data


def reject(*args, status=2):
    p = invoke(*args, status=status)
    assert not p.stdout and p.stderr, p
    return p.stderr


def interrupt(args, target, *, replace=False):
    # A lease on the witness blocks open after the initial project freshness
    # check. Edit a previously read input or take the output slot before the
    # VM executes. No timing assumptions about compilation or execution.
    before = target.read_bytes() if target.exists() else None
    if replace:
        # Prepare the replacement before leasing the original witness.
        copy = Path(shutil.copy2(target, work / "replacement"))
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGIO})
    try:
        with tape.open("r+b") as gate:
            fcntl.fcntl(gate, fcntl.F_SETLEASE, fcntl.F_WRLCK)
            env = dict(offline, WAIT_WITNESS=str(tape)) if installed else offline
            with subprocess.Popen([driver, *args], env=env, cwd=work,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
                try:
                    assert signal.sigtimedwait({signal.SIGIO}, 30) is not None
                    if replace:
                        # An atomic install can change file identity while
                        # leaving the bytes and permission bits identical.
                        copy.replace(target)
                    elif target == tape:
                        gate.write(b"!")
                        gate.flush()
                    else:
                        target.write_bytes(b"concurrent editor")
                    fcntl.fcntl(gate, fcntl.F_SETLEASE, fcntl.F_UNLCK)
                    out, err = proc.communicate(timeout=60)
                    assert proc.returncode == 2 and not out and err, (proc.returncode, out, err)
                    if target == new:
                        assert new.read_bytes() == b"concurrent editor"
                    else:
                        assert not new.exists()
                finally:
                    if proc.poll() is None:
                        proc.kill()
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, mask)
    if before is None:
        target.unlink()
    else:
        target.write_bytes(before)


with tempfile.TemporaryDirectory(prefix='fuzz "$ offline" ') as tmp:
    work = Path(tmp)
    with CC.open("rb") as executable:
        installed = executable.read(10) == b"#!/bin/sh\n" and all(
            CC.with_name(name).is_file() for name in ("c100-plan", "c100-ir"))
    if options.standalone and not installed:
        parser.error("expected the installed CLI beside c100-plan and c100-ir")
    if installed:
        tools = work / "install/bin"
        tools.mkdir(parents=True)
        driver = Path(shutil.copy2(CC, tools / "c100"))
        for name in ("c100-plan", "c100-ir"):
            shutil.copy2(CC.with_name(name), tools)
        helpers = [tools / "c100-plan", tools / "c100-ir", work / "install/std/math.c100"]
        (work / "install/std").mkdir()
        shutil.copy2(CC.parent.parent / "std/math.c100", work / "install/std")
        utilities = work / "file utilities"
        utilities.mkdir()
        for name in ("mktemp", "mkdir", "cp", "cmp", "cat", "mv", "rm", "wc", "ln", "stat"):
            (utilities / name).symlink_to(shutil.which(name))
        # A nonblocking read would refuse the lease itself. Synchronize
        # before dd opens the witness so a real race reaches the verifier.
        (utilities / "dd").write_text("""#!/bin/sh
if [ -n "$WAIT_WITNESS" ] && [ "$1" = "if=$WAIT_WITNESS" ]; then
    : < "$WAIT_WITNESS" || exit 2
fi
exec "$REAL_DD" "$@"
""")
        (utilities / "dd").chmod(0o700)
    else:
        tools = work / "install/tools"
        tools.mkdir(parents=True)
        (work / "install/build").mkdir()
        driver = Path(shutil.copy2(CC, work / "install/build/c100"))
        for name in ("accept", "lock", "cert", "derive", "fuzz"):
            shutil.copy2(ROOT / "tools" / (name + ".c100"), tools)
        (work / "install/std").mkdir()
        shutil.copy2(ROOT / "std/math.c100", work / "install/std")
        shutil.copy2(ROOT / "std/fuzz.c100", work / "install/std")
        helpers = [tools / "accept.c100", tools / "lock.c100", tools / "fuzz.c100",
                   work / "install/std/fuzz.c100"]
    root = work / "app $(touch invoked)"
    root.mkdir()
    hook = root / "build.sh"
    hook.write_text("#!/bin/sh\n: > invoked\nexit 2\n")
    hook.chmod(0o755)
    offline = dict(os.environ, PATH=str(utilities) if installed else "", C100_CLANG=str(hook))
    if installed:
        offline.update(REAL_DD=shutil.which("dd"), WAIT_WITNESS="")
    usage = invoke("--help").stdout
    assert "fuzz --project DIR" in usage and "replay --project DIR" in usage
    src = root / "main.c100"
    lib = root / "lib.c100"
    leaf = root / "leaf.c100"
    locks = work / "reviewed locks"
    lock = locks / "main.c100.lock"
    proofs = [work / (name + " proof") for name in ("midpoint", "third")]
    tape = work / "counterexample $(touch invoked)"
    new = work / "new tape"
    project = ("--project", root.name)
    fuzz = ("fuzz", *project)
    replay = ("replay", *project, tape)
    locked = ("--locked", locks)
    pin = ("--require-cert", "midpoint@ordered-quotient-v1", proofs[0])
    policy = (*pin, *locked, "--require-cert", "third@ordered-quotient-v1", proofs[1])
    risk = (*fuzz, "hazard")
    seed = ("--seed", "18446744073709551615")
    save = ("--save", new)
    for args in [("fuzz", "--project"), fuzz, (*fuzz, ""), ("replay", *project),
                 (*risk, "--root", root), (*risk, "--host", hook), (*risk, "--async", "later"),
                 (*risk, "--locked", ""), (*risk, *locked, *locked), (*risk, *pin, *pin),
                 (*risk, *save, *save), (*risk, "--save", "--locked"), (*risk, *seed, *seed),
                 (*risk, "--runs", "0"), (*risk, "--fuel", "100000001"),
                 (*risk, "--require-cert", "midpoint@bad", proofs[0]), (*replay, *save)]:
        reject(*args)
    src.symlink_to(hook)
    reject(*risk)
    src.unlink()
    lib.write_text("module lib; import leaf; pub #pure u32 sum(u32 a,u32 b){return leaf.add(a,b);}")
    leaf.write_text("module leaf; pub #pure u32 add(u32 a,u32 b){return a+b;}")
    for invalid in ("", "i32 main(i32 a){return a;}",
                    "#terminates i32 main() #ensures(result==1){return 0;}"):
        src.write_text(ENTRY.split("i32 main()")[0] + invalid)
        err = reject("check", *project, "--entry", status=1)
        assert reject(*risk, *save, status=1) == err and not new.exists()
    src.write_text(ENTRY)
    (root / "tests").mkdir()
    (root / "std").mkdir()
    shadow = root / "std/math.c100"
    (root / "tests/broken.c100").write_text("invalid")
    invoke("lock", *project, "--entry", "-o", locks)
    for fn, path in zip(("midpoint", "third"), proofs):
        invoke("prove", src, "--certify", fn, "-o", path)
    for fn in ("main", "missing", "sum", "lib.sum", "identity", "bytes"):
        reject(*fuzz, fn, *locked)
    # Repeat with a valid project, so a missing entry cannot mask
    # accidentally parsing a following flag as a literal file name.
    reject(*risk, "--save", "--locked")
    assert not (work / "--locked").exists()
    run = ("midpoint", "--runs", "257", *seed, *save)
    clean = report(*fuzz, *run, *policy, "--json")
    assert clean == report("fuzz", src, *run) == report(*fuzz, *run)
    assert clean["status"] == "passed" and clean["accepted"] + clean["rejected"] == 257
    empty = report(*fuzz, "impossible", "--runs", "3", *save, status=1)
    assert empty["status"] == "vacuous" and empty["rejected"] == 3 and not new.exists()
    limited = report(*fuzz, "loop", "--fuel", "40", *locked, status=1)
    assert limited["status"] == "limit" and limited["witness"]["trap"] == "T0010"
    signed = report(*fuzz, "broken", *save, status=1)
    assert signed["witness"]["args"] == [0]
    if installed:
        assert new.read_bytes().endswith(b",0]\n")
        new.write_bytes(new.read_bytes().replace(b",0]\n", b",-0]\n"))
    else:
        new.write_bytes(new.read_bytes().replace(b"[0]", b"[-0]"))
    reject("replay", *project, new)
    new.unlink()
    case = report(*risk, *policy, *seed, "--save", tape, status=1)
    assert case == report("fuzz", src, "hazard", *seed, status=1)
    original = tape.read_bytes()
    assert tape.stat().st_mode & 0o077 == 0
    stored = json.loads(original)
    witness = case["witness"]
    assert case["reductions"] > 0
    assert witness["args"] == [1, 4294967295] and witness["origin"] == "leaf"
    assert witness["trap"] == "T0001"
    if installed:
        # The direct VM persists graph byte offsets and argument bits.
        # Reported locations use module offsets and the seed belongs
        # to the campaign rather than its replayable single input.
        assert stored[:3] == ["direct-vm-1", "hazard", case["fuel"]]
        assert stored[4] == 1 and stored[7:] == witness["args"]
        assert stored[6] - stored[5] == witness["end"] - witness["start"]
        assert leaf.read_bytes()[witness["start"]:witness["end"]] == b"a+b"
        assert case["seed"] == 2**64-1
    else:
        assert stored == witness and witness["seed"] == 2**64-1
    assert report(*replay, *policy) == report("replay", src, tape)
    assert report(*replay, "--json")["reproduced"]
    report("fuzz", src, "hazard", *seed, *save, status=1)
    assert report("replay", *project, new, *policy)["reproduced"]
    new.unlink()
    again = (*risk, "--from", tape, "--runs", "1", *policy, *seed, *save)
    assert report(*again, status=1)["witness"] == witness
    assert new.read_bytes() == original
    new.unlink()
    reject(*fuzz, "midpoint", "--from", tape)
    assert "shadow" in reject(*risk, "--save", shadow) and not shadow.exists()
    for path in (src, leaf, lock, proofs[0], tape, locks / "other", work / "missing/x"):
        reject(*risk, *policy, "--save", path)
    for prepare in (lambda: new.symlink_to(tape), lambda: new.hardlink_to(tape), lambda: os.mkfifo(new)):
        prepare()
        reject(*risk, *save)
        if not new.is_file() or new.is_symlink():
            reject("replay", *project, new)
            reject(*risk, "--from", new)
        new.unlink()
    assert tape.read_bytes() == original
    if installed:
        invalid = (original.replace(b"direct-vm-1", b"direct-vm-0"),
                   original.replace(b",1,", b",01,", 1), original.replace(b",1,429", b",01,429"))
    else:
        invalid = (original.replace(b"ir64-v4", b"ir64-v0"),
                   original.replace(b"T0001", b"T1"), original.replace(b"[1,", b"[01,"))
    for data in (b"{}", b"x"*65536, original+b"\x00", *invalid):
        tape.write_bytes(data)
        reject(*replay)
        reject(*again)
    if installed:
        wrong_span = stored.copy()
        wrong_span[5] ^= 1
        tape.write_text(json.dumps(wrong_span, separators=(",", ":")) + "\n")
    else:
        tape.write_text(json.dumps(dict(witness, path=witness["path"] ^ 1), separators=(",", ":")))
    assert not report(*replay, *locked, status=1)["reproduced"]
    tape.write_bytes(original)
    src.write_text(ENTRY + "\n")
    reject(*replay, *locked)
    reject(*again)
    src.write_text(ENTRY)
    old = leaf.read_bytes()
    leaf.write_bytes(old + b" ")
    reject(*replay)
    for args in (again, (*replay, *policy)):
        assert "E0304" in reject(*args, status=1)
    leaf.write_bytes(old)
    wrong = (*locked, *pin, "--require-cert", "third@branch-selection-v1", proofs[1])
    for args in ((*risk, *save), replay):
        assert "E0700" in reject(*args, *wrong, status=1)
    assert not new.exists()
    for target in (src, leaf, lock, proofs[1], *helpers, tape, new):
        interrupt(again, target)
    if installed:
        for target in (driver, tape, proofs[0]):
            interrupt(again, target, replace=True)
    interrupt((*replay, *policy), lib)
    assert report(*replay, *policy)["reproduced"]
    # A seed case need not trap. Even a clean, otherwise successful report
    # must be withheld when the project changes during the run.
    if installed:
        tape.write_text(json.dumps(stored[:-2] + [1, 1], separators=(",", ":")) + "\n")
    else:
        tape.write_text(json.dumps(dict(witness, args=[1, 1]), separators=(",", ":")))
    assert report(*again)["status"] == "passed"
    interrupt(again, src)
    tape.write_bytes(original)
    # Two independent invocations share an absent output name. Exactly one
    # may report and publish its complete witness.
    opts = dict(env=offline, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    with subprocess.Popen([driver, *again], **opts) as first, subprocess.Popen([driver, *again], **opts) as second:
        pair = [p.communicate(timeout=60) for p in (first, second)]
        assert sorted([first.returncode, second.returncode]) == [1, 2]
        for p, (out, err) in zip((first, second), pair):
            if p.returncode == 1:
                assert not err and json.loads(out)["witness"] == witness
            else:
                assert not out and err
    assert new.read_bytes() == original
    new.unlink()
    assert not new.exists() and not (work / "invoked").exists()
print("Offline project fuzz, checked entry gates, deterministic cross-mode replay and publication races passed")
