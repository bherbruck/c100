"""Run from the checkout against a trusted, freshly built direct tarball."""
from pathlib import Path
import gzip
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile

BUILD = Path(__file__).resolve().parents[1] / "build"
NAME = "c100-ir-linux-x86_64"


def inventory(root):
    return {p.relative_to(root): (p.read_bytes(), os.access(p, os.X_OK))
            for p in root.rglob("*") if p.is_file()}


def publication_manifest(install, original):
    """Derive the exact tar manifest independently from extracted paths and modes."""
    planner = install / "bin/c100-plan"
    programs = sorted(str(p) for p, (_, executable) in original.items() if executable)
    data = sorted(str(p) for p, (_, executable) in original.items() if not executable)
    assert programs == ["bin/c100", "bin/c100-fmt", "bin/c100-ir", "bin/c100-lsp", "bin/c100-plan"]
    assert len(data) == 113 and {"std/workers.c100", "examples/lanes.c100", "examples/network/peer.c100"} <= set(data)
    assert programs + data == sorted(programs + data)
    expected = b"".join(f"{mode} {NAME}/{name}\n".encode()
                        for mode, entries in (("+", programs), ("-", data)) for name in entries)

    def frame(commands, files):
        return ("\0".join(commands)+"\0\0"+"\0".join(files)+"\0\0").encode()

    def invoke(payload, output=None):
        proc = subprocess.run([planner, "--interpret"], input=payload, env={"PATH": ""},
                              capture_output=True, timeout=5)
        assert proc.returncode == (2 if output is None else 0), (payload[:90], proc)
        assert not proc.stderr and proc.stdout == (output or b""), (payload[:90], proc)

    raw = frame(programs, data)
    invoke(b"\0D0"+raw, expected)
    invoke(b"\0D1"+raw+expected, b"ok\n")
    for name in programs + data:
        invoke(b"\0D0"+raw.replace(name.encode()+b"\0", b"", 1))
    for bad in (raw[:-1], raw+b"\0", raw+b"extra", frame(programs[:-1], programs[-1:]+data),
                frame(programs+data[:1], data[1:]), frame(programs+["bin/.extra"], data),
                frame(programs[::-1], data), raw.replace(b"bin/c100-ir", b"bin/c100 ir"),
                raw.replace(b"docs/seed-mcp.md", b"docs/../private"),
                raw.replace(b"tests/cases/add_overflow.c100", b"tests/cases/and_skip.c100"),
                raw.replace(b"parallel/try_map.c100", b"parallel/batch.c100"),
                raw.replace(b"cases/lex.c100", b"cases/other.c100"),
                raw.replace(b"cases/and_skip.c100", b"cases/zero.c100"),
                raw.replace(b"std/math.c100", b"std/.math.c100")):
        invoke(b"\0D0"+bad)
        invoke(b"\0D1"+bad+expected)
    for bad in (b"", expected[:-1], expected+b"\0", expected+expected,
                expected.replace(b"+ ", b"- ", 1), expected.replace(b"- ", b"+ ", 1),
                expected.replace(NAME.encode(), b"other", 1),
                expected.replace(b"tools/direct.c100", b"tools/editor.c100")):
        invoke(b"\0D1"+raw+bad)
    invoke(b"\0D2"+raw)
    invoke(b"\0D0"+raw+expected)
    print("Direct package membership, order, program modes and byte verification passed")


