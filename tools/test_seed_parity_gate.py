"""Exercise both parity gates without building a compiler."""
from collections import Counter
from copy import deepcopy
from unittest.mock import patch
from subprocess import CompletedProcess, TimeoutExpired
import json
from pathlib import Path
import unittest

from test_seed_parity import ARRAY_PARAMETERS, accessor_library, combined_variants, parity_summary, require_parity, sources
from test_seed_parity import compare_vm, compare_tasks, compare_native
from test_seed_parity import check, enforce_baseline, import_cases, isolated_files, TREES, symbol_rows

DOCS = Path(__file__).resolve().parents[1] / "docs"
LITERALS = json.loads((DOCS / "check-parity.json").read_bytes())
IMPORTS = json.loads((DOCS / "import-parity.json").read_bytes())


class ParityGate(unittest.TestCase):
    def test_summary_separates_results_traps_and_exclusions(self):
        for baseline in (LITERALS, IMPORTS):
            report = deepcopy(baseline)
            report["vm"] = dict(matchedResult=5, matchedResultWithExplicitFuel=1, matchedTrap=2)
            report["async"] = dict(matchedResult=7, matchedTrap=1, debugResult=4, debugTrap=3,
                                   nativeResult=8, nativeTrap=0, unboundedLoopExcluded=2)
            report["gaps"] = [{"origin": "untrusted fixture text"}]
            summary = parity_summary(report)
            self.assertIn("| Interpreter | 6 / 2 | 7 / 1 |", summary)
            self.assertIn(" | 4 / 3 |", summary)
            self.assertIn(" | 8 / 0 |", summary)
            self.assertIn("2 async", summary)
            self.assertNotIn("untrusted", summary)
            self.assertIn(report["corpusSHA256"], summary)
            report["corpusSHA256"] = "invalid"
            with self.assertRaises(ValueError):
                parity_summary(report)

    def test_timeout_has_fixture_identity(self):
        # A hung reference engine is a failure, never a new corpus exclusion.
        with patch("test_seed_parity.subprocess.run") as run:
            run.side_effect = [CompletedProcess([], 0, b"1\n", b""),
                               TimeoutExpired(["reference", "run"], 30)]
            with self.assertRaisesRegex(AssertionError, "sample.*sha256 abc.*reference") as ctx:
                compare_vm("reference", "stream", Path("input.c100"), b"", "sample", "abc")
            self.assertIsInstance(ctx.exception.__cause__, TimeoutExpired)
            self.assertEqual(run.call_count, 2)
            run.side_effect = TimeoutExpired(["stream", "--async"], 30)
            with self.assertRaisesRegex(AssertionError, "sample.*tick.*sha256 abc"):
                compare_tasks("reference", "stream", None, None, None, b"", "sample",
                              "abc", False, Counter(), ["tick"])

    def test_timed_out_native_case_cleans_executable(self):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as root:
            source = Path(root)/"input.c100"
            source.write_bytes(b"")

            def invoke(argv, **kwargs):
                if len(argv) == 1:
                    raise TimeoutExpired(argv, kwargs["timeout"])
                Path(argv[-1]).touch()
                return CompletedProcess(argv, 0, b"", b"")

            with patch("test_seed_parity.subprocess.run", side_effect=invoke):
                with self.assertRaisesRegex(AssertionError, "sample O2 run.*sha256 e3b0c442"):
                    compare_native("cli", "opt", source, "sample", (0, b"", b""), "2")
            self.assertEqual(list(Path(root).iterdir()), [source])

    def test_generated_libraries(self):
        cases = Counter(data for _, data in sources())
        for size in (2049, 4096, 4097, 8192, 8193, 16384, 16385, 32768, 32769, 65536):
            data = f"module app; void f(u8[{size}] a){{}}".encode()
            self.assertIn(data, ARRAY_PARAMETERS)
            self.assertEqual(cases[data], 1)
        accessors = accessor_library()
        self.assertEqual(cases[accessors], 1)
        self.assertEqual(accessors.count(b"return access("), 2049)

    def test_callable_slot_types(self):
        def row(position, text, **extra):
            return dict(definition=position, type=text, file=None, **extra)

        actual = [row(10, "fn(i32)->i32*"), row(20, "mut fn(i32)->i32*"),
                  row(30, "fn(i32)->i32[2]"), row(40, "fn(i32)->i32*", callable={}),
                  row(40, "fn(i32)->i32*"), row(50, "fn(i32)->i32[2]", callable={})]
        expected = [row(10, "pointer"), row(20, "pointer"), row(30, "array"),
                    row(40, "function", callable={}), row(40, "function"),
                    row(50, "function", callable={})]
        totals = Counter()
        symbol_rows(expected, actual, Path(__file__), totals, lambda path: path)
        self.assertEqual(totals["symbols"], len(expected))
        expected[0]["type"] = "function"
        with self.assertRaises(AssertionError):
            symbol_rows(expected, actual, Path(__file__), Counter(), lambda path: path)

    def test_array_capacity(self):
        old = dict(cells=2049, sha256="a"*64, reference=None, standalone=["E0200", 19, 21])
        previous = dict(LITERALS, arrayCapacity=[old])
        fixed = dict(previous, arrayCapacity=[dict(old, standalone=None)])
        enforce_baseline(previous, fixed)
        with self.assertRaisesRegex(SystemExit, "Array capacity"):
            enforce_baseline(fixed, previous)
        for changed in ([], [dict(old, sha256="b"*64, standalone=None)],
                        [dict(old, standalone=["E0200", 20, 21])]):
            with self.assertRaisesRegex(SystemExit, "Array capacity"):
                enforce_baseline(previous, dict(previous, arrayCapacity=changed))

    def test_modes(self):
        for baseline, other in ((IMPORTS, LITERALS), (LITERALS, IMPORTS)):
            enforce_baseline(baseline, deepcopy(baseline))
            with self.assertRaises(SystemExit):
                enforce_baseline(baseline, other)
            for field in ("llvm", "vm", "nativeO2"):
                report = deepcopy(baseline)
                del report[field]
                with self.assertRaises(SystemExit):
                    enforce_baseline(baseline, report)

    def test_debug_native_coverage(self):
        for original in (LITERALS, IMPORTS):
            baseline = deepcopy(original)
            baseline["nativeO0"] = {"matchedResult": 6, "matchedTrap": 4}
            baseline["async"].update(debugResult=3, debugTrap=1)
            for section, keys in (("nativeO0", ("matchedResult", "matchedTrap")),
                                  ("async", ("debugResult", "debugTrap"))):
                for key in keys:
                    report = deepcopy(baseline)
                    report[section][key] -= 1
                    report["nativeO2"]["matchedResult"] += 1
                    with self.assertRaisesRegex(SystemExit, section + " coverage for " + key):
                        enforce_baseline(baseline, report)
            report = deepcopy(baseline)
            del report["nativeO0"]
            with self.assertRaisesRegex(SystemExit, "Missing nativeO0"):
                enforce_baseline(baseline, report)

    def test_token_coverage(self):
        for original in (LITERALS, IMPORTS):
            baseline = deepcopy(original)
            baseline["tokens"] = {"accepted": 2, "rejected": 1, "spans": 10}
            for key in baseline["tokens"]:
                report = deepcopy(baseline)
                report["tokens"][key] -= 1
                with self.assertRaisesRegex(SystemExit, "tokens coverage for " + key):
                    enforce_baseline(baseline, report)

    def test_library_coverage(self):
        for original in (LITERALS, IMPORTS):
            baseline = deepcopy(original)
            # Exercise both branches even if a corpus currently has
            # no library that needs a foreign adapter.
            baseline["libraryLLVM"] = {"verified": 2, "explicitAdapter": 1}
            for key in ("verified", "explicitAdapter"):
                report = deepcopy(baseline)
                report["llvm"][key] = report["llvm"].get(key, 0) + 1
                report["libraryLLVM"][key] -= 1
                with self.assertRaisesRegex(SystemExit, "libraryLLVM coverage for " + key):
                    enforce_baseline(baseline, report)
            del report["libraryLLVM"]
            with self.assertRaisesRegex(SystemExit, "Missing libraryLLVM"):
                enforce_baseline(baseline, report)

    def test_imported_bindings(self):
        baseline = deepcopy(IMPORTS)
        baseline["bindings"] = {"projectReferences": 2, "standardReferences": 1}
        for previous, other in (("projectReferences", "standardReferences"),
                                ("standardReferences", "projectReferences")):
            report = deepcopy(baseline)
            report["bindings"][previous] -= 1
            report["bindings"][other] += 1
            with self.assertRaisesRegex(SystemExit, "bindings coverage for " + previous):
                enforce_baseline(baseline, report)

    def test_imported_tasks(self):
        baseline = deepcopy(IMPORTS)
        baseline["async"] = {"verified": 2, "nativeTrap": 1, "nativeResult": 1}
        report = deepcopy(baseline)
        report["async"]["nativeTrap"] = 0
        report["nativeO2"]["matchedTrap"] += 1
        with self.assertRaisesRegex(SystemExit, "async coverage for nativeTrap"):
            enforce_baseline(baseline, report)
        del report["async"]
        with self.assertRaisesRegex(SystemExit, "Missing async"):
            enforce_baseline(baseline, report)

    def test_combined_boundaries(self):
        base = (DOCS.parent / "bench/combined.c100").read_bytes()
        marker = b"    i32 op ="
        prefix, suffix = base.split(marker)
        expected = dict(combined_variants())
        self.assertEqual(len(expected), 5)
        for slots in (1023, 1024, 1025, 1152, 2400):
            data = expected[f"generated-combined-{slots}"]
            self.assertEqual(data, prefix + b"    #check(true);\n" * (slots - 353) + marker + suffix)
        self.assertEqual([(key, data) for key, data in sources() if key in expected],
                         list(expected.items()))

    def test_source_trees(self):
        paths = {str(path.relative_to(DOCS.parent)) for tree in ("examples", "tests", "bench", "tools", "compiler")
                 for path in (DOCS.parent / tree).rglob("*.c100")}
        isolated = {name for name, data in isolated_files()}
        imported, standard = set(), set()
        for group, origin, files in import_cases():
            if group == "literal":
                break
            if group == "std":
                standard.add(origin)
            else:
                self.assertEqual(group, TREES[origin.partition("/")[0]])
                imported.add(origin.split(" + ")[0])
                if origin.startswith("tools/rounding.c100"):
                    self.assertEqual(files["tools/ieee.c100"], (DOCS.parent / "tools/ieee.c100").read_bytes())
                if origin.startswith("bench/mesh_run.c100"):
                    self.assertEqual(files["mesh.c100"], (DOCS.parent / "bench/mesh.c100").read_bytes())
        self.assertFalse(isolated & imported)
        self.assertEqual(isolated | imported, paths)
        # Catch a new shipped source tree that the parity runner ignores.
        manifest = (DOCS.parent / "tools/distribution.txt").read_text().splitlines()
        shipped = {line.split(maxsplit=1)[1] for line in manifest if line.endswith(".c100")}
        self.assertFalse(shipped - (standard | imported | isolated))

    def test_source_coverage(self):
        for baseline, mode in ((LITERALS, "isolated"), (IMPORTS, "imported")):
            for group in ("tool", "benchmark", "test", "compiler"):
                previous = deepcopy(baseline)
                previous.setdefault("groups", {})[group] = {"accepted": 1}
                previous["groups"].setdefault("literal", {"accepted": 1})
                report = deepcopy(previous)
                report["groups"][group]["accepted"] = 0
                report["groups"]["literal"]["accepted"] += 1
                with self.assertRaisesRegex(SystemExit, mode + " " + group):
                    enforce_baseline(previous, report)

    def test_isolated_groups(self):
        baseline = deepcopy(LITERALS)
        baseline["groups"] = {"example": {"accepted": 2}, "literal": {"rejected": 2}}
        for group, key in (("example", "accepted"), ("literal", "rejected")):
            report = deepcopy(baseline)
            report["groups"][group][key] -= 1
            report["groups"]["example" if group == "literal" else "literal"][key] = 1
            with self.assertRaisesRegex(SystemExit, "isolated " + group):
                enforce_baseline(baseline, report)
        del report["groups"]
        with self.assertRaisesRegex(SystemExit, "Missing isolated"):
            enforce_baseline(baseline, report)

    def test_groups(self):
        for group, key in (("literal", "rejected"), ("literal", "accepted"),
                           ("std", "accepted"), ("example", "accepted")):
            with self.subTest(group=group, key=key):
                report = deepcopy(IMPORTS)
                report["groups"][group][key] -= 1
                other = "example" if group == "literal" else "literal"
                report["groups"][other]["accepted"] += 1
                with self.assertRaisesRegex(SystemExit, "imported " + group):
                    enforce_baseline(IMPORTS, report)

    def test_secondary_diagnostics(self):
        source = Path("/example/main.c100")
        files = {"main.c100": b"main", "lib.c100": b"x+y"}
        first = dict(code="E0700", file=str(source), severity="error", start=0, end=4,
                     message="termination unknown")
        second = dict(first, file="/example/lib.c100", end=3, message="overflow unknown")

        def inspect(detail):
            args = ["compiler", "check", source]
            data = dict(ok=False, schema=1, revision="abc", diagnostics=[first, detail])
            result = CompletedProcess(args, 1, json.dumps(data).encode(), b"")
            notes = []
            with patch("subprocess.run", return_value=result):
                check(args, files=files, specializations=[], secondary=notes)
            return notes

        notes = inspect(second)
        self.assertEqual(notes, [[1, "lib.c100", "E0700", 0, 3, "overflow unknown"]])
        for change in (dict(end=4), dict(file="/example/no.c100"), dict(severity="warning")):
            with self.assertRaises(AssertionError):
                inspect(dict(second, **change))
        for base in (LITERALS, IMPORTS):
            previous = dict(base, secondaryDiagnostics=dict(inputs=1, diagnostics=1),
                            secondaryDifferences=[])
            report = deepcopy(previous)
            report["secondaryDiagnostics"]["inputs"] = 0
            with self.assertRaisesRegex(SystemExit, "secondaryDiagnostics coverage"):
                enforce_baseline(previous, report)
            for mismatch in ([], inspect(dict(second, message="check unknown")),
                             inspect(dict(second, start=1)), inspect(dict(second, code="E0701"))):
                report = deepcopy(previous)
                report["secondaryDifferences"].append(dict(sha256="a", reference=notes, standalone=mismatch))
                with self.assertRaisesRegex(SystemExit, "New secondary"):
                    enforce_baseline(previous, report)

    def test_map_conflict_witness(self):
        args = ["compiler", "check", Path("/example/main.c100")]
        files = {"main.c100": b"other", "lib.c100": "/*λ*/a,a".encode()}
        pair = dict(kind="parallel-map", input=dict(start=6, end=7), output=dict(start=8, end=9),
                    elements=dict(start=1, end=2), suggestion="Use another array.")
        row = dict(code="E0500", severity="error", file="/example/lib.c100",
                   start=8, end=9, message="conflict", conflict=pair)

        def inspect():
            data = dict(ok=False, schema=1, revision="abc", diagnostics=[row])
            result = CompletedProcess(args, 1, json.dumps(data).encode(), b"")
            pairs = []
            with patch("subprocess.run", return_value=result):
                check(args, files=files, conflicts=pairs)
            return pairs

        self.assertEqual(inspect(), [(0, "lib.c100", pair)])
        for change in (dict(input=dict(start=4, end=5)), dict(output=dict(start=8, end=10)),
                       dict(elements=dict(start=1, end=1)), dict(elements=dict(start=False, end=1)),
                       dict(suggestion=" ")):
            row["conflict"] = dict(pair, **change)
            with self.assertRaises(AssertionError):
                inspect()

    def test_imported_specializations(self):
        source = Path("/example/main.c100")
        files = {"main.c100": b"call()", "lib.c100": b"other()"}
        frame = dict(code="E0400", file=str(source), severity="error", start=0, end=4,
                     message="While specializing 'call'")
        cause = dict(frame, file="/example/lib.c100", message="invalid type", end=7)

        def inspect():
            args = ["compiler", "check", source]
            data = dict(ok=False, schema=1, revision="abc", diagnostics=[frame, cause])
            result = CompletedProcess(args, 1, json.dumps(data).encode(), b"")
            contexts, messages = [], []
            with patch("subprocess.run", return_value=result):
                revision, primary = check(args, files=files, specializations=contexts, primary=messages)
            self.assertEqual((revision, primary), ("abc", ("E0400", "lib.c100", 0, 7)))
            self.assertEqual(messages, ["invalid type"])
            return contexts

        self.assertEqual(inspect(), [(0, "main.c100", 0, 4, frame["message"])])
        frame["file"] = cause["file"]
        self.assertEqual(inspect(), [(0, "lib.c100", 0, 4, frame["message"])])
        frame["end"] = 8
        with self.assertRaises(AssertionError):
            inspect()
        frame.update(end=4, file="/example/missing.c100")
        with self.assertRaises(AssertionError):
            inspect()

    def test_caller_frame_coverage(self):
        for original in (LITERALS, IMPORTS):
            previous = deepcopy(original)
            previous["callerFrames"] = {"inputs": 1, "callers": 2}
            for key in previous["callerFrames"]:
                report = deepcopy(previous)
                report["callerFrames"][key] -= 1
                with self.assertRaisesRegex(SystemExit, "callerFrames coverage for " + key):
                    enforce_baseline(previous, report)

    def test_require_parity_without_baseline(self):
        require_parity(dict(installedCLI=False, gaps=[]))
        for original in (LITERALS, IMPORTS):
            report = dict(original, gaps=[], messageDifferences=[], secondaryDifferences=[])
            require_parity(report)
            for key in ("messageDifferences", "secondaryDifferences"):
                changed = dict(report)
                del changed[key]
                with self.assertRaises(SystemExit):
                    require_parity(changed)
                changed[key] = [dict(reference="expected", standalone="observed")]
                with self.assertRaises(SystemExit):
                    require_parity(changed)
            with self.assertRaises(SystemExit):
                require_parity(dict(report, gaps=[dict(kind="different first span")]))

    def test_primary_messages(self):
        for original in (LITERALS, IMPORTS):
            previous = deepcopy(original)
            previous["primaryMessages"] = {"E0001": 2, "E0100": 5, "E0400": 7}
            for code in previous["primaryMessages"]:
                report = deepcopy(previous)
                report["primaryMessages"][code] -= 1
                with self.assertRaisesRegex(SystemExit, "primaryMessages coverage for " + code):
                    enforce_baseline(previous, report)

    def test_message_inventory(self):
        for original in (LITERALS, IMPORTS):
            previous = deepcopy(original)
            entry = dict(origin="test.py:12", sha256="1" * 64, code="E0400",
                         reference="depth 48", standalone="tagged depth 32")
            previous["messageDifferences"] = [entry]
            report = deepcopy(previous)
            del report["messageDifferences"]
            with self.assertRaisesRegex(SystemExit, "Missing primary"):
                enforce_baseline(previous, report)
            for field in ("sha256", "code", "reference", "standalone"):
                report["messageDifferences"] = [{**entry, field: "different"}]
                with self.assertRaisesRegex(SystemExit, "New primary"):
                    enforce_baseline(previous, report)
            report["messageDifferences"] = [{**entry, "origin": "test.py:38"}]
            enforce_baseline(previous, report)
            report["messageDifferences"] = []
            enforce_baseline(previous, report)

    def test_outcomes(self):
        for baseline, section, key in (
                (LITERALS, "bindings", "modules"), (LITERALS, "async", "nativeTrap"),
                (IMPORTS, "llvm", "explicitAdapter"), (IMPORTS, "llvm", "verified"),
                (IMPORTS, "vm", "matchedTrap"), (IMPORTS, "nativeO2", "matchedResult")):
            report = deepcopy(baseline)
            report[section][key] -= 1
            with self.assertRaisesRegex(SystemExit, key):
                enforce_baseline(baseline, report)

    def test_revisions(self):
        old = deepcopy(IMPORTS)
        old["revisionMismatches"] = 1
        old["gaps"].append(dict(origin="test:1", sha256="0" * 64, kind="different revision",
                                reference=None, standalone=None,
                                referenceRevision="a", standaloneRevision="b"))
        enforce_baseline(old, IMPORTS)
        with self.assertRaisesRegex(SystemExit, "revision mismatches"):
            enforce_baseline(IMPORTS, old)
        moved = deepcopy(old)
        moved["gaps"][-1]["origin"] = "test:2"
        enforce_baseline(old, moved)
        moved["gaps"][-1]["standaloneRevision"] = "c"
        with self.assertRaisesRegex(SystemExit, "New check parity difference"):
            enforce_baseline(old, moved)


if __name__ == "__main__":
    unittest.main()
