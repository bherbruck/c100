"""Compare direct campaigns with stage zero and independently replay failures."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def campaigns(cli, zero):
    def run(*args, status=0, native=False):
        env = dict(os.environ)
        if not native:
            env.update(PATH="", CC="/missing", C100_LLC="/missing", C100_LD="/missing")
        r = subprocess.run(args, capture_output=True, timeout=30, env=env)
        assert r.returncode == status, (args, r.returncode, r.stdout[:512], r.stderr[:512])
        if status == 2:
            assert not r.stdout
        return r

    # A name can contain a newline. Only checked fields may travel back
    # through a shell variable, with a terminator after the last row.
    def snapshot(frame, expected=None):
        r = subprocess.run([cli.with_name("c100-plan"), "--interpret"],
                           input=frame, env={"PATH": ""}, capture_output=True, timeout=5)
        assert (r.returncode, r.stdout, r.stderr) == (
            2 if expected is None else 0, expected or b"", b""), (frame[:80], r)

    names = [b"cli", b"plan", b"engine", b"$ a\nb"]
    stamp = b"9 11 81ed 1 256 -2.123456789 4.123456789\n"
    labels = b"".join(x+b"\0" for x in names)
    facts = b"".join(x+b"\0"+stamp for x in names)
    saved_facts = stamp*4+b"+"
    packet = b"\0zC4\0\0"+labels+facts+b"+"
    snapshot(packet, saved_facts)
    check = b"\0zC4\0"+saved_facts+b"\0"+labels+facts+b"+"
    snapshot(check, b"+")
    witness = b"\0zW1\0\0case\0case\0"+stamp+b"+"
    snapshot(witness, stamp+b"+")
    for bad in (packet[:-1], packet+b"\0", packet.replace(b"C4",b"C3"),
                packet.replace(b"C4",b"C04"), packet.replace(b"C4",b"W4"),
                packet.replace(b"cli", b"bad", 1), packet.replace(b"81ed", b"a1ff"),
                packet.replace(b"256", b"0"), packet.replace(b".123456789", b".12345678"),
                packet.replace(b"11", b"0", 1), packet.replace(b" 1 ", b" 0 ", 1),
                packet.replace(stamp, b"", 1), packet.replace(stamp, stamp*2, 1),
                check.replace(b"9 11", b"9 12", 1), check.replace(b"+", b"", 1),
                check.replace(b"4.123456789", b"4.123456788", 1),
                witness.replace(b"W1", b"C1"), witness.replace(b"case", b"", 1)):
        snapshot(bad)

    for src, result in (("midpoint", 0), ("faulty_midpoint", 1)):
        path = ROOT/"examples"/(src+".c100")
        for seed in (0, 84, 2**64-1):
            args = ("fuzz", path, "midpoint", "--seed", str(seed), "--runs", "1000", "--json")
            direct = run(cli, *args, status=result).stdout
            assert direct == run(cli, *args, status=result).stdout
            report = json.loads(direct)
            ref = json.loads(run(zero, *args, status=result).stdout)
            for key in ("ok", "status", "accepted", "rejected", "reductions"):
                assert report[key] == ref[key], (key, report, ref)
            if not result:
                assert report["accepted"] + report["rejected"] == 1000
                continue
            witness = report["witness"]
            for key in ("args", "trap", "origin", "start", "end"):
                assert witness[key] == ref["witness"][key], (key, report, ref)
            replay = run(cli, "eval", path, "midpoint", *map(str, witness["args"]), status=101)
            assert replay.stderr.decode() == "{trap} at [{start},{end})\n".format(**witness)

    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        path = folder/"program $ input.c100"

        def test(code, *flags, status=0, cmd="fuzz"):
            path.write_text("module sample;\n"+code)
            r = run(cli, cmd, path, "target", *flags, status=status)
            if status != 2:
                return json.loads(r.stdout)

        scalars = "#pure bool target(i8 a,u8 b){return a<0 || b>10;}"
        all_pairs = test(scalars, cmd="exhaustive")
        assert all_pairs["accepted"] == all_pairs["domain"] == 65536 and all_pairs["status"] == "proved"
        no = "#pure bool target(bool x) #requires(x && !x){return x;}"
        assert test(no, status=1)["status"] == "vacuous"
        assert test(no, cmd="exhaustive", status=1)["status"] == "infeasible"
        unsaved = folder/"vacuous.json"
        empty = run(cli,"fuzz",path,"target","--save",unsaved,native=True,status=1)
        assert json.loads(empty.stdout)["status"] == "vacuous" and not unsaved.exists()
        require = "#pure u8 small(u8 a) #requires(a>0){return a;} #pure u8 target(u8 x){return small(x);}"
        report = test(require, status=1)
        assert report["witness"]["trap"] == "T0004" and report["accepted"] == 1
        failed = test("#pure bool target(bool b){#check(!b);return b;}", cmd="exhaustive", status=1)
        assert failed["status"] == "refuted" and failed["witness"]["args"] == [True]
        assert test(scalars, "--fuel", "1", status=1)["status"] == "limit"
        assert test(scalars, "--fuel", "1", cmd="exhaustive", status=1)["status"] == "unknown"
        assert test("#pure i32 target(){return 1;}", cmd="exhaustive")["domain"] == 1
        assert test("#pure bool target(i64 x,u64 y){return x>=0 && y>1;}")["accepted"] == 1000
        pair = test("#pure void target(bool x,i8 y){#check(!x || y>=0);}", status=1, cmd="exhaustive")
        assert pair["witness"]["args"] == [True, -128] and pair["accepted"] == 258
        for flags in (("--fuel","0"), ("--runs","0001"), ("--runs","1000001"),
                      ("--seed","18446744073709551616"), ("--runs","1","--runs","2"),
                      ("--json","--json"), ("--seed","-1"), ("--fuel","100000001")):
            test(scalars, *flags, status=2)
        test("#pure i32 target(i32 a){return a;}", cmd="exhaustive", status=2)
        test("i32 target(){return 4;}", status=2)
        test("#pure f32 target(f32 a){return a;}", status=2)
        test("async i32 target(){return 4;}", status=2)

        imported = folder/"lib.c100"
        imported.write_text("module lib; pub #pure i32 divide(i32 d){return 42/d;}")
        path.write_text("module m;import lib; #pure i32 target(i32 d){return lib.divide(d);} i32 main(){return 0;}")
        lock = folder/"fuzz.lock"
        run(cli,"lock",path,"-o",lock,native=True)
        args = ("fuzz",path,"target","--root",folder,"--locked",lock)
        report = json.loads(run(cli,*args,status=1).stdout)
        assert report["witness"]["origin"] == "lib"
        assert report["witness"]["start"] == imported.read_text().index("42/d")
        # A file case is positional. Both drivers accept either order of
        # graph options immediately after the function or case. Keep the
        # entry outside its import root and use each VM's own case format.
        outside = folder/"entry files"
        outside.mkdir()
        source = outside/"demo.c100"
        source.write_bytes(path.read_bytes())
        rooted = ("--root", folder)
        pinned = ("--locked", lock)
        invalid = folder/"broken.json"
        invalid.write_bytes(b"[]")
        missing = folder/"missing.json"
        for index, driver in enumerate((zero, cli)):
            case = folder/f"case $ {index}.json"
            target = (driver, "fuzz", source, "target")
            replay_file = (driver, "replay", source, case)
            run(*target, *rooted, *pinned, "--save", case, "--runs", "4", status=1, native=True)
            original = case.read_bytes()
            for graph in (rooted, pinned+rooted, rooted+pinned):
                assert json.loads(run(*replay_file, *graph, native=True).stdout)["reproduced"]
            trial = run(*target, *pinned, *rooted, "--from", case, "--runs", "1", status=1, native=True)
            assert json.loads(trial.stdout)["witness"]["trap"] == "T0002"
            # A stale lock is a source error even with an unreadable or
            # malformed witness. Invalid options still take precedence.
            before = imported.read_bytes()
            imported.write_bytes(before + b" ")
            for prior_case in (case, invalid, missing):
                for command in ((driver, "replay", source, prior_case, *rooted, *pinned),
                                (*target, *rooted, *pinned, "--from", prior_case)):
                    stale = run(*command, status=1, native=True)
                    assert b"E0304" in stale.stderr and not stale.stdout
            for bad in (("--runs", "0"), ("--seed", "18446744073709551616"),
                        ("--fuel", "100000001"), rooted, pinned):
                run(*target, *rooted, *pinned, "--from", case, *bad, status=2, native=True)
            for bad in (("--runs", "1"), ("--from", case), rooted, pinned):
                run(*replay_file, *rooted, *pinned, *bad, status=2, native=True)
            imported.write_bytes(before)
            run(driver, "replay", source, invalid, *pinned, *rooted, status=2, native=True)
            assert case.read_bytes() == original
            assert json.loads(run(*replay_file, *rooted, *pinned, native=True).stdout)["reproduced"]
        file_case = case
        # Resolve only main.c100. Never run its trapping entry, hooks or
        # malformed tests. Pin validation must precede the first trial.
        entry = folder/"main.c100"
        entry.write_text(path.read_text().replace("return 0;", "return 1/0;") +
                         "#pure i32 probe(u8 n){return lib.divide(cast<i32>(n));}" +
                         "#pure bool blocked(bool b) #requires(b && !b){return b;}")
        tests = folder/"tests"
        tests.mkdir()
        (tests/"bad.c100").write_text("invalid")
        pins = folder/"campaign pins"
        run(cli,"lock","--project",folder,"--entry","-o",pins,native=True)
        project = ("fuzz","--project",folder,"target","--runs","1000","--seed","84","--json")
        locked = (*project,"--locked",pins)
        direct = run(cli,*locked,status=1,native=True).stdout
        assert direct == run(cli,*project,status=1,native=True).stdout
        ref = json.loads(run(zero,*locked,status=1).stdout)
        for key in ("args","origin","start","end","trap"):
            assert json.loads(direct)["witness"][key] == ref["witness"][key]
        run(cli,*project,"--root",folder,status=2)
        run(cli,*project,"--locked",lock,status=2)
        # Compare every field with file enumeration, then independently
        # check the finite verdict and the failing imported instruction.
        enumeration = ("exhaustive", "--project", folder)
        probe = (*enumeration, "probe", "--locked", pins)
        failure = run(cli, *probe, "--json", status=1, native=True).stdout
        assert failure == run(cli, *enumeration, "probe", status=1, native=True).stdout
        assert failure == run(cli, "exhaustive", entry, "probe", status=1).stdout
        case = json.loads(failure)
        reference = json.loads(run(zero, "prove", entry, "--exhaustive", "probe", "--json",
                                   "--locked", pins/"main.c100.lock").stdout)
        for key in ("backend", "status", "domain", "accepted", "rejected"):
            assert case[key] == reference[key], (key, case, reference)
        for key in ("args", "origin", "start", "end", "trap"):
            assert case["witness"][key] == reference["witness"][key]
        assert case["status"] == "refuted" and case["witness"]["origin"] == "lib"
        empty = run(cli, *enumeration, "blocked", status=1, native=True)
        assert json.loads(empty.stdout)["status"] == "infeasible"
        starved = run(cli, *probe, "--fuel", "1", status=1, native=True)
        assert json.loads(starved.stdout)["status"] == "unknown"
        for flag, value in (("--runs", "1"), ("--seed", "1"), ("--save", missing),
                            ("--from", invalid), ("--root", folder), ("--fuel", "0"),
                            ("--locked", pins)):
            run(cli, *probe, flag, value, status=2, native=True)
        assert not missing.exists()
        run(cli, *enumeration, "target", status=2, native=True)
        # A project failure can be replayed against the exact root file.
        # Saving is exclusive even on filesystems where rename replaces.
        saved = folder/"case $ space.json"
        prior = folder/"again.json"
        assert run(cli,*locked,"--save",saved,status=1,native=True).stdout == direct
        raw = saved.read_bytes()
        data = json.loads(raw)
        assert data[:3] == ["direct-vm-1","target",100000] and data[-1] == 0
        replay = ("replay","--project",folder,saved,"--locked",pins)
        for opts in (replay, ("replay",entry,saved,"--locked",pins/"main.c100.lock")):
            assert json.loads(run(cli,*opts,native=True).stdout)["reproduced"]
        single = ("fuzz",entry,"target","--runs","1","--from",saved)
        resumed = run(cli,*single,"--save",prior,status=1,native=True)
        assert json.loads(resumed.stdout)["witness"] == json.loads(direct)["witness"]
        assert prior.read_bytes() == raw
        for options in ((*locked,"--save",saved), (*locked,"--save",pins/"case"),
                        (*locked,"--from",saved,"--from",prior),
                        (*replay,"--runs","2"), (*replay,"--fuel","12"),
                        (*replay,"--save",folder/"other"), ("fuzz",entry,"main","--from",saved)):
            run(cli,*options,status=2,native=True)
        assert saved.read_bytes() == raw and not (pins/"case").exists()
        # Reject a malformed, foreign, out-of-range or stale witness.
        # A well-formed case with a different outcome is a mismatch.
        def encoded(values):
            return json.dumps(values,separators=(",",":")).encode()+b"\n"

        for bad in (raw[:-1], raw+b"\n", raw.replace(b",100000,",b",0100000,"),
                    b"check\0file\0\0", raw.replace(b"target",b"target; false"),
                    raw.replace(b"direct-vm-1",b"direct-vm-2"), bytes(65536),
                    encoded(data[:-1]),encoded(data+[0]),encoded(data[:-1]+[2**32]),
                    encoded(data[:3]+[2**64]+data[4:]),encoded(data[:3]+[0]+data[4:])):
            saved.write_bytes(bad)
            run(cli,*replay,status=2,native=True)
        for mismatch in (data[:-1]+[1],data[:4]+[1]+data[5:],data[:5]+[0,1]+data[7:]):
            saved.write_bytes(encoded(mismatch))
            assert not json.loads(run(cli,*replay,status=1,native=True).stdout)["reproduced"]
        saved.write_bytes(raw)
        entry.write_bytes(entry.read_bytes()+b" ")
        run(cli,*replay,status=2,native=True)
        entry.write_bytes(entry.read_bytes()[:-1])
        prior.unlink()
        prior.symlink_to(saved)
        run(cli,"replay",entry,prior,status=2,native=True)
        run(cli,*locked,"--save",prior,status=2,native=True)
        prior.unlink()
        # Check the complete saved-case and report transaction. Use the real
        # VM's imported trap, including different graph and local ranges.
        graph = run(cli, "check", entry, "--json").stdout
        assert int(json.loads(graph)["revision"][1:], 16) == data[3]
        header = b"\0F1target\0001000\00084\000100000\0001" + graph + b"\0\0"
        def validate(payload, accepted=False, prefix=header):
            result = subprocess.run([cli.with_name("c100-plan"), "--interpret"],
                                    input=prefix+payload, env={"PATH":""},
                                    capture_output=True, timeout=10)
            assert result.returncode == (0 if accepted else 2), (prefix, payload, result)
            assert not result.stderr and result.stdout == (payload if accepted else b"")

        validate(raw+direct, True)
        for broken in (raw, raw+direct[:-1], raw+direct+direct, raw+direct+b"\0",
                       raw+b"{}\n", b"-\n"+direct, b"-\n{}\n", raw[:-1]+direct,
                       raw.replace(b"target", b"tar\0get")+direct):
            validate(broken)
        for idx, value in enumerate(("other", "wrong", 99, data[3]^1, 14, data[5]+1,
                                     data[6]-1, 1)):
            edited = data.copy()
            assert edited[idx] != value
            edited[idx] = value
            validate(encoded(edited)+direct)
        for key, value in (("ok",True), ("seed",85), ("function","other"),
                           ("fuel",10), ("status","passed"), ("accepted",0),
                           ("rejected",1000), ("coverage",2**64), ("reductions",65),
                           ("witness",None), ("extra",0)):
            validate(raw+encoded(dict(json.loads(direct), **{key:value})))
        for key, value in (("trap","T0014"), ("args",[1]), ("args",[]),
                           ("origin","bad..name"), ("start",0), ("end",0)):
            edited = json.loads(direct)
            edited["witness"][key] = value
            validate(raw+encoded(edited))
        for invalid in (header.replace(b"F1",b"F0"), header.replace(b"84",b"084"),
                        header.replace(b"target",b"other"), header.replace(b"84",b"85")):
            validate(raw+direct, prefix=invalid)
        # Check narrow negative integers and a full-width seed and budget.
        mixed = [-(2**(n-1)) for n in (8,16,32,64)] + [True,False,2**64-1]
        edited = json.loads(direct)
        edited.update(seed=2**64-1, fuel=10**8)
        edited["witness"]["args"] = mixed
        row = data[:7] + list(map(abs,mixed[:4])) + [1,0,2**64-1]
        row[2] = edited["fuel"]
        wide = b"\0F1target\0001000\00018446744073709551615\000100000000\0001" + graph + b"\0\0"
        validate(encoded(row)+encoded(edited), True, wide)
        for i in range(len(mixed)):
            bad = row.copy()
            bad[7+i] -= 1 if bad[7+i] else -1
            validate(encoded(bad)+encoded(edited), prefix=wide)

        # --from uses the selected campaign budget. Replay derives a
        # single trial from the saved budget. A case never supplies flags.
        def words(request, expected=None):
            p = subprocess.run([cli.with_name("c100-plan"), "--editor-symbols"],
                               input=request, env={"PATH":""}, capture_output=True, timeout=10)
            assert p.returncode == (2 if expected is None else 0), p
            assert not p.stderr and p.stdout == (expected or b""), p

        case_args = b" ".join(str(value).encode() for value in data[3:])
        resume = b"\0F\0target\0001234\00087\0"
        words(b"\0R\0" + raw, b"4 1 100000 target " + case_args)
        words(resume + raw, b"3 1234 87 target " + case_args)
        for invalid in (b"\0X\0", resume.replace(b"target", b"other"),
                        resume.replace(b"1234", b"0"), resume.replace(b"87", b"087")):
            words(invalid + raw)
        for invalid in (raw + b"\0", raw * 2, raw[:-1], encoded(data[:5]+[2,1]+data[7:]),
                        encoded(data[:5]+[0,2147483648]+data[7:])):
            words(b"\0R\0" + invalid)
            words(resume + invalid)

        # A replay is bound to this case, graph, budget and worker status.
        replay_header = b"\0F0target\0001\0001\000100000\0004" + graph + b"\0" + raw + b"\0"
        receipt = run(cli, *replay, native=True).stdout
        stale_row = data.copy()
        stale_row[3] ^= 1
        def replay_plan(prefix, body, accept=False):
            p = subprocess.run([cli.with_name("c100-plan"), "--interpret"], input=prefix+body,
                               env={"PATH":""}, capture_output=True, timeout=10)
            assert p.returncode == (0 if accept else 2), p
            assert not p.stderr and p.stdout == (b"-\n"+body if accept else b""), p

        replay_plan(replay_header, receipt, True)
        replay_plan(replay_header.replace(b"F0", b"F1"), receipt.replace(b"true", b"false"), True)
        for bad in (replay_header.replace(b"F0", b"F1"), replay_header.replace(b"target", b"other", 1),
                    replay_header.replace(b"100000", b"1", 1), replay_header.replace(raw, b""),
                    replay_header.replace(raw, encoded(stale_row)), replay_header.replace(graph, b""),
                    replay_header.replace(b"\0001\0001", b"\0002\0001", 1)):
            replay_plan(bad, receipt)
        for bad in (receipt[:-1], receipt*2, receipt+b"\0", receipt.replace(b"true", b"false"),
                    receipt.replace(b"direct-vm-1", b"direct-vm-2"), direct):
            replay_plan(replay_header, bad)
        resumed_header = header.replace(b"\0001"+graph+b"\0\0", b"\0003"+graph+b"\0"+raw+b"\0")
        validate(raw+direct, True, resumed_header)
        validate(raw+direct, prefix=resumed_header.replace(raw, encoded(stale_row)))

        front = folder/"test driver"
        front.mkdir()
        shutil.copy2(cli,front/"c100")
        shutil.copy2(cli.with_name("c100-plan"),front/"c100-plan")
        adapter = front/"c100-ir"
        # Replace only the campaign producer. The real graph and lock
        # checks must still succeed before the malformed report is seen.
        stream = front/"output"
        adapter.write_text("""#!/bin/sh
