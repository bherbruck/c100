"""Offline entry proofs and per-module coverage for the standalone C100 driver."""
import argparse
from collections import Counter
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile

from test_seed_inventory import occurrences, sites

ROOT = Path(__file__).resolve().parents[1]
OFFLINE = {"PATH": "", "TMPDIR": "/unavailable", "C100_CLANG": "/missing", "LC_ALL": "C"}
SCAN = ("--certificate-coverage", "--json")


def run(tool, *args, status=0, trace=False, offline=True, quiet=False):
    command = [tool, *args]
    if trace:
        log = work / "trace"
        command = [shutil.which("strace"), "-f", "-qq", "-o", log, "-e",
                   "trace=execve,execveat,connect,socket,creat,openat", *command]
    p = subprocess.run(command, cwd=work, env=OFFLINE if offline else None,
                       capture_output=True, timeout=40)
    assert p.returncode == status, (args, p.returncode, p.stderr[:350], p.stdout[:250])
    if quiet:
        assert not p.stderr, (args, p.stderr[:350])
    if trace:
        lines = log.read_text().splitlines()
        programs = {s.split('"')[1] for s in lines if 'execve("' in s}
        assert programs == {str(tool), str(tool.with_name("c100-ir")), str(tool.with_name("c100-plan"))}
        assert not any(k in s for s in lines for k in ("execveat(", "socket(", "connect(", "creat(",
                                                      "O_WRONLY", "O_RDWR", "O_CREAT"))
    return p.stdout


def report(tool, *args, status=0, **options):
    data = json.loads(run(tool, *args, status=status, **options))
    assert data["schema"] == 1 and data["ok"] == (status == 0)
    return data


def finite_domains(cli, zero, trace):
    """Exact checked VM decisions. Exhaustive is a function proof, not an inventory."""
    app = work / 'finite "root".c100'
    modules = work / "finite dependencies"
    modules.mkdir()
    leaf = modules / "leaf.c100"
    leaf.write_text("module leaf;\npub #pure u8 bounded(u8 x) #requires(x < 128) { return x; }\n")
    app.write_text("""module finite;
import leaf;
#pure u8 product(u8 a,u8 b) #requires(a<=15 && b<=15){return a*b;}
pub #pure u8 test(u8 x) #requires(x>0) { return leaf.bounded(x); }
#pure u8 zero(){return 0;}
#pure i8 signed(i8 x){return 0 - x;}
#pure i16 half(i16 x){return 0 - x;}
#pure void mixed(bool a,i8 b){#check(!a || b>=0);}
#pure void pair(u8 a,u8 b){#check(a!=1 || b!=2);}
#pure u8 last(u8 x){return x+1;}
#pure void boolean(bool x){#check(x);}
#pure bool flag(bool x) #requires(x) {return x;}
#pure bool none(bool x) #requires(false){return x;}
#pure u8 rec(u8 x) #requires(x!=1){if(x>0){return rec(x-1);}return x;}
#pure void spin(){while(true){}}
#pure void deep(){deep();}
#pure void slow(u16 x){u8 i=0;while(i<64){i=i+1;}}
u8 impure(u8 a){return a;}
#pure u32 wide(u32 x){return x;}
""")
    pin = work / "finite.lock"
    run(cli, "lock", app, "--root", modules, "-o", pin, offline=False)
    base = ("prove", app, "--root", modules)
    lock = ("--locked", pin)

    def compare(name, expected, *flags, strict=True):
        args = (*base, "--exhaustive", name, *flags, *(["--strict"] if strict else []))
        rc = int(strict and expected != "proved")
        a, b = (report(tool, *args, "--json", status=rc, offline=False, quiet=True)
                for tool in (cli, zero))
        assert a["status"] == expected and a["backend"] == "exhaustive", a
        actual, reference = a.pop("witness"), b.pop("witness")
        assert a == b, (a, b)
        if reference:
            assert actual["vm"] == "direct-vm-1" and actual["revision"] == a["revision"]
            for field in ("trap", "args", "origin", "function", "fuel"):
                assert actual[field] == reference[field], (actual, reference)
            # Instruction budgets use each interpreter's own event stream.
            if not a["limit"]:
                assert (actual["start"], actual["end"]) == (reference["start"], reference["end"])
        else:
            assert actual is None
        return a, actual

    good, _ = compare("product", "proved")
    assert (good["domain"], good["accepted"], good["rejected"]) == (65536, 256, 65280)
    assert compare("zero", "proved", "--timeout", "5000")[0]["accepted"] == 1
    assert compare("flag", "proved", *lock)[0]["rejected"] == 1
    assert compare("none", "infeasible", *lock)[0]["rejected"] == 2
    assert compare("signed", "refuted")[1]["args"] == [-128]
    assert compare("half", "refuted")[1]["args"] == [-32768]
    assert compare("mixed", "refuted")[1]["args"] == [True, -128]
    assert compare("pair", "refuted")[1]["args"] == [1, 2]
    assert compare("boolean", "refuted")[1]["args"] == [False]
    last, trap = compare("last", "refuted")
    assert last["accepted"] == last["domain"] == 256 and trap["args"] == [255]
    assert compare("test", "refuted", *lock)[1]["origin"] == "leaf"
    assert compare("rec", "refuted")[1]["args"] == [2]
    for name in ("spin", "deep"):
        row, witness = compare(name, "unknown")
        assert row["limit"] and not row["timeout"] and witness["trap"] in ("T0010", "T0011")
    for name, verdict in (("none", "infeasible"), ("test", "refuted"), ("spin", "unknown")):
        nonstrict, _ = compare(name, verdict, strict=False)
        assert nonstrict["ok"] and not nonstrict["diagnostics"]
    immediate, _ = compare("test", "unknown", "--timeout", "0")
    assert immediate["timeout"] and immediate["accepted"] == immediate["rejected"] == 0

    # A partial run proves nothing even if all attempted calls succeeded.
    limited = report(cli, *base, "--timeout", "1", "--strict", "--json",
                     "--exhaustive", "slow", status=1, offline=False)
    assert limited["timeout"] and limited["accepted"] < limited["domain"]
    assert limited["status"] == limited["termination"] == "unknown" and not limited["limit"]
    assert limited["witness"] is None and limited["diagnostics"][0]["code"] == "E0700"
    if trace:
        for when in ("1", "3"):
            r = subprocess.run([shutil.which("strace"), "-f", "-e", "trace=clock_gettime",
                                "-e", f"inject=clock_gettime:error=EIO:when={when}", cli,
                                *base, "--strict", "--exhaustive", "product", "--json"],
                               capture_output=True, timeout=15)
            assert r.returncode == 1 and b"CLOCK_PROCESS_CPUTIME_ID" in r.stderr, r
            expired = json.loads(r.stdout)
            assert expired["timeout"] and expired["status"] == "unknown" and not expired["witness"]

    # Offline text mode keeps the witness on stdout and diagnostics on stderr.
    for name, rc in (("zero", 0), ("test", 1), ("none", 1)):
        args = (*base, "--strict", "--exhaustive", name, *lock)
        a, b = (subprocess.run([tool, *args], env=OFFLINE, capture_output=True, timeout=15)
                for tool in (cli, zero))
        assert a.returncode == b.returncode == rc and a.stderr == b.stderr, (a, b)
        assert a.stdout.splitlines()[0] == b.stdout.splitlines()[0]
        if name == "test":
            assert json.loads(a.stdout.splitlines()[1])["args"] == [128]

    for name in ("absent", "wide", "impure"):
        assert not run(cli, *base, "--exhaustive", name, "--json", status=2, offline=False)
    for flags in (("--timeout", "-1"), ("--timeout", "9223372036854775808"),
                  ("--timeout", "0", "--timeout", "1"), ("--exhaustive", "zero"),
                  ("--certificate-coverage",), ("--certify", "product", "-o", pin),
                  ("--proof-cache", work), ("--strict", "--strict")):
        assert not run(cli, *base, "--exhaustive", "product", "--json", *flags, status=2)
    # An installed standard module must retain its identity through JSON snapshots.
    lib = cli.parent.parent / "std/json.c100"
    standard = report(cli, "prove", lib, "--exhaustive", "space", "--json", "--strict",
                      offline=False, quiet=True)
    assert standard["status"] == "proved" and standard["accepted"] == 256
    finite_frames(cli, app, modules, leaf, pin, trace)
    finite_project(cli, zero, app, modules, leaf)
    # Earlier source failures must still gate finite verification.
    leaf.write_text(leaf.read_text() + "\n")
    stale = report(cli, *base, "--exhaustive", "zero", *lock, "--json", status=1, offline=False)
    assert "backend" not in stale and stale["diagnostics"][0]["code"] == "E0304"
    app.write_text(app.read_text() + "void invalid(){#prove(false);}\n")
    bad = report(cli, *base, "--exhaustive", "zero", "--timeout", "0", "--json",
                 status=1, offline=False)
    assert "backend" not in bad and bad["diagnostics"][0]["code"] == "E0701"