def standard_catalog(install):
    """The staged planner must accept exactly the ordered library and its generated source."""
    planner = install / "bin/c100-plan"
    paths = sorted(p.relative_to(install) for p in (install / "std").glob("*.c100"))
    assert paths and len(paths) == 26
    program = b"module catalog;\n" + b"".join(
        f"import std.{p.stem};\n".encode() for p in paths)
    names = [str(p).encode()+b"\0" for p in paths]
    files = b"".join(names)+b"\0"

    def invoke(frame, expected=None):
        p = subprocess.run([planner, "--interpret"], input=frame, env={"PATH": ""},
                           capture_output=True, timeout=5)
        assert p.returncode == (2 if expected is None else 0), (frame[:90], p)
        assert not p.stderr and p.stdout == (expected or b""), (frame[:90], p)

    generate = b"\0G0"
    check = b"\0G1"
    invoke(generate + files, program)
    invoke(check + files + program, b"ok\n")
    invoke(b"\0Lexample.c100.lock\0\0", b"example.c100\n")
    for bad in [files[:-1], files+b"\0", files.replace(names[0], b"std/.hidden.c100\0"),
                files.replace(names[1], names[0]), files.replace(names[2], b"std/new.c100\0"),
                names[0]+files, files.replace(names[0]+names[1], names[1]+names[0]),
                *[files.replace(name, b"") for name in names]]:
        invoke(generate + bad)
        invoke(check + bad + program)
    for bad in (b"", program[:-1], program+b"\0", program+program,
                program.replace(b"import std.math;\n", b""),
                program.replace(b"std.async", b"std.net")):
        invoke(check + files + bad)
    invoke(generate + files + program)
    invoke(b"\0G2" + files)
    # Give the same catalog to the installed compiler under the same
    # directory grants the adapter uses. No C frontend or compiler shim.
    with tempfile.TemporaryDirectory() as tmp:
        pin = Path(tmp) / "catalog.lock"
        source = Path(tmp) / "catalog.c100"
        source.write_bytes(program)

        def run(*args):
            command = 'exec bin/c100-ir "$@" < "$SOURCE" 3< examples 4< .'
            if pin.exists():
                command += ' 5< "$PIN"'
            r = subprocess.run(["/bin/sh", "-c", command, "sh", *args],
                               cwd=install, env={"PATH": "", "PIN": str(pin), "SOURCE": str(source)},
                               timeout=15, capture_output=True, check=True)
            assert r.stdout and not r.stderr
            return r.stdout
        pin.write_bytes(run("--lock-project"))
        flags = ("1", "catalog.c100", "examples", ".")
        graph = run("--check-json", *flags)
        compact = run("--inventory-strict-locked", *flags)
        full = run("--inventory-strict-locked")
    inventory = json.loads(full)
    goals = inventory["obligations"]
    count = str(len(goals)).encode()
    assert len(goals) == json.loads(compact)["goals"] > 0
    assert sorted(inventory["dependencies"]) == ["catalog", *["std."+p.stem for p in paths]]
    assert [g["id"] for g in goals] == list(range(1, len(goals)+1))
    prefix = b"\0g" + graph + b"\0" + compact + b"\0"
    invoke(prefix+full+b"\0+", b"ok\n")
    invoke(prefix+full+b"\0")
    invoke(prefix+full[:-2]+b"\0+")
    invoke(prefix+full+b"\0+extra")
    invoke(prefix+full+full+b"\0+")
    # Mutate the compact and full copies separately. Even internally
    # consistent counts in the summary must agree with the actual rows.
    changed = compact.replace(b":"+count, b":0")
    assert changed != compact
    invoke(b"\0g"+graph+b"\0"+changed+b"\0"+full+b"\0+")
    revision = inventory["revision"].encode()
    stale = revision[:-1] + (b"1" if revision[-1:] == b"0" else b"0")
    invoke(prefix+full.replace(revision,stale,1)+b"\0+")
    invoke(prefix.replace(revision,stale,1)+full+b"\0+")
    first = json.dumps(inventory["dependencies"][0]).encode()
    second = json.dumps(inventory["dependencies"][1]).encode()
    dep = b'"dependencies":['
    for old, new in (
            (b'"revision":"r', b'"revision":"s'),
            (b'"status":"proved"', b'"status":"unknown"'),
            (b'"enforcement":"static"', b'"enforcement":"guarded"'),
            (b'"id":1,', b'"id":2,'),
            (b'"strict":true', b'"strict":false'),
            (b'"proved":'+count, b'"proved":0'),
            (b'"total":'+count, b'"total":0'),
            (b'"static":'+count, b'"static":0'),
            (b'"missing":'+count, b'"missing":0'),
            (dep+first+b",", dep),
            (dep+first, dep+second),
            (b'"functionId":1,', b'"functionId":0,'),
            (b'"siteId":1,', b'"siteId":2,'),
            (b'"obligations":1,', b'"obligations":0,'),
            (b'"generated":1,', b'"generated":0,'),
            (b'"notGenerated":0', b'"notGenerated":1'),
            (b'"coverage":"generated"', b'"coverage":"not-generated"'),
            (b'"guarded":0', b'"guarded":1'),
            (b'"analysis":"decided"', b'"analysis":"unsupported"'),
            (b'"formulas":{', b'"formulas":{{')):
        bad = full.replace(old, new, 1)
        assert bad != full, old
        invoke(prefix+bad+b"\0+")
    print("Catalog strict proof count, graph identity, dependency set and malformed inventories passed")
    print("Staged library catalog generation, membership and exact verification passed")


