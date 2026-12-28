"""Exercise the experimental C API through compiled callers and real ELF links."""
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


def link(src, out, *apis, status=0, standard="c99"):
    return run(CC, f"-std={standard}", "-Wall", "-Wextra", "-Werror", "-pedantic",
               "-I", apis[0], src, *(a / "libc100.so" for a in apis),
               "-pthread", "-o", out, status=status)


def first_view(tmp, api, symbol):
    # Exercise the formerly unsupported first(slice<i32>) fixtures with
    # a real caller, including a valid empty view that fails in the body.
    caller, exe = tmp / "first.c", tmp / "first-caller"
    caller.write_text(f"""#include <c100.h>
#include <assert.h>
int main(void) {{
    int32_t value = 42, answer = 17;
    assert({symbol}(NULL, 0, &answer) == 6 && answer == 17);
    assert({symbol}(&value, 1, &value) == C100_CALL_ALIAS && value == 42);
    assert({symbol}(&value, 1, &answer) == 0 && answer == 42);
    return 0;
}}
""")
    link(caller, exe, api)
    run(exe)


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


def execution(tmp, build=build, *, program=PROGRAM):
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
    caller = CALLER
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


DATA = """
module data;
pub struct Sample { bool active; f64 real; f32 weight; u8 label; i16 bias; };
pub Sample identity(Sample x) {return x;}
pub Sample choose(i32 i, Sample x, slice<Sample> values, usize j) {
    if(i<0){return x;}
    return values[j];
}
pub Sample patch(slice_mut<Sample> values, Sample x, bool ok) #ensures(ok) {
    values[0]=x;
    values[1].bias=values[1].bias+1;
    return values[0];
}
pub i32 copy(slice<i32> from, slice_mut<i32> to, usize n) {
    usize i=0;
    while(i<n) { to[i]=from[i]; i=i+1; }
    return 42;
}
pub void pair(slice_mut<i32> a, slice_mut<i32> b, bool ok) {
    a[0]=1; b[0]=2; #check(ok);
}
pub i32 share(slice<i32> a, slice<i32> b){return a[1]+b[0];}
pub usize length(slice<u8> a){return a.len;}
pub f32 add(f32 a,f32 b){return a+b;}
pub f64 div(f64 a,f64 b){return a/b;}
pub i64 integer(f64 a){return cast<i64>(a);}
pub f32 same(f32 a){return a;}
pub void invert(slice_mut<bool> x){x[0]=!x[0];}
pub u8 plus(slice_mut<u8> x, slice<u8> y){x[1]=x[1]+y[0];return x[1];}
pub void accumulate(slice_mut<f32> x,f32 y){x[0]=x[0]+y;}
"""

