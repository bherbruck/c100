"""Check freestanding integer casts against hosted execution and the raw-cell runtime."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT/"build/c100").resolve()
CLANG = os.environ.get("C100_CLANG", "clang")
LEVELS = ("0", "2")

RUNNER = """
#include "runtime/core.h"
#include <assert.h>
int main(void) {
    static uint64_t scratch[65536];
    int32_t result = -77;
    int trap = c100_run(scratch,65536,NULL,0,&result);
    assert(trap == EXPECT && result == (trap ? -77 : 42));
    return 0;
}
"""

# Source programs cannot fabricate arbitrary upper bits. Build an IR-only
# dispatcher for each accepted encoding pair, and run the real emitter against
# the same bit patterns as runtime/cast.h. Every pair has a distinct trap span.
RAW = r"""
#include "runtime/codes.h"
static const unsigned types[] = {1,8,16,32,64,SIGNED+1,SIGNED+8,SIGNED+16,SIGNED+32,SIGNED+64};
enum { N = sizeof(types)/sizeof(types[0]), PAIRS = N*N };

#ifdef EMIT
#include "bootstrap/ir.h"
int main(void) {
    Node decl = {0};
    Function f[PAIRS+1] = {0};
    Ins code[PAIRS+1][2] = {0};
    for (unsigned i=0; i<=PAIRS; ++i) {
        f[i] = (Function){.decl=&decl,.id=i+1,.input=2,.slots=3,.result=1,
                          .code=code[i],.count=2,.next=i<PAIRS ? &f[i+1] : NULL};
        if (i == PAIRS)
            code[i][0] = (Ins){.op=K_CALL,.dst=2,.a=0,.b=0,.imm=2};
        else
            code[i][0] = (Ins){.op=K_CAST,.dst=2,.a=1,.b=types[i/N],.imm=types[i%N],
                               .span={NULL,10+i,300+i}};
        code[i][1] = (Ins){.op=K_RET,.a=2,.imm=1};
    }
    Program p = {.first=f,.entry=&f[PAIRS],.count=PAIRS+1};
    emit_llvm(&p,stdout,false,false,true,NULL);
    return 0;
}
#else
#include <assert.h>
#include <stdint.h>
#include <setjmp.h>
typedef struct { jmp_buf env; unsigned depth, pair; uint64_t frame[2][3]; } Machine;
static Machine m;
uint64_t *rt_enter(Machine *p, unsigned n, uint64_t s, uint64_t e) {
    assert(n==3 && p->depth<2);
    return p->frame[p->depth++];
}
void rt_leave(Machine *p) { assert(p->depth); --p->depth; }
void rt_fail(Machine *p, int code, uint64_t s, uint64_t e) {
    assert(code==CAST && s==10+p->pair && e==300+p->pair);
    longjmp(p->env,1);
}
#define rt_cast reference_cast
#include "runtime/cast.h"
extern void c100_core_entry(Machine *, uint64_t *, const uint64_t *);
typedef struct { uint64_t value; int trap; } Outcome;
static Outcome apply(unsigned i, uint64_t bits, int reference) {
    m.depth=0;
    m.pair=i;
    if (setjmp(m.env)) return (Outcome){0,CAST};
    uint64_t args[]={i+1,bits}, result;
    if (reference) result=reference_cast(&m,types[i/N],types[i%N],bits,10+i,300+i);
    else c100_core_entry(&m,&result,args);
    assert(!m.depth);
    return (Outcome){result,0};
}
static void check(unsigned pair, uint64_t input) {
    Outcome a=apply(pair,input,1), b=apply(pair,input,0);
    assert(a.trap==b.trap && a.value==b.value);
}
int main(void) {
    uint64_t state=3100;
    for (unsigned i=0; i<PAIRS; ++i) {
        for (unsigned j=0; j<65536; ++j) check(i,j);
        for (unsigned j=0; j<64; ++j) {
            uint64_t bit=UINT64_C(1)<<j;
            for (unsigned d=0; d<=1; ++d) {
                check(i,bit-d);
                check(i,bit+d);
                check(i,-bit-d);
                check(i,-bit+d);
            }
        }
        for (unsigned j=0; j<2048; ++j) {
            state=state*UINT64_C(6364136223846793005)+1;
            check(i,state);
            check(i,state & mask(types[i/N]));
        }
    }
    return 0;
}
#endif
"""


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=45)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:300], p.stderr[:500])
    return p


def compare(tmp, program, trap=0):
    source, exe, obj = tmp/"casts.c100", tmp/"test", tmp/"core.o"
    source.write_text("module casts;\n" + program)
    status = 101 if trap else 42
    vm = run(CC, "run", source, status=status)
    if trap:
        assert vm.stderr.startswith("T0009"), vm
    for level in LEVELS:
        run(CC, "build", source, "--opt", level, "-o", exe)
        native = run(exe, status=status)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr)
        run(CC, "build", source, "--freestanding", "--opt", level, "-o", obj)
        assert not run("nm", "-u", obj).stdout.strip()
        run(CLANG, "-std=c99", "-I.", f"-DEXPECT={trap}", tmp/"runner.c", obj, "-o", exe)
        run(exe)


def legal_pairs():
    limits = {}
    for bits in (8, 16, 32, 64):
        limits[f"i{bits}"] = (-(1 << (bits-1)), (1 << (bits-1))-1)
        limits[f"u{bits}"] = (0, (1 << bits)-1)
    limits.update(isize=limits["i64"], usize=limits["u64"])
    helpers, checks = [], []
    for src, (lo, hi) in limits.items():
        for dst, (minimum, maximum) in limits.items():
            name = f"from_{src}_to_{dst}"
            helpers.append(f"{dst} {name}({src} x){{ return cast<{dst}>(x); }}")
            for v in sorted({max(lo, minimum), min(hi, maximum), 0, 1, -1}):
                if lo <= v <= hi and minimum <= v <= maximum:
                    checks.append(f"#check({name}({v}) == {v});")
    return "\n".join(helpers + ["i32 main(){"] + checks + ["return 42; }"])


def main(tmp):
    (tmp/"runner.c").write_text(RUNNER)
    compare(tmp, legal_pairs())
    for src, value, dst in (("i64", -1, "u64"), ("u64", 1 << 63, "i64"),
                            ("i32", -129, "i8"), ("u32", 256, "u8"),
                            ("i16", 128, "i8"), ("i64", -(1 << 63), "i32")):
        compare(tmp, f"i32 main(){{ {src} x={value}; auto y=cast<{dst}>(x); return 42; }}", trap=9)
    raw, exe, ll = tmp/"raw.c", tmp/"raw", tmp/"raw.ll"
    raw.write_text(RAW)
    run(CLANG, "-std=c99", "-I.", "-DEMIT", raw, "bootstrap/llvm.c", "-o", exe)
    ll.write_text(run(exe).stdout)
    for level in LEVELS:
        run(CLANG, "-std=c99", "-I.", f"-O{level}", raw, ll, "-o", exe)
        run(exe)
    print("Integer cast matrix, trap rollback, raw-cell results and spans passed at O0 and O2")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as path:
        main(Path(path))