def standard_inventory(folder, install, source, env):
    """Neither installed nor explicit upgrade inputs may lose a hidden module."""
    cli = install / "bin/c100"
    dest = folder / "unexpected installation"
    archive = folder / "unexpected archive.tar.gz"
    decoy = source / "build" / (NAME + ".tar")

    def reject(command, cwd, reason=b"unexpected hidden standard source", **overrides):
        p = subprocess.run(command, cwd=cwd, env={**env, **overrides}, capture_output=True, timeout=15)
        assert p.returncode == 2 and reason in p.stderr and not p.stdout, (command, p)
        assert not dest.exists() and not archive.exists() and not (source / "called").exists()
        assert decoy.read_bytes() == b"previous archive"
        assert not list(folder.rglob(".ir-dist.*")) and not list(folder.rglob(".c100.*"))

    # In the source checkout the direct CLI is tools/direct.sh, whereas
    # self-rebuild and default dist must use the installation itself.
    for tree in (install, source):
        for name in (".hidden.c100", ".c100", ".dangling.c100"):
            extra = tree / "std" / name
            if name == ".dangling.c100":
                extra.symlink_to("absent")
            else:
                extra.write_bytes((tree / "std/math.c100").read_bytes())
            try:
                if tree == install:
                    reject([cli, "self-rebuild", "--verify"], folder)
                    reject([cli, "self-rebuild", "-o", dest], folder)
                    reject([cli, "dist", "-o", archive], folder)
                else:
                    reject([cli, "dist", "--from", source, "-o", archive], folder)
                    reject([cli, "self-rebuild", "--from", source, "-o", dest], folder)
                    reject(["/bin/sh", "tools/package-ir.sh", "--from-installed", install], source)
            finally:
                extra.unlink()

    # Introduce a file or change an already copied module during staging.
    # Reject before invoking a backend, even when the original copy passed.
    shim = folder / "staging"
    shim.mkdir()
    cp = shim / "cp"
    cp.write_text("""#!/bin/sh
set -eu
"$REAL_CP" "$@"
if [ "$2" = std/math.c100 ]; then printf ' ' >> "$CHANGE"; fi
""")
    cp.chmod(0o700)
    for name, reason in (("std/.late.c100", b"unexpected hidden standard source"),
                         ("std/math.c100", b"changed standard source std/math.c100"),
                         ("tests/cases/.late.c100", b"unexpected hidden test source"),
                         ("tests/cases/zero.c100", b"changed package input tests/cases/zero.c100"),
                         ("examples/partial.c100", b"changed package input examples/partial.c100"),
                         ("compiler/seed.c100", b"changed package input compiler/seed.c100"),
                         ("tools/direct.c100", b"changed package input tools/direct.c100")):
        file = install / name
        saved = file.read_bytes() if file.exists() else None
        try:
            reject([cli, "self-rebuild", "-o", dest], folder, reason, REAL_CP=shutil.which("cp"),
                   PATH=str(shim)+os.pathsep+env["PATH"], CHANGE=str(file), C100_LLC="/missing")
        finally:
            if saved is None:
                file.unlink(missing_ok=True)
            else:
                file.write_bytes(saved)


def upgrade_failures(folder, install, env):
    # A trusted source tree and a separately selected installation.
    # Leave unusable local stages to catch any implicit fallback.
    source = folder / "new $ checkout"
    shutil.copytree(install, source, ignore=shutil.ignore_patterns("bin", "modules.lock"))
    shutil.copyfile(install/"bin/c100", source/"tools/direct.sh")
    (source/"build").mkdir()
    product = source/"build"/(NAME + ".tar")
    product.write_bytes(b"previous archive")
    marker = source/"called"
    for program in ("stage3", "c100"):
        exe = source/"build"/program
        exe.write_text("#!/bin/sh\n: >called\nexit 1\n")
        exe.chmod(0o700)

    standard_inventory(folder, install, source, env)
    picked = folder/"earlier $ installation"
    (picked/"bin").mkdir(parents=True)
    planner = picked/"bin/c100-plan"
    compiler = picked/"bin/c100-ir"

    def reject(path):
        p = subprocess.run(["/bin/sh", "tools/package-ir.sh", "--from-installed", path],
                           cwd=source, capture_output=True, timeout=30, env=env)
        assert p.returncode and not p.stdout, (path, p)
        assert product.read_bytes() == b"previous archive"
        assert not marker.exists() and not list((source/"build").glob(".ir-dist.*"))

    reject("relative")
    reject(picked)
    compiler.symlink_to(install/"bin/c100-ir")
    shutil.copyfile(install/"bin/c100-plan", planner)
    planner.chmod(0o700)
    reject(picked)
    compiler.unlink()
    compiler.write_text("#!/bin/sh\n: >called\nexit 1\n")
    compiler.chmod(0o700)
    for reply in ("", "3 0 0 3 80 unexpected ", "3 0 0 3 80 81 \\ntrailing",
                  "3 0 0 3 80 81 81 81 82 83 85 \\0"):
        planner.write_text("#!/bin/sh\nprintf '" + reply + "'\n")
        reject(picked)
    # A valid plan followed by a rejected compiler input is terminal.
    shutil.copyfile(install/"bin/c100-plan", planner)
    shutil.copyfile(install/"bin/c100-ir", compiler)
    (source/"compiler/seed.c100").write_text("module broken; i32 main(){return true;}")
    reject(picked)


