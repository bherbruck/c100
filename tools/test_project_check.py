"""Offline check-only project mode, isolated tool install and adversarial inputs."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("compiler", nargs="?", type=Path, default=ROOT / "build/c100")
parser.add_argument("--standalone", action="store_true")
opts = parser.parse_args()
CC = opts.compiler.resolve(strict=True)


def run(*args, status=0):
    env = offline
    if opts.standalone and args[0] == "lock":
        env = dict(offline, PATH=str(utilities))
    p = subprocess.run([driver, *args], env=env, cwd=work, capture_output=True,
                       text=True, timeout=30)
    assert p.returncode == status, (args, p.returncode, p.stdout, p.stderr)
    if status == 2:
        assert "Checked " not in p.stdout, p
    if not status:
        assert not p.stderr, p
    return p


def image(folder):
    return {p.relative_to(folder): p.read_bytes() if p.is_file() else None
            for p in folder.rglob("*")}


with tempfile.TemporaryDirectory(prefix="project check ") as tmp:
    work = Path(tmp)
    install = work / "toolchain"
    if opts.standalone:
        driver = install / "bin" / "c100"
        driver.parent.mkdir(parents=True)
        for name in ("c100", "c100-plan", "c100-ir"):
            shutil.copy2(CC.parent / name, driver.parent)
        shutil.copytree(CC.parent.parent / "std", install / "std")
        utilities = work / "lock tools"
        utilities.mkdir()
        for name in ("mkdir", "mktemp", "cp", "cmp", "mv", "rm"):
            (utilities / name).symlink_to(shutil.which(name))
    else:
        (install / "build").mkdir(parents=True)
        (install / "tools").mkdir()
        driver = Path(shutil.copy2(CC, install / "build/c100"))
        planner = Path(shutil.copy2(ROOT / "tools/accept.c100", install / "tools"))
        shutil.copytree(ROOT / "std", install / "std")
    sentinel = work / "invoked"
    hook = work / "clang"
    hook.write_text("#!/bin/sh\n: > invoked\nexit 2\n")
    hook.chmod(0o755)
    offline = dict(os.environ, PATH="", C100_CLANG=str(hook), TMPDIR="/unavailable")
    if opts.standalone:
        assert "check --project DIR [--entry" in run("--help").stdout
    else:
        assert "check --project DIR [--locked LOCKDIR]" in run("--help").stdout
    for project in ("project", "async_project"):
        output = run("check", "--project", ROOT / "examples" / project)
        assert "Checked 1 project root, 0 failures" in output.stdout

    root = work / "tree $(touch invoked)"
    cases = root / "tests"
    locks = work / "test pins"
    args = ("check", "--project", root.name)
    pinned = (*args, "--locked", locks.name)
    for bad in (args[:2], (*args[:2], ""), args, (*args, "--locked"), (*args, "--locked", ""),
                (*args, "--json"), (*args, "--stage", "0"), (*args, "--async", "test"),
                (*args, "--root", root), (*pinned, "--locked", locks)):
        assert not run(*bad, status=2).stdout
    cases.mkdir(parents=True)
    (cases / "nested").mkdir()
    (cases / "nested/ignored.c100").write_text("invalid")
    (cases / "manifest.json").write_text("ignored")
    (root / "unused.c100").write_text("invalid")
    shutil.copy2(hook, cases / "build.sh")
    assert "no .c100" in run(*args, status=2).stderr

    first = cases / "A 'quoted' $(touch invoked).c100"
    middle = cases / "b.c100"
    last = cases / "z.c100"
    leaf = root / "leaf.c100"
    original = "module leaf; pub i32 get(){return 42;}"
    leaf.write_text(original)
    (root / "lib.c100").write_text("module lib; import leaf; pub i32 get(){return leaf.get();}")
    last.write_text("module app; async i32 task_test(){await yield_now();return 101;}")
    middle.write_text("module app; import std.math; i32 f(){return math.clamp(42,0,10);}")
    first.write_text("module app; import lib; i32 main(){#check(false);return lib.get();}")
    inputs = [first, middle, last]
    good = [f"OK tests/{p.name}" for p in inputs] + ["Checked 3 project roots, 0 failures"]
    before = image(work)
    assert run(*args).stdout.splitlines() == good
    assert image(work) == before  # no invocation, cache or lock
    initial = [p.read_bytes() for p in inputs]

    # Compare unabridged source diagnostics with ordinary per-file checking.
    # Every source rejection must be reported, even across repeated names.
    unknown = "missing_" + "x" * 600
    leaf.write_text("module leaf; pub i32 get(){return " + unknown + ";}")
    middle.write_bytes(b"module bad;\xff")
    last.write_text("module app; #terminates i32 wrong() #ensures(result==1){return 0;}")
    rejected = run(*args, status=1)
    assert rejected.stdout == "Checked 3 project roots, 3 failures\n", rejected
    expected = ""
    for p, code in zip(inputs, ("E0301", "E0001", "E0700")):
        cmd = ("check", p.relative_to(work), "--root", root.name)
        if opts.standalone:
            diagnostic = json.loads(run(*cmd, "--json", status=1).stdout)["diagnostics"][0]
            assert diagnostic["code"] == code, diagnostic
            msg = (f'{diagnostic["file"]}: {code} at [{diagnostic["start"]},{diagnostic["end"]}) '
                   f'{diagnostic["message"]}\n')
        else:
            msg = run(*cmd, status=1).stderr
        assert code in msg, msg
        expected += msg + f"FAIL tests/{p.name}: source rejected\n"
    assert rejected.stderr == expected, rejected
    assert "leaf.c100:" in expected and unknown in expected
    for p, content in zip(inputs, initial):
        p.write_bytes(content)
    leaf.write_text(original)
    outside = work / "outside.c100"
    leaf.rename(outside)
    leaf.symlink_to(outside)
    assert "E0301" in run(*args, status=1).stderr
    leaf.unlink()
    outside.rename(leaf)
    (root / "std").mkdir()
    shadow = root / "std/math.c100"
    shadow.write_text("module std.math;")
    assert "E0302" in run(*args, status=1).stderr
    shadow.unlink()

    if not opts.standalone:
        writer = Path(shutil.copy2(ROOT / "tools/lock.c100", install / "tools"))
    run("lock", "--project", root, "-o", locks)
    (locks / "unrelated").write_text("other pins may share this directory")
    before = image(work)
    assert run(*pinned).stdout.splitlines() == good
    assert image(work) == before
    first.write_text(first.read_text().replace("false", "true"))
    assert run(*pinned).stdout.splitlines() == good
    leaf.write_text(original + " ")
    stale = run(*pinned, status=1)
    assert stale.stdout.splitlines() == [*good[1:3], "Checked 3 project roots, 1 failure"]
    assert "E0304" in stale.stderr and first.name in stale.stderr
    assert run(*args).stdout.splitlines() == good
    leaf.write_text(original)
    lock = locks / (last.name + ".lock")
    saved = lock.read_bytes()
    lock.write_bytes(saved[:-1])
    assert "E0304" in run(*pinned, status=1).stderr
    lock.unlink()
    assert not run(*pinned, status=2).stdout
    os.mkfifo(lock)
    assert not run(*pinned, status=2).stdout
    lock.unlink()
    lock.write_bytes(saved)

    # Trailing separators must not turn a final symlink into an
    # apparently safe directory while resolving the project or pins.
    for target in (root, locks):
        alias = work / "alias"
        alias.symlink_to(target)
        for suffix in ("", "/", "//"):
            name = alias.name + suffix
            bad = ("check", "--project", name) if target == root else (*args, "--locked", name)
            assert not run(*bad, status=2).stdout
        alias.unlink()
    assert run("check", "--project", root.name + "/", "--locked", locks.name + "/").stdout.splitlines() == good

    # Invalid late rows fail preflight before the first compile.
    for target in (cases, last, locks, lock):
        backup = work / "saved"
        target.rename(backup)
        target.symlink_to(backup)
        assert not run(*pinned, status=2).stdout
        target.unlink()
        backup.rename(target)
    fifo = cases / "zz.c100"
    os.mkfifo(fifo)
    assert not run(*args, status=2).stdout
    fifo.unlink()
    for name in (".c100", "z\nunsafe.c100", "π.c100"):
        malformed = cases / name
        malformed.write_bytes(initial[1])
        assert not run(*args, status=2).stdout
        malformed.unlink()
    oversized = cases / "oversized.c100"
    with oversized.open("wb") as f:
        f.truncate((4 if opts.standalone else 16) * 1024 * 1024 + 1)
    limit = "source limit 4 MiB" if opts.standalone else "source exceeds 16 MiB"
    assert limit in run(*args, status=2).stderr
    oversized.unlink()

    # A broken planner cannot skip, reorder or report success on rejection.
    if opts.standalone:
        planner = driver.with_name("c100-plan")
        # The worker also accepts the two old diagnostic-only modes.
        # A successful frame must identify its exact root and lock mode,
        # contain a complete check, and agree with the observed exit.
        worker = driver.with_name("c100-ir")
        def raw(kind, body, status):
            sample = root/"a.c100"
            if not sample.exists() or sample.read_bytes()!=body:
                sample.write_bytes(body)
            command = 'exec "$1" --check-json "$2" "$5" "$3" "$4" < "$5" 3< "$3" 4< "$4"'
            result = subprocess.run(["/bin/sh","-c",command,"raw",worker,kind,root,install,sample],
                                    env=offline,capture_output=True,timeout=5)
            assert result.returncode==status and not result.stderr,result
            return result.stdout
        valid = b"module a; i32 value(){return 42;}"
        invalid = valid.replace(b"42",b"false")
        success = raw(",",valid,0)
        failure = raw(",",invalid,1)
        assert raw(".",valid,0)==b""
        assert success==b",a.c100\1"+raw("0",valid,0)
        assert failure==b",a.c100\2"+raw(".",invalid,1)

        def verify(data,status=2,expected=b"",timeout=5,raw=False,role="C"):
            mode = ["--scan-graph",role] if raw else ["--interpret"]
            result = subprocess.run([planner,*mode],input=data,env=offline,
                                    capture_output=True,timeout=timeout)
            assert (result.returncode,result.stdout,result.stderr)==(status,expected,b""),result
        request = b"\0Q,a.c100\0"
        ok = request+success+b"\0000\0"
        bad = request+failure+b"\0001\0"
        verify(ok,0,b"ok\n")
        verify(bad,1,raw(".",invalid,1)+b"FAIL tests/a.c100: source rejected\n")
        for broken in (ok[:-1],ok+b"x",bad[:-1],ok.replace(b"a.c100",b"b.c100",1),
                       ok.replace(b",",b"-",1),request+b"\0000\0",request+success+b"\0001\0",
                       request+failure+b"\0000\0",request+success*2+b"\0000\0",
                       ok.replace(b'"ok":true',b'"ok":false'),bad.replace(b"E0400",b"T0400"),
                       bad.replace(b" at [",b" @ ["),bad.replace(b"\n",b"\nmore\n")):
            verify(broken)
        # Resolve-only probes emit an exact file identity, size and
        # modification/change times. Probe success does not establish
        # semantic validity, and cannot be replayed as a check verdict.
        def metadata(file):
            st = file.stat()
            fields = (st.st_dev, st.st_ino, st.st_size, *divmod(st.st_mtime_ns,10**9),
                      *divmod(st.st_ctime_ns,10**9))
            return "".join(f"{n % 2**32:08x}{n >> 32:08x}" for n in fields).encode()
        def frame(mode, data, status):
            return b"\0Q"+mode+b"a.c100\0"+data+b"\0"+str(status).encode()+b"\0"
        stamps = []
        for body,status in ((valid,0),(invalid,1)):
            check = raw("*",body,status)
            probe = raw("(",body,0)
            graph = json.loads(raw("0",body,status))["revision"][1:].encode()
            stamp = b"0000"+metadata(root/"a.c100")+graph
            stamps.append(stamp)
            assert probe == b"(a.c100\1"+stamp+b"\n"
            verify(frame(b"(",probe,0),0,stamp+b"\n")
            text = raw(".",body,1)+b"FAIL tests/a.c100: source rejected\n" if status else b""
            verify(frame(b"*",check,status),status,stamp+b"\n"+text)
            for data in (frame(b"*",probe,0),frame(b"(",check,status),
                         frame(b"(",probe[:-1],0),frame(b"(",probe,1),
                         frame(b"(",probe.replace(b"0000",b"0001",1),0),
                         frame(b"(",probe[:-2]+b"z\n",0),frame(b"+",check,status)):
                verify(data)
        # Check the lock descriptor independently. The same source
        # without fd 5 must never produce a usable pinned receipt.
        pin = locks/(first.name+".lock")
        command = 'exec "$1" --check-json ")" "$2" "$3" "$4" < "$2" 3< "$3" 4< "$4" 5< "$5"'
        result = subprocess.run(["/bin/sh","-c",command,"probe",worker,first,root,install,pin],
                                env=offline,capture_output=True,timeout=5)
        report = run("check",first,"--root",root,"--locked",pin,"--json")
        graph = json.loads(report.stdout)["revision"][1:].encode()
        assert result.returncode==0 and not result.stderr,result
        assert result.stdout==b")"+first.name.encode()+b"\1"+b"0000"+metadata(first)+metadata(pin)+graph+b"\n"
        command = command.removesuffix(' 5< "$5"')
        missing = subprocess.run(["/bin/sh","-c",command,"probe",worker,first,root,install],
                                 env=offline,capture_output=True,timeout=5)
        assert missing.returncode!=0 and not missing.stdout,missing

        a,b = stamps
        prefix = b"\0C*2\0"+a+b"0a.c100\0"+b+b"1b.c100\0\0"
        rows = prefix+a+b+b"\0"
        final = b"a.c100\nb.c100\n\0"
        listing = b"b.c100\0.note\0a.c100\0\0"
        def observed(name,stamp,mode=b"("):
            mark,code = (b"\1",b"0") if stamp.startswith(b"0000") else (b"\2",b"1")
            return mode+name+mark+stamp+b"\n\0/"+code+b"\0"
        pa,pb = observed(b"a.c100",a),observed(b"b.c100",b)
        probes = pa+pb+b"\0"
        wide = prefix+probes
        for first_pass in (prefix.replace(b"*",b"+",1),prefix.replace(a,a[:-1]+b"Z",1),
                           prefix.replace(b"0a.c100",b"2a.c100"),prefix.replace(b"0a.c100",b"0../a.c100"),
                           prefix.replace(b"0a.c100",b"0z.c100"),prefix.replace(b"1b.c100",b"1a.c100"),
                           b"\0C2\0000a.c100\0001b.c100\0\0"):
            verify(first_pass+a+b+b"\0"+final)
            verify(first_pass+probes+listing,raw=True)
        for changed in (prefix+b+a+b"\0",prefix+a+b"\0",rows[:-1],rows+b"\0"):
            verify(changed+final)
        for broken in (a+b+b"\0",pb+pa+b"\0",pa+b"\0",probes[:-1],probes+b"\0",
                       pa+pa+b"\0",probes.replace(b"(",b")",1),probes.replace(b"(",b"*",1),
                       probes.replace(b"b.c100",b"a.c100"),probes.replace(a,b,1),
                       probes.replace(b"\1",b"\2",1),probes.replace(b"\n",b"",1),
                       probes.replace(b"/0",b"/1",1),probes.replace(b"/0",b"/00",1),
                       probes.replace(b"/0",b"/2",1),probes.replace(b"/0",b"0",1),
                       probes.replace(b"\0/",b"/",1),probes.replace(b"\0/",b"\0\0/",1)):
            verify(prefix+broken+listing,raw=True)
        verify(wide+listing,1,b"OK tests/a.c100\nChecked 2 project roots, 1 failure\n",raw=True)
        for broken in (listing[:-1],listing+b"\0",listing.replace(b".note",b"x.c100"),
                       listing.replace(b"b.c100",b"a.c100"),listing.replace(b"a.c100",b"ab.c100"),
                       listing.replace(b"b.c100",b"b.c100.c100"),b"/0\0"+listing,
                       listing.replace(b".note",b".note/0"),final):
            verify(wide+broken,raw=True)
        verify(rows+final,1,b"OK tests/a.c100\nChecked 2 project roots, 1 failure\n")
        for listing in (final[:-1],b"a.c100\n\0",b"a.c100\nc.c100\n\0",b"b.c100\na.c100\n\0"):
            verify(rows+listing)

        # The ordinary project runner uses probes on both passes, followed
        # by its raw listing and one bounded execution verdict per root.
        def tested(data, status=2, summary=b"", timeout=5):
            verify(data,status,summary,timeout,raw=True,role="J")
        entries = b"\0J(2\0"+a+b"a.c100\0"+b+b"b.c100\0\0"
        # Authorize execution only after consuming every named probe
        # and writing the entire compact stream, including embedded NULs.
        first_row = b"a.c100\0"+pa
        last_row = b"b.c100\0"+pb
        preflight = b"\0q(2\0"+first_row+last_row+b"\0"
        verify(preflight,100,entries[5:])
        with open(os.devnull,"rb") as unwritable:
            blocked = subprocess.run([planner,"--interpret"],input=preflight,env=offline,
                                     stdout=unwritable,stderr=subprocess.PIPE,timeout=5)
            assert blocked.returncode==2 and not blocked.stderr,blocked
        for broken in (preflight[:-1],preflight+b"\0",preflight.replace(b"2",b"02",1),
                       preflight.replace(b"2",b"1",1),b"\0q(0\0\0",b"\0q(4097\0\0",
                       preflight.replace(b"q(",b"q*"),preflight.replace(b"q(",b"q)"),
                       preflight.replace(last_row,b""),preflight.replace(last_row,first_row),
                       preflight.replace(first_row+last_row,last_row+first_row),
                       preflight.replace(b"b.c100",b"bad.c100",1),
                       preflight.replace(pb,pb.replace(b"b.c100",b"a.c100")),
                       preflight.replace(pb,pb.replace(b"(",b")")),
                       preflight.replace(pb,pb.replace(b"/0",b"/1")),
                       preflight.replace(pb,pb.replace(b"/0",b"/00")),
                       preflight.replace(pb,pb.replace(b"/0",b"/100")),
                       preflight.replace(pb,pb.replace(b"\1",b"\2")),
                       preflight.replace(pb,pb+b"\0/0\0"),
                       preflight.replace(pb,pb.replace(b,b"000z"+b[4:])),
                       preflight.replace(pb,pb.replace(b,b[:-1]+b"Z"))):
            verify(broken)
        test_rows = entries+probes
        listing = b"b.c100\0.ignore\0a.c100\0\0"
        pair = test_rows+listing
        tested(pair+b"0 0 \0",0,b"2 passed, 0 failed, 0 errors\n")
        tested(pair+b"1 3 \0",1,b"0 passed, 2 failed, 0 errors\n")
        tested(pair+b"101 2 \0",2,b"0 passed, 1 failed, 1 errors\n")
        for invalid in (pair[:-1],pair+b"\0",pair.replace(b"(",b")",1),
                        pair.replace(a,b,1),entries+pb+pa+b"\0"+listing,
                        pair.replace(b".ignore",b"extra.c100"),
                        pair.replace(b"a.c100",b"bad.c100",1),
                        pair.replace(b"a.c100",b"b.c100"),wide+listing,
                        pair.replace(b"/0",b"/1",1),pair.replace(b".ignore",b"/0")):
            tested(invalid+b"0 0 \0")
        for suffix in (b"",b"0 \0",b"0 0 ",b"00 0 \0",b"0 0 1 \0",b"0 256 \0",b"0 0 \0+"):
            tested(pair+suffix)
        stale = b"0304"+a[4:]
        unresolved = entries.replace(a,stale)+observed(b"a.c100",stale)+pb+b"\0"+listing
        stale_probe = observed(b"a.c100",stale)
        verify(preflight.replace(pa,stale_probe),100,entries[5:].replace(a,stale))
        verify(preflight.replace(pa,stale_probe.replace(b"/1",b"/0")))
        verify(preflight.replace(pa,stale_probe.replace(b"\2",b"\1")))
        tested(unresolved.replace(b"/1",b"/0",1)+b"1 0 \0")
        tested(unresolved.replace(b"\2",b"\1",1)+b"1 0 \0")
        tested(unresolved+b"0 0 \0")
        tested(unresolved+b"1 0 \0",1,b"1 passed, 1 failed, 0 errors\n")
        verify(pair+b"0 0 \0",raw=True)

        # The maximum count with full-width names and pinned records
        # must still fit the planner's 4 MiB input without truncation.
        roots = [f"{i:04}".encode()+b"x"*246+b".c100" for i in range(4096)]
        record = b"0"*244
        reports = b"".join(record+b"0"+name+b"\0" for name in roots)
        batch = b"\0C+4096\0"+reports+b"\0"+record*4096+b"\0"+b"\n".join(roots)+b"\n\0"
        summary = b"".join(b"OK tests/"+name+b"\n" for name in roots)
        verify(batch,0,summary+b"Checked 4096 project roots, 0 failures\n",timeout=30)

        # The wide channel must also accept a full 4 MiB listing with
        # ignored non-test entries after two full-width snapshot passes.
        raw = b"\0".join(reversed(roots))+b"\0"+b"".join(
            f"{i:05}".encode()+b"x"*250+b"\0" for i in range(12288))
        final_probes = b"".join(observed(name,record,b")") for name in roots)
        rows = b"\0C+4096\0"+reports+b"\0"+final_probes+b"\0"
        assert len(raw)==4194304
        verify(rows+raw[:-2]+b"\0\0",0,summary+b"Checked 4096 project roots, 0 failures\n",
               timeout=30,raw=True)
        verify(rows+raw+b"\0",timeout=30,raw=True)
        tests = b"".join(record+name+b"\0" for name in roots)
        preflight = b"\0q)4096\0"+b"".join(
            name+b"\0"+observed(name,record,b")") for name in roots)+b"\0"
        verify(preflight,100,tests+b"\0",timeout=30)
        verify(preflight[:-1],timeout=30)
        tests = b"\0J)4096\0"+tests+b"\0"+final_probes+b"\0"
        tested(tests+raw[:-2]+b"\0\0"+b"255 "*4096+b"\0",2,
               b"0 passed, 0 failed, 4096 errors\n",timeout=30)

        # A late compiler failure or change to the inventory must not
        # display a successful prefix, even when the first roots passed.
        real = worker.with_suffix(".real")
        worker.rename(real)
        late = cases/"late.c100"
        try:
            worker.write_text(r"""#!/bin/sh
