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
        require = "#pure u8 small(u8 a) #requires(a>0){return a;} #pure u8 target(u8 x){return small(x);}"
        report = test(require, status=1)
        assert report["witness"]["trap"] == "T0004" and report["accepted"] == 1
        failed = test("#pure bool target(bool b){#check(!b);return b;}", cmd="exhaustive", status=1)
        assert failed["status"] == "refuted" and failed["witness"]["args"] == [True]
        assert test(scalars, "--fuel", "1", status=1)["status"] == "limit"
        assert test(scalars, "--fuel", "1", cmd="exhaustive", status=1)["status"] == "unknown"
        assert test("#pure i32 target(){return 1;}", cmd="exhaustive")["domain"] == 1
        assert test("#pure bool target(i64 x,u64 y){return x>=0 && y>1;}")["accepted"] == 1000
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
        # Resolve only main.c100. Never run its trapping entry, hooks or
        # malformed tests. Pin validation must precede the first trial.
        entry = folder/"main.c100"
        entry.write_text(path.read_text().replace("return 0;", "return 1/0;"))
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
        # Simulate a dependency changing just after successful evaluation.
        front = folder/"test driver"
        front.mkdir()
        shutil.copy2(cli,front/"c100")
        shutil.copy2(cli.with_name("c100-plan"),front/"c100-plan")
        adapter = front/"c100-ir"
        adapter.write_text("""#!/bin/sh
"$REAL" "$@"
rc=$?
if [ "$1" = --eval-project-locked ]; then printf ' ' >> "$CHANGE"; fi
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

        changed_during_run(saved, replay)
        changed_during_run(saved, (*single,"--save",prior))
        assert not prior.exists()
        for src in (entry, imported, pins/"main.c100.lock"):
            changed_during_run(src, locked)
        imported.write_text(imported.read_text().replace("42/d","43/d"))
        assert not run(cli,*locked,status=1,native=True).stdout
        backup = entry.read_bytes()
        entry.unlink()
        entry.symlink_to(path)
        run(cli,*project,status=2)
        entry.unlink()
        for invalid in ("", "async i32 main(){return 0;}", "i32 main(i32 x){return x;}"):
            entry.write_text("module m;#pure i32 target(i32 a){return a;}"+invalid)
            assert not run(cli,*project,status=1,native=True).stdout
        entry.write_bytes(backup)
        assert not run(cli,*args,status=1).stdout

        path.write_bytes((ROOT/"examples/midpoint.c100").read_bytes())
        cert = folder/"mid.cert"
        run(cli,"prove",path,"--certify","midpoint","-o",cert,native=True)
        gated = ("fuzz",path,"midpoint","--require-cert","midpoint",cert)
        assert json.loads(run(cli,*gated,native=True).stdout)["ok"]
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
