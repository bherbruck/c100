"""Offline entry planning, pinned project runs and guarded native publication."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("compiler", nargs="?", type=Path)
parser.add_argument("--standalone", action="store_true")
options = parser.parse_args()
STANDALONE = options.standalone
default = ROOT / ("build/c100-ir-linux-x86_64/bin/c100" if STANDALONE else "build/c100")
CC = (options.compiler or default).resolve(strict=True)


def run(*args, status=0, env=None):
    if STANDALONE and env is None:
        # Only native runs and storage operations need host tools. Point
        # rejected builds at a backend sentinel to detect premature lowering.
        if args[0] == "run" and status in (0, 42, 101):
            env = native
        elif (args[0] in ("build", "run", "prove") or "--require-cert" in args
              or (args[0] == "lock" and "-o" in args)):
            env = guarded
    p = subprocess.run([driver, *args], cwd=work, env=offline if env is None else env,
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == status, (args, p.returncode, p.stdout, p.stderr)
    if status in (1, 2) and "--json" not in args:
        assert not p.stdout and p.stderr, p
    if status == 0:
        assert not p.stderr, p
    return p


def report(*args, status=0):
    result = json.loads(run(*args, "--json", status=status).stdout)
    assert result["ok"] == (status == 0), result
    return result


def execute(code):
    p = subprocess.run([output], cwd=work, env=offline, capture_output=True, text=True, timeout=15)
    assert p.returncode == code and not p.stdout, p
    return p.stderr


with tempfile.TemporaryDirectory(prefix='entry "$ offline" ') as tmp:
    work = Path(tmp)
    install = work / "toolchain"
    if STANDALONE:
        (install / "bin").mkdir(parents=True)
        driver = Path(shutil.copy2(CC, install / "bin/c100"))
        planner = Path(shutil.copy2(CC.with_name("c100-plan"), install / "bin"))
        kernel = Path(shutil.copy2(CC.with_name("c100-ir"), install / "bin"))
        for name in ("c100-fmt", "c100-lsp"):
            shutil.copy2(CC.with_name(name), install / "bin")
    else:
        (install / "build").mkdir(parents=True)
        (install / "tools").mkdir()
        driver = Path(shutil.copy2(CC, install / "build/c100"))
        planner = Path(shutil.copy2(ROOT / "tools/accept.c100", install / "tools"))
        shutil.copy2(ROOT / "tools/lock.c100", install / "tools")
        kernel = Path(shutil.copy2(ROOT / "tools/cert.c100", install / "tools"))
        shutil.copy2(ROOT / "tools/derive.c100", install / "tools")
        shutil.copy2(CC.parent / "runtime.o", install / "build")
    shutil.copytree(CC.parent.parent / "std" if STANDALONE else ROOT / "std", install / "std")
    sentinel = work / "invoked"
    hook = work / "clang"
    hook.write_text("#!/bin/sh\n: > invoked\nexit 2\n")
    hook.chmod(0o755)
    offline = dict(os.environ, PATH="", C100_CLANG=str(hook), TMPDIR="/unavailable")
    native = dict(os.environ)
    guarded = dict(native, C100_LLC=str(hook), C100_LD=str(hook))
    help_text = run("--help").stdout
    if STANDALONE:
        assert "run|build --project DIR" in help_text
        assert run("interpret", "--project", ROOT / "examples/project").stdout == "0\n"
    else:
        assert "run --project DIR" in help_text and "build --project DIR" in help_text
    run("run", "--project", ROOT / "examples/project")

    root = work / "tree $(touch invoked)"
    root.mkdir()
    entry = root / "main.c100"
    leaf = root / "leaf.c100"
    pins = root / "entry locks"
    lock = pins / "main.c100.lock"
    output = root / "-out $(touch invoked)"
    create = ("lock", "--project", root.name, "--entry", "-o", pins)
    verify = ("lock", "--project", root.name, "--verify", pins, "--entry")
    check = ("check", "--project", root.name, "--entry")
    command = ("run", "--project", root.name)
    build = ("build", "--project", root.name)
    locked = ("--locked", pins)
    report(*check, status=2)
    for bad in [(*check, "--entry"), (*check, "--json", "--json"), (*check, "--root", root),
                (*check, "--print-result"), (*check, "--derive-cert", "missing"), command[:2], (*command[:2], ""), command, (*command, "--print-result", "--print-result"),
                (*command, "--opt", "2"), (*command, "--root", root), (*command, "--locked", ""),
                (*command, "--async", "task"), (*command, *locked, *locked),
                build, (*build, "-o"), (*build, "-o", ""), (*build, "-o", output, "-o", output),
                (*build, "-o", output, "--opt", "1"), (*build, "-o", output, "--opt", "2", "--opt", "0"),
                (*build, "-o", output, "--host", hook), (*build, "-o", output, "--shared"),
                (*create, "--entry"), create, (*build, "-o", output)]:
        run(*bad, status=2)
    assert not pins.exists() and not output.exists()
    for item in (root, entry):
        alias = work / "linked"
        alias.symlink_to(item)
        run("run", "--project", str(alias) + "///", status=2)
        alias.unlink()
    for prepare in (entry.mkdir, lambda: os.mkfifo(entry), lambda: entry.symlink_to(hook)):
        prepare()
        run(*command, status=2)
        run(*create, status=2)
        run(*build, "-o", output, status=2)
        entry.rmdir() if entry.is_dir() else entry.unlink()
    for invalid in (b"module x;", b"module x; i32 main(i32 a){return a;}", b"module app;\xff",
                    b"module app; #terminates i32 main() #ensures(result==1){return 0;}"):
        entry.write_bytes(invalid)
        ordinary = run("run", Path(root.name) / entry.name, "--root", root.name, status=1)
        assert run(*command, status=1).stderr == ordinary.stderr
        assert run(*check, status=1).stderr == ordinary.stderr
        failed = report(*check, status=1)
        assert failed["diagnostics"] and "certificate" not in failed
        run(*build, "-o", output, status=1)
        run(*create, status=1)
        assert not pins.exists() and not output.exists()

    main = "module demo; import lib; import std.math; i32 main(){return math.clamp(lib.get(),0,1000);}"
    value = "module leaf; pub i32 get(){return 298;}"
    entry.write_text(main)
    leaf.write_text(value)
    lib = root / "lib.c100"
    lib.write_text("module lib; import leaf; pub i32 get(){return leaf.get();}")
    (root / "unrelated.c100").write_text("invalid")
    shutil.copy2(hook, root / "build.sh")
    run(*command, status=42)
    assert not run(*check).stdout
    assert report(*check) == report("check", Path(root.name) / entry.name, "--root", root.name)
    if STANDALONE:
        assert run("interpret", "--project", root.name).stdout == "298\n"
        assert not run(*create).stdout
        assert not run(*verify).stdout
        assert run("interpret", "--project", root.name, *locked).stdout == "298\n"
    else:
        assert "Published 1" in run(*create).stdout
        assert "Verified 1" in run(*verify).stdout
    assert list(pins.iterdir()) == [lock]
    run("lock", entry, "--root", root, "-o", "reference.lock")
    canonical = lock.read_bytes()
    assert canonical == (work / "reference.lock").read_bytes()
    run(*create, status=2)
    assert run(*command, "--print-result", *locked).stdout == "298\n"
    for opt in ("0", "2"):
        run(*build, *locked, "--opt", opt, "-o", output, env=native)
        assert not execute(42)
    original = output.read_bytes()

    # A broken test inventory cannot change entry selection or the lock set.
    (root / "tests").mkdir()
    (root / "tests/main.c100").write_text("invalid")
    run(*verify)
    run(*command, *locked, status=42)
    run(*check[:3], *locked, "--entry")
    run("lock", "--project", root, "-o", work / "tests", status=1)
    extra = pins / "extra"
    extra.touch()
    run(*verify, status=2)
    extra.unlink()
    leaf.write_text(value + "\n")
    assert report(*check, *locked, status=1)["diagnostics"][0]["code"] == "E0304"
    for args in (verify, (*command, *locked), (*build, *locked, "-o", output)):
        assert "E0304" in run(*args, status=1).stderr
    leaf.write_text(value)
    lock.unlink()
    run(*command, *locked, status=2)
    lock.symlink_to(work / "reference.lock")
    run(*command, *locked, status=2)
    lock.unlink()
    lock.write_bytes(canonical)
    linked = work / "linked"
    linked.symlink_to(pins)
    run(*command, "--locked", str(linked) + "/", status=2)
    linked.unlink()

    # Outputs cannot overwrite graph or lock inputs, shadow std.* or
    # invalidate the lock directory. A backend must never be reached here.
    (root / "std").mkdir()
    shadow = root / "std/math.c100"
    protected = [entry, leaf, lib, lock, install / "std/math.c100", driver, planner]
    if STANDALONE:
        protected.extend([kernel, install / "bin/c100-fmt", install / "bin/c100-lsp"])
    else:
        protected.extend([install / "tools/lock.c100", install / "build/runtime.o"])
    for path in protected:
        for dest in (path, linked):
            if dest == linked:
                os.link(path, dest)
            run(*build, *locked, "-o", dest, status=2)
            if dest == linked:
                linked.unlink()
    if STANDALONE:
        linked.symlink_to(pins, target_is_directory=True)
        run(*build, *locked, "-o", linked / "extra", status=2)
        linked.unlink()
        assert not extra.exists()
    linked.symlink_to(output)
    for dest in (linked, root, shadow, extra, work / "absent/bin", str(work / "dir") + "/"):
        run(*build, *locked, "-o", dest, status=2)
    linked.unlink()
    os.mkfifo(linked)
    run(*build, "-o", linked, status=2)
    linked.unlink()
    assert not sentinel.exists() and not shadow.exists() and output.read_bytes() == original

    if STANDALONE:
        # Raw stat output must reach the planner unchanged. A valid
        # prefix or a successful exit cannot make an incomplete probe
        # authorize the backend, even for a previously absent product.
        probe_dir = work / "probe tools"
        probe_dir.mkdir()
        probe = probe_dir / "stat"
        probe.write_text(r"""#!/bin/sh
