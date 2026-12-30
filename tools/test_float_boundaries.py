"""Linux x86-64 FP environment differential through both public native CLIs.

Pass the stage-zero and installed c100 executables. Each compiler builds
an importing executable and an exported shared library at both opt levels.
Only test C adapters set control words. No generated IR is modified.
"""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


PROGRAM = r"""module transitions;
type Action = fn(i32) -> i32 #effects(alloc,external,block,io,clock,random,foreign);
#extern_c i32 scenario();
#extern_c i32 change(i32 n);

i32 nested(i32 n){return change(n);}
f64 alter(f64 a){
    i32 discard=nested(1);
    return a;
}

i32 post(bool early) #ensures(finite(1.0)) {
    f64 x=1.25;
    #check(x+1.0==2.25);
    if(early){
        i32 discard=nested(1);
        return 7;
    }
    #check(x>1.0);
    return 7;
}

i32 branch(i32 n) {
    f64 x=2.0;
    if(n==1){ x=x*2.5; }
    else { i32 discard=nested(1); }
    if(n==2){return 7;}
    if(n==3){#check(false);}
    #check(x+2.0>=4.0);
    return 7;
}

i32 cross(Action f, bool skip) {
    f32 y=2.0;
    y=y+0.5;
    i32 i=0;
    while(i<3) {
        i=i+1;
        if(i==2) {
            i32 ignored=f(1);
            if(skip){break;}
            continue;
        }
        y=y*3.0;
    }
    return 7;
}

i32 backedge(){
    f64 a=0.5;
    i32 i=0;
    while(i<3){
        if(i==1){i32 discard=nested(1);}
        a=a+0.5;
        i=i+1;
    }
    return 7;
}

i32 operand(){
    f64 b=1.0;
    b=b+1.0;
    b=b*alter(b);
    return 7;
}

i32 cold(bool early){
    i32 discard=nested(1);
    f32 w=0.5;
    if(early){w=w+0.75;}
    w=w*4.0;
    return 7;
}

i32 prefix(bool skip){
    i32 i=nested(1);
    f32 sum=0.0;
    while(i<4 && !skip){
        sum=sum+cast<f32>(i);
        i=i+1;
    }
    return 7;
}

bool again(i32 i){
    if(i==1){i32 ignored=change(1);}
    return i<2;
}

i32 guard_call(){
    i32 i=0;
    while(again(i)){
        f64 y=cast<f64>(i);
        i=i+1;
    }
    return 7;
}

i32 after_probe(bool stop){
    i32 i=0;
    while(i<2){
        f32 y=cast<f32>(i+1);
        if(i==0){
            i32 ignored=change(1);
            if(stop){break;}
        }
        i=i+1;
    }
    return 7;
}

i32 packed(i32 rounds){
    f32 x=f32_from_bits(2139095041);
    f64 y=f64_from_bits(18442240474082181121);
    f32 tiny=f32_from_bits(1);
    f64 zero=f64_from_bits(9223372036854775808);
    while(rounds>0){
        x=x*1.0;
        y=y/1.0;
        tiny=tiny/1.0;
        zero=zero*1.0;
        #check(f32_bits(x)==2143289344 && f64_bits(y)==9221120237041090560);
        #check(f32_bits(tiny)==1 && f64_bits(zero)==9223372036854775808);
        rounds=rounds-1;
    }
    return 7;
}

i32 delayed(i32 rounds){
    f64 x=1.0;
    while(rounds>0){
        x=x*f64_from_bits(18442240474082181121);
        rounds=rounds-1;
    }
    i32 ignored=change(1);
    #check(f64_bits(x)==9221120237041090560);
    return 7;
}

i32 main(){
    i32 n=scenario();
    if(n<=3){return branch(n);}
    if(n==4 || n==5){return cross(nested,n==5);}
    if(n==6){return backedge();}
    if(n==7){return operand();}
    if(n<=9){return post(n==8);}
    if(n<=11){return cold(n==10);}
    if(n<=13){return prefix(n==13);}
    if(n==14){return guard_call();}
    if(n<=16){return after_probe(n==16);}
    if(n==17){f64 x=cast<f64>(nested(1));return 7;}
    if(n==19){return packed(n);}
    if(n==20){return delayed(n);}
    f32 y=cast<f32>(2147483647+nested(1));
    return 7;
}
"""