if [ "$1" = --eval-project-locked ]; then
    cat "$BROKEN"
    cat "$BROKEN.err" >&2
    exit "${RESULT:-1}"
fi
exec "$REAL" "$@"
""")
        adapter.chmod(0o700)
        env = dict(os.environ, REAL=str(cli.with_name("c100-ir")), BROKEN=str(stream))
        # A source rejection has a bounded, distinct channel. Do not
        # echo unchecked bytes or publish a case from either stream.
        error = front/"output.err"
        diagnostic = b"E0301 at [3,9)\n"
        for request in ((*locked, "--save", prior), ("replay", entry, saved)):
            for rc, out, err in (
                    (1, b"", diagnostic), (0, b"", diagnostic),
                    (1, b"", b"untrusted message\n"), (1, raw+direct, diagnostic),
                    (1, b"", diagnostic*2), (1, b"", b"E0301 at [3,9)\r\n"),
                    (1, b"", diagnostic+b"\0"), (1, b"", diagnostic[:-1]),
                    (1, b"", b"E0301 at [9,3)\n"), (1, b"", b"x"*4097),
                    (1, b"", b"E0301 at [0,4194305)\n"), (2, b"", diagnostic)):
                stream.write_bytes(out)
                error.write_bytes(err)
                result = subprocess.run([front/"c100", *request], capture_output=True,
                                        env=dict(env, RESULT=str(rc)), timeout=30)
                assert not result.stdout and not prior.exists() and saved.read_bytes() == raw
                if rc == 1 and not out and err == diagnostic:
                    assert result.returncode == 1 and result.stderr == diagnostic, result
                else:
                    assert result.returncode == 2 and err not in result.stderr, result
        error.write_bytes(b"")
        for options in (locked, ("fuzz",entry,"target","--seed","84")):
            for payload in (raw+direct[:-2], raw.replace(b"target", b"other")+direct,
                            raw.replace(b"target", b"tar\0get")+direct):
                stream.write_bytes(payload)
                rejected = subprocess.run([front/"c100",*options,"--save",prior],
                                          capture_output=True, env=env, timeout=30)
                assert rejected.returncode == 2 and not rejected.stdout, rejected
                assert b"invalid campaign report" in rejected.stderr and not prior.exists(), rejected
                assert saved.read_bytes() == raw

        # A zero exit is insufficient for replay. All private fuzz runs
        # require a valid pair, even without --save.
        for request in (replay, ("replay", entry, saved), single, locked):
            for rc, payload in ((0, b"{}\n"), (1, b""), (1, receipt), (0, receipt * 2), (1, raw+direct+b"\0")):
                stream.write_bytes(payload)
                rejected = subprocess.run([front/"c100", *request], capture_output=True,
                                          env=dict(env, RESULT=str(rc)), timeout=30)
                assert rejected.returncode == 2 and not rejected.stdout, rejected
                assert saved.read_bytes() == raw and not prior.exists()

        # No output before both graph observations and the terminal marker.
        packet = b"\0".join((b"", b"f1target", b"1000", b"84", b"100000", graph, b"0",
                             raw+direct, b"10", graph, b"0", b"+"))
        for frame in (packet, packet[:-1], packet+b"x", packet.replace(graph, b"{}\n"),
                      packet.replace(graph, b"", 1), packet.replace(b"\00010\0", b"\00011\0"),
                      packet.replace(b"\0000\0+", b"\0001\0+"), packet.replace(raw, encoded(stale_row))):
            p = subprocess.run([cli.with_name("c100-plan"), "--interpret"], input=frame,
                               env={"PATH":""}, capture_output=True, timeout=10)
            assert p.returncode == (1 if frame == packet else 2) and not p.stderr, p
            assert p.stdout == (direct if frame == packet else b""), p

        # Plain commands have no scratch directory and no file tools.
        # Feed exact worker replies and mutations to the real adapter.
        adapter.write_text("""#!/bin/sh