DATA_CALLER = r"""
#include "c100.h"
#include "c100.h"
#include <assert.h>
#include <string.h>
#include <stdlib.h>
#include <xmmintrin.h>

typedef c100_record_Sample Sample;
_Static_assert(sizeof(Sample)==24 && _Alignof(Sample)==8, "natural LP64 layout");
_Static_assert(offsetof(Sample,field_weight)==16 && offsetof(Sample,field_bias)==22, "offsets");

static uint32_t bits(float x) {uint32_t u;memcpy(&u,&x,4);return u;}
static uint64_t wide(double x) {uint64_t u;memcpy(&u,&x,8);return u;}

static void floating(void) {
    float f=0;
    double d=0;
    uint32_t payload=0xffc12345;
    memcpy(&f,&payload,4);
    assert(!c100_data_same(f,&f) && bits(f)==payload);
    assert(!c100_data_add(f,2,&f) && bits(f)==0x7fc00000);
    assert(!c100_data_div(-0.0,2,&d) && wide(d)==UINT64_C(0x8000000000000000));
    assert(!c100_data_div(0,0,&d) && wide(d)==UINT64_C(0x7ff8000000000000));
    int64_t n=41;
    assert(c100_data_integer(d,&n)==9 && n==41);
    assert(c100_data_integer(0x1p63,&n)==9 && n==41);
    assert(!c100_data_integer(-3.5,&n) && n==-3);
    unsigned original=_mm_getcsr();
    f=1.0f;
    _mm_setcsr(original|_MM_ROUND_DOWN);
    assert(c100_data_add(f,1,&f)==14 && f==1.0f);
    assert(c100_data_accumulate(&f,1,1)==14 && f==1.0f);
    _mm_setcsr(original);
    assert(!c100_data_accumulate(&f,1,1) && f==2.0f);
}

static void records(void) {
    Sample input={true,-0.0,0x1p-149f,255,-321}, value={0};
    assert(!c100_data_identity(input,&value));
    assert(value.field_active && wide(value.field_real)==UINT64_C(0x8000000000000000));
    assert(bits(value.field_weight)==1 && value.field_label==255 && value.field_bias==-321);
    Sample a[2]={{false,1,3,20,10},{true,-4,6,21,11}};
    assert(!c100_data_choose(0,input,a,2,1,&value) && value.field_bias==11);
    assert(!c100_data_choose(-1,input,NULL,0,0,&value) && value.field_bias==-321);
    assert(c100_data_choose(0,input,a,2,1,a+1)==C100_CALL_ALIAS);
    assert(c100_data_patch(a,2,input,true,a)==C100_CALL_ALIAS);
    unsigned char snapshot[sizeof a];
    memcpy(snapshot,a,sizeof a);
    value.field_bias=72;
    assert(c100_data_patch(a,2,input,false,&value)==5 && !memcmp(a,snapshot,sizeof a));
    assert(c100_data_patch(a,1,input,true,&value)==6 && !memcmp(a,snapshot,sizeof a));
    assert(c100_data_patch(a,209716,input,true,&value)==C100_CALL_BAD_VIEW);
    assert(value.field_bias==72);
    a[1].field_bias=INT16_MAX;
    assert(c100_data_patch(a,2,input,true,&value)==1);
    assert(a[0].field_bias==10 && a[1].field_bias==INT16_MAX && value.field_bias==72);
    a[1].field_bias=11;
    assert(!c100_data_patch(a,2,input,true,&value));
    assert(a[0].field_bias==-321 && a[1].field_bias==12 && value.field_bias==-321);
}

static void views(void) {
    size_t n=41;
    assert(c100_data_length(NULL,1,&n)==C100_CALL_BAD_VIEW && n==41);
    assert(c100_data_length((uint8_t *)UINTPTR_MAX,1,&n)==C100_CALL_BAD_VIEW);
    assert(c100_data_length((uint8_t *)&n,SIZE_MAX,&n)==C100_CALL_BAD_VIEW);
    assert(!c100_data_length(NULL,0,&n) && n==0);
    uint8_t *bytes=calloc(1048577,1);
    assert(bytes);
    assert(!c100_data_length(bytes,1048576,&n) && n==1048576);
    assert(c100_data_length(bytes,1048577,&n)==C100_CALL_BAD_VIEW && n==1048576);
    uint8_t u=99;
    bytes[1]=200;bytes[2]=32;
    assert(c100_data_plus(bytes,1048576,&u,1,bytes+1048576)==C100_CALL_BAD_VIEW);
    assert(c100_data_plus(bytes,2,bytes+1,1,&u)==C100_CALL_ALIAS && u==99);
    assert(!c100_data_plus(bytes,2,bytes+2,1,&u) && u==232 && bytes[1]==232);
    free(bytes);
    bool b=true;
    assert(!c100_data_invert(&b,1) && !b);
    int32_t a[]={1,2,3,4}, out=55;
    assert(c100_data_copy(NULL,0,NULL,0,0,NULL)==C100_CALL_BAD_OUTPUT);
    assert(!c100_data_copy(NULL,0,NULL,0,0,&out) && out==42);
    assert(c100_data_copy(NULL,0,NULL,0,1,&out)==6 && out==42);
    assert(c100_data_copy(a,3,a+2,2,2,&out)==C100_CALL_ALIAS);
    assert(c100_data_copy(a,2,a+2,2,2,a)==C100_CALL_ALIAS);
    assert(c100_data_copy(a,2,a+2,2,2,a+3)==C100_CALL_ALIAS);
    assert(c100_data_pair(a+1,2,a,2,true)==C100_CALL_ALIAS);
    assert(c100_data_pair(a,1,a+1,1,false)==3);
    assert(c100_data_copy(a,1,a+2,2,2,&out)==6);
    assert(a[0]==1 && a[1]==2 && a[2]==3 && a[3]==4 && out==42);
    assert(!c100_data_share(a,3,a+1,3,&out) && out==4);
    assert(!c100_data_pair(a+2,1,a+3,1,true) && a[2]==1 && a[3]==2);
    assert(!c100_data_copy(a+1,1,a+2,1,1,&out) && a[2]==2 && out==42);
}

int main(void) {floating(); records(); views();return 0;}
"""