ADAPTER = r"""#include <stdlib.h>
int32_t c100_import_scenario(void) { return atoi(getenv("FP_CASE")); }
int32_t c100_import_change(int32_t n) {
    unsigned mode=atoi(getenv("FP_MODE"));
    if(mode==0){ return n; }
    if(mode==1){
        unsigned word=0x077f;
        __asm__ __volatile__("fldcw %0" : : "m"(word) : "memory");
    } else {
        unsigned word=mode==2 ? 0x3f80 : mode==3 ? 0x1fbf : mode==4 ? 0x9f80 : 0x1fc0;
        __asm__ __volatile__("ldmxcsr %0" : : "m"(word) : "memory");
    }
    return n;
}
"""

LIBRARY = r"""module receipt;
f64 scale(f64 x){ return x*2.0; }
f64 repeat(f64 x,i32 steps) {
    #check(steps>=0);
    i32 i=0;
    while(i<steps){
        x=scale(x);
        i=i+1;
    }
    return x;
}
f64 forward(f64 x,i32 steps){ return repeat(x,steps); }
pub f64 chain(f64 x,i32 steps){ return forward(x,steps); }

pub f64 first(slice_mut<f64> data,i32 count) {
    data[0]=4.5;
    #check(count>=0);
    i32 k=0;
    while(k<count){
        if(k==1){data[1]=scale(data[0]);}
        k=k+1;
    }
    return data[0];
}
"""

CALLER = r"""#include "c100.h"
#include <assert.h>
#include <stdint.h>
#include <string.h>

static void probe(int count, int expected) {
    double slots[]={17.0, 42.0}, before[2], out=99.0;
    memcpy(before,slots,sizeof slots);
    assert(c100_receipt_first(slots,2,count,&out)==expected);
    if(expected){
        assert(!memcmp(slots,before,sizeof slots) && out==99.0);
    } else {
        assert(slots[0]==4.5 && slots[1]==(count>1 ? 9.0 : 42.0) && out==4.5);
    }
}

/* No host FP arithmetic or comparisons in these probes. In particular a
   skipped operation must copy the NaN payload and a trap must leave the
   original output bits intact, even after a successful call. */
#define INPUT_BITS UINT64_C(0x3ff4000000000000) /* 1.25 */
#define RESULT_BITS UINT64_C(0x4014000000000000) /* 5.0 */
#define SENTINEL UINT64_C(0x7ff80000feedbeef)
#define PAYLOAD UINT64_C(0x7ff8000000001234)
#define NEG_ZERO UINT64_C(0x8000000000000000)

static void chain(uint64_t bits, int steps, int status, uint64_t expected) {
    uint64_t actual=SENTINEL;
    double x, out;
    memcpy(&x,&bits,sizeof x);
    memcpy(&out,&actual,sizeof out);
    assert(c100_receipt_chain(x,steps,&out)==status);
    memcpy(&actual,&out,sizeof actual);
    assert(actual==expected);
}

static void changed_mode(void) {
    chain(INPUT_BITS,2,14,SENTINEL);
    chain(PAYLOAD,0,0,PAYLOAD);
    chain(INPUT_BITS,-1,3,SENTINEL);
    chain(INPUT_BITS,1,14,SENTINEL);
}

static void expect_mxcsr(unsigned value) {
    unsigned current;
    __asm__ __volatile__("stmxcsr %0" : "=m"(current));
    assert(((current^value)&~0x3fu)==0); /* ignore sticky status flags */
}

int main(void) {
    unsigned saved;
    __asm__ __volatile__("stmxcsr %0" : "=m"(saved));
    unsigned bad=saved|0x8000u;
    probe(2,0);
    chain(INPUT_BITS,2,0,RESULT_BITS);
    __asm__ __volatile__("ldmxcsr %0" : : "m"(bad) : "memory");
    changed_mode();
    probe(-1,3);
    probe(0,0);
    probe(1,0);
    probe(2,14);
    probe(2,14);
    expect_mxcsr(bad);
    __asm__ __volatile__("ldmxcsr %0" : : "m"(saved) : "memory");
    probe(2,0);
    chain(NEG_ZERO,2,0,NEG_ZERO);

    /* Change SSE rounding independently of flush-to-zero and x87. */
    bad=(saved&~0x6000u)|0x2000u;
    __asm__ __volatile__("ldmxcsr %0" : : "m"(bad) : "memory");
    changed_mode();
    expect_mxcsr(bad);
    __asm__ __volatile__("ldmxcsr %0" : : "m"(saved) : "memory");
    chain(INPUT_BITS,2,0,RESULT_BITS);

    /* Warm the common leaf via a different export immediately before
       changing x87 alone. The next export must start unchecked. */
    unsigned short original, down, current;
    __asm__ __volatile__("fnstcw %0" : "=m"(original));
    down=(unsigned short)((original & ~0x0c00u) | 0x0400u);
    probe(2,0);
    __asm__ __volatile__("fldcw %0" : : "m"(down) : "memory");
    changed_mode();
    probe(2,14);
    __asm__ __volatile__("fnstcw %0" : "=m"(current));
    assert(current==down);
    __asm__ __volatile__("fldcw %0" : : "m"(original) : "memory");
    chain(INPUT_BITS,2,0,RESULT_BITS);
    probe(2,0);
    return 0;
}
"""

