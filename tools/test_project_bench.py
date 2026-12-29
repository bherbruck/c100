"""Locked edit trials, private overlays, replay gates and comparable distributions."""
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
STANDALONE = sys.argv[1:2] == ["--standalone"]
if STANDALONE:
    del sys.argv[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve(strict=True)
LLVM = Path(sys.argv[2]).resolve(strict=True) if len(sys.argv) > 2 else None
RULE = "ordered-quotient-v1"
MID = ("#pure u32 midpoint(u32 a,u32 b) #requires(a<=b) "
       "#ensures(a<=result && result<=b){return a+(b-a)/2;}\n")
BASE = ("module app; import lib;\n" + MID + MID.replace("midpoint", "third").replace("/2", "/3") +
        "i32 changed(i32 n){return lib.inc(n)+2;} i32 entry(i32 n){return changed(n);}"
        "async i32 later(){await yield_now();return entry(39);} i32 main(){#check(false);return 0;}")


def run(*args, status=0, env=None):
    p = subprocess.run([driver, *args], env=env or offline, cwd=work,
                       timeout=90, capture_output=True, text=True)
    assert p.returncode == status, (args, p.returncode, p.stdout, p.stderr)
    if status:
        assert not p.stdout and p.stderr, p
        return p.stderr
    assert not p.stderr, p
    return p.stdout


def bench(*args, env=None):
    data = json.loads(run("bench", *args, env=env))
    n = data["samples"]
    if STANDALONE:
        assert data["engine"] == ("standalone-native" if "--native" in args else "standalone-vm")
        assert data["schema"] == 1 and len(data["ready_us"]) == n
        assert sum(data["times_us"]) == sum(data["phase_totals_us"].values())
        assert sum(data["ready_us"]) + data["phase_totals_us"]["execute"] == sum(data["times_us"])
        assert not data["totals"]["proof_reused"]
    else:
        assert len(data["thread_cpu_ns"]) == n and min(data["thread_cpu_ns"]) >= 0
        phases = data["phases_ns"]
        assert set(phases) == {"parse","check","verify","lower","prepare","execute"}
        assert all(len(series) == n and min(series) >= 0 for series in phases.values())
        assert [sum(row)//1000 for row in zip(*phases.values())] == data["times_us"]
    times = sorted(data["times_us"])
    assert len(times) == n and times[0] >= 0
    assert times[(n-1)//2] == data["p50_us"]
    assert times[(95*n-1)//100] == data["p95_us"]
    assert len(data["cold_us"]) == 2 and min(data["cold_us"]) >= 0
    assert data["peak_rss_kib"] > 0
    return data


def image():
    return {p: (p.stat().st_ino, p.stat().st_ctime_ns, p.read_bytes())
            for p in work.rglob("*") if p.is_file()}


def installed_rules():
    import test_certificate_matrix as matrix

    # Use the public registry. The legacy scan format only supports
    # replay. Keep the body under proof intact and edit a separate
    # function so every project returns two independent scalar answers.
    cases = matrix.matrix(matrix.registry())
    for rule, (name, source) in cases.items():
        if rule == matrix.LEGACY:
            continue
        directory = work / rule
        directory.mkdir()
        text = (ROOT / source).read_text().replace("module std.", "module ", 1)
        if not re.search(r"\bi32\s+main\s*\(", text):
            text += "\ni32 main(){return 0;}\n"
        if "import accuracy;" in text:
            shutil.copy2(ROOT / source.with_name("accuracy.c100"), directory)
        text += "\ni32 edit_probe(){return 53180;}\n"
        (directory / "main.c100").write_text(text)
        selector = name + "@" + rule
        args = ("--project", directory, "--replace", "53180", "53181",
                "--samples", "1", "--warmup", "0", "--call", "edit_probe")
        row = bench(*args[:2], "--derive-cert", selector, *args[2:])
        assert row["results"] == [53180, 53181] and row["totals"]["certificate_replays"] == 1, row
        assert row["project"]["requirements"] == [
            dict(function=name, evidence="derived", requiredRule=rule)], row
        # Supplying a nonexistent file must never trigger derivation.
        run("bench", *args[:2], "--require-cert", selector, directory / "missing", *args[2:], status=2)
    print(f"Derived and replayed {len(cases)-1} current rules in project benchmarks")


with tempfile.TemporaryDirectory(prefix='edit "$ offline" ') as tmp:
    work = Path(tmp)
    if STANDALONE:
        driver = CC
    else:
        install = work / "toolchain"
        (install / "build").mkdir(parents=True)
        tools = install / "tools"
        tools.mkdir()
        driver = Path(shutil.copy2(CC, install / "build/c100"))
        for obj in ("shared.o", "task.o"):
            shutil.copy2(CC.parent / obj, install / "build")
        for name in ("accept", "bench", "lock", "cert", "derive"):
            shutil.copy2(ROOT / "tools" / (name + ".c100"), tools)
    root = work / "app $(touch invoked)"
    root.mkdir()
    hook = root / "build.sh"
    hook.write_text("#!/bin/sh\n: > invoked\nexit 2\n")
    hook.chmod(0o755)
    offline = dict(os.environ, PATH="", C100_CLANG=str(hook))
    if STANDALONE:
        utilities = work / "offline tools"
        utilities.mkdir()
        for name in ("cp", "cat", "cmp", "dd", "mkdir", "mktemp", "mv", "rm", "stat", "wc", "rmdir"):
            (utilities / name).symlink_to(shutil.which(name))
        offline.update(PATH=str(utilities), TMPDIR=str(work), C100_OPT="off")
    assert "bench --project DIR" in run("--help")
    demo = ("--project", ROOT / "examples/project", "--replace", "42) == 42", "41) == 41")
    assert bench(*demo, "--samples", "1", "--call", "main")["project"]["entry"] == "main.c100"

    src = root / "main.c100"
    lib = root / "lib.c100"
    dep = root / "leaf.c100"
    pins = work / "reviewed locks"
    proof = work / "midpoint proof"
    project = ("--project", root.name)
    locked = ("--locked", pins)
    edit = ("--replace", "inc(n)+2", "inc(n)+4")
    call = ("--call", "entry", "39")
    counts = ("--samples", "4", "--warmup", "1")
    supplied = ("--require-cert", "midpoint@" + RULE, proof)
    derived = ("--derive-cert", "third@" + RULE)
    policy = (*locked, *supplied, *derived)
    for bad in [("--project",), ("--project", ""), (*project, *edit, *call),
                (*project, "--root", root, *edit, *call), (*project, "--locked", "", *edit, *call),
                (*project, *locked, *locked, *edit, *call), (*project, *edit, *call, *locked),
                (*project, *supplied, *supplied, *edit, *call), (*project, *edit, "--host", hook, *call),
                (*project, "--derive-cert", "midpoint@unknown", *edit, *call),
                (*project, "--samples", "257", *edit, *call), (*project, "--warmup", "65", *edit, *call)]:
        run("bench", *bad, status=2)
    src.symlink_to(hook)
    run("bench", *project, *edit, *call, status=2)
    src.unlink()
    src.write_text(BASE)
    lib.write_text("module lib; import leaf; pub i32 inc(i32 n){return leaf.add(n);}")
    dep.write_text("module leaf; pub i32 add(i32 n){return n+1;}")
    (root / "alt.c100").write_text("module alt;")
    run("lock", *project, "--entry", "-o", pins)
    run("prove", src, "--certify", "midpoint", "-o", proof)
    before = image()
    raw = bench(*project, *counts, *edit, *call)
    assert raw["project"] == dict(entry="main.c100", locked=False, requirements=[],
                                  result_bits=["000000000000002a", "000000000000002c"]), raw
    for file_pin in ((), ("--locked", pins / "main.c100.lock")):
        single = bench(src, "--root", root, *counts, *file_pin, *edit, *call)
        assert "project" not in single and single["totals"] == raw["totals"]
        assert image() == before
    if STANDALONE:
        # The installed planner accepts one requirement per trial. Test both
        # kinds against the same transitive graph and the same edit.
        native = ("--native", *(Path(shutil.which(os.environ.get("C100_"+name, name.lower()))).resolve()
                                for name in ("LLC", "LD")))
        change_claim = ("--replace", ")/2", ")/4", "--call", "midpoint", "40", "48")
        midpoint = ("--derive-cert", "midpoint@" + RULE)
        for guard, name, mode in ((supplied, "midpoint", "supplied"), (derived, "third", "derived")):
            row = bench(*project, *edit, *locked, *guard, *counts, *call)
            assert row["project"] == dict(entry="main.c100", locked=True, result_bits=raw["project"]["result_bits"],
                requirements=[dict(function=name, evidence=mode, requiredRule=RULE)]), row
            assert row["totals"]["certificate_replays"] == 4
            assert row["totals"]["semantic_checked"] == 32 and row["reused"] == [0]*4
            row = bench(*project, *locked, *edit, *guard, *counts, "--call", "later")
            assert row["results"] == [42, 44]
        for invalid in (policy, (*midpoint, *derived), (*midpoint, *supplied),
                        ("--derive-cert", "unknown"), ("--derive-cert", "midpoint@branch-selection-v1")):
            run("bench", *project, *invalid, *edit, *counts, *call, status=2)
        assert image() == before
        # The live native profile excludes async declarations.
        run("bench", *project, *locked, *midpoint, *edit, *native, *counts, *call, status=2)
        src.write_text(BASE[:BASE.index("async")] + "i32 main(){return 0;}")
        before = image()
        for backend in ((), native):
            change = (*locked, *change_claim[:3], *backend, *counts, *change_claim[3:])
            data = bench(*project, *midpoint, *change)
            assert data["results"] == [44, 42] and data["totals"]["certificate_replays"] == 4
            assert data["reused"] == [0]*4
            run("bench", *project, *supplied, *change, status=2)
            run("bench", *project, *midpoint, *locked, "--replace", ")/2", ")/0",
                *backend, *counts, *call, status=2)
        assert image() == before
        dep.write_text(dep.read_text() + " ")
        run("bench", *project, *locked, *edit, *midpoint, *counts, *call, status=2)
        dep.write_bytes(before[dep][-1])
        src.write_text(BASE)
        assert not (work / "invoked").exists()
    else:
        (root / "tests").mkdir()
        (root / "tests/invalid.c100").write_text("invalid")
        before = image()
        expected = dict(entry="main.c100", locked=True, result_bits=raw["project"]["result_bits"],
                        requirements=[dict(function="midpoint", evidence="supplied", requiredRule=RULE),
                                      dict(function="third", evidence="derived", requiredRule=RULE)])
        modes = [("interpreter", (), offline), ("clang", ("--native",), dict(os.environ))]
        if LLVM:
            modes.append(("llvm", ("--native", "--llvm-lib", LLVM), dict(os.environ, C100_CLANG=str(hook))))
        for engine, opts, environment in modes:
            result = bench(*project, *edit, *policy, *counts, *opts, *call, env=environment)
            assert result["engine"] == engine and result["project"] == expected, result
            totals = result["totals"]
            assert totals["certificate_replays"] == 8 and totals["semantic_checked"] == 4, totals
            assert totals["semantic_reused"] == totals["ir_reused"] == 28, totals
            if opts:
                assert totals["native_emitted"] == 4 and not totals["native_full"], totals
            async_result = bench(*project, *locked, *opts, *edit, "--samples", "2", "--warmup", "0",
                                 "--call", "later", env=environment)
            assert async_result["project"]["result_bits"] == expected["result_bits"]
            assert image() == before

        # An unselected claim cannot prove the edit. Construction follows both
        # typed candidates while supplied evidence stays immutable.
        change_claim = ("--replace", ")/2", ")/4", "--call", "midpoint", "40", "48")
        data = bench(*project, *locked, *counts, "--derive-cert", "midpoint@" + RULE, *change_claim)
        assert [int(x, 16) for x in data["project"]["result_bits"]] == [44, 42]
        assert "E0700" in run("bench", *project, *locked, *supplied, "--native", *change_claim, status=1)
        assert "E0700" in run("bench", *project, *edit, "--require-cert",
                             "midpoint@branch-selection-v1", proof, *call, status=1)
        assert "E0700" in run("bench", *project, *edit, "--require-cert",
                             "midpoint", work / "absent", *call, status=2)
        assert "E0304" in run("bench", *project, *locked, "--replace", "import lib;",
                             "import alt;import lib;", *call, status=1)
        assert "imports changed" in run("bench", *project, "--replace", "import lib;",
                                       "import alt;import lib;", *call, status=2)
        assert "interface" in run("bench", *project, "--replace", "i32 entry",
                                 "i32 extra(){return 1;} i32 entry", *call, status=2)
        run("bench", *project, "--replace", "i32 main()", "i32 other()", *call, status=1)
        run("bench", *project, *locked, "--replace", "inc(n)+2", "inc(n)+missing", *call, status=1)
        assert "T0003" in run("bench", *project, *locked, *edit, "--call", "main", status=101)
        assert image() == before
        dep.write_text(dep.read_text() + " ")
        assert "E0304" in run("bench", *project, *policy, "--native", *edit, *call, status=1)
        dep.write_bytes(before[dep][-1])
        alias = work / "alias"
        alias.symlink_to(pins)
        run("bench", *project, "--locked", str(alias) + "/", *edit, *call, status=2)
        assert not (work / "invoked").exists()

    # Pin all 256 answers for a predicate calling an imported helper.
    # Swapping A for B keeps the set size but changes the exact claim.
    predicate = work / "predicate"
    predicate.mkdir()
    (predicate / "digits.c100").write_text(
        "module digits; pub bool digit(u8 n){return n>=48 && n<=57;}")
    app = predicate / "main.c100"
    app.write_text("module app; import digits; bool accepts(u8 c){return digits.digit(c)||c==65;}"
                   "i32 decode(u8 c){if(accepts(c)){return 1;}return 0;} i32 main(){return 0;}")
    masks = [f"{sum(1 << n for n in [*range(48, 58), extra]):064x}" for extra in (65, 66)]
    selectors = ["accepts@byte-predicate-v1=" + mask for mask in masks]
    evidence = work / "accepts.proof"
    predicate_pins = work / "predicate locks"
    run("lock", "--project", predicate, "--entry", "-o", predicate_pins)
    run("prove", app, "--certify", "accepts", "-o", evidence)
    fixed = ("--project", predicate, "--locked", predicate_pins, "--samples", "2", "--warmup", "0")
    change_caller = ("--replace", "return 1;", "return 2;", "--call", "decode", "65")
    change_set = ("--replace", "c==65", "c==66", "--call", "decode", "65")
    before = image()
    def rejected(*args, message="E0700"):
        err = run("bench", *args, status=2 if STANDALONE else 1)
        assert ("project benchmark failed" if STANDALONE else message) in err, err

    for flag, tail in (("--require-cert", (evidence,)), ("--derive-cert", ())):
        data = bench(*fixed, flag, selectors[0], *tail, *change_caller)
        assert data["project"]["requirements"][0]["requiredRule"] == "byte-predicate-v1=" + masks[0]
        assert [int(x, 16) for x in data["project"]["result_bits"]] == [1, 2]
        assert data["totals"]["certificate_replays"] == 2
        rejected(*fixed, flag, selectors[1], *tail, *change_caller)
        rejected(*fixed, flag, selectors[0], *tail, *change_set)
        run("bench", *fixed, flag, selectors[0][:-1], *tail, *change_caller, status=2)
    unpinned = bench(*fixed, "--derive-cert", "accepts@byte-predicate-v1", *change_set)
    assert [int(x, 16) for x in unpinned["project"]["result_bits"]] == [1, 0]
    # The edited side matches the new pin. The original must still fail.
    rejected(*fixed, "--derive-cert", selectors[1], *change_set, message="original input failed")
    assert image() == before

    if STANDALONE:
        installed_rules()
    else:
        # The host checks a complete schedule, both ranks and entry selection.
        planner = tools / "accept.c100"
        coordinator = tools / "bench.c100"
        for path, old, new in ((planner, "return io_case(0, 9, 0) == 0;", "return true;"),
                               (coordinator, "i < warm", "i < 0"),
                               (coordinator, "1 - i % 2", "1"),
                               (coordinator, "select_time(count, (count + 1) / 2)", "2147483647")):
            text = path.read_text()
            assert old in text
            path.write_text(text.replace(old, new))
            run("bench", *project, *counts, *edit, *call, status=2)
            path.write_text(text)

        # Simulate a save during the link. A valid ELF produced against
        # outdated bytes cannot authorize an answer or a partial distribution.
        backend = work / "backend"
        backend.write_text('#!/bin/sh\n"$REAL_CLANG" "$@" || exit $?\nprintf " " >> "$EDIT"\n')
        backend.chmod(0o755)
        for path in (src, dep, pins / "main.c100.lock", proof, tools / "cert.c100",
                     tools / "derive.c100", planner, tools / "lock.c100", coordinator):
            original = path.read_bytes()
            env = dict(os.environ, C100_CLANG=str(backend), EDIT=str(path),
                       REAL_CLANG=os.environ.get("C100_CLANG", "clang"))
            err = run("bench", *project, "--native", *policy, *edit, "--samples", "1", "--warmup", "0",
                      *call, status=2, env=env)
            assert "stale" in err and path.read_bytes().startswith(original + b" "), err
            path.write_bytes(original)
    assert src.read_text() == BASE and not (work / "invoked").exists()
print("Project benchmark passed locks, proof derivation and replay, reference answers and ranks")