def checkout_plans(folder, install, env):
    """Only a fresh output can select a checkout as the rebuild input."""
    cli, planner = (install / "bin" / name for name in ("c100", "c100-plan"))
    source = folder / "new $ checkout"
    dest = folder / "new $ installation"
    for opts, expected in (([], b"5 3 0 5 80 81 81 81 82 83 85 "),
                           (["--opt", "2"], b"7 5 0 7 80 183 81 81 81 82 83 85 ")):
        args = ["self-rebuild", *opts, "--from", source, "-o", dest]
        packet = b"\0".join(map(os.fsencode, args)) + b"\0\0"
        r = subprocess.run([planner], input=packet, env={"PATH": ""}, capture_output=True, timeout=10)
        assert (r.returncode, r.stdout, r.stderr) == (0, expected, b""), r

    def refused(*args):
        r = subprocess.run([cli, "self-rebuild", *args], cwd=folder, env=env,
                           capture_output=True, timeout=30)
        assert r.returncode == 2 and not r.stdout and r.stderr, (args, r)
        assert not (source / "called").exists() and not list(folder.rglob(".c100.*"))
        return r.stderr

    for args in (["--from"], ["--from", "", "-o", dest], ["--from", source, "--verify"],
                 ["--from", source, "-o"], ["--from", source, "--from", source, "-o", dest],
                 ["--opt", "0", "--from", source, "-o", dest], ["-o", dest, "--from", source]):
        assert b"self-rebuild --verify" in refused(*args)
    alias = folder / "checkout alias"
    alias.symlink_to(source, target_is_directory=True)
    assert b"directory component" in refused("--from", alias, "-o", dest)
    # upgrade_failures left a rejected source and decoy bootstrap tools.
    refused("--from", source, "-o", dest)
    assert not dest.exists()
    dest.mkdir()
    (dest / "keep").write_bytes(b"existing")
    assert b"new directory" in refused("--from", source, "-o", dest)
    assert inventory(dest) == {Path("keep"): (b"existing", False)}


def changed_before_publication(folder, install, env):
    """Change a published example after both archive writers finish."""
    path = install / "examples/partial.c100"
    original = path.read_bytes()
    shim = folder / "late probe"
    shim.mkdir()
    cmp = shim / "cmp"
    cmp.write_text("""#!/bin/sh
set -eu
"$REAL_CMP" "$@"
case "$2" in */decoded) printf ' ' >> "$CHANGE" ;; esac
""")
    cmp.chmod(0o700)
    target = folder / "unexpected release.tar.gz"
    try:
        run = subprocess.run([install / "bin/c100", "dist", "-o", target],
                             cwd=folder, capture_output=True, timeout=300,
                             env=dict(env, PATH=str(shim)+os.pathsep+env["PATH"],
                                      REAL_CMP=shutil.which("cmp"), CHANGE=str(path)))
        assert path.read_bytes() == original+b" ", run
        assert run.returncode == 2 and not run.stdout, run
        assert b"changed package input examples/partial.c100" in run.stderr, run
        assert not target.exists() and not list(folder.rglob(".c100.*"))
    finally:
        path.write_bytes(original)
    print("A late example edit blocked publication after gzip verification")


def distribution(folder, install, archive, env):
    # Keep checkout and installation separate. Running in a project
    # with a broken adapter must still package the installed snapshot.
    cli = install / "bin/c100"
    target = folder / "new ; $ archive.tar.gz"
    source = folder / "new $ checkout"
    tools = Path(env["PATH"])
    link = tools / "ln"
    real = shutil.which("ln")
    link.symlink_to(real)
    changed_before_publication(folder, install, env)

    def dist(*args, status=2, **overrides):
        p = subprocess.run([cli, "dist", *args], env={**env, **overrides}, cwd=folder,
                           capture_output=True, timeout=300)
        assert p.returncode == status, (args, p)
        if status:
            assert p.stderr and not p.stdout, p
        else:
            assert b"archive" in p.stdout and not p.stderr, p
        assert not list(folder.rglob(".c100.*"))
        return p.stderr

    for args in ([], ["--from", source], ["--from", "", "-o", target],
                 ["-o", ""], ["--check"], ["--check", target], ["--from", ".", "-o"],
                 ["--from", "indirect", "-o", target], ["-o", target, "--check", target],
                 ["-o", target, "--opt", "0"], ["-o", folder / "indirect" / "target"]):
        dist(*args)
    # upgrade_failures left this checkout with a broken compiler and
    # decoy bootstrap programs. No output or fallback is allowed.
    dist("--from", source, "-o", target)
    assert not target.exists() and not (source / "called").exists()
    trace, check_codegen = codegen_trace(folder, env["C100_LLC"])
    dist("-o", target.name, status=0, **trace)
    check_codegen()
    saved = target.read_bytes()
    assert gzip.decompress(saved) == archive.read_bytes()
    dist("-o", target)
    assert target.read_bytes() == saved
    target.write_bytes(saved[:-1])
    assert b"archive mismatch" in dist("--check", target)
    assert target.read_bytes() == saved[:-1]
    target.unlink()
    # Simulate another creator winning the very last publication step.
    link.unlink()
    link.write_text('#!/bin/sh\nset -eu\nprintf rival > "$4"\nexec "$LINK" "$@"\n')
    link.chmod(0o700)
    env = dict(env, LINK=real)
    assert b"cannot publish archive" in dist("-o", target)
    assert target.read_bytes() == b"rival"
    target.unlink()
    print("Compressed standalone packaging, independent decode, mismatch and exclusive publication passed")


