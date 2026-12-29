"""Exercise foreground file and project watches and compare publications with stage zero."""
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
def watch(tool, root, *args, log=None, file=False, timeout=8):
    target = [root] if file else ["--project", str(root) + "//"]
    command = [tool, "watch", *target, *args]
    if log:
        command = [shutil.which("strace"), "-f", "-qq", "-o", log, "-e",
                   "trace=execve,execveat,openat2,connect,socket,creat", *command]
    with tempfile.TemporaryFile() as err, subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
            cwd=root.parent, env=OFFLINE, bufsize=0, start_new_session=True) as proc:
        def event(revision, ok=True, **want):
            data = proc.stdout.readline() if select.select([proc.stdout], [], [], timeout)[0] else b""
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


def guarded(cli, root):
    """A proof-only change must retry the foreground action exactly once."""
    root.mkdir()
    entry = root / "main.c100"
    helper = root / "helper.c100"
    proof = root.parent / "evidence $ file"
    pins = root.parent / "guarded pins"
    args = ["--require-cert", "center@ordered-calls-v1", proof]
    params = ",".join(f"i32 a{i}" for i in range(64))
    put(entry, """module main;
import helper;
#pure u32 center(u32 x,u32 y) #requires(x<=y) #ensures(x<=result && result<=y) {
    return helper.half(x,y);
}
i32 main(){return cast<i32>(center(40,44));}
i32 tick(i32 n){return n+main();}
""" + f"i32 last({params}){{return a63;}}")
    put(helper, ("module helper;pub #pure u32 half(u32 x,u32 y) #requires(x<=y) "
                 "#ensures(x<=result && result<=y){return x+(y-x)/2;}"))
    subprocess.run([cli, "lock", "--project", root, "--entry", "-o", pins], check=True, timeout=10)
    subprocess.run([cli, "prove", entry, "--certify", "center", "-o", proof], check=True, timeout=10)
    good = proof.read_text()
    proof.unlink()
    with watch(cli, root, *args, "--locked", pins, "--step", "tick") as (event, quiet):
        assert event(0, False)["diagnostics"][0]["code"] == "E0700"
        quiet()
        put(proof, good)
        event(1)
        event(1, value=42)
        put(proof, good[:-1])
        assert event(1, False)["diagnostics"][0]["code"] == "E0700"
        quiet()
        put(proof, good)
        event(2)
        event(2, value=84)
        quiet()
    with watch(cli, root, "--locked", pins, *args) as (event, quiet):
        event(1)
        quiet()
    with watch(cli, root, *args, "--call", "last", *map(str, range(64))) as (event, quiet):
        event(1)
        event(1, value=63)
        quiet()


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


def file_edits(tool, directory, log=None):
    # Pin and source live outside the granted import root. A sibling
    # decoy must never satisfy an import when --root is present.
    directory.mkdir()
    root = directory / "module root"
    root.mkdir()
    src = directory / "entry $(touch invoked).c100"
    body = "module demo; import lib; i32 tick(i32 n){return lib.inc(n);}"
    lib = root / "lib.c100"
    leaf = root / "nested/value.c100"
    leaf.parent.mkdir()
    put(directory / "lib.c100", "invalid")
    pin = directory / "reviewed locks/selected.lock"
    pin.parent.mkdir()

    def issue():
        tmp = pin.with_suffix(".tmp")
        subprocess.run([tool, "lock", src, "--root", root, "-o", tmp], check=True, timeout=15)
        tmp.replace(pin)

    put(src, body)
    put(lib, LIB)
    put(leaf, LEAF)
    issue()
    events = []
    with watch(tool, src, "--locked", pin, "--root", root, "--step", "tick",
               file=True, log=log) as (event, quiet):
        def read(rev, ok=True, **want):
            item = event(rev, ok, **want)
            events.append((item["revision"], item["ok"], item.get("value"),
                           [d["code"] for d in item.get("diagnostics", [])]))

        read(1)
        read(1, value=1)
        put(directory / "lib.c100", "still invalid")
        put(pin.parent / "unused.lock", "invalid")
        quiet()
        put(leaf, LEAF.replace("+1", "+4"))
        read(1, False)
        quiet()
        issue()
        read(2)
        read(2, value=5)
        put(src, "/*")
        read(2, False)
        put(src, body.replace("lib.inc(n)", "lib.inc(n)+2"))
        read(3)
        read(3, value=11)
        quiet()
    if log:
        lines = log.read_text().splitlines()
        programs = {s.split('"')[1] for s in lines if 'execve("' in s}
        assert programs == {str(tool), str(tool.with_name("c100-ir")), str(tool.with_name("c100-plan"))}
        assert not any(k in s for s in lines for k in ("execveat(", "socket(", "connect(", "creat("))
        probes = {s.split("openat2(", 1)[1].split('",', 1)[0] for s in lines if "openat2(" in s}
        assert probes == {f'6, "{src.name}', f'5, "{pin.name}', '3, "lib.c100',
                          '3, "nested/value.c100'}, probes
        assert all("RESOLVE_BENEATH" in s and "RESOLVE_NO_SYMLINKS" in s
                   for s in lines if "openat2(" in s)
    with watch(tool, src, "--root", root, "--locked", pin, "--call", "tick", "-1",
               file=True) as (event, quiet):
        event(1)
        event(1, value=5)
        quiet()
    assert not (directory / "invoked").exists()
    return events


