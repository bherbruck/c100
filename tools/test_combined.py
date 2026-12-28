"""Issue #4 differential checks. Add --arm for cross objects or --qemu to run them."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CLANG = os.environ.get("C100_CLANG", "clang")
ARM = "aarch64-linux-gnu"
sys.path.insert(0, str(ROOT / "bench"))
from combined import split_program


# A wide mixed caller writes every output byte before taking a cold branch.
# Its subview call must update the parent's buffer. An alternate version
# also passes a local address across the call, requiring a safe fallback.
PROBE = """module wide;
i32 walk(i32 n, slice_mut<u8> state) {
    i32 count = 0;
    while (count < n) { count = count + 1; }
    u8 saved = cast<u8>(count % 251);
    state[0] = saved;
    if (count == 0) { return 0; }
    i32 child = walk(count-1,state);
    #check(child+1 == count);
    #check(state[0] == cast<u8>(child % 251));
    state[0] = saved;
    return count;
}
i32 update(slice_mut<u8> part, i32 code)
    #requires(code != 4) #ensures(result != 5) {
    part[0] = 99;
    return code;
}
i32 transform_main(slice<u8> data, slice_mut<u8> buf) {
    i32 tag = cast<i32>(data[0]);
    i32 total = 0;
    usize i = 0;
    while (i < buf.len) #invariant(tag != 8 || i == 0) {
        total = total + cast<i32>(buf[i]);
        buf[i] = 17;
        i = i + 1;
    }
    if (tag == 1) { return total + 2147483647; }
    if (tag == 2) { return total / (tag - 2); }
    #check(tag != 3);
    if (tag == 6) { buf[buf.len] = cast<u8>(total / 0); }
    if (tag == 9) { return cast<i32>(cast<u8>(total + 256)); }
    if (tag == 11) { return walk(510 + cast<i32>(data[1]),buf); }
    if (tag == 12) { return -7; }
    i32 v = update(view_mut(buf,1,buf.len),tag);
    return total + v + cast<i32>(buf[1]);
}
"""
ESCAPE = (PROBE.replace("i32 code)", "i32 code, mut i32* sum)")
          .replace("part[0] = 99;", "part[0] = 99; *sum = *sum + 7;")
          .replace("buf.len),tag)", "buf.len),tag,&mut total)"))

# The production ABI deliberately returns only a trap code. On Linux x86-64
# observe the span passed to the real runtime through ELF interposition,
# then forward unchanged. The AArch64 runner is static and needs no libc.
HARNESS = r"""
#include "runtime/core.h"
#ifdef __aarch64__
__asm__(".global _start\n_start: bl test_runner\n mov x8,#93\n svc #0\n");
#else
#include <dlfcn.h>
#include <stdio.h>
static uint64_t first, last;
void rt_fail(void *machine, int trap, uint64_t start, uint64_t end) {
    first=start; last=end;
    typedef void (*fail)(void *,int,uint64_t,uint64_t);
    ((fail)dlsym(RTLD_NEXT,"rt_fail"))(machine,trap,start,end);
}
int test_runner(void);
int main(void) {
    int line=test_runner();
    if (line) fprintf(stderr,"failed line %d, observed span [%lu,%lu)\n",line,first,last);
    return line;
}
#endif
#define CHECK(x) do { if (!(x)) return __LINE__; } while (0)
#define CELLS 120000
static uint64_t scratch[CELLS+2];
static uint8_t data[100002], saved[100002], initial[100002], buf[100002], expected[100002];

