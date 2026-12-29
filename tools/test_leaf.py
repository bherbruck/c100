"""Check private frame selection and semantics against the ordinary VM."""
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
CLANG = os.environ.get("C100_CLANG", "clang")

# Direct checks cover slot overlaps that the surface language cannot spell.
# Use the production IR validator before exercising the private selector.
PROBE = r"""
#include "bootstrap/ir.c"
#include "bootstrap/llvm.c"
#include <assert.h>
static Source source;
static NodeExtra metadata;
static Node decl={.extra=&metadata};
static Ins code[LEAF_OPS+1];
static Function f = {.id=1,.slots=16,.input=1,.result=1,.decl=&decl,.code=code,
                     .origin={&source,0,0}};

static void put(Op op, unsigned d, unsigned a, unsigned b, uint64_t n) {
    assert(f.count < sizeof code/sizeof *code);
    code[f.count++]=(Ins){op,d,a,b,n,{0,0}};
}

static void chosen(bool expected) {
    Leaf leaf;
    for (unsigned i=0; i<f.count; i++) assert(valid(&f,code[i]));
    assert(private_leaf(&leaf,&f)==expected);
}

static void finish_case(bool expected) {
    put(K_BRANCH,0,0,1,0);
    put(K_RET,0,15,0,1);
    chosen(expected);
    f.count=0;
}

static void fp_case(Ins x, bool selected) {
    put(K_ADDR,1,2,0,0);
    put(K_FLOAT_CAST,3,2,32,FLOATING|32);
    put(x.op,x.dst,x.a,x.b,x.imm);
    put(K_BRANCH,0,0,1,0);
    put(K_RET,0,15,0,1);
    for (unsigned i=0; i<f.count; i++) assert(valid(&f,code[i]));
    Leaf leaf;
    FloatFrame fp={.scalar_calls=true};
    assert((float_frame(&leaf,&f,&fp)!=0)==selected);
    if (selected && x.op==K_CALL) {
        assert(!fp.map[0] && !fp.map[x.dst] && fp.map[3]);
        for (unsigned i=0;i<x.imm;++i) assert(!fp.map[x.b+i]);
        fp.scalar_calls=false;
        assert(!float_frame(&leaf,&f,&fp));
    }
    chosen(false); /* Cold hosted only, never the freestanding profile. */
    f.count=0;
}

int main(void) {
    fp_case((Ins){K_CALL,7,4,8,3},true);
    fp_case((Ins){K_CALL,7,4,0,3},false);  /* address in argument window */
    fp_case((Ins){K_CALL,1,4,8,3},false);  /* overwrite address token */
    fp_case((Ins){K_CALL,7,1,8,3},false);  /* use address as a callee */
    fp_case((Ins){K_FLOAT_CAST,4,1,32,FLOATING|32},false);
    fp_case((Ins){K_FLOAT,4,3,3,(UINT64_C(3)<<32)|(FP_FUSED<<16)|32},true);
    fp_case((Ins){K_FLOAT,4,3,3,(UINT64_C(1)<<32)|(FP_FUSED<<16)|32},false);
    fp_case((Ins){K_LOAD,5,1,0,1},true);
    fp_case((Ins){K_STORE,1,5,0,1},true);
    fp_case((Ins){K_LOAD,5,1,0,2},false);
    fp_case((Ins){K_STORE,1,5,0,2},false);
    fp_case((Ins){K_LOAD,5,6,0,1},false);
    fp_case((Ins){K_COPY,4,6,0,2},false);
    fp_case((Ins){K_VIEW,4,6,8,1},false);
    /* Ranges are file-relative. The function owns the file pointer. */
    source.length=70000;
    Ins site={.op=K_CONST,.span={65537,70000}};
    assert(valid(&f,site));
    Span loc=instruction_span(&f,&site);
    assert(loc.source==&source && loc.start==65537 && loc.end==70000);
    site.span.end=70001;
    assert(!valid(&f,site));
    site.span.end=65536;
    assert(!valid(&f,site));
    source.length=0;
    /* An address must never appear inside a multi-cell read or write.
       The same addresses can safely serve as direct load/store operands. */
    for (unsigned ptr=1;ptr<=9;ptr++)
        for (unsigned n=1;n<=5;n++)
            for (unsigned start=0;start+n<=11;start++) {
                bool safe=ptr<start || ptr>=start+n;
                put(K_ADDR,ptr,11,0,0);
                put(K_COPY,11,start,0,n);
                finish_case(safe);
                put(K_ADDR,ptr,11,0,0);
                put(K_COPY,start,11,0,n);
                finish_case(safe);
                put(K_ADDR,ptr,start,0,0);
                put(K_LOAD,11,ptr,0,n);
                put(K_STORE,ptr,11,0,n);
                finish_case(safe);
            }
    Ins escapes[]={
        {K_ADDR,1,4,0,0}, {K_CONST,1,0,0,1}, {K_LOAD,0,1,0,2},
        {K_STORE,1,0,0,2}, {K_GUARD,0,1,0,CHECK}, {K_CALL,4,1,0,1},
        {K_INDEX,4,0,6,1}, {K_INDEX,4,6,1,1}, {K_VIEW,0,5,7,1},
        {K_VIEW,5,0,7,1}, {K_VIEW,5,7,0,1}, {K_OP,4,3,1,64},
        {K_CAST,4,1,64,64}, {K_OFFSET,4,1,0,1}, {K_BRANCH,0,1,1,0},
        {K_PACK,4,1,0,8}, {K_STORE,5,1,0,1}
    };
    for (unsigned i=0;i<sizeof escapes/sizeof *escapes;i++) {
        put(K_ADDR,1,5,0,0);
        Ins x=escapes[i];
        put(x.op,x.dst,x.a,x.b,x.imm);
        finish_case(false);
    }
    put(K_ADDR,1,5,0,0);
    put(K_BRANCH,0,0,1,0);
    put(K_RET,0,0,0,2);
    f.result=2;
    chosen(false);
    f.result=1;
    f.count=0;

    put(K_ADDR,0,5,0,0); /* input slot */
    finish_case(false);
    put(K_LOAD,7,1,0,1); /* use before definition */
    put(K_ADDR,1,5,0,0);
    finish_case(false);
    put(K_BRANCH,0,0,0,2); /* skip definition on one path */
    put(K_ADDR,1,5,0,0);
    put(K_LOAD,7,1,0,1);
    finish_case(false);
    put(K_ADDR,1,5,0,0);
    put(K_LOAD,7,1,0,1);
    put(K_BRANCH,0,0,0,1); /* backedge into use */
    finish_case(false);
    put(K_ADDR,1,5,0,0);
    put(K_ADDR,2,1,0,0);
    put(K_LOAD,7,2,0,1); /* address of address */
    finish_case(false);
    put(K_ADDR,1,5,0,0);
    put(K_LOAD,7,1,0,1);
    put(K_RET,0,7,0,1); /* acyclic */
    chosen(false);
    f.count=0;
    f.slots=LEAF_CELLS+1;
    finish_case(false);
    f.slots=16;
    for (unsigned i=0;i<LEAF_OPS-1;i++) put(K_CONST,5,0,0,i);
    finish_case(false);

    /* Slide four overlapping cells in each direction on every trip.
       Slot 11 is deliberately never written. Both frames must start zero. */
    for (unsigned i=2;i<=6;i++) put(K_CONST,i,0,0,(i-1)*11);
    put(K_CONST,7,0,0,3);
    put(K_CONST,8,0,0,1);
    unsigned loop=f.count;
    put(K_ADDR,1,2,0,0);
    put(K_LOAD,3,1,0,4);
    put(K_STORE,1,3,0,4);
    put(K_OP,7,7,8,(SUB<<16)|64);
    put(K_OP,10,7,11,(NE<<16)|64);
    put(K_BRANCH,0,10,1,loop);
    for (unsigned i=2;i<=6;i++) {
        put(K_CONST,12,0,0,i==6 ? 44 : (i-1)*11);
        put(K_OP,10,i,12,(EQ<<16)|64);
        put(K_GUARD,0,10,0,CHECK);
    }
    put(K_RET,0,3,0,1);
    chosen(true);
    metadata.codegen=&f;
    Context c={0};
    Outcome value=evaluate(&c,&decl,NULL,1000);
    assert(!value.trap && value.value==22);
    Program p={.first=&f,.last=&f,.entry=&f,.count=1};
    emit_llvm(&p,stdout,false,false,true,NULL);
    return 0;
}
"""