def file_evidence(cli, work, backend=(), log=None):
    """Guard a library with distinct source, import, lock and proof directories."""
    work.mkdir()
    root = work / "imports"
    root.mkdir()
    src = work / "library $.c100"
    helper = root / "helper.c100"
    decoy = work / "helper.c100"
    pin = work / "locks" / "selected.pin"
    pin.parent.mkdir()
    cert = work.parent / "watch $.cert"
    body = """module demo;
import helper;
#pure u32 center(u32 x,u32 y) #requires(x<=y) #ensures(x<=result && result<=y){
    return helper.half(x,y);
}
i32 tick(i32 n){return n+cast<i32>(center(40,44));}
"""
    base = ("module helper;pub #pure u32 half(u32 x,u32 y) #requires(x<=y)"
            " #ensures(x<=result && result<=y){return x+(y-x)/2;}")
    put(src, body)
    put(helper, base)
    put(decoy, "invalid")
    graph = [src, "--root", root]
    policy = ["--require-cert", "center@ordered-calls-v1", cert]

    def issue():
        tmp = pin.with_suffix(".tmp")
        subprocess.run([cli, "lock", *graph, "-o", tmp], check=True, timeout=10)
        tmp.replace(pin)

    def certify():
        tmp = work / "new proof"
        subprocess.run([cli, "prove", *graph, "--certify", "center", "--locked", pin,
                        "-o", tmp], check=True, timeout=10)
        tmp.replace(cert)

    issue()
    cert.unlink(missing_ok=True)
    # Pin tools by open executable, even if both names change between edits.
    tools = []
    if backend:
        tools = ["--native", work / "LLVM pin", work / "linker pin"]
        for link, tool in zip(tools[1:], backend[1:]):
            link.symlink_to(tool)
    with watch(cli, src, *policy, "--locked", pin, *tools, "--root", root, "--step", "tick",
               file=True, log=log) as (event, quiet):
        def reject(rev, code):
            assert event(rev, False)["diagnostics"][0]["code"] == code
            quiet()

        reject(0, "E0700")
        certify()
        first = event(1)
        assert first.get("native", False) == bool(backend)
        event(1, value=42)
        for link in tools[1:]:
            link.unlink()
        put(decoy, "still invalid")
        quiet()
        put(helper, base.replace("/2", "/3"))
        reject(1, "E0304")
        issue()
        reject(1, "E0700")
        certify()
        edit = event(2)
        if backend:
            assert edit["native_emitted"] == 1 and edit["native_reused"] == 2, edit
        event(2, value=83)
        saved = cert.read_text()
        put(cert, saved[:-1])
        reject(2, "E0700")
        put(cert, saved)
        repair = event(3)
        if backend:
            assert repair["native_emitted"] == 0 and repair["native_reused"] == 3, repair
        event(3, value=124)
        invalid = body.replace("n+cast<i32>(center(40,44))", "1/(n-124)")
        put(src, invalid)
        event(4)
        trap = event(4, False, trap="T0002")
        assert invalid[trap["start"]:trap["end"]] == "1/(n-124)", trap
        put(src, body)
        event(5)
        event(5, value=165)
        quiet()
    if log:
        trace = log.read_text()
        # The initial image, one dependency patch and two changes to tick.
        # No launch on stale pins, rejected evidence or an identical repair.
        assert trace.count("-filetype=obj") == trace.count("-static") == 4, trace[-1000:]
        assert trace.count('"/proc/self/fd/3"') == 3, trace[-1000:]
    with watch(cli, *graph, *backend, *policy, "--call", "center", "40", "44",
               file=True) as (event, quiet):
        event(1)
        event(1, value=41)
        quiet()


