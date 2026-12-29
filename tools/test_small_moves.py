"""Exercise cell and byte transfers in the VM and both native lowering modes."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG", "clang")

# Surface-level borrowing forbids overlapping exclusive arguments. Build
# frame instructions directly so source and destination really do alias.
# Every case starts with distinct bytes. Compare whole cells on both sides
# of the range against an independent memmove, including untouched padding.
PROBE = r"""
#include "bootstrap/ir.c" /* exercise the production valid() checks */
#include <assert.h>
#include <stdlib.h>
#include <string.h>

enum { CELLS=22, ADDR=CELLS, TMP, OK, SLOTS };
static Ins code[16384];
static Source src;
static NodeExtra metadata;
static Node decl = {.extra=&metadata};
static Type closure = {.kind=TY_FN, .decl=&decl, .representation=CALL_CLOSURE};
static Function f = {.id=1, .decl=&decl, .slots=SLOTS, .input=1, .result=1, .code=code};

static void ins(Op op, unsigned d, unsigned a, unsigned b, uint64_t n) {
    assert(f.count < sizeof code / sizeof *code);
    Ins x = {.op=op,.dst=d,.a=a,.b=b,.imm=n,.span={&src,0,0}};
    assert(valid(&f,x));
    code[f.count++] = x;
}

static void test(Op op, int delta, unsigned bytes) {
    uint64_t model[CELLS];
    unsigned char *p = (unsigned char *)model;
    for (unsigned i=0;i<sizeof model;i++) p[i]=(unsigned char)(i+1);
    for (unsigned i=0;i<CELLS;i++) ins(K_CONST,i,0,0,model[i]);

    /* The aligned endpoint starts at cell two. The other endpoint
       differs by a whole cell, a single byte, or nothing at all.
       Pack/unpack use disjoint storage and a three-byte field offset. */
    int local=16, remote=local+delta;
    if (op==K_COPY) {
        ins(op,remote/8,local/8,0,bytes/8);
    } else {
        if (op==K_PACK || op==K_UNPACK) remote=96;
        ins(K_ADDR,ADDR,0,0,0);
        ins(K_CONST,TMP,0,0,remote);
        ins(K_OP,ADDR,ADDR,TMP,(ADD<<16)|64);
        if (op==K_STORE) ins(op,ADDR,local/8,0,bytes/8);
        if (op==K_LOAD) ins(op,local/8,ADDR,0,bytes/8);
        if (op==K_PACK || op==K_UNPACK) ins(op,local/8,ADDR,3,bytes);
    }
    if (op==K_PACK) local+=3;
    if (op==K_UNPACK) remote+=3;
    if (op==K_COPY || op==K_STORE) memmove(p+remote,p+local,bytes);
    else memmove(p+local,p+remote,bytes);
    for (unsigned i=0;i<CELLS;i++) {
        ins(K_CONST,TMP,0,0,model[i]);
        ins(K_OP,OK,i,TMP,(EQ<<16)|64);
        ins(K_GUARD,0,OK,0,CHECK);
    }
}