def example_protocol(folder, install):
    """Exercise real discovery records, including paths a scan would never emit."""
    stream = install / "bin/c100-ir"
    plan = install / "bin/c100-plan"
    lib = folder / "std/sample.c100"
    main = folder / "examples/demo.c100"
    lib.parent.mkdir()
    main.parent.mkdir()
    lib.write_text("module std.sample;pub i32 one(){return 1;}pub i32 two(){return 2;}")
    main.write_text("module demo;import std.sample;i32 main(){return sample.one()+sample.two()-3;}")

    def scan(kind, path):
        return subprocess.check_output(["/bin/sh", "-c", '"$1" --document 0 "$2" < "$3" 3<. 4<.',
                                        "scan", stream, kind, path], cwd=lib.parent.parent,
                                       env={"PATH": ""}, timeout=10)

    head = b"test\0--examples\0\0x86_64-pc-linux-gnu\0M\0" + scan("C", lib)
    name = b"examples/demo.c100"
    graph = scan("E", main)

    def packet(args, frame, status=2):
        result = subprocess.run([plan, *args], input=frame, capture_output=True, env={"PATH": ""}, timeout=5)
        assert result.returncode == status and not result.stderr, (frame[-80:], result)
        return result.stdout

    def row(path):
        return b"E\0" + path + b"\0" + graph

    doc = ["--document", "0"]
    good = row(name)
    fields = packet(doc, head + good + b"Z\0", 0).split()
    assert fields[:2] == [b"1", b"2"] and fields[3:5] == [name, b"main"] and fields[6:] == [b"+"]
    assert fields[2][:1] == b"i" and len(fields[2]) == 17
    revision = fields[5]
    for bad in (b"../demo.c100", b"/" + name, b"examples/.bad.c100", b"examples/../demo.c100",
                b"examples/demo.c", b"examples/demo x.c100", b"examples/demo\nx.c100"):
        assert not packet(doc, head + row(bad) + b"Z\0")
    for bad in (good * 2, good[:-1] + b"extra\0", b"E" + good):
        assert not packet(doc, head + bad + b"Z\0")
    tail = b"\0000\n\0000\0"
    start = b"\0X" + name + b" main "
    assert packet(["--interpret"], start + revision + tail, 0) == b"PASS " + name
    for bad in (start + revision[:-1], start + revision + b"x", start + b"r" + b"G" * 16,
                b"\0X../demo.c100 main " + revision, b"\0X" + name + b" arbitrary " + revision):
        assert not packet(["--interpret"], bad + tail)


def strict_midpoint_ci(folder, install, env):
    """A valid midpoint certificate alone cannot authorize the CI replay job."""
    cli = install / "bin/c100"
    source = install / "examples/midpoint.c100"
    original = source.read_bytes()
    modified = original + b"\ni32 unchecked(i32 x){return x+1;}\n"
    proof = folder / "ordinary.cert"
    try:
        source.write_bytes(modified)
        # Establish that ordinary issuance still succeeds for this input.
        ordinary = subprocess.run([cli, "prove", source, "--certify", "midpoint", "-o", proof, "--json"],
                                  env=env, cwd=folder, capture_output=True, check=True, timeout=30)
        assert json.loads(ordinary.stdout)["rule"] == "ordered-quotient-v1" and proof.stat().st_size
        proof.unlink()
        result = subprocess.run([cli, "ci"], env={**env, "C100_LLC": "/missing"}, cwd=folder,
                                capture_output=True, timeout=60)
        assert result.returncode == 1, result
        progress, report = result.stderr.rsplit(b"CI issue\n", 1)
        assert progress.endswith(b"CI fuzz\n") and b"CI replay" not in report
        failure = json.loads(report)
        diagnostic, = failure["diagnostics"]
        assert not failure["ok"] and diagnostic["code"] == "E0700", failure
        assert Path(diagnostic["file"]).resolve() == source.resolve()
        assert modified[diagnostic["start"]:diagnostic["end"]] == b"x+1", failure
        assert not list(folder.rglob(".c100.*"))
    finally:
        source.write_bytes(original)
        proof.unlink(missing_ok=True)


def malformed_ci_plans(folder, cli, names):
    # A truncated, repeated or reordered plan must fail before even
    # listing the first job. Only the two trusted tool files are present.
    with tempfile.TemporaryDirectory(dir=folder) as scratch:
        stub = Path(scratch)
        shutil.copy2(cli, stub / "c100")
        planner = stub / "c100-plan"
        reordered = names.copy()
        reordered[8], reordered[9] = reordered[9], reordered[8]
        for jobs in (names[:-1], names[:7] + names[8:], reordered,
                     names[:8] + names[7:], names + ["extra"], [*names[:-1], "self-rebuild-O0"]):
            planner.write_text("#!/bin/sh\nread -r input || :\n"
                               f"echo '2 0 0 0 221 {' '.join(jobs)}'\n")
            planner.chmod(0o700)
            reply = subprocess.run([stub / "c100", "ci", "--plan"], cwd=folder,
                                   env={"PATH": ""}, timeout=5, capture_output=True)
            assert reply.returncode == 2 and not reply.stdout, reply
            assert b"incomplete installed validation plan" in reply.stderr, reply