def finite_project(cli, zero, app, modules, leaf):
    # Neither entry may run. Enumeration is confined to the chosen pure target.
    entry = modules / "main.c100"
    entry.write_text(app.read_text() + "i32 main(){#check(false);return 1;}\n"
                     "async i32 job(){#check(false);return 2;}\n")
    pins = work / "domain pins"
    lock = pins / "main.c100.lock"
    run(cli, "lock", "--project", modules, "--entry", "-o", pins, offline=False)
    project = ("prove", "--project", modules, "--entry")
    source = ("prove", entry, "--root", modules, "--locked", lock)
    locked = ("--locked", pins)
    for name, flags, verdict, status in (
            ("zero", ("--timeout", "5000", "--strict"), "proved", 0),
            ("test", ("--strict",), "refuted", 1),
            ("test", (), "refuted", 0),
            ("none", ("--strict",), "infeasible", 1),
            ("flag", ("--timeout", "0", "--strict"), "unknown", 1)):
        args = (*flags, "--exhaustive", name, "--json")
        expected = report(cli, *source, *args, status=status, offline=False, quiet=True)
        reference = report(zero, *source, *args, status=status, offline=False, quiet=True)
        assert expected["status"] == reference["status"] == verdict
        assert expected["revision"] == reference["revision"]
        for selection in ((), (*locked, "--async", "job")):
            actual = report(cli, *project, *args, *selection, status=status, offline=False, quiet=True)
            assert actual == expected, (actual, expected)
    text = ("--strict", "--exhaustive", "test")
    assert run(cli, *project, *locked, *text, status=1, offline=False) == run(
        cli, *source, *text, status=1)
    for flags in (("--timeout", "00"), ("--timeout", "1", "--timeout", "0"),
                  ("--timeout", "9223372036854775808"), ("--exhaustive", "test"),
                  ("--certify", "test", "-o", "artifact"), ("--proof-cache", work),
                  ("--certificate-coverage", "--json"), ("--root", modules)):
        assert not run(cli, *project, "--exhaustive", "zero", *flags, status=2)
    assert not run(cli, "prove", "--project", modules, "--exhaustive", "zero", status=2)
    base = (*project, *locked, "--exhaustive", "zero", "--json")
    for path, replacement, flags, code in (
            (entry, app.read_bytes(), (), "E0301"),
            (entry, entry.read_bytes(), ("--async", "absent"), "E0400"),
            (leaf, leaf.read_bytes()+b" ", (), "E0304")):
        before = path.read_bytes()
        path.write_bytes(replacement)
        row = report(cli, *base, *flags, status=1, offline=False)
        assert "backend" not in row and row["diagnostics"][0]["code"] == code, row
        path.write_bytes(before)

    # A change after enumeration must discard both text diagnostics and
    # JSON counterexamples without a second trial. Also reject an identical
    # replacement of the entry, a noisy worker and an empty status-1 reply.
    proxy = work / "domain-proxy" / "bin"
    proxy.mkdir(parents=True)
    for name in ("c100", "c100-plan"):
        shutil.copy2(cli.with_name(name), proxy / name)
    engine = proxy / "c100-ir"
    engine.write_text(r"""#!/bin/sh
set -eu
if [ "$1" != --eval-project-locked ]; then exec "$ENGINE" "$@"; fi
printf . >>"$COUNT"
if [ "$FAULT" = empty ]; then exit 1; fi
result=0
"$ENGINE" "$@" || result=$?
case "$FAULT" in
    same) cp "$EDIT" "$EDIT.copy"; mv "$EDIT.copy" "$EDIT" ;;
    edit) printf ' ' >>"$EDIT" ;;
    noisy) printf junk >&2 ;;
    junk) printf junk ;;
esac
exit "$result"
""")
    engine.chmod(0o700)
    count = proxy / "trials"
    for path, fault, flags in ((entry, "edit", text), (leaf, "edit", text),
                               (lock, "edit", (*text, "--json")), (entry, "same", (*text, "--json")),
                               (entry, "noisy", text), (entry, "junk", (*text, "--json")),
                               (entry, "empty", text)):
        count.write_bytes(b"")
        before = path.read_bytes()
        env = dict(os.environ, ENGINE=cli.with_name("c100-ir"), COUNT=count, EDIT=path, FAULT=fault)
        p = subprocess.run([proxy / "c100", *project, *locked, *flags], env=env, cwd=work,
                           capture_output=True, timeout=15)
        assert p.returncode == 2 and not p.stdout and b"E0701" not in p.stderr, (p, fault)
        assert count.read_bytes() == b"."
        path.write_bytes(before)
    assert report(cli, *base, offline=False)["status"] == "proved"


def finite_frames(cli, app, modules, leaf, pin, trace):
    """The command cannot publish mismatched, stale or partial VM output."""
    source = (app, "--root", modules, "--locked", pin)
    base = ("prove", *source, "--strict", "--exhaustive")
    # The text path uses the same planner, with no file writes or helper tools.
    assert run(cli, *base, "zero", trace=trace, quiet=True).startswith(b"zero proved")
    check = run(cli, "check", *source, "--json", quiet=True)
    proved = run(cli, *base, "zero", "--json", offline=False, quiet=True)
    failed = run(cli, *base, "last", "--json", status=1, offline=False, quiet=True)

    def frame(name, report, rc):
        return b"\0".join((b"", b"A3" + name, b"5000", report, rc, check, b"0", b"+"))

    def plan(packet, expected=2):
        p = subprocess.run([cli.with_name("c100-plan"), "--interpret"], input=packet, cwd=work,
                           env=OFFLINE, capture_output=True, timeout=10)
        assert p.returncode == expected and not p.stderr, (p, packet[:200])
        return p.stdout

    ok = frame(b"zero", proved, b"0")
    bad = frame(b"last", failed, b"1")
    assert plan(ok, 0) == proved and plan(bad, 1) == failed
    revision = json.loads(check)["revision"].encode()
    for packet in (ok[:-1], ok + b"x", ok.replace(check, b""), ok.replace(proved, b"{}\n"),
                   ok.replace(proved, proved * 2), ok.replace(proved, proved + b"\x00"),
                   ok.replace(b"A3zero", b"A3last"), ok.replace(b"5000", b"0", 1),
                   ok.replace(b'"domain":1', b'"domain":3'), ok.replace(b'"accepted":1', b'"accepted":0'),
                   ok.replace(b'"timeout":false', b'"timeout":true'), ok.replace(b'"limit":false', b'"limit":true'),
                   ok.replace(check, check.replace(revision, b"r0000000000000000")),
                   frame(b"zero", proved, b"1"), frame(b"last", failed, b"2"),
                   bad.replace(b"A3last", b"A2last"), bad.replace(b"T0001", b"T0011", 1),
                   bad.replace(b"[255]", b"[254]"), bad.replace(b'"fuel":100000', b'"fuel":99999'),
                   bad.replace(b'"origin":"finite"', b'"origin":"."'),
                   bad.replace(b'"accepted":256', b'"accepted":257'),
                   bad.replace(b'"vm":"direct-vm-1","revision":"' + revision,
                               b'"vm":"direct-vm-1","revision":"r0000000000000000')):
        assert packet not in (ok, bad)
        assert not plan(packet)

    foreign = work / "finite foreign.c100"
    foreign.write_text("module m; #extern_c i32 step(i32 x); #pure bool yes(){return true;}")
    assert not run(cli, "prove", foreign, "--exhaustive", "yes", status=1)

    # Change an input or append junk after the single successful VM evaluation.
    proxy = work / "finite-proxy" / "bin"
    proxy.mkdir(parents=True)
    for name in ("c100", "c100-plan"):
        shutil.copy2(cli.with_name(name), proxy / name)
    engine = proxy / "c100-ir"
    engine.write_text(r"""#!/bin/sh
set -eu
"$ENGINE" "$@"
case $1 in --eval-project|--eval-project-locked)
    printf . >>"$COUNT"
    if [ -n "$EDIT" ]; then printf ' ' >>"$EDIT"; else printf '\000'; fi ;;
esac
""")
    engine.chmod(0o700)
    count = proxy / "trials"
    for changed, opts in ((app, ("--json",)), (leaf, ("--json",)), (pin, ("--json",)),
                          (leaf, ()), (None, ()), (None, ("--json",))):
        count.write_bytes(b"")
        before = changed.read_bytes() if changed else None
        env = dict(os.environ, ENGINE=cli.with_name("c100-ir"), COUNT=count, EDIT=changed or "")
        # An unlocked text invocation detects an import change by revision.
        args = ("prove", app, "--root", modules, "--exhaustive") if not opts else base
        p = subprocess.run([proxy / "c100", *args, "zero", *opts], env=env, cwd=work,
                           capture_output=True, timeout=15)
        assert p.returncode == 2 and not p.stdout and count.read_bytes() == b".", (p, changed)
        if changed:
            assert changed.read_bytes() == before + b" "
            changed.write_bytes(before)