# Expected first affected expression, independent of compiler output.
# None means no reachable FP operation after the adapter changed controls.
SITES = (
    "x+2.0",       # join after the other arm evaluated x*2.5
    None,          # only the unchanged arm ran
    None,          # early return bypasses the join
    "#check(false);",  # an earlier integer check wins
    "y*3.0",       # foreign effect via a callback and continue
    None,          # the same callback followed by break
    "a+0.5",       # first static call precedes the first FP site in a loop
    "b*alter(b)",  # the right operand changes the mode
    "finite(1.0)", # early return to a shared postcondition
    None,          # the other return leaves controls intact
    "w+0.75",      # first use in the branch
    "w*4.0",       # bypass the branch, check at the join
    "cast<f32>(i)", # first use after a nonrepeating call
    None,          # empty loop, even with invalid controls
    "cast<f64>(i)", # a call in the loop test can change the second iteration
    "cast<f32>(i+1)", # call after the probe, then back to the same cast
    None,          # break before the next iteration
    "cast<f64>(nested(1))", # the operand itself changes the environment
    "2147483647+nested(1)", # operand overflow wins over the cast guard
    None,          # signaling NaNs, smallest subnormal and negative zero
    None,          # integer observation after the foreign mode change
)


def loop_ir(folder, driver, standalone):
    source = folder / "loop.c100"
    source.write_text("""module prefix;
i32 count(){return 3;}
i32 main(){
    i32 n=count();
    f32 sum=0.0;
    while(n>0){sum=sum+cast<f32>(n);n=n-1;}
    #check(sum==6.0);
    return 0;
}
""")
    # A call before a loop cannot invalidate the bit on its backedge.
    # Probe at the cast and reload at the exit, which the empty path
    # might reach unchecked. The addition needs no intervening probe.
    ir = subprocess.check_output([driver, "emit-llvm" if standalone else "llvm", source])
    probe = b"call i1 @fpEnv()" if standalone else b"call void @rt_float_env("
    assert ir.count(b"%fpReady = alloca i1") == 1
    assert ir.count(b"load i1, ptr %fpReady") == ir.count(probe) == 2
    assert ir.index(probe) < ir.index(b"sitofp i32") < ir.index(b"fadd float") < ir.rindex(probe)
    assert b"call i64 @rt_float_cast(" not in ir
    if standalone:
        assert b"float bitcast (i32 2143289344 to float), float " in ir


def check(argv, status=0, error=b"", env=None):
    p = subprocess.run(argv, capture_output=True, timeout=90, env=env)
    assert (p.returncode, p.stdout, p.stderr) == (status, b"", error), (
        argv, env, status, error, p.returncode, p.stdout[:250], p.stderr[:500])


# Keep the only read of the reduction at the imported ABI. The C
# adapter receives a canonical NaN. An opaque later write can instead
# carry a signaling payload around a backedge without doing arithmetic.
def reduction_case(width):
    ty = f"f{width}"
    bits = f"u{width}"
    canonical = 0x7fc00000 if width == 32 else 0x7ff8000000000000
    signaling = 0xff800011 if width == 32 else 0xfff0000000000011
    negative = 1 << (width-1)
    return f"""
#extern_c {bits} inspect{width}({ty} x);
{bits} reduction{width}(i32 n,{bits} payload){{
    {ty} x=1.0;
    while(n>0){{
        x=x*{ty}_from_bits(payload);
        n=n-1;
    }}
    return inspect{width}(x);
}}
{bits} back{width}(i32 n){{
    {ty} x=1.0;
    {bits} last=0;
    while(n>0){{
        last=inspect{width}(x);
        if(n==2){{x={ty}_from_bits({signaling});}}
        else {{x=x*{ty}_from_bits({signaling});}}
        n=n-1;
    }}
    return last;
}}
{bits} twice{width}(i32 n){{
    {ty} x=1.0;
    while(n>0){{x=x*{ty}_from_bits({signaling});n=n-1;}}
    #check(inspect{width}(x)=={canonical});
    return {ty}_bits(x);
}}
{bits} borrow{width}(i32 n){{
    {ty} x=0.0;
    while(n>0){{x=x/0.0;n=n-1;}}
    auto p=&x;
    return {ty}_bits(*p);
}}
{bits} capture{width}(i32 n){{
    {ty} x=0.0;
    while(n>0){{x=x/0.0;n=n-1;}}
    auto fnc=fn[&x]()->{bits}{{return {ty}_bits(x);}};
    return fnc();
}}
i32 verify{width}(i32 n){{
    #check(reduction{width}(n,{signaling})=={canonical});
    #check(reduction{width}(n,{canonical+17})=={canonical});
    #check(reduction{width}(1,{negative})=={negative});
    #check(reduction{width}(1,1)==1);
    #check(back{width}(n)=={signaling});
    #check(twice{width}(n)=={canonical});
    #check(borrow{width}(n)=={canonical});
    #check(capture{width}(n)=={canonical});
    return 7;
}}
"""


