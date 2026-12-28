"""Native publication and rollback in the standalone compiler."""
from contextlib import contextmanager
import json
from pathlib import Path
import resource
import shutil
import subprocess
import tempfile

from test_seed_native import BUILD, ROOT, SEEDS, oracle, scalar_fixtures, tool_env
from test_seed_stream import command, compile_module


ENV = {"PATH": "", "C100_LLC": "/missing", "C100_LD": "/missing",
       "C100_CLANG": "/missing", "LD_PRELOAD": ""}


def native(exe, source, tools):
    return [exe, "--live-native", source, tools["C100_LLC"], tools["C100_LD"]]


def batch(args, lines, status=0):
    proc = subprocess.run(args, input=lines, capture_output=True, timeout=30,
                          env=ENV, text=True)
    assert proc.returncode == status, (args, proc.returncode, proc.stdout, proc.stderr)
    return [json.loads(line) for line in proc.stdout.splitlines()]


def differential(exe, source, tools):
    count = 0
    for name, text, expected in scalar_fixtures():
        source.write_text(text)
        oracle(source, text, expected)
        args = native(exe, source, tools)
        first, actual = batch(args, "call main\nquit\n")
        assert first["native"] and first["revision"] == 1, (name, first)
        if isinstance(expected, int):
            assert actual["value"] == expected, (name, actual)
        else:
            code, span = expected
            start = text.encode().index(span.encode())
            assert (actual["trap"], actual["start"], actual["end"]) == (
                code, start, start+len(span.encode())), (name, actual)
        count += 1

    # A live command can also select a non-main function. Compare VM-specific
    # fuel sites, the signed limits of the packet format and void results.
    source.write_text("""module select;
i32 busy(){while(true){}return 42;}
void noop(){}
i64 low(i64 x){return x;}
u64 high(u64 x){return x;}
bool invert(bool x){return !x;}
i8 tiny(i32 x){return cast<i8>(x);}
i32 pre(i32 x) #requires(x>=0){return x;}
""")
    calls = """call noop
call low -9223372036854775808
call high 18446744073709551615
call invert true
call tiny 128
call pre -1
call busy
quit
"""
    result = batch(native(exe, source, tools), calls)
    assert result[1:] == batch([exe, "--live", source], calls)[1:], result
    assert result[-1]["trap"] == "T0010"
    # Exhaust the guest cell limit before the recursion limit. The caller
    # site must match the standalone VM, including the final parenthesis.
    slots = "".join(f"i32 a{i}=n;" for i in range(514))
    source.write_text("module p;i32 foo(i32 n){" + slots +
                      "if(n==0){return 0;}return foo(n-1);}")
    calls = "call foo 511\nquit\n"
    result = batch(native(exe, source, tools), calls)
    assert result[1:] == batch([exe, "--live", source], calls)[1:], result
    assert result[-1]["trap"] == "T0010"

    params = ",".join(f"i32 x{i}" for i in range(64))
    source.write_text("module many;i32 test("+params+"){return x63;}")
    calls = "call test "+" ".join(map(str, range(64)))+"\nquit\n"
    assert batch(native(exe, source, tools), calls)[1]["value"] == 63
    source.write_text("module many;i32 test("+params+",i32 x64){return x64;}")
    failed, = batch(native(exe, source, tools), "", 1)
    assert failed["diagnostics"][0]["code"] == "E0200"
    return count


@contextmanager
def limit_fds(pid, limit):
    previous = resource.prlimit(pid, resource.RLIMIT_NOFILE)
    resource.prlimit(pid, resource.RLIMIT_NOFILE, (limit, previous[1]))
    try:
        yield
    finally:
        resource.prlimit(pid, resource.RLIMIT_NOFILE, previous)