static int check(size_t n,size_t m,size_t cells,int trap,int value,
                 uint64_t start,uint64_t end) {
    if (cells>CELLS || n>100000 || m>100000) return 0;
    int32_t result[3]={123,-456,789};
    scratch[0]=scratch[cells+1]=UINT64_MAX;
    for(size_t i=0;i<n+2;++i) saved[i]=data[i];
    for(size_t i=0;i<m+2;++i) buf[i]=initial[i];
#ifndef __aarch64__
    first=last=0;
#endif
    int code=c100_transform(scratch+1,cells,n?data+1:NULL,n,m?buf+1:NULL,m,result+1);
    if(code!=trap || result[1]!=(trap?-456:value) || result[0]!=123 || result[2]!=789) return 0;
    if(scratch[0]!=UINT64_MAX || scratch[cells+1]!=UINT64_MAX) return 0;
    for(size_t i=0;i<n+2;++i) if(data[i]!=saved[i]) return 0;
    for(size_t i=0;i<m+2;++i) if(buf[i]!=(trap?initial[i]:expected[i])) return 0;
#ifndef __aarch64__
    if(end && (first!=start || last!=end)) return 0;
#endif
    return 1;
}
"""

KERNELS = r"""
int run(const uint8_t *,size_t,uint8_t *,size_t);
static int kernel(int tag,unsigned arg,size_t n,size_t m,int random_buf) {
    uint32_t state=42;
    for(size_t i=1;i<=n;++i) {
        state=state*1664525u+1013904223u;
        data[i]=state>>24;
    }
    data[1]=tag; data[2]=arg;
    initial[0]=expected[0]=0xaa;
    initial[m+1]=expected[m+1]=0x55;
    for(size_t i=1;i<=m;++i) {
        state=state*1664525u+1013904223u;
        expected[i]=initial[i]=random_buf ? state>>24 : 0;
    }
    int value=run(data+1,n,expected+1,m);
    size_t cells=n+m+ENTRY+children[tag];
    if(tag==1) cells+=(arg?arg:1)*FIB;
    return check(n,m,cells-1,7,0,0,0) && check(n,m,cells,0,value,0,0);
}
int test_runner(void) {
    CHECK(kernel(1,28,2,0,0));
    CHECK(kernel(2,100,2,100000,0));
    CHECK(kernel(3,100,2,2048,1));
    CHECK(kernel(4,100,100000,0,0));
    CHECK(kernel(5,100,2,0,0));
    CHECK(kernel(6,96,2+96*96,0,0));
    for(size_t n=1;n<=35;++n) {
        CHECK(kernel(1,n%12,2,17,1));
        CHECK(kernel(2,0,2,n,n%2));
        CHECK(kernel(3,0,2,n,1));
        CHECK(kernel(4,255,n,n,1));
        CHECK(kernel(6,n%5,2+(n%5)*(n%5),n,1));
    }
    CHECK(kernel(0,0,1,3,1));
    CHECK(kernel(5,0,2,0,0));
    CHECK(kernel(2,0,2,0,0));
    CHECK(check(0,4,CELLS,6,0,EMPTY));
    data[1]=1; CHECK(check(1,4,CELLS,6,0,FIB_ARG));
    data[1]=3; CHECK(check(1,0,CELLS,6,0,MEDIAN));
    data[1]=6; data[2]=2; CHECK(check(4,7,CELLS,6,0,MATRIX));
    return 0;
}
"""

TRAPS = r"""
int test_runner(void) {
    initial[1]=1; initial[2]=2; initial[3]=3;
    expected[1]=expected[2]=expected[3]=17;
    size_t base=ENTRY+2+3;
    data[1]=1; CHECK(check(2,3,base,1,0,ADD));
    data[1]=2; CHECK(check(2,3,base,2,0,DIV));
    data[1]=3; CHECK(check(2,3,base,3,0,GUARD));
    data[1]=4; CHECK(check(2,3,base+UPDATE,4,0,PRE));
    data[1]=5; CHECK(check(2,3,base+UPDATE,5,0,POST));
    data[1]=6; CHECK(check(2,3,base,6,0,INDEX));
    data[1]=8; CHECK(check(2,3,base,8,0,INVARIANT));
    data[1]=9; CHECK(check(2,3,base,9,0,CAST));
    data[1]=11;
    size_t limit=base+511*WALK;
    expected[1]=510%251;
    data[2]=0; CHECK(check(2,3,limit,0,510,0,0));
    expected[1]=17;
    data[2]=1; CHECK(check(2,3,limit-1,7,0,0,0));
    CHECK(check(2,3,limit,11,0,0,0)); /* depth wins at a tie */
    CHECK(check(2,3,CELLS,11,0,0,0));
    data[1]=12; CHECK(check(2,3,base,0,-7,0,0));
    data[1]=0; expected[2]=99;
    CHECK(check(2,3,base+UPDATE-1,7,0,0,0));
    CHECK(check(2,3,base+UPDATE,0,SUM,0,0));
    /* Reject partial input and output overlap before staging any writes. */
    int32_t result=-1;
    uint8_t before=data[2];
    CHECK(c100_transform(scratch,CELLS,data+1,2,data+2,3,&result)==7);
    CHECK(result==-1 && data[1]==0 && data[2]==before);
    return 0;
}
"""


def run(*cmd):
    p = subprocess.run(cmd, capture_output=True, cwd=ROOT, timeout=60)
    assert p.returncode == 0, (cmd, p.returncode, p.stdout[:250], p.stderr[:700])
    return p.stdout


def harness(cc, path, probe):
    text = path.read_text()
    ir = run(cc, "ir", path).decode()
    cells = {name: int(count)+1 for name, count in re.findall(r"^fn \d+ (\S+) slots=(\d+)", ir, re.M)}
    extra = f"#define ENTRY {cells['transform_main']}\n"
    if probe:
        extra += (f"#define WALK {cells['walk']}\n#define UPDATE {cells['update']}\n"
                  f"#define SUM {112 if text == ESCAPE else 105}\n")
        spans = dict(ADD="total + 2147483647", DIV="total / (tag - 2)", GUARD="#check(tag != 3);",
                     PRE="#requires(code != 4)", POST="#ensures(result != 5)", INDEX="buf[buf.len]",
                     CAST="cast<u8>(total + 256)", INVARIANT="#invariant(tag != 8 || i == 0)")
    else:
        # The same loops are either inline or entered through task2..6.
        # One extra cell on every active frame saves its scratch position.
        children = [cells.get(f"task{i}", 0) for i in range(7)]
        extra += (f"#define FIB {cells['fib']}\n"
                  f"static const int children[]={{ {','.join(map(str,children))} }};\n")
        spans = dict(EMPTY="data[0]", FIB_ARG="data[1]", MEDIAN="buf[buf.len / 2]",
                     MATRIX="data[2 + t * dim + col]")
    for name, expr in spans.items():
        start = text.index(expr, text.index("i32 transform_main") if name == "FIB_ARG" else 0)
        extra += f"#define {name} {start},{start+len(expr)}\n"
    return HARNESS + extra + (TRAPS if probe else KERNELS)


def exercise(tmp, args, name, text, probe):
    path, driver = tmp / f"{name}.c100", tmp / f"{name}.c"
    path.write_text(text)
    driver.write_text(harness(args.cc, path, probe))
    sources = [driver] if probe else [driver, ROOT / "bench/combined.c"]
    targets = (False, True) if args.arm or args.qemu else (False,)
    for opt in ("0", "2"):
        for arm in targets:
            target = ARM if arm else "x86_64-pc-linux-gnu"
            obj, exe = tmp / "unit.o", tmp / f"{name}-{target}-O{opt}"
            run(args.cc, "build", path, "--freestanding", "--target", target, "--opt", opt, "-o", obj)
            assert obj.read_bytes()[18:20] == (183 if arm else 62).to_bytes(2, "little")
            undefined = run("nm", "-u", obj)
            assert not undefined.strip(), (name, opt, target, undefined)
            if arm:
                if args.qemu:
                    run(CLANG, "--target="+ARM, "-fuse-ld=lld", "-static", "-ffreestanding",
                        "-nostdlib", "-fno-stack-protector", "-O2", "-I", ROOT, *sources, obj, "-o", exe)
                    run(os.environ.get("QEMU_AARCH64", "qemu-aarch64"), exe)
            else:
                lib = tmp / "unit.so"
                run(CLANG, "-shared", obj, "-o", lib)
                run(CLANG, "-O2", "-rdynamic", "-I", ROOT, *sources, lib, "-ldl", "-o", exe)
                run(exe)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cc", nargs="?", type=lambda s: Path(s).resolve(), default=ROOT / "build/c100")
    parser.add_argument("--arm", action="store_true")
    parser.add_argument("--qemu", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="combined frames ") as directory:
        tmp = Path(directory)
        source = (ROOT / "bench/combined.c100").read_text()
        exercise(tmp, args, "combined", source, False)
        exercise(tmp, args, "split", split_program(source), False)
        exercise(tmp, args, "mixed", PROBE, True)
        exercise(tmp, args, "escaped", ESCAPE, True)
    print("Combined and split results, x86 spans, scratch, depth, alias and rollback checks passed")
    if args.arm or args.qemu:
        print("AArch64 object checks passed" + (" with QEMU execution" if args.qemu else ""))