def entry_inputs(cli, zero):
    # A validated entry request can fail before a source graph exists.
    # Preserve a machine-readable failure with no proof, certificate or
    # source diagnostics. Usage errors and ordinary text stay off stdout.
    root = work / "input $(touch invoked)"
    source = root / "main.c100"
    pins = work / "input pins"
    lock = pins / "main.c100.lock"
    target = work / "ordinary"
    target.write_text("module demo; i32 main(){return 0;}")
    failure = {"schema": 1, "revision": "r0000000000000000", "ok": False, "diagnostics": []}

    def frame(command, project, final):
        return b"\0E" + b"\0".join((command, project, final, b""))

    def planner(packet, status=0):
        proc = subprocess.run([cli.with_name("c100-plan"), "--interpret"], cwd=work,
                              env=OFFLINE, input=packet, capture_output=True, timeout=10)
        assert proc.returncode == status, (packet, proc)
        return proc.stdout

    check = frame(b"check", b"61", b"164")
    assert json.loads(planner(check)) == failure
    for n in range(8):
        output = planner(frame(b"prove", b"157", str(n).encode()))
        if n < 4:
            assert json.loads(output) == failure
        else:
            assert output == b""
    for packet in (frame(b"prove", b"61", b"164"), frame(b"build", b"61", b"164"),
                   frame(b"check", b"62", b"164"), frame(b"check", b"61", b"63")):
        assert planner(packet) == b""
    for packet in (check[:-1], check + b"\0", frame(b"check", b"061", b"164"),
                   frame(b"prove", b"157", b"-1"), frame(b"prove", b"157", b"")):
        assert planner(packet, 2) == b""

    def missing(directory, *options):
        for command in ("check", "prove"):
            args = (command, "--project", directory, "--entry", *options)
            for tool in (cli, zero):
                assert report(tool, *args, "--json", status=2) == failure
            if command == "prove":
                assert report(cli, *args, "--exhaustive", "goal", "--json", status=2) == failure
                assert not run(cli, *args, "--exhaustive", "goal", status=2)

    missing(root)
    missing(target)
    root.mkdir()
    missing(root)
    link = work / "linked"
    link.symlink_to(root)
    missing(str(link) + "///")
    for path in (source, lock):
        options = () if path == source else ("--locked", pins)
        if path == lock:
            missing(root, *options)
            missing(root, "--locked", target)
            missing(root, "--locked", link)
            pins.mkdir()
            missing(root, *options)
        path.mkdir()
        missing(root, *options)
        path.rmdir()
        path.symlink_to(target)
        missing(root, *options)
        path.unlink()
        os.mkfifo(path)
        missing(root, *options)
        path.unlink()
        if path == source:
            shutil.copyfile(target, source)

    selected = ("--project", root, "--entry", "--locked", pins)
    for command, flags in (("check", ("--require-cert", "main", work / "absent")),
                           ("prove", ("--strict",)), ("prove", ("--timeout", "0")),
                           ("prove", ("--strict", "--timeout", "0")),
                           ("prove", ("--strict", "--timeout", "5000"))):
        for tool in (cli, zero):
            assert report(tool, command, *selected, *flags, "--json", status=2) == failure
            assert not run(tool, command, *selected, *flags, status=2)
            assert not run(tool, command, *selected, *flags, "--json", "--json", status=2)
    # Coverage is a project scan and must not synthesize an entry report.
    assert not run(cli, "prove", "--project", root, *SCAN, "--locked", pins, status=2)


def entry_diagnostics(cli, zero, trace):
    # Two long paths exceed the old documentation selector packet limit.
    root = work / ('entry "é" \\ λ ' + 'r' * 130)
    sub = root / "sub"
    sub.mkdir(parents=True)
    entry = root / "main.c100"
    dep = sub / "value.c100"
    pins = work / "reviewed"
    args = ("prove", "--project", root, "--entry", "--json")
    file = ("prove", entry, "--root", root, "--json")
    source = "module demo; import sub.value; // λ\r\ni32 main(){#check(false);return value.answer();}"
    helper = "module sub.value; // π\r\npub i32 answer(){#check(false);return 42;}"
    entry.write_text(source)
    dep.write_text(helper)
    run(zero, "lock", "--project", root, "--entry", "-o", pins)

    def matched(flags, pinned, status=1, tracing=False):
        opts = ("--locked", pins) if pinned else ()
        alone = ("--locked", pins / "main.c100.lock") if pinned else ()
        direct = report(cli, *args, *flags, *opts, status=status, quiet=True, trace=tracing)
        ref = report(zero, *args, *flags, *opts, status=status, quiet=True)
        assert direct["revision"] == ref["revision"]
        assert direct == report(cli, *file, *flags, *alone, status=status, offline=False)
        return direct, ref

    for options in (("--strict",), ("--strict", "--timeout", "0")):
        direct, ref = matched(options, True, tracing=trace)
        assert direct["diagnostics"] == ref["diagnostics"]
        assert [d["file"] for d in direct["diagnostics"]] == [str(entry), str(dep)]
        assert all(d["message"].endswith(" (timeout)") == ("--timeout" in options)
                   for d in direct["diagnostics"])

    def location(data):
        item, = data["diagnostics"]
        return tuple(item[k] for k in ("code", "file", "start", "end"))

    for change, code, token in [("false", "E0400", b"false"),
                                ("@", "E0001", b"@"),
                                ("missing", "E0301", b"missing")]:
        dep.write_text(helper.replace("return 42", "return " + change))
        direct, ref = matched((), False)
        assert location(direct) == location(ref)
        if code in ("E0001", "E0400"):
            assert direct["diagnostics"] == ref["diagnostics"]
        actual, path, start, end = location(direct)
        assert (actual, path, dep.read_bytes()[start:end]) == (code, str(dep), token)
        assert "inventory" not in direct
    # An inlined overflow keeps the helper's source span. Only the
    # specialization note points to the caller's application.
    dep.write_text("module sub.value; pub T add<T>(T x){return x+1;}")
    entry.write_text(source.replace("#check(false);return value.answer()",
                                    "return value.add::<i32>(2147483647)"))
    direct, ref = matched(("--strict",), False)
    assert direct["diagnostics"] == ref["diagnostics"]
    assert [(d["file"], d["code"]) for d in direct["diagnostics"]] == [
        (str(entry), "E0700"), (str(dep), "E0700"), (str(dep), "E0701")]

    dep.write_text(helper)
    entry.write_text(source.replace("#check", "#prove"))
    direct, ref = matched((), True)
    assert direct["diagnostics"] == ref["diagnostics"] and location(direct)[0] == "E0701"
    assert "inventory" not in direct

    # A valid pin authenticates dependencies, never foreign implementations.
    entry.write_text(source.replace("i32 main", "#extern_c i32 step(i32 x); i32 main"))
    for pinned in (False, True):
        for flags in ((), ("--strict",), ("--timeout", "0")):
            direct, ref = matched(flags, pinned, tracing=trace and not flags)
            assert direct == ref and location(direct)[0] == "E0600"
            assert "inventory" not in direct

    # Malformed display fields cannot select a different graph or relax
    # the lock and proof selectors. The old raw form is still accepted.
    script = 'exec "$1" --prove-entry "$4" "$5" "$6" "$7" "$8" < "$2" 3< "$3" 4< "$9"'
    for locked, mode, name in (("00", "0", "x"), ("0", "00", "x"), ("0", "8", "x"),
                               ("0", "0", ""), ("0", "0", b"\xff")):
        assert not run("/bin/sh", "-c", script, "frame", cli.with_name("c100-ir"),
                       entry, root, locked, mode, name, root, cli.parent.parent,
                       cli.parent.parent, status=2)


