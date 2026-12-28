"""Exercise the experimental C99 API through compiled callers and real ELF links."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
C100 = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CC = os.environ.get("CC", "cc")
DEMO = ROOT / "examples/c-api"


def run(*args, status=0, env=None):
    p = subprocess.run(args, cwd=ROOT, env=env, capture_output=True, text=True, timeout=40)
    assert p.returncode == status, (args, p.returncode, p.stdout[:500], p.stderr[:1000])
    return p


def build(src, dest, *args, status=0, env=None):
    p = run(C100, "build", src, "--c-api", "-o", dest, *args, status=status, env=env)
    assert not list(dest.parent.glob(".c100-api-*"))
    if not status:
        assert sorted(f.name for f in dest.iterdir()) == ["c100.h", "libc100.so"]
    return p


def link(src, out, *apis, status=0):
    return run(CC, "-std=c99", "-Wall", "-Wextra", "-Werror", "-pedantic",
               "-I", apis[0], src, *(a / "libc100.so" for a in apis),
               "-pthread", "-o", out, status=status)


PROGRAM = """module service.one;
import helper;
i32 offset(i32 n){return helper.value(n);}
pub i32 answer(){return offset(41);}
pub #pure i32 add(i32 x,i32 y){return x+y;}
pub i8 negative(i8 a) {if(a == -1){return -128;}return 0;}
pub i32 io_read(i32 x){return x;}
pub bool flip(bool x){return !x;}
pub void ok(){}
pub void demand(bool x){#check(x);}
pub i64 quotient(i64 x, i64 y){return x/y;}
pub i32 before(i32 x) #requires(x>0){return x;}
pub i32 after(i32 x) #ensures(result>0){return x;}
pub u8 narrow(u64 x){return cast<u8>(x);}
pub i32 recurse(){return recurse();}
pub void forever(){while(true){}}
pub i32 middle(i32 a,i32 b,i32 c,i32 d,i32 e,i32 f,i32 g,i32 h){
    return a-b+c-d+e-f+g-h;
}
"""

TYPES = [
    ("i8", "int8_t", "INT8_MIN"), ("i16", "int16_t", "INT16_MIN"),
    ("i32", "int32_t", "INT32_MIN"), ("i64", "int64_t", "INT64_MIN"),
    ("u8", "uint8_t", "UINT8_MAX"), ("u16", "uint16_t", "UINT16_MAX"),
    ("u32", "uint32_t", "UINT32_MAX"), ("u64", "uint64_t", "UINT64_MAX"),
    ("isize", "ptrdiff_t", "PTRDIFF_MIN"), ("usize", "size_t", "SIZE_MAX"),
]

CALLER = r"""
#include "c100.h"
#include "c100.h"
#include "alternate/c100.h"
#include "literal/c100.h"
#include <assert.h>
#include <pthread.h>
#include <stdlib.h>
/* Private slots and runtime helpers must never resolve to the caller. */
void f1(void){ abort(); }
void rt_enter(void){ abort(); }
static void *worker(void *unused) {
    for (int i=0;i<100;++i) {
        int32_t n=-7;
        assert(c100_serviceZdone_add(INT32_MAX,1,&n)==1 && n==-7);
        assert(!c100_serviceZdone_answer(&n) && n==42);
        assert(!c100_serviceZuone_answer(&n) && n==24);
        assert(!c100_serviceZZdone_answer(&n) && n==84);
    }
    return unused;
}
int main(void) {
    int32_t n=123;
    int64_t wide=24;
    int8_t small=0;
    uint8_t byte=8;
    bool flag=true;
    assert(c100_serviceZdone_answer(NULL)==C100_CALL_BAD_OUTPUT);
    assert(!c100_serviceZdone_negative(-1,&small) && small==INT8_MIN);
    assert(!c100_serviceZdone_flip(true,&flag) && !flag);
    assert(!c100_serviceZdone_flip(false,&flag) && flag);
    assert(!c100_serviceZdone_ok());
    assert(!c100_serviceZdone_demand(true));
    assert(c100_serviceZdone_demand(false)==3);
    assert(c100_serviceZdone_before(0,&n)==4 && n==123);
    assert(c100_serviceZdone_after(-1,&n)==5 && n==123);
    assert(c100_serviceZdone_quotient(INT64_MIN,-1,&wide)==1 && wide==24);
    assert(c100_serviceZdone_quotient(1,0,&wide)==2 && wide==24);
    assert(!c100_serviceZdone_quotient(INT64_MIN,1,&wide) && wide==INT64_MIN);
    assert(c100_serviceZdone_narrow(256,&byte)==9 && byte==8);
    assert(c100_serviceZdone_recurse(&n)==11 && n==123);
    assert(c100_serviceZdone_forever()==10);
    assert(!c100_serviceZdone_io_read(101,&n) && n==101);
    assert(!c100_serviceZdone_middle(51,2,3,4,5,6,7,12,&n) && n==42);
    pthread_t a,b;
    assert(!pthread_create(&a,NULL,worker,NULL));
    assert(!pthread_create(&b,NULL,worker,NULL));
    assert(!pthread_join(a,NULL) && !pthread_join(b,NULL));
"""


def execution(tmp):
    demo = tmp / "demo"
    exe = tmp / "caller"
    build(DEMO / "numbers.c100", demo)
    link(DEMO / "caller.c", exe, demo)
    assert run(exe).stdout == "sum = 42\ncaught T0004\nquotient = 42\n"
    (tmp / "helper.c100").write_text("module helper; pub i32 value(i32 n){return n+1;}")
    mod, alt, literal = tmp / "module.c100", tmp / "alternate", tmp / "literal"
    mod.write_text("module service_one; pub i32 answer(){return 24;}")
    build(mod, alt)
    mod.write_text("module serviceZdone; pub i32 answer(){return 84;}")
    build(mod, literal)
    program, caller = PROGRAM, CALLER
    for ty, ctype, test in TYPES:
        program += f"pub {ty} same_{ty}({ty} x){{return x;}}\n"
        caller += (f"    {{ {ctype} y; assert(!c100_serviceZdone_same_{ty}"
                   f"({test},&y) && y=={test}); }}\n")
    mod.write_text(program)
    src = tmp / "client.c"
    src.write_text(caller + "    return 0;\n}\n")
    for opt in ("0", "2"):
        api = tmp / f"api {opt}"
        build(mod, api, "--opt", opt)
        public = run("nm", "-D", "--defined-only", api / "libc100.so").stdout.splitlines()
        assert len(public) == program.count("pub "), public
        assert all(s.split()[-1].startswith("c100abi1_serviceZdone_") for s in public), public
        assert "_offset(" not in (api / "c100.h").read_text()
        assert "_value(" not in (api / "c100.h").read_text()
        link(src, exe, api, alt, literal)
        assert not run(exe).stderr
    assert (tmp / "api 0/c100.h").read_bytes() == (tmp / "api 2/c100.h").read_bytes()


def compatibility(tmp):
    src = tmp / "select.c100"
    src.write_text("""module select;
pub u64 id(u64 x){return x;}
pub i32 next(i32 x){return x+1;}
pub usize unsupported(slice<u8> x){return x.len;}
pub T identity<T>(T value){return value;}
i32 hidden(){return 0;}
""")
    api, changed = tmp / "selected", tmp / "changed"
    build(src, api, "--export", "next", "--export", "id")
    text = (api / "c100.h").read_text()
    assert "c100_select_id(" in text and "c100_select_next(" in text
    assert all(s not in text for s in ("hidden", "unsupported", "identity"))
    for name in ("identity", "hidden", "unknown", "unsupported", "select.id"):
        build(src, tmp / "bad", "--export", name, status=1)
    # A stale signature must fail to link even when the C representation matches.
    src.write_text("module select; pub usize id(usize x){return x;}")
    build(src, changed)
    client = tmp / "stale.c"
    client.write_text('#include "selected/c100.h"\n'
                      'int main(void){uint64_t x;return c100_select_id(1,&x);}\n')
    link(client, tmp / "valid", api)
    failure = link(client, tmp / "invalid", changed, status=1)
    assert "c100abi1_select_id" in failure.stderr
    # Incorrect result pointers must be visible to the C type checker.
    client.write_text('#include "selected/c100.h"\n'
                      'int main(void){uint8_t x;return c100_select_id(1,&x);}\n')
    link(client, tmp / "bad-call", api, status=1)


def rejection(tmp):
    src, dest = tmp / "bad.c100", tmp / "missing"
    rejected = [
        ("E0301", "i32 hidden(){return 42;}"),
        ("E0400", "pub i32 f(i32* x){return *x;}"),
        ("E0400", "pub usize f(slice<u8> x){return x.len;}"),
        ("E0400", "enum Kind { A }; pub Kind f(){return Kind.A;}"),
        ("E0400", "pub Option<i32> f(){return Some(1);}"),
        ("E0400", "pub T f<T>(T x){return x;}"),
        ("E0400", "pub i32 f(" + ",".join(f"i32 a{i}" for i in range(65)) + "){return 0;}"),
        ("E0400", "".join(f"pub i32 f{i}(){{return 0;}}" for i in range(65))),
        ("E0600", "pub async i32 f(){return 0;}"),
        ("E0600", "pub #effects(alloc) i32 f(){return 0;}"),
        ("E0600", "i32 inner(){own i32* p=alloc(1);free(p);return 0;}pub i32 f(){return inner();}"),
        ("E0701", "pub i32 f(){#prove(false);return 0;}"),
    ]
    for code, decl in rejected:
        src.write_text("module bad;" + decl)
        p = build(src, dest, status=1, env=dict(os.environ, C100_CLANG="/no/compiler"))
        assert code in p.stderr and not dest.exists(), (decl, p.stderr)
    src.write_text("module bad;pub i32 ok(){return 0;}")
    for extra in (["--host", "untrusted.c"], ["--shared"], ["--async", "ok"],
                  ["--freestanding"], ["--cache", "cache"], ["--c-api"],
                  ["--export", "ok", "--export", "ok"]):
        build(src, dest, *extra, status=2)
        assert not dest.exists()
    run(C100, "build", src, "-o", dest, "--export", "ok", status=2)
    assert not dest.exists()


def policies(tmp):
    src = tmp / "midpoint.c100"
    original = (ROOT / "examples/midpoint.c100").read_text().replace("#pure", "pub #pure")
    dependency = tmp / "dependency.c100"
    dependency.write_text("module dependency; pub i32 step(){return 1;}")
    original = original.replace("module demo;", "module demo; import dependency;")
    src.write_text(original)
    proof, lock = tmp / "proof", tmp / "lock"
    run(C100, "lock", src, "-o", lock)
    run(C100, "prove", src, "--certify", "midpoint", "-o", proof)
    build(src, tmp / "certified", "--require-cert", "midpoint", proof, "--locked", lock)
    src.write_text(original.replace("/ 2", "/ 3"))
    dest = tmp / "stale"
    build(src, dest, "--require-cert", "midpoint", proof, status=1)
    assert not dest.exists()
    # Locks bind imports, leaving entry bodies editable.
    src.write_text(original)
    dependency.write_text("module dependency; pub i32 step(){return 2;}")
    build(src, dest, "--locked", lock, status=1)
    assert not dest.exists()


def publication(tmp):
    src = DEMO / "numbers.c100"
    api = tmp / "demo"
    saved = {f: f.read_bytes() for f in api.iterdir()}
    build(src, api, status=2)
    assert all(f.read_bytes() == data for f, data in saved.items())
    link = tmp / "link"
    link.symlink_to(tmp / "absent")
    build(src, link, status=2)
    assert link.is_symlink() and not (tmp / "absent").exists()
    # Inject explicit build-tool failures, including valid ELF for a different API.
    fake = tmp / "fake clang"
    fake.write_text("""#!/bin/sh
while [ "$1" != "-o" ]; do shift; done
if [ -n "$OTHER" ]; then cp "$OTHER" "$2"; else printf wrong > "$2"; fi
""")
    fake.chmod(0o700)
    for clang, other in [("/no/compiler", ""), (fake, ""), (fake, tmp / "literal/libc100.so")]:
        dest = tmp / "partial"
        build(src, dest, status=2, env=dict(os.environ, C100_CLANG=str(clang), OTHER=str(other)))
        assert not dest.exists()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="C API, $draft ", dir=ROOT / "build") as path:
        tmp = Path(path)
        execution(tmp)
        compatibility(tmp)
        rejection(tmp)
        policies(tmp)
        publication(tmp)
    print("C99 calls, opt 0/2, typed exports, isolation, trap recovery and atomic publication passed")