CALLER = r"""
#include "runtime/core.h"
#include <assert.h>
#include <stdlib.h>
int main(int argc, char **argv) {
    assert(argc==4);
    size_t cells=strtoul(argv[1],NULL,10);
    uint64_t *data=malloc((cells+2)*sizeof(*data));
    assert(data);
    for (size_t i=0;i<cells+2;i++) data[i]=UINT64_MAX;
    int32_t value=-123;
    int trap=c100_run(data+1,cells,NULL,0,&value);
    assert(trap==atoi(argv[2]));
    assert(value==(trap ? -123 : atoi(argv[3])));
    assert(data[0]==UINT64_MAX && data[cells+1]==UINT64_MAX);
    free(data);
    return 0;
}
"""


def run(*cmd, status=0, env=None):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, env=env, timeout=45)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:250], p.stderr[:800])
    return p


def probe(tmp):
    src, ir, exe = tmp / "probe.c", tmp / "probe.ll", tmp / "probe"
    src.write_text(PROBE)
    run(CLANG, "-std=c99", "-DC100_INTERPRETER", "-ffunction-sections",
        "-Wl,--gc-sections", "-I", ROOT, src, "bootstrap/interp.c", "runtime/trap.c",
        "runtime/task.c", "-lm", "-o", exe)
    ir.write_bytes(run(exe).stdout)
    src.write_text(CALLER)
    for opt in ("-O0", "-O2"):
        run(CLANG, "-I", ROOT, opt, src, ir, "runtime/core.c", "-o", exe)
        run(exe, "17", "0", "22")
        run(exe, "16", "7", "22")