case "$1" in
    --eval-project|--eval-project-locked)
        "$PRINT" "$BROKEN"
        case "$NOISE" in
            nul) printf '\\000' >&2 ;;
            newline) printf '\\n' >&2 ;;
            error) printf 'unexpected\\n' >&2 ;;
        esac
        exit "$RESULT" ;;
esac
exec "$REAL" "$@"
""")
        adapter.chmod(0o700)

        def deliver(options, body, rc, expected=None, *, noise="", project=False):
            stream.write_bytes(body)
            settings = dict(env, NOISE=noise, RESULT=str(rc), PRINT=shutil.which("cat"))
            if not project:
                settings.update(PATH="", TMPDIR="/unavailable")
            p = subprocess.run([front/"c100", *options], capture_output=True, env=settings, timeout=30)
            assert p.returncode == (rc if expected else 2) and p.stdout == (expected or b""), p

        plain = ("fuzz", entry, "target", "--seed", "84")
        all_inputs = ("exhaustive", entry, "probe")
        deliver(plain, raw+direct, 1, direct)
        deliver(all_inputs, failure, 1, failure)
        deliver(probe, failure, 1, failure, project=True)
        for options, worker in ((plain, raw+direct), (all_inputs, failure)):
            deliver(options, worker, 0)
            for noise in ("nul", "newline", "error"):
                deliver(options, worker, 1, noise=noise)
                # Noise alone cannot turn a missing report into a
                # valid source diagnostic, even on a nonzero exit.
                deliver(options, b"", 1, noise=noise)
            for broken in (b"", b"{}\n", worker[:-1], worker+b"\0", worker*2):
                deliver(options, broken, 1)
        deliver(plain, encoded(stale_row)+direct, 1)
        deliver(plain, direct, 1)
        deliver(probe, failure+b"\0", 1, project=True)
        for field, bad in (("domain", 3), ("fuel", 1), ("ok", True), ("function", "other"),
                           ("accepted", 257), ("rejected", 1), ("status", "unknown"),
                           ("reductions", 1), ("coverage", 2**64), ("witness", None)):
            deliver(all_inputs, encoded(dict(json.loads(failure), **{field: bad})), 1)
        for field, bad in (("trap", "T0011"), ("args", [1]), ("args", []),
                           ("origin", "bad..module"), ("end", 0)):
            edited = json.loads(failure)
            edited["witness"][field] = bad
            deliver(all_inputs, encoded(edited), 1)

        # Replace a file after the real evaluation. Even byte-identical
        # replacements must invalidate private trials.
        adapter.write_text("""#!/bin/sh