set -eu
real=${0%/*}/c100-ir.real
if [ "${3##*/}" != z.c100 ]; then exec "$real" "$@"; fi
case "$2" in
    '('|')')
        case $FAULT in
            noprobe) exit 0 ;;
            mismatch) "$real" "$@"; exit 1 ;;
            forge) "$real" "$@"; printf '\000/0\000\000.note'; exit 1 ;;
            swap_probe) exec "$real" "$1" "$2" "wrong.c100" "$4" "$5" ;;
        esac
        exec "$real" "$@" ;;
esac
case $FAULT in
    silent) exit 0 ;;
    swap) exec "$real" "$1" "$2" "wrong.c100" "$4" "$5" ;;
esac
"$real" "$@"
case $FAULT in
    append) printf '\000' ;;
    add) printf 'module late;' > "$LATE" ;;
    edit) printf '%s' "$REPLACEMENT" > "$FILE" ;;
    identical) "$MOVE" "$FILE" "$OLD"; "$COPY" -p "$OLD" "$FILE" ;;
    replace) "$MOVE" "$DIR" "$OLD"; "$COPY" -a "$OLD" "$DIR" ;;
esac
""")
            worker.chmod(0o700)
            for fault in ("silent","swap","append","noprobe","swap_probe","mismatch","forge","add"):
                offline.update(FAULT=fault,LATE=str(late))
                assert not run(*args,status=2).stdout
            assert late.exists()
            late.unlink()
            for directory in (cases,locks):
                saved_dir = work/"saved dir"
                offline.update(FAULT="replace",MOVE=shutil.which("mv"),COPY=shutil.which("cp"),
                               DIR=str(directory),OLD=str(saved_dir))
                assert not run(*pinned,status=2).stdout
                assert saved_dir.exists()
                shutil.rmtree(directory)
                saved_dir.rename(directory)

            # Mutate an already visited file after the final check. An
            # unchanged verdict cannot stand in for an unchanged input.
            first_pin = locks/(first.name+".lock")
            for target,cmd in ((first,args),(first,pinned),(leaf,args),(first_pin,pinned)):
                old = target.read_text()
                replacement = old.replace("lib.get()","lib.get()+0").replace("42","43")
                assert replacement!=old
                offline.update(FAULT="edit",FILE=str(target),REPLACEMENT=replacement)
                assert not run(*cmd,status=2).stdout
                assert target.read_text()==replacement
                target.write_text(old)
            # A second stale pin still rejects with the same E0304.
            old_pin = first_pin.read_bytes()
            first_pin.write_bytes(b"bad-a")
            offline.update(FAULT="edit",FILE=str(first_pin),REPLACEMENT="bad-b")
            assert "E0304" in run(*pinned,status=2).stderr
            first_pin.write_bytes(old_pin)
            # A rejected imported graph may have the same diagnostic
            # after an edit, yet its source revision must still match.
            leaf.write_text(original.replace("42","xx"))
            offline.update(FAULT="edit",FILE=str(leaf),REPLACEMENT=leaf.read_text()+" ")
            assert "E0301" in run(*args,status=2).stderr
            leaf.write_text(original)
            for target in (first,first_pin):
                old_file = work/"saved file"
                offline.update(FAULT="identical",FILE=str(target),OLD=str(old_file))
                assert not run(*pinned,status=2).stdout
                assert target.read_bytes()==old_file.read_bytes()
                old_file.unlink()
        finally:
            real.replace(worker)
        assert run(*pinned).stdout.splitlines()==good
        driver.with_name("c100-ir").unlink()
        assert not run(*args, status=2).stdout
    else:
        source = planner.read_text()
        for replacement in ("0", "io_check(id + 1)"):
            planner.write_text(source.replace("auto status = io_check(id);",
                                              f"auto status = {replacement};"))
            assert not run(*args, status=2).stdout
        leaf.write_text(original + " ")
        planner.write_text(source.replace("return verdict;", "return 0;"))
        assert "E0304" in run(*pinned, status=2).stderr
        planner.write_text(source)
        leaf.write_text(original)
        writer.unlink()
        assert not run(*pinned, status=2).stdout
        assert run(*args).stdout.splitlines() == good
    assert not sentinel.exists()

print("Offline project checks, full diagnostics, import boundaries, locks and planner guards passed")