def derived_watches(cli, root, trace=False):
    """A rejected or stale candidate cannot run an action or change the guard."""
    from test_seed_native import tool_env
    env = tool_env()
    native = ["--native", env["C100_LLC"], env["C100_LD"]]
    guard = ["--derive-cert", "midpoint@ordered-quotient-v1"]
    root.mkdir()
    app = root / "main.c100"
    base = (Path(__file__).resolve().parents[1]/"examples/midpoint.c100").read_text()
    prefix = base.split("i32 main()",1)[0]
    step = "i32 tick(i32 n){return n+cast<i32>(midpoint(40,48));}"
    bad = "return a;"
    good = "return a + (b - a) / 2;"
    def descriptor(rev):
        return dict(function="midpoint", requiredRule="ordered-quotient-v1",
                    evidence="derived", revision=rev, scope="typed-ast", status="checked")

    for backend in ([], native):
        for file in (True, False):
            selected = []
            program = prefix+step
            if not file:
                program += "i32 main(){return 0;}"
                if not backend:
                    selected = ["--async", "job"]
                    program += "async i32 job(){#check(false);return 7;}"
            put(app, program)
            locks = root / ("file.pin" if file else "pins")
            temp = root / "fresh"
            scope = [app, "--root", root] if file else ["--project", root, "--entry", *selected]
            subprocess.run([cli,"lock",*scope,"-o",temp],timeout=12,check=True)
            if file:
                temp.replace(locks)
                pin = locks
            else:
                locks.mkdir(exist_ok=True)
                pin = locks / "main.c100.lock"
                (temp / pin.name).replace(pin)
                temp.rmdir()
            action = ["--call", "midpoint", "40", "48"] if file else ["--step", "tick"]
            target = [app, "--root", root] if file else [root]
            log = root / "native.trace" if trace and backend else None
            put(app, program.replace(good,bad))
            with watch(cli, *target, *guard, "--locked", locks, *selected, *backend, *action,
                       file=file, log=log, timeout=20) as (event, quiet):
                initial = event(0, False, failedCertificate="midpoint")
                assert "activeCertificate" not in initial, initial
                bad_proof = initial["diagnostics"][0]["code"]
                assert bad_proof == "E0700"
                put(app, program)
                event(1, activeCertificate=descriptor(1))
                event(1, value=44)
                put(app, program.replace(good,bad))
                rejected = event(1, False, failedCertificate="midpoint", activeCertificate=descriptor(1))
                assert rejected["diagnostics"][0]["code"] == "E0700"
                quiet()
                if not file:
                    saved = pin.read_text()
                    put(pin, saved[:-1])
                    stale = event(1, False, activeCertificate=descriptor(1))
                    assert stale["diagnostics"][0]["code"] == "E0304" and "failedCertificate" not in stale
                    put(app, program.replace("/ 2;", "/ 4;"))
                    assert event(1, False)["diagnostics"][0]["code"] == "E0304"
                    put(pin, saved)
                else:
                    put(app, program.replace("/ 2;", "/ 4;"))
                event(2, activeCertificate=descriptor(2))
                event(2, value=42 if file else 86)
                quiet()
            if log:
                calls = log.read_text()
                assert calls.count("-filetype=obj") == calls.count("-static") == 2, calls[-1000:]


def growth(cli, work, backend):
    root = work / "watch growth"
    root.mkdir()
    src = root / "main.c100"
    base = "module hot; i32 main(){return 0;} i32 tick(i32 n){return n+1;}"
    more = ("module hot; i32 helper(i32 n){return n+2;} i32 main(){return 0;}"
            " i32 tick(i32 n){return helper(n);}")
    for tools in ([], backend):
        for file in (True, False):
            put(src, base)
            with watch(cli, src if file else root, *tools, "--extend", "--step", "tick",
                       file=file, timeout=20) as (event, quiet):
                event(1)
                event(1, value=1)
                put(src, more)
                event(2)
                event(2, value=3)
                put(src, base)
                event(2, False, error="incompatible interface")
                quiet()
                put(src, more.replace("n+2", "n+4"))
                event(3)
                event(3, value=7)
                quiet()


