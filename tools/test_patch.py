"""Observe live LLVM slot selection, rollback and retirement of native images."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
SOURCE = """module sample;
type Thin=fn(i32)->i32;
i32 leaf(i32 n){return n+1;}
i32 linked(i32 n){return leaf(n);}
i32 outer(i32 n){return linked(n);}
Thin saved(){return leaf;}
i32 indirect(Thin cb,i32 x){return cb(x);}
i32 invoke(){return indirect(saved(),41);}
i32 capture(i32 n){
    i32 k=3;
    auto f=fn[k](i32 x)->i32{return leaf(x)+k;};
    return f(n);
}
i32 zero(i32 n){return 84 / n;}
i32 divide(i32 n){return zero(n);}
"""

# Inspect the actual program definitions passed to Clang independently of
# the counters returned by live. Failure injection takes place after checking.
WRAPPER = r"""#!/usr/bin/env python3
import json
import os
from pathlib import Path
import re
import sys

here = Path(__file__).parent
ll = next(Path(a) for a in sys.argv if a.endswith(".ll"))
text = ll.read_text()
ids = [int(i) for i in re.findall(r"^define void @f(\d+)\(", text, re.M)]
# Each emitted constructor's private poll definition stays in the
# same image, and unselected poll bodies must not leak into a patch.
polls = re.findall(r"^define internal void @poll(\d+)\(", text, re.M)
used = re.findall(r"call i64 @rt_create\(ptr %m, ptr @poll(\d+),", text)
assert polls == used and all(int(slot) in ids for slot in polls)
with (here / "calls").open("a") as log:
    print(json.dumps(ids), file=log)
failure = (here / "failure").read_text()
if failure == "clang":
    sys.exit(1)
if failure == "load":
    out = Path(sys.argv[sys.argv.index("-o") + 1])
    out.write_bytes(b"invalid shared object")
    out.chmod(0o700)
    sys.exit(0)
if failure == "slot":
    ll.write_text(text.replace("@f1(", "@missing("))
if failure == "binding":
    ll.write_text(text.replace("@c100_live_slots", "@missing"))
