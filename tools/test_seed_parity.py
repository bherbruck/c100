"""Check isolated files, module literals or imported graphs from the independent suite.

These are static test inputs, including incomplete source fragments. Never
import Python test modules. Execution is opt-in. The interpreters and
installed native programs receive no foreign adapters or host input.
Use --imports --zero HOSTED --cli INSTALLED for a separate
comparison over standard modules, repository sources and static graph variants.
Each local dependency comes from the same source tree or Python file.
Ambiguous literals produce separate combinations, including malformed
graphs. No Python assignments, substitutions or calls are evaluated.
Use --report FILE for the exact origins of differences. --require-parity
also fails on revision-only mismatches after an identical first diagnostic.
"""
import argparse
import ast
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


# These literals are part of the same static sweep as the compiler tests.
# Both main and run must be executed. The comment must never select ghost.
ENTRY_ALIASES = b"""module alias_entry;
type Count=i32;
type Answer=u32;
// async i32 ghost()
Count main(){return -41;}
async Answer run(){await yield_now();return 42;}
"""
ENTRY_DEPENDENCY = b"""module result_alias;
pub type Count=i32;
pub Count answer(){return 42;}
pub async Count later(i32 d){await yield_now();return 42/d;}
"""
IMPORTED_ENTRY = b"""module imported_entry;
import result_alias;
result_alias.Count main(){return result_alias.answer();}
async result_alias.Count resume(){return await result_alias.later(1);}
async result_alias.Count fail(){return await result_alias.later(0);}
"""


def literals(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (bytes, str)):
            yield f"{path.name}:{node.lineno}", node.value


# Keep shipped inputs in separate coverage groups. A new test literal
# should never hide the loss of a real application or tool.
TREES = {"examples": "example", "tests": "test", "bench": "benchmark", "tools": "tool",
         "compiler": "compiler"}


def isolated_files():
    for tree in TREES:
        for path in sorted((ROOT / tree).rglob("*.c100")):
            data = path.read_bytes()
            if not headers(data)[1]:
                yield str(path.relative_to(ROOT)), data


def combined_variants():
    """Feed the exact issue #4 scale fixtures to every library parity check."""
    original = (ROOT / "bench/combined.c100").read_bytes()
    marker = b"    i32 op ="
    assert original.count(marker) == 1
    # The 353-slot original already runs through isolated_files(). Match
    # combined_scale.py without importing executable benchmark code.
    for slots in (1023, 1024, 1025, 1152, 2400):
        padding = b"    #check(true);\n" * (slots - 353)
        yield f"generated-combined-{slots}", original.replace(marker, padding + marker)


def sources():
    # Count each source file at its own path. Give files precedence over
    # identical test literals, which have no separate file identity.
    seen = set()
    for origin, data in isolated_files():
        seen.add(data.decode())
        yield origin, data
    # Computed strings do not appear as complete Python literals.
    # Keep the capacity cases in the full differential pass, including
    # token positions, bindings and verified library IR.
    for index, data in enumerate(ARRAY_PARAMETERS):
        if data.decode() not in seen:
            seen.add(data.decode())
            yield f"generated-array-{index}", data
    yield "generated-accessors", accessor_library()
    for origin, data in combined_variants():
        assert data.decode() not in seen, origin
        seen.add(data.decode())
        yield origin, data
    for path in sorted((ROOT / "tools").glob("test*.py")):
        for origin, text in literals(path):
            if isinstance(text, bytes):
                try:
                    text = text.decode()
                except UnicodeDecodeError:
                    continue
            if (not re.match(r'^\s*module\s+\w+\s*;', text)
                    or ('}' not in text and '#extern' not in text)
                    or 'import ' in text or '\0' in text or text in seen):
                continue
            seen.add(text)
            yield origin, text.encode()


# Only collect names for staging files. Both compilers parse the original
# bytes, including malformed declarations, comments and incomplete snippets.
NAME = rb'[A-Za-z_][A-Za-z_0-9]*(?:\s*\.\s*[A-Za-z_][A-Za-z_0-9]*)*'
MODULE = re.compile(rb'\s*module\s+(' + NAME + rb')\s*;')
IMPORT = re.compile(rb'\bimport\s+(' + NAME + rb')\s*;')
ENTRY = "@entry.c100"  # Cannot alias a legal module path.


def headers(data):
    plain = re.sub(rb'//[^\n]*|/\*[\s\S]*?(?:\*/|\Z)', b' ', data)
    module = MODULE.match(plain)
    if not module:
        return None, ()

    def compact(word):
        return b"".join(word.split()).decode("ascii")
    # Include a partial import as a negative input even without a full name.
    names = tuple(compact(name) for name in IMPORT.findall(plain))
    return compact(module[1]), names or (("",) if re.search(rb'\bimport\b', plain) else ())


def variants(origin, data, modules):
    """Expand same-file alternatives, binding each local module only once."""
    root, imports = headers(data)
    if not imports:
        return

    def expand(pending, bound, files, label):
        if not pending:
            yield label, files
            return
        name, *rest = pending
        if name in bound or name.startswith("std.") or name not in modules:
            # Leave a missing module absent. Never look outside this fixture.
            yield from expand(rest, bound, files, label)
            return
        path = name.replace(".", "/") + ".c100"
        for content, location in modules[name].items():
            _, more = headers(content)
            yield from expand(rest + list(more), bound | {name}, {**files, path: content},
                              f"{label} + {location}")
    yield from expand(imports, {root}, {ENTRY: data}, origin)


def import_cases():
    """Probe the standard modules and stage source files and literal graphs."""
    for path in sorted((ROOT / "std").rglob("*.c100")):
        relative = path.relative_to(ROOT)
        name = ".".join(relative.with_suffix("").parts)
        # Avoid contributing a new partial C100 literal to this sweep.
        probe = "probe"
        yield "std", str(relative), {ENTRY: f"module {probe}; import {name};\n".encode()}

    for tree, group in TREES.items():
        samples = {p: p.read_bytes() for p in sorted((ROOT / tree).rglob("*.c100"))}
        for src, data in samples.items():
            if not headers(data)[1]:
                continue
            # Project tests and support libraries import from the project root.
            # Tools refer to each other by their qualified tools.* names.
            base = src.parent
            if tree == "tools":
                base = ROOT
            elif tree == "examples" and base.name in ("tests", "support"):
                base = base.parent
            modules = {}
            for path, content in samples.items():
                if path.is_relative_to(base):
                    name = ".".join(path.relative_to(base).with_suffix("").parts)
                    modules[name] = {content: str(path.relative_to(ROOT))}
            for origin, files in variants(str(src.relative_to(ROOT)), data, modules):
                yield group, origin, files

    for path in sorted((ROOT / "tools").glob("test*.py")):
        modules = {}
        entries = []
        for origin, value in literals(path):
            data = value.encode() if isinstance(value, str) else value
            module, imports = headers(data)
            if module:
                modules.setdefault(module, {}).setdefault(data, origin)
            if imports:
                entries.append((origin, data))
        for origin, data in entries:
            for label, files in variants(origin, data, modules):
                yield "literal", label, files