def native_watches(cli, work, log):
    from test_seed_native import tool_env
    env = tool_env()
    backend = ["--native", env["C100_LLC"], env["C100_LD"]]
    growth(cli, work, backend)
    file_evidence(cli, work / "native guarded", backend, log)
    # Carry both path words, two tool paths and the requirement without
    # reducing the raw action's 64-argument allowance.
    project = work / "native project"
    project.mkdir()
    entry = project / "main.c100"
    params = ",".join(f"i32 a{i}" for i in range(64))
    source = (Path(__file__).resolve().parents[1] / "examples/midpoint.c100").read_text()
    source += f"i32 last({params}){{return a63;}}"
    put(entry, source)
    pins = work / "native pins"
    cert = work / "native proof"
    subprocess.run([cli, "lock", "--project", project, "--entry", "-o", pins], check=True, timeout=10)
    subprocess.run([cli, "prove", entry, "--certify", "midpoint", "-o", cert], check=True, timeout=10)
    guard = ["--require-cert", "midpoint", cert]
    action = ["--call", "last", *map(str, range(64))]
    with watch(cli, entry, "--locked", pins / "main.c100.lock", "--extend", *backend, *guard, *action,
               file=True) as (event, quiet):
        event(1, native=True)
        event(1, value=63)
        quiet()
    with watch(cli, project, *backend, *guard, "--locked", pins, *action) as (event, quiet):
        event(1, native=True)
        event(1, value=63)
        put(entry, source.replace("return a63;", "return a63-1;"))
        event(2, native_emitted=1, native_reused=2)
        event(2, value=62)
        good = cert.read_text()
        put(cert, good[:-1])
        assert event(2, False)["diagnostics"][0]["code"] == "E0700"
        quiet()
        put(cert, good)
        event(3, native_emitted=0, native_reused=3)
        event(3, value=62)
    # A failed pin or launch must not turn into a successful VM call.
    with watch(cli, project, "--native", "/bin/false", backend[2], "--call", "last",
               *map(str, range(64))) as (event, quiet):
        event(0, False, error="worker failed")
        quiet()
    with watch(cli, entry, *backend, file=True) as (event, quiet):
        event(1, native=True)
        quiet()
        put(entry, source+"async i32 extra(){return 1;}")
        assert event(1, False)["diagnostics"][0]["code"] == "E0700"
        quiet()
        put(entry, source)
        event(2, native=True)
        quiet()
    for target in ([entry], ["--project", project]):
        for flags in (backend+backend, guard+guard, backend[:-1], ["--native", "llc", "ld"],
                      backend[:2]+["/"], guard[:-1], [*backend, *guard, *action, "64"]):
            p = subprocess.run([cli, "watch", *target, *flags], capture_output=True, env=OFFLINE, timeout=5)
            assert p.returncode == 2 and not p.stdout, (target, flags, p)
    engine = cli.with_name("c100-ir")
    for raw in (["--watch-file-locked", "name", "pin"], ["--watch-project"]):
        for args in (backend, backend[:-1], backend+guard, backend+guard[:-1], backend+backend+["status"]):
            p = subprocess.run([engine, *raw, *args], capture_output=True, env=OFFLINE, timeout=5)
            assert p.returncode == 2 and not p.stdout, (raw, args, p)