cc = os.environ["REAL_CLANG"]
os.execvp(cc, [cc, *sys.argv[1:]])
"""


@contextmanager
def session(src, env=None, library=None):
    args = [CC, "live", src, "--native"]
    if library:
        args += ["--llvm-lib", library]
    with subprocess.Popen(args, text=True, env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as proc:
        def request(cmd=None):
            if cmd:
                print(cmd, file=proc.stdin, flush=True)
            line = proc.stdout.readline()
            assert line, (cmd, proc.stderr.read())
            return json.loads(line)

        try:
            yield proc, request
        finally:
            if proc.poll() is None:
                print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0, proc.stderr.read()


def replacements(src):
    directory = src.parent
    wrapper = directory / "clang probe"
    wrapper.write_text(WRAPPER)
    wrapper.chmod(0o700)
    log, failure = directory / "calls", directory / "failure"
    env = dict(os.environ, REAL_CLANG=os.environ.get("C100_CLANG", "clang"), C100_CLANG=str(wrapper))
    failure.write_text("")
    src.write_text(SOURCE)
    with session(src, env) as (_, request):
        ready = request()
        assert ready["native_full"] and ready["native_compacted"] == 0
        assert ready["native_emitted"] == 10 and ready["native_images"] == 1, ready
        assert json.loads(log.read_text()) == list(range(1, 11))
        handle = request("call saved")["handle"]
        assert request("call " + handle + " 41")["value"] == 42
        rev = 1

        def reload(text, ids, error=None):
            nonlocal rev
            src.write_text(text)
            log.write_text("")
            result = request(f"reload {rev}")
            if error:
                assert not result["ok"] and error in result["error"], result
            else:
                assert not result["native_full"] and not result["native_compacted"], result
                rev += 1
                assert result["ok"] and result["native_emitted"] == len(ids), result
            assert result["revision"] == rev, result
            assert [json.loads(row) for row in log.read_text().splitlines()] == ([ids] if ids else [])
            return result

        changed = SOURCE.replace("n+1", "n+20")
        for mode in ("clang", "load", "slot", "binding"):
            failure.write_text(mode)
            reload(changed, [1], "native build failed")
            assert request("call outer 41")["value"] == 42
            assert request("call " + handle + " 41")["value"] == 42
        failure.write_text("")
        reload(changed.replace("n+20", "unknown"), [], "rejected")
        reload(changed.replace("outer(i32 n)", "outer(i32 n) #requires(n>0)"), [], "restart")
        assert request("call invoke")["value"] == 42
        assert reload(changed, [1])["native_images"] == 2
        for cmd in ("call outer 41", "call " + handle + " 41", "call invoke", "call capture 38"):
            assert request(cmd)["value"] == 61, cmd

        # No new code is needed for a location-only edit. The trap in the
        # original image must use this generation's exact byte positions.
        shifted = "// shift 🌙\n" + changed.replace("84 / n", "84  /  n")
        assert reload(shifted, [])["native_images"] == 2
        trap = request("call divide 0")
        start = shifted.encode().index(b"84  /  n")
        assert trap["trap"] == "T0002" and (trap["start"], trap["end"]) == (start, start + 8), trap

        patched = shifted.replace("leaf(x)+k", "leaf(x)+k+1")
        assert reload(patched, [10])["native_images"] == 3
        assert request("call capture 38")["value"] == 62
        patched = patched.replace("k=3", "k=5").replace("n+20", "n+30")
        assert reload(patched, [1, 7])["native_images"] == 3
        assert request("call capture 38")["value"] == 74
        assert request("call invoke")["value"] == 71
        # Reject a late failure without disturbing any already retained slot.
        failure.write_text("slot")
        reload(patched.replace("n+30", "n+1"), [1], "native build failed")
        assert request("call capture 38")["value"] == 74


def retirement(src, library=None, tasks=False):
    count = 40

    def source(n):
        if tasks:
            funcs = [f"async i32 f{i}(){{await yield_now();return {int(i < n)};}}" for i in range(count)]
            total = " + ".join(f"(await f{i}())" for i in range(count))
            return "module many;\n" + "\n".join(funcs) + f"\nasync i32 sum(){{return {total};}}\n"
        funcs = [f"i32 f{i}(){{return {int(i < n)};}}" for i in range(count)]
        total = " + ".join(f"f{i}()" for i in range(count))
        return "module many;\n" + "\n".join(funcs) + f"\ni32 sum(){{return {total};}}\n"

    src.write_text(source(0))
    # At capacity a failed consolidation must leave every old image usable.
    env = None
    if not library:
        wrapper = src.parent / "retirement probe"
        wrapper.write_text(WRAPPER)
        wrapper.chmod(0o700)
        failure = src.parent / "failure"
        failure.write_text("")
        env = dict(os.environ, REAL_CLANG=os.environ.get("C100_CLANG", "clang"), C100_CLANG=str(wrapper))
    with session(src, env, library) as (proc, request):
        assert request()["native_emitted"] == count + 1
        handle = request("handle sum")["handle"]
        def total():
            if not tasks:
                return request("call " + handle)["value"]
            assert request("start " + handle)["pending"]
            return request("drain")["value"]

        for n in range(1, count + 1):
            src.write_text(source(n))
            compact = n >= 32 and n % 2 == 0
            if not library and n == 32:
                failure.write_text("binding")
                rejected = request(f"reload {n}")
                assert not rejected["ok"] and rejected["revision"] == n, rejected
                assert total() == n - 1
                failure.write_text("")
            reply = request(f"reload {n}")
            images = 1+n if n<32 else 31+n%2
            assert reply["ok"] and reply["native_images"] == images, reply
            assert reply["native_emitted"] == (3 if compact else 1), reply
            assert not reply["native_full"] and reply["native_compacted"] == (2 if compact else 0), reply
            if not library:
                ids = json.loads((src.parent/"calls").read_text().splitlines()[-1])
                assert n in ids and len(ids) == reply["native_emitted"], ids
                assert count + 1 not in ids, ids  # original sum need not be recompiled
            assert total() == n
            # Count mappings by deleted image path to catch a missed dlclose.
            mappings = Path(f"/proc/{proc.pid}/maps").read_text().splitlines()
            paths = {line.split()[-2] for line in mappings if "/c100-live-" in line}
            assert len(paths) == reply["native_images"], (paths, reply)


def async_patches(src, library=None):
    program = """module tasks;
