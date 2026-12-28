"""Exercise real compiler boundaries, independent of conformance fixtures."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = (Path(sys.argv[1]) if len(sys.argv)>1 else ROOT / "build/c100").resolve()


def run(*args, env=None, status=0, data=None):
    proc = subprocess.run(args, input=data, capture_output=True, env=env, timeout=20)
    if proc.returncode != status:
        raise AssertionError((args, status, proc.returncode, proc.stderr[:500], proc.stdout[:500]))
    return proc


def differential(src, want, extra=()):
    out = src.parent / 'native result "$&'
    ref = run(CC, "run", src, *extra, status=want if isinstance(want, int) else 101)
    if isinstance(want, str):
        assert ref.stderr.startswith(want.encode() + b" at ["), (src.read_text(), ref)
    else:
        assert not ref.stderr
    for opt in ("0", "2"):
        run(CC, "build", src, "-o", out, "--opt", opt, *extra)
        actual = run(out, status=ref.returncode)
        assert (actual.stdout, actual.stderr) == (ref.stdout, ref.stderr), (src.read_text(), actual, ref)


def boundaries(folder):
    src = folder / 'src $() "☀\n.c100'
    out = folder / 'out ; echo "x"'
    for bad in (b"\x00", b"\x80", b"\xc0\x80", b"\xed\xa0\x80", b"\xf4\x90\x80\x80", b"\xe2\x82"):
        src.write_bytes(b"module x; //" + bad)
        result = json.loads(run(CC, "check", src, "--json", status=1).stdout)
        d = result["diagnostics"][0]
        assert (d["code"], d["file"], d["start"]) == ("E0001", str(src), 12), d
    prefix = "module test; /* 🌊 */ i32 main() { return "
    src.write_text(prefix + "unbound; }")
    marker = folder / "invoked"
    fake = folder / "backend with spaces"
    fake.write_text('#!/bin/sh\necho invoked > "$MARK"\nexit 42\n')
    fake.chmod(0o700)
    env = dict(os.environ, MARK=str(marker), C100_CLANG=str(fake))
    raw = run(CC, "check", src, "--json", env=env, status=1).stdout
    assert json.loads(raw)["diagnostics"][0]["start"] == len(prefix.encode())
    run(CC, "build", src, "-o", out, env=env, status=1)
    assert not marker.exists() and not out.exists()
    src.write_text(prefix + "101; }")
    run(CC, "build", src, "-o", out, env=env, status=2)
    assert marker.exists() and not out.exists()
    missing = dict(os.environ, PATH="/nonexistent", C100_CLANG="/missing/clang")
    run(CC, "check", src, "--json", env=missing)
    out.write_bytes(b"prior build")
    run(CC, "build", src, "-o", out, env=missing, status=2)
    assert out.read_bytes() == b"prior build"
    run(CC, "build", src, "-o", out, "--opt", "1", status=2)
    run(CC, "build", src, "-o", src, status=2)
    differential(src, 101)
    with ThreadPoolExecutor(4) as group:
        list(group.map(lambda i: run(CC, "build", src, "-o", out, "--opt", str(2*(i%2))), range(12)))
    run(out, status=101)
    assert not list(folder.glob(".c100-*"))


def modules(folder):
    api = folder / "math"
    api.mkdir()
    dep = api / "lib.c100"
    dep.write_text("module math.lib; pub i32 inc(i32 x){return x+1;} i32 hidden(){return 0;}")
    source = folder / "entry.c100"
    intro = "module root; import math.lib; i32 main(){return "
    source.write_text(intro + "lib.inc(41);}")
    differential(source, 42)
    source.write_text(intro + "lib.hidden();}")
    run(CC, "check", source, status=1)
    dep.write_text("module math.lib; import root;")
    err = run(CC, "check", source, status=1)
    assert b"cycle" in err.stderr
    # The compiler distribution owns std.* independently of the project.
    source.write_text("module root; import std.math; i32 main(){return math.clamp(9, 0, 3);}")
    differential(source,3)
    (folder/"std").mkdir()
    (folder/"std/math.c100").write_text("module std.math; pub i32 clamp(i32 x,i32 y,i32 z){return 0;}")
    assert b"shadows" in run(CC,"check",source,status=1).stderr
    assert b"shadows" in run(CC,"check",folder/"std/math.c100",status=1).stderr
    source.write_text("module demo; import std.net;")
    run(CC,"check",source)
    source.write_text("module demo; import std.fs;")
    unavailable = run(CC,"check",source,status=1)
    assert b"unavailable" in unavailable.stderr and b"x86_64" in unavailable.stderr
    source.write_text(intro + "lib.hidden();}")
    sandbox = folder / "restricted"
    sandbox.mkdir()
    (sandbox / "math").symlink_to(api, target_is_directory=True)
    dep.write_text("module math.lib; pub i32 hidden(){return 0;}")
    run(CC, "check", source, "--root", sandbox, status=1)


def programs(folder):
    cases = [
        ("i32 main(){i32 async=10; i32 scope=20; i32 spawn=12; return async+scope+spawn;}",42),
        ("struct Empty{}; struct Pair{Empty a; Empty b; i32 n;}; i32 main(){auto x=Pair{a:Empty{},b:Empty{},n:42}; return x.n;}",42),
        ("i32 main(){return next(40);} i32 next(i32 n) #ensures(result==n+2) { n=n+2;return n; }",42),
        ("i32 main(){return f(0);} i32 f(i32 n) #requires(n>0){return 10/n;}", "T0004"),
        ("i32 main(){return f();} i32 f() #ensures(result==0){return 1;}", "T0005"),
        ("i32 main(){auto a=[42];return a[1];}", "T0006"),
        ("struct Pair{i32 x; i32 y;}; i32 main(){auto a=[Pair{x:40,y:2},Pair{x:0,y:0}];"
         "a[1]=a[0]; a[0].x=0; auto p=a[1]; return p.x+p.y;}",42),
        ("struct Pair{i32 x; i32 y;}; i32 read(Pair p,usize i){auto a=[p]; return a[i].x;}"
         "i32 main(){auto p=Pair{x:1,y:2}; return read(p,1);}", "T0006"),
        ("i32 main(){auto a=[42];auto v=view(a,1,1);return v[0];}", "T0006"),
        ("i32 main(){i32 n=0;while(n<1)#invariant(n==0){n=n+1;}return n;}", "T0008"),
        ("i32 main(){u8 n=cast<u8>(256);return 0;}", "T0009"),
        ("i32 main(){i64 n=-9223372036854775808;auto x=n%-1;return 0;}", "T0001"),
        ("i32 main(){u64 n=18446744073709551615;auto x=n+1;return 0;}", "T0001"),
        ("i32 main(){i32 n=0;while(true){arena a{auto p=alloc(a,n);n=*p+1;if(n==42){break;}}}return n;}",42),
        ("i32 main(){arena a{auto x=alloc(a,40);i32 i=0;while(true){arena b{auto y=alloc(b,1);"
         "i=i+*y;if(i<2){continue;}break;}}return *x+i;}}",42),
        ("i32 main(){return bad();} i32 bad() #ensures(result==42) {arena a{auto x=alloc(a,41);"
         "arena b{auto y=alloc(b,*x);return *y;}}}", "T0005"),
        ("i32 main(){i8 x=-5; bool y=true; i16 z=47; auto f=fn[x,y,z]()->i32{"
         "if(y){return cast<i32>(x)+cast<i32>(z);}return 0;};return f();}",42),
        ("i32 main(){return sum(1/0,2147483647+1);} i32 sum(i32 x,i32 y){return x+y;}", "T0002"),
        ("i32 main(){auto f=fn(i32 a)->i32{return a+1;};return f(41);}",42),
        ("i32 main(){auto a=[2,3]; auto b=a; a[0]=7; return a[0]*b[0]*b[1];}",42),
        ("i32 main(){i32 a=0; while(a<3){a=a+1; #check(a<3 || a==3);}return 42;}",42),
    ]
    rng = random.Random(100)
    for sign in ("i", "u"):
        for w in (8, 16, 32, 64):
            high = (1 << (w - int(sign == "i"))) - 1
            low = -high-1 if sign == "i" else 0
            for op, x, y in [("+",high,1),("-",low,1),("*",high,2),
                              ("%",rng.randint(low,high),rng.randint(1,100))]:
                result = {"+": x+y,"-": x-y,"*": x*y,"%": (1 if x>=0 else -1)*(abs(x)%y)}[op]
                ok = low<=result<=high
                check = f"#check(z=={result});" if ok else ""
                code = f"i32 main(){{{sign}{w} x={x}; auto z=x{op}{y};{check}return 42;}}"
                cases.append((code, 42 if ok else "T0001"))
    src = folder / "test.c100"
    src.write_bytes((ROOT / "examples/modules.c100").read_bytes())
    differential(src, 0, ("--root", ROOT))
    for code, want in cases:
        src.write_text("module test; " + code)
        differential(src, want)
    for name in ("midpoint", "callback", "ledger", "regions", "ownership", "count"):
        src.write_bytes((ROOT / "examples" / (name + ".c100")).read_bytes())
        differential(src,42 if name == "callback" else 0)
    print("Compared",len(cases)+7,"programs in interpreter and native -O0/-O2")


with tempfile.TemporaryDirectory(prefix="c100 tests ") as tmp:
    folder = Path(tmp)
    boundaries(folder)
    modules(folder)
    programs(folder)
print("Driver, backend isolation, concurrency and module checks passed")