def file_guards(cli, work):
    # Missing files are recoverable. No watch input may follow a symlink,
    # read a FIFO, run an implicit action or be retargeted by a directory swap.
    root = work / "entry directory"
    root.mkdir()
    src = root / "no-main.c100"
    source = "module demo; import lib; i32 tick(i32 n){return lib.inc(n);}"
    with watch(cli, src, file=True) as (event, quiet):
        event(0, False)
        put(src, source)
        assert event(0, False)["diagnostics"][0]["code"] == "E0301"
        put(root / "lib.c100", "module lib; pub i32 inc(i32 n){return n+1;}")
        event(1)
        quiet()
        saved = work / "stable grant"
        root.rename(saved)
        root.mkdir()
        put(src, "invalid")
        quiet()
        active = saved / src.name
        link = saved / "link"
        link.symlink_to(src)
        link.replace(active)
        event(1, False, error="source unavailable")
        active.unlink()
        put(active, source)
        event(2)
        quiet()
    # Two explicit basenames must not consume any of the 64 scalar slots
    # available to the action, or enlarge unrelated raw command limits.
    params = ",".join(f"i32 a{i}" for i in range(64))
    put(src, f"module many; i32 last({params}){{return a63;}}")
    reviewed = root / "many.lock"
    subprocess.run([cli, "lock", src, "-o", reviewed], timeout=15, check=True)
    call = [src, "--locked", reviewed, "--call", "last", *map(str, range(64))]
    with watch(cli, *call, file=True) as (event, quiet):
        event(1)
        event(1, value=63)
        # Even an identical root must pass lock validation before reuse.
        approved = reviewed.read_text()
        put(reviewed, "invalid")
        assert event(1, False)["diagnostics"][0]["code"] == "E0304"
        put(reviewed, approved)
        event(2, semantic_checked=0, semantic_reused=1)
        event(2, value=63)
        quiet()
    pin = root / "pin"
    pin.symlink_to(src)
    fifo = root / "pipe"
    os.mkfifo(fifo)
    for args in ([*call, "64"], [pin], [fifo], [src, "--locked", pin], [src, "--locked", fifo],
                 [src, "--root", root, "--root", root], [src, "--locked", src, "--locked", src],
                 [src, "--root"], [src, "--locked"], [src, "--extend", "--extend"], [src, "--native"]):
        p = subprocess.run([cli, "watch", *args], capture_output=True, env=OFFLINE, timeout=5)
        assert p.returncode == 2 and not p.stdout, args
    # Only . and .. have special meaning. A 255-byte file component
    # and a lock named ... must still select the intended files.
    longest = root / ("x" * 250 + ".c100")
    longest.write_bytes(src.read_bytes())
    dots = root / "..."
    subprocess.run([cli, "lock", longest, "-o", dots], timeout=15, check=True)
    with watch(cli, longest, "--locked", dots, *call[3:], file=True) as (event, quiet):
        event(1)
        event(1, value=63)
        quiet()
    for basename in ("", ".", "..", "nested/name", "/outside", "x" * 256):
        for argv in (["--watch-file", basename], ["--watch-file-locked", "ok", basename]):
            p = subprocess.run([cli.with_name("c100-ir"), *argv, "status"],
                               capture_output=True, env=OFFLINE, timeout=5)
            assert p.returncode == 2 and not p.stdout, argv


def indexed_edits(cli, work):
    # Both function names hash to 28568 in the live declaration table.
    src = work / "collision.c100"
    text = """module collision;
const i32 delta=1;
i32 fn110(){return 40;}
i32 fn4105(){return delta+1;}
i32 main(){i32 n=fn4105();return fn110()+n;}
"""
    put(src, text)
    with watch(cli, src, "--call", "main", file=True) as (event, quiet):
        event(1, semantic_checked=3, semantic_reused=0)
        event(1, value=42)
        put(src, text.replace("fn4105(){", "fn110(){"))
        assert event(1, False)["diagnostics"][0]["code"] == "E0302"
        put(src, text.replace("return 40", "return 30"))
        event(2, semantic_checked=1, semantic_reused=2)
        event(2, value=32)
        put(src, text.replace("delta+1", "missing+1"))
        assert event(2, False)["diagnostics"][0]["code"] == "E0301"
        put(src, text)
        event(3, semantic_checked=1, semantic_reused=2)
        event(3, value=42)
        quiet()


def mixed_edits(cli, work):
    # Reordering through the declaration cache must never mark an
    # ineligible array body as reusable. Its element metadata is local
    # to the new check, even across multiple scalar-only edits.
    src = work / "mixed.c100"
    text = """module mixed;
i32 scalar(){return 40;}
i32 array(){i32[2] a=[1,2];return a[1];}
i32 main(){return scalar()+array();}
"""
    put(src, text)
    with watch(cli, src, "--call", "main", file=True) as (event, quiet):
        event(1, semantic_checked=3, semantic_reused=0)
        event(1, value=42)
        for revision, value in enumerate((50, 60, 70), 2):
            put(src, text.replace("40", str(value)))
            event(revision, semantic_checked=2, semantic_reused=1)
            event(revision, value=value+2)
        # The extra tokens shift both later bodies. Only main may
        # relocate. The array still needs fresh local metadata, and
        # the failed edit below must preserve the committed revision.
        put(src, text.replace("40", "1+39"))
        event(5, semantic_checked=2, semantic_reused=1)
        event(5, value=42)
        put(src, text.replace("40", "1+missing"))
        assert event(5, False)["diagnostics"][0]["code"] == "E0301"
        put(src, text.replace("40", "1+29"))
        event(6, semantic_checked=2, semantic_reused=1)
        event(6, value=32)
        quiet()