def replace(exe, source, tools):
    base = """module edits;
i32 tick(i32 n){return n+1;}
i32 loop(i32 n){
    i32 total=0;
    while(n>0){n=n-1;if(n==2){continue;}total=total+tick(n);}
    return total;
}
i32 guard(i32 x){#check(x==0 || 10/x>0);return cast<i32>(cast<i8>(x));}
i32 main(){return tick(41);}
"""
    source.write_text(base)
    grants = {}
    for key in ("C100_LLC", "C100_LD"):
        path = source.parent / (exe.name + key + " $ tool")
        path.symlink_to(tools[key])
        grants[key] = path
    with subprocess.Popen(native(exe, source, grants), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, env=ENV) as proc:
        def query(line=None):
            if line:
                print(line, file=proc.stdin, flush=True)
            row = proc.stdout.readline()
            assert row, (line, proc.poll())
            return json.loads(row)

        def reject(text, rev=1):
            source.write_text(text)
            result = query(f"reload {rev}")
            assert not result["ok"] and result["revision"] == rev, result
            assert query("call main")["value"] == 42

        try:
            opened = query()
            assert opened["native"] and opened["semantic_checked"] == 4
            # The open files remain pinned even after replacement. No user
            # source or argument should be passed via a shell or tool argv.
            for path in grants.values():
                path.unlink()
                path.symlink_to("/bin/false")
            handle = query("handle tick")["handle"]
            assert query("step "+handle)["value"] == 1
            assert query("call loop 4")["value"] == 7
            assert query("call guard 0")["value"] == 0
            for bad in ("call missing", "call tick 2147483648", "step tick 1",
                        "step main", "reload 0", "call tick 1;exit"):
                assert not query(bad)["ok"], bad
            for change in ("return true;", "return unknown;", "return 2147483648;",
                           "#prove(false);return 1;", "auto a=[1,2];return a[1];",
                           "auto p=alloc(n);i32 x=*p;free(p);return x;"):
                reject(base.replace("return n+1;", change))
            reject(base.replace("tick(i32 n)", "tick(i32 n) #requires(n>0)"))
            source.unlink()
            source.symlink_to(exe)
            assert query("reload 1")["error"] == "source unavailable"
            source.unlink()
            # 3 standard descriptors, two pinned tools and one sealed image.
            descriptors = Path(f"/proc/{proc.pid}/fd")
            assert len(list(descriptors.iterdir())) == 6
            with limit_fds(proc.pid, 7):
                assert query("step tick")["error"] == "worker failed"
            source.write_text(base.replace("n+1", "n+2"))
            with limit_fds(proc.pid, 9):
                assert query("reload 1")["error"] == "worker failed"
            assert query("call main")["value"] == 42
            source.write_text(base.replace("n+1", "9/(n-1)"))
            edit = query("reload 1")
            assert edit["semantic_reused"] == 3 and edit["semantic_checked"] == 1, edit
            assert query("step "+handle)["trap"] == "T0002"
            assert query("reload 2")["semantic_reused"] == 4
            for i in range(1, 13):
                changed = base.replace("n+1", f"n+{i}*2")
                source.write_text(changed)
                info = query(f"reload {i+2}")
                assert info["revision"] == i+3 and info["semantic_reused"] == 3, info
                assert query("call "+handle+" 1")["value"] == 1+i*2
                assert query("call loop 4")["value"] == 4+i*6
                trap = query("call guard -1")
                assert trap["trap"] == "T0003" and trap["start"] == changed.index("#check")
                assert len(list(descriptors.iterdir())) == 6
            assert query("step tick")["value"] == 25
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stdout.read()
            assert not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()


def failures(exe, source, tools):
    source.write_text("module m; i32 x(i32 n){return n;}")
    args = native(exe, source, tools)
    for invalid in (args[:3], args+["extra"], args[:3]+["llc", args[-1]],
                    args[:-1]+["/missing"], args[:-1]+["/"]):
        assert batch(invalid, "", 2) == []
    for index in (3, 4):
        failed = args.copy()
        failed[index] = "/bin/false"
        result, = batch(failed, "", 1)
        assert result["revision"] == 0 and result["error"] == "worker failed", result
    # A zero linker status alone cannot publish a broken executable.
    result, = batch(args[:-1]+["/bin/true"], "", 1)
    assert result["error"] == "worker failed", result
    source.write_text("module m;i32 x(i32 n){return false;}")
    result, = batch(args, "", 1)
    assert not result["ok"] and result["diagnostics"][0]["code"] == "E0400"


def trace(exe, source, tools):
    # Observe the native path independently of the response metadata.
    log = source.with_suffix(".trace")
    source.write_text("module m;i32 step(i32 n){return n+1;}")
    run = [shutil.which("strace"), "-f", "-qq", "-e", "trace=execveat,fcntl",
           "-o", log, *native(exe, source, tools)]
    replies = batch(run, "step step\nreload 1\ncall step 2147483647\nquit\n")
    assert replies[1]["value"] == 1 and replies[3]["trap"] == "T0001"
    record = log.read_text()
    assert record.count("F_ADD_SEALS") == 1
    assert record.count("-filetype=obj") == record.count("--fatal-warnings") == 1
    # One probe and two native calls. No rebuild on identical reload.
    assert record.count('["live"], NULL, AT_EMPTY_PATH') == 3, record


def exercise(exe, folder, tools):
    source = folder / "hot $ file.c100"
    count = differential(exe, source, tools)
    replace(exe, source, tools)
    failures(exe, source, tools)
    trace(exe, source, tools)
    print(f"{exe.name} passed {count} native live fixtures, fuel, rollback and pinned tools")


def main():
    tools = tool_env()
    module = command([SEEDS[-1], "emit-llvm", ROOT / "compiler/seed.c100", "--compiler"])
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="native live ") as tmp:
        folder = Path(tmp)
        for level in (0, 2):
            _, exe = compile_module(folder, f"live-O{level}", module, level, tools)
            exercise(exe, folder, tools)


if __name__ == "__main__":
    main()