def compare_wording(code, messages, actual_messages, origin, digest, wording, wording_gaps):
    assert len(messages) == len(actual_messages) == 1
    if messages == actual_messages:
        wording[code] += 1
    else:
        assert code not in ("E0001", "E0100"), (origin, actual_messages, messages)
        wording_gaps.append(dict(origin=origin, sha256=digest.hex(), code=code,
                                 reference=messages[0], standalone=actual_messages[0]))


def compare_secondary(expected, actual, origin, digest, counts, differences):
    if not expected and not actual:
        return
    if expected != actual:
        differences.append(dict(origin=origin, sha256=digest.hex(), reference=expected, standalone=actual))
        return
    counts["inputs"] += 1
    counts["diagnostics"] += len(expected)


def compare_imports(zero, cli, work, opt=None, vm=False, native=False):
    emission, execution = Counter(), Counter()
    debug, optimized = Counter(), Counter()
    counts = Counter()
    groups = {name: Counter() for name in ("std", *TREES.values(), "literal")}
    outcomes = {"reference": Counter(), "standalone": Counter()}
    tasks = Counter()
    binding_totals = Counter()
    frames = Counter()
    secondary, differences = Counter(), []
    wording = Counter()
    wording_gaps = []
    changed_revisions = 0
    token_totals = Counter()
    libraries = Counter()
    gaps = []
    seen = set()
    corpus = hashlib.sha256()
    # Standard dependencies are supplied by the installations, never
    # shadowed by synthetic project files. Require matching source inputs.
    for path in sorted((ROOT / "std").rglob("*.c100")):
        rel = path.relative_to(ROOT)
        data = path.read_bytes()
        for tool in (zero, cli):
            assert (tool.parent.parent / rel).read_bytes() == data, (tool, rel)
        corpus.update(hashlib.sha256(str(rel).encode() + b"\0" + data).digest())
    for group, origin, files in import_cases():
        identity = hashlib.sha256()
        for name, data in sorted(files.items()):
            identity.update(hashlib.sha256(name.encode() + b"\0" + data).digest())
        digest = identity.digest()
        if (group, digest) in seen:
            continue
        seen.add((group, digest))
        corpus.update(group.encode() + digest)
        with tempfile.TemporaryDirectory(dir=work) as directory:
            root = Path(directory)
            for name, data in files.items():
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            args = ["check", root / ENTRY, "--root", root, "--json"]
            try:
                contexts, messages = [], []
                notes, observed_notes = [], []
                conflicts, actual_conflicts = [], []
                actual_contexts, actual_messages = [], []
                revision, expected = check([zero, *args], files=files,
                                           specializations=contexts, primary=messages, secondary=notes, conflicts=conflicts)
                actual, got = check([cli, *args], files=files,
                                    specializations=actual_contexts, primary=actual_messages, secondary=observed_notes, conflicts=actual_conflicts)
                compare_secondary(notes, observed_notes, origin, digest, secondary, differences)
                assert actual_conflicts == conflicts, (origin, actual_conflicts, conflicts)
                assert actual_contexts == contexts, (origin, actual_contexts, contexts)
                if contexts:
                    frames["inputs"] += 1
                    frames["callers"] += len(contexts)
                if expected and expected == got:
                    compare_wording(expected[0], messages, actual_messages, origin, digest,
                                    wording, wording_gaps)
                data = files[ENTRY]
                compare_tokens(zero, cli, root / ENTRY, data, origin, token_totals)
                if opt and expected is None and got is None:
                    source = root / ENTRY
                    flags = ["--root", root]
                    bindings = compare_index(zero, cli, source, origin, binding_totals, flags)
                    assert bindings["revision"] == revision, origin
                    main, names = entry_points(bindings)
                    if data == IMPORTED_ENTRY:
                        assert main and set(names) == {"resume", "fail"}, (origin, names)
                    if vm:
                        compare_tasks(zero, None, cli, opt, source, data, origin, digest.hex(),
                                      native, tasks, names, flags)
                else:
                    main = False
                if opt and expected is None and got is None and not main:
                    emitted = verify_emission(zero, None, opt, source, data, origin, flags, cli, library=True)
                    libraries[emitted] += 1
                if main:
                    emitted = verify_emission(zero, None, opt, source, data, origin, flags, cli)
                    emission[emitted] += 1
                    if vm and emitted == "verified":
                        outcome, reference = compare_vm(zero, None, source, data, origin, digest.hex(), cli, flags)
                        execution[outcome] += 1
                        if native:
                            compare_builds(cli, opt, source, origin, reference, debug, optimized, flags)
            except (AssertionError, ValueError, subprocess.TimeoutExpired) as exc:
                raise AssertionError((origin, exc)) from exc
        outcomes["reference"]["rejected" if expected else "accepted"] += 1
        outcomes["standalone"]["rejected" if got else "accepted"] += 1
        changed_revisions += revision != actual
        if expected == got and revision == actual:
            kind = "rejected" if expected else "accepted"
        else:
            if expected == got:
                kind = "different revision"
            elif got is None:
                kind = "unexpected acceptance"
            elif expected is None:
                kind = "standalone rejection"
            elif expected[0] != got[0]:
                kind = "different first code"
            elif expected[1] != got[1]:
                kind = "different first file"
            else:
                kind = "different first span"
            gaps.append(dict(origin=origin, sha256=digest.hex(), kind=kind, reference=expected,
                             standalone=got, referenceRevision=revision, standaloneRevision=actual))
            print(origin, kind, expected, got, revision, actual)
        counts[kind] += 1
        groups[group][kind] += 1
    print(len(seen), "imported graphs", json.dumps(groups, sort_keys=True))
    print("Check outcomes", json.dumps(outcomes, sort_keys=True), "revision mismatches", changed_revisions)
    report = dict(schema=1, mode="imports", installedCLI=True, corpusSHA256=corpus.hexdigest(),
                inputs=len(seen), counts=counts, groups=groups, outcomes=outcomes,
                revisionMismatches=changed_revisions, gaps=gaps,
                primaryMessages=wording, messageDifferences=wording_gaps, callerFrames=frames,
                secondaryDiagnostics=secondary, secondaryDifferences=differences)
    assert sum(wording.values()) + len(wording_gaps) == counts["rejected"]
    print("Matching imported primary messages", json.dumps(wording, sort_keys=True))
    print("Different imported primary messages", len(wording_gaps))
    assert sum(token_totals[k] for k in ("accepted", "rejected")) == report["inputs"]
    report["tokens"] = token_totals
    if opt:
        assert binding_totals["modules"] == counts["accepted"]
        report["bindings"] = binding_totals
        assert sum(emission.values()) + sum(libraries.values()) == counts["accepted"]
        report["llvm"] = emission
        report["libraryLLVM"] = libraries
        print("Library LLVM emission", json.dumps(libraries, sort_keys=True))
    if vm:
        assert sum(execution.values()) == emission["verified"]
        report["vm"] = execution
        report["async"] = tasks
    if native:
        assert sum(optimized.values()) == emission["verified"]
        assert debug == optimized
        assert tasks["debugResult"] == tasks["nativeResult"] == tasks["matchedResult"]
        assert tasks["debugTrap"] == tasks["nativeTrap"] == tasks["matchedTrap"]
        report["nativeO0"] = debug
        report["nativeO2"] = optimized
    for key in ("bindings", "llvm", "vm", "async", "nativeO0", "nativeO2"):
        if key in report:
            print("Imported", key, json.dumps(report[key], sort_keys=True))
    return report


