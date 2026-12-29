"""Check stable slots, transactional publication and 1,000 edits against cold processes."""
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile

CC = Path(sys.argv[1] if len(sys.argv)>1 else "build/c100").resolve()
BASE = """module hot;
i32 tick(i32 x){return x+1;}
i32 answer(){return tick(41);}
i32 main(){return answer();}
"""


def declaration_ranges(src):
    # Exercise a reused suffix reached by a different syntactic path.
    body = "i32 main(){return 4;}"
    src.write_text("module hot; " + body)
    with subprocess.Popen([CC, "live", src], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as proc:
        def request(cmd):
            print(cmd, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        try:
            assert json.loads(proc.stdout.readline())["ok"]
            for rev in (1, 2):
                src.write_text("module hot;" + " " * (rev + 1) + body)
                reply = request(f"reload {rev}")
                assert reply["ok"] and reply["syntax_reused"] == 1, reply

            for prefix in ("pub ", "#pure ", "pub pub ", "i32 f(){return 0;",
                           "/* ", "i32 x(", "i32 x() { return +; } "):
                src.write_text("module hot; " + prefix + body)
                clean = subprocess.run([CC, "check", src, "--json"], timeout=5,
                                       capture_output=True)
                expected = json.loads(clean.stdout)
                reply = request("reload 3")
                assert not reply["ok"] and reply["revision"] == 3, reply
                assert reply["diagnostics"] == expected["diagnostics"], reply
                if prefix in ("pub ", "#pure "):
                    assert expected["ok"] and "incompatible" in reply["error"], reply
                else:
                    assert not expected["ok"], expected

            # Three module tokens plus 999,992 operators put the millionth
            # token at the opening brace. The diagnostic must select return.
            src.write_text("module hot;" + "+" * 999992 + " " + body)
            reply = request("reload 3")
            assert not reply["ok"] and reply["revision"] == 3, reply
            error, = reply["diagnostics"]
            assert error["code"] == "E0100" and error["message"] == "Token limit exceeded"
            assert src.read_text()[error["start"]:error["end"]] == "return", error
            assert request("call main")["value"] == 4
        finally:
            if proc.poll() is None:
                print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0


def block_edges(src):
    # Put the exact shared prefix and suffix on either side of the lexer
    # block size. Vary the edit length so reused traps need rebased spans.
    before = b"module hot; i32 pick(){return "
    after = (b";} i32 plus(i32 x){return x+1;} i32 fail(){return 6/0;}"
             b" i32 main(){return plus(pick());}")
    src.write_bytes(before + b"7" + after)
    with subprocess.Popen([CC, "live", src], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True) as proc:
        def request(line):
            print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        try:
            assert json.loads(proc.stdout.readline())["ok"]
            rev = 1
            for size in (255, 256, 257, 511, 512, 513):
                left, right = before.ljust(size), after.ljust(size)
                for value in (b"7", b"13", b"7"):
                    text = left + value + right
                    src.write_bytes(text)
                    reply = request(f"reload {rev}")
                    rev += 1
                    assert reply["ok"] and reply["revision"] == rev, reply
                    if value == b"13":
                        assert reply["syntax_reused"] == 3, reply
                    assert request("call main")["value"] == int(value)+1
                    trap = request("call fail")
                    start = text.index(b"6/0")
                    assert (trap["trap"], trap["start"], trap["end"]) == ("T0002", start, start+3)

                # Force a rejection in each of the source, lexer and checker.
                # Scratch reused after a rejection must act like fresh storage.
                for bad in (b"/*\x00*/7", b"/*\xc2*/7", b"/*\r*/7", b"/*", b"missing"):
                    src.write_bytes(left + bad + right)
                    fresh = subprocess.run([CC, "check", src, "--json"], capture_output=True, timeout=5)
                    reply = request(f"reload {rev}")
                    assert fresh.returncode == 1 and not reply["ok"] and reply["revision"] == rev
                    assert reply["diagnostics"] == json.loads(fresh.stdout)["diagnostics"]
                    assert request("call main")["value"] == 8
        finally:
            if proc.poll() is None:
                print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0


def locations(diagnostics):
    # The standalone live protocol gives byte ranges without prose.
    return [(d["code"], d["start"], d["end"]) for d in diagnostics]


def live_args(src, native, installed):
    backend = []
    if native:
        backend = ["--native"]
        if installed:
            from test_seed_native import tool_env
            tools = tool_env()
            backend.extend([tools["C100_LLC"], tools["C100_LD"]])
    return [installed or CC, "live", src, *backend]


def session(src, native, installed=None):
    src.write_text(BASE)
    with subprocess.Popen(live_args(src, native, installed),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        def request(line):
            print(line, file=proc.stdin, flush=True)
            response = proc.stdout.readline()
            assert response, line
            return json.loads(response)

        try:
            assert json.loads(proc.stdout.readline())["revision"] == 1
            handle = request("handle answer")["handle"]
            assert request("call " + handle)["value"] == 42
            assert request("step tick")["value"] == 1
            src.write_text(BASE.replace("+1", "+3"))
            assert request("reload 1")["reused"] == 2
            assert request("step tick")["value"] == 4
            assert request("call " + handle)["value"] == 44
            assert request("reload 1")["error"] == "stale revision"
            for edit in ("/*", "wrong", "+2147483648"):
                src.write_text(BASE.replace("+1", edit))
                assert not request("reload 2")["ok"]
                assert request("call " + handle)["value"] == 44
            src.write_text(BASE.replace("x+1", "x/0"))
            assert request("reload 2")["ok"]
            assert request("step tick")["trap"] == "T0002"
            src.write_text(BASE.replace("return x+1;", "while(true){}return x;"))
            assert request("reload 3")["ok"]
            assert request("step tick")["trap"] == "T0010"
            src.write_text(BASE)
            assert request("reload 4")["ok"]
            assert request("step tick")["value"] == 5
            if native:
                return
            rev = 5
            rng = random.Random(100)
            old = 42
            for i in range(1000):
                x = rng.randrange(1,170)
                candidate = BASE.replace("+1", f"+{x}")
                incompatible = False
                if i % 17 == 0:
                    candidate = "/*" + candidate
                elif i % 13 == 0:
                    candidate = candidate.replace("x+", "y+")
                elif i % 11 == 0:
                    candidate = candidate.replace("i32 x)", "i32 x,i32 y)")
                    candidate = candidate.replace("tick(41)", "tick(41, 0)")
                    incompatible = True
                elif i % 7 == 0:
                    candidate = "/* 🌊 */\n" + candidate
                elif i % 5 == 0:
                    candidate = candidate.replace("x+", "#error")
                src.write_text(candidate)
                clean = subprocess.run([CC, "check", src, "--json"],capture_output=True,timeout=5)
                expected = json.loads(clean.stdout)
                patch = request(f"reload {rev}")
                if installed:
                    checked = subprocess.run([installed, "check", src, "--json"],
                                             capture_output=True, timeout=10)
                    fresh = json.loads(checked.stdout)
                    assert checked.returncode == clean.returncode and not checked.stderr, (i, checked)
                    assert fresh["revision"] == expected["revision"] and fresh["ok"] == expected["ok"], (i, fresh, expected)
                    actual = locations(patch["diagnostics"])
                    assert actual == locations(fresh["diagnostics"]) == locations(expected["diagnostics"]), (
                        i, patch, fresh, expected)
                else:
                    assert patch["diagnostics"] == expected["diagnostics"], (i,patch,expected)
                assert patch["ok"] == (expected["ok"] and not incompatible), (i,patch,expected)
                if patch["ok"]:
                    rev += 1
                    cold = subprocess.run([CC,"run",src],capture_output=True,timeout=5)
                    assert not cold.stderr and cold.returncode == 41+x
                    if installed:
                        vm = subprocess.run([installed, "interpret", src], capture_output=True, timeout=10)
                        assert vm.returncode == 0 and not vm.stderr and vm.stdout == f"{cold.returncode}\n".encode(), (i, vm)
                    old = cold.returncode
                assert patch["revision"] == rev
                assert request("call " + handle)["value"] == old
        finally:
            if proc.poll() is None:
                print("quit",file=proc.stdin,flush=True)
            assert proc.wait(timeout=10)==0



# Host handles, actual C100 function results, concrete closure expressions
# and a function with a narrower inferred effect than its published bound.
CALLABLES = """module callbacks;
type Transform = fn(i32) -> i32;
i32 named(i32 v) { return v + 1; }
Transform factory(bool anon) {
    if (anon) { return fn(i32 v) -> i32 { return v + 2; }; }
    return named;
}
#noalloc i32 writer(mut i32* dest) { *dest = 1; return 1; }
i32 inferred(mut i32* pointer) { return 0; }
i32 total() {
    i32 k = 5;
    i32 j = 3;
    auto scale = fn[k,j](i32 n) -> i32 { return k * n + j; };
    return scale(4);
}
i32 arraySample() {
    i8[2] bytes = [1,2];
    auto first = fn[bytes]() -> i32 { return cast<i32>(bytes[0]); };
    return first();
}
i32 ambiguous(bool b) {
    if (b) { auto f = fn[b]() -> i32 { return 15; }; return f(); }
    auto f = fn[b]() -> i32 { return 16; };
    return f();
}
"""


def callable_session(src, native, installed=None):
    src.write_text(CALLABLES)
    args = live_args(src, native, installed)
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        def request(line):
            print(line, file=proc.stdin, flush=True)
            response = proc.stdout.readline()
            assert response, line
            return json.loads(response)

        try:
            initial = json.loads(proc.stdout.readline())
            assert initial["ok"], initial
            named = request("call factory false")["handle"]
            anon = request("call factory true")["handle"]
            assert named == request("handle named")["handle"]
            assert anon != named
            assert request(f"call {named} 1")["value"] == 2
            assert request(f"call {anon} 1")["value"] == 3
            assert request("call total")["value"] == 23

            # The declared #noalloc bound remains stable as the body narrows.
            updated = (CALLABLES.replace("v + 1", "v + 3").replace("v + 2", "v + 4")
                       .replace("*dest = 1; ", "").replace("n + j", "n - j"))
            src.write_text(updated)
            published = request("reload 1")
            assert published["ok"] and published["revision"] == 2, published

            def retained():
                assert request(f"call {named} 1")["value"] == 4
                assert request(f"call {anon} 1")["value"] == 5
                assert request("call total")["value"] == 17
                assert request("call arraySample")["value"] == 1
                assert request("call ambiguous true")["value"] == 15

            retained()
            for old, new in [
                ("[k,j]", "[j,k]"),                 # same-sized field permutation
                ("[k,j]", "[k,&j]"),                # mode change
                ("scale", "multiplier"),            # different expression identity
                ("i8[2]", "u8[2]"),                 # same size, different element type
                ("return 15;", "return 99;"),        # ambiguous sibling anchors
                ("pointer) { return 0;", "pointer) { *pointer = 1; return 0;"),
                ("#noalloc ", ""),                  # different published effect bound
                ("i32 writer", "u32 writer"),       # result signature
                ("mut i32* dest", "i32* dest"),     # parameter mode
                ("i32* dest) {", "i32* dest) #ensures(result > 0) {"),
            ]:
                src.write_text(updated.replace(old, new))
                rejected = request("reload 2")
                expected = "incompatible interface" if installed else "incompatible interface, restart required"
                assert rejected.get("error") == expected, (old, rejected)
                assert rejected["revision"] == 2 and not rejected["diagnostics"], rejected
                retained()
        finally:
            if proc.poll() is None:
                print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0


with tempfile.TemporaryDirectory() as tmp:
    if len(sys.argv) == 4 and sys.argv[2] == "--standalone":
        cli = Path(sys.argv[3]).resolve()
        for native in (False, True):
            callable_session(Path(tmp)/"values.c100", native, cli)
            session(Path(tmp)/"edit.c100", native, cli)
        print("Installed live passed 1,000 cold comparisons plus VM and native handle, closure, state and rollback tests")
    elif len(sys.argv) <= 2:
        declaration_ranges(Path(tmp)/"ranges.c100")
        block_edges(Path(tmp)/"edges.c100")
        for native in (False,True):
            callable_session(Path(tmp)/"values.c100", native)
            session(Path(tmp)/"edit.c100",native)
        print("1,000 clean comparisons plus interpreter/native handle, closure, state and rollback tests passed")
    else:
        sys.exit("usage: test_live.py [ZERO [--standalone CLI]]")