def large_live_table(cli, work):
    # Regression for live IDs that once overlapped the frame cells
    # used by schedule metadata during a separate --eval invocation.
    src = work / "many.c100"
    text = "module many;\n" + "".join(f"i32 f{i}(){{return {i};}}\n" for i in range(512))
    put(src, text)
    with watch(cli, src, "--call", "f413", file=True) as (event, quiet):
        event(1, semantic_checked=512)
        event(1, value=413)
        put(src, text.replace("return 413;", "return 900;"))
        event(2, semantic_checked=1, semantic_reused=511)
        event(2, value=900)
        quiet()


def compiler_edits(cli, work):
    seed = (Path(__file__).resolve().parents[1] / "compiler/seed.c100").read_text()
    src = work / "compiler source.c100"
    put(src, seed)
    with watch(cli, src, "--call", "digit", "48", file=True) as (event, quiet):
        total = event(1, semantic_reused=0)["semantic_checked"]
        event(1, value=1)
        put(src, seed.replace("48 <= c", "49 <= c"))
        edited = event(2)
        assert edited["semantic_reused"] > 1000
        assert edited["semantic_checked"] + edited["semantic_reused"] == total
        event(2, value=0)
        put(src, seed)
        event(3, semantic_checked=edited["semantic_checked"],
              semantic_reused=edited["semantic_reused"])
        event(3, value=1)
        quiet()


def async_declarations(tool, root):
    """Foreground watches check async bodies but run only synchronous actions."""
    root.mkdir()
    src = root / "main.c100"
    code = ("module background;async i32 work(){await yield_now();return 7;}"
            "i32 main(){return 42;}")
    put(src, code)
    with watch(tool, src, "--call", "work", file=True) as (event, quiet):
        event(1)
        event(1, False, error="async function requires start")
        quiet()
    with watch(tool, root, "--call", "main") as (event, quiet):
        event(1)
        event(1, value=42)
        put(src, code.replace("return 7", "return false"))
        assert event(1, False)["diagnostics"][0]["code"] == "E0400"
        put(src, code.replace("return 42", "return 43"))
        event(2)
        event(2, value=43)
        quiet()


def project_tasks(cli, root):
    """Check selected tasks on each watched graph. Only synchronous probes may run."""
    root.mkdir()
    src, dep = root / "main.c100", root / "helper.c100"
    code = """module entry;
import helper;
async i32 work_1(){await yield_now(); #check(false); return helper.delta();}
async u32 other(){return 7;}
async i32 argument(i32 n){return n;}
async bool flag(){return false;}
i32 tick(i32 n){return n+helper.delta();}
#pure u32 center(u32 a,u32 b) #requires(a<=b) #ensures(a<=result && result<=b) {
    return a+(b-a)/2;
}
"""
    lib = "module helper; pub i32 delta(){return 1;} pub async i32 hidden(){return 0;}"
    task = ["--async", "work_1"]
    put(src, code)
    put(dep, lib)
    with watch(cli, root) as (event, quiet):
        assert event(0, False)["diagnostics"][0]["code"] == "E0301"
    for name in ("absent", "argument", "flag", "hidden", "tick"):
        with watch(cli, root, "--async", name) as (event, quiet):
            assert event(0, False)["diagnostics"][0]["code"] == "E0400"
    with watch(cli, root, *task, "--step", "tick") as (event, quiet):
        event(1)
        event(1, value=1)
        put(src, code.replace("work_1", "gone") + "i32 main(){return 0;}")
        assert event(1, False)["diagnostics"][0]["code"] == "E0400"
        quiet()
        put(src, code.replace("return helper.delta()", "return false"))
        assert event(1, False)["diagnostics"][0]["code"] == "E0400"
        put(src, code)
        event(2)
        event(2, value=2)
        put(dep, lib.replace("return 1", "return 3"))
        event(3)
        event(3, value=5)
        quiet()
    with watch(cli, root, "--extend", "--async", "other", "--call", "tick", "7") as (event, quiet):
        event(1)
        event(1, value=10)
    with watch(cli, root, *task, "--call", "work_1") as (event, quiet):
        event(1)
        event(1, False, error="async function requires start")
    pins = root.parent / "task pins"
    pins.mkdir()
    fresh = root.parent / "fresh task locks"

    def issue():
        subprocess.run([cli, "lock", "--project", root, "--entry", *task, "-o", fresh],
                       check=True, timeout=10)
        (fresh / "main.c100.lock").replace(pins / "main.c100.lock")
        fresh.rmdir()

    issue()
    with watch(cli, root, "--locked", pins, *task, "--step", "tick") as (event, quiet):
        event(1)
        event(1, value=3)
        put(dep, lib)
        assert event(1, False)["diagnostics"][0]["code"] == "E0304"
        quiet()
        issue()
        event(2)
        event(2, value=4)
    proof = root.parent / "task proof"
    subprocess.run([cli, "prove", src, "--certify", "center", "-o", proof], check=True, timeout=10)
    good = proof.read_text()
    proof.unlink()
    with watch(cli, root, "--require-cert", "center", proof, *task, "--locked", pins) as (event, quiet):
        assert event(0, False)["diagnostics"][0]["code"] == "E0700"
        put(proof, good)
        event(1)
        quiet()
        put(proof, good[:-1])
        assert event(1, False)["diagnostics"][0]["code"] == "E0700"
    native = ["--native", "/missing/llc", "/missing/ld"]
    for bad in (["--async"], ["--async", ""], ["--async", "no-name"], [*task, *task],
                [*task, "--input-hex", "00"], [*task, "--stdin"], [*native, *task], [*task, *native],
                ["--call", "tick", *task]):
        # Even a missing native backend must be rejected by the planner
        # before the launcher can attempt to open either tool.
        args = ["watch", "--project", str(root), *bad]
        frame = ("\0".join(args) + "\0\0").encode()
        plan = subprocess.run([cli.with_name("c100-plan")], env=OFFLINE, input=frame,
                              timeout=5, capture_output=True)
        assert plan.returncode == 2 and not plan.stdout, (bad, plan)
        result = subprocess.run([cli, *args], env=OFFLINE, timeout=5, capture_output=True)
        assert result.returncode == 2 and not result.stdout, (bad, result)
    result = subprocess.run([cli, "watch", src, *task], env=OFFLINE, timeout=5, capture_output=True)
    assert result.returncode == 2 and not result.stdout, result
    for bad in (["--watch-project", "--async", "work_1"],
                ["--watch-project-locked", "--async", "", "status"],
                ["--watch-file", src.name, *task, "status"]):
        raw = subprocess.run([cli.with_name("c100-ir"), *bad], env=OFFLINE, input=b"",
                             timeout=5, capture_output=True)
        assert raw.returncode == 2 and not raw.stdout, (bad, raw)