def zero_budget_queries(cli, zero):
    """Consulting the verifier budget and emitting proof rows are distinct."""
    root = work / "zero budget"
    root.mkdir()
    path = root / "main.c100"
    for body, queried, analysis in (
            ("i32 zero(){return 0;}", False, None),
            ("bool cmp(i32 a){return a<5;}", False, None),
            ("#pure i32 id(i32 a){return a;}i32 f(){return id(1);}", False, None),
            ("void implicit(){} void f(){implicit();}", False, None),
            ("async i32 f(){await yield_now();return 1;}", False, None),
            ("i32 f(i32 a)#requires(a>=0){return a;}", True, None),
            ("i32 f(bool b){if(b){return 1;}return 0;}", True, None),
            ("void f(bool b){while(b){break;}}", True, None),
            ("bool f(bool b){return false && b;}", True, None),
            ("bool f(bool b){return b || true;}", True, None),
            ("i32 f(Option<i32> p){match(p){Some(x)=>{return x;}None=>{return 0;}}}", True, None),
            ("Option<i32> f(Option<i32> p){i32 q=p?;return Some(q);}", True, None),
            ("void f(){auto p=alloc(1);free(p);}", True, "unsupported"),
            ("type Op=fn(i32)->i32;i32 f(Op op){return op(1);}", True, "unsupported"),
            ("#terminates void f(){}", True, "timeout"),
            ("void f(){#prove(true);}", True, "timeout")):
        path.write_text("module probe;" + body)
        flags = ("prove", path, "--timeout", "0")
        status = int(analysis == "timeout")
        direct = report(cli, *flags, "--json", status=status, offline=False)
        ref = report(zero, *flags, "--json", status=status)
        assert direct["timeout"] is ref["timeout"] is queried, body
        for key in ("diagnostics", "proved", "unknown", "refuted"):
            assert direct[key] == ref[key], (body, key)
        expected = [] if analysis is None else [analysis]
        for result in (direct, ref):
            assert [g["analysis"] for g in result["obligations"]] == expected, body
        assert sites(direct) == sites(ref) and occurrences(direct) == occurrences(ref)
        assert run(cli, *flags, status=status) == run(zero, *flags, status=status), body

    # The decision accumulates across functions and modules. A different
    # budget on the same locked graph must still produce an ordinary report.
    leaf = root / "leaf.c100"
    pins = work / "budget pins"
    path.write_text("module demo;import leaf;i32 main(){return leaf.pick(1);}")
    leaf.write_text("module leaf;i32 private_id(i32 a)#requires(a>0){return a;}"
                    "pub i32 pick(i32 a){return a;}")
    run(zero, "lock", "--project", root, "--entry", "-o", pins)
    args = ("prove", "--project", root, "--entry", "--locked", pins)
    for options in (("--timeout", "0"), ()):
        current = report(cli, *args, *options, "--json")
        ref = report(zero, *args, *options, "--json")
        assert current["timeout"] is ref["timeout"] is bool(options)
        assert current["obligations"] == ref["obligations"] == []
        assert run(cli, *args, *options) == run(zero, *args, *options)


def timed_edit(cli, target, command):
    # Mutate a dependency or a pin after the checked first frame and before replay.
    # Neither a changed graph nor a stale lock may publish the first result.
    proxy_root = work / "proof relay"
    bindir = proxy_root / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(cli, bindir / "c100")
    if not (bindir / "c100-plan").exists():
        (bindir / "c100-plan").symlink_to(cli.with_name("c100-plan"))
        (proxy_root / "std").symlink_to(cli.parent.parent / "std")
    proxy = bindir / "c100-ir"
    proxy.write_text("""#!/bin/sh
case ${7-} in R*) printf '// changed' >> "$TARGET" || exit 2 ;; esac
exec "$STREAM" "$@"
""")
    proxy.chmod(0o700)
    original = target.read_bytes()
    p = subprocess.run([bindir / "c100", *command], cwd=work, capture_output=True,
                       env=dict(OFFLINE, STREAM=cli.with_name("c100-ir"), TARGET=target), timeout=20)
    assert target.read_bytes() == original + b"// changed"
    assert p.returncode == 2 and not p.stdout and b"incomplete" in p.stderr, p
    target.write_bytes(original)


def positive_budget_files(cli, zero, trace):
    """One timed symbolic traversal followed by exact cutoff and graph replay."""
    root = work / "timed files"
    root.mkdir()
    path = root / "library.c100"
    flags = ("prove", path, "--timeout", "5000")
    path.write_text("module library;void f(){#check(true);#check(true);}")
    for strict in ((), ("--strict",)):
        current = report(cli, *flags, *strict, "--json", trace=trace and not strict, quiet=True)
        reference = report(zero, *flags, *strict, "--json")
        assert not current["timeout"] and current["proved"] == 2
        for key in ("strict", "diagnostics", "obligations", "revision"):
            assert current[key] == reference[key], key
        assert current == report(cli, "prove", path, *strict, "--timeout", "9223372036854775807", "--json")
        assert run(cli, *flags, *strict) == run(zero, *flags, *strict)
    out = root / "cert"
    out.write_text("original")
    for bad in (("00",), ("01",), ("-1",), ("+1",), ("R0",), ("9223372036854775808",),
                ("5", "--timeout", "0"), ("5", "--certify", "f", "-o", out),
                ("5", "--certificate-coverage")):
        assert not run(cli, "prove", path, "--json", "--timeout", *bad, status=2)
    assert out.read_text() == "original"

    # Reproduce deadline transitions deterministically, including failure of
    # the first sample and of the read *after* a successful decision.
    if trace:
        def interrupted(when, *options, status=1):
            p = subprocess.run([shutil.which("strace"), "-f", "-qq", "-e", "trace=clock_gettime",
                                "-e", f"inject=clock_gettime:error=EIO:when={when}", cli, *flags,
                                *options, "--json"], cwd=work, env=OFFLINE, capture_output=True, timeout=20)
            assert p.returncode == status and b"CLOCK_PROCESS_CPUTIME_ID" in p.stderr, p
            # No clock reads on replay, or after the deadline has latched.
            assert p.stderr.count(b"CLOCK_PROCESS_CPUTIME_ID") == when, p.stderr
            return json.loads(p.stdout)

        for when in (1, 2, 3):
            row = interrupted(when, "--strict")
            assert row == report(cli, "prove", path, "--timeout", "0", "--strict", "--json", status=1)
        guarded = interrupted(4, status=0)
        assert guarded["timeout"] and guarded["proved"] == guarded["unknown"] == 1
        assert guarded["obligations"][1]["enforcement"] == "guarded"
        path.write_text("module library;void f(){#check(false);#check(true);}")
        row = interrupted(4, "--strict")
        assert [d["message"] for d in row["diagnostics"]] == ["check refuted", "check unknown (timeout)"]
        path.write_text("module library;void f(){#prove(true);}")
        assert interrupted(2)["unknown"] == 1  # mandatory even in ordinary mode
        path.write_text("module library;i32 f(){return 0;}")
        assert not interrupted(1, status=0)["timeout"]
        path.write_text("module library;void f(bool x){if(x){return;}}")
        assert interrupted(2, status=0)["timeout"]

    # Exercise actual expiration too. The exact prefix depends on CPU speed.
    path.write_text("module library;void f(){" + "#check(true);" * 1500 + "}")
    row = report(cli, "prove", path, "--strict", "--timeout", "1", "--json", status=1)
    assert row["timeout"] and row["unknown"] and row["proved"] + row["unknown"] == 1500

    leaf, pin = root / "leaf.c100", root / "lock"
    leaf.write_text("module leaf;pub i32 get(){return 1;}")
    path.write_text("module library;import leaf;i32 f(){return leaf.get();}")
    run(zero, "lock", path, "-o", pin)
    pinned = (*flags, "--root", root, "--locked", pin)
    assert run(cli, *pinned) == run(zero, *pinned)
    for command in ((*flags, "--root", root, "--json"), pinned):
        timed_edit(cli, leaf, command)
    assert run(cli, *pinned) == run(zero, *pinned)
    leaf.write_text(leaf.read_text() + "// changed")
    for tool in (cli, zero):
        rejected = report(tool, *pinned, "--json", status=1)
        assert "inventory" not in rejected and rejected["diagnostics"][0]["code"] == "E0304"
        assert not run(tool, *pinned, status=1)

    std = cli.parent.parent / "std/core.c100"
    for mode in ((), ("--json",), ("--strict",), ("--strict", "--json")):
        assert run(cli, "prove", std, "--timeout", "5000", *mode) == run(cli, "prove", std, *mode)