def compare_tokens(zero, cli, source, data, origin, totals):
    # Include invalid input. Tokenization neither opens imports nor
    # requires the rest of the file to parse or typecheck.
    args = ["tokens", source, "--root", source.parent / "missing-token-root"]
    ref, direct = (subprocess.run([tool, *args], env={"PATH": "", "LC_ALL": "C"},
                                  input=b"", timeout=15, capture_output=True)
                   for tool in (zero, cli))
    assert ref.returncode in (0, 1) and direct.returncode == ref.returncode, (
        origin, ref.returncode, direct.returncode, direct.stderr[:120])
    if ref.returncode:
        assert not ref.stdout and not direct.stdout, origin
        code = re.match(re.escape(os.fsencode(source)) + rb":([0-9]+)-([0-9]+): (E[0-9]{4}) ", ref.stderr)
        assert code, (origin, ref.stderr[:120])
        span = code[3] + b" at [" + code[1] + b"," + code[2] + b")\n"
        assert direct.stderr == span, (origin, span, direct.stderr[:120])
        totals["rejected"] += 1
        return
    assert not direct.stderr and not ref.stderr and direct.stdout == ref.stdout, origin
    previous = 0
    for line in direct.stdout.splitlines():
        start, end = map(int, line.split())
        assert previous <= start < end <= len(data), (origin, line)
        previous = end
        totals["spans"] += 1
    totals["accepted"] += 1


def check(argv, data=None, *, files=None, specializations=None, primary=None, secondary=None, conflicts=None):
    p = subprocess.run(argv, input=data if data is not None else b"", capture_output=True,
                       env={"PATH": "", "LC_ALL": "C"}, timeout=15)
    assert p.returncode in (0, 1), (argv, p.returncode, p.stderr[:160])
    if data is None:
        j = json.loads(p.stdout)
        assert j["ok"] == (p.returncode == 0)
        assert not p.stderr and j["schema"] == 1 and "revision" in j, argv
        if j["ok"]:
            assert not j["diagnostics"]
            return j["revision"], None
        diagnostics = j["diagnostics"]
        if conflicts is not None:
            # Compare the payload independently of display wording. A
            # missing witness must fail even when E0500 and its span match.
            for i, d in enumerate(diagnostics):
                if "conflict" not in d:
                    continue
                pair = d["conflict"]
                assert d["code"] == "E0500" and pair["kind"] == "parallel-map", d
                name = str(Path(d["file"]).relative_to(argv[2].parent))
                if files is None:
                    assert d["file"] == str(argv[2]), d
                    data = argv[2].read_bytes()
                else:
                    assert name in files, d
                    data = files[name]
                left, right, indices = pair["input"], pair["output"], pair["elements"]
                assert all(type(span[k]) is int for span in (left, right, indices)
                           for k in ("start", "end")), d
                assert 0 <= left["start"] < left["end"] <= right["start"] < right["end"] <= len(data), d
                assert (right["start"], right["end"]) == (d["start"], d["end"]), d
                assert data[left["start"]:left["end"]] == data[right["start"]:right["end"]], d
                assert 0 <= indices["start"] < indices["end"], d
                assert isinstance(pair["suggestion"], str) and pair["suggestion"].strip(), d
                conflicts.append((i, name, pair))
        first = diagnostics[0]
        if specializations is not None:
            # The JSON clients sort by source location. A caller can
            # precede the failing application, even with error severity.
            # Check every context frame against stage zero in order, and
            # compare the single-error stream against the actual failure.
            for i, d in enumerate(diagnostics):
                if d["code"] == "E0400" and d["message"].startswith("While specializing '"):
                    assert d["severity"] == "error", d
                    name = str(Path(d["file"]).relative_to(argv[2].parent))
                    if files is None:
                        assert d["file"] == str(argv[2]), d
                    else:
                        assert name in files and 0 <= d["start"] <= d["end"] <= len(files[name]), d
                    specializations.append((i, name, d["start"], d["end"], d["message"]))
            if specializations:
                frames = {f[0] for f in specializations}
                first = next(d for i, d in enumerate(diagnostics) if i not in frames)
        if secondary is not None:
            callers = {f[0] for f in specializations or ()}
            for i, d in enumerate(diagnostics):
                if i in callers or d is first:
                    continue
                assert d["severity"] == "error" and re.fullmatch(r"E\d{4}", d["code"]), d
                name = str(Path(d["file"]).relative_to(argv[2].parent))
                if files is None:
                    assert d["file"] == str(argv[2]), d
                    size = argv[2].stat().st_size
                else:
                    assert name in files, d
                    size = len(files[name])
                assert 0 <= d["start"] <= d["end"] <= size, d
                secondary.append([i, name, d["code"], d["start"], d["end"], d["message"]])
        assert first["severity"] == "error", first
        if primary is not None:
            primary.append(first["message"])
        if files is not None:
            # Check offsets against the owning file, even in a dependency.
            name = str(Path(first["file"]).relative_to(argv[2].parent))
            assert re.fullmatch(r"E\d{4}", first["code"]), first
            assert name in files and 0 <= first["start"] <= first["end"] <= len(files[name]), first
            return j["revision"], (first["code"], name, first["start"], first["end"])
        assert first["file"] == str(argv[2]), first
        return j["revision"], (first["code"], first["start"], first["end"])
    assert not p.stdout
    if not p.returncode:
        assert not p.stderr
        return None
    first, newline, detail = p.stderr.partition(b"\n")
    m = re.fullmatch(rb'(E[0-9]{4}) at \[([0-9]+),([0-9]+)\)', first)
    assert m and newline, p.stderr[:120]
    if detail:
        assert m[1] == b"E0200" and re.fullmatch(
            rb'Exceeded [a-z ]+ \(limit [0-9]+, requested [0-9]+\)\n', detail), detail[:120]
    return m[1].decode(), int(m[2]), int(m[3])