def extended(tmp):
    src, caller, exe = tmp / "data.c100", tmp / "data.c", tmp / "data"
    src.write_text(DATA)
    caller.write_text(DATA_CALLER)
    for opt in ("0", "2"):
        api = tmp / f"data {opt}"
        build(src, api, "--opt", opt)
        link(caller, exe, api, standard="c11")
        assert not run(exe).stderr
    assert (tmp / "data 0/c100.h").read_bytes() == (api / "c100.h").read_bytes()
    # The caller's packing settings and any earlier definition must agree.
    for prefix in ("#pragma pack(1)\n", """
#include <stdint.h>
#include <stdbool.h>
#define C100_RECORD_Sample_DEFINED
#define C100_RECORD_Sample_FIELD_COUNT 5
typedef struct c100_record_Sample {
    bool field_active; double field_real; float field_weight;
    int8_t field_label; int16_t field_bias;
} c100_record_Sample;
"""):
        caller.write_text(prefix + DATA_CALLER)
        p = link(caller, exe, api, standard="c11", status=1)
        assert "C100 c100_record_Sample" in p.stderr, p.stderr
    # A field in trailing padding can change the platform register class
    # even with all earlier field types, offsets, total size and alignment intact.
    for i, suffix in enumerate(("u8 extra;", "")):
        src.write_text("module layout" + str(i) + ";pub struct Pair{f64 x;f32 y;"
                       + suffix + "};pub Pair f(Pair p){return p;}")
        build(src, tmp / f"layout{i}")
    caller.write_text('#include "layout0/c100.h"\n#include "layout1/c100.h"\n'
                      'int main(void){return 0;}\n')
    p = link(caller, exe, api, standard="c11", status=1)
    assert "C100 c100_record_Pair layout" in p.stderr, p.stderr
    # Changing field names, same-width field types or view mutability must
    # break stale links even when the platform call convention is identical.
    caller.write_text('#include "data 0/c100.h"\nint main(void){\n'
                      'c100_record_Sample a={0};return c100_data_choose(-1,a,0,0,0,&a);}\n')
    link(caller, exe, api, standard="c11")
    for i, (old, new) in enumerate([("u8 label", "i8 label"), ("u8 label", "u8 other"),
                                     ("slice<Sample>", "slice_mut<Sample>")]):
        changed = tmp / f"stale{i}"
        src.write_text(DATA.replace(old, new))
        build(src, changed, "--export", "choose")
        p = link(caller, exe, changed, standard="c11", status=1)
        assert "c100abi2_data_6_choose_" in p.stderr, p.stderr


