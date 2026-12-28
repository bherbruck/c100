"""Differential checks for the installed checker's structured diagnostics."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def run(*argv, status=0):
    p = subprocess.run(argv, cwd=ROOT, env={"PATH": "" if argv[1] == "check" else "/usr/bin:/bin", "LC_ALL": "C"},
                       capture_output=True, timeout=30)
    assert p.returncode == status and not p.stderr, (argv, p.returncode, p.stdout[:300], p.stderr[:300])
    return p.stdout


def compare(cli, zero):
    def check(*args, status=0):
        standalone, reference = [json.loads(run(exe, "check", *args, "--json", status=status))
                                 for exe in (cli, zero)]
        assert standalone["ok"] == (status == 0)
        if status:
            for obj in (standalone, reference):
                first = obj["diagnostics"][0]
                assert first.pop("message") and first["severity"] == "error"
                del obj["diagnostics"][1:]
        assert standalone == reference, (args, standalone, reference)
        return standalone["revision"]

    for row in json.loads((ROOT/"tests/manifest.json").read_bytes()):
        check(ROOT/"tests"/row["file"], status=int(str(row["expect"]).startswith("E")))
    # Check the actual compiler, tools and library graphs, not only
    # synthesized test strings. Preserve the project root for submodules.
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root/"tools").mkdir()
        shutil.copyfile(ROOT/"tools/ieee.c100", root/"tools/ieee.c100")
        modules = 0
        for group in ("examples", "tools", "compiler", "tests/replay"):
            for file in sorted((ROOT/group).rglob("*.c100")):
                args = []
                if file == ROOT/"tools/rounding.c100":
                    # The checkout also contains std/, which may never
                    # shadow the installed compiler's standard library.
                    args = ["--root", root]
                elif file.is_relative_to(ROOT/"examples/project"):
                    args = ["--root", ROOT/"examples/project"]
                check(file, *args)
                modules += 1
        standard = sorted((ROOT/"std").glob("*.c100"))
        entry = root/"main.c100"
        # Each compiler recognizes its own installed directory. Use a
        # separate project copy so this really is a shadow in both.
        shadow = root/"shadow"
        shadow.mkdir()
        for lib in standard:
            copy = shadow/lib.name
            shutil.copyfile(lib, copy)
            check(copy, status=1)
            entry.write_text(f"module probe; import std.{lib.stem}; i32 main(){{return 0;}}\n")
            check(entry)
        assert modules >= 103 and len(standard) >= 24
        print(f"Matched {modules} shipped inputs and {len(standard)} standard imports and shadow checks")
    check("--project", "examples/project", "--entry")

    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        root = folder/'Dép "X"\n\\'
        (root/"sub").mkdir(parents=True)
        src = folder/'entry \t"A" 🔎.c100'
        lib = root/"sub/value.c100"
        args = (src, "--root", root)
        src.write_text("module entry; import sub.value; i32 main(){return value.answer();}\n")
        lib.write_text("module sub.value; pub i32 answer(){return 42;}\n")
        initial = check(*args)
        report = json.loads(run(cli, "prove", *args, "--json"))
        assert report["revision"] == initial
        pin = folder/"pin"
        run(cli, "lock", *args, "-o", pin)
        assert check(*args, "--locked", pin) == initial
        lib.write_text(lib.read_text() + "// Δ\r\n")
        assert check(*args) != initial
        stale = json.loads(run(cli, "check", *args, "--locked", pin, "--json", status=1))
        assert stale["diagnostics"][0]["code"] == "E0304"
        for body in ["return false;", "return missing();", "return @;"]:
            lib.write_text("module sub.value; pub i32 answer(){" + body + "}\n")
            check(*args, status=1)
        for body in ("i32[2] v=[0,1]; missing", "return ; +;", "return ;",
                     "missing(); return 0;", "1.23e-5;", "#prove(1.0==1.0);return 0;"):
            src.write_text("module entry; i32 main(){" + body + "}")
            check(*args, status=1)
        # The 212th proof edge used to share storage with diagnostic
        # state. Check truth, refutation and subsequent error recovery.
        prefix = "module edges; i32 main(){" + "".join(
            f"u32 v{i}={i};" for i in range(212))
        for statement, status in (("#prove(v211==211);", 0), ("#prove(v211==212);", 1),
                                  ("#prove(true);missing ", 1)):
            src.write_text(prefix + statement + "return 0;}")
            check(*args, status=status)
        for program in (
            "T id<T>(T x){return x;} i32 main(){return id::<bool>(1);}",
            "void grow<T>(){grow::<Option<T>>();} i32 main(){grow::<u8>();return 0;}",
            "T f(T a){return a;} i32 main(){missing return 1;}",
        ):
            src.write_text("module entry;" + program)
            check(*args, status=1)
        src.write_text("module entry; i32 main(){return false;}")
        check(*args, status=1)
        src.write_text("module entry; i32 main(){return 42;}")
        check(*args)
        for invalid in [("--json",), ("--project", root), (src, "--json"),
                        (src, "--require-cert", "main", pin)]:
            p = subprocess.run([cli, "check", *invalid, "--json"], capture_output=True, timeout=10)
            assert p.returncode == 2 and not p.stdout, (invalid, p)

    print("Standalone check JSON matched revision, code, path and span on corpus and imported modules")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--zero", type=Path, required=True)
    args = parser.parse_args()
    compare(args.cli.resolve(), args.zero.resolve())
