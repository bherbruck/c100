"""Exercise the foreground project watcher and compare publications with stage zero."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import tempfile

OFFLINE = {"PATH": "", "TMPDIR": "/unavailable", "LC_ALL": "C", "C100_CLANG": "/missing"}
ENTRY = """module main;
import lib;
i32 tick(i32 n){return lib.inc(n);}
i32 add(i32 x,i32 y){return x+y;}
i32 main(){#check(false);return 0;}
"""
LIB = "module lib; import nested.value; pub i32 inc(i32 n){return value.plus(n);}"
LEAF = "module nested.value; pub i32 plus(i32 n){return n+1;}"


def put(path, value):
    temp = path.with_suffix(".new")
    temp.write_text(value)
    temp.replace(path)


@contextmanager
def watch(tool, root, *args, log=None):
    command = [tool, "watch", "--project", str(root) + "//", *args]
    if log:
        command = [shutil.which("strace"), "-f", "-qq", "-o", log, "-e",
                   "trace=execve,execveat,openat2,connect,socket,creat", *command]
    with tempfile.TemporaryFile() as err, subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
            cwd=root.parent, env=OFFLINE, bufsize=0, start_new_session=True) as proc:
        def event(revision, ok=True, **want):
            data = proc.stdout.readline() if select.select([proc.stdout], [], [], 8)[0] else b""
            if not data:
                err.seek(0)
                raise AssertionError((args, proc.poll(), err.read()[-500:]))
            item = json.loads(data)
            for key, value in dict(revision=revision, ok=ok, **want).items():
                assert item.get(key) == value, (args, key, value, item)
            return item

        def quiet():
            assert not select.select([proc.stdout], [], [], .32)[0], "unexpected update"

        try:
            yield event, quiet
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, 15)
            proc.wait(timeout=10)


def compare(tool, root):
    entry = root / "main.c100"
    lib = root / "lib.c100"
    leaf = root / "nested/value.c100"
    root.mkdir()
    (root / "nested").mkdir()
    (root / "tests").mkdir()
    result = []
    with watch(tool, root, "--step", "tick") as (read, quiet):
        def event(revision, ok=True, **want):
            item = read(revision, ok, **want)
            codes = [d["code"] for d in item.get("diagnostics", [])]
            result.append((item["revision"], item["ok"], item.get("value"), codes))

        event(0, False)
        put(entry, ENTRY)
        event(0, False)
        put(lib, LIB)
        event(0, False)
        put(leaf, LEAF)
        event(1)
        event(1, value=1)
        put(root / "unused.c100", "invalid")
        put(root / "tests/ignored.c100", "invalid")
        quiet()
        put(leaf, LEAF.replace("+1", "+2"))
        event(2)
        event(2, value=3)
        put(leaf, "invalid")
        event(2, False)
        quiet()
        put(leaf, LEAF)
        event(3)
        event(3, value=4)
        put(entry, ENTRY.replace("main()", "other()"))
        event(3, False)
        put(entry, ENTRY)
        event(4)
        event(4, value=5)
        quiet()
    with watch(tool, root, "--call", "add", "-7", "49") as (event, quiet):
        event(1)
        event(1, value=42)
        quiet()
    # No implicit main call, even when the program would trap.
    with watch(tool, root) as (event, quiet):
        event(1)
        quiet()
    return result


def pinned(cli, root, log):
    entry = root / "main.c100"
    leaf = root / "nested/value.c100"
    pins = root.parent / "reviewed pins"
    pins.mkdir()
    pin = pins / "main.c100.lock"

    def issue():
        fresh = root.parent / "fresh pins"
        subprocess.run([cli, "lock", "--project", root, "--entry", "-o", fresh],
                       check=True, timeout=10)
        (fresh / pin.name).replace(pin)
        fresh.rmdir()

    with watch(cli, root, "--locked", pins, "--step", "tick", log=log) as (event, quiet):
        def stale(revision):
            assert event(revision, False)["diagnostics"][0]["code"] == "E0304"
            quiet()

        stale(0)
        issue()
        event(1)
        event(1, value=1)
        put(leaf, LEAF.replace("+1", "+3"))
        stale(1)
        issue()
        event(2)
        event(2, value=4)
        put(entry, ENTRY.replace("return lib.inc(n);", "#check(false);return lib.inc(n);"))
        event(3)
        assert "trap" in event(3, False)
        put(entry, ENTRY)
        event(4)
        event(4, value=7)
        pin.unlink()
        stale(4)
        issue()
        event(5)
        event(5, value=10)
        # A symlink must not make an ungranted source readable.
        outside = root.parent / "outside"
        outside.write_bytes(leaf.read_bytes())
        link = root / "link"
        link.symlink_to(outside)
        link.replace(leaf)
        event(5, False)
        quiet()
        put(leaf, outside.read_text())
        event(6)
        event(6, value=13)
        put(entry, ENTRY.replace("i32 add(", "i32 renamed("))
        event(6, False, error="incompatible interface")
        put(entry, ENTRY)
        event(7)
        event(7, value=16)
        quiet()
    if log:
        trace = log.read_text()
        assert "openat2(" in trace and "RESOLVE_BENEATH" in trace
        assert "execveat(" not in trace and "connect(" not in trace and "socket(" not in trace
        programs = {s.split('"')[1] for s in trace.splitlines() if 'execve("' in s}
        assert programs == {str(cli), str(cli.with_name("c100-ir")), str(cli.with_name("c100-plan"))}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--zero", required=True, type=Path)
    parser.add_argument("--cli", required=True, type=Path)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    cli = args.cli.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        root = work / "project $(touch invoked)"
        assert compare(cli, root) == compare(args.zero.resolve(), work / "oracle")
        pinned(cli, root, work / "trace" if args.trace else None)
        for bad in ([], ["--call"], ["--step", "tick", "3"], ["--native"], ["--extend"],
                    ["--locked"], ["--locked", root, "--locked", root], ["-o", "program"],
                    ["--call", "main", "--locked", root], ["--step", "1"],
                    ["--call", "add", "1", "2.0"], ["--call", "fn", *(["0"] * 65)]):
            command = [cli, "watch", "--project", root, *bad] if bad else [cli, "watch", root]
            proc = subprocess.run(command, env=OFFLINE, cwd=work, timeout=5, capture_output=True)
            assert proc.returncode == 2 and not proc.stdout, (bad, proc)
        assert not (work / "invoked").exists() and not (work / "program").exists()
    print("Project watch passed differential updates, lock renewal, rollback and safe directory probes")


if __name__ == "__main__":
    main()
