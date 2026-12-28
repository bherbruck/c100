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


def resources(cli):
    """Keep the original span and refusal while identifying exhausted storage."""
    stream = cli.with_name("c100-ir")
    module = "module fixture; "
    slots = "temporary-slots-per-function"
    values = "f64[140] b=[" + ",".join(["0.0"] * 140) + "];"
    checks = [f"\n#check(f64_bits(b[{i % 140}])==0);" for i in range(192)]
    inline = "i32 main(){" + values + "".join(checks) + "return 42;}"
    unknown = "i32 main(){#bogus(true);return 0;}"

    def capacity(d, resource=slots, limit=1024, requested=1025):
        assert d["code"] == "E0200", d
        assert (d["resource"], d["limit"], d["requested"]) == (resource, limit, requested), d
        assert d["message"] == f"Exceeded {resource.replace('-', ' ')} (limit {limit}, requested {requested})", d

    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory)/"fixture.c100"

        def check(body, status=1):
            src.write_text(module + body)
            doc = json.loads(run(cli, "check", src, "--json", status=status))
            assert doc["ok"] == (status == 0)
            if status:
                d, = doc["diagnostics"]
                assert d["file"] == str(src) and d["severity"] == "error"
                return d

        # The same generated checks and data work in groups of sixteen.
        parts = range(0, len(checks), 16)
        helpers = "".join(f"void part{i}(slice<f64> b){{" + "".join(checks[i:i+16]) + "}" for i in parts)
        calls = "".join(f"part{i}(view(b,0,b.len));" for i in parts)
        check(helpers + "i32 main(){" + values + calls + "return 42;}", status=0)
        d = check(inline)
        capacity(d)
        assert src.read_bytes()[:d["start"]].count(b"#check") == 186 and d["end"] == d["start"] + 1
        expected = f'E0200 at [{d["start"]},{d["end"]})\n{d["message"]}\n'.encode()
        for mode in ("--check", "--print-result", "--interpret"):
            p = subprocess.run([stream, mode], input=src.read_bytes(), capture_output=True, timeout=10)
            assert p.returncode == 1 and not p.stdout and p.stderr == expected, (mode, p)
        p = subprocess.run([cli, "prove", src, "--certificate-coverage", "--json"],
                           capture_output=True, timeout=10)
        assert p.returncode == 1 and p.stderr == expected
        report = json.loads(p.stdout)
        assert not report["ok"]
        capacity(report["diagnostics"][0])

        # Project diagnostics must retain module-relative locations.
        entry = src.with_name("entry.c100")
        entry.write_text("module entry; import fixture; i32 main(){return 0;}")
        project = json.loads(run(cli, "check", entry, "--root", src.parent, "--json", status=1))
        assert project["diagnostics"] == [d], project
        at_limit = "void f(){" + "#check(true);" * 1024
        check(at_limit + "}", status=0)
        capacity(check(at_limit + "#check(true);}"))
        capacity(check("void f(u8[257] a){}"), "cells-per-array", 256, 257)
        capacity(check("struct Pair{u8 a;u8 b;}; void f(Pair[129] a){}"), "cells-per-array", 256, 258)
        capacity(check(f"void f(u8[{2**60 - 1}] a){{}}"), "cells-per-array", 256, 2**60 - 1)
        assert check(f"void f(u8[{2**60}] a){{}}")["code"] == "E0400"
        capacity(check("void f(" + ",".join(f"u8 v{i}" for i in range(65)) + "){}"),
                 "parameters-per-function", 64, 65)
        capacity(check("struct Wide{" + "".join(f"u8 v{i};" for i in range(65)) + "};"),
                 "fields-per-record", 64, 65)
        capacity(check("void f(" + "Option<"*33 + "u8" + ">"*33 + " x){}"), "tagged-type-depth", 32, 33)
        generic = check(unknown)
        assert generic["code"] == "E0200" and not {"resource", "requested", "limit"}.intersection(generic)

        # Keep the last valid program live after a failed edit.
        check("i32 main(){return 42;}", status=0)
        with subprocess.Popen([stream, "--live", src], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, env={"PATH": ""}) as child:
            try:
                assert json.loads(child.stdout.readline())["ok"]
                src.write_text(module + "i32 main(){" + "#check(true);" * 1025 + "return 0;}")
                out, _ = child.communicate("reload 1\ncall main\nquit\n", timeout=10)
                failed, called = map(json.loads, out.splitlines())
                assert child.returncode == 0 and not failed["ok"] and failed["revision"] == 1
                capacity(failed["diagnostics"][0])
                assert called["ok"] and called["revision"] == 1 and called["value"] == 42
            finally:
                if child.poll() is None:
                    child.kill()
    print("Verified E0200 capacities, spans, output suppression and live rollback")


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
        assert modules >= 104 and len(standard) >= 25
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
    resources(args.cli.resolve())
    compare(args.cli.resolve(), args.zero.resolve())