if [ "$1" = --dereference ]; then
    case $MODE in
        empty) exit 0 ;;
        nul) "$REAL_STAT" "$@"; printf '\000'; exit 0 ;;
        partial) "$REAL_STAT" "$@" | head -n2; exit 0 ;;
        failed) "$REAL_STAT" "$@"; exit 1 ;;
        swapped) exec "$REAL_STAT" "$1" "$2" -- "$5" "$4" "$6" "$7" "$8" ;;
    esac
fi
if [ "$1" = '--printf=%n\0%d %i %f %h %s %.9Y %.9Z\n' ]; then
    case $MODE in
        inputs) exec "$REAL_STAT" "$1" -- "$3" "$4" "$6" "$5" ;;
        stale) "$REAL_STAT" "$@"; exit 1 ;;
    esac
fi
exec "$REAL_STAT" "$@"
""")
        probe.chmod(0o700)
        for mode in ("empty", "nul", "partial", "failed", "swapped", "inputs", "stale"):
            broken = dict(guarded, PATH=str(probe_dir)+os.pathsep+guarded["PATH"],
                          MODE=mode, REAL_STAT=shutil.which("stat"))
            bad = run(*build, *locked, "-o", work / "unbuilt", env=broken, status=2)
            assert "invalid project publication inputs" in bad.stderr
            assert not sentinel.exists() and not (work / "unbuilt").exists()

        # Exercise exact frame bounds, including device IDs, subsecond
        # changes, link counts, directory grants and no-clobber selection.
        def publication(raw, expected=b""):
            result = subprocess.run([planner,"--interpret"],input=b"\0Z"+raw,env={"PATH":""},
                                    timeout=5,capture_output=True)
            assert (result.returncode,result.stdout,result.stderr)==(0 if expected else 2,expected,b""),result
        folder = b" 41c0 2 40 1.000000000 2.000000000\n"
        stamp = b" 81c0 1 42 -1.123456789 3.987654321\n"

        def snapshot(locked, present):
            def batch(rows):
                names = [name+b"\0" for name, _ in rows]
                return b"".join(names)+b"".join(n+r[1] for n,r in zip(names,rows))
            parent = b"7 81"+folder
            followed = [(b"./.",parent),(b"/proc/self/fd/5",parent),
                        (b"c100",b"7 1"+stamp),(b"c100-plan",b"7 2"+stamp),(b"c100-ir",b"7 3"+stamp)]
            files = [(b"source\nroot",b"7 82"+folder)]
            if locked:
                files.append((b"pins",b"7 83"+folder))
            files.append((b"main",b"7 5"+stamp))
            if locked:
                files.append((b"pin",b"7 6"+stamp))
            if present:
                files.append((b"product",b"7 4"+stamp))
            flags = bytes((48+locked,48+present))
            raw = flags+batch(followed)+batch(files)+b"+"
            # Directory size, links and timestamps change during staging.
            receipt = flags+b"".join(row.replace(folder,b" 41c0 ") for _,row in followed+files)+b"+"
            return raw,receipt

        for is_locked in (False,True):
            for present in (False,True):
                raw,saved = snapshot(is_locked,present)
                verdict = b"R" if present else b"N"
                publication(b"B"+raw,saved)
                publication(b"F"+saved+b"\0"+raw,verdict)
                changed = raw.replace(folder,b" 41c0 3 4096 -42.000000000 32.000000000\n")
                publication(b"F"+saved+b"\0"+changed,verdict)
                for other in (raw[:-1],raw+b"x",raw.replace(b"456789",b"456788"),
                              raw.replace(b"7 82",b"7 99"),raw.replace(b"7 83",b"7 99"),
                              raw.replace(b"7 5",b"7 7"),raw.replace(b"7 6",b"7 8"),
                              raw.replace(b"7 4",b"7 9"),raw.replace(b"7 5"+stamp,b"7 5"+stamp.replace(b"987654321",b"987654322")),
                              raw.replace(b"41c0",b"41c1")):
                    if other!=raw:
                        publication(b"F"+saved+b"\0"+other)
                for forged in (saved[:-1],saved+b"x",saved.replace(b"7 5",b"7 6"),saved.replace(b"41c0",b"41c1")):
                    publication(b"F"+forged+b"\0"+raw)
        new,receipt = snapshot(True,False)
        existing,_ = snapshot(True,True)
        publication(b"F"+receipt+b"\0"+existing)
        for invalid in (new.replace(b"7 83",b"7 81"),new.replace(b"7 81",b"7 80",1),
                        new.replace(b"7 82",b"7 0"),new.replace(b"7 82",b"7 18446744073709551616"),
                        new.replace(b"41c0",b"81c0"),new.replace(b"81c0",b"a1ff"),
                        new.replace(b".123456789",b".12345678"),new.replace(b" 42 ",b" 0 "),
                        new.replace(b"7 5"+stamp,b""),new.replace(b"7 6"+stamp,b""),
                        new.replace(b".000000000",b".00000000"),new.replace(b" 2 40 ",b" 0 40 "),
                        new.replace(b"main\0pin\0",b"pin\0main\0"),new.replace(b"source\nroot",b"root",1),
                        existing.replace(b" 1 42",b" 2 42"),existing.replace(b" 42 ",b" \x0042 ")):
            publication(b"B"+invalid)
            publication(b"F"+receipt+b"\0"+invalid)

    # Simulate concurrent edits after IR generation. Produce an executable
    # in the private staging directory so the driver reaches publication.
    fake = work / "backend"
    destination = "$7" if STANDALONE else "$3"
    fake.write_text(f'#!/bin/sh\ncp /bin/true "{destination}" || exit 1\nprintf " " >> "$EDIT"\n')
    backend = {"C100_LD" if STANDALONE else "C100_CLANG": str(fake)}
    fake.chmod(0o755)
    for path in (entry, leaf, lock, output):
        before = path.read_bytes()
        changed = dict(native, EDIT=str(path), **backend)
        status = 1 if STANDALONE and path == leaf else 2
        rejected = run(*build, *locked, "-o", output, env=changed, status=status)
        if status == 1:
            assert "E0304" in rejected.stderr, rejected
        assert path.read_bytes() == before + b" "
        path.write_bytes(before)
        assert output.read_bytes() == original and not list(root.glob(".c100-*"))
        assert not list(root.glob(".c100.*"))

    if STANDALONE:
        # A run must not execute the linked product after an input changes.
        # Check a real launched-program sentinel, including for an async-only
        # entry. Entry bodies may change between runs under the same lock.
        launch = work / "link run"
        launch.write_text('#!/bin/sh\ncp "$STUB" "$7" || exit 1\nprintf " " >> "$EDIT"\n')
        launch.chmod(0o700)
        for task in ((), ("--async", "read", "--input-hex", "ff")):
            if task:
                entry.write_text(main.replace("i32 main()", "async i32 read()"))
            for flags in ((), locked):
                for path in (entry, leaf, lock) if flags else (entry, leaf):
                    before = path.read_bytes()
                    changed = dict(native, C100_LD=str(launch), STUB=str(hook), EDIT=str(path), TMPDIR=str(work))
                    rejected = run(*command, *flags, *task, env=changed, status=1 if path == leaf else 2)
                    reason = {entry: "project entry changed", lock: "project lock changed", leaf: "E0304"}
                    assert reason[path] in rejected.stderr, rejected
                    assert path.read_bytes() == before + b" "
                    assert not sentinel.exists() and not list(work.glob(".c100.*"))
                    path.write_bytes(before)
                assert run(*command, *flags, *task, "--print-result").stdout == "298\n"
        entry.write_text(main)

        # A replacement root or lock directory can contain the same
        # bytes. A renamed parent must still receive scratch cleanup.
        product_dir = work / "products"
        product_dir.mkdir()
        swap = work / "replace during link"
        swap.write_text("""#!/bin/sh