"$REAL" "$@"
rc=$?
if [ "$1" = --eval-project-locked ]; then
    cp -- "$CHANGE" "$CHANGE.next" && mv -- "$CHANGE.next" "$CHANGE" || exit 2
fi
exit "$rc"
""")
        adapter.chmod(0o700)
        for src, opts in ((source, ("fuzz", source, "target", *rooted, *pinned, "--save", prior)),
                          (lock, ("fuzz", source, "target", *rooted, *pinned, "--save", prior)),
                          (file_case, ("replay", source, file_case, *rooted, *pinned))):
            old = src.stat().st_ino
            data = src.read_bytes()
            env = dict(os.environ, REAL=str(cli.with_name("c100-ir")), CHANGE=str(src))
            rejected = subprocess.run([front/"c100", *opts], env=env, capture_output=True, timeout=30)
            assert src.stat().st_ino != old and src.read_bytes() == data, rejected
            assert rejected.returncode == 2 and not rejected.stdout and not prior.exists(), rejected

        # Simulate a dependency changing just after successful evaluation.
        adapter.write_text("""#!/bin/sh
"$REAL" "$@"
rc=$?
case "$1" in --eval-project|--eval-project-locked) printf ' ' >> "$CHANGE" ;; esac
exit "$rc"
""")
        adapter.chmod(0o700)

        def changed_during_run(src, options):
            data = src.read_bytes()
            env = dict(os.environ, REAL=str(cli.with_name("c100-ir")), CHANGE=str(src))
            stale = subprocess.run([front/"c100",*options], capture_output=True, env=env, timeout=30)
            assert src.read_bytes() == data + b" ", stale
            assert stale.returncode == 2 and not stale.stdout, stale
            src.write_bytes(data)

        changed_during_run(imported, plain)
        changed_during_run(imported, all_inputs)
        # A successful campaign has no witness to bind to a revision.
        # A mutation must still block output.
        safe = folder/"unchanged.c100"
        safe.write_text("module m; #pure bool pass(bool x){return x;}")
        for command in ("fuzz", "exhaustive"):
            changed_during_run(safe, (command, safe, "pass"))
        changed_during_run(saved, replay)
        changed_during_run(saved, (*single,"--save",prior))
        assert not prior.exists()
        for src in (entry, imported, pins/"main.c100.lock"):
            changed_during_run(src, locked)
            changed_during_run(src, probe)
        imported.write_text(imported.read_text().replace("42/d","43/d"))
        assert not run(cli,*locked,status=1,native=True).stdout
        stale = run(cli, *probe, status=1, native=True)
        assert not stale.stdout and b"E0304" in stale.stderr
        backup = entry.read_bytes()
        entry.unlink()
        entry.symlink_to(path)
        run(cli,*project,status=2)
        entry.unlink()
        for invalid in ("", "async i32 main(){return 0;}", "i32 main(i32 x){return x;}"):
            entry.write_text("module m;#pure i32 target(i32 a){return a;}"+invalid)
            assert not run(cli,*project,status=1,native=True).stdout
            assert not run(cli,*enumeration,"target",status=1,native=True).stdout
        entry.write_bytes(backup)
        assert not run(cli,*args,status=1).stdout

        path.write_bytes((ROOT/"examples/midpoint.c100").read_bytes())
        cert = folder/"mid.cert"
        run(cli,"prove",path,"--certify","midpoint","-o",cert,native=True)
        gated = ("fuzz",path,"midpoint","--require-cert","midpoint",cert)
        assert json.loads(run(cli,*gated,native=True).stdout)["ok"]
        entry.write_bytes(path.read_bytes() + b"#pure bool truth(bool b){return b;}")
        finite_cert = folder/"project cert"
        run(cli,"prove",entry,"--certify","midpoint","-o",finite_cert,native=True)
        finite = (*enumeration,"truth","--require-cert","midpoint",finite_cert)
        proved = json.loads(run(cli,*finite,native=True).stdout)
        assert proved["domain"] == proved["accepted"] == 2 and proved["status"] == "proved"
        assert json.loads(run(cli,"exhaustive",entry,"truth","--require-cert","midpoint",
                              finite_cert,native=True).stdout) == proved
        changed_during_run(finite_cert, finite)
        finite_cert.write_bytes(finite_cert.read_bytes()[:-1])
        assert not run(cli,*finite,status=1,native=True).stdout
        entry.write_bytes(path.read_bytes())
        guarded = ("fuzz","--project",folder,"midpoint","--require-cert","midpoint",cert)
        assert json.loads(run(cli,*guarded,"--save",prior,native=True).stdout)["ok"]
        assert not prior.exists()
        run(cli,*guarded,"--save",saved,status=2,native=True)
        # A fuel failure and a negative signed argument both round trip.
        limited = run(cli,*guarded,"--fuel","1","--save",prior,native=True,status=1)
        assert json.loads(limited.stdout)["status"] == "limit"
        policy = ("replay","--project",folder,prior,"--require-cert","midpoint",cert)
        assert json.loads(run(cli,*policy,native=True).stdout)["reproduced"]
        changed_during_run(cert, policy)
        path.write_text("module sample; #pure i64 target(i64 n,bool b){if(n<0 && b){return 1/(n+1);}return 1;}")
        signed = folder/"signed"
        found = run(cli,"fuzz",path,"target","--save",signed,native=True,status=1)
        assert json.loads(found.stdout)["witness"]["args"] == [-1,True]
        assert json.loads(signed.read_bytes())[-2:] == [2**64-1,1]
        assert json.loads(run(cli,"replay",path,signed,native=True).stdout)["reproduced"]
        path.write_bytes(entry.read_bytes())
        changed_during_run(cert, guarded)
        cert.write_bytes(cert.read_bytes()[:-1])
        assert not run(cli,*policy,status=1,native=True).stdout
        assert not run(cli,*guarded,status=1,native=True).stdout
        assert not run(cli,*gated,status=1,native=True).stdout

    print("Standalone seeded trials, shrinking, finite domains, locks and required evidence passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--zero", type=Path, required=True)
    args = parser.parse_args()
    campaigns(args.cli.resolve(), args.zero.resolve())