def reduction_boundary(folder, driver, level, standalone):
    source = folder / "reduce.c100"
    executable = folder / "reduce"
    adapter = folder / "reduce.c"
    source.write_text("module reduction; #extern_c i32 scenario();\n" +
                      reduction_case(32) + reduction_case(64) + """
i32 main(){
    i32 n=scenario();
    #check(verify32(n)==7);
    return verify64(n);
}
""")
    adapter.write_text("""#include <string.h>
int32_t c100_import_scenario(void){return 3;}
uint32_t c100_import_inspect32(float x){uint32_t n;memcpy(&n,&x,sizeof(n));return n;}
uint64_t c100_import_inspect64(double x){uint64_t n;memcpy(&n,&x,sizeof(n));return n;}
""")
    if standalone and level == "0":
        project, pins = folder / "project", folder / "pins"
        project.mkdir()
        (project / "main.c100").write_bytes(source.read_bytes())
        graph = ["--project", project]
        check([driver, "lock", *graph, "--entry", "--c-imports", "-o", pins])
        for args in ([source], graph, [*graph, "--locked", pins]):
            ir = subprocess.check_output([driver, "emit-llvm", *args, "--c-imports"])
            # One observation can move packing to the ABI boundary. The
            # backedge, second read, borrow and capture restore eager stores.
            marks = [line[-1:] for line in ir.splitlines()
                     if line.startswith(b"%delay") and b" = or i1 false" in line]
            assert marks == [b"1", b"0", b"0", b"0", b"0"] * 2, marks
    check([driver, "build", source, "--opt", level, "--c-imports", adapter, "-o", executable])
    check([executable], 7)


def verify(folder, driver, level):
    source = folder / "test.c100"
    executable = folder / "test"
    adapter = folder / "boundary.c"
    library = folder / "receipt"
    source.write_text(PROGRAM)
    adapter.write_text(ADAPTER)
    build = [driver, "build", source, "--opt", level]
    check([*build, "--c-imports", adapter, "-o", executable])
    # Default, x87 rounding, MXCSR rounding, sticky flags, FTZ and DAZ.
    modes = range(6)
    for mode in modes:
        for index, site in enumerate(SITES):
            env = dict(PATH="", FP_CASE=str(index), FP_MODE=str(mode))
            if site == "#check(false);":
                trap = "T0003"
            elif site == "2147483647+nested(1)":
                trap = "T0001"
            elif site and mode in (1, 2, 4, 5):
                trap = "T0014"
            else:
                check([executable], 7, env=env)
                continue
            assert PROGRAM.count(site) == 1
            start = PROGRAM.index(site)
            diagnostic = f"{trap} at [{start},{start+len(site)})\n".encode()
            check([executable], 101, diagnostic, env)

    # Reuse one process and alternate good/bad calls. The first staged
    # write precedes all checks, the second depends on a nested FP call.
    source.write_text(LIBRARY)
    adapter.write_text(CALLER)
    check([*build, "--c-api", "-o", library])
    caller = folder / "caller"
    check([os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror",
           "-I", library, adapter, library / "libc100.so", "-o", caller])
    check([caller], env={"PATH": ""})
    print(f"{driver} O{level} passed {len(modes)*len(SITES)} FP paths and 26 export calls", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zero", type=Path)
    parser.add_argument("installed", type=Path)
    if not __debug__:
        parser.error("FP differential requires enabled assertions")
    args = parser.parse_args()
    for compiler in (args.zero, args.installed):
        for opt in ("0", "2"):
            with TemporaryDirectory() as tmp:
                if opt == "0":
                    loop_ir(Path(tmp), compiler.resolve(strict=True), compiler == args.installed)
                verify(Path(tmp), compiler.resolve(strict=True), opt)
                reduction_boundary(Path(tmp), compiler.resolve(strict=True), opt, compiler == args.installed)