def generated():
    rng = random.Random(723)
    for limit in (0, 1, 6, 29, 120):
        value, factor = rng.randrange(80), rng.randrange(3, 16)
        skip, end = rng.randrange(2, 5), rng.randrange(8, 50)
        source = f"""
module recurrence;
i32 main(){{
    i32 i=0;
    i32 value={value};
    while(i<{limit}) #invariant(i<={limit}) {{
        i=i+1;
        if(i%{skip}==0){{continue;}}
        if(i=={end}){{break;}}
        i32 previous=value;
        value=(previous*{factor}+i)%251;
    }}
    return value;
}}
"""
        for i in range(1, limit + 1):
            if i % skip == 0:
                continue
            if i == end:
                break
            value = (value * factor + i) % 251
        yield source, value


def capture(tmp):
    # Inspect the actual core input to Clang. A behavioral comparison
    # alone would also pass if the selector never chose any function.
    wrapper = tmp / "capture"
    wrapper.write_text(f"""#!{sys.executable}
import os, shutil, sys
for arg in sys.argv[1:]:
    if arg.endswith('.ll'):
        shutil.copyfile(arg, os.environ['LEAF_IR'])
cc = os.environ['LEAF_CLANG']
os.execvp(cc, [cc, *sys.argv[1:]])
""")
    wrapper.chmod(0o700)
    return dict(os.environ, C100_CLANG=str(wrapper), LEAF_CLANG=CLANG, LEAF_IR=str(tmp / "input.ll"))


