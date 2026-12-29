"""Isolate frame width, operation count and a disjoint call in packed transforms."""
from pathlib import Path
import argparse
import os
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CLANG = os.environ.get("C100_CLANG", "clang")

# Preserve the real loop IR. Insert true guards and unused cells to change
# each dimension independently. The optional call runs only for empty input.
SOURCE = """
module boundary;
i32 transform_main(slice<u8> data, slice_mut<u8> buf) {
    i32 total = 0;
    usize i = 0;
    while (i < data.len) { total = total + cast<i32>(data[i]); i = i + 1; }
    return total;
}
"""
PROBE = r"""
#include "bootstrap/ir.c"
#include <assert.h>
#include <stdlib.h>
#ifndef BASELINE
static size_t attempts, deny;
static void *test_alloc(size_t count, size_t size) {
    return ++attempts==deny ? NULL : calloc(count,size);
}
#define calloc test_alloc
#endif
#include "bootstrap/llvm.c"
#undef calloc
static Source src;
#ifdef BASELINE
#define RANGE {&src,0,0}
#else
#define RANGE {0,0}
#endif
static Ins body[] = { INPUT };
static Ins code[4097];
static unsigned n;
static void put(Op op, unsigned d, unsigned a, unsigned b, uint64_t imm) {
    code[n++]=(Ins){op,d,a,b,imm,RANGE};
}
int main(int argc, char **argv) {
    assert(argc==4);
    unsigned slots=atoi(argv[1]), ops=atoi(argv[2]), call=atoi(argv[3]);
    Type byte={.kind=TY_INT,.bits=8}, slice={.kind=TY_SLICE,.elem=&byte};
    Type val={.kind=TY_INT,.bits=32,.is_signed=true}, fn={.kind=TY_FN,.elem=&val};
    Node out={.type=&slice}, data={.type=&slice,.next=&out};
#ifdef BASELINE
    Node entry={.type=&fn,.kind=N_FUNC,.params=&data};
#else
    NodeExtra meta={.params=&data};
    Node entry={.type=&fn,.kind=N_FUNC,.extra=&meta};
#endif
    Node helper={.type=&fn,.kind=N_FUNC};
    /* The empty-input call reaches an acyclic helper. A jump bypasses
       the only definition of its scalar and the next read needs zero. */
    Ins extra[]={{K_JUMP,0,0,0,2,RANGE}, {K_CONST,2,0,0,1,RANGE},
                 {K_GUARD,0,2,1,CHECK,RANGE}, {K_CONST,1,0,0,42,RANGE},
                 {K_RET,0,1,0,1,RANGE}};
    Function h={.decl=&helper,.name="empty",.id=2,.input=1,.result=1,.slots=3,.count=5,
                .origin={&src,0,0},.code=extra};
    Function f={.decl=&entry,.name="transform_main",.id=1,.input=5,.result=1,.slots=slots,
                .count=ops,.origin={&src,0,0},.code=code,.next=&h};
    Function *table[]={NULL,&f,&h};
    f.table=h.table=table;
    Program p={.entry=&f,.first=&f,.last=&h,.count=2};
    unsigned count=sizeof body/sizeof *body;
    assert(slots>=40 && ops>=count+8 && ops<=4097);
    unsigned first=ops-count;
    if (slots==256) {
        /* Make 120 values live across a jump. These and the five inputs,
           total and index fill 127 unique cells. The slice starts in the
           final private cell and its length must stay in scratch. */
        for (unsigned i=40;i<160;i++) put(K_CONST,i,0,0,1);
        put(K_COPY,160,1,0,2);
        put(K_JUMP,0,0,0,n+1);
        for (unsigned i=40;i<160;i++) put(K_GUARD,0,i,0,CHECK);
    }
    if (slots==257 || slots==258) {
        /* Force 16 or 17 permanent spills. Skip all definitions at run
           time, then require the initial zero in every slot. */
        unsigned end=40+137+(slots-257);
        put(K_JUMP,0,0,0,1+(end-40));
        for (unsigned i=40;i<end;i++) put(K_CONST,i,0,0,1);
        for (unsigned i=40;i<end;i++) put(K_GUARD,0,i,1,CHECK);
    }
    put(K_CONST,35,0,0,1);
    while (n<first-(call ? 6 : 0)) put(K_GUARD,0,35,0,CHECK);
    if (call) {
        put(K_BRANCH,0,2,0,n+2);
        put(K_JUMP,0,0,0,first);
        put(K_CONST,36,0,0,2);
        put(K_CONST,37,0,0,0);
        put(K_CALL,38,36,37,1);
        put(K_RET,0,38,0,1);
    }
    assert(n==first);
    for (unsigned i=0;i<count;++i) {
        Ins x=body[i];
        if (slots==256 && x.op==K_ADDR && x.a==1) x.a=160;
        if (x.op==K_JUMP || x.op==K_BRANCH) x.imm+=first;
        code[n++]=x;
    }
    for (unsigned i=0;i<ops;++i) assert(valid(&f,code[i]));
#ifdef BASELINE
    assert(packed_program(&p)==(slots<=1024 && ops<=4096));
#else
    bool *reachable=packed_program(&p);
    assert(reachable && reachable[1] && reachable[2]==(call!=0));
    /* A different table, alias slot or changed order cannot justify a
       single-layout entry even when its helper appears unused. */
    table[2]=&f;
    assert(!packed_program(&p));
    table[2]=&h;
    h.table=NULL;
    assert(!packed_program(&p));
    h.table=table;
    h.id=1;
    assert(!packed_program(&p));
    h.id=2;
#endif
#ifndef BASELINE
    if (slots==129 || (ops==64 && call)) {
        /* Every optional allocation must fail back to a consistent
           ordinary module before the driver chooses the runtime ABI. */
        FILE *sink=tmpfile();
        assert(sink);
        attempts=0;
        assert(module(&p,sink,false,false,true,NULL,"x86_64-pc-linux-gnu",true));
        size_t total=attempts;
        assert(total>0);
        for (deny=1;deny<=total;deny++) {
            attempts=0;
            assert(!module(&p,sink,false,false,true,NULL,"x86_64-pc-linux-gnu",true));
        }
        deny=0;
        assert(!fclose(sink));
    }
    if (slots==256) {
        Leaf leaf;
        Promotion w={0};
        assert(prepare_promotion(&w,&p,reachable));
        assert(compact_frame(&leaf,&f,&w)==128);
        assert(w.map[160]==128 && !w.map[161]);
        release_promotion(&w);
    }
    free(reachable);
#endif
    module(&p,stdout,false,false,true,NULL,"x86_64-pc-linux-gnu",true);
    return 0;
}
"""
HOST = r"""
#include "runtime/core.h"
#include <assert.h>
#include <stdlib.h>
int main(int argc, char **argv) {
    uint64_t mem[2048];
    uint8_t data[257], output=91;
    for(unsigned i=0;i<257;i++) data[i]=(uint8_t)i;
    int32_t answer=-1;
    size_t need=atoi(argv[1])+257+1+1;
    assert(c100_transform(mem,need-1,data,257,&output,1,&answer)==7);
    assert(answer==-1 && output==91);
    for(unsigned i=0;i<2048;++i) mem[i]=1;
    assert(c100_transform(mem,need,data,257,&output,1,&answer)==0);
    assert(answer==32640 && output==91);
    for(unsigned i=0;i<2048;++i) mem[i]=1;
    assert(c100_transform(mem,need,NULL,0,&output,1,&answer)==0);
    assert(answer==(atoi(argv[2]) ? 42 : 0) && output==91);
    return 0;
}
"""