def verify_emission(zero, stream, opt, source, data, origin, flags=(), cli=None, library=False):
    """A checker match can still hide a refusal or invalid direct LLVM IR."""
    def invoke(argv, stdin=b""):
        return subprocess.run(argv, input=stdin, capture_output=True, timeout=20,
                              env={"PATH": "", "LC_ALL": "C"})

    ref = invoke([zero, "llvm", source, *flags])
    if flags:
        display = [] if library else ["--print-result"]
        direct = invoke([cli, "emit-llvm", source, *flags, *display])
    else:
        direct = invoke([stream, "--emit-llvm" if library else "--print-result"], data)
    if ref.returncode:
        # Foreign calls require an explicit adapter in both engines. The
        # driver's policy diagnostic differs from the raw emitter's refusal.
        assert (ref.returncode == 1 and not ref.stdout and
                b"E0600 C imports require build --c-imports" in ref.stderr), (origin, ref.stderr[:160])
        assert (direct.returncode == 1 and not direct.stdout and
                re.fullmatch(rb"E0700 at \[([0-9]+),([0-9]+)\)\n", direct.stderr)), (
                    origin, direct.returncode, direct.stderr[:160])
        return "explicitAdapter"
    assert ref.stdout and not ref.stderr, (origin, ref.stderr[:160])
    assert direct.returncode == 0 and direct.stdout and not direct.stderr, (
        origin, direct.returncode, direct.stderr[:160])
    assert b"define " in direct.stdout and (b"@c100_start(" in direct.stdout) != library, origin
    assert (b".globl _start" in direct.stdout) != library, origin
    verified = invoke([opt, "-passes=verify", "-disable-output", "-"], direct.stdout)
    assert verified.returncode == 0 and not verified.stderr, (origin, verified.stderr[:300])
    return "verified"


def timed_case(origin, digest, argv, **kwargs):
    """Keep the fixture identity when a temporary input path disappears."""
    try:
        return subprocess.run(argv, **kwargs)
    except subprocess.TimeoutExpired as error:
        raise AssertionError(
            f"Parity timeout after {error.timeout}s for {origin} (sha256 {digest}) "
            f"running {error.cmd!r}") from error


def compare_vm(zero, stream, source, data, origin, digest, cli=None, flags=()):
    """Run only verified, synchronous modules requiring no foreign adapter."""
    def execute(argv, stdin):
        result = timed_case(origin, digest, argv, input=stdin, env={"PATH": "", "LC_ALL": "C"},
                                capture_output=True, timeout=30)
        return result.returncode, result.stdout, result.stderr

    if flags:
        direct = execute([cli, "interpret", source, *flags], b"")
    else:
        direct = execute([stream, "--interpret"], data)
    # These two independent resource tests have different execution
    # contracts. Bind exceptions to exact bytes, never to a test filename
    # or a timeout. Stage zero has no instruction budget on ordinary run.
    if not flags and digest == "9ac7d6e301900026236d3a7802a99e8356ab3f8b0115c8ef32fcff323866631a":
        assert direct == (101, b"", b"T0010 at [30,34)\n"), (origin, direct)
        return "infiniteLoopDirectOnly", None
    reference = execute([zero, "run", source, *flags, "--print-result"], b"")
    if not flags and digest == "2c7547b03120940ff602949b932b65c722a88d7f38bdf8983d0523f09d6b78af":
        assert reference == (0, b"1000001\n", b""), (origin, reference)
        assert direct == (101, b"", b"T0010 at [392,397)\n"), (origin, direct)
        # Preserve the original guard and show the complete result with
        # an explicit synchronous budget. Never retry arbitrary traps.
        flags = ["main", "--fuel", "100000000"]
        args = [cli, "eval", source, *flags] if cli else [stream, "--eval", *flags]
        extended = execute(args, b"" if cli else data)
        assert extended == reference, (origin, reference, extended)
        return "matchedResultWithExplicitFuel", reference
    assert reference == direct, (origin, reference, direct)
    status, out, err = direct
    if status == 0:
        assert not err and re.fullmatch(rb"-?[0-9]+\n", out), (origin, direct)
        return "matchedResult", reference
    assert status == 101 and not out and re.fullmatch(
        rb"T[0-9]{4} at \[[0-9]+,[0-9]+\)\n", err), (origin, direct)
    return "matchedTrap", reference