i32 scale(i32 n){return 84 / n;}
async i32 child(i32 n) #requires(n >= 0) {
    await yield_now();
    return scale(n) + 1;
}
async i32 answer(){
    auto chosen = child;
    scope {
        auto pending = spawn chosen(2);
        return await pending;
    }
}
"""
    src.write_text(program)
    env = None
    if not library:
        wrapper = src.parent / "task probe"
        wrapper.write_text(WRAPPER)
        wrapper.chmod(0o700)
        failure = src.parent / "failure"
        failure.write_text("")
        env = dict(os.environ, REAL_CLANG=os.environ.get("C100_CLANG", "clang"), C100_CLANG=str(wrapper))
    with session(src, env, library) as (_, request):
        ready = request()
        assert ready["native_full"] and ready["native_emitted"] == 3, ready
        handle = request("handle answer")["handle"]
        rev = 1

        def publish(text, ids):
            nonlocal rev
            src.write_text(text)
            log = src.parent / "calls"
            if not library:
                log.write_text("")
            reply = request(f"reload {rev}")
            rev += 1
            assert reply["ok"] and reply["revision"] == rev, reply
            assert not reply["native_full"] and not reply["native_compacted"], reply
            assert reply["native_emitted"] == len(ids), reply
            if not library:
                assert [json.loads(row) for row in log.read_text().splitlines()] == ([ids] if ids else [])
            return reply

        def answer():
            assert request("start " + handle)["pending"]
            return request("drain")

        # A live poll frame must keep both its own image and all callees.
        assert request("start " + handle)["pending"]
        for _ in range(2):
            assert request("poll")["pending"]
        changed = program.replace(" + 1", " + 2")
        src.write_text(changed)
        assert request("reload 1")["error"] == "busy"
        assert request("drain")["value"] == 43
        assert publish(changed, [2])["native_images"] == 2
        assert answer()["value"] == 44
        sync = changed.replace("84 / n", "80 / n")
        if not library:
            # A failed lookup in the third image must not rebind the first two.
            src.write_text(sync)
            failure.write_text("slot")
            assert request("reload 2")["error"] == "native build failed"
            failure.write_text("")
            assert answer()["value"] == 44
        assert publish(sync, [1])["native_images"] == 3
        assert answer()["value"] == 42

        # Trap in the patched synchronous callee, both directly and via
        # an unchanged child. Location-only edits never invoke the backend.
        zero = sync.replace("chosen(2)", "chosen(0)")
        publish(zero, [3])
        shifted = "// 🕰\n" + zero.replace("80 / n", "80  /  n")
        publish(shifted, [])
        for trap in [answer(), request("call scale 0")]:
            offset = shifted.encode().index(b"80  /  n")
            assert trap["trap"] == "T0002" and (trap["start"], trap["end"]) == (offset, offset+8), trap

        # Resume a changed poll body and then move its failed operation.
        bad = shifted.replace("scale(n) + 2", "scale(2) + 1 / n")
        publish(bad, [2])
        moved = "// again\n" + bad
        publish(moved, [])
        trap = answer()
        offset = moved.encode().index(b"1 / n")
        assert trap["trap"] == "T0002" and (trap["start"], trap["end"]) == (offset, offset+5), trap

        # The cold task checks requires before the first suspension.
        pre = moved.replace("chosen(0)", "chosen(-1)")
        publish(pre, [3])
        trap = answer()
        assert trap["trap"] == "T0004" and not trap["pending"], trap
        relocated = "// moved\n" + pre
        publish(relocated, [])
        again = answer()
        assert again["trap"] == "T0004" and not again["pending"], again
        for field in ("start", "end"):
            assert again[field] == trap[field] + len("// moved\n"), (trap, again)
        publish(sync, [2,3])
        assert answer()["value"] == 42


def main():
    with tempfile.TemporaryDirectory() as path:
        src = Path(path) / "program.c100"
        replacements(src)
        retirement(src)
        async_patches(src)
        retirement(src, tasks=True)
    print("Native LLVM slot selection, rollback, trap spans, image retirement and async patching passed")


if __name__ == "__main__":
    main()
