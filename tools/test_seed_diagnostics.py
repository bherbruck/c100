"""Differential checks for the installed checker's structured diagnostics."""
import argparse
import json
from pathlib import Path
import shlex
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
        proof = json.loads(run(cli, "prove", src, "--json", status=1))
        assert proof["diagnostics"] == [d] and "inventory" not in proof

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


def proof_errors(cli, zero):
    """Exercise both the temporary-lock and supplied-lock rejection paths."""
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        root = folder/'Dép "X"\n\\'
        (root/"sub").mkdir(parents=True)
        src = folder/'source \t"A" 🔎.c100'
        dep = root/"sub/value.c100"
        pin = folder/"pin"
        entry = "module entry; import sub.value; // λ\r\ni32 main(){return value.answer();}\n"
        helper = "module sub.value; // λ\r\npub i32 answer(){return 42;}\n"
        args = (src, "--root", root)
        src.write_text(entry)
        dep.write_text(helper)
        run(cli, "lock", *args, "-o", pin)
        original = pin.read_bytes()

        def rejected(path, code, token, *, pinned):
            options = ("--locked", pin) if pinned else ()
            for switches in ((), ("--strict",), ("--timeout", "0")):
                cmd = ("prove", *args, "--json", *switches, *options)
                direct, ref = [json.loads(run(cc, *cmd, status=1)) for cc in (cli, zero)]
                for report in (direct, ref):
                    assert report["schema"] == 1 and not report["ok"] and "inventory" not in report
                    first = report["diagnostics"][0]
                    assert first["severity"] == "error" and first["message"]
                    assert (first["file"], first["code"]) == (str(path), code), first
                    assert path.read_bytes()[first["start"]:first["end"]] == token, first
                assert direct["revision"] == ref["revision"]
                for key in ("start", "end"):
                    assert direct["diagnostics"][0][key] == ref["diagnostics"][0][key]
                if code == "E0600":
                    assert direct == ref

        # Locks cover the root's module/import names and complete imported
        # bytes. A valid dependency pin cannot authorize a foreign call.
        foreign = "#extern_c i32 step(i32 x);"
        for pinned in (False, True):
            src.write_text(entry.replace("i32 main", foreign+" i32 main"))
            run(cli, "check", *args, "--json")
            rejected(src, "E0600", foreign.encode(), pinned=pinned)
            src.write_text(entry.replace("value.answer()", "false"))
            rejected(src, "E0400", b"false", pinned=pinned)
            src.write_text(entry.replace("return value.answer();", "#prove(false);return 0;"))
            # The standalone mandatory pass runs before optional inventory
            # limits, including a zero budget. A refusal has no partial graph.
            mandatory = json.loads(run(cli, "check", *args, "--json", status=1))
            assert mandatory["diagnostics"][0]["code"] == "E0701"
            options = ("--locked", pin) if pinned else ()
            for switches in ((), ("--strict",), ("--timeout", "0")):
                failure = run(cli, "prove", *args, "--json", *switches, *options, status=1)
                assert json.loads(failure) == mandatory
            src.write_text(entry)
            dep.write_text(helper.replace("42", "@"))
            rejected(dep, "E0001", b"@", pinned=pinned)
            dep.write_text(helper)

        dep.write_text(helper.replace("42", "false"))
        rejected(dep, "E0400", b"false", pinned=False)
        rejected(src, "E0304", b"", pinned=True)
        assert pin.read_bytes() == original
        # Supply the canonical bytes for the type-invalid dependency to
        # reach semantic validation even in the pinned inventory pass.
        before, after = helper.encode(), dep.read_bytes()
        def record(data):
            return str(len(data)).encode()+b"\n"+data
        assert original.count(record(before)) == 1
        pin.write_bytes(original.replace(record(before), record(after)))
        rejected(dep, "E0400", b"false", pinned=True)

        dep.write_text(helper)
        pin.write_bytes(original)
        src.write_text(entry+"void guarded(bool x){#check(x);}")
        # A completed strict inventory with an unresolved check is a
        # status-1 report, not a source error. Keep all obligations.
        for options in ((), ("--locked", pin)):
            report = json.loads(run(cli, "prove", *args, "--json", "--strict", *options, status=1))
            assert report["inventory"]["enforcement"]["blocked"] == 1 and not report["ok"]

        # Force a change between the failed lock attempt and diagnostic
        # replay. A different error, a new span and a passing recheck
        # must all preserve rejection without reporting the changed input.
        proxy = folder/"bin"
        proxy.mkdir()
        shutil.copy2(cli, proxy/"c100")
        (proxy/"c100-plan").symlink_to(cli.with_name("c100-plan"))
        ir = proxy/"c100-ir"
        ir.write_text("#!/bin/sh\n"
                      'if [ "$1" = --check-json ]; then\n'
                      f"  cp {shlex.quote(str(folder/'edit'))} {shlex.quote(str(dep))}\n"
                      "fi\n"
                      f'exec {shlex.quote(str(cli.with_name("c100-ir")))} "$@"\n')
        ir.chmod(0o700)
        for replacement in ("@", " false", "42"):
            dep.write_text(helper.replace("42", "false"))
            (folder/"edit").write_text(helper.replace("42", replacement))
            failure = json.loads(run(proxy/"c100", "prove", *args, "--json", status=1))
            assert failure == {"schema": 1, "revision": None, "ok": False, "diagnostics": []}
    print("Matched file proof errors, foreign import refusals, imported spans and pin precedence")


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
    proof_errors(args.cli.resolve(), args.zero.resolve())
    compare(args.cli.resolve(), args.zero.resolve())