def compare_tasks(zero, stream, cli, opt, source, data, origin, digest, native, tasks, names, graph=()):
    """Exercise zero-argument task entries on an empty input script."""
    def invoke(*args, stdin=b""):
        return timed_case(case, digest, args, input=stdin, env={"PATH": "", "LC_ALL": "C"},
                              capture_output=True, timeout=30)

    for name in names:
        case = f"{origin} ({name})"
        flags = [*graph, "--async", name]
        if graph:
            emitted = invoke(cli, "emit-llvm", source, *flags, "--print-result")
        else:
            emitted = invoke(stream, *flags, "--print-result", stdin=data)
        if not emitted.returncode:
            assert not emitted.stderr and b"@task_switch" in emitted.stdout, case
            verified = invoke(opt, "-passes=verify", "-disable-output", "-", stdin=emitted.stdout)
            assert not verified.returncode and not verified.stderr, (case, verified.stderr[:300])
            tasks["verified"] += 1
            # Both entries deliberately run forever. Verify their IR,
            # never run them in an engine without a step budget.
            if (digest == "f88ca8642828ab593677741e1c1ee0f7c33003adcd3ed3a3d4c84bc39947e249"
                    and name in {"forever", "spin"}):
                tasks["unboundedLoopExcluded"] += 1
                continue

        ref = invoke(zero, "run", source, *flags, "--print-result")
        vm = (invoke(cli, "eval", source, *graph, name) if graph else
              invoke(stream, "--eval", name, stdin=data))
        if emitted.returncode:
            assert ref.returncode == 1 and not ref.stdout and (
                b"E0600 C imports require build --c-imports" in ref.stderr), (case, ref.stderr[:160])
            assert emitted.returncode == vm.returncode == 1 and not emitted.stdout and not vm.stdout
            assert re.fullmatch(rb"E0700 at \[\d+,\d+\)\n", emitted.stderr) and (
                vm.stderr == emitted.stderr), (case, emitted.stderr, vm.stderr)
            tasks["explicitAdapter"] += 1
            continue
        expected = ref.returncode, ref.stdout, ref.stderr
        assert expected == (vm.returncode, vm.stdout, vm.stderr), (case, expected, vm)
        if ref.returncode == 0:
            assert not ref.stderr and re.fullmatch(rb"-?\d+\n", ref.stdout), (case, expected)
            tasks["matchedResult"] += 1
        else:
            assert ref.returncode == 101 and not ref.stdout and re.fullmatch(
                rb"T[0-9]{4} at \[\d+,\d+\)\n", ref.stderr), (case, expected)
            tasks["matchedTrap"] += 1
        if native:
            # This exact entry allocates child tasks until allocation
            # fails. Bound the fresh executable's private stack mappings.
            recursive = (digest == "f44cc7f32eb27672f324310cb635801765c70a60135f7aef0952960b3a8c11d1"
                         and name == "recursion")
            if recursive:
                assert expected == (101, b"", b"T0007 at [15,63)\n"), (case, expected)
            for level, prefix in (("0", "debug"), ("2", "native")):
                outcome = compare_native(cli, opt, source, case, expected, level, flags, recursive)
                tasks[prefix + outcome.removeprefix("matched")] += 1


def bound_task_mappings():
    cap = 256 * 1024 * 1024
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    if soft == resource.RLIM_INFINITY or soft > cap:
        resource.setrlimit(resource.RLIMIT_AS, (cap, hard))


def compare_builds(cli, opt, source, origin, reference, debug, optimized, flags=()):
    debug[compare_native(cli, opt, source, origin, reference, "0", flags)] += 1
    optimized[compare_native(cli, opt, source, origin, reference, "2", flags)] += 1


def compare_native(cli, opt, source, origin, reference, level, flags=(), bound=False):
    """Build a fresh executable at the requested level. Run without a host."""
    if reference is None:
        # Only the digest-pinned infinite loop in compare_vm lacks an oracle.
        return "unboundedLoopExcluded"
    exe = source.parent / ("probe-O" + level)
    assert not exe.exists()
    # The compiler itself has several MiB of source. Give LLVM time to
    # optimize that one program. Execution keeps the ordinary deadline.
    build_timeout = 600 if origin == "compiler/seed.c100" else 30
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    compiled = timed_case(
        f"{origin} O{level} build", digest,
        [cli, "build", source, *flags, "--print-result", "--opt", level, "-o", exe],
        input=b"", env=dict(os.environ, C100_OPT=str(opt), LC_ALL="C"),
        capture_output=True, timeout=build_timeout)
    assert compiled.returncode == 0 and exe.is_file(), (origin, level, compiled.stderr[:500])
    try:
        native = timed_case(
            f"{origin} O{level} run", digest, [exe], input=b"",
            preexec_fn=bound_task_mappings if bound else None,
            env={"PATH": "", "LC_ALL": "C"}, capture_output=True, timeout=30)
    finally:
        exe.unlink()
    observed = native.returncode, native.stdout, native.stderr
    assert observed == reference, (origin, level, reference, observed)
    return "matchedTrap" if native.returncode else "matchedResult"


def symbol_rows(expected, actual, source, totals, location):
    """Compare each hosted binding, preserving duplicate instantiated bodies."""
    # The standalone human-readable type includes e.g. slice element
    # types and qualified names. Compare to the hosted type category.
    functions = {(r["definition"], r["type"]) for r in actual if "callable" in r}
    def category(row):
        text = row["type"]
        # A callable declaration can return an array or pointer. Arrays
        # of callbacks and pointers to slots have no callable metadata.
        # Their suffix describes the outer type even for shared fn(...)*.
        if (row["definition"], text) in functions:
            assert text.startswith(("fn(", "fn_ref(", "closure fn(", "async fn(")), row
            return "function"
        if text.endswith("]"):
            return "array"
        if text.endswith("*"):
            return "pointer"
        if text.startswith(("fn(", "fn_ref(", "closure fn(", "async fn(")):
            return "function"
        if text.startswith(("slice<", "slice_mut<")):
            return "slice"
        if text.startswith(("Result<", "Option<")):
            return text.partition("<")[0]
        if text.startswith(("Task<", "Join<")):
            return text
        return text.rsplit(".", 1)[-1]

    def key(row):
        return json.dumps(row, sort_keys=True)
    host = Counter()
    for row in expected:
        path = location(row["file"])
        if path is not None:
            totals["standardReferences" if path.startswith("std/") else "projectReferences"] += 1
        host[key(dict(row, file=path))] += 1
    direct = Counter(key(dict(row, type=category(row))) for row in actual)
    assert not host-direct, next(iter(host-direct))
    totals["symbols"] += len(expected)
    for extra, count in (direct-host).items():
        r = json.loads(extra)
        assert r["file"] is None and 0 <= r["start"] < r["end"] <= source.stat().st_size, r
        if r["kind"] == "template" and r["declaration"]:
            totals["templateNames"] += count
        elif r["type"] == "arena":
            totals["arenaNames"] += count
        elif r["kind"] == "parameter" and not r["declaration"]:
            # The hosted AST omits references in real-valued accuracy
            # annotations. Require a matching real(parameter) site.
            span = source.read_bytes()[r["start"]-5:r["end"]+1]
            assert span == ("real(" + r["name"] + ")").encode(), r
            totals["accuracyNames"] += count
        else:
            raise AssertionError(r)


def read_index(argv, origin):
    proc = subprocess.run(argv, capture_output=True, env={"PATH": "", "LC_ALL": "C"},
                          timeout=120 if origin == "compiler/seed.c100" else 20)
    assert proc.returncode == 0 and not proc.stderr, (origin, argv, proc.stderr[:160])
    report = json.loads(proc.stdout)
    assert report["ok"], (origin, argv)
    return report