def strict_expired_files(cli, zero, trace):
    """A file inventory may combine strict and zero budget without a main."""
    root = work / "strict file limits"
    root.mkdir()
    path = root / "library.c100"
    flags = ("--strict", "--timeout", "0")
    backward = ("--timeout", "0", "--strict")
    path.write_text("module library; i32 add(i32 a){return a+1;}")
    reference = report(zero, "prove", path, *flags, "--json", status=1)
    for arguments in (flags, backward):
        current = report(cli, "prove", path, *arguments, "--json", status=1,
                         quiet=True, trace=trace and arguments == flags)
        assert current["strict"] and current["timeout"] and current["unknown"] == 1
        for key in ("revision", "diagnostics", "obligations"):
            assert current[key] == reference[key]
        assert sites(current) == sites(reference)
        assert run(cli, "prove", path, *arguments, status=1) == run(
            zero, "prove", path, *arguments, status=1)

    # A completed inventory without blocked obligations is successful.
    path.write_text("module library; i32 zero(){return 0;}")
    clean = report(cli, "prove", path, *flags, "--json", quiet=True)
    assert clean["strict"] and not clean["timeout"] and not clean["obligations"]
    assert run(cli, "prove", path, *backward) == run(zero, "prove", path, *backward)

    leaf, pin = root / "leaf.c100", root / "reviewed.lock"
    leaf.write_text("module leaf;pub i32 add(i32 a){return a+1;}")
    path.write_text("module library;import leaf;i32 go(i32 a){return leaf.add(a);}")
    run(zero, "lock", path, "-o", pin)
    command = ("prove", path, "--root", root, *flags, "--locked", pin)
    current = report(cli, *command, "--json", status=1)
    reference = report(zero, *command, "--json", status=1)
    assert current["diagnostics"] == reference["diagnostics"]
    assert sites(current) == sites(reference)
    leaf.write_text(leaf.read_text() + "// changed")
    for tool in (cli, zero):
        rejected = report(tool, *command, "--json", status=1)
        assert "inventory" not in rejected and rejected["diagnostics"][0]["code"] == "E0304"
        assert not run(tool, *command, status=1)

    std = cli.parent.parent / "std/core.c100"
    original = ROOT / "std/core.c100"
    checked = report(cli, "prove", std, *flags, "--json", status=1, quiet=True)
    reference = report(zero, "prove", original, *flags, "--json", status=1)
    assert checked["obligations"] == reference["obligations"]
    assert all(item["file"] == str(std) for item in checked["diagnostics"])
    assert run(cli, "prove", std, *backward, status=1).replace(bytes(std), bytes(original)) == run(
        zero, "prove", original, *backward, status=1)

    # Require valid display paths. A standard-library selector must
    # also reject an ordinary root even with valid display fields.
    def frame(mode, *fields):
        script = 'exec "$@" < "$ENTRY" 3< "$ROOT" 4< "$STD"'
        return subprocess.run(["/bin/sh", "-c", script, "raw", cli.with_name("c100-ir"),
                               "--prove-entry", "0", mode, *fields],
                              env=dict(OFFLINE, ENTRY=path, ROOT=root, STD=cli.parent.parent),
                              capture_output=True, timeout=10)

    for mode in ("7", "?", "K", "O"):
        for fields in ((), ("", root, cli.parent.parent)):
            proc = frame(mode, *fields)
            assert proc.returncode == 2 and not proc.stdout, (mode, fields, proc)
    for mode in ("8", "9", "T", "U", "<", "=", "X", "Y"):
        for fields in ((), ("0",), ("00",), ("R",), ("R01",), ("R2147483647",),
                       ("-1",), ("9223372036854775808",), ("5", "R0")):
            proc = frame(mode, path, root, cli.parent.parent, *fields)
            assert proc.returncode == 2 and not proc.stdout, (mode, fields, proc)
    for mode in ("7", "K"):
        proc = frame(mode, path, root, cli.parent.parent)
        assert proc.returncode == 1 and b"E0302" in proc.stdout, (mode, proc)


def timed_entry(cli, zero, trace):
    """Project deadlines cover the selected entry's entire checked graph."""
    root = work / "timed project"
    root.mkdir()
    pins = work / "timed pins"
    source = root / "main.c100"
    leaf = root / "leaf.c100"
    source.write_text("""module demo;
import leaf;
async i32 selected(){await yield_now(); #check(true); return leaf.value();}
i32 main(){#check(true); return leaf.value();}
""")
    leaf.write_text("module leaf;pub i32 value(){#check(true);return 0;}")
    run(zero, "lock", "--project", root, "--entry", "-o", pins)
    command = ("prove", "--project", root, "--entry")
    locked = ("--locked", pins)
    budget = ("--timeout", "5000")
    task = ("--async", "selected")
    for selector in ((), task):
        args = (*command, *locked, *selector, "--strict")
        timed = report(cli, *args, *budget, "--json", quiet=True, trace=trace)
        assert timed == report(cli, *args, "--json")
        assert timed["proved"] == 3 and not timed["timeout"]
        if trace:
            # Failure just after checking the first predicate must keep
            # the same prefix when the async selector is re-applied.
            p = subprocess.run([shutil.which("strace"), "-f", "-qq", "-e", "trace=clock_gettime",
                                "-e", "inject=clock_gettime:error=EIO:when=4",
                                cli, *args, *budget, "--json"], cwd=work, env=OFFLINE,
                               capture_output=True, timeout=20)
            assert p.returncode == 1 and p.stderr.count(b"CLOCK_PROCESS_CPUTIME_ID") == 4, p
            row = json.loads(p.stdout)
            assert row["timeout"] and row["proved"] == 1 and row["unknown"] == 2
            assert row["revision"] == timed["revision"]
        # A comment-only edit leaves proof verdicts unchanged. The byte
        # comparison or the supplied lock must still reject publication.
        for flags in (("--json",), locked):
            timed_edit(cli, leaf, (*command, *budget, *selector, *flags))
        timed_edit(cli, pins / "main.c100.lock", (*args, *budget, "--json"))
        assert report(cli, *args, *budget, "--json") == timed
    for bad in (("01",), ("-1",), ("R0",), ("9223372036854775808",), ("2", "--timeout", "3")):
        assert not run(cli, *command, "--timeout", *bad, "--json", status=2)
    leaf.write_text("module leaf;pub i32 value(){" + "#check(true);" * 1100 + "return 0;}")
    for selector in ((), task):
        stale = report(cli, *command, *selector, *budget, *locked, "--json", status=1)
        assert stale["diagnostics"][0]["code"] == "E0304" and "inventory" not in stale
    row = report(cli, *command, *task, "--strict", "--timeout", "1", "--json", status=1)
    assert row["timeout"] and row["unknown"] and row["proved"] + row["unknown"] == 1102