def compare(tmp, source, selected, value=42, trap=0, recursion=None):
    path, exe, obj = tmp / "main.c100", tmp / "check", tmp / "test.o"
    path.write_text(source)
    ir = run(CC, "ir", path).stdout.decode()
    rows = re.findall(r"^fn (\d+) (\S+) slots=(\d+)", ir, re.M)
    names = {fn: name for fn, name, _ in rows}
    # Every call reserves its frame plus one saved scratch position.
    slots = {name: int(count) + 1 for _, name, count in rows}
    cells = sum(slots.values())
    if recursion is not None:
        cells += slots["walk"] * recursion
    status = 101 if trap else value
    vm = run(CC, "run", path, status=status)
    marker = f"T{trap:04d} at [".encode()
    if trap:
        assert vm.stderr.startswith(marker), vm
    else:
        assert not vm.stderr, vm
    assert b"%reserved" not in run(CC, "llvm", path).stdout
    for opt in ("0", "2"):
        run(CC, "build", path, "--opt", opt, "-o", exe)
        native = run(exe, status=status)
        assert native.stdout == vm.stdout
        # Stack entry can report a call site or the callee's declaration.
        if trap == 11:
            assert native.stderr.startswith(marker), native
        else:
            assert native.stderr == vm.stderr, (native, vm)
        run(CC, "build", path, "--freestanding", "--opt", opt, "-o", obj, env=capture(tmp))
        text = (tmp / "input.ll").read_text()
        functions = re.findall(r"define internal void @f(\d+)\([^\n]+\{\n(.*?)\n\}", text, re.S)
        assert len(functions) == len(rows), text[:600]
        actual = {names[fn] for fn, body in functions if "%frame = alloca" in body}
        assert actual == selected, (source, actual, selected)
        run(CLANG, "-I", ROOT, tmp / "caller.c", obj, "-o", exe)
        run(exe, str(cells), str(trap), str(value))
        if trap == 11:
            # At depth 513 the stack check precedes the scratch check.
            cells_before_leaf = cells - slots["leaf"]
            run(exe, str(cells_before_leaf), "11", "0")
            run(exe, str(cells_before_leaf - 1), "7", "0")
        else:
            run(exe, str(cells - 1), "7", "0")