def generic_exports(tmp):
    """The export list filters ABI entries, never checking of concrete uses."""
    src = tmp / "templates.c100"
    identity = "pub T identity<T>(T value){return value;}"
    spare = "T spare<T>(T value){return value;}"
    next_fn = "pub i32 next(i32 n){return identity::<i32>(n)+1;}"
    module = "module templ;"
    src.write_text(module + identity + spare + next_fn)
    api = tmp / "template API"
    build(src, api, "--export", "next")
    names = run("nm", "-D", "--defined-only", api / "libc100.so").stdout.splitlines()
    assert [line.split()[-1] for line in names] == ["c100abi1_templ_next_ii"]
    header = (api / "c100.h").read_bytes()
    assert b"identity" not in header and b"spare" not in header
    caller = tmp / "templates.c"
    caller.write_text("""#include <c100.h>
#include <assert.h>
int main(void) {
    int32_t value = 17;
    assert(c100_templ_next(INT32_MAX,&value) == 1 && value == 17);
    assert(c100_templ_next(41,&value) == 0 && value == 42);
    return 0;
}
""")
    exe = tmp / "generic-caller"
    link(caller, exe, api)
    run(exe)
    # A private unused declaration cannot change the default export set.
    plain = "pub i32 next(i32 n){return n+1;}"
    src.write_text(module + spare + plain)
    default = tmp / "private template"
    build(src, default)
    assert (default / "c100.h").read_bytes() == header

    refused = tmp / "rejected template"
    for expected, text, exports in [
        ("E0400", identity + plain, []),
        ("E0400", identity + next_fn, []),
        ("E0301", identity + plain, ["identity"]),
        ("E0301", identity + next_fn, ["next", "identity"]),
        ("E0100", spare.replace("return value;", "return value+;") + plain, ["next"]),
        ("E0100", identity.replace("){", ") #requires(value > ){") + plain, ["next"]),
        ("E0400", identity.replace("return value;", "return true;") + plain +
         "i32 hidden(){return identity::<i32>(42);}", ["next"]),
        ("E0400", identity + next_fn.replace("<i32>(n)", "<i32>(false)"), ["next"]),
        ("E0701", spare.replace("return value;", "#prove(false);return value;") + plain +
         "i32 hidden(){return spare::<i32>(42);}", ["next"]),
    ]:
        src.write_text(module + text)
        args = [word for name in exports for word in ("--export", name)]
        err = build(src, refused, *args, status=1)
        assert expected in err.stderr and not refused.exists(), (text, exports, err.stderr)


def compatibility(tmp):
    generic_exports(tmp)
    src = tmp / "select.c100"
    src.write_text("""module select;
pub u64 id(u64 x){return x;}
pub i32 next(i32 x){return x+1;}
pub i32 unsupported(i32* x){return *x;}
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
    (tmp / "recordlib.c100").write_text("module recordlib; pub struct Data{u8 x;};")
    rejected = [
        ("E0400", "import recordlib;pub usize f(slice<recordlib.Data> x){return x.len;}"),
        ("E0301", "i32 hidden(){return 42;}"),
        ("E0400", "pub i32 f(i32* x){return *x;}"),
        ("E0400", "enum Kind{A};pub usize f(slice<Kind> x){return x.len;}"),
        ("E0400", "struct Private{i32 x;};pub Private f(Private x){return x;}"),
        ("E0400", "pub struct Empty{};pub Empty f(Empty x){return x;}"),
        ("E0400", "pub struct A{i32 x;};pub struct B{A x;};pub usize f(slice<B> x){return x.len;}"),
        ("E0400", "pub struct Huge{" + "".join(f"i32 a{i};" for i in range(65))
         + "};pub Huge f(Huge x){return x;}"),
        ("E0400", "pub struct Long{" + "".join(f"i32 {'x'*100}{i};" for i in range(64))
         + "};pub Long f(Long x){return x;}"),
        ("E0600", "pub #effects(external_write) void f(slice<u8> x){}"),
        ("E0600", "pub #effects(alloc) void f(slice_mut<u8> x){}"),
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
        extended(tmp)
        compatibility(tmp)
        rejection(tmp)
        policies(tmp)
        publication(tmp)
    print("C99/C11 calls, records, floats, transactional views, opt 0/2, typed exports, isolation, trap recovery and atomic publication passed")