def run(*cmd):
    p = subprocess.run(cmd, capture_output=True, timeout=45)
    assert p.returncode == 0, (cmd, p.returncode, p.stderr[:800])
    return p.stdout.decode()


def boundary(tmp, cc, tree, baseline):
    src = tmp / "sum.c100"
    src.write_text(SOURCE)
    ir = run(cc, "ir", src)
    assert "slots=35 input=5 result=1" in ir, ir
    entries = []
    for line in ir.splitlines()[1:]:
        _, op, d, a, b, imm, _ = line.split()
        entries.append(f"{{K_{op.upper()},{d},{a},{b},{imm},RANGE}},")
    probe, host, exe = tmp/"probe.c", tmp/"host.c", tmp/"probe"
    probe.write_text(("#define BASELINE\n" if baseline else "") + PROBE.replace(" INPUT ", "\n".join(entries)))
    host.write_text(HOST)
    run(CLANG, "-std=c99", "-DC100_INTERPRETER", "-ffunction-sections",
        "-Wl,--gc-sections", "-I", tree, probe, "-o", exe)
    shapes = [(127, 64, 0), (128, 64, 0), (129, 64, 0),
              (64, 511, 0), (64, 512, 0), (64, 513, 0),
              (64, 64, 0), (64, 64, 1), (1024, 4096, 1), (256, 384, 0),
              (1025, 64, 0), (64, 4097, 0)]
    if not baseline:
        shapes.extend([(257, 384, 0), (258, 384, 0)])
    for cells, ops, call in shapes:
        tag = f"{cells}-{ops}-{call}"
        ll, asm, binary = (tmp/(tag+ext) for ext in (".ll", ".s", ".out"))
        text = run(exe, str(cells), str(ops), str(call))
        ll.write_text(text)
        whole = cells <= 128 and ops <= 512 and not call
        packed = not baseline or (cells <= 1024 and ops <= 4096)
        if not baseline:
            decision = next(x for x in text.splitlines() if "; frame=" in x)
            mode = "leaf" if whole else "compact"
            assert f"frame={mode} " in decision, decision
            reason = "accepted" if whole else "cells" if cells > 128 else "ops" if ops > 512 else "loop-call"
            assert f"whole={reason} " in decision, decision
            private = int(re.search(r"private=(\d+)", decision)[1])
            assert 0 < private <= 128
        assert ("load <16 x i8>" in text) == (whole or not baseline)
        reserve = "rt_enter" if baseline or cells == 258 else "c100_reserve"
        if cells == 257:
            assert "; scratch-clear=16" in text, text.split("; scratch-clear=")[-1][:50]
        assert f"@{reserve}(ptr %m, i32 {cells}," in text
        if not baseline:
            if call:
                assert "@c100_reserve(ptr %m, i32 3," in text
                assert "; scratch-clear=1\n" in text
                assert "[ptr null, ptr @f1, ptr @f2]" in text
            else:
                assert "define internal void @f2" not in text
                assert "[ptr null, ptr @f1, ptr null]" in text
                assert "; f2 omitted: unreachable from transform_main" in text
        run(CLANG, "-O2", "-S", ll, "-o", asm)
        flags = ["-DC100_CORE_PACKED"] if packed else []
        run(CLANG, "-O2", *flags, "-DC100_CORE_TRANSFORM",
            "-I", tree, host, ll, tree/"runtime/core.c", "-o", binary)
        run(binary, str(cells), str(call))
        print(tag, "vector" if "load <16 x i8>" in text else "scalar",
              "assembly lines", len(asm.read_text().splitlines()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", nargs="?", type=Path, default=ROOT/"build/c100")
    parser.add_argument("--baseline", type=Path, help="compare with the 269b464 source tree")
    parser.add_argument("--save", type=Path, help="keep the generated IR and assembly")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        tmp = args.save or Path(folder)
        tmp.mkdir(exist_ok=True)
        boundary(tmp.resolve(), args.compiler.resolve(), (args.baseline or ROOT).resolve(), bool(args.baseline))
