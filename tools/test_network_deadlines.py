"""Exercise explicit timed cancellation in C100 and the Linux provider."""
import argparse
import os
from pathlib import Path
import tempfile

from test_network_programs import (CC, DEMO, NO_TOOLS, ROOT, RUNTIME, WARNINGS,
                                   build, run, tls_files)

PROGRAM = DEMO / "deadlines.c100"
HOST = DEMO / "deadline_host.c"
SCRIPT = DEMO / "deadline_script.c"


def harness(tmp, opt, tls):
    exe = tmp / "native"
    flags = ["-std=c99", *WARNINGS, "-O" + opt,
             "-Wl,--wrap=timerfd_create,--wrap=timerfd_settime,--wrap=poll,--wrap=__poll_chk"]
    if opt == "2":
        flags += ["-U_FORTIFY_SOURCE", "-D_FORTIFY_SOURCE=3"]
    if os.environ.get("C100_NETWORK_SANITIZE") == "1":
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                  "-fno-omit-frame-pointer", "-g", "-no-pie"]
    libraries, arguments = [], []
    if tls:
        flags += ["-DC100_NET_OPENSSL"]
        libraries = ["-lssl", "-lcrypto"]
        arguments = [tmp / "host.pem", tmp / "host.key"]
    run(CC, *flags, RUNTIME / "network.c", ROOT / "tools/test_network_deadlines.c",
        *libraries, "-o", exe)
    run(exe, *arguments, env=dict(NO_TOOLS, ASAN_OPTIONS="detect_leaks=1:halt_on_error=1"))


def exercise(tmp, drivers, tls):
    if tls:
        tls_files(tmp)
    header = tmp / "declarations.h"
    source = run(drivers[0], "c-header", PROGRAM, env=NO_TOOLS).stdout
    header.write_text(source)
    for host in (HOST, SCRIPT):
        run(CC, "-std=c11", *WARNINGS, "-include", header, "-fsyntax-only", host)
    for cc in drivers:
        run(cc, "check", PROGRAM, env=NO_TOOLS)
        assert run(cc, "c-header", PROGRAM, env=NO_TOOLS).stdout == source
        run(cc, "build", PROGRAM, "-o", tmp / "denied", env=NO_TOOLS, status=1)
        assert not (tmp / "denied").exists()
    # The generated layout can be internally consistent yet incompatible
    # with a provider's 64-bit generation key. Refuse narrow handles.
    wrong = tmp / "wrong.c100"
    wrong.write_text(PROGRAM.read_text().replace(
        "struct NetDeadline { u64 owner; u64 key;", "struct NetDeadline { u64 owner; u32 key;"))
    for cc in drivers:
        result = run(cc, "build", wrong, "-o", tmp / "bad", "--c-imports", SCRIPT, status=2)
        assert "network adapter field NetDeadline.key" in result.stderr, result.stderr
        assert not (tmp / "bad").exists()
    # A C100 trap can end the process before an explicit clear or destroy.
    trap = tmp / "aborted.c100"
    trap.write_text(PROGRAM.read_text().replace(
        "#check(old.error == 0 && net_destroy(first) == 0);", "#check(old.error != 0);"))
    obj, exe = tmp / "network.o", tmp / "program"
    for opt in ("0", "2"):
        harness(tmp, opt, tls)
        run(CC, "-std=c99", *WARNINGS, "-O" + opt, "-c", RUNTIME / "network.c", "-o", obj)
        for cc in drivers:
            build(cc, PROGRAM, exe, opt, SCRIPT)
            symbols = run("nm", "-u", exe).stdout
            assert all(name not in symbols for name in ("socket", "timerfd", "nanosleep", "poll"))
            for _ in range(3):
                run(exe, env=NO_TOOLS)
            build(cc, PROGRAM, exe, opt, HOST, obj)
            run(exe, env=NO_TOOLS)
            build(cc, PROGRAM, exe, opt, DEMO / "loopback.c", obj)
            run(exe, env=NO_TOOLS, status=13)
            build(cc, trap, exe, opt, HOST, obj)
            assert "T0003" in run(exe, status=101, env=NO_TOOLS).stderr


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--tls", action="store_true", help="include offline OpenSSL 3 tests")
    parser.add_argument("drivers", nargs="*", type=Path, default=[ROOT / "build/c100"])
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="network deadlines $ ", dir=ROOT / "build") as folder:
        exercise(Path(folder), [p.resolve() for p in args.drivers], args.tls)
    print(f"Network deadlines passed on {len(args.drivers)} compiler(s) at -O0/-O2"
          + (" including TLS" if args.tls else ""))