def service_arguments(cli, root):
    """Observe argv at the private worker boundary without starting a listener."""
    root.mkdir()
    driver = root / "c100"
    plan = root / "c100-plan"
    worker = root / "c100-ir"
    shutil.copy2(cli, driver)
    shutil.copy2(cli.with_name("c100-plan"), plan)
    worker.write_text("#!/bin/sh\nprintf '%s\\000' \"$@\"\n")
    worker.chmod(0o700)
    app = root / "project $ words"
    pins = root / "pin tree"
    app.mkdir()
    pins.mkdir()
    entry = app / "main.c100"
    pin = pins / "main.c100.lock"
    entry.touch()
    pin.touch()
    project = ["--project", app]
    guard = ["--require-cert", "f@ordered-calls-v1", "file $(touch invoked)\n"]
    backend = ["--native", "/llc tool", "/ld $ tool"]
    task = ["--async", "work_1"]
    name = ["--session", "worker-1"]

    def launch(args, expected):
        p = subprocess.run([driver, *args], cwd=root, input=b"", env=OFFLINE,
                           capture_output=True, timeout=5)
        words = b"".join(os.fsencode(arg) + b"\0" for arg in expected)
        assert p.returncode == 0 and not p.stderr and p.stdout == words, (args, p)

    launch(["live", entry, "--extend", *guard, *backend],
           ["--extend", "--live-native", entry, *backend[1:], *guard])
    launch(["live", *project, *guard, "--locked", pins, *backend],
           ["--live-project-native-locked", *backend[1:], *guard])
    launch(["live", entry, "--root", app, *guard, "--locked", pin, *backend],
           ["--live-file-locked", entry.name, pin.name, *backend, *guard])
    launch(["serve", entry, *name, *guard, "--watch", *backend],
           ["--serve-watch", name[1], entry, *backend[1:], *guard])
    launch(["serve", entry, *name, "--root", app],
           ["--serve-file", entry.name, name[1]])
    launch(["serve", entry, *name, "--watch", "--extend", *guard, "--locked", pin, *backend],
           ["--extend", "--serve-file-watch-locked", entry.name, pin.name, name[1], *backend[1:], *guard])
    derive = ["--derive-cert", "f@ordered-calls-v1"]
    launch(["watch", entry, *derive, "--locked", pin, *backend, "--step", "tick"],
           ["--watch-file-locked", entry.name, pin.name, *backend, *derive, "step", "tick"])
    launch(["watch", *project, *derive, *task, "--call", "f", "-1", "true"],
           ["--watch-project", *task, *derive, "call", "f", "-1", "true"])
    launch(["live", entry, *derive], ["--live", entry, *derive])
    launch(["live", entry, *derive, *backend], ["--live-native", entry, *backend[1:], *derive])
    launch(["live", entry, *derive, "--root", app, "--locked", pin, *backend],
           ["--live-file-locked", entry.name, pin.name, *backend, *derive])
    launch(["live", *project, *derive, "--locked", pins, *backend],
           ["--live-project-native-locked", *backend[1:], *derive])
    launch(["serve", entry, *name, *derive, "--watch", *backend],
           ["--serve-watch", name[1], entry, *backend[1:], *derive])
    launch(["serve", *project, *name, *derive, *task, "--watch", "--locked", pins],
           ["--serve-project-watch-locked", name[1], *task, *derive])
    launch(["serve", *project, *name, *guard, *task, "--extend", "--locked", pins],
           ["--extend", "--serve-project-locked", name[1], *task, *guard])
    launch(["watch", entry, *backend, "--root", app, "--extend", *guard, "--locked", pin],
           ["--extend", "--watch-file-locked", entry.name, pin.name, *backend, *guard, "status"])
    args = ["watch", *project, *guard, "--locked", pins, *task, "--call", "f", "-1", "true"]
    launch(args, ["--watch-project-locked", *task, *guard, "call", "f", "-1", "true"])
    assert not (root / "invoked").exists()

    # A partial worker request must not start a service with fewer grants.
    raw = b"".join(os.fsencode(arg) + b"\0" for arg in args) + b"\0"
    fields = subprocess.check_output([plan], input=raw, timeout=5).decode().split()
    assert fields[-1] == "0"
    for bad in (fields[:-1], fields[:-2] + ["9999", "0"], fields + ["0"]):
        plan.write_text("#!/bin/sh\nprintf '%s' '" + " ".join(bad) + "'\n")
        p = subprocess.run([driver, *args], cwd=root, input=b"", env=OFFLINE,
                           capture_output=True, timeout=5)
        assert p.returncode == 2 and not p.stdout, (bad, p)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--zero", required=True, type=Path)
    parser.add_argument("--cli", required=True, type=Path)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    cli = args.cli.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        service_arguments(cli, work / "service argv")
        log = work / "file.trace" if args.trace else None
        assert file_edits(cli, work / "file", log) == file_edits(args.zero.resolve(), work / "reference")
        file_guards(cli, work)
        derived_watches(cli, work / "derived", args.trace)
        file_evidence(cli, work / "guarded file")
        native_watches(cli, work, work / "native.trace" if args.trace else None)
        async_declarations(cli, work / "async")
        project_tasks(cli, work / "task entry")
        async_declarations(args.zero.resolve(), work / "async zero")
        indexed_edits(cli, work)
        mixed_edits(cli, work)
        large_live_table(cli, work)
        compiler_edits(cli, work)
        root = work / "project $(touch invoked)"
        assert compare(cli, root) == compare(args.zero.resolve(), work / "oracle")
        pinned(cli, root, work / "trace" if args.trace else None)
        guarded(cli, work / "protected")
        for bad in ([], ["--call"], ["--step", "tick", "3"], ["--native"], ["--extend", "--extend"],
                    ["--require-cert", "x"], ["--require-cert", "x@unknown", root],
                    ["--require-cert", "x", root, "--require-cert", "y", root],
                    ["--locked"], ["--locked", root, "--locked", root], ["-o", "program"],
                    ["--call", "main", "--locked", root], ["--step", "1"],
                    ["--call", "add", "1", "2.0"], ["--call", "fn", *(["0"] * 65)]):
            command = [cli, "watch", "--project", root, *bad] if bad else [cli, "watch", root]
            proc = subprocess.run(command, env=OFFLINE, cwd=work, timeout=5, capture_output=True)
            assert proc.returncode == 2 and not proc.stdout, (bad, proc)
        assert not (work / "invoked").exists() and not (work / "program").exists()
    print("File and project watches passed differential updates, lock renewal, rollback and safe directory probes")


if __name__ == "__main__":
    main()