def installed_ci(folder, install, env):
    """The real CLI validates the finite schedule before starting any job."""
    before = inventory(install)
    with tempfile.TemporaryDirectory(dir=folder) as sample:
        example_protocol(Path(sample), install)
    cli = install / "bin/c100"
    names = ["check-lock", "examples", "fuzz", "issue", "replay",
             "acceptance-O0", "acceptance-O2", "async-O2",
             "maps-VM", "maps-serial-O2", "maps-pool-O2", "maps-threads-O2",
             "core-x86_64", "core-aarch64", "self-rebuild"]

    def invoke(*options, status=0, **overrides):
        p = subprocess.run([cli, "ci", *options], cwd=folder, capture_output=True,
                           env={**env, **overrides}, timeout=300)
        assert p.returncode == status, (options, p.returncode, p.stdout[-300:], p.stderr[-300:])
        assert not list(folder.rglob(".c100.*"))
        return p

    plan = invoke("--plan", PATH="")
    assert not plan.stderr and plan.stdout.decode().splitlines() == names
    for options in (["--opt", "2", "--plan"], ["--plan", "--opt", "2"]):
        p = invoke(*options, PATH="")
        assert not p.stderr and p.stdout == plan.stdout[:-1]+b"-O2\n"
    for options in (["--plan", "--plan"], ["--opt", "2", "--opt", "2"],
                    ["--opt", "0"], ["--opt", "02"], ["--plan", "bad"], ["--opt"], [""]):
        p = invoke(*options, status=2, PATH="")
        assert not p.stdout and b"CI " not in p.stderr

    malformed_ci_plans(folder, cli, names)

    # No later example, proof or native command may run with stale inputs.
    lock = install / "examples/modules.lock"
    saved = lock.read_bytes()
    lock.write_bytes(saved+b" ")
    try:
        p = invoke(status=1)
        assert b"E0304" in p.stderr and b"CI examples" not in p.stderr
    finally:
        lock.write_bytes(saved)
    strict_midpoint_ci(folder, install, env)
    # Trigger an error after issuing and replaying evidence. Check cleanup
    # above and require that self-verification was never entered.
    p = invoke(status=2, C100_LLC="/missing")
    assert b"CI acceptance-O0" in p.stderr and b"CI acceptance-O2" not in p.stderr
    # Interpret reports the result on stdout. A successful worker
    # returning a nonzero result must stop the remaining jobs.
    cancellation = install / "examples/parallel/try_map.c100"
    previous = cancellation.read_bytes()
    assert previous.count(b"return 0;") == 1
    try:
        cancellation.write_bytes(previous.replace(b"return 0;", b"return 73;"))
        p = invoke(status=2, C100_OPT="off")
        assert b"CI maps-VM" in p.stderr and b"unexpected map result" in p.stderr, p.stderr[-300:]
        assert b"CI maps-serial-O2" not in p.stderr
    finally:
        cancellation.write_bytes(previous)
    p = invoke(C100_OPT="off")
    observed = [line[3:] for line in p.stderr.decode().splitlines() if line.startswith("CI ")]
    assert observed == names, observed
    assert p.stdout.count(b"26 cases, 0 failures") == 2 and b"stages 2 and 3" in p.stdout, p.stdout[-500:]
    assert inventory(install) == before
    assert p.stdout.count(b"2 passed, 0 failed, 0 errors") == 4, p.stdout[-500:]
    for name in (b"channels", b"clock"):
        assert b"/examples/" + name + b".c100 --async example" in p.stderr, p.stderr[-500:]
    print("Installed CI passed lock, examples, trials, replay, O0, O2, tasks, VM, serial, pooled and threaded maps, core targets and self-verification")


def codegen_trace(folder, llc):
    # Observe the actual backend calls without changing their inputs.
    trace = folder / "code generation"
    wrapper = folder / "llc"
    wrapper.write_text(r"""#!/bin/sh
set -eu
if [ "$#" = 5 ] && [ "$1" = -filetype=obj ] && [ "$3" = -o ]; then
    case "$4" in
        /proc/self/fd/9/rebuild/*.o) printf '%s %s\n' "${4##*/}" "$2" >> "$LLC_TRACE" ;;
    esac
fi
exec "$REAL_LLC" "$@"
""")
    wrapper.chmod(0o700)

    def check():
        calls = [row.split() for row in trace.read_text().splitlines()]
        assert [name for name, _ in calls if name.startswith("stage")] == [
            "stage1.o", "stage2.o", "stage3.o"], calls
        assert all(level == ("-O=0" if name == "stage1.o" else "-O=2")
                   for name, level in calls), calls
        trace.unlink()

    return dict(C100_LLC=str(wrapper), REAL_LLC=llc, LLC_TRACE=str(trace)), check


