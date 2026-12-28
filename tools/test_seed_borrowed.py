"""Self-hosted borrowed callbacks, forwarding, effect checks and escape safety."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from test_borrowed import BAD, CONTEXTUAL, CONTRACT, FORWARD, body

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]
NO_TOOLS = dict(os.environ, PATH="", C100_CLANG="/no/such/compiler")


def run(*cmd, status=0, env=None):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=30, env=env)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p.stdout, p.stderr


def check(src, code=None, stages=STAGES):
    answers = set()
    for cc in stages:
        data, _ = run(cc, "check", src, "--json", status=int(bool(code)), env=NO_TOOLS)
        reply = json.loads(data)
        assert reply["ok"] == (not code), (src.read_text(), reply)
        if code:
            d = reply["diagnostics"][0]
            assert d["code"] == code, (cc, src.read_text(), d)
            answers.add((reply["revision"], d["file"], d["start"], d["end"]))
        else:
            answers.add(reply["revision"])
    assert len(answers) == 1, (src.read_text(), answers)


def compare(src, out, text, trap=None):
    src.write_text(text)
    check(src)
    status = 101 if trap else 42
    expected = run(STAGES[0], "run", src, status=status)
    if trap:
        assert expected[1].startswith(trap), expected
    units = {run(cc, "emit-c", src, env=NO_TOOLS)[0] for cc in STAGES[1:]}
    assert len(units) == 1, text
    for cc in STAGES:
        for opt in ("0", "2"):
            run(cc, "build", src, "-o", out, "--opt", opt)
            assert run(out, status=status) == expected, (cc, opt, text)


STORED = """module stored;
type Apply = fn(Action, i32) -> i32;
type Action = fn_ref(i32) -> i32;
type Equivalent = fn_ref(i32 x) -> i32;
type Unary = fn(i32) -> i32;
struct Dispatch { Apply callback; };
i32 inc(i32 x){return x+1;}
i32 invoke(Equivalent action, i32 x){return action(x);}
i32 pair(Action first, Action second){return first(second(40));}
i32 relay(Unary src){return invoke(borrow_fn(src),41);}
T generic<T>(Action callback, T n){return callback(n);}
i32 main(){
    const auto plain=inc;
    #check(relay(plain)==42);
    auto table=Dispatch{callback:invoke};
    auto original=[40,41];
    const i32 bias=1;
    auto add=fn[original,&bias,plain](i32 n)->i32{
        return plain(n)+original[1]-40-bias;
    };
    original[1]=2;
    auto copy=add;
    #check(pair(borrow_fn(plain),borrow_fn(copy))==42);
    #check(pair(borrow_fn(add),borrow_fn(add))==42);
    #check(generic::<i32>(borrow_fn(add),41)==42);
    #check(table.callback((borrow_fn((copy))),41)==42);
    auto invoke_twice=fn(Action callback)->i32{return invoke(callback,callback(40));};
    return invoke_twice(borrow_fn(copy));
}
"""

SIDE_EFFECTS = """module writes;
type Write = fn_ref(slice_mut<u8>) -> void #effects(external);
type Guard = fn_ref() -> void;
void perform(Guard g, Write send, slice_mut<u8> target){
    g();
    send(target);
}
i32 main(){
    u8[1] dest=[0];
    u8 value=42;
    auto guard=fn[&value]()->void{#check(value==42);};
    auto emit=fn[value](slice_mut<u8> target)->void{target[0]=value;};
    perform(borrow_fn(guard),borrow_fn(emit),view_mut(dest,0,1));
    value=0;
    return cast<i32>(dest[0]);
}
"""

LIB = """module lib;
pub type Pure = fn_ref() -> i32 #pure;
pub #pure i32 call(Pure f){return f();}
pub #pure i32 bridge(fn_ref()->i32 #pure cb){return call(cb);}
"""
CLIENT = """module client;
import lib;
#pure i32 main(){
    i32 x=42;
    auto get=fn[&x]()->i32{return x;};
    return lib.bridge(borrow_fn(get));
}
"""

PURE = """module purity;
type Read = fn_ref()->i32 #pure;
#pure i32 call(Read f){return f();}
"""
INC = "i32 inc(i32 n){return n+1;}"
THIN = "type Plain=fn(i32)->i32;"
REJECT = [
    ("E0301", body("return apply(borrow_fn(missing),1);")),
    ("E0400", body("return apply(borrow_fn(),1);")),
    ("E0400", body("auto f=inc;return apply(borrow_fn(f,f),1);", INC)),
    ("E0400", body("auto f=inc;return fn[f]()->i32{return apply(borrow_fn(f),42);}();", INC)),
    ("E0400", body("return 0;", "i32 pass(Op f){return apply(borrow_fn(f),2);}")),
    ("E0400", body("return 0;", THIN+"i32 bad(Op f){Plain g=f;return g(2);}")),
    ("E0400", body("auto f=run;f=go;return 0;", THIN+
                   "i32 run(Op f){return f(2);}i32 go(Plain f){return f(5);}")),
    ("E0400", PURE+"i32 main(){auto f=fn()->i32{return 42;};return call(borrow_fn(f));}"),
    ("E0400", PURE+"type Any=fn_ref()->i32;i32 leak(Any f){return call(f);}"),
    ("E0500", body("return 0;", "type S=fn()->Op;")),
    ("E0500", body("return 0;", "type S=Option<Op>;")),
    ("E0500", body("return 0;", "type S=slice<Op>;")),
    ("E0500", body("return 0;", "i32 bad(Op[1] f){return f[0](2);}")),
    ("E0500", body("return 0;", "i32 bad(Op f){Op g=f;return g(2);}")),
    ("E0500", body("return 0;", "i32 bad(Op f){f=f;return f(2);}")),
    ("E0500", body("return 0;", "i32 bad(Op f){auto a=[f];return a[0](2);}")),
    ("E0500", body("return 0;", "i32 bad(Op f){return id::<Op>(f)(42);}T id<T>(T x){return x;}")),
    ("E0500", body("auto f=inc;f=replace(borrow_fn(f));return f(42);",
                   THIN+INC+"Plain replace(Op f){return inc;}")),
    ("E0500", body("i32 x=1;auto f=fn[&x](i32 n)->i32{return n+x;};"
                   "auto g=f;x=2;return apply(borrow_fn(g),40);")),
    ("E0600", PURE+"i32 main(){i32 x=1;auto broad=fn()->i32{return 1;};"
             "auto f=fn[x,broad]()->i32{return x+broad();};auto g=f;return call(borrow_fn(g));}"),
    ("E0600", "module broad;type Any=fn_ref()->i32;#pure i32 unsafe(Any f){return f();}"),
]


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="borrowed seed ") as folder:
        work = Path(folder)
        src, out = work / "client.c100", work / "app"
        (work / "lib.c100").write_text(LIB)
        for text in ((ROOT / "examples/borrowed.c100").read_text(), FORWARD, CONTEXTUAL,
                     CONTRACT, STORED, SIDE_EFFECTS, CLIENT):
            compare(src, out, text)
        compare(src, out, CONTRACT.replace("borrow_fn(f),42", "borrow_fn(f),0"), b"T0004")
        compare(src, out, body("i32 x=1;auto f=fn[x](i32 n)->i32{return n+x;};"
                               "return apply(borrow_fn(f),2147483647);"), b"T0001")
        compare(src, out, body("i32 x=1;auto f=fn[x](i32 n)->i32{return main()+x;};"
                               "return apply(borrow_fn(f),1);"), b"T0011")
        for code, text in BAD + REJECT:
            # The seed cannot reach ownership or effects for pointer and heap syntax.
            src.write_text(text)
            if "&mut k" in text or "alloc(x)" in text:
                check(src, code, STAGES[:1])
                check(src, "E0200", STAGES[1:])
            else:
                check(src, code)
        # A host bridge can widen an otherwise pure source after inference.
        src.write_text(PURE+"i32 io_read(i32 x){return 42;}i32 main(){i32 x=1;"
                       "auto g=fn[x]()->i32{return io_read(x);};return call(borrow_fn(g));}")
        check(src)
        out.write_bytes(b"old")
        for cc in STAGES:
            _, errors = run(cc, "build", src, "--host", "bootstrap/host.c", "-o", out,
                            status=1, env=NO_TOOLS)
            assert b"E0600" in errors and out.read_bytes() == b"old", (cc, errors)
    print("Seed borrowed callbacks, forwarding, effects, traps and lifetime checks passed")


if __name__ == "__main__":
    main()
