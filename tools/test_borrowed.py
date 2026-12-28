"""Borrowed callback ABI, forwarding, effects and loan lifetime tests."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()

APPLY = """module test;
type Op = fn_ref(i32) -> i32;
i32 apply(Op f, i32 n) { return f(n); }
"""
FORWARD = """module callbacks;
type Op = fn_ref(i32) -> i32 #noalloc;
#noalloc i32 apply(Op f, i32 n) { return f(n); }
#noalloc i32 twice(fn_ref(i32) -> i32 #noalloc f, i32 n) {
    return apply(f, apply(f, n));
}
#noalloc i32 inc(i32 x) { return x + 1; }
#noalloc i32 main() {
    i32 factor = 2;
    auto scale = fn[factor](i32 x) -> i32 { return x * factor; };
    i32 bias = 1;
    u8 offset = 2;
    auto add = fn[&bias, offset](i32 x) -> i32 {
        return x + bias + cast<i32>(offset);
    };
    #check(twice(borrow_fn(scale), 10) == 40);
    #check(twice(borrow_fn(add), 36) == 42);
    bias = 4;
    auto plain = inc;
    return twice(borrow_fn(plain), 40);
}
"""
CONTEXTUAL = """module ordinary;
i32 fn_ref(i32 n) { return n + 1; }
i32 borrow_fn(i32 n) { return fn_ref(n); }
i32 main() { return borrow_fn(41); }
"""
CONTRACT = """module guarded;
type Op = fn_ref(i32 x) -> i32 #requires(x > 0);
i32 apply(Op f, i32 n) { return f(n); }
i32 pos(i32 x) #requires(x > 0) {return x;}
i32 main() { auto f=pos; return apply(borrow_fn(f),42); }
"""
LOAN = "i32 k=1; auto f=fn[&k](i32 n)->i32 {return k+n;}; "


def body(text, declarations=""):
    return APPLY + declarations + "i32 main(){" + text + "}"


BAD = [
    ("E0400", body("return apply(borrow_fn(fn(i32 v)->i32{return v;}),1);")),
    ("E0400", body("return apply(borrow_fn(named),1);", "i32 named(i32 n){return n;}")),
    ("E0400", body("i32 x=0; return apply(borrow_fn(x),1);")),
    ("E0400", body("auto f=fn(bool x)->i32{return 0;}; return apply(borrow_fn(f),1);")),
    ("E0400", body("auto f=fn(i32 x)->bool{return true;}; return apply(borrow_fn(f),1);")),
    ("E0400", body("auto f=fn(i32 x)->i32{return 1;}; return apply(f,1);")),
    ("E0400", body("auto f=pos; return apply(borrow_fn(f),0);",
                   "i32 pos(i32 x) #requires(x>0) {return x;}")),
    ("E0500", body("return 0;", "Op escape(Op f){return f;}")),
    ("E0500", body("return 0;", "struct Saved { Op callback; };")),
    ("E0500", body("return 0;", "i32 store(Op f){ auto copy=f; return copy(0); }")),
    ("E0500", body("auto f=fn(i32 n)->i32{return n;}; auto g=borrow_fn(f); return g(0);")),
    ("E0500", body("return 0;", "i32 capture(Op f){auto g=fn[f]()->i32{return f(1);};return g();}")),
    ("E0500", body(LOAN + "k=5; return apply(borrow_fn(f),1);")),
    ("E0500", body(LOAN + "return conflict(borrow_fn(f), &mut k);",
                   "i32 conflict(Op g, mut i32* p){*p=2;return g(1);}")),
    ("E0600", FORWARD.replace(
        "return x * factor;", "free(alloc(x)); return x * factor;")),
]


def run(*cmd, status=0, trap=None):
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if proc.returncode != status:
        raise AssertionError((cmd, proc.returncode, proc.stdout, proc.stderr))
    if trap and trap not in proc.stderr:
        raise AssertionError((cmd, proc.stderr))
    return proc.stdout


def execute(src, out, trap=None):
    run(CC, "check", src)
    status = 101 if trap else 42
    run(CC, "run", src, status=status, trap=trap)
    ir = run(CC, "ir", src)
    assert not any(row.split()[1] == "alloc" for row in ir.splitlines() if row.strip())
    # Native execution of the unoptimized path must also avoid allocation.
    assert "call i64 @rt_alloc" not in run(CC, "llvm", src)
    for opt in ("0", "2"):
        run(CC, "build", src, "--opt", opt, "-o", out)
        run(out, status=status, trap=trap)
    return ir


def live(src, native):
    src.write_text(FORWARD)
    with subprocess.Popen([CC, "live", src] + (["--native"] if native else []),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        def request(command):
            print(command, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        try:
            assert json.loads(proc.stdout.readline())["ok"]
            assert request("call main")["value"] == 42
            changed = FORWARD.replace("return x + 1;", "return x + 2;")
            src.write_text(changed)
            edited = request("reload 1")
            assert edited["ok"] and edited["syntax_reused"] == 4, edited
            assert request("call main")["value"] == 44
            # Cached syntax must re-resolve borrow_fn as an ordinary call.
            src.write_text(changed + "i32 borrow_fn(i32 n) { return n; }\n")
            clean = json.loads(run(CC, "check", src, "--json", status=1))
            rejected = request("reload 2")
            assert not rejected["ok"] and rejected["revision"] == 2
            assert rejected["diagnostics"] == clean["diagnostics"]
            assert request("call main")["value"] == 44
        finally:
            if proc.poll() is None:
                print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0


def main():
    with tempfile.TemporaryDirectory() as folder:
        src, exe = Path(folder) / "callback.c100", Path(folder) / "callback"
        ir = execute(ROOT / "examples/borrowed.c100", exe)
        # Environment input, two-word callback, integer argument.
        assert any(" apply " in row and "input=4 " in row for row in ir.splitlines()), ir
        for text in (FORWARD, CONTEXTUAL, CONTRACT):
            src.write_text(text)
            execute(src, exe)
        src.write_text(CONTRACT.replace("borrow_fn(f),42", "borrow_fn(f),0"))
        execute(src, exe, trap="T0004")
        for native in (False, True):
            live(src, native)
        for expected, text in BAD:
            src.write_text(text)
            reply = json.loads(run(CC, "check", src, "--json", status=1))
            errors = [item["code"] for item in reply["diagnostics"]]
            if expected not in errors:
                raise AssertionError((expected, reply, text))
    print(f"Borrowed callbacks passed interpreter, -O0, -O2, live and {len(BAD)} rejection cases")


if __name__ == "__main__":
    main()