def hosted_numerical(tmp):
    source = """module reductions;
i32 count(){return 13;}
f64 plus(f64 a, f64 b){return a+b;}
i32 main(){
    i32 n=count();
    i32 i=0;
    f64 sum=0.0;
    while(i<n){sum=plus(sum,cast<f64>(i));i=i+1;}
    #check(sum==78.0);
    return 42;
}
"""
    # Even an unused multiword callee invalidates the one-cell result bound.
    wide = "struct Pair{f64 a;f64 b;};Pair extra(){return Pair{a:0.0,b:1.0};}"
    escape = "void step(mut f64* p,f64 x){*p=*p+x;}"
    bits = """module values;
i32 main(){
    f32 x=f32_from_bits(2139095041);
    f64 y=f64_from_bits(18442240474082181121);
    f64 tiny=f64_from_bits(1);
    f32 zero=f32_from_bits(2147483648);
    i32 i=0;
    while(i<3){
        x=x*1.0;
        y=fma(y,1.0,0.0);
        tiny=tiny/1.0;
        zero=zero*1.0;
        #check(f32_bits(x)==2143289344 && f64_bits(y)==9221120237041090560);
        #check(f64_bits(tiny)==1 && f32_bits(zero)==2147483648);
        i=i+1;
    }
    return 42;
}
"""
    depth = """module depth;
i32 recurse(i32 n){
    i32 i=0;
    while(i<1){#check(cast<f32>(i)==0.0);i=i+1;}
    if(n>0){return recurse(n-1);}
    return 42;
}
i32 main(){return recurse(512);}
"""
    for text, selected, status in [
        (source, True, 42),
        (bits, True, 42),
        (source+wide, False, 42),
        (source.replace("sum=plus(sum,", "step(&mut sum,")+escape, False, 42),
        (source.replace("i=0", "i=2147483647").replace("i<n", "i>=n"), True, 101),
        (source.replace("i=i+1", "i=i+cast<i32>(1.0/0.0)"), True, 101),
        (depth, True, 101),
    ]:
        path, exe = tmp/"loop.c100", tmp/"hosted"
        path.write_text(text)
        vm = run(CC, "run", path, status=status)
        previous = None
        for opt in ("0", "2"):
            run(CC, "build", path, "--opt", opt, "-o", exe, env=capture(tmp))
            native = run(exe, status=status)
            if text == depth:
                assert vm.stderr.startswith(b"T0011 ") and native.stderr.startswith(b"T0011 ")
            else:
                assert native.stderr == vm.stderr, (native, vm)
            ir = (tmp/"input.ll").read_text()
            assert ("%hot = alloca" in ir) == (opt == "2" and selected), text
            if text == bits and opt == "2":
                assert "float bitcast (i32 2143289344 to float)" in ir
                assert "double bitcast (i64 9221120237041090560 to double)" in ir
                assert ir.count("fcmp uno") == ir.count("!prof !") == 4
            frames = re.findall(r"call ptr @rt_enter[^\n]+|call void @rt_leave[^\n]+", ir)
            assert frames and (not previous or previous == (frames, native.stderr))
            previous = frames, native.stderr


def main():
    with tempfile.TemporaryDirectory(prefix="private leaf ") as folder:
        tmp = Path(folder)
        probe(tmp)
        hosted_numerical(tmp)
        (tmp / "caller.c").write_text(CALLER)
        for source, value in generated():
            compare(tmp, source, {"main"}, value)
        # External slice addresses remain dynamic. An indexed write to
        # the tail must be visible through the parent after the loan ends.
        compare(tmp, """
module borrowed;
i32 leaf(slice_mut<i32> a) {
    auto tail=view_mut(a,1,a.len);
    usize i=0;
    while(i<tail.len) {
        tail[i]=tail[i]+1;
        i=i+1;
    }
    return a[0]+a[1]+a[2];
}
i32 main(){i32[3] a=[5,7,28];return leaf(view_mut(a,0,3));}
""", {"leaf"})
        # The local array address escapes into the slice pair.
        compare(tmp, """
module local_array;
i32 main(){
    i32[3] data=[10,20,9];
    usize i=0;
    while(i<data.len){data[i]=data[i]+1;i=i+1;}
    return data[0]+data[1]+data[2];
}
""", set())
        # The assignment destination is held across a short-circuit join.
        compare(tmp, """
module joined;
i32 main(){
    bool ok=false;
    i32 i=0;
    while(i<4){ok=i>1 && i<4;i=i+1;}
    #check(ok);
    return 42;
}
""", set())
        compare(tmp, """
module overflow;
i32 main(){i32 n=2147483646;while(n>0){n=n+1;}return n;}
""", {"main"}, trap=1)
        compare(tmp, """
module failed;
i32 main(){i32 n=4;while(n>0){n=n-1;#check(n>0);}return n;}
""", {"main"}, trap=3)
        for n, trap in ((509, 0), (510, 11)):
            compare(tmp, """
module depth;
i32 leaf(i32 n){i32 i=0;while(i<n){i=i+1;}return i;}
i32 walk(i32 k){if(k==0){return leaf(42);}return walk(k-1);}
i32 main(){return walk(DEPTH);}
""".replace("DEPTH", str(n)), {"leaf"}, trap=trap, recursion=n)
    print("Private leaf selection, alias exclusions, loops, scratch and stack boundaries passed")


if __name__ == "__main__":
    main()
