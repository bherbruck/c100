"""Thin callbacks in stored values, including checked projection calls."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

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
        answer = json.loads(data)
        assert answer["ok"] == (not code), (src.read_text(), answer)
        if code:
            d = answer["diagnostics"][0]
            assert d["code"] == code, (cc, src.read_text(), d)
            answers.add((answer["revision"], d["file"], d["start"], d["end"]))
        else:
            answers.add(answer["revision"])
    assert len(answers) == 1, (src.read_text(), answers)


def compare(src, exe, text, status=42, trap=None):
    src.write_text(text)
    check(src)
    expected = run(STAGES[0], "run", src, status=status)
    if trap:
        assert expected[1].startswith(trap), expected
    units = {run(cc, "emit-c", src, env=NO_TOOLS)[0] for cc in STAGES[1:]}
    assert len(units) == 1, src.read_text()
    for cc in STAGES:
        for opt in ("0", "2"):
            run(cc, "build", src, "-o", exe, "--opt", opt)
            assert run(exe, status=status) == expected, (cc, opt, text)


# The typedef for Read depends on Packet. Both follow their consumers.
LIB = """module router;
pub struct Dispatch { Read callback; Read[2] methods; };
pub type Read = fn(Packet p, usize i) -> Packet #pure #requires(i < 2);
pub struct Packet { u8[2] bytes; };
pub #pure Packet select(Packet value, usize index) #requires(index < 2) {
    value.bytes[0] = value.bytes[index];
    return value;
}
pub #pure Dispatch create() {
    return Dispatch{callback:select,methods:[select,select]};
}
"""

FORWARD = """module client;
import router;
struct Driver { Apply run; router.Dispatch dispatch; };
type Apply = fn(router.Read[2]) -> router.Packet #pure;
#pure router.Packet call(router.Read[2] table) {
    return table[1](router.Packet{bytes:[0,42]},1);
}
#pure i32 main() {
    auto d=Driver{run:call,dispatch:router.create()};
    auto p=d.run(d.dispatch.methods);
    #check(p.bytes[0]==42);
    #check(d.dispatch.callback(p,1).bytes[0]==42);
    return cast<i32>(router.create().methods[0](p,1).bytes[0]);
}
"""

# An equivalent declaration can give the C array or slice a different
# wrapper. Copy arrays by value, preserve slice identity and permissions.
VIEWS = """module views;
type Op=fn(i32)->i32;
type Other=fn(i32)->i32;
i32 twice(i32 x){return 2*x;}
i32 inc(i32 x){return x+1;}
i32 replace(slice_mut<Other> v){v[0]=twice;return 41;}
i32 apply(slice<Op> v){return v[0](21);}
i32 main(){
    auto f=[inc,inc];
    Op[2] h=f;
    Other[2] k=h;
    f=k;
    // Load the callee before argument evaluation overwrites its slot.
    #check(f[0](replace(view_mut(f,0,2)))==42);
    #check(f[0](21)==42 && h[0](41)==42);
    auto v=view_mut(h,0,2);
    v[0]=twice;
    #check(v[0](21)==42 && k[0](41)==42);
    return apply(view(f,0,2));
}
"""

GUARDS = """module guards;
type Checked=fn(i32 n)->i32 #requires(n>0) #ensures(result==n+1);
struct Box { Checked step; };
i32 inc(i32 a) #requires(a>0) #ensures(result==a+1){return a+1;}
Box make(){return Box{step:inc};}
i32 main(){
    Box[1] items=[make()];
    return items[0].step(41);
}
"""

BASE = """module invalid;
type Op=fn(i32)->i32;
type Pure=fn(i32)->i32 #pure;
type Read=fn(slice<u8>)->u8;
struct Box{Op op;};
struct Trusted{Pure op;};
struct Readers{Read[2] ops;};
i32 inc(i32 n){return n+1;}
i32 twice(i32 n){return 2*n;}
u8 read(slice<u8> data){return data[0];}
u8 change(slice_mut<u8> data){data[0]=1;return data[0];}
i32 guard(i32 n)#requires(n>0){return n;}
i32 wrong(bool b){return 1;}
i32 through(i32 n){Op ptr=inc;return ptr(n);}
"""

ERRORS = {
    "E0400": [
        "void f(){auto b=Box{op:wrong};}",
        "void f(){auto b=Box{op:guard};}",
        "void f(){auto b=Box{op:inc};b.op=guard;}",
        "void f(){auto b=Box{op:inc};b.op=4;}",
        "void f(){auto b=Box{op:inc};auto x=b.op(true);}",
        "void f(){auto b=Box{op:inc};auto x=b.op();}",
        "void f(){auto b=Box{op:inc};auto x=b.op(1,2);}",
        "void f(){auto b=Box{op:inc};auto x=b.op==inc;}",
        "void f(){const auto b=Box{op:inc};b.op=twice;}",
        "void f(){Op[2] a=[inc,wrong];}",
        "void f(){Op[2] a=[inc,guard];}",
        "void f(){Op[2] a=[inc,1];}",
        "void f(){Op[2] a=[inc,inc];a[1]=guard;}",
        "void f(){Op[2] a=[inc,inc];auto x=a[true](1);}",
        "void f(){Op[2] a=[inc,inc];auto x=a[0](false);}",
        "void f(){auto b=Box{op:inc};auto safe=Trusted{op:b.op};}",
        "void f(){Op[2] a=[inc,inc];auto safe=Trusted{op:a[1]};}",
        "void f(Op[2] a){Pure[2] b=a;}",
        "void f(){auto x=[inc,through];Pure[2] y=x;}",
        "type Same=fn(i32 k)->i32 #requires(k>0);void f(){Same[1] h=[guard];Op[1] k=h;}",
        "void f(Pure[2] a){Op[2] b=a;}",
        "void f(slice_mut<Op> a){a[0]=guard;}",
        "void f(slice<Op> a){a[0]=twice;}",
        "void f(){auto r=Readers{ops:[read,change]};}",
        "struct Self{F callback;};type F=fn(Self)->i32;",
        "type F=fn(F[1])->i32;",
        "type F=fn(slice_mut<F>)->i32;",
    ],
    "E0500": [
        "struct S{slice<Op> table;};",
        "type Pair=fn(slice_mut<Op>,slice<Op>)->i32;struct Use{Pair invoke;};"
        "void f(Use x){Op[1] a=[inc];auto r=x.invoke(view_mut(a,0,1),view(a,0,1));}",
        "void f(){Op[1] a=[inc];auto v=view(a,0,1);a[0]=twice;auto n=v[0](1);}",
        "void f(){Op[1] a=[inc];auto v=view_mut(a,0,1);auto m=a[0](1);auto n=v[0](1);}",
        "void f(){auto r=Readers{ops:[read,read]};u8[1] data=[42];auto v=view_mut(data,0,1);"
        "auto x=r.ops[0](view(data,0,1));v[0]=1;}",
    ],
    "E0600": [
        "void f(){Pure[2] a=[inc,through];}",
        "type F=fn(i32)->i32 #effects(io);struct Fx{F op;};"
        "#effects(clock) i32 f(Fx x){return x.op(42);}",
        "i32 g(Box b,i32 n){if(n<1){return b.op(1);}return h(b,n-1);}"
        "i32 h(Box b,i32 n){return g(b,n);}#pure i32 f(Box b){return h(b,1);}",
        "void f(){auto b=Trusted{op:through};}",
        "#pure i32 f(Box b){return b.op(1);}",
        "#pure i32 f(Op[1] v){return v[0](42);}",
        "i32 g(Box b){return b.op(1);}#pure i32 f(Box b){return g(b);}",
        "#pure i32 f(slice_mut<Pure> v){return v[0](42);}",
        "i32 g(i32 n){Op[1] a=[inc];return a[0](n);}void f(){auto b=Trusted{op:g};}",
    ],
    "E0700": [
        "#terminates i32 f(Trusted b){return b.op(1);}",
        "#terminates i32 f(Pure[1] arr){return arr[0](1);}",
    ],
}


with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed callables ") as tmp:
    folder = Path(tmp)
    path, out = folder / "client.c100", folder / "app"
    # Preserve the thin-callback declarations and checks from the original example.
    thin, sep, _ = (ROOT / "examples/callables.c100").read_text().partition("    Op double_it")
    assert sep
    compare(path, out, thin + "return 0;}", 0)
    (folder / "router.c100").write_text(LIB)
    compare(path, out, FORWARD)
    compare(path, out, VIEWS)
    compare(path, out, GUARDS)
    for old, new, trap in (
        ("items[0].step(41)", "items[1].step(1/0)", b"T0006"),
        ("items[0].step(41)", "items[0].step(1/0)", b"T0002"),
        ("items[0].step(41)", "items[0].step(0)", b"T0004"),
        ("return a+1;", "return a-1;", b"T0005"),
    ):
        compare(path, out, GUARDS.replace(old, new), 101, trap)
    # The bridge replaces io_read and charges unknown effects. Its body alone
    # is pure. Check that the host build rejects it before invoking Clang.
    compare(path, out, BASE + "i32 io_read(i32 arg){return 42;}"
            "i32 main(){auto t=Trusted{op:io_read};return t.op(0);}")
    before = out.read_bytes()
    for cc in STAGES:
        _, errors = run(cc, "build", path, "--host", "bootstrap/host.c", "-o", out,
                        status=1, env=NO_TOOLS)
        assert b"E0600" in errors and out.read_bytes() == before, (cc, errors)
    # Heights must include cached children, regardless of declaration order.
    chain = ["type F0=fn(i32)->i32;"] + [
        f"type F{i}=fn(F{i-1}[1])->i32;" for i in range(1, 33)
    ]
    for n in (32, 33):
        for order in (chain[:n], reversed(chain[:n])):
            path.write_text("module chain;" + "".join(order) + "i32 main(){return 42;}")
            check(path, stages=STAGES[:1])
            check(path, "E0200" if n > 32 else None, STAGES[1:])
    # A callback's array argument counts the entire element stride,
    # independently of the number of thin slots storing that callback.
    for n, stride in ((128, 2), (129, 2), (256, 2), (257, 2), (171, 3),
                      (512, 2), (513, 2), (341, 3), (342, 3),
                      (1024, 2), (1025, 2), (682, 3), (683, 3),
                      (2048, 2), (2049, 2), (1365, 3), (1366, 3),
                      (4096, 2), (4097, 2), (2730, 3), (2731, 3),
                      (8192, 2), (8193, 2), (5461, 3), (5462, 3),
                      (16384, 2), (16385, 2), (10922, 3), (10923, 3),
                      (32768, 2), (32769, 2), (21845, 3), (21846, 3)):
        fields = "u8 n;u8 c;" + ("bool valid;" if stride == 3 else "")
        path.write_text(f"module size; type F=fn(S[{n}])->i32;"
                        f"struct S{{{fields}}}; struct T{{F[256] ops;}}; i32 main(){{return 42;}}")
        check(path, stages=STAGES[:1])
        check(path, "E0200" if n * stride > 65536 else None, STAGES[1:])
    for code, fragments in ERRORS.items():
        for body in fragments:
            path.write_text(BASE + body + "i32 main(){return 0;}")
            check(path, code)
            out.write_bytes(b"previous")
            run(STAGES[3], "build", path, "-o", out, status=1, env=NO_TOOLS)
            assert out.read_bytes() == b"previous"

print("Seed callable fields, indexed invocation, copies, signature checks and loan guards passed")