def entry_points(report):
    """Use the checked root API. A comment, template or nested name is not an entry."""
    prefix = report["module"] + "."
    aliases = {item["id"]: item["type"] for item in report["symbols"]
               if item["kind"] == "alias"}
    main = False
    tasks = []
    for row in report["api"]:
        if row["parameters"] or row["typeArguments"] or not row["id"].startswith(prefix):
            continue
        name = row["id"][len(prefix):]
        if not re.fullmatch(r"[a-zA-Z_]\w*", name):
            continue
        result = row["result"]
        key = result if "." in result else prefix + result
        result = aliases.get(key, result)
        if row["kind"] == "sync" and name == "main" and result == "i32":
            main = True
        if row["kind"] == "async" and result in ("i32", "u32"):
            tasks.append(name)
    return main, tasks


def compare_index(zero, cli, source, origin, totals, flags=()):
    """Check full rows, preserving duplicate calls in different instantiations."""
    expected = read_index([zero, "index", source, *flags], origin)
    actual = read_index([cli, "index", source, "--bindings", *flags], origin)

    def location(filename):
        if filename == str(source):
            return None
        assert flags and filename, (origin, filename)
        path = Path(filename)
        if path.is_relative_to(source.parent):
            relative = path.relative_to(source.parent)
            assert ".." not in relative.parts and path.is_file(), (origin, filename)
            return str(relative)
        # The bootstrap records <install>/build/../std/... and the
        # stream compiler names the same file under descriptor 4.
        base = zero.parent.parent.resolve()
        rel = path.resolve().relative_to(base)
        assert rel.parts[0] == "std" and path.is_file(), (origin, filename)
        return str(rel)

    for key in ("revision", "module", "executor", "target", "runtimeABI"):
        assert actual[key] == expected[key], (origin, key, expected[key], actual[key])

    def rows(items):
        return Counter(json.dumps(item, sort_keys=True) for item in items)

    for key in ("api", "calls", "taskEvents", "parallelMaps", "templates"):
        wanted = expected[key]
        if key == "api":
            # The CLI indexes a byte snapshot with no root filename.
            # Check its provenance before normalizing only this field.
            for row in wanted:
                if "firstUse" in row:
                    row["firstUse"]["file"] = location(row["firstUse"]["file"])
        a, b = rows(wanted), rows(actual[key])
        assert a == b, (origin, key, next(iter(a-b), None), next(iter(b-a), None))
        totals[key] += len(wanted)
    try:
        symbol_rows(expected["symbols"], actual["symbols"], source, totals, location)
    except AssertionError as exc:
        raise AssertionError((origin, "symbols", str(exc))) from exc
    totals["modules"] += 1
    return expected


# Keep the previously refused sources in ordinary library emission,
# indexing and token checks as well as the generated capacity probes.
ARRAY_PARAMETERS = tuple(f"module app; void f(u8[{n}] a){{}}".encode()
                         for n in (2049, 4096, 4097, 8192, 8193, 16384, 16385, 32768, 32769, 65536))


def accessor_library():
    """Cross the 2048 boundary for public declarations and forward calls."""
    functions = "".join(
        f"pub #pure i32 read{i}(slice<i32> values){{return access(values,{i});}}\n"
        for i in range(2049))
    return ("module pages;\n" + functions +
            "#pure i32 access(slice<i32> values,usize index){return values[index];}\n").encode()


def array_capacity(zero, stream, cli, source):
    """Track the installed parameter budget separately from language errors."""
    probes = []
    for cells in (2047, 2048, 2049, 4096, 4097, 8191, 8192, 8193, 16383, 16384, 16385, 32767, 32768, 32769, 65535, 65536, 65537, 131072):
        data = f"module app; void f(u8[{cells}] a){{}}".encode()
        source.write_bytes(data)
        revision, reference = check([zero, "check", source, "--json"])
        assert reference is None and revision
        actual = check([stream, "--check"], data)
        expected = None if cells <= 65536 else ("E0200", 19, 21)
        assert actual == expected, (cells, actual)
        if cli:
            messages = []
            observed = check([cli, "check", source, "--json"], primary=messages)
            assert observed == (revision, actual), (cells, observed)
            if actual:
                assert messages == [f"Exceeded cells per array (limit 65536, requested {cells})"]
        probes.append(dict(cells=cells, sha256=hashlib.sha256(data).hexdigest(),
                           reference=reference, standalone=list(actual) if actual else None))
    return probes