def exercise(folder, archive):
    # Only the independent test reads tar. The installed command runs
    # without tar, make, Python, a C toolchain or the original checkout.
    install = folder / "trusted $ install"
    with tarfile.open(archive, "r:") as dist:
        for entry in dist:
            parts = Path(entry.name).parts
            assert entry.isfile() and parts[0] == NAME and ".." not in parts
            target = install.joinpath(*parts[1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(dist.extractfile(entry).read())
            target.chmod(entry.mode)
    original = inventory(install)
    standard_catalog(install)
    publication_manifest(install, original)
    tools = folder / "unix tools"
    tools.mkdir()
    for name in ("mkdir", "mktemp", "rm", "cp", "mv", "cmp", "cat"):
        (tools / name).symlink_to(shutil.which(name))
    ld = shutil.which(os.environ.get("C100_LD", "ld"))
    llc = shutil.which(os.environ.get("C100_LLC", "llc"))
    env = dict(os.environ, PATH=str(tools), TMPDIR=str(folder),
               C100_LLC=str(Path(llc).absolute()), C100_LD=str(Path(ld).absolute()),
               C100_OPT="/missing", CDPATH="/missing")
    upgrade_failures(folder, install, env)
    checkout_plans(folder, install, env)
    # The adapter must run its own script even from an unrelated project.
    (folder / "tools").mkdir()
    (folder / "tools/package-ir.sh").write_text("exit 17\n")

    def rebuild(*args, source=install, status=2, **override):
        p = subprocess.run([source / "bin/c100", "self-rebuild", *args],
                           env={**env, **override}, cwd=folder, capture_output=True, timeout=300)
        assert p.returncode == status, (args, p)
        if status:
            assert not p.stdout and p.stderr, (args, p)
        else:
            assert b"stages 2 and 3" in p.stdout and not p.stderr, (args, p)
        assert not list(folder.rglob(".c100.*"))
        return p.stderr

    dest = folder / "new ; $ install"
    for args in ([], ["--verify", "-o", dest], ["--verify", ""], ["-o"],
                 ["-o", ""], ["-o", dest, "--opt", "0"], ["--opt", "0", "--verify"],
                 ["--opt", "02", "--verify"], ["--opt", "2"], ["--check"]):
        assert b"self-rebuild --verify" in rebuild(*args)
    # Full optimization is an explicit request. A missing or disabled
    # optimizer cannot produce a codegen-only installation.
    for optimizer in ("off", "/missing"):
        rebuild("--opt", "2", "-o", dest, C100_OPT=optimizer)
        assert not dest.exists() and inventory(install) == original
    rebuild("-o", install)
    indirect = folder / "indirect"
    indirect.symlink_to(folder, target_is_directory=True)
    distribution(folder, install, archive, env)
    rebuild("-o", indirect / dest.name)
    rebuild("-o", dest, C100_LLC="./llvm")
    rebuild("-o", dest, C100_LLC="/missing")
    extra = install / "tests/cases/unlisted.c100"
    extra.write_bytes((install / "tests/cases/zero.c100").read_bytes())
    assert b"expected tests/cases/" in rebuild("-o", dest)
    extra.unlink()
    for path in ("compiler/seed.c100", "tools/direct.c100", "examples/modules.lock",
                 "tests/manifest.json", "tests/cases/zero.c100"):
        file = install / path
        backup = folder / "backup"
        file.rename(backup)
        file.symlink_to(backup)
        rebuild("-o", dest)
        file.unlink()
        backup.rename(file)
    # An unused private body passes ordinary checking, but must still
    # block publication when the staged library proof is incomplete.
    library = install / "std/core.c100"
    library_bytes = library.read_bytes()
    try:
        library.write_bytes(library_bytes + b"\ni32 unchecked(i32 x){return x+1;}\n")
        assert b"strict library proof failed" in rebuild("-o", dest)
        assert not dest.exists()
    finally:
        library.write_bytes(library_bytes)
    compiler = install / "bin/c100-ir"
    compiler.rename(backup)
    assert b"missing direct compiler" in rebuild("-o", dest)
    backup.rename(compiler)
    assert not dest.exists() and inventory(install) == original

    # Introduce linker differences without changing source or exit status.
    # A different first generation is legitimate. Stages 2 and 3 and every
    # pair of tool builds must agree byte for byte.
    shim = folder / "test linker"
    shim.write_text("""#!/bin/sh
set -eu
"$REAL" "$@"
while [ "$1" != -o ]; do shift; done
printf '%s\\n' "${2##*/}" >> "$LOG"
if [ "${2##*/}" = "$ALTER" ]; then printf 'different' >> "$2"; fi
# Equal bytes need not imply equal behavior. Keep both stage launchers
# identical but discard LLVM output when invoked as the third generation.
case "$ALTER/${2##*/}" in
    wrong/stage[23]|listing/stage[23]|replay/stage[23]|tokens/stage[23]|library/stage[23]|example/stage[23]|policy/compare-pack|policy-final/compare-pack|policy-final/pack)
        mv "$2" "$2.real"
        cat > "$2" <<'WRAPPER'
#!/bin/sh
case "$ALTER/${0##*/}/$1" in
    tokens/stage3/--tokens) echo changed; exit 0 ;;
    replay/stage3/--test-print-result) exit 0 ;;
    listing/stage3/--eval) echo changed; exit 0 ;;
    wrong/stage[23]/--test-interpret) echo 'T0002 at [33,47)' >&2; exit 101 ;;
    policy/compare-pack/--archive|policy-final/pack/--archive) echo changed; exit 0 ;;
    library/stage3/--project-locked-emit-llvm)
        if [ -f "${0%/*}/catalog.lock" ]; then echo changed; exit 0; fi ;;
    example/stage3/--linux-loopback-tls-project-locked) echo changed; exit 0 ;;
esac
case "$0" in */bin/c100-ir) exec "${0%/bin/c100-ir}/stage3.real" "$@" ;; esac
exec "$0.real" "$@"
WRAPPER
        "$CHMOD" 700 "$2"
        ;;
esac
""")
    shim.chmod(0o700)
    log = folder / "linked"
    linker = dict(C100_LD=str(shim), REAL=env["C100_LD"], LOG=str(log))
    for mismatch in ("stage3", "compare-c100-plan", "tokens", "replay", "wrong", "listing", "library", "example", "policy", "policy-final"):
        reason = rebuild("-o", dest, ALTER=mismatch, CHMOD=shutil.which("chmod"), **linker)
        assert b"self-rebuild mismatch" in reason, reason
        if mismatch == "tokens":
            assert b"compiler/seed.c100 --tokens out" in reason, reason
        if mismatch == "replay":
            assert b"add_overflow.c100 --test-print-result out" in reason, reason
        if mismatch == "listing":
            assert b"add_overflow.c100 --eval out" in reason, reason
        if mismatch == "wrong":
            assert b"add_overflow.c100 interpreter result" in reason, reason
        if mismatch.startswith("policy"):
            assert b"self-rebuild mismatch regenerated runtime" in reason, reason
        if mismatch == "example":
            assert b"secure.c100 --linux-loopback-tls-project-locked out" in reason, reason
        if mismatch == "library":
            assert b"self-rebuild mismatch library IR" in reason, reason
        assert not dest.exists() and inventory(install) == original
    stale = install / "bin/c100-lsp"
    stale.write_bytes(stale.read_bytes() + b"stale")
    assert b"installed executable mismatch bin/c100-lsp" in rebuild("--verify")
    log.write_text("")
    trace, check_codegen = codegen_trace(folder, env["C100_LLC"])
    rebuild("-o", dest.name, status=0, ALTER="stage1", **linker, **trace)
    check_codegen()
    assert stale.read_bytes().endswith(b"stale")
    linked = log.read_text().splitlines()
    assert linked[:4] == ["stage1", "stage2", "compare-pack", "stage3"], linked
    for tool in ["pack", "package", "gzip", "c100-plan", "c100-lsp", "c100-fmt"]:
        if tool in ("pack", "package", "gzip") or (dest / "bin" / tool).exists():
            assert linked.count(tool) == linked.count("compare-" + tool) == 1, linked
    assert inventory(dest) == original
    # The final job still runs self-rebuild --verify and checks its output.
    # Certificate publication checks file identity and pins evidence.
    # The rebuild above still runs without either utility.
    (tools / "dd").symlink_to(shutil.which("dd"))
    proof = folder / "missing-stat.cert"
    denied = subprocess.run([dest / "bin/c100", "prove", dest / "examples/midpoint.c100",
                             "--certify", "midpoint", "-o", proof, "--json"],
                            cwd=folder, env=env, capture_output=True, timeout=30)
    assert denied.returncode == 2 and not proof.exists() and not denied.stdout, denied
    assert b"invalid project publication inputs" in denied.stderr, denied
    (tools / "stat").symlink_to(shutil.which("stat"))
    installed_ci(folder, dest, env)
    (tools / "stat").unlink()
    (tools / "dd").unlink()
    assert inventory(dest) == original
    opt = os.environ.get("C100_OPT")
    if opt and opt != "off":
        # A tool that can report its version can still fail during
        # optimization. Partial output must never reach code generation.
        broken = folder / "failed optimizer"
        broken.write_text("""#!/bin/sh
if [ "$1" = --version ]; then exec "$REAL" --version; fi
printf 'incomplete'
exit 1
""")
        broken.chmod(0o700)
        full = folder / "full installation"
        reason = rebuild("--opt", "2", "-o", full, source=dest, C100_OPT=str(broken), REAL=opt)
        assert b"compiler optimization failed" in reason and not full.exists()
        assert inventory(dest) == original
        rebuild("--opt", "2", "-o", full, source=dest, status=0, C100_OPT=opt, **trace)
        check_codegen()
        optimized = inventory(full)
        changed = {file for file in original if original[file] != optimized.get(file)}
        assert optimized.keys() == original.keys() and changed == {Path("bin/c100-ir")}, changed
        rebuild("--opt", "2", "--verify", source=full, status=0, C100_OPT=opt)
        assert inventory(full) == optimized and inventory(dest) == original
        print("Full O2 compiler stages, unchanged tools and installed identity passed")
    print("Direct stage identity, tools, isolated publication, rollback and self-verification passed")


if __name__ == "__main__":
    archive = Path(sys.argv[1]) if len(sys.argv) == 2 else BUILD / (NAME + ".tar")
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp), archive)