def entry(cli, zero, trace):
    project = work / "entry $(touch invoked)"
    shutil.copytree(ROOT / "examples/project", project)
    entry = project / "main.c100"
    (project / "tests/broken.c100").write_text("invalid")
    (project / "prove.sh").write_text("touch invoked")
    pins = work / "entry pins"
    run(zero, "lock", "--project", project, "--entry", "-o", pins)
    command = ("prove", "--project", project, "--entry")
    single = ("prove", entry, "--root", project)
    for options, status in (((), 0), (("--timeout", "0"), 0), (("--strict", "--timeout", "0"), 1),
                            (("--timeout", "5000"), 0), (("--strict", "--timeout", "5000"), 1)):
        direct = report(cli, *command, *options, "--json", status=status, trace=trace and not options)
        ref = report(zero, *command, *options, "--json", status=status)
        assert sites(direct) == sites(ref) and occurrences(direct) == occurrences(ref)
        assert direct == report(cli, *command, "--json", "--locked", pins, *options, status=status)
        assert direct == report(cli, *single, *options, "--json", status=status, offline=False)
        assert direct["strict"] == ("--strict" in options)
        assert direct["timeout"] == ("0" in options)
        if "5000" in options:
            assert run(cli, *command, "--locked", pins, *options, status=status) == run(
                zero, *command, "--locked", pins, *options, status=status)
    helper = project / "support/range.c100"
    # A trailing comment changes the revision but no proof row.
    # Simulate a revision collision too. The full source must still match.
    stream = cli.with_name("c100-ir")
    def frame():
        script = 'exec "$1" --prove-entry 0 0 < "$2" 3< "$3" 4< "$4"'
        return run("/bin/sh", "-c", script, "frame", stream, entry, project, cli.parent.parent)
    def text_frame():
        script = 'exec "$1" --prove-entry 0 D "$2" "$3" "$4" < "$2" 3< "$3" 4< "$4"'
        return run("/bin/sh", "-c", script, "frame", stream, entry, project, cli.parent.parent)
    before = frame()
    text_before = text_frame()
    source = entry.read_bytes()
    entry.write_bytes(source + b"// trailing edit")
    after = frame()
    text_after = text_frame()
    assert text_before.partition(b"\0")[0] == text_after.partition(b"\0")[0]
    assert text_before != text_after
    for payload in (text_before + text_after + b"\2", text_before + text_before,
                    before + before + b"\2", text_before + b"failure\n\3"):
        proc = subprocess.run([stream, "--prove-entry", "T"], input=payload,
                              capture_output=True, env=OFFLINE, timeout=10)
        assert proc.returncode == 2 and not proc.stdout
    old, new = (json.loads(frame.partition(b"\0")[0]) for frame in (before, after))
    assert old.pop("revision") != new.pop("revision") and old == new
    collision = before.partition(b"\0")[0] + b"\0" + after.partition(b"\0")[2]
    for payload in (before + collision + b"\2", before + after + b"\2",
                    before + after, before + b"{}\n\3"):
        proc = subprocess.run([stream, "--prove-entry", "J"], input=payload,
                              capture_output=True, env=OFFLINE, timeout=10)
        assert proc.returncode == 2 and not proc.stdout
    entry.write_bytes(source)
    helper.write_bytes(helper.read_bytes()+b" ")
    for tool in (cli, zero):
        stale = report(tool, *command, "--locked", pins, "--json", status=1)
        assert stale["diagnostics"][0]["code"] == "E0304" and "inventory" not in stale
    for bad in (("--root", project), ("--entry",), ("--timeout", "00"), ("--strict", "--strict"),
                ("--timeout", "0", "--timeout", "0"), ("--json",), ("--locked", pins, "--locked", pins),
                ("--certify", "main"), ("--certificate-coverage",)):
        assert not run(cli, *command, *bad, "--json", status=2)
    assert run(cli, *command, trace=trace) == run(zero, *command)
    assert run(cli, *command, "--timeout", "0") == run(zero, *command, "--timeout", "0")
    blocked = run(cli, *command, "--strict", status=1)
    assert blocked == run(zero, *command, "--strict", status=1)
    assert b"check unknown (blocked)" in blocked
    assert not run(cli, *command, "--locked", pins, status=1)
    assert run(cli, *command, "--strict", "--timeout", "0", status=1) == run(
        zero, *command, "--strict", "--timeout", "0", status=1)
    assert run(cli, "prove", ROOT/"examples/async.c100") == run(zero, "prove", ROOT/"examples/async.c100")
    # Text proofs of ordinary files do not require a main function.
    # A line break in the path must never add a row to the report.
    path = work / "no-main\nreport.c100"
    path.write_text("module helper;void f(){#check(false);}")
    rows = run(cli, "prove", path, "--strict", status=1).splitlines()
    assert len(rows) == 2 and b"no-main\\u000areport" in rows[0] and b"refuted (blocked)" in rows[0]
    path.write_text("module helper;void f(){#prove(false);}")
    assert not run(cli, "prove", path, status=1)
    std = cli.parent.parent / "std" / "math.c100"
    summary = run(cli, "prove", std, "--strict").splitlines()
    assert len(summary)>1 and summary[-1].endswith(b" proved, 0 unknown, 0 refuted")
    entry.write_text("module demo;i32 main(){#check(3+4==7);return 0;}")
    proved = report(cli, *command, "--strict", "--json")
    assert proved["proved"] and proved == report(cli, *single, "--strict", "--json", offline=False)
    for source, code in (("i32 main(){#prove(false);return 0;}", "E0701"),
                         ("i32 other(){return 1;}", "E0301"),
                         ("async i32 main(){return 1;}", "E0400")):
        entry.write_text("module demo;" + source)
        assert report(cli, *command, "--json", status=1)["diagnostics"][0]["code"] == code
        assert report(cli, *command, "--timeout", "5000", "--json", status=1)["diagnostics"][0]["code"] == code
    entry.unlink()
    assert not report(cli, *command, "--json", status=2)["ok"]
    entry.symlink_to(helper)
    assert not report(cli, *command, "--json", status=2)["ok"]


def async_entry(cli, zero, trace):
    """A task selects the checked entry, never a subset of the obligations."""
    root = work / "async proof $ project"
    root.mkdir()
    source, dep = root / "main.c100", root / "helper.c100"
    pins = work / "async locks"
    cmd = ("prove", "--project", root, "--entry")
    task = ("--async", "root_1")
    locked = ("--locked", pins)
    missing = report(cli, *cmd, *task, "--json", status=2)
    assert not missing["diagnostics"] and "inventory" not in missing
    app = """module app;
import helper;
async i32 root_1(){await yield_now(); #check(false); return helper.get();}
async u32 other(){return 8;}
async i32 arg(i32 x){return x;}
async bool flag(){return true;}
i32 plain(){return 3;}
"""
    helper = "module helper; pub i32 get(){#check(true);return 9;} pub async i32 hidden(){return 1;}"
    source.write_text(app)
    dep.write_text(helper)
    run(cli, "lock", "--project", root, "--entry", *task, "-o", pins, offline=False)
    assert report(cli, *cmd, "--json", status=1)["diagnostics"][0]["code"] == "E0301"
    single = ("prove", source, "--root", root)
    for flags in ((), ("--strict",), ("--timeout", "0"), ("--strict", "--timeout", "0"),
                  ("--timeout", "5000"), ("--timeout", "5000", "--strict")):
        status = int("--strict" in flags)
        direct = report(cli, *cmd, *task, *flags, "--json", status=status, quiet=True,
                        trace=trace and not flags)
        assert direct == report(cli, *cmd, *locked, *flags, "--json", "--async", "other",
                                status=status, quiet=True)
        ref = report(zero, *single, *flags, "--json", status=status)
        assert sites(direct) == sites(ref) and occurrences(direct) == occurrences(ref)
        for key in ("revision", "diagnostics", "strict", "timeout"):
            assert direct[key] == ref[key]
        text = run(cli, *cmd, *flags, *task, *locked, status=status)
        assert text == run(zero, *single, *flags, status=status)
        assert b"async functions" in text
    for bad in (("--async",), ("--async", ""), ("--async", "helper.hidden"), (*task, *task),
                ("--async", "1name"), (*task, "--input-hex", "ff"), (*task, "--stdin")):
        assert not run(cli, *cmd, *bad, status=2)
    assert not run(cli, "prove", "--project", root, *task, "--entry", "--json", status=2)
    assert not run(cli, "prove", "--project", root, *SCAN, *task, status=2)
    assert not run(cli, *single, *task, "--json", status=2)
    source.write_text(app + "i32 main(){return 0;}")
    for name in ("absent", "hidden", "arg", "flag", "plain"):
        rejected = report(cli, *cmd, "--async", name, "--json", *locked, status=1)
        assert rejected["diagnostics"][0]["code"] == "E0400" and "inventory" not in rejected
        assert report(cli, *cmd, "--timeout", "5000", "--async", name, *locked,
                      "--json", status=1) == rejected
        assert not run(cli, *cmd, *locked, "--async", name, status=1)
    source.write_text(app)
    dep.write_text(helper.replace("return 9", "return missing"))
    stale = report(cli, *cmd, "--json", *task, *locked, status=1)
    assert stale["diagnostics"][0]["code"] == "E0304" and "inventory" not in stale
    assert not run(cli, *cmd, *locked, *task, status=1)
    diag, = report(cli, *cmd, "--json", *task, status=1)["diagnostics"]
    assert diag["code"] == "E0301" and Path(diag["file"]) == dep
    assert dep.read_bytes()[diag["start"]:diag["end"]] == b"missing"

    # The extra field is mandatory only for task-specific selectors.
    stream = cli.with_name("c100-ir")
    script = 'exec "$@" < "$ENTRY" 3< "$ROOT" 4< "$STD"'
    for mode, fields in (("@", ()), ("P", ("",)), ("A", ("0bad",)), ("S", ("a.b",)),
                         ("(", ()), (")", ("5", "root_1")), ("h", ("R",)), ("i", ("0",)),
                         (",", ("5",)), ("-", ("5", "0bad")), ("l", ("R0", "a.b")),
                         ("m", ("-1", "root_1")), (",", ("5", "root_1", "other")),
                         ("@", ("root_1", "other")), ("0", ("root_1",)), ("D", ("root_1",))):
        proc = subprocess.run(["/bin/sh", "-c", script, "raw", stream, "--prove-entry",
                               "0", mode, source, root, cli.parent.parent, *fields],
                              env=dict(OFFLINE, ENTRY=source, ROOT=root, STD=cli.parent.parent),
                              capture_output=True, timeout=10)
        assert proc.returncode == 2 and not proc.stdout, (mode, fields, proc)