def compare(zero, stream, source, cli=None, opt=None, vm=False, native=False):
    index = Counter()
    tasks = Counter()
    debug, optimized = Counter(), Counter()
    execution = Counter()
    emission = Counter()
    counts = Counter()
    token_totals = Counter()
    libraries = Counter()
    gaps = []
    corpus = hashlib.sha256()
    groups = {name: Counter() for name in (*TREES.values(), "literal")}
    frames = Counter()
    secondary, differences = Counter(), []
    wording = Counter()
    wording_gaps = []
    for origin, data in sources():
        group = TREES.get(origin.partition("/")[0], "literal")
        digest = hashlib.sha256(data).digest()
        corpus.update(digest)
        source.write_bytes(data)
        contexts, messages = [], []
        notes, observed_notes = [], []
        conflicts, actual_conflicts = [], []
        revision, expected = check([zero, "check", source, "--json"],
                                   specializations=contexts, primary=messages, secondary=notes, conflicts=conflicts)
        got = check([stream, "--check"], data)
        if cli:
            compare_tokens(zero, cli, source, data, origin, token_totals)
            actual_contexts, actual_messages = [], []
            actual_revision, diagnostic = check([cli, "check", source, "--json"],
                                                specializations=actual_contexts, primary=actual_messages, secondary=observed_notes, conflicts=actual_conflicts)
            if expected and expected == diagnostic:
                compare_wording(expected[0], messages, actual_messages, origin, digest, wording, wording_gaps)
            compare_secondary(notes, observed_notes, origin, digest, secondary, differences)
            assert actual_conflicts == conflicts, (origin, actual_conflicts, conflicts)
            assert actual_contexts == contexts, (origin, actual_contexts, contexts)
            if contexts:
                frames["inputs"] += 1
                frames["callers"] += len(contexts)
            assert (actual_revision, diagnostic) == (revision, got), (
                origin, revision, actual_revision, diagnostic, got)
        main, names = False, []
        if (cli or opt) and got is None and expected is None:
            bindings = (compare_index(zero, cli, source, origin, index) if cli else
                        read_index([zero, "index", source], origin))
            assert bindings["revision"] == revision, origin
            main, names = entry_points(bindings)
            if data == ENTRY_ALIASES:
                assert main and names == ["run"], origin
        if opt and expected is None and got is None and not main:
            libraries[verify_emission(zero, stream, opt, source, data, origin, library=True)] += 1
        if opt and main:
            kind = verify_emission(zero, stream, opt, source, data, origin)
            emission[kind] += 1
            if vm and kind == "verified":
                outcome, reference = compare_vm(zero, stream, source, data, origin, digest.hex(), cli)
                execution[outcome] += 1
                if native:
                    compare_builds(cli, opt, source, origin, reference, debug, optimized)
        if vm and got is None and expected is None:
            compare_tasks(zero, stream, cli, opt, source, data, origin, digest.hex(), native, tasks, names)
        if got == expected:
            verdict = "rejected" if got else "accepted"
            counts[verdict] += 1
            groups[group][verdict] += 1
            continue
        if not got:
            kind = "unexpected acceptance"
        elif not expected:
            kind = "standalone rejection"
        elif got[0] != expected[0]:
            kind = "different first code"
        else:
            kind = "different first span"
        counts[kind] += 1
        gaps.append(dict(origin=origin, sha256=digest.hex(), kind=kind, reference=expected, standalone=got))
        print(origin, "stage zero", expected, "standalone", got)
    print(sum(counts.values()), "isolated files and module literals", json.dumps(counts, sort_keys=True))
    report = dict(schema=1, installedCLI=bool(cli), corpusSHA256=corpus.hexdigest(),
                  inputs=sum(counts.values()), counts=counts, gaps=gaps, groups=groups)
    report["arrayCapacity"] = array_capacity(zero, stream, cli, source)
    print("Array parameter probes: both accept 2047 through 2049 and 4096 through 4097 and 8191 through 8193 and 16383 through 16385 and 32767 through 32769 and 65535 through 65536, only stage zero accepts 65537 and 131072")
    if cli:
        assert index["modules"] == counts["accepted"]
        print("Checked bindings", json.dumps(index, sort_keys=True))
        report["callerFrames"] = frames
        report["secondaryDiagnostics"] = secondary
        report["secondaryDifferences"] = differences
        report["primaryMessages"] = wording
        report["messageDifferences"] = wording_gaps
        assert sum(wording.values()) + len(wording_gaps) == counts["rejected"]
        print("Matching primary messages", json.dumps(wording, sort_keys=True))
        print("Different primary messages", len(wording_gaps))
        report["bindings"] = index
        assert sum(token_totals[k] for k in ("accepted", "rejected")) == report["inputs"]
        report["tokens"] = token_totals
    if opt:
        print("LLVM emission for checked i32 main() declarations", json.dumps(emission, sort_keys=True))
        assert sum(emission.values()) + sum(libraries.values()) == counts["accepted"]
        report["llvm"] = emission
        report["libraryLLVM"] = libraries
        print("Library LLVM emission", json.dumps(libraries, sort_keys=True))
    if vm:
        assert sum(execution.values()) == emission["verified"]
        report["vm"] = execution
        report["async"] = tasks
        assert tasks["verified"] == tasks["matchedResult"] + tasks["matchedTrap"] + tasks["unboundedLoopExcluded"]
        print("Async entry outcomes", json.dumps(tasks, sort_keys=True))
        print("Interpreter outcomes", json.dumps(execution, sort_keys=True))
    if native:
        assert sum(optimized.values()) == emission["verified"]
        assert debug == optimized
        assert tasks["debugResult"] == tasks["nativeResult"] == tasks["matchedResult"]
        assert tasks["debugTrap"] == tasks["nativeTrap"] == tasks["matchedTrap"]
        report["nativeO0"] = debug
        report["nativeO2"] = optimized
        print("Debug native outcomes", json.dumps(debug, sort_keys=True))
        print("Optimized native outcomes", json.dumps(optimized, sort_keys=True))
    return report


def parity_summary(report):
    """Render a completed CI comparison without including fixture text."""
    digest = report["corpusSHA256"]
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid corpus SHA-256")

    def count(section, key):
        return int(report[section].get(key, 0))

    def outcomes(section, prefix):
        return f'{count(section, prefix + "Result"):,} / {count(section, prefix + "Trap"):,}'

    return "\n".join((
        f'{int(report["inputs"]):,} inputs · {count("counts", "accepted"):,} accepted · '
        f'{count("counts", "rejected"):,} rejected · {len(report["gaps"])} check differences',
        "",
        f'{len(report["messageDifferences"])} primary message differences · '
        f'{len(report["secondaryDifferences"])} secondary diagnostic differences',
        "",
        "| Execution | Synchronous results / traps | Async results / traps |",
        "|---|---:|---:|",
        f'| Interpreter | {count("vm", "matchedResult") + count("vm", "matchedResultWithExplicitFuel"):,} / '
        f'{count("vm", "matchedTrap"):,} | {outcomes("async", "matched")} |',
        f'| Native O0 | {outcomes("nativeO0", "matched")} | {outcomes("async", "debug")} |',
        f'| Native O2 | {outcomes("nativeO2", "matched")} | {outcomes("async", "native")} |',
        "",
        f'Excluded unbounded loops across both native levels · '
        f'{count("nativeO2", "unboundedLoopExcluded")} synchronous · '
        f'{count("async", "unboundedLoopExcluded")} async',
        "",
        f'Explicit adapters required · {count("llvm", "explicitAdapter")} main · '
        f'{count("libraryLLVM", "explicitAdapter")} library · {count("async", "explicitAdapter")} async',
        "",
        f'Corpus SHA-256 `{digest}`',
    ))


def require_parity(report):
    """Require an exact comparison even without an earlier release report."""
    if report["gaps"]:
        raise SystemExit("Standalone check parity incomplete")
    if report["installedCLI"]:
        if report.get("messageDifferences") != []:
            raise SystemExit("Standalone primary message parity incomplete")
        if report.get("secondaryDifferences") != []:
            raise SystemExit("Standalone secondary diagnostic parity incomplete")


