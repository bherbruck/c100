"""Borrowed callback ABI, forwarding, effects and loan lifetime tests."""
import argparse
import json
import os
import shutil
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = ROOT / "build/c100"
STANDALONE = False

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
HIGHER = """module nested;
type Chain=fn_ref(Action, Action, i32)->i32;
type Factory=fn_ref(Unary)->Unary;
type Action=fn_ref(i32)->i32;
type Unary=fn(i32)->i32;
type Other=fn_ref(i32 x)->i32;
type Relay=fn_ref(Chain,Other,Other,i32)->i32;
i32 addOne(i32 n){return n+1;}
Unary keep(Unary f){return f;}
i32 compose(Other a,Action b,i32 x){return b(a(x));}
i32 outer(Chain op,Action a,Action b,i32 x){return op(a,b,x);}
i32 dispatch(Relay use,Chain f,Action a,Other b,i32 x){return use(f,a,b,x);}
Unary wrap(Factory f,Unary a){return f(a);}
i32 main(){
    auto factory=keep;
    auto inc=wrap(borrow_fn(factory),addOne);
    auto pair=compose;
    auto run=outer;
    i32 k=2;
    auto twice=fn[&k](i32 n)->i32{return n*k;};
    #check(dispatch(borrow_fn(run),borrow_fn(pair),borrow_fn(inc),borrow_fn(twice),20)==42);
    auto adjusted=fn[k](Action a,Other b,i32 n)->i32{return a(b(n))+k;};
    return dispatch(borrow_fn(run),borrow_fn(adjusted),borrow_fn(twice),borrow_fn(inc),19);
}
"""
HIGHER_GUARD = """module guarded;
type Guard=fn_ref(i32 x)->i32 #requires(x>0);
type Handler=fn_ref(Guard,i32)->i32;
i32 checkIt(i32 v)#requires(v>0){return v;}
i32 perform(Guard g,i32 n){return g(n);}
i32 use(Handler op,Guard g,i32 n){return op(g,n);}
i32 main(){
    auto target=checkIt;
    auto callback=perform;
    return use(borrow_fn(callback),borrow_fn(target),0);
}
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


def nested(text, declarations=""):
    return HIGHER.split("i32 main()")[0] + declarations + "i32 main(){" + text + "}"


BAD += [
    ("E0500", nested("return 0;", "type Escape=fn_ref(Action)->Action;")),
    ("E0500", nested("return 0;", "void capture(Chain c,Action a){"
                     "auto f=fn[c,a]()->i32{return c(a,a,1);};}")),
    ("E0500", nested("i32 n=1;auto f=fn[&n](i32 x)->i32{return x+n;};auto c=compose;"
                     "return clash(borrow_fn(c),borrow_fn(f),&mut n);",
                     "i32 clash(Chain c,Action f,mut i32* p){*p=1;return c(f,f,1);}")),
    ("E0400", nested("return 0;", "type Cycle=fn_ref(Cycle)->i32;")),
    ("E0400", nested("return 0;", "i32 bad(Chain c,Action a){return c(a,borrow_fn(a),1);}")),
    ("E0400", nested("auto f=compose;auto a=addOne;return f(borrow_fn(a),a,1);")),
    ("E0400", nested("auto f=compose;accept(borrow_fn(f));return 0;",
                     "type Safe=fn_ref(Action,Action,i32)->i32 #pure;void accept(Safe f){}")),
    ("E0400", nested("i32 n=0;auto c=fn[n](i32 x)->i32{return x+n;};"
                     "auto f=keep;return wrap(borrow_fn(f),c)(41);")),
]
for signature in ("Unary", "fn_ref(i32 x)->i32 #requires(x>0)", "fn_ref(i32)->i32 #pure"):
    BAD.append(("E0400", nested("auto f=wrong;accept(borrow_fn(f));return 0;",
        "type OtherInput=" + signature + ";i32 wrong(OtherInput x,Other y,i32 n){return y(x(n));}"
        "void accept(Chain c){}")))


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
    if STANDALONE:
        reply = run(CC, "interpret", src, status=101 if trap else 0, trap=trap)
        assert reply == ("" if trap else "42\n"), reply
    run(CC, "run", src, status=status, trap=trap)
    ir = run(CC, "ir", src)
    assert not any(row.split()[1] == "alloc" for row in ir.splitlines() if row.strip())
    # Native execution of the unoptimized path must also avoid allocation.
    if STANDALONE:
        llvm = run(CC, "emit-llvm", src)
        assert "call i64 @cells16(" not in llvm
        if src.read_text() == HIGHER:
            assert "ptr %env, { ptr, ptr } %arg0, { ptr, ptr } %arg1, { ptr, ptr } %arg2" in llvm
    else:
        assert "call i64 @rt_alloc" not in run(CC, "llvm", src)
    for opt in ("0", "2"):
        run(CC, "build", src, "--opt", opt, "-o", out)
        run(out, status=status, trap=trap)
    return ir


def live(src, native, source=FORWARD):
    src.write_text(source)
    backend = ["--native"] if native else []
    if native and STANDALONE:
        for key in ("LLC", "LD"):
            tool = shutil.which(os.environ.get("C100_" + key) or key.lower())
            assert tool, f"Set C100_{key} to the installed {key.lower()} executable"
            backend.append(str(Path(tool).resolve()))
    with subprocess.Popen([CC, "live", src] + backend,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        def request(command):
            print(command, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        try:
            assert json.loads(proc.stdout.readline())["ok"]
            assert request("call main")["value"] == 42
            if source == FORWARD:
                changed = source.replace("return x + 1;", "return x + 2;")
            else:
                changed = source.replace("a(b(n))+k", "a(b(n))+k+2")
            src.write_text(changed)
            edited = request("reload 1")
            assert edited["ok"] and edited["revision"] == 2, edited
            if STANDALONE:
                # A callback body edit takes the full checked path.
                assert edited["semantic_checked"] == (4 if source == FORWARD else 7), edited
            elif source == FORWARD:
                assert edited["syntax_reused"] == 4, edited
            assert request("call main")["value"] == 44
            # Cached syntax must re-resolve borrow_fn as an ordinary call.
            src.write_text(changed + "i32 borrow_fn(i32 n) { return n; }\n")
            clean = json.loads(run(CC, "check", src, "--json", status=1))
            rejected = request("reload 2")
            assert not rejected["ok"] and rejected["revision"] == 2
            if STANDALONE:
                assert rejected["diagnostics"] == [
                    {k: d[k] for k in ("code", "start", "end")} for d in clean["diagnostics"]
                ], (clean, rejected)
            else:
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
        if STANDALONE:
            # A single logical VM cell carries the pair. It is still a
            # two-pointer argument in the generated LLVM calling convention.
            assert any(" borrowed.apply " in row and "input=2 " in row for row in ir.splitlines()), ir
            assert " borrow " in ir and " invoke " in ir
        else:
            # Environment input, two-word callback, integer argument.
            assert any(" apply " in row and "input=4 " in row for row in ir.splitlines()), ir
        for text in (FORWARD, CONTEXTUAL, CONTRACT, HIGHER):
            src.write_text(text)
            execute(src, exe)
        src.write_text(CONTRACT.replace("borrow_fn(f),42", "borrow_fn(f),0"))
        execute(src, exe, trap="T0004")
        src.write_text(HIGHER_GUARD)
        execute(src, exe, trap="T0004")
        for native in (False, True):
            live(src, native)
            live(src, native, HIGHER)
        for expected, text in BAD:
            src.write_text(text)
            reply = json.loads(run(CC, "check", src, "--json", status=1))
            errors = [item["code"] for item in reply["diagnostics"]]
            if expected not in errors:
                raise AssertionError((expected, reply, text))
    print(f"Borrowed callbacks passed interpreter, -O0, -O2, live and {len(BAD)} rejection cases")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", nargs="?", type=Path)
    parser.add_argument("--standalone", action="store_true")
    args = parser.parse_args()
    STANDALONE = args.standalone
    default = ROOT / "build/c100-ir-linux-x86_64/bin/c100" if STANDALONE else CC
    CC = (args.compiler or default).resolve()
    main()