def project_certificates(cli):
    """Bind entry selection, dependency pins and evidence to one checked snapshot."""
    root = work / "signed $ project"
    root.mkdir()
    src, dep = root / "main.c100", root / "accuracy.c100"
    proofs = ROOT / "examples/numerical"
    caller = (proofs / "product_add.c100").read_text()
    helper = (proofs / "accuracy.c100").read_text()
    app = caller + "\nasync i32 job(){await yield_now(); return 1;}\n"
    dep.write_text(helper)
    src.write_text(app)
    pins, cache = work / "app pins", work / "proof cache"
    art, reference = work / "blend evidence", work / "reference"
    project = ("--project", root, "--entry")
    task = ("--async", "job")
    locked = ("--locked", pins)
    target = ("--certify", "blend", "-o", art)
    issue = ("prove", *project, *target)
    replay = ("replay-proof", *project)
    options = (*locked, *task)
    cached = (*issue, *options, "--strict", "--proof-cache", cache, "--json")
    missing = report(cli, *cached, status=2, offline=False)
    assert missing["revision"] == "r0000000000000000" and not art.exists()
    run(cli, "lock", *project, *task, "-o", pins, offline=False)
    original = report(cli, "prove", src, "--certify", "blend", "-o", reference, "--json", offline=False)
    assert report(cli, *issue, *task, "--json", offline=False) == original
    good = art.read_bytes()
    assert good == reference.read_bytes()
    assert original["dependencies"][0]["module"] == "accuracy"
    assert report(cli, *replay, "blend", art, *options, offline=False) == original
    pinned = "blend@ieee-product-add-v1"
    result = report(cli, *replay, *task, pinned, art, "--json", *locked, offline=False)
    assert result == dict(original, requiredRule="ieee-product-add-v1")
    guarded = report(cli, "check", *project, *options, "--require-cert", pinned, art, "--json", offline=False)
    assert guarded["certificate"] == "checked"
    assert not run(cli, *replay, *options, "blend@ieee-product-v1", art, status=1, offline=False)
    assert not run(cli, *replay, "catalogue", art, *task, status=1, offline=False)
    assert not run(cli, "prove", *project, "--certify", "product", "-o", art, *task,
                   status=1, offline=False)
    cold = report(cli, *cached, offline=False)
    warm = report(cli, *cached, offline=False)
    assert not cold["cacheHit"] and warm["cacheHit"] and warm["lemmaHits"] == warm["lemmas"] == 2
    assert art.read_bytes() == good
    records = {path: path.read_bytes() for path in cache.iterdir()}
    art.write_bytes(b"keep")
    # A valid warm hit cannot bypass a missing entry or an unrelated guard.
    for flags, code in (((), "E0301"), (("--async", "other"), "E0400")):
        failed = report(cli, *issue, *flags, *locked, "--proof-cache", cache, "--json", status=1, offline=False)
        assert failed["diagnostics"][0]["code"] == code
        assert not run(cli, *replay, *flags, "blend", reference, status=1, offline=False)
    src.write_text(app + "i32 unrelated(){#check(false);return 0;}")
    assert report(cli, *cached, status=1, offline=False)["diagnostics"]
    src.write_text(app)
    dep.write_text(helper + "// edit")
    assert report(cli, *cached, status=1, offline=False)["diagnostics"][0]["code"] == "E0304"
    assert not run(cli, *replay, *options, "blend", reference, status=1, offline=False)
    dep.write_text(helper.replace("1000000000)", "999999999)"))
    assert not run(cli, *replay, *task, "blend", reference, status=1, offline=False)
    assert art.read_bytes() == b"keep" and {path: path.read_bytes() for path in cache.iterdir()} == records
    dep.write_text(helper)
    src.write_text(caller + "i32 main(){return 0;}")
    assert not run(cli, *issue, *locked, offline=False)
    assert art.read_bytes() == good and report(cli, *replay, "blend", art, offline=False) == original
    art.write_bytes(good[:-1])
    assert not run(cli, *replay, *locked, "blend", art, status=1, offline=False)
    src.write_text(app)

    for bad in ((*issue, *task, "--timeout", "0"), (*issue, *task, "--timeout", "5000"),
                (*replay, *task, "blend", art, "--timeout", "5000"), (*issue, "--certify", "blend"),
                (*issue, *task, *task), (*replay, *options, pinned), (*replay, *task, pinned, art, "--strict"),
                (*replay, "blend@unknown", art), (*replay, "blend", art, "--proof-cache", cache),
                ("prove", *project, *options, "--certify", "blend", "-o", pins / "elsewhere"),
                ("prove", *project, *task, "--certify", "blend", "-o", src)):
        assert not run(cli, *bad, status=2, offline=False)
    art.unlink()
    os.link(dep, art)
    assert not run(cli, *issue, *task, status=2, offline=False)
    assert dep.read_text() == helper
    art.unlink()

    # A test-only checker adapter mutates an input after successful
    # independent replay. Neither the destination nor a success report
    # can change when a final comparison fails.
    proxy = work / "proxy" / "bin"
    proxy.mkdir(parents=True)
    for name in ("c100", "c100-plan"):
        shutil.copy2(cli.with_name(name), proxy / name)
    engine = proxy / "c100-ir"
    engine.write_text("""#!/bin/sh
set -eu
"$ENGINE" "$@"
if [ "$1" = --replay-proof-project-locked ]; then printf ' ' >>"$EDIT"; fi
""")
    engine.chmod(0o700)
    for request, changed, status in ((cached, src, 2), ((*issue, *options), pins / "main.c100.lock", 2),
                                     ((*issue, *options), dep, 1),
                                     ((*replay, *options, "blend", reference), reference, 2)):
        art.write_bytes(b"previous")
        before = changed.read_bytes()
        env = dict(os.environ, ENGINE=cli.with_name("c100-ir"), EDIT=changed)
        got = subprocess.run([proxy / "c100", *request], env=env, cwd=work, capture_output=True, timeout=15)
        assert got.returncode == status and not got.stdout, got
        assert changed.read_bytes() == before + b" " and art.read_bytes() == b"previous"
        changed.write_bytes(before)
    # A successful exit with no replay result cannot authorize publication.
    engine.write_text("""#!/bin/sh
[ "$1" != --replay-proof-project-locked ] || exit 0
exec "$ENGINE" "$@"
""")
    for request in ((*issue, *options), cached, (*replay, *options, "blend", reference)):
        got = subprocess.run([proxy / "c100", *request], env=env, cwd=work, capture_output=True, timeout=15)
        assert got.returncode == 2 and not got.stdout, got
        assert art.read_bytes() == b"previous"