def enforce_baseline(previous, report):
    """Check coverage by source group for imported graphs and isolated inputs."""
    if (previous["schema"] != 1 or report["schema"] != 1 or
            previous.get("mode") != report.get("mode") or
            previous["installedCLI"] and not report["installedCLI"]):
        raise SystemExit("Parity baseline requires matching comparison modes")

    def require(label, earlier, current, keys):
        if current is None:
            raise SystemExit("Missing " + label + " comparison")
        for key in keys:
            if current.get(key, 0) < earlier.get(key, 0):
                raise SystemExit(f"Reduced {label} coverage for {key}")

    imported = report.get("mode") == "imports"
    if not imported and "groups" in previous:
        for group in previous["groups"]:
            require("isolated " + group, previous["groups"][group],
                    report.get("groups", {}).get(group), ("accepted", "rejected"))
    if imported:
        for group in previous["groups"]:
            require("imported " + group, previous["groups"][group],
                    report["groups"].get(group), ("accepted", "rejected"))
        if report["revisionMismatches"] > previous["revisionMismatches"]:
            raise SystemExit("More import revision mismatches")
    if "arrayCapacity" in previous:
        probes = {row["cells"]: row for row in report.get("arrayCapacity", [])}
        for old in previous["arrayCapacity"]:
            new = probes.get(old["cells"])
            # A previous capacity refusal may become a match. Keep the
            # source identity and the cold checker's acceptance fixed.
            if new != old and not (old.get("sha256") and old.get("reference") is None and
                                   old["standalone"] and old["standalone"][0] == "E0200" and
                                   new == dict(old, standalone=None)):
                raise SystemExit("Array capacity observations changed")
    if "messageDifferences" in previous:
        if "messageDifferences" not in report:
            raise SystemExit("Missing primary diagnostic difference inventory")

        def difference_key(item):
            # A line-number change in the test harness is immaterial.
            return tuple(item[k] for k in ("sha256", "code", "reference", "standalone"))

        before = Counter(map(difference_key, previous["messageDifferences"]))
        after = Counter(map(difference_key, report["messageDifferences"]))
        if after - before:
            raise SystemExit(f"New primary diagnostic differences {list((after - before).keys())}")
    if "secondaryDifferences" in previous:
        if "secondaryDifferences" not in report:
            raise SystemExit("Missing secondary diagnostic difference inventory")

        def secondary_key(item):
            return json.dumps([item[k] for k in ("sha256", "reference", "standalone")])

        before = Counter(map(secondary_key, previous["secondaryDifferences"]))
        after = Counter(map(secondary_key, report["secondaryDifferences"]))
        if after - before:
            raise SystemExit(f"New secondary diagnostic differences {list((after - before).keys())}")
    metrics = {
        "secondaryDiagnostics": ("inputs", "diagnostics"),
        "callerFrames": ("inputs", "callers"),
        "primaryMessages": previous.get("primaryMessages", {}).keys(),
        "tokens": ("accepted", "rejected", "spans"),
        "libraryLLVM": ("verified", "explicitAdapter"),
        "bindings": previous.get("bindings", {}).keys(),
        "llvm": ("verified", "explicitAdapter"),
        "vm": ("matchedResult", "matchedTrap", "infiniteLoopDirectOnly",
               "matchedResultWithExplicitFuel"),
        "async": ("verified", "matchedResult", "matchedTrap", "nativeResult", "nativeTrap",
                  "debugResult", "debugTrap"),
        "nativeO0": ("matchedResult", "matchedTrap"),
        "nativeO2": ("matchedResult", "matchedTrap"),
    }
    for section, keys in metrics.items():
        if section in previous:
            require(section, previous[section], report.get(section), keys)

    # Compare exact input digests and observations independently of line numbers.
    def identity(row):
        return (row["sha256"], row["kind"], tuple(row["reference"] or ()),
                tuple(row["standalone"] or ()), row.get("referenceRevision"),
                row.get("standaloneRevision"))

    old = {identity(row) for row in previous["gaps"]}
    for row in report["gaps"]:
        if identity(row) not in old:
            raise SystemExit("New check parity difference in " + row["origin"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zero", required=True, type=Path)
    parser.add_argument("--stream", type=Path, help="standalone compiler for isolated literals")
    parser.add_argument("--imports", action="store_true", help="stage standard, example and literal graphs with imports")
    parser.add_argument("--cli", type=Path, help="compare installed check --json and index --bindings")
    parser.add_argument("--verify-llvm", type=Path, metavar="OPT",
                        help="compare LLVM emission for all accepted modules and verify direct IR with LLVM opt")
    parser.add_argument("--report", type=Path, help="write the current corpus and all differences")
    parser.add_argument("--baseline", type=Path, help="fail on new or changed differences")
    parser.add_argument("--require-parity", action="store_true", help="fail on any difference")
    parser.add_argument("--compare-vm", action="store_true",
                        help="compare adapter-free main and async entries in both interpreters")
    parser.add_argument("--compare-native", action="store_true",
                        help="build through the installed CLI at O0 and O2 and compare both with stage zero")
    args = parser.parse_args()
    if not __debug__:
        parser.error("parity comparison requires enabled assertions")
    if args.imports:
        if not args.cli:
            parser.error("--imports requires --cli")
    elif not args.stream:
        parser.error("isolated literals require --stream")
    if args.compare_native and not (args.compare_vm and args.cli):
        parser.error("--compare-native requires --compare-vm and --cli")
    if args.compare_vm and not args.verify_llvm:
        parser.error("--compare-vm requires --verify-llvm")
    previous = json.loads(args.baseline.read_bytes()) if args.baseline else None
    with tempfile.TemporaryDirectory() as directory:
        if args.imports:
            report = compare_imports(args.zero.resolve(strict=True), args.cli.resolve(strict=True),
                                     Path(directory), args.verify_llvm and args.verify_llvm.resolve(strict=True),
                                     args.compare_vm, args.compare_native)
        else:
            report = compare(args.zero.resolve(strict=True), args.stream.resolve(strict=True),
                             Path(directory) / "input.c100", args.cli and args.cli.resolve(strict=True),
                             args.verify_llvm and args.verify_llvm.resolve(strict=True), args.compare_vm,
                             args.compare_native)
    if args.report:
        args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    counts = report["counts"]
    if args.imports:
        if args.verify_llvm and (report["llvm"]["verified"] < 134 or report["llvm"]["explicitAdapter"] < 7):
            raise SystemExit("Missing imported LLVM or foreign adapter checks")
        for key in ("vm", "nativeO0", "nativeO2"):
            if key in report and (report[key]["matchedResult"] < 120 or report[key]["matchedTrap"] < 14):
                raise SystemExit("Reduced imported execution coverage for " + key)
        groups = report["groups"]
        if (counts["unexpected acceptance"] or groups["std"]["accepted"] < 25
                or groups["example"]["accepted"] < 43
                or groups["literal"]["accepted"] < 265
                or groups["literal"]["rejected"] < 390):
            raise SystemExit("Unexpected acceptance or insufficient imported graph coverage")
    elif counts["unexpected acceptance"] or counts["accepted"] < 440 or counts["rejected"] < 60:
        raise SystemExit("Unexpected acceptance or insufficient corpus coverage")
    if args.require_parity:
        require_parity(report)
    if previous is not None:
        enforce_baseline(previous, report)
