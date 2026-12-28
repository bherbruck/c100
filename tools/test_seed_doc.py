"""Compare the installed standalone Markdown path with stage zero, offline."""
import argparse
import difflib
import os
from pathlib import Path
import subprocess
import tempfile

from test_doc import COMMENTS, INLINE, TEMPLATES

ROOT = Path(__file__).resolve().parents[1]
OFFLINE = dict(os.environ, PATH="", TMPDIR="/unavailable", C100_CLANG="/unavailable")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cli", type=Path, required=True, help="installed bin/c100")
    parser.add_argument("--zero", type=Path, required=True, help="stage-zero oracle")
    args = parser.parse_args()
    cli, zero = args.cli.resolve(), args.zero.resolve()

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)

        def run(*argv, expected=0, exe=cli, env=OFFLINE, data=None):
            p = subprocess.run([exe, *argv], capture_output=True, input=data, cwd=work,
                               timeout=30, env=env)
            assert p.returncode == expected, (argv, p.returncode, p.stderr[:400])
            if expected:
                assert not p.stdout, (argv, p.stdout[:100])
                return p.stderr
            return p.stdout

        def compare(*argv):
            want = run("doc", *argv, exe=zero)
            got = run("doc", *argv)
            assert got == want, (argv, "".join(difflib.unified_diff(
                want.decode().splitlines(True), got.decode().splitlines(True)))[:1200])
            return got

        for path in sorted((ROOT / "examples").glob("*.c100")):
            compare(path)
        compare(ROOT / "compiler/seed.c100")
        for example in ("project", "async_project"):
            compare("--project", ROOT / "examples" / example)

        src = work / "one module.c100"
        for text in (COMMENTS, INLINE, TEMPLATES.replace("return 1;", "return unused::<i32,i32>(1,0);"),
                     "module host; #extern_c i32 number(i32 x);",
                     "module typed; Result<i32,u8> ok(){return Ok(42);}"):
            for nl in ("\n", "\r\n"):
                src.write_bytes(text.replace("\n", nl).encode())
                compare(src)
        src.write_text(TEMPLATES)
        compare(src)
        src.write_text(TEMPLATES.replace("return x;", "return x+;", 1))
        assert b"E0100" in run("doc", src, expected=1)
        src.write_bytes(b"module a; // " + b"a" * 2097152)
        run("doc", src, expected=2)

        root = work / "project $(touch invoked)"
        tests = root / "tests"
        tests.mkdir(parents=True)
        pins = work / "pins"
        project = ("doc", "--project", root)
        locked = (*project, "--locked", pins)
        for bad in (project, (*project, "--entry"), (*project, "--json"),
                    (*project, "--root", root), (*locked, "--locked", pins),
                    ("doc", src, "--locked"), ("doc", src, "--root", root, "--root", work)):
            run(*bad, expected=2)
        first = tests / "a `$(touch invoked)`.c100"
        first.write_text("module suite;")
        assert b"No public functions." in compare(*project[1:])
        first.write_text("""module suite;
import dep;
import tests.shared;
pub i32 example(){return dep.identity::<i32>(shared.one());}
i32 main(){#check(false);return 1;}
""")
        second = tests / "b.c100"
        second.write_text("""module suite;
import tests.shared;
import dep;
pub u8 inspect(){return dep.identity::<u8>(5);}
// Private trailing prose""")
        shared = tests / "shared.c100"
        shared.write_text("module tests.shared; pub i32 one(){return 1;}")
        os.link(shared, tests / "copy.c100")
        dep = root / "dep.c100"
        dep.write_text("""module dep;
import std.math;
enum Trouble { small, large };
i32 hidden(){return 3;}
// Template π.
pub T identity<T>(T value){return value;}
pub Result<i32,Trouble> checked(i32 x){
    if (x < 0) { return Err(Trouble.small); }
    return Ok(math.clamp(x,0,100));
}
pub async i32 delayed(){await yield_now();return hidden();}
""")
        (root / "unused.c100").write_text("invalid")
        (tests / "nested").mkdir()
        (tests / "nested/ignored.c100").write_text("invalid")
        output = compare(*project[1:])
        assert output.count(b"## suite\n") == 2 and output.count(b"### identity\n") == 1
        assert b"dep.Trouble.small, dep.Trouble.large" in output and b"tests/shared.c100" in output
        for word in (b"hidden", b"Private trailing prose", b"std.math", b"copy.c100", b"main()", bytes(root)):
            assert word not in output
        # Only lock publication needs the ordinary shell file utilities.
        run("lock", "--project", root, "-o", pins, env=os.environ)
        (pins / "extra").write_text("unrelated")
        assert run(*locked) == output
        pin = pins / "b.c100.lock"
        assert run("doc", second, "--root", root, "--locked", pin) == run(
            "doc", second, "--root", root)
        before = pin.read_bytes()
        pin.write_bytes(before[:-1])
        assert b"E0304" in run(*locked, expected=1)
        pin.unlink()
        run(*locked, expected=2)
        os.mkfifo(pin)
        run(*locked, expected=2)
        pin.unlink()
        pin.write_bytes(before)
        last = tests / "z.c100"
        last.symlink_to(first)
        run(*project, expected=2)
        last.unlink()
        for text in (b"module bad; i32 fail(){return missing;}", b"module bad; // \0"):
            last.write_bytes(text)
            run(*project, expected=1)
        last.unlink()
        bad_name = tests / "evil\n.c100"
        bad_name.write_text("module evil;")
        run(*project, expected=2)
        bad_name.unlink()
        assert run(*locked) == output and not (work / "invoked").exists()

        # Interrupted or changing snapshots cannot release a valid prefix.
        ir = cli.with_name("c100-ir")
        frame = b"\1" + bytes(16) + b"module a;\0\n## a\n\0"
        other = frame.replace(b"module a;", b"module b;")
        for data in (b"", frame * 2, frame + other + b"\2", (frame + other) * 2 + b"\2",
                     frame[:-1] * 2 + b"\2", bytes(8388609)):
            run("--document", "J", exe=ir, data=data, expected=2)
        assert run("--document", "J", exe=ir, data=frame * 4 + b"\2") == b"# Project API\n\n## a\n"

        # Simulate a completed pass followed by a same-inode source edit.
        # The second rendering would be identical without the source check.
        script = work / "snapshot/bin"
        script.mkdir(parents=True)
        (script / "c100").symlink_to(cli)
        (script / "c100-plan").symlink_to(cli.with_name("c100-plan"))
        helper = script / "c100-ir"
        helper.write_text("""#!/bin/sh
if [ "$1" = --document ] && [ "$2" = 0 ] && [ ! -f edited ]; then
    "$COMPILER" "$@" || exit 2
    printf '\\n// private change' >> "$EDIT"
    : > edited
    exit 0
fi
exec "$COMPILER" "$@"
""")
        helper.chmod(0o755)
        single = work / "changing/tests"
        single.mkdir(parents=True)
        source = single / "one.c100"
        source.write_text("module one; pub i32 one(){return 1;}")
        run("doc", "--project", single.parent, expected=2, exe=script / "c100",
            env=dict(OFFLINE, COMPILER=str(ir), EDIT=str(source)))
        assert (work / "edited").is_file()

    print("Standalone single-module and project documentation matched, with offline and atomicity checks")


if __name__ == "__main__":
    main()