def foreign_entry(cli, zero, trace):
    """A valid dependency lock cannot authorize an unmodeled foreign call."""
    root = work / "foreign entry"
    root.mkdir()
    source = root / "main.c100"
    pins = work / "ordinary locks"
    header = "module demo; "
    source.write_text(header + "i32 main(){return 0;}")
    run(zero, "lock", "--project", root, "--entry", "-o", pins)
    foreign = "#extern_c i32 step(i32 x);"
    tests = root / "tests"
    tests.mkdir()
    case = tests / "foreign.c100"
    case.write_bytes(source.read_bytes())
    suite = work / "suite locks"
    run(zero, "lock", "--project", root, "-o", suite)
    source.write_text(header + foreign + " i32 main(){return step(0);}")
    case.write_bytes(source.read_bytes())
    command = ("prove", "--project", root, "--entry", "--json")
    for lock in ((), ("--locked", pins)):
        for flags in ((), ("--strict",), ("--timeout", "0"), ("--strict", "--timeout", "0")):
            for tool in (zero, cli):
                data = report(tool, *command, *lock, *flags, status=1,
                              trace=trace and tool == cli and flags == ("--strict",))
                assert "inventory" not in data and "obligations" not in data, data
                first = data["diagnostics"][0]
                assert first["code"] == "E0600", first
                assert source.read_bytes()[first["start"]:first["end"]] == foreign.encode(), first

    for locked in (False, True):
        file_pin = ("--locked", pins / "main.c100.lock") if locked else ()
        suite_pin = ("--locked", suite) if locked else ()
        for tool in (zero, cli):
            data = report(tool, "prove", source, *SCAN, *file_pin, status=1)
            assert data["diagnostics"][0]["code"] == "E0600" and "functions" not in data
            assert not run(tool, "prove", "--project", root, *SCAN, *suite_pin, status=1)


def coverage(cli, zero, trace):
    root = work / 'suite $(touch invoked)'
    tests = root / "tests"
    tests.mkdir(parents=True)
    base = ("prove", "--project", root)
    args = (*base, *SCAN)
    pins = work / "suite pins"
    locked = (*args, "--locked", pins)
    assert not run(cli, *args, status=2)
    first = tests / 'a "$x" \\suite.c100'
    first.write_text("""module suite;import dep;import tests.shared;import std.math;
        i32 main(){#check(false);return dep.identity::<i32>(shared.one());}""")
    (tests / "shared.c100").write_text("module tests.shared; pub i32 one(){return 1;}")
    os.link(tests / "shared.c100", tests / "copy.c100")
    (root / "main.c100").write_text("invalid")
    (root / "leaf.c100").write_text("""module leaf; // π
        pub #pure u32 half(u32 x,u32 y)#requires(x<=y)
        #ensures(x<=result&&result<=y){return x+(y-x)/2;}""")
    dep = root / "dep.c100"
    dep.write_text("""module dep;import leaf;
        pub T identity<T>(T x){return x;}
        #pure u32 private(u32 x,u32 y)#requires(x<=y)
        #ensures(x<=result&&result<=y){return leaf.half(x,leaf.half(x,y));}""")
    (tests / "b.c100").write_text("module suite;import dep;u8 other(){return dep.identity::<u8>(5);}")
    (tests / "z.c100").write_text("module empty;")
    run(zero, "lock", "--project", root, "-o", pins)
    direct = report(cli, *args, trace=trace)
    assert direct == report(cli, *locked) == report(cli, *base, "--locked", pins, *reversed(SCAN))
    ref = report(zero, *locked)
    assert direct["summary"] == ref["summary"]
    assert direct["scope"] == "project-source-functions" and not direct["whole_program"] and not direct["native_code"]
    paths = [m["path"] for m in direct["modules"]]
    assert paths == [m["path"] for m in ref["modules"]] == [
        "tests/" + first.name, "dep.c100", "leaf.c100", "tests/shared.c100", "tests/b.c100", "tests/z.c100"]
    census = Counter()
    for local, hosted in zip(direct["modules"], ref["modules"]):
        section = local["coverage"]
        assert section == report(cli, "prove", root / local["path"], "--root", root, *SCAN), local["path"]
        for key in ("function", "start", "end", "certificate", "checked"):
            assert [f[key] for f in section["functions"]] == [f[key] for f in hosted["coverage"]["functions"]]
        census.update(section["summary"])
    assert direct["summary"] == dict(census, modules=len(paths))
    generic, private = direct["modules"][1]["coverage"]["functions"]
    assert generic["certificate"] == "unsupported" and private["dependencies"][0]["module"] == "leaf"
    for bad in ((), ("--json",), ("--certificate-coverage",), (*SCAN, "--entry"),
                (*SCAN, "--locked", pins, "--locked", pins), (*SCAN, "--strict"),
                (*SCAN, "--timeout", "0"), (*SCAN, "--timeout", "5000"),
                (*SCAN, "--json"), (*SCAN, "--certificate-coverage")):
        assert not run(cli, *base, *bad, status=2)
    pin = pins / "b.c100.lock"
    before = pin.read_bytes()
    pin.write_bytes(before[:-1])
    assert not run(cli, *locked, status=1)
    pin.unlink()
    assert not run(cli, *locked, status=2)
    os.mkfifo(pin)
    assert not run(cli, *locked, status=2)
    pin.unlink()
    pin.write_bytes(before)
    late = tests / "z.c100"
    for path in (dep, pin, tests / "added.c100"):
        stale_scan(cli, locked, late, path)
    assert direct == report(cli, *locked)
    late.write_text("module bad;void f(){#prove(false);}")
    assert not run(cli, *args, status=1)
    late.write_text("""module bad;
        i32 bad(i32 x,i32 a,i32 b)#requires(a<=b)#ensures(a<=result&&result<=b){
            if(x<a){return x;}if(x>b){return b;}return x;}""")
    rejected = report(cli, *args, status=1)
    assert rejected["summary"]["rejected"] == 1
    assert rejected["modules"][-1]["coverage"] == report(cli, "prove", late, *SCAN, status=1)
    name = "m" * 8192
    late.write_text("module cap; #pure u32 "+name+"(u32 x,u32 y)#requires(x<=y)"
                    "#ensures(x<=result&&result<=y){return x+(y-x)/2;}")
    failed = report(cli, *args, status=2)
    assert failed["summary"]["failed"] == 1 and failed["modules"][:-1] == direct["modules"][:-1]


def stale_scan(cli, locked, late, path):
    # Wait for the first read of a later source before changing earlier
    # inputs. A failed second pass must not publish the first report.
    with late.open("r+b") as gate:
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGIO})
        try:
            fcntl.fcntl(gate, fcntl.F_SETLEASE, fcntl.F_WRLCK)
            with subprocess.Popen([cli, *locked], env=OFFLINE, cwd=work,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
                before = path.read_bytes() if path.exists() else None
                try:
                    assert signal.sigtimedwait({signal.SIGIO}, 20) is not None
                    path.write_bytes(b"module changed;")
                    fcntl.fcntl(gate, fcntl.F_SETLEASE, fcntl.F_UNLCK)
                    out, err = proc.communicate(timeout=25)
                    assert proc.returncode == 2 and not out and b"incomplete" in err, (out[:250], err)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                    if before is None:
                        path.unlink(missing_ok=True)
                    else:
                        path.write_bytes(before)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cli", required=True, type=Path)
    parser.add_argument("--zero", required=True, type=Path)
    parser.add_argument("--trace", action="store_true")
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="proof paths ") as folder:
        work = Path(folder)
        finite_domains(opts.cli.resolve(), opts.zero.resolve(), opts.trace)
        entry_inputs(opts.cli.resolve(), opts.zero.resolve())
        zero_budget_queries(opts.cli.resolve(), opts.zero.resolve())
        positive_budget_files(opts.cli.resolve(), opts.zero.resolve(), opts.trace)
        strict_expired_files(opts.cli.resolve(), opts.zero.resolve(), opts.trace)
        entry_diagnostics(opts.cli.resolve(), opts.zero.resolve(), opts.trace)
        timed_entry(opts.cli.resolve(), opts.zero.resolve(), opts.trace)
        entry(opts.cli.resolve(), opts.zero.resolve(), opts.trace)
        async_entry(opts.cli.resolve(), opts.zero.resolve(), opts.trace)
        project_certificates(opts.cli.resolve())
        foreign_entry(opts.cli.resolve(), opts.zero.resolve(), opts.trace)
        coverage(opts.cli.resolve(), opts.zero.resolve(), opts.trace)
        assert not (work / "proof").exists() and not (work / "invoked").exists()
    print("Offline project proof inventory, coverage, locks and stale report checks passed")