set -eu
cp /bin/true "$7"
mv -- "$SWAP" "$SAVED"
if [ "$SWAP" = "$PRODUCTS" ]; then mkdir "$SWAP"; else cp -a "$SAVED" "$SWAP"; fi
""")
        swap.chmod(0o700)
        for changed in (root, pins, product_dir):
            saved = work / "previous tree"
            env = dict(native,C100_LD=str(swap),SWAP=str(changed),SAVED=str(saved),PRODUCTS=str(product_dir))
            rejected = run(*build,*locked,"-o",product_dir/"new",env=env,status=2)
            assert "project input, destination or compiler changed" in rejected.stderr, rejected
            assert not list(product_dir.iterdir())
            if changed == product_dir:
                assert not list(saved.iterdir())
            shutil.rmtree(changed)
            saved.rename(changed)

        # A new inode with the same bytes and mtime is still a different
        # file from the one checked before translation.
        for changed in (entry,lock):
            saved = work / "previous input"
            original_input = changed.read_bytes()
            env = dict(native,C100_LD=str(swap),SWAP=str(changed),SAVED=str(saved),PRODUCTS=str(product_dir))
            rejected = run(*build,*locked,"-o",product_dir/"new",env=env,status=2)
            assert "project input, destination or compiler changed" in rejected.stderr, rejected
            assert changed.read_bytes()==original_input and changed.stat().st_ino!=saved.stat().st_ino
            assert not list(product_dir.iterdir())
            saved.replace(changed)

        # Insert a competing output after the final stat, at the actual
        # rename. A skipped no-clobber move is not a successful publish.
        competitor = work / "competing product"
        tools = work / "publication tools"
        tools.mkdir()
        mover = tools / "mv"
        mover.write_text('#!/bin/sh\nprintf winner > "$COMPETING"\nexec "$REAL_MV" "$@"\n')
        mover.chmod(0o755)
        race = dict(native, PATH=str(tools) + os.pathsep + native["PATH"],
                    REAL_MV=shutil.which("mv"), COMPETING=str(competitor))
        run(*build, *locked, "-o", competitor, env=race, status=2)
        assert competitor.read_bytes() == b"winner"
        assert not list(work.glob(".c100.*"))

    # Entry bodies are intentionally editable under the ordinary lock.
    entry.write_text(main.replace("math.clamp(lib.get(),0,1000)", "-1"))
    assert run(*command, *locked, "--print-result").stdout == "-1\n"
    entry.write_text(main.replace("return math", "#check(false);return math"))
    run(*verify)
    assert report(*check, *locked)["ok"]  # never execute the trapping body
    trap = run(*command, *locked, status=101).stderr
    assert trap.startswith("T") and " at [" in trap
    run(*build, *locked, "-o", output, env=native)
    assert execute(101) == trap

    # Check, run and build gate on exactly the same selected root rules.
    # Changes to the entry body leave import pins valid.
    fn = ("#pure u32 midpoint(u32 a,u32 b) #requires(a<=b) "
          "#ensures(a<=result && result<=b){return a+(b-a)/2;} ")
    source = main + fn + fn.replace("midpoint", "third").replace("/2", "/3")
    entry.write_text(source)
    mid, third = work / "midpoint pin", work / "third pin"
    rule = "ordered-quotient-v1"
    first = ("--require-cert", "midpoint@" + rule, mid)
    second = ("--require-cert", "third@" + rule, third)
    both = first + second
    for name, evidence in (("midpoint", mid), ("third", third)):
        run("prove", entry, "--root", root, "--certify", name, "-o", evidence)
    saved = third.read_bytes()
    ordinary = ("check", Path(root.name) / entry.name, "--root", root.name, "--locked", lock)
    for flags in (first, both):
        result = report(*check, *flags, *locked)
        assert result == report(*ordinary, *flags)
        assert result["certificate"] == "checked" and not result["native_code"]
    assert result["certificates"] == [dict(function=n, status="checked", requiredRule=rule)
                                      for n in ("midpoint", "third")]
    assert run(*command, *locked, *both, "--print-result").stdout == "298\n"
    for opt in ("0", "2"):
        run(*build, "--opt", opt, *first, *locked, "-o", output, *second, env=native)
        assert not execute(42)
    original = output.read_bytes()

    for args in (check, command, (*build, "-o", output)):
        for bad in (first + first, first + ("--require-cert", "midpoint", mid),
                    ("--require-cert", "midpoint@unknown-rule", mid), ("--require-cert", "midpoint")):
            run(*args, *bad, status=2)
    run(*check[:3], *first, status=2)  # default test-root command has no entry
    run(*check, "--require-cert", "midpoint", lock, status=1)
    for path in (mid, third, kernel):
        os.link(path, linked)
        for dest in (path, linked):
            run(*build, *locked, *both, "-o", dest, status=2)
        linked.unlink()
    for path in (third, kernel):
        before = path.read_bytes()
        changed = dict(native, EDIT=str(path), **backend)
        run(*build, *locked, *both, "-o", output, env=changed, status=2)
        assert path.read_bytes() == before + b" " and output.read_bytes() == original
        path.write_bytes(before)

    wrong = first + ("--require-cert", "third@branch-selection-v1", third)
    for flags, status in ((wrong, 1), (both, 1), (both, 2)):
        if flags == both:
            third.unlink()
            if status == 1:
                third.write_bytes(mid.read_bytes())
        result = report(*check, *locked, *flags, status=status)
        assert result == report(*ordinary, *flags, status=status)
        assert result["diagnostics"][0]["code"] == "E0700"
        assert [row["status"] for row in result["certificates"]] == [
            "checked", "rejected" if status == 1 else "tool failure"]
        run(*command, *locked, *flags, status=status)
        run(*build, *locked, *flags, "-o", output, status=status)
        assert not sentinel.exists() and output.read_bytes() == original
    absent = first + ("--require-cert", "absent", third)
    assert report(*check, *locked, *absent, status=1) == report(*ordinary, *absent, status=1)
    entry.write_text(source.replace("/2", "/4"))
    rows = report(*check, *locked, *both, status=1)["certificates"]
    assert [r["status"] for r in rows] == ["rejected", "skipped"]
    entry.write_text(source)
    leaf.write_text(value + "\n")
    result = report(*check, *locked, *both, status=1)
    assert "certificate" not in result and result["diagnostics"][0]["code"] == "E0304"
    leaf.write_text(value)
    third.write_bytes(saved)
    assert report(*check, *locked, *both)["ok"]

    # A damaged planner cannot claim success without selecting the entry.
    if STANDALONE:
        # An installed planner that exits successfully without emitting
        # a plan must fail before any execution, checking or publication.
        planner.write_text("#!/bin/sh\nexit 0\n")
        run(*command, status=2)
        assert not run(*check, *both, "--json", status=2).stdout
    else:
        planner.write_text(planner.read_text().replace("return io_case(0, 9, 0) == 0;", "return true;"))
        run(*command, status=2)
        report(*check, *both, status=2)
    run(*verify, status=2)
    run(*build, "-o", output, status=2)
    assert output.read_bytes() == original and not sentinel.exists()
print("Project entry checks, locks, certificate requirements, runs and guarded native builds passed")