int main(void) {
    f.origin.source=&src;
    decl.type=&closure;
    metadata.detail.closure.bytes=80;
    for (unsigned n=0;n<=9;n++) {
        for (int d=-1;d<=1;d++) {
            test(K_COPY,d*8,n*8);
            test(K_LOAD,d,n*8);
            test(K_STORE,d,n*8);
        }
        /* Field copies require a positive byte count. */
        if (n) { test(K_PACK,0,n*8); test(K_UNPACK,0,n*8); }
    }
    unsigned fields[]={1,2,3,4,7,9,17,33,41,65};
    for (unsigned i=0;i<sizeof fields / sizeof *fields;i++) {
        test(K_PACK,0,fields[i]);
        test(K_UNPACK,0,fields[i]);
    }
    ins(K_CONST,TMP,0,0,42);
    ins(K_RET,0,TMP,0,1);
    metadata.codegen=&f;
    Context c={0};
    Outcome out=evaluate(&c,&decl,NULL,100000);
    assert(!out.trap && out.value==42);
    Program program={.first=&f,.last=&f,.entry=&f,.count=1};
    emit_llvm(&program,stdout,false,false,true,NULL);
    return 0;
}
"""

CALLER = r"""
#include "runtime/core.h"
int main(void) {
    static uint64_t scratch[65536];
    int32_t value=-7;
    int trap=c100_run(scratch,65536,NULL,0,&value);
    if (trap != TRAP || value != (TRAP ? -7 : VALUE)) return 1;
    return 0;
}
"""


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=60)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:300], p.stderr[:800])
    return p


def overlap(tmp):
    src = tmp / "probe.c"
    src.write_text(PROBE)
    probe, ir = tmp / "probe", tmp / "moves.ll"
    run(CLANG, "-std=c99", "-DC100_INTERPRETER", "-ffunction-sections",
        "-Wl,--gc-sections", "-I", ROOT, src,
        "bootstrap/llvm.c", "bootstrap/interp.c", "runtime/trap.c", "runtime/task.c", "-lm",
        "-o", probe)
    ir.write_bytes(run(probe).stdout)
    src.write_text(CALLER)
    for level in ("-O0", "-O2"):
        run(CLANG, "-I", ROOT, level, "-DTRAP=0", "-DVALUE=42",
            src, ir, "runtime/core.c", "-o", probe)
        run(probe)


def aggregates():
    widths = (1, 2, 3, 4, 5, 6, 7, 8, 9, 17)
    yield "module transfers;"
    for n in widths:
        yield f"type Row{n}=u64[{n}];"
        yield f"Row{n} echo{n}(Row{n} x){{x=x;return x;}}"
    yield "i32 main(){"
    for n in widths:
        values = [2**64 - 1 - i * 1000000007 for i in range(n)]
        yield f"""{{Row{n} a={values};
        Row{n}[2] rows=[a,{[0] * n}];
        auto dst=view_mut(rows,0,2);
        dst[0]=dst[0];
        dst[1]=echo{n}(dst[0]);
        dst[0][0]=0;
        #check(rows[0][0]==0 && a[0]=={values[0]});"""
        for i, v in enumerate(values):
            yield f"#check(rows[1][{i}]=={v});"
        yield "}"
    yield "return 42;}"


def compare(tmp, source, trap=0, value=42):
    path = tmp / "sample.c100"
    path.write_text(source)
    status = 101 if trap else value
    vm = run(CC, "run", path, status=status)
    if trap:
        assert vm.stderr.startswith(f"T{trap:04d} at [".encode()), vm
    for level in ("0", "2"):
        exe = tmp / "app"
        run(CC, "build", path, "--opt", level, "-o", exe)
        native = run(exe, status=status)
        assert (vm.stdout, vm.stderr) == (native.stdout, native.stderr), (vm, native)
        # The freestanding ABI returns a trap number and must leave the
        # caller's result unchanged on failure. It carries no source spans.
        obj, caller = tmp / "core.o", tmp / "caller.c"
        caller.write_text(CALLER)
        run(CC, "build", path, "--freestanding", "--opt", level, "-o", obj)
        run(CLANG, "-I", ROOT, f"-DTRAP={trap}", f"-DVALUE={value}", caller, obj, "-o", exe)
        run(exe)


def main():
    with tempfile.TemporaryDirectory(prefix="small moves ") as folder:
        tmp = Path(folder)
        overlap(tmp)
        compare(tmp, "\n".join(aggregates()))
        compare(tmp, (ROOT / "examples/callables.c100").read_text(), value=0)
        prefix = """
module guards;
type Row=u64[4];
Row get(Row x, bool pre, bool post) #requires(pre) #ensures(post){return x;}
i32 main(){
    Row a=[1,2,3,18446744073709551615];
    Row b=get(a,true,true);
"""
        for body, trap in (
            ("b[0]=b[3]+1;", 1),
            ("#check(b[1]==3);", 3),
            ("b=get(b,false,true);", 4),
            ("b=get(b,true,false);", 5),
            ("b[4]=b[3]+1;", 6),  # Check the destination before the trapping RHS.
        ):
            compare(tmp, prefix + body + "return 42;}", trap)
    print("Overlapping and unaligned moves, packed fields, aggregates and precise traps passed")


if __name__ == "__main__":
    main()
