"""Differential tests of the standalone System V C boundary."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from unittest.mock import patch

from test_imports import ADAPTER, CODE, SAMPLE, SOURCE
from test_seed_imports import CALLBACKS, CALLBACK_CODE

ROOT = Path(__file__).resolve().parents[1]
NO_TOOLS = dict(os.environ, PATH="", C100_CLANG="/missing/clang")
CC = os.environ.get("CC", "cc")
LLC = os.environ.get("C100_LLC") or "llc"
OPT = os.environ.get("C100_OPT")
WARNINGS = ("-std=c11", "-Wall", "-Wextra", "-Wpedantic", "-Werror")


def widths():
    declarations, bodies, checks = [], [], []
    for ty, cty, value in (
        ("i8", "int8_t", -128), ("u8", "uint8_t", 255),
        ("i16", "int16_t", -32768), ("u16", "uint16_t", 65535),
        ("i32", "int32_t", -(2**31)), ("u32", "uint32_t", 2**32-1),
        ("i64", "int64_t", -(2**63)), ("u64", "uint64_t", 2**64-1),
        ("isize", "ptrdiff_t", -(2**63)), ("usize", "size_t", 2**64-1),
    ):
        declarations.append(f"#extern_c {ty} keep_{ty}({ty} value);")
        checks.append(f"#check(keep_{ty}({value})=={value});")
        bodies.append(f"{cty} c100_import_keep_{ty}({cty} x){{return x;}}")
    source = "module widths;\n"+"\n".join(declarations)+"""
#extern_c bool flip(bool value);
#extern_c f32 single(f32 value);
#extern_c f64 wide(f64 value);
i32 main(){
    #check(flip(false) && !flip(true));
    #check(f32_bits(single(f32_from_bits(2143289357)))==2143289357);
    #check(f64_bits(wide(-0.0))==9223372036854775808);
"""+"\n".join(checks)+"\nreturn 0;}"
    adapter = "\n".join(bodies)+"""
_Bool c100_import_flip(_Bool b){return !b;}
float c100_import_single(float x){return x;}
double c100_import_wide(double x){return x;}
"""
    return source, adapter


# System V AMD64 assigns integer and vector registers independently.
# A record that cannot fit must leave any remaining registers available
# for later arguments. A hidden result pointer uses the first GP register.
def registers():
    declarations = ["""module registers;
pub struct Integers {i64 x; i64 y;};
pub struct Floats {f32 x; f32 y;};
pub struct Doubles {f64 x; f64 y;};
pub struct Mixed {f64 x; i64 y;};
pub struct Big {i64 x; i64 y; i64 z;};
"""]
    checks, functions = [], []
    cases = [
        (4, 0, "Integers"), (5, 0, "Integers"), (7, 0, "Floats"),
        (0, 6, "Doubles"), (0, 7, "Doubles"), (0, 9, "Integers"),
        (5, 7, "Mixed"), (6, 7, "Mixed"), (5, 8, "Mixed"),
        (4, 0, "Integers", True), (3, 0, "Integers", True),
    ]

    def exercise(index, gp, sse, kind, hidden=False):
        name = f"probe{index}"
        params, values, native, tests = [], [], [], []
        for count, ty, cty, prefix in [(gp, "i64", "int64_t", "n"), (sse, "f64", "double", "s")]:
            for i in range(count):
                arg = f"{prefix}{i}"
                value = str(i+1) if prefix == "n" else f"{i+1}.5"
                params.append(f"{ty} {arg}")
                native.append(f"{cty} {arg}")
                values.append(value)
                tests.append(f"{arg}=={value}")
        x = "-51" if kind == "Integers" else "-1.5"
        y = "92" if kind in ("Integers", "Mixed") else "2.25"
        params.extend([f"{kind} pair", "i64 a", "f64 b"])
        native.extend([f"c100_record_{kind} pair", "int64_t a", "double b"])
        values.extend([f"{kind}{{x:{x},y:{y}}}", "-19", "17.25"])
        tests.extend([f"pair.field_x=={x}", f"pair.field_y=={y}", "a==-19", "b==17.25"])
        result = "Big" if hidden else "bool"
        declarations.append(f"#extern_c {result} {name}({','.join(params)});")
        call = f"{name}({','.join(values)})"
        if hidden:
            checks.append(f"Big r{index}={call};")
            checks.append(f"#check(r{index}.x==65 && r{index}.y==-19 && r{index}.z==92);")
            ret = 'c100_record_Big'
            body = "return (c100_record_Big){ok?65:0,a,pair.field_y};"
        else:
            checks.append(f"#check({call});")
            ret, body = "_Bool", "return ok;"
        functions.append(f"{ret} c100_import_{name}({','.join(native)})"
                         f"{{_Bool ok={' && '.join(tests)}; {body}}}")

    for index, case in enumerate(cases):
        exercise(index, *case)
    source = "\n".join(declarations+["i32 main(){", *checks, "return 0;}"])
    return source, "\n".join(functions)+"\n"


LAYOUT = """module layout;
pub struct Tiny {i8 n; bool flag;};
pub struct Pair {f32 x; f32 y;};
pub struct Triple {f32 x; f32 y; f32 z;};
pub struct Mixed {f64 x; bool ok; i16 y;};
pub struct Padded {u8 code; f32 value; f64 scale;};
pub struct Large {u8 first; f64 n; i16 count; bool valid; f32 score; i64 tail;};
#extern_c Tiny invert(Tiny t);
#extern_c Pair swap(Pair p);
#extern_c Triple shuffle(Triple t);
#extern_c Mixed convert(Padded p);
#extern_c Large change(Large v, slice_mut<Large> rows, slice<Padded> extra);
#extern_c void views(slice_mut<Tiny> t, slice_mut<Triple> u, slice_mut<bool> b, slice_mut<u8> bytes);
i32 main(){
    Tiny t=Tiny{n:-127,flag:true};
    Tiny neg=invert(t);
    #check(neg.n==127 && !neg.flag);
    Pair pair=swap(Pair{x:f32_from_bits(2143289357),y:-0.0});
    #check(f32_bits(pair.x)==2147483648 && f32_bits(pair.y)==2143289357);
    Triple v=Triple{x:1.0,y:2.0,z:3.0};
    Triple rotated=shuffle(v);
    #check(rotated.x==3.0 && rotated.y==1.0 && rotated.z==2.0);
    Padded p=Padded{code:12,value:3.25,scale:4.0};
    Mixed m=convert(p);
    #check(m.ok && m.y==12 && m.x==13.0);
    Large value=Large{first:1,n:2.5,count:-128,valid:true,score:4.25,tail:99};
    Large[3] rows=[value,value,value];
    Padded[2] extra=[p,p];
    Large resultValue=change(value,view_mut(rows,1,3),view(extra,0,2));
    #check(value.tail==99 && resultValue.first==255 && resultValue.n==2.5);
    #check(resultValue.count==-128 && resultValue.valid && resultValue.score==4.25 && resultValue.tail==-7);
    #check(rows[0].first==1 && rows[1].first==12 && !rows[1].valid && rows[2].count==42);
    Tiny[3] ts=[t,t,t];
    Triple[3] vs=[v,v,v];
    bool[3] bs=[true,false,true];
    u8[10] s=[0,1,2,3,4,5,6,7,8,9];
    views(view_mut(ts,1,3),view_mut(vs,1,3),view_mut(bs,1,3),view_mut(s,2,9));
    #check(ts[0].n==-127 && ts[1].n==-127 && ts[2].n==-8 && !ts[2].flag);
    #check(vs[0].z==3.0 && vs[1].z==1.5 && vs[2].x==-1.5);
    #check(bs[0] && bs[1] && !bs[2]);
    #check(s[1]==1 && s[2]==8 && s[7]==7 && s[8]==255 && s[9]==9);
    return 0;
}
"""

LAYOUT_C = """
#include <string.h>
c100_record_Tiny c100_import_invert(c100_record_Tiny t) {
    t.field_n=(int8_t)-t.field_n; t.field_flag=!t.field_flag;
    return t;
}
c100_record_Pair c100_import_swap(c100_record_Pair p) {
    return (c100_record_Pair){p.field_y,p.field_x};
}
c100_record_Triple c100_import_shuffle(c100_record_Triple t) {
    return (c100_record_Triple){t.field_z,t.field_x,t.field_y};
}
c100_record_Mixed c100_import_convert(c100_record_Padded p) {
    c100_record_Mixed result;
    memset(&result,0xa5,sizeof result);
    result.field_y=p.field_code;
    result.field_x=p.field_scale*p.field_value;
    result.field_ok=1;
    return result;
}
c100_record_Large c100_import_change(c100_record_Large v, c100_record_Large *rows, size_t n,
                                    const c100_record_Padded *extra, size_t m) {
    if(n!=2 || m!=2 || rows[0].field_count!=-128 || extra[1].field_scale!=4.0) return v;
    rows[0].field_valid=0; rows[0].field_first=extra[1].field_code;
    rows[1].field_count=42;
    v.field_first=255; v.field_tail=-7;
    return v;
}
void c100_import_views(c100_record_Tiny *t,size_t nt,c100_record_Triple *u,size_t nu,
                       _Bool *b,size_t nb,uint8_t *bytes,size_t n) {
    if(nt!=2 || nu!=2 || nb!=2 || n!=7 || t[1].field_n!=-127 || u[1].field_z!=3.0 ||
       b[0] || !b[1] || bytes[0]!=2 || bytes[6]!=8) return;
    t[1].field_n=-8; t[1].field_flag=0;
    u[0].field_z=1.5f; u[1].field_x=-1.5f;
    b[0]=1; b[1]=0;
    bytes[0]=bytes[6]; bytes[6]=255;
}
"""


def run(*argv, data=b"", status=0, isolated=False):
    p = subprocess.run(argv, input=data, capture_output=True, cwd=ROOT, timeout=45,
                       env=NO_TOOLS if isolated else None)
    assert p.returncode == status, (argv, p.returncode, p.stdout[:400], p.stderr[:800])
    return p.stdout, p.stderr


def clean(*argv, **kwargs):
    output, errors = run(*argv, **kwargs)
    assert not errors, (argv, errors[:500])
    return output


def translate(stream, zero, root, modules):
    bundle = b"\0".join(module.read_bytes() for module in modules)
    header = clean(stream, "--c-header", data=bundle, isolated=True)
    assert header and header == clean(zero, "c-header", root, isolated=True), root
    ir = clean(stream, "--c-imports", data=bundle, isolated=True)
    assert b"define i32 @main()" in ir and b"@c100_import_" in ir
    assert b"@c100_start" not in ir and b".globl _start" not in ir
    return header, ir


def exercise(folder, stream, zero, source, adapter, extra=None, status=0):
    root, c, header = folder/"main.c100", folder/"adapter file.c", folder/"adapter.h"
    root.write_text(source)
    c.write_text(adapter)
    modules = [root]
    if extra:
        helper = folder/"helper.c100"
        helper.write_text(extra)
        modules.append(helper)
    text, ir = translate(stream, zero, root, modules)
    header.write_bytes(text)
    legacy, app = folder/"reference", folder/"direct"
    adapter_obj, module_obj = folder/"adapter.o", folder/"module.o"
    for level in ("0", "2"):
        # The stage-zero compiler builds the oracle from the same trusted
        # adapter. Neither C100 stream invocation can find a C frontend.
        clean(zero, "build", root, "--c-imports", c, "--opt", level, "-o", legacy)
        expected = run(legacy, status=status, isolated=True)
        clean(CC, *WARNINGS, "-O"+level, "-include", header, "-c", c, "-o", adapter_obj)
        module = ir
        if OPT and level == "2":
            module = clean(OPT, "-passes=default<O2>", "-S", "-o", "-", "-", data=ir)
        clean(LLC, "-filetype=obj", "-relocation-model=pic", "-O="+level,
              "-o", module_obj, "-", data=module)
        clean(CC, module_obj, adapter_obj, "-o", app)
        actual = run(app, status=status, isolated=True)
        assert actual == expected, (source[:100], level, expected, actual)
    return expected


def scratch_budget(work, stream, zero):
    # Ordinary local arrays are too small to reach the ABI's aggregate
    # limit. Give the emitted wrapper real, disjoint static byte arrays
    # and replace only the test driver call with two larger descriptors.
    root = work/"scratch.c100"
    root.write_text("module scratch;\n#extern_c i32 transfer(slice<u8> a,slice_mut<u8> b);\n"
                    "i32 main(){u8[2] a=[4,2];u8[2] b=[0,0];"
                    "return transfer(view(a,0,2),view_mut(b,0,2));}\n")
    header, ir = translate(stream, zero, root, [root])
    (work/"scratch.h").write_bytes(header)
    adapter = work/"scratch.c"
    adapter.write_text("""
#include "scratch.h"
#include <stdlib.h>
static int called;
int64_t refuse_map(int32_t depth, uint64_t n) {
    if (depth!=1 || n!=48 || called) abort();
    return -12;
}
int64_t refuse_release(int32_t depth, int64_t handle, uint64_t n) {
    if (depth!=1 || n!=48 || handle<=0 || called!=1) abort();
    return -12;
}
int32_t c100_import_transfer(const uint8_t *a, size_t na, uint8_t *b, size_t nb) {
    ++called;
    if (!a || !b || a==b || na+nb>1048576 || (na && a[na-1])) return 1;
    if (nb) b[nb-1]=42;
    return 0;
}
""")
    obj, foreign, app = work/"scratch.o", work/"foreign.o", work/"probe"
    clean(CC, *WARNINGS, "-c", adapter, "-o", foreign)
    wrapper, = re.findall(rb"define internal i32 (@f\d+)\(i32 %depth, \{ ptr, i64 \}", ir)
    driver, = re.findall(rb"^%result = call i32 @f\d+\(i32 0\)$", ir, re.M)
    # Substitute just the low-level OS callback for failure cases. Each
    # 2+2 payload needs six words including the two view spacers.
    limits = ((0, 0), (1048576, 0), (524288, 524288), (524289, 524288), (0, 1048577))
    trials = [(a, b, None) for a, b in limits] + [(2, 2, "map"), (2, 2, "release")]
    for a, b, fault in trials:
        call = (b"%result = call i32 " + wrapper + b"(i32 0, "
                b"{ ptr, i64 } { ptr @left, i64 %d }, { ptr, i64 } { ptr @right, i64 %d })" % (a, b))
        unit = ir.replace(driver, call) + b"""
@left = internal global [1048577 x i8] zeroinitializer
@right = internal global [1048577 x i8] zeroinitializer
"""
        if fault == "map":
            unit = unit.replace(b"ptr @cell_map", b"ptr @refuse_map")
            unit += b"declare i64 @refuse_map(i32, i64)\n"
        if fault == "release":
            unit = unit.replace(b"ptr @cell_unmap", b"ptr @refuse_release")
            unit += b"declare i64 @refuse_release(i32, i64, i64)\n"
        for level in ("0", "2"):
            module = unit
            if OPT and level == "2":
                module = clean(OPT, "-passes=default<O2>", "-S", "-o", "-", "-", data=unit)
            clean(LLC, "-filetype=obj", "-relocation-model=pic", "-O="+level,
                  "-o", obj, "-", data=module)
            clean(CC, obj, foreign, "-o", app)
            failed = a+b>1048576 or fault is not None
            result = run(app, status=101 if failed else 0, isolated=True)
            assert result == (b"", b"T0007 at [16,68)\n" if failed else b""), (a, b, fault, result)


def guard_counts(folder, stream, zero):
    # Instrument test IR only. No probe on an empty pass. Exactly one in
    # each nonempty activation despite backedges, joins and arithmetic.
    source = b"""module probes;
f64 chain(i32 n) {
    f64 x=1.0;
    i32 i=0;
    while(i<n) {
        if(i==5) { x=x+1.0; }
        x=(x*1.0+1.0)-1.0;
        i=i+1;
    }
    return x;
}
i32 main(){
    f64 a=chain(0);
    f64 b=chain(15);
    f64 c=chain(4);
    #check(f64_bits(a)==f64_bits(c) && f64_bits(b)==4611686018427387904);
    return 0;
}"""
    root = folder/"probes.c100"
    root.write_bytes(source)
    counter = b"""
@probe_count = internal global i32 0
define internal void @record_probe() {
  %old = load volatile i32, ptr @probe_count
  %new = add i32 %old, 1
  store volatile i32 %new, ptr @probe_count
  ret void
}
declare void @llvm.trap()
define internal void @expect_two() {
  %n = load volatile i32, ptr @probe_count
  %ok = icmp eq i32 %n, 2
  br i1 %ok, label %done, label %bad
bad:
  call void @llvm.trap()
  unreachable
done:
  ret void
}
"""
    for standalone in (True, False):
        if standalone:
            ir = clean(stream, data=source, isolated=True)
            marker = b"define internal i1 @fpEnv() {\n"
            assert ir.count(marker)==1 and ir.count(b"call i1 @fpEnv()")==2
            ir = ir.replace(marker, marker+b"call void @record_probe()\n")
            end = b"call void @exit(i32 %result)"
        else:
            ir = clean(zero, "llvm", root)
            marker = b"call void @rt_float_env("
            assert ir.count(marker)==2
            ir = ir.replace(marker, b"call void @record_probe()\n  "+marker)
            end = b"  ret void\n}"
            assert b"define void @c100_entry(" in ir and ir.endswith(end+b"\n")
        front, back = ir.rsplit(end, 1)
        ir = front+b"call void @expect_two()\n"+end+back+counter
        exe, obj = folder/"checked", folder/"checked.o"
        for level in ("0", "2"):
            module = ir
            if level=="2" and OPT:
                module = clean(OPT, "-passes=default<O2>", "-S", "-o", "-", "-", data=ir)
            clean(LLC, "-filetype=obj", "-relocation-model=pic", "-O="+level,
                  "-o", obj, "-", data=module)
            if standalone:
                clean(os.environ.get("C100_LD") or "ld", "-static", "-e", "_start", obj, "-o", exe)
            else:
                clean(CC, obj, zero.parent/"runtime.o", zero.parent/"task.o",
                      "-lm", "-pthread", "-o", exe)
            assert clean(exe, isolated=True)==b""


def export_guard_counts(folder, stream):
    # Instrument a separate library so timing and the production API stay clean.
    import ctypes as ct
    source = b"""module checks;
type Unary = fn(f64) -> f64 #pure;
f64 scale(f64 x) { return x * 2.0; }
f64 invoke(Unary f, f64 x) { return f(x); }
f64 loop(i32 n) {
    f64 x = 1.0;
    i32 i = 0;
    while (i < n) {
        x = scale(x);
        i = i + 1;
    }
    return x;
}
pub f64 test(i32 n) {
    f64 x = loop(n);
    if (n == 0) { return x; }
    if (n == 3) { x = invoke(scale, x); }
    return scale(x);
}
pub u64 bits64(f64 x, f64 y) { return f64_bits(x / y); }
pub u32 bits32(f32 x, f32 y) { return f32_bits(x / y); }
pub void update32(slice_mut<f32> values,i32 failAt) {
    usize i=0;
    while(i<values.len){
        values[i]=values[i]/1.0;
        #check(cast<i32>(i)!=failAt);
        i=i+1;
    }
}
pub void update64(slice_mut<f64> values,i32 failAt) {
    usize i=0;
    while(i<values.len){
        values[i]=values[i]*1.0;
        #check(cast<i32>(i)!=failAt);
        i=i+1;
    }
}
pub u64 chain64(u64 bits,i32 n) {
    f64 x = f64_from_bits(bits);
    f64 v = 1.0;
    i32 i = 0;
    while (i < n) {
        f64 next = v * x;
        v = next / 1.0;
        i = i + 1;
    }
    return f64_bits(v);
}
pub u32 chain32(u32 bits,i32 n) {
    f32 x = f32_from_bits(bits);
    f32 v = 1.0;
    i32 i = 0;
    while (i < n) {
        f32 next = v * x;
        v = next / 1.0;
        i = i + 1;
    }
    return f32_bits(v);
}
pub u64 signs(u64 bits,i32 mode) {
    f64 x=f64_from_bits(bits);
    f64 t=x / 1.0;
    if(mode==1){return f64_bits(-t);}
    if(mode==2){return f64_bits(abs(t));}
    return f64_bits(t);
}
pub u64 taken(u64 bits) {
    f64 t=f64_from_bits(bits) / 1.0;
    auto ptr=&t;
    return f64_bits(*ptr);
}
pub u64 captured(u64 bits) {
    f64 t=f64_from_bits(bits) / 1.0;
    auto f=fn[t]()->u64{return f64_bits(t);};
    return f();
}
pub u64 rebind(u64 bits,i32 n) {
    f64 x=f64_from_bits(bits);
    f64 t=x / 1.0;
    i32 i=0;
    u64 last=0;
    while (i<n) {
        last=f64_bits(t);
        t=x;
        i=i+1;
    }
    return last;
}
pub u64 sign(u64 bits) {
    f64 t=f64_from_bits(bits) / 1.0;
    return f64_bits(-t);
}
"""
    ir = clean(stream, "--c-api", data=source, isolated=True)
    # Weight successful guards and ordered arithmetic, while retaining
    # both alternatives. The optimizer may choose its own inlining.
    assert ir.count(b'!23 = !{!"branch_weights", i32 2000, i32 1}') == 1
    assert ir.count(b'!26 = !{!"branch_weights", i32 1, i32 2000}') == 1
    assert re.search(rb"br i1 %x\d+, label %b\d+, label %b\d+, !prof !23", ir)
    for nan in (b"i32 2143289344", b"i64 9221120237041090560"):
        assert re.search(rb"select i1 %x\d+, " + nan + rb", i\d+ %x\d+, !prof !26", ir)
    for ty, nan in [(b"float", b"i32 2143289344"), (b"double", b"i64 9221120237041090560")]:
        assert re.search(rb"select i1 %x\d+, " + ty + rb" bitcast \(" + nan + b" to " +
                         ty + rb"\), " + ty + rb" %x\d+, !prof ", ir)
    marker = b"define internal i1 @fpEnv() {\n"
    assert ir.count(marker) == 1
    ir = ir.replace(marker, b"@probe_count = global i32 0\n" + marker + b"""
  %prior = load volatile i32, ptr @probe_count
  %more = add i32 %prior, 1
  store volatile i32 %more, ptr @probe_count
""")
    for level in ("0", "2"):
        module = ir
        if level == "2" and OPT:
            module = clean(OPT, "-passes=default<O2>", "-S", "-o", "-", "-", data=ir)
        obj = folder / ("checks" + level + ".o")
        library = obj.with_suffix(".so")
        clean(LLC, "-filetype=obj", "-relocation-model=pic", "-O="+level,
              "-o", obj, "-", data=module)
        clean(os.environ.get("C100_LD") or "ld", "-shared", "-z", "defs", obj, "-o", library)
        lib = ct.CDLL(str(library.resolve()))
        fn = lib.c100abi1_checks_test_di
        fn.argtypes = (ct.c_int32, ct.POINTER(ct.c_double))
        fn.restype = ct.c_int32
        probes = ct.c_int32.in_dll(lib, "probe_count")
        # Fail after writing the last staged word, then retry. A successful
        # call publishes canonical arithmetic NaNs, the smallest subnormal
        # and negative zero without touching either guard word.
        for update, word, inf, nan in [
                (lib.c100abi2_checks_8_update32_vMfi, ct.c_uint32, 0x7f800000, 0x7fc00000),
                (lib.c100abi2_checks_8_update64_vMdi, ct.c_uint64, 0x7ff0000000000000,
                 0x7ff8000000000000)]:
            update.argtypes = (ct.c_void_p, ct.c_size_t, ct.c_int32)
            update.restype = ct.c_int32
            sign = 1 << (ct.sizeof(word)*8-1)
            raw = [19, inf+1, 1, sign, sign | (nan+33), 27]
            data = (word * len(raw))(*raw)
            start = ct.byref(data, ct.sizeof(word))
            probes.value = 0
            assert update(start, 4, 3) == 3 and probes.value == 1
            assert list(data) == raw
            assert update(start, 4, -1) == 0 and probes.value == 2
            assert list(data) == [19, nan, 1, sign, nan, 27]
        # The indirect call at n=3 must clear readiness on both sides.
        # Consecutive public invocations must never inherit the bit.
        for n, expected, count in ((0, 1, 0), (8, 512, 1), (8, 512, 1),
                                   (3, 32, 3), (0, 1, 0), (1, 4, 1)):
            probes.value = 0
            out = ct.c_double()
            assert fn(n, ct.byref(out)) == 0 and out.value == expected
            assert probes.value == count, (level, n, probes.value, count)
        for div, fp, word, canonical in [
                (lib.c100abi1_checks_bits32_Iff, ct.c_float, ct.c_uint32, 0x7fc00000),
                (lib.c100abi1_checks_bits64_Ldd, ct.c_double, ct.c_uint64, 0x7ff8000000000000)]:
            div.argtypes = (fp, fp, ct.POINTER(word))
            div.restype = ct.c_int32
            payload = fp.from_buffer_copy(word(canonical + 17))
            negative_zero = 1 << (ct.sizeof(word)*8-1)
            for x, y, expected in ((0, 0, canonical), (payload, 1, canonical),
                                   (-0.0, 1, negative_zero), (0, 1, 0)):
                probes.value = 0
                bits = word(17)
                assert div(x, y, ct.byref(bits)) == 0 and bits.value == expected
                assert probes.value == 1

        def call(name, word, payload, expected, count, *args):
            fn = getattr(lib, "c100abi1_checks_" + name)
            fn.argtypes = (word, *(ct.c_int32 for _ in args), ct.POINTER(word))
            fn.restype = ct.c_int32
            probes.value = 0
            answer = word(17)
            assert fn(payload, *args, ct.byref(answer)) == 0
            assert (answer.value, probes.value) == (expected, count), (name, payload, args)

        # Raw inputs travel as integers so even a signaling NaN reaches
        # the actual C100 operation unchanged. A skipped loop has no FP
        # probe. A loop-carried arithmetic value packs on observation.
        for name, word, nan, one in [
                ("chain32_IIi", ct.c_uint32, 0x7fc00000, 0x3f800000),
                ("chain64_LLi", ct.c_uint64, 0x7ff8000000000000, 0x3ff0000000000000)]:
            sign = 1 << (ct.sizeof(word)*8-1)
            inf = nan - (1 << (22 if word == ct.c_uint32 else 51))
            for bits in (0, sign, 1, one, inf, inf | sign, inf + 17, nan + 17, nan | sign):
                call(name, word, bits, one, 0, 0)
                expected = nan if (bits & (sign-1)) > inf else bits
                call(name, word, bits, expected, 1, 1)
                if expected == nan:
                    call(name, word, bits, nan, 1, 7)
        # Signs observe canonical arithmetic bits. Captures, addresses
        # and opaque writes must cancel deferral even across a backedge.
        word = ct.c_uint64
        nan, sign, inf = 0x7ff8000000000000, 1 << 63, 0x7ff0000000000000
        for payload in (nan + 17, (inf + 17) | sign):
            for name in ("taken_LL", "captured_LL"):
                call(name, word, payload, nan, 1)
            call("sign_LL", word, payload, nan | sign, 1)
            call("signs_LLi", word, payload, nan | sign, 1, 1)
            call("signs_LLi", word, payload, nan, 1, 2)
            call("rebind_LLi", word, payload, nan, 1, 1)
            call("rebind_LLi", word, payload, payload, 1, 2)


def export_nan_edges(folder, stream):
    """Exercise eager fallback, single observers and unsupported call graphs."""
    import ctypes as ct

    # A private function also participates in the export profile. An
    # arithmetic local cannot delay across suspension or a foreign call.
    root = b"pub f64 ok(f64 x){f64 t=x+0.0;return t;}"
    for extra, code in [
            (b"async f64 job(f64 x){f64 t=x+0.0;await yield_now();return t;}", b"E0700"),
            (b"#extern_c f64 foreign(f64 x);", b"E0700"),
            (b"pub u64 alter(u64 bits){f64 x=f64_from_bits(bits)/1.0;"
             b"auto p=&mut x;*p=f64_from_bits(bits);return f64_bits(x);}", b"E0600")]:
        for mode in ("--c-api", "--c-api-header"):
            out, err = run(stream, mode, data=b"module edges;"+extra+root, status=1, isolated=True)
            assert not out and err.startswith(code+b" at ["), (out[:80], err)

    # Other producers can actually cross these boundaries. The local
    # value must already be canonical in the suspended frame and at the
    # external ABI. The task runtime has a separate %delay parameter.
    adapter = folder / "inspect.c"
    adapter.write_text("""#include <stdint.h>
#include <string.h>
uint64_t c100_import_inspect(double x) {
    uint64_t bits;
    memcpy(&bits,&x,sizeof bits);
    return bits;
}
""")
    init = b"f64 t=f64_from_bits(9221120237041090591)/1.0;"
    for flags, src in [
            (("--async", "job", "--print-result"),
             b"async i32 job(){"+init+b"await yield_now();#check(f64_bits(t)==9221120237041090560);return 42;}"),
            (("--c-imports",),
             b"#extern_c u64 inspect(f64 x);i32 main(){"+init+b"#check(inspect(t)==9221120237041090560);return 42;}")]:
        ir = clean(stream, *flags, data=b"module edges;"+src, isolated=True)
        assert not re.search(rb"%delay\d+ = ", ir)
        assert re.search(rb"select i1 %x\d+, i64 9221120237041090560,", ir)
        for level in ("0", "2"):
            module = ir
            if level == "2" and OPT:
                module = clean(OPT, "-passes=default<O2>", "-S", "-o", "-", "-", data=ir)
            obj, exe = folder / "boundary.o", folder / "boundary"
            clean(LLC, "-filetype=obj", "-relocation-model=pic", "-O="+level, "-o", obj, "-", data=module)
            if "--async" in flags:
                clean(os.environ.get("C100_LD") or "ld", "-static", "-e", "_start", obj, "-o", exe)
                assert clean(exe, isolated=True) == b"42\n"
            else:
                clean(CC, *WARNINGS, "-O"+level, adapter, obj, "-o", exe)
                clean(exe, isolated=True, status=42)

    prefix = """module edges;
type Reader=fn(f64)->u64 #pure;
u64 read(f64 x) { return f64_bits(x); }
u64 invert(f64 x) { return f64_bits(-x); }
f64 pass(f64 x) { return x; }
u64 inspect(f64* p) { return f64_bits(*p); }
u64 relay(f64* p) { return inspect(p); }
"""
    # Exactly one candidate per function. A borrow, a shared capture,
    # any raw incoming edge (including a backedge) or a second observer
    # forces eager selection for every path. Direct and indirect calls
    # see canonical bits even when the sole observer is their argument.
    cases = [
        ("alias", 0, "if(n==1){return relay(&(x));} return read(x);"),
        ("shared", 0, "auto f=fn[&x]()->u64{return f64_bits(x);}; return f();"),
        ("join", 0, "if(n==1){x=f64_from_bits(bits);} return read(x);"),
        ("through", 0, """u64 last=0; i32 i=0;
            while(i<n){last=read(x);x=pass(f64_from_bits(bits));i=i+1;}
            return last;"""),
        ("observed", 0, "if(n==1){return read(x);} return invert(x);"),
        ("signed", 0, "if(n==1){x=-x;} return read(x);"),
        ("branches", 1, "if(n==1){x=x*1.0;}else{x=x/1.0;} return read(x);"),
        ("indirect", 1, "Reader f=read; if(n==1){f=invert;} return f(x);"),
        ("copied", 1, """f64[2] out=[0.0,0.0]; out[0]=x;
            if(n==1){out[1]=f64_from_bits(bits);}
            return read(out[cast<usize>(n)]);"""),
    ]
    source = prefix + "\n".join(
        "pub u64 "+name+"(u64 bits,i32 n){f64 x=f64_from_bits(bits)/1.0;"+body+"}"
        for name, _, body in cases) + """
pub u64 commit(u64 bits,i32 n,slice_mut<f64> out){
    f64 x=f64_from_bits(bits)/1.0;
    out[0]=x;
    #check(n==0);
    return read(out[0]);
}
"""
    for width, word, scalar, suffix, inf, canonical in [
            (32, ct.c_uint32, ct.c_float, "IIiMf", 0x7f800000, 0x7fc00000),
            (64, ct.c_uint64, ct.c_double, "LLiMd", 0x7ff0000000000000, 0x7ff8000000000000)]:
        ir = clean(stream, "--c-api", data=source.replace("64", str(width)).encode(), isolated=True)
        marks = re.findall(rb"%delay\d+ = or i1 false, ([01])", ir)
        assert list(map(int, marks)) == [enabled for _, enabled, _ in cases]+[1]
        sign = 1 << (width - 1)
        for level in ("0", "2"):
            module = ir
            if level == "2" and OPT:
                module = clean(OPT, "-passes=default<O2>", "-S", "-o", "-", "-", data=ir)
            obj = folder / f"edges-{width}-{level}.o"
            library = obj.with_suffix(".so")
            clean(LLC, "-filetype=obj", "-relocation-model=pic", "-O="+level, "-o", obj, "-", data=module)
            clean(os.environ.get("C100_LD") or "ld", "-shared", "-z", "defs", obj, "-o", library)
            lib = ct.CDLL(str(library.resolve()))
            commit = getattr(lib, "c100abi2_edges_6_commit_"+suffix)
            commit.argtypes = (word, ct.c_int32, ct.c_void_p, ct.c_size_t, ct.POINTER(word))
            commit.restype = ct.c_int32
            for bits in (sign | (inf+17), canonical+31, sign, 1, inf):
                packed = canonical if (bits & (sign-1)) > inf else bits
                for name, _, _ in cases:
                    fn = getattr(lib, "c100abi1_edges_"+name+"_"+suffix[:3])
                    fn.argtypes = (word, ct.c_int32, ct.POINTER(word))
                    fn.restype = ct.c_int32
                    for n in ((1, 2) if name == "through" else (0, 1)):
                        expected = packed
                        if ((name in ("join", "copied") and n == 1) or
                                (name == "through" and n == 2)):
                            expected = bits
                        if (name == "observed" and not n) or (name in ("indirect", "signed") and n):
                            expected ^= sign
                        result = word(19)
                        assert not fn(bits, n, ct.byref(result))
                        assert result.value == expected, (width, level, name, bits, n)
                for trap in (1, 0):
                    before = (word * 3)(7, canonical+9, 11)
                    values = (scalar * 3).from_buffer_copy(before)
                    result = word(23)
                    status = commit(bits, trap, ct.byref(values, ct.sizeof(word)), 1, ct.byref(result))
                    assert status == (3 if trap else 0) and result.value == (23 if trap else packed)
                    if not trap:
                        before[1] = packed
                    assert bytes(values) == bytes(before)


def export_magnitude_edges(folder, stream):
    """Check the two independent frame bits for abs of a pending local."""
    import ctypes as ct

    # A magnitude is allowed to stay raw only until a read that can
    # distinguish encodings. An observer of its *source* is independent.
    # Frame slots are linked in reverse order, so marks below list y, x.
    cases = [
        ("arithmetic", [1, 1], "return read(y*1.0);"),
        ("compare", [1, 1], "if(abs(x)>y){return 0;}return read(y*1.0);"),
        ("observe", [0, 1], "return read(y);"),
        ("alias", [0, 1], "return peek(&(y));"),
        ("capture", [0, 1], "auto f=fn[&y]()->u64{return read(y);};return f();"),
        ("source", [1, 0], "if(n==1){return read(x);}return read(y*1.0);"),
        ("join", [0, 1], "if(n==1){y=f64_from_bits(bits);}return read(y);"),
        ("second", [0, 0], "if(n==1){y=abs(x);}return read(y);"),
    ]
    source = """module magnitudes;
u64 read(f64 x){return f64_bits(x);}
u64 peek(f64* p){return read(*p);}
""" + "\n".join(
        "pub u64 "+name+"(u64 bits,i32 n){f64 x=f64_from_bits(bits)/1.0;f64 y=abs(x);"+body+"}"
        for name, _, body in cases) + """
pub u64 backedge(u64 bits,i32 n){
    f64 x=f64_from_bits(bits)/1.0;
    u64 resultbits=0;
    i32 i=0;
    while(i<=n){
        f64 y=abs(x);
        resultbits=read(y);
        x=f64_from_bits(bits);
        i=i+1;
    }
    return resultbits;
}
"""
    for width, word, suffix, inf, canonical in [
            (32, ct.c_uint32, "IIi", 0x7f800000, 0x7fc00000),
            (64, ct.c_uint64, "LLi", 0x7ff0000000000000, 0x7ff8000000000000)]:
        ir = clean(stream, "--c-api", data=source.replace("64", str(width)).encode(), isolated=True)
        marks = re.findall(rb"%delay\d+ = or i1 false, ([01])", ir)
        assert list(map(int, marks)) == [m for _, pair, _ in cases for m in pair]+[0, 0], marks
        sign = 1 << (width-1)
        for level in ("0", "2"):
            module = ir
            if level == "2" and OPT:
                module = clean(OPT, "-passes=default<O2>", "-S", "-o", "-", "-", data=ir)
            obj = folder / f"magnitudes-{width}-{level}.o"
            library = obj.with_suffix(".so")
            clean(LLC, "-filetype=obj", "-relocation-model=pic", "-O="+level, "-o", obj, "-", data=module)
            clean(os.environ.get("C100_LD") or "ld", "-shared", "-z", "defs", obj, "-o", library)
            lib = ct.CDLL(str(library.resolve()))
            for name in [name for name, _, _ in cases]+["backedge"]:
                fn = getattr(lib, "c100abi1_magnitudes_"+name+"_"+suffix)
                fn.argtypes = (word, ct.c_int32, ct.POINTER(word))
                fn.restype = ct.c_int32
                for bits in (sign | (inf+17), canonical+31, sign, sign | 1, sign | inf, inf):
                    mag = bits & (sign-1)
                    for n in (0, 1):
                        expected = canonical if mag > inf else mag
                        if name == "join" and n:
                            expected = bits
                        if name == "backedge" and n:
                            expected = mag
                        if name == "source" and n and mag <= inf:
                            expected = bits
                        result = word(19)
                        assert not fn(bits, n, ct.byref(result))
                        assert result.value == expected, (width, level, name, bits, n, result.value)


def export_float_arguments(folder, stream):
    import ctypes as ct

    # Only already-checked private direct callees may carry raw
    # arithmetic NaNs across this edge. Each row checks the complete
    # function body for an observable use, including after a branch.
    tests = [
        ("ordered", 0, "u64 use(f64 x){if(x<0.0){return 1;}return 0;}", "use(E)"),
        ("relay", 0, "u64 use(i32 n,f64 x){if(abs(x)>0.0){return 1;}return 0;}u64 via(f64 x){return use(1,x);}", "via(E)"),
        ("direct", 1, "u64 use(f64 x){return f64_bits(x);}", "use(E)"),
        ("late", 1, "u64 use(f64 x){if(x>0.0){return 1;}return f64_bits(x);}", "use(E)"),
        ("capture", 1, "u64 use(f64 x){auto f=fn[&x]()->u64{return f64_bits(x);};return f();}", "use(E)"),
        ("borrow", 1, "u64 see(f64* p){return f64_bits(*p);}u64 use(f64 x){return see(&x);}", "use(E)"),
        ("forward", 1, "", "use(E)"),
        ("public", 1, "pub u64 use(f64 x){if(x<0.0){return 1;}return 0;}", "use(E)"),
        ("contract", 1, "u64 use(f64 x)#requires(x!=0.0){if(x<0.0){return 1;}return 0;}", "use(E)"),
        ("indirect", 1, "type Reader=fn(f64)->u64 #pure;u64 use(f64 x){if(x<0.0){return 1;}return 0;}", "f(E)"),
    ]
    for width, word, suffix, inf, canonical in [
            (32, ct.c_uint32, "II", 0x7f800000, 0x7fc00000),
            (64, ct.c_uint64, "LL", 0x7ff0000000000000, 0x7ff8000000000000)]:
        for name, packs, helper, call in tests:
            bind = "Reader f=use;" if name == "indirect" else ""
            tail = tests[0][2] if name == "forward" else ""
            expr = call.replace("E", "f64_from_bits(bits)/1.0")
            source = "module checked;"+helper+"pub u64 run(u64 bits){"+bind+"return "+expr+";}"+tail
            ir = clean(stream, "--c-api", data=source.replace("64", str(width)).encode(), isolated=True)
            assert ir.count(b"fcmp uno") == packs, (width, name)

        # The sole consumer can become an observer later. An additional
        # direct use or a function pointer revokes the whole return edge.
        cases = [
            ("chain", 1, "return f64_bits(y*1.0);"),
            ("observe", 0, "return f64_bits(y);"),
            ("borrow", 0, "return peek(&y);"),
            ("capture", 0, "auto f=fn[&y]()->u64{return f64_bits(y);};return f();"),
            ("join", 0, "if(n==1){y=f64_from_bits(bits);}return f64_bits(y);"),
            ("second", 0, "if(n==1){return f64_bits(calc(x));}return f64_bits(y*1.0);"),
            ("indirect", 0, "F f=calc;if(n==1){return f64_bits(f(x));}return f64_bits(y*1.0);"),
        ]
        source = """module edges;
type F=fn(f64)->f64 #pure;
u64 peek(f64* p){return f64_bits(*p);}
""" + "\n".join(
            ("f64 calc(f64 a){f64 t=a/1.0;return t;}"
             "pub u64 "+name+"(u64 bits,i32 n){f64 x=f64_from_bits(bits);f64 y=calc(x/1.0);"
             +body+"}").replace("calc", "calc"+name) for name, _, body in cases)
        ir = clean(stream, "--c-api", data=source.replace("64", str(width)).encode(), isolated=True)
        marks = re.findall(rb"@raw\d+ = internal constant i1 ([01])", ir)
        assert list(map(int, marks)) == [flag for _, flag, _ in cases], marks
        sign = 1 << (width-1)
        for level in ("0", "2"):
            module = ir
            if level == "2" and OPT:
                module = clean(OPT, "-passes=default<O2>", "-S", "-o", "-", "-", data=ir)
            obj = folder / f"returns-{width}-{level}.o"
            library = obj.with_suffix(".so")
            clean(LLC, "-filetype=obj", "-relocation-model=pic", "-O="+level, "-o", obj, "-", data=module)
            clean(os.environ.get("C100_LD") or "ld", "-shared", "-z", "defs", obj, "-o", library)
            lib = ct.CDLL(str(library.resolve()))
            for name, _, _ in cases:
                fn = getattr(lib, "c100abi1_edges_"+name+"_"+suffix+"i")
                fn.argtypes = (word, ct.c_int32, ct.POINTER(word))
                fn.restype = ct.c_int32
                for bits in (sign | (inf+17), canonical+31, sign, sign | 1, sign | inf, inf):
                    for n in (0, 1):
                        expected = canonical if (bits & (sign-1)) > inf else bits
                        if name == "join" and n:
                            expected = bits
                        result = word(19)
                        assert not fn(bits, n, ct.byref(result))
                        assert result.value == expected, (width, level, name, bits, n, result.value)

    # A postcondition can inspect the value before the sole caller.
    # An earlier address use and a recursive call also forbid deferral.
    for start, fn, test in [
            ("", "f64 calc(f64 a)#ensures(f64_bits(result)!=0){f64 t=a/1.0;return t;}", ""),
            ("type F=fn(f64)->f64 #pure;f64 use(f64 x){F f=calc;return f(x);}",
             "f64 calc(f64 a){f64 t=a/1.0;return t;}", ""),
            ("", "f64 calc(f64 a){f64 t=a/1.0;if(a<0.0){return calc(-a);}return t;}", ""),
            ("", "f64 calc(f64 a){f64 t=a/1.0;return t;}", "calc(x)")]:
        argument = test or "x"
        src = "module edges;"+start+fn+"pub f64 run(f64 x){f64 y=calc("+argument+");return y*1.0;}"
        ir = clean(stream, "--c-api", data=src.encode(), isolated=True)
        assert not re.search(rb"@raw\d+ = internal constant i1 1", ir)

    # Even a literal-only helper needs a defined flag when there is no
    # floating operation and hence no environment helper in the module.
    ir = clean(stream, "--c-api", data=b"module lit;f64 one(){f64 x=1.0;return x;}"
               b"pub f64 run(){return one();}", isolated=True)
    clean(LLC, "-filetype=obj", "-O=0", "-o", folder/"literal.o", "-", data=ir)


def floating_environment(folder, stream, zero):
    export_nan_edges(folder, stream)
    export_magnitude_edges(folder, stream)
    export_float_arguments(folder, stream)
    export_guard_counts(folder, stream)
    guard_counts(folder, stream, zero)
    # A trusted C call changes just one control after an earlier valid
    # calculation. Check the second iteration at the same source site.
    source = """module controls;
#extern_c void change(i32 step);
i32 main(){
    f64 x=1.0;
    i32 i=0;
    while(i<2){
        change(i);
        x=x+1.0;
        i=i+1;
    }
    return cast<i32>(x);
}
"""
    adapter = """
void c100_import_change(int32_t step) {
    if(step == 1) {
        unsigned word = VALUE;
        __asm__ __volatile__("CONTROL %0" : : "m"(word) : "memory");
    }
}
"""
    start = source.index("x+1.0")
    fault = f"T0014 at [{start},{start+5})\n".encode()
    for op, value in (("ldmxcsr", 0x3f80), ("fldcw", 0x77f)):
        control = adapter.replace("CONTROL", op).replace("VALUE", str(value))
        assert exercise(folder, stream, zero, source, control, status=101) == (b"", fault)
    # Check once before a loop. The callback is only reached on its
    # second trip. It must invalidate readiness on that path.
    indirect = source.replace("i32 main(){", """
type SetMode = fn(i32) -> void #effects(alloc,external,block,io,clock,random,foreign);
i32 main(){
    SetMode callback=change;
    f64 prior=1.0+1.0;
""").replace("change(i);", "if(i==1){callback(i);}").replace("x=x+1.0", "x=x+prior")
    where = indirect.index("x+prior")
    invalid = adapter.replace("CONTROL", "ldmxcsr").replace("VALUE", "0x9f80")
    assert exercise(folder, stream, zero, indirect, invalid, status=101) == (
        b"", f"T0014 at [{where},{where+7})\n".encode())
    # Sticky exception flags are not modes. No unsupported control is set.
    flags = adapter.replace("CONTROL", "ldmxcsr").replace("VALUE", "0x1fbf")
    assert exercise(folder, stream, zero, source, flags, status=3) == (b"", b"")


def positives(work, stream, zero):
    for name, source, adapter in (
        ("sample", SAMPLE.read_text(), ADAPTER.read_text()),
        ("scalar and view", SOURCE, CODE),
        ("callbacks", CALLBACKS, CALLBACK_CODE),
        ("widths", *widths()), ("records", LAYOUT, LAYOUT_C),
        ("registers", *registers()),
    ):
        folder = work/name
        folder.mkdir()
        assert exercise(folder, stream, zero, source, adapter) == (b"", b"")

    # The owner and the temporary view coexist. A normal return copies
    # the mutable subrange back before the owner moves to free.
    source = """module both;
type Row=u8[3];
#extern_c void bump(slice_mut<u8> values);
i32 main(){
    own Row* p=alloc([13,41,17]);
    bump(view_mut(*p,1,2));
    auto copy=*p;
    free(p);
    #check(copy[0]==13 && copy[2]==17);
    return cast<i32>(copy[1]);
}
"""
    adapter = """
void c100_import_bump(uint8_t *a, size_t n) {
    if (n==1) ++a[0];
}
"""
    assert exercise(work, stream, zero, source, adapter, status=42) == (b"", b"")

    source = """module bundled;
import helper;
#extern_c i32 start(i32 value);
i32 main(){return start(helper.value());}
"""
    adapter = """
#include <stdio.h>
#include <stdlib.h>
static _Thread_local int count=2;
static void finish(void) { puts("finished"); }
int32_t c100_import_start(int32_t x) {
    if (atexit(finish)) return -1;
    return x+count;
}
"""
    extra = "module helper; pub i32 value(){return 40;}"
    assert exercise(work, stream, zero, source, adapter, extra, 42) == (b"finished\n", b"")
    trap = source.replace("return start(helper.value());", "i32 x=start(helper.value());return x/0;")
    out, err = exercise(work, stream, zero, trap, adapter, extra, 101)
    assert out == b"finished\n" and err.startswith(b"T0002 at ["), (out, err)


def rejected(stream, data, code, flags=("--c-header", "--c-imports")):
    for flag in flags:
        out, err = run(stream, flag, data=data, status=1, isolated=True)
        assert out == b"" and err.startswith(code.encode()+b" at ["), (flag, code, err, data[:100])


def negatives(work, stream, zero):
    src = work/"negative.c100"
    for code, declaration, body in (
        ("E0100", "pub #extern_c i32 external();", "return 0;"),
        ("E0302", "#extern_c i32 f(); #extern_c i32 f();", "return 0;"),
        ("E0400", "#extern_c i32 f(i32* p);", "return 0;"),
        ("E0400", "struct Hidden{i64 n;}; #extern_c Hidden f();", "return 0;"),
        ("E0400", "pub struct Nest{u8[3] bytes;}; #extern_c void f(Nest n);", "return 0;"),
        ("E0400", "#extern_c i32 f(Option<u8> n);", "return 0;"),
        ("E0400", "#extern_c i32 f("+",".join(f"u8 v{i}" for i in range(33))+");", "return 0;"),
        ("E0400", "".join(f"#extern_c void f{i}();" for i in range(65)), "return 0;"),
        ("E0500", "#extern_c slice<u8> f();", "return 0;"),
        ("E0500", "#extern_c void f(own i32* x);", "return 0;"),
        ("E0500", "#extern_c void f(slice_mut<u8> x,slice<u8> y);",
         "u8[2] a=[0,1]; f(view_mut(a,0,2),view(a,0,1)); return 0;"),
        ("E0600", "#extern_c i32 f(); #pure i32 test(){return f();}", "return test();"),
        ("E0600", "#extern_c i32 f(); type Pure=fn()->i32 #pure;", "Pure g=f;return g();"),
    ):
        src.write_text("module negative;"+declaration+"i32 main(){"+body+"}")
        out = clean(zero, "check", src, "--json", status=1, isolated=True)
        assert json.loads(out)["diagnostics"][0]["code"] == code, (code, out)
        rejected(stream, src.read_bytes(), code)

    rejected(stream, b"module plain;i32 main(){return 0;}", "E0600")
    rejected(stream, b"module mixed;#extern_c i32 f();async i32 job(){return f();}"
             b"i32 main(){return 0;}", "E0600")
    rejected(stream, b"module root;import helper;i32 main(){return 0;}\0"
             b"module helper;#extern_c i32 f();", "E0400")
    rejected(stream, SOURCE.encode()+b"\0module unused;", "E0303")
    rejected(stream, SOURCE.encode(), "E0700", ("--print-result",))

    # A library can supply prototypes without an executable entry.
    src.write_text("module declarations;#extern_c void f("+
                   ",".join(f"u8 v{i}" for i in range(32))+");")
    expected = clean(zero, "c-header", src, isolated=True)
    assert clean(stream, "--c-header", data=src.read_bytes(), isolated=True) == expected
    rejected(stream, src.read_bytes(), "E0301", ("--c-imports",))


def mismatches(work, stream, zero):
    src, c, header = work/"adapter.c100", work/"bad.c", work/"prototypes.h"
    src.write_text(SOURCE)
    text, ir = translate(stream, zero, src, [src])
    header.write_bytes(text)
    # Force-include the generated C11 header. Signedness, mutability and
    # element width must be checked even when symbol names would link.
    for old, new in (
        ("int8_t b,", "uint8_t b,"), ("float *floats", "double *floats"),
        ("const int16_t *data", "int16_t *data"), ("_Bool c100_import_ready", "int c100_import_ready"),
    ):
        assert old in CODE
        c.write_text(CODE.replace(old, new))
        _, errors = run(CC, *WARNINGS, "-include", header, "-fsyntax-only", c, status=1)
        assert errors
    # Header layout assertions must detect same-size field substitutions.
    c.write_bytes(text.replace(b"int8_t field_k;", b"uint8_t field_k;"))
    _, errors = run(CC, *WARNINGS, "-fsyntax-only", c, status=1)
    assert b"C100 field type" in errors, errors
    c.write_text(CODE.replace("c100_import_negate", "unrelated"))
    obj = work/"module.o"
    clean(LLC, "-filetype=obj", "-relocation-model=pic", "-o", obj, "-", data=ir)
    _, err = run(CC, *WARNINGS, "-include", header, c, obj, "-o", work/"incomplete", status=1)
    assert b"c100_import_negate" in err, err


def export_cases():
    # Each small record must fit entirely in the available integer and
    # SSE registers. A spill must leave both classes available afterwards.
    source = ["""module outbound;
pub struct One { i32 value; };
pub struct Pair { i64 x; i64 y; };
pub struct Mixed { f64 x; i32 y; };
pub struct Reverse { i32 x; f64 y; };
pub struct F32s { f32 x; f32 y; };
pub struct F64s { f64 x; f64 y; };
pub struct Three { f32 x; f32 y; f32 z; };
pub struct Bits { u8 tag; f32 real; };
pub struct Odd { u16 start; u8 mid; u16 end; };
pub struct Big { bool valid; f64 real; u8 marker; i16 value; };
pub Big bump(Big b,i16 delta,bool accept) #ensures(accept) {
    b.value=b.value+delta;
    return b;
}
pub Three select(Big b, Three t, Reverse r, One n){
    #check(b.valid && n.value==42 && r.x==-17 && r.y==2.5);
    return t;
}
pub Odd same(Odd a){return a;}
pub Bits bits(Bits a){return a;}
pub i32 read(One a){return a.value;}
pub void check(One a){#check(a.value==42);}
pub One make(i32 n){return One{value:n};}
pub i32 scalar(i32 n){return n;}
"""]
    caller = [r"""
#include "c100.h"
#include <assert.h>
#include <string.h>
typedef c100_record_Big Big;

static void rollback(void) {
    const uint64_t payload=UINT64_C(0x7ff8000000001234);
    Big a={true,0.0,233,40};
    memcpy(&a.field_real,&payload,8);
    Big b;
    unsigned char saved[sizeof b];
    memset(&b,0xa5,sizeof b);
    memcpy(saved,&b,sizeof b);
    assert(c100_outbound_bump(a,2,false,&b)==5);
    assert(memcmp(&b,saved,sizeof b)==0);
    assert(c100_outbound_bump(a,INT16_MAX,true,&b)==1);
    assert(memcmp(&b,saved,sizeof b)==0);
    assert(c100_outbound_bump(a,INT16_MAX,true,NULL)==-1);
    assert(c100_outbound_bump(a,INT16_MAX,true,(Big *)((unsigned char *)&b+1))==-1);
    assert(c100_outbound_bump(a,INT16_MAX,true,(Big *)(UINTPTR_MAX-sizeof b+1))==-1);
    assert(memcmp(&b,saved,sizeof b)==0);
    assert(c100_outbound_bump(a,2,true,&b)==0);
    assert(b.field_valid && b.field_marker==233 && b.field_value==42 && a.field_value==40);
    assert(memcmp(&b.field_real,&payload,8)==0);
    const unsigned char *bytes=(const unsigned char *)&b;
    for(unsigned i=1;i<8;i++) assert(bytes[i]==0xa5);
    assert(bytes[17]==0xa5 && bytes[20]==0xa5 && bytes[23]==0xa5);
    assert(c100_outbound_bump(b,-2,true,&b)==0 && b.field_value==40);
}

int main(void) {
    rollback();
    c100_record_One one={0};
    int32_t n=0;
    assert(c100_outbound_check(one)==3);
    assert(!c100_outbound_make(42,&one));
    assert(!c100_outbound_check(one));
    assert(!c100_outbound_read(one,&n) && n==42);
    assert(!c100_outbound_scalar(17,&n) && n==17);
    c100_record_Three three={3.25f,-0.0f,0.0f}, copy={0};
    uint32_t payload=UINT32_C(0xffc01234);
    memcpy(&three.field_z,&payload,4);
    assert(!c100_outbound_select((Big){true,0,0,0},three,
                                 (c100_record_Reverse){-17,2.5},one,&copy));
    assert(!memcmp(&three,&copy,sizeof three));
    c100_record_Odd odd[3]={{0,0,0},{0,0,0},{0,0,0}};
    _Static_assert(sizeof(odd[0])==6 && _Alignof(c100_record_Odd)==2,"non-power-of-two");
    assert(!c100_outbound_same((c100_record_Odd){1,2,3},odd+1));
    assert(odd[1].field_start==1 && odd[1].field_mid==2 && odd[1].field_end==3);
    c100_record_Bits bits={249,-0.0f};
    uint32_t word=0;
    assert(!c100_outbound_bits(bits,&bits));
    memcpy(&word,&bits.field_real,4);
    assert(bits.field_tag==249 && word==UINT32_C(0x80000000));
"""]
    for i, (gp, fp, record) in enumerate((
        (4, 0, "Pair"), (5, 0, "Pair"), (7, 0, "F32s"),
        (0, 6, "F64s"), (0, 7, "F64s"), (0, 9, "Pair"),
        (5, 7, "Mixed"), (6, 7, "Mixed"), (5, 8, "Mixed"), (5, 8, "Reverse"),
    )):
        args, values, checks = [], [], []
        for count, ty, prefix in ((gp, "i64", "n"), (fp, "f64", "d")):
            for index in range(count):
                param = f"{prefix}{index}"
                value = f"{index+1}" if ty == "i64" else f"{index+1}.5"
                args.append(ty+" "+param)
                values.append(value)
                checks.append(f"{param}=={value}")
        a = "-27" if record in ("Pair", "Reverse") else "-2.25"
        b = "19" if record in ("Pair", "Mixed") else "4.5"
        args.extend([record+" r", "i16 last", "f64 end"])
        values.extend([f"(c100_record_{record}){{{a},{b}}}", "-19", "17.5"])
        checks.extend(["last==-19", "end==17.5"])
        source.append(f"pub {record} probe{i}({','.join(args)}){{#check({' && '.join(checks)});return r;}}")
        caller.append(f"    c100_record_{record} r{i};")
        caller.append(f"    assert(!c100_outbound_probe{i}({','.join(values)},&r{i}));")
        caller.append(f"    assert(r{i}.field_x=={a} && r{i}.field_y=={b});")
    return "\n".join(source), "\n".join(caller+["    return 0;", "}", ""])


def view_cases():
    from test_interop import DATA, DATA_CALLER

    # Exercise both register classes after a view consumes two GPRs.
    # The pair spills in its entirety. The scalar that follows uses r9.
    source = DATA + """
pub struct Pair { i64 x; i64 y; };
pub Pair swap(Pair p,slice_mut<i32> v,bool ok,i8 a,u8 b,i16 c,u16 d) {
    #check(a==-128 && b==255 && c==-32768 && d==65535);
    v[0]=7;
    #check(ok);
    return Pair{x:p.y,y:p.x};
}
pub f64 first_real(slice<Sample> rows){return rows[0].real;}
pub f64 guarded(slice_mut<f64> slots,i32 mode) {
    slots[0]=1.0;
    #check(mode>=0);
    if(mode==0){return slots[0];}
    return slots[0]+1.0;
}
pub Pair spill(i64 a,i64 b,i64 c,slice<i32> v,Pair p,i32 n,f64 f) {
    #check(a==1 && b==2 && c==3 && v[0]==4 && n==-7 && f==2.5);
    return p;
}
i32 recurse(){return recurse();}
pub i32 touch(slice_mut<u8> v,i32 mode) {
    v[0]=1;
    v[v.len-1]=2;
    if(mode==1){while(true){}}
    if(mode==2){return recurse();}
    #check(mode==0);
    return 42;
}
pub bool read_active(slice<Sample> rows){return rows[0].active;}
pub void change(slice_mut<Sample> rows) {
    rows[1].real=rows[0].real;
    rows[0].active=!rows[0].active;
}
"""
    # The 65th range is the last of 64 views plus the result.
    params = ",".join(f"slice_mut<u8> v{i}" for i in range(64))
    source += f"pub usize many({params}){{v0[0]=v63[0];v63[0]=42;return v0.len;}}"
    args = ",".join(f"buf+{i},1" for i in range(63))
    caller = DATA_CALLER.replace("int main(void)", "static int common(void)")
    caller += r"""
#include <pthread.h>
#include <stdio.h>
#include <sys/resource.h>
#include <unistd.h>

static void edge_cases(void) {
    /* A skipped operation cannot trap at entry. Earlier checks retain
       priority and neither failure publishes a staged write or result. */
    unsigned old;
    __asm__ __volatile__("stmxcsr %0" : "=m"(old));
    unsigned downward = (old & ~0x6000u) | 0x2000u;
    __asm__ __volatile__("ldmxcsr %0" : : "m"(downward) : "memory");
    double slot=9.0, result=3.0;
    assert(c100_data_guarded(&slot,1,-1,&result)==3 && slot==9.0 && result==3.0);
    assert(c100_data_guarded(&slot,1,1,&result)==14 && slot==9.0 && result==3.0);
    assert(!c100_data_guarded(&slot,1,0,&result) && slot==1.0 && result==1.0);
    __asm__ __volatile__("ldmxcsr %0" : : "m"(old) : "memory");
    assert(!c100_data_guarded(&slot,1,1,&result) && slot==1.0 && result==2.0);

    int32_t x=4, out=73;
    c100_record_Pair pair={-27,19};
    assert(!c100_data_spill(1,2,3,&x,1,pair,-7,2.5,&pair));
    assert(pair.field_x==-27 && pair.field_y==19);
    /* Two register lanes, then a view. The by-value argument may
       share its caller storage with the result. */
    assert(c100_data_swap(pair,&x,1,false,-128,255,-32768,65535,&pair)==3);
    assert(pair.field_x==-27 && pair.field_y==19 && x==4);
    assert(!c100_data_swap(pair,&x,1,true,-128,255,-32768,65535,&pair));
    assert(pair.field_x==19 && pair.field_y==-27 && x==7);
    x=4;
    /* No read of the first pointer before validation of the last. */
    const int32_t *unreadable=(const int32_t *)(uintptr_t)4096;
    int32_t *invalid=(int32_t *)(uintptr_t)1;
    assert(c100_data_copy(unreadable,1,invalid,1,0,&out)==C100_CALL_BAD_VIEW && out==73);
    assert(c100_data_copy(NULL,1,NULL,1,0,invalid)==C100_CALL_BAD_OUTPUT);
    assert(c100_data_copy(&x,1,invalid,SIZE_MAX,0,&x)==C100_CALL_ALIAS && x==4);
    assert(!c100_data_copy(&x,1,invalid,0,0,&out) && out==42);
    assert(!c100_data_copy(&x,0,&x,1,0,&out) && x==4);
    assert(c100_data_share(unreadable,524289,unreadable,524288,&out)==C100_CALL_BAD_VIEW);
    assert(c100_data_copy((const int32_t *)(UINTPTR_MAX-3),1,&x,1,0,&out)==C100_CALL_BAD_VIEW);
    Sample rows[2];
    memset(rows,0x5a,sizeof rows);
    for(int i=0;i<2;i++){
        rows[i].field_active=false;
        rows[i].field_real=-0.0;
        rows[i].field_weight=1.25f;
        rows[i].field_label=12;
        rows[i].field_bias=-12;
    }
    assert(c100_data_change((Sample *)(uintptr_t)(UINTPTR_MAX-31),2)==C100_CALL_BAD_VIEW);
    /* A write into padding still conflicts with the record range. */
    assert(c100_data_read_active(rows,2,(bool *)((char *)rows+1))==C100_CALL_ALIAS);
    uint64_t payload=UINT64_C(0xfff8000000000042);
    memcpy(&rows[0].field_real,&payload,8);
    double real=0;
    assert(!c100_data_first_real(rows,2,&real) && wide(real)==payload);
    unsigned char expected[sizeof rows];
    memcpy(expected,rows,sizeof expected);
    expected[0]=1;
    memcpy(expected+sizeof(Sample)+offsetof(Sample,field_real),&payload,8);
    assert(!c100_data_change(rows,2) && !memcmp(rows,expected,sizeof rows));
    uint8_t buf[64]={0};
    buf[63]=17;
    size_t n=88;
    assert(c100_data_many(ARGS,buf,1,&n)==C100_CALL_ALIAS && n==88);
    assert(c100_data_many(ARGS,(uint8_t *)&n,1,&n)==C100_CALL_ALIAS && n==88);
    assert(!c100_data_many(ARGS,buf+63,1,&n) && n==1 && buf[0]==17 && buf[63]==42);
}

static void *worker(void *context) {
    for(int i=0;i<16;i++){
        /* Interleave opposite controls in two threads, then retry
           the same function after restoring the calling thread. */
        unsigned old;
        __asm__ __volatile__("stmxcsr %0" : "=m"(old));
        unsigned mode = old | (context ? 0x8000u : 0u);
        __asm__ __volatile__("ldmxcsr %0" : : "m"(mode) : "memory");
        double slot=9.0, result=3.0;
        assert(c100_data_guarded(&slot,1,1,&result)==(context ? 14 : 0));
        assert(slot==(context ? 9.0 : 1.0) && result==(context ? 3.0 : 2.0));
        __asm__ __volatile__("ldmxcsr %0" : : "m"(old) : "memory");
        assert(!c100_data_guarded(&slot,1,1,&result) && slot==1.0 && result==2.0);
        uint8_t v[]={8,9};
        int32_t out=11;
        assert(c100_data_touch(v,2,3,&out)==3 && v[0]==8 && v[1]==9 && out==11);
        assert(!c100_data_touch(v,2,0,&out) && v[0]==1 && v[1]==2 && out==42);
    }
    return context;
}

static void pressure(void) {
    const size_t n=1048576;
    uint8_t *bytes=calloc(n,1);
    assert(bytes);
    int32_t out=13;
    struct rlimit original, limit;
    assert(!getrlimit(RLIMIT_AS,&original));
    limit=original;
    /* Forbid every new mapping. Preflight errors still take priority. */
    limit.rlim_cur=1;
    assert(!setrlimit(RLIMIT_AS,&limit));
    assert(c100_data_touch(bytes,n+1,0,&out)==C100_CALL_BAD_VIEW);
    assert(c100_data_touch(bytes,n,0,&out)==C100_CALL_NO_MEMORY);
    assert(!setrlimit(RLIMIT_AS,&original));
    assert(!bytes[0] && !bytes[n-1] && out==13);

    /* Only one full private mapping fits at a time. A leaked mapping
       on any exit would prevent subsequent invocations. */
    FILE *stat=fopen("/proc/self/statm","r");
    unsigned long pages;
    assert(stat && fscanf(stat,"%lu",&pages)==1 && !fclose(stat));
    limit.rlim_cur=pages*(unsigned long)sysconf(_SC_PAGESIZE)+12*1024*1024;
    assert(!setrlimit(RLIMIT_AS,&limit));
    for(int i=0;i<3;i++){
        bytes[0]=8;bytes[n-1]=9;out=13;
        assert(c100_data_touch(bytes,n,i+1,&out)==(i==0?10:i==1?11:3));
        assert(bytes[0]==8 && bytes[n-1]==9 && out==13);
        assert(!c100_data_touch(bytes,n,0,&out) && bytes[0]==1 && bytes[n-1]==2 && out==42);
    }
    assert(!setrlimit(RLIMIT_AS,&original));
    free(bytes);
}

int main(int argc,char **argv) {
    (void)argv;
    assert(!common());
    edge_cases();
    if(argc==2) pressure();
    pthread_t peer;
    int peer_mode=1;
    assert(!pthread_create(&peer,NULL,worker,&peer_mode));
    worker(NULL);
    assert(!pthread_join(peer,NULL));
    return 0;
}
""".replace("ARGS", args)
    return source, caller


def export_guard_faults(work, stream):
    # Only this test module has a selector. Force each checked failure
    # at the original branch, preserving the ordinary condition. Even
    # failures in the final view must unwind to the C caller with the
    # exact trap number and without publishing either output.
    source = (b"module guards;pub i32 touch(slice_mut<i32> x){if (x.len==0){return 9;}"
              b"i32 previous=x[0];x[0]=12;#check(previous!=0);return 42;}")
    (work/"c100.h").write_bytes(clean(stream, "--c-api-header", data=source, isolated=True))
    module = clean(stream, "--c-api", data=source, isolated=True)
    faults = []

    def inject(match):
        condition, targets, index, trap = match.groups()
        assert int(index) == (len(faults) if len(faults) < 10 else len(faults)-10)
        selector = str(len(faults)).encode()
        faults.append(int(trap))
        return (b"%selector"+index+b" = load i32, ptr @forced\n"
                b"%good"+index+b" = icmp ne i32 %selector"+index+b", "+selector+b"\n"
                b"%pass"+index+b" = and i1 "+condition+b", %good"+index+b"\n"
                b"br i1 %pass"+index+targets)

    pattern = (rb"br i1 (%x\d+)(, label %b\d+, label %b\d+\nb\d+:\n"
               rb"%failure(\d+) = call i64 @guard\(i1 false, i32 (\d+),)")
    modified = re.sub(pattern, inject, module) + b"@forced = global i32 0\n"
    assert faults == [11, 1, 1, 1, 2, 1, 1, 1, 1, 9, 11, 1]
    # Interpose only at the two private syscall callbacks. At release
    # the caller must see the complete result or its original bytes.
    pages = b"ptr @map_views, ptr @unmap_views"
    assert modified.count(pages) == 1
    modified = modified.replace(pages, b"ptr @reserve_test, ptr @release_test")
    modified += (b"declare i64 @reserve_test(i32, i64)\n"
                 b"declare i64 @release_test(i32, i64, i64)\n")
    host, obj, exe = work/"trap.c", work/"trap.o", work/"trap"
    host.write_text("""#include "c100.h"
#include <assert.h>
extern int32_t forced;
static int32_t value=23, out=7, pair[]={23,31};
static uint64_t storage[2];
static int mode, acquired, dropped;
int64_t reserve_test(int32_t depth, uint64_t bytes) {
    assert(depth==1 && bytes==(mode==4 ? 16 : 8));
    ++acquired;
    if(mode==1) return -12;
    if(mode==2) return 0;
    return (intptr_t)storage;
}
int64_t release_test(int32_t depth, int64_t handle, uint64_t bytes) {
    assert(depth==1 && bytes==(mode==4 ? 16 : 8));
    assert(handle==(mode==2 ? 0 : (intptr_t)storage));
    ++dropped;
    if(mode==2) assert(value==23 && out==7);
    if(mode==3) assert(value==0 && out==7);
    if(mode==4) assert(pair[0]==12 && pair[1]==31 && out==42);
    if(mode==5) assert(out==9);
    return -1;
}
int main(void) {
    const int codes[]={11,1,1,1,2,1,1,1,1,9,11,1};
    for(forced=0;forced<12;++forced) {
        assert(c100_guards_touch(&value,1,&out)==codes[forced]);
        assert(value==23 && out==7);
    }
    assert(!acquired && !dropped);
    mode=1;
    assert(c100_guards_touch(&value,1,&value)==C100_CALL_ALIAS && !acquired);
    assert(c100_guards_touch(&value,1,&out)==C100_CALL_NO_MEMORY && acquired==1 && !dropped);
    mode=2;
    assert(c100_guards_touch(&value,1,&out)==C100_CALL_NO_MEMORY && acquired==2 && dropped==1);
    assert(value==23 && out==7);
    mode=3;
    value=0;
    assert(c100_guards_touch(&value,1,&out)==3 && acquired==3 && dropped==2);
    assert(!value && out==7 && storage[0]==12);
    mode=4;
    assert(!c100_guards_touch(pair,2,&out) && pair[0]==12 && pair[1]==31 && out==42);
    assert(acquired==4 && dropped==3);
    mode=5;
    assert(!c100_guards_touch(NULL,0,&out) && out==9 && acquired==5 && dropped==4);
    return 0;
}
""")
    for level in ("0", "2"):
        unit = modified
        if level=="2" and OPT:
            unit = clean(OPT, "-passes=default<O2>", "-S", "-o", "-", "-", data=unit)
        clean(LLC, "-filetype=obj", "-relocation-model=pic", "-O="+level, "-o", obj, "-", data=unit)
        clean(CC, *WARNINGS, "-O"+level, host, obj, "-o", exe)
        clean(exe, isolated=True)


def export_page_flags(work, stream):
    # Replace only the syscall instructions in a second test module.
    # Observe flags, size, acquisition and release after real validation.
    source = b"""module pages;
pub i32 write_cells(slice_mut<f64> cells, bool reject) {
    if(cells.len!=0) {
        cells[0]=3.0;
        cells[cells.len-1]=4.0;
    }
    #check(!reject);
    return 42;
}
pub i32 packed(slice_mut<f64> cells, slice<u8> bytes) {
    cells[0]=5.0;
    return cast<i32>(bytes[0]);
}
pub i32 words(slice<f64> left, slice<f64> right, slice_mut<f64> dst,
              slice_mut<i64> a, slice_mut<u64> b, slice_mut<isize> c,
              slice_mut<usize> d, bool reject) {
    dst[0]=left[0];
    dst[2]=right[1];
    a[0]=a[1]; b[0]=b[1]; c[0]=c[1]; d[0]=d[1];
    #check(!reject);
    return 17;
}
"""
    (work/"c100.h").write_bytes(clean(stream, "--c-api-header", data=source, isolated=True))
    unit = clean(stream, "--c-api", data=source, isolated=True)
    # Two shared and seven mutable 64-bit views. No bulk copy for u8.
    assert unit.count(b'asm sideeffect "rep movsq"') == 16
    assert b"!27 = !{i64 0, i64 1048577}" in unit
    assert unit.count(b", !range !27") == 17
    observed, maps = re.subn(
        rb'%handle = call i64 asm sideeffect "syscall"[^\n]+i64 %flags, i64 -1, i64 0\)',
        b'%handle = call i64 @reserve_pages(i64 %size, i64 %flags)', unit)
    observed, drops = re.subn(
        rb'%rc = call i64 asm sideeffect "syscall"[^\n]+i64 11, i64 %handle, i64 %size\)',
        b'%rc = call i64 @release_pages(i64 %handle, i64 %size)', observed)
    assert maps==drops==1
    observed += b"declare i64 @reserve_pages(i64,i64)\ndeclare i64 @release_pages(i64,i64)\n"
    host, obj, exe = work/"pages.c", work/"pages.o", work/"pages"
    host.write_text("""#include "c100.h"
#include <assert.h>
#include <string.h>
static double values[1048576];
#ifdef OBSERVE
static uint64_t storage[1048576], expected_size, expected_flags;
static int acquired, released, refused;
int64_t reserve_pages(uint64_t bytes, uint64_t flags) {
    assert(bytes==expected_size && flags==expected_flags && ++acquired==1);
    return refused ? -12 : (intptr_t)storage;
}
int64_t release_pages(int64_t base, uint64_t bytes) {
    assert(base==(intptr_t)storage && bytes==expected_size && ++released==1);
    return 0;
}
#endif
int main(void) {
    static const size_t lengths[]={0,512,513,131072,131073,1048576};
    int32_t out=7;
    for(size_t i=0;i<sizeof lengths/sizeof *lengths;i++){
        size_t n=lengths[i];
#ifdef OBSERVE
        expected_size=n ? n*8 : 8;
        expected_flags=(n==513 || n==131072) ? 32802 : 34;
#endif
        for(int reject=0;reject<2;reject++){
            out=7;values[0]=1.0;
            if(n) values[n-1]=2.0;
#ifdef OBSERVE
            acquired=released=0;
#endif
            assert(c100_pages_write_cells(values,n,reject,&out)==(reject ? 3 : 0));
            assert(out==(reject ? 7 : 42) && values[0]==(reject || !n ? 1.0 : 3.0));
            if(n) assert(values[n-1]==(reject ? 2.0 : 4.0));
#ifdef OBSERVE
            assert(acquired==1 && released==1);
#endif
        }
    }
    /* Shared ranges overlap. Each must have its own staged copy. Keep
       an untouched payload in the middle of the writable view. */
    const uint64_t bits[]={UINT64_C(0x7ff0000000000042),0,UINT64_C(0x8000000000000000)};
    const uint64_t guard[]={1,2,UINT64_C(0xfff8000000000031),4,5};
    double src[3], dst[5];
    memcpy(src,bits,sizeof bits);
    for(int reject=1;reject>=0;reject--) {
        int64_t a[]={3,INT64_MIN};
        uint64_t b[]={4,UINT64_MAX};
        ptrdiff_t c[]={5,PTRDIFF_MIN};
        size_t d[]={6,SIZE_MAX};
        out=7;
        memcpy(dst,guard,sizeof guard);
#ifdef OBSERVE
        acquired=released=0;expected_size=15*8;expected_flags=34;
#endif
        assert(c100_pages_words(src,2,src+1,2,dst+1,3,a,2,b,2,c,2,d,2,reject,&out)==(reject?3:0));
        assert(!memcmp(src,bits,sizeof bits) && out==(reject?7:17));
        assert(a[0]==(reject?3:INT64_MIN) && b[0]==(reject?4:UINT64_MAX));
        assert(c[0]==(reject?5:PTRDIFF_MIN) && d[0]==(reject?6:SIZE_MAX));
        assert(a[1]==INT64_MIN && b[1]==UINT64_MAX && c[1]==PTRDIFF_MIN && d[1]==SIZE_MAX);
        uint64_t expected[5];
        memcpy(expected,guard,sizeof guard);
        if(!reject){ expected[1]=bits[0]; expected[3]=bits[2]; }
        assert(!memcmp(dst,expected,sizeof expected));
#ifdef OBSERVE
        assert(acquired==1 && released==1);
        assert(!memcmp(storage,bits,16) && !memcmp(storage+2,bits+1,16));
        assert(storage[4]==bits[0] && storage[5]==guard[2] && storage[6]==bits[2]);
#endif
    }
#ifdef OBSERVE
    acquired=released=0;expected_size=8;expected_flags=34;
#endif
    assert(!c100_pages_write_cells(NULL,0,0,&out) && out==42);
#ifdef OBSERVE
    assert(acquired==1 && released==1);
#endif
    uint8_t bytes[]={12,13};
#ifdef OBSERVE
    acquired=released=0;expected_size=515*8;expected_flags=34;
#endif
    assert(!c100_pages_packed(values,513,bytes,2,&out) && values[0]==5.0 && out==12);
#ifdef OBSERVE
    assert(acquired==1 && released==1);
    acquired=released=0;refused=1;
    expected_size=513*8;expected_flags=32802;
    assert(c100_pages_write_cells(values,1048577,0,&out)==C100_CALL_BAD_VIEW);
    assert(c100_pages_write_cells(values,513,0,(int32_t *)values)==C100_CALL_ALIAS);
    assert(!acquired && !released);
    assert(c100_pages_write_cells(values,513,0,&out)==C100_CALL_NO_MEMORY);
    assert(acquired==1 && !released && values[0]==5.0 && out==12);
#endif
    return 0;
}
""")
    for original, flags in ((unit, ()), (observed, ("-DOBSERVE",))):
        for level in ("0", "2"):
            module = original
            if level=="2" and OPT:
                module = clean(OPT, "-passes=default<O2>", "-S", "-o", "-", "-", data=module)
            clean(LLC, "-filetype=obj", "-relocation-model=pic", "-O="+level,
                  "-o", obj, "-", data=module)
            clean(CC, *WARNINGS, *flags, "-O"+level, host, obj, "-o", exe)
            clean(exe, isolated=True)


def installed_views(work, cli, stream, zero):
    work.mkdir()
    source, caller = view_cases()
    root, host = work/"data.c100", work/"client.c"
    root.write_text(source)
    host.write_text(caller)
    oracle, client = work/"reference", work/"client"
    clean(zero, "build", root, "--c-api", "--opt", "2", "-o", oracle)
    header = (oracle/"c100.h").read_bytes()
    assert header == clean(stream, "--c-api-header", data=root.read_bytes(), isolated=True)
    clean(CC, *WARNINGS, "-O2", "-I", oracle, host, oracle/"libc100.so", "-pthread", "-o", client)
    clean(client, isolated=True)
    for level in ("0", "2"):
        dest = work/("direct "+level)
        clean(cli, "build", root, "--c-api", "--opt", level, "-o", dest)
        assert (dest/"c100.h").read_bytes() == header
        assert not clean("nm", "-u", dest/"libc100.so")
        clean(CC, *WARNINGS, "-O"+level, "-I", oracle, host, dest/"libc100.so", "-pthread", "-o", client)
        clean(client, "mapping-pressure", isolated=True)
    export_guard_faults(work, stream)
    export_page_flags(work, stream)
    print("Installed borrowed views passed register, alias, rollback, guard and resource checks")


def installed_exports(work, cli, stream, zero):
    work.mkdir()
    source, caller = export_cases()
    root, host = work/"outbound.c100", work/"client.c"
    root.write_text(source)
    host.write_text(caller)
    oracle = work/"reference"
    clean(zero, "build", root, "--c-api", "--opt", "2", "-o", oracle)
    header = (oracle/"c100.h").read_bytes()
    assert header == clean(stream, "--c-api-header", data=root.read_bytes(), isolated=True)
    # Link the same C11 client against the reference and both installed
    # builds. Production takes no C source or object from the caller.
    pin = work/"entry.lock"
    clean(cli, "lock", root, "-o", pin)
    assert clean(cli, "c-header", root, "--c-api", "--locked", pin) == header
    for level in ("0", "2"):
        dest = work/("direct "+level)
        clean(cli, "build", root, "--c-api", "--locked", pin, "--opt", level, "-o", dest,
              "--c-declarations", oracle/"c100.h")
        assert (dest/"c100.h").read_bytes() == header
        assert not clean("nm", "-u", dest/"libc100.so")
        for library in (dest, oracle):
            client = work/"client"
            clean(CC, *WARNINGS, "-O"+level, "-I", dest, host, library/"libc100.so", "-o", client)
            clean(client, isolated=True)

    # Record symbols and the header agree on the encoded ABI version.
    planner = cli.parent/"c100-plan"
    library = (dest/"libc100.so").read_bytes()
    for version in (b"1", b"3"):
        wrong = header.replace(b"extern int c100abi2_", b"extern int c100abi"+version+b"_", 1)
        assert wrong != header
        assert not run(planner, "--tokens", data=wrong+b"\0"+library, status=2)[0]
    clean(cli, "build", root, "--c-api", "--export", "bump", "-o", work/"only")
    chosen = (work/"only/c100.h").read_bytes()
    assert chosen == clean(stream, "--c-api-header", "bump", data=root.read_bytes(), isolated=True)
    assert b"c100_record_Big" in chosen and b"c100_record_Pair" not in chosen
    # Compare the selected surface, including record fields and ABI version.
    project = work/"pkg"
    project.mkdir()
    (project/"main.c100").write_text(source)
    assert clean(cli, "c-header", "--project", project, "--export", "bump", "--c-api") == chosen
    picked = ["--c-api", "--export", "bump", "--c-declarations", work/"only/c100.h"]
    with patch.dict(os.environ, C100_CC="/missing", C100_LLC="/missing", C100_LD="/missing"):
        for graph in ([root, "--locked", pin], ["--project", project, "--entry"]):
            assert not clean(cli, "check", *graph, *picked)
            assert not clean(cli, "check", *graph, "--c-api", "--c-declarations", oracle/"c100.h")
            assert not clean(cli, "check", *graph, "--c-api")
            for bad in (["--json"], ["--export", "bump"], ["--c-api"], ["--c-declarations", root],
                        ["--c-imports"], ["--freestanding"], ["--opt", "2"]):
                assert not run(cli, "check", *graph, *picked, *bad, status=2)[0]
        assert not run(cli, "check", "--project", project, *picked, status=2)[0]
    clean(cli, "build", "--project", project, *picked, "-o", work/"project lib")
    assert (work/"project lib/c100.h").read_bytes() == chosen
    stale = work/"stale.h"
    for changed in (wrong, chosen, header.replace(b"field_value", b"field_stale", 1)):
        assert changed != header
        stale.write_bytes(changed)
        out, err = run(cli, "check", root, "--c-declarations", stale, "--c-api", status=2)
        assert not out and b"C declarations differ" in err
        out, err = run(cli, "build", root, "--c-declarations", stale, "--c-api",
                       "-o", work/"missing", status=2)
        assert not out and b"C declarations differ" in err and not (work/"missing").exists()
    for field in ("u8[4] member;", "One member;", "Option<i32> member;"):
        root.write_text("module bad; pub struct One{i32 n;};pub struct Bad{"+field+"};pub Bad id(Bad r){return r;}")
        rejected(stream, root.read_bytes(), "E0400", ("--c-api","--c-api-header"))
        run(cli, "build", root, "--c-api", "-o", work/"missing", status=1)
        assert not (work/"missing").exists()
    # Each by-value argument needs a private copy. Keeping these
    # buffers in the entry block makes LLVM diagnose oversized frames
    # before linking, even without any optimization passes.
    fields = "".join(f"u64 x{i};" for i in range(64))
    params = ",".join(f"R a{i}" for i in range(19))
    for prefix in ("", "slice<u8> bytes,"):
        root.write_text(f"module large;pub struct R{{{fields}}};pub i32 f({prefix}{params}){{return 42;}}")
        _, error = run(cli, "build", root, "--c-api", "--opt", "0", "-o", work/"missing", status=2)
        assert b"stack frame" in error and b"8192" in error and not (work/"missing").exists(), error[:300]
    print("Installed System V record exports, register classes, padding and rollback passed")


def installed_adapter_symbols(work, cli, locked, obj, app):
    """Check the planner independently, then verify pre-link and rollback behavior."""
    planner = cli.with_name("c100-plan")
    previous = app.read_bytes()
    raw = obj.read_bytes()

    def field(offset, size):
        return int.from_bytes(raw[offset:offset+size], "little")

    def edited(offset, size, value):
        return raw[:offset]+value.to_bytes(size, "little")+raw[offset+size:]

    def inspect(data, status):
        assert clean(planner, "--archive", isolated=True, data=data, status=status) == b""

    inspect(raw, 0)
    headers, count = field(40, 8), field(60, 2)
    sections = [headers+64*i for i in range(count)]
    table, = [s for s in sections if field(s+4, 4) == 2]
    strings = sections[field(table+40, 4)]
    names, size = field(strings+24, 8), field(strings+32, 8)
    symbols = field(table+24, 8)
    start, = [s for s in range(symbols, symbols+field(table+32, 8), 24)
              if raw.startswith(b"c100_import_start\0", names+field(s, 4))]
    text = sections[field(start+6, 2)]
    huge = 2**64-1
    for offset, width, invalid in (
        (40, 8, huge), (58, 2, 63), (60, 2, 0),
        (table+24, 8, len(raw)), (table+32, 8, 25), (table+40, 4, count),
        (table+44, 4, 0), (table+56, 8, 16),
        (strings+4, 4, 1), (strings+24, 8, huge), (names+size-1, 1, 1),
        (symbols, 4, 1), (start, 4, size), (start+4, 1, 16), (start+4, 1, 17), (start+4, 1, 33),
        (start+6, 2, count), (start+6, 2, 0xfff1), (start+8, 8, huge),
        (start+8, 8, field(text+32, 8)), (start+16, 8, 0), (start+16, 8, len(raw)),
        (text+4, 4, 8), (text+8, 8, 2), (text+8, 8, 4), (text+8, 8, 0x806),
        (text+24, 8, headers), (text+24, 8, symbols), (text+24, 8, names), (text+32, 8, huge),
    ):
        inspect(edited(offset, width, invalid), 2)
    # A weak function remains callable. Place the final byte of the
    # section table exactly at the 8 MiB limit to exercise high offsets.
    inspect(edited(start+4, 1, 34), 0)
    tail = 8388608-64*count
    large = edited(40, 8, tail).ljust(tail, b"\0")+raw[headers:headers+64*count]
    inspect(large, 0)
    inspect(large[:-1], 2)
    inspect(large+b"\0", 2)
    extra = work/"extra.o"
    extra.write_bytes(large)
    p = subprocess.run([cli, "run", *locked, "--c-object", extra], capture_output=True,
                       env=dict(os.environ, C100_CC="/missing/cc"), timeout=45)
    assert (p.returncode, p.stdout, p.stderr) == (42, b"done\n", b""), p

    # ld can resolve an imported function to this data symbol. The
    # planner must reject it before execution or publication.
    clean(CC, "-x", "c", "-c", "-", "-o", extra,
          data=b'int storage = 42; extern int c100_import_start __attribute__((alias("storage")));\n')
    inspect(extra.read_bytes(), 2)
    for command in ([cli, "build", *locked, "-o", app], [cli, "run", *locked]):
        out, err = run(*command, "--c-object", extra, status=2)
        assert not out and b"invalid x86-64 ELF adapter" in err
    # A C asm label can avoid a C identifier collision with the forced
    # header, so check compiled snapshots just like prebuilt ones.
    alias = work/"alias.c"
    alias.write_text('int storage __asm__("c100_import_start") = 42;\n')
    out, err = run(cli, "build", *locked, "-o", app, "--c-imports", alias, status=2)
    assert not out and b"invalid compiled adapter" in err
    assert app.read_bytes() == previous


def project_imports(work, cli, zero):
    """Match file and project C imports without weakening publication checks."""
    work.mkdir()
    planner = cli.with_name("c100-plan")
    for command, plan in (
            ("c-header --project root --locked pins", [5,3,5,0,"130:0",61,290,131]),
            ("llvm --project root --locked pins --c-imports", [6,3,5,0,"130:0",61,15,141,271,142,270]),
            ("lock --project root --entry --c-imports -o pins", [7,3,0,7,"130:0",66,68,237]),
            ("lock --project root --c-imports --entry --verify pins", [7,3,7,0,"130:0",68,237]),
            ("run --project root --c-declarations header --locked pins --c-object obj",
             [9,3,7,0,"268:5","127:9","130:0",61,290,128,8,129,12]),
            ("build --project root --c-imports source --c-object obj --opt 2 -o exec",
             [11,3,0,11,"127:7","128:5","130:0",61,290,128,9,129,11])):
        raw = ("\0".join(command.split())+"\0\0").encode()
        assert clean(planner, data=raw, isolated=True).split() == [str(v).encode() for v in plan]

    root, pins = work/"$app #1", work/"pins #1"
    root.mkdir()
    entry, lib, lock = root/"main.c100", root/"helper.c100", pins/"main.c100.lock"
    entry.write_text("module app; import helper; #extern_c i32 start(i32 n);"
                     "i32 main(){return start(helper.value());}")
    lib.write_text("module helper; pub i32 value(){return 40;}")
    adapter, header, obj = work/"@adapter $x.c", work/"@approved.h", work/"@object $x.o"
    adapter.write_text('#include <stdio.h>\nint32_t c100_import_start(int32_t n){puts("called");return n+2;}\n')
    graph = ["--project", root]
    pin = ["lock", *graph, "--entry", "--c-imports"]
    clean(cli, *pin, "-o", pins)
    clean(cli, *pin, "--verify", pins)
    clean(cli, "lock", entry, "--c-imports", "-o", work/"file.pin")
    assert lock.read_bytes() == (work/"file.pin").read_bytes()
    locked = [*graph, "--locked", pins]
    declaration = clean(zero, "c-header", entry, "--root", root)
    assert declaration == clean(cli, "c-header", *graph) == clean(cli, "c-header", *locked)
    header.write_bytes(declaration)
    clean(CC, *WARNINGS, "-include", header, "-c", adapter, "-o", obj)
    reference, product = work/"reference", work/"app"
    clean(zero, "build", entry, "--root", root, "--c-imports", adapter, "--opt", "0", "-o", reference)
    output = clean(reference, status=42)
    assert output == b"called\n"
    capture, module = work/"capture llc", work/"imports.ll"
    capture.write_text('#!/bin/sh\nset -eu\ncat > "$CAPTURE"\nexec "$REAL_LLC" "$@" < "$CAPTURE"\n')
    capture.chmod(0o700)
    with patch.dict(os.environ, C100_LLC=str(capture), REAL_LLC=LLC, CAPTURE=str(module)):
        clean(cli, "build", *locked, "--c-object", obj, "--opt", "0", "-o", product)
    with patch.dict(os.environ, C100_CC="/missing", C100_LLC="/missing", C100_LD="/missing"):
        for args in (graph, locked, [entry, "--root", root], [entry, "--locked", lock]):
            assert clean(cli, "emit-llvm", *args, "--c-imports") == module.read_bytes()
            check = ["check", *args, "--c-imports"]
            if args[0] == "--project":
                check.append("--entry")
            assert not clean(cli, *check)
            assert not clean(cli, *check, "--c-declarations", header)
            assert not run(cli, *check, "--json", status=2)[0]
            for invalid in (["--c-api"], ["--async", "main"], ["--print-result"], ["--export", "start"],
                            ["--c-imports"], ["--require-cert", "main", header], [adapter]):
                assert not run(cli, "llvm", *args, "--c-imports", *invalid, status=2)[0]
                assert not run(cli, *check, *invalid, status=2)[0]
    approved = ["--c-declarations", header]
    source, prebuilt = ["--c-imports", adapter], ["--c-object", obj]
    for level, flags in [("0", source), ("2", prebuilt)]:
        with patch.dict(os.environ, **({"C100_CC": "/missing/cc"} if flags == prebuilt else {})):
            assert clean(cli, "run", *locked, *approved, *flags, "--opt", level, status=42) == output
            clean(cli, "build", *graph, *flags, "-o", product, "--opt", level, *approved)
            assert clean(product, status=42) == output
    original = product.read_bytes()
    build = ["build", *locked, *prebuilt, *approved, "-o", product]
    for invalid in (["--root", root], ["--c-api"], ["--linux-loopback"], ["--async", "main"],
                    ["--print-result"], ["--cache", root], ["--require-cert", "main", header],
                    ["--export", "start"], approved, prebuilt):
        run(cli, *build, *invalid, status=2)
    for invalid in (["lock", *graph, "--c-imports", "-o", work/"denied"],
                    [*pin, "--c-imports", "--verify", pins], [*pin, "--c-api", "--verify", pins],
                    ["c-header", *graph, "--locked", lock], ["c-header", *locked, *source],
                    ["run", *graph, *approved], ["run", *graph, *source, *source],
                    ["build", *locked, *prebuilt, "-o", pins/"product"],
                    ["build", *locked, *source, "-o", adapter]):
        run(cli, *invalid, status=2)
    assert not (work/"denied").exists() and not (pins/"product").exists()
    check = ["check", *locked, "--entry", "--c-imports", *approved]
    header.write_bytes(declaration+b"/* stale */")
    assert b"C declarations differ" in run(cli, *check, status=2)[1]
    assert b"C declarations" in run(cli, *build, status=2)[1]
    header.write_bytes(declaration)
    for target in (entry, lock, obj):
        moved = target.with_suffix(".saved")
        target.rename(moved)
        target.symlink_to(moved)
        run(cli, *build, status=2)
        target.unlink()
        moved.rename(target)
    saved = lib.read_bytes()
    lib.write_bytes(saved.replace(b"40", b"41"))
    for args in ([*pin, "--verify", pins], ["c-header", *locked], ["llvm", *locked, "--c-imports"], check,
                 build, ["run", *locked, *source]):
        out, err = run(cli, *args, status=1)
        assert not out and b"E0304" in err, (args, out, err)
    lib.write_bytes(saved)
    # A late linker-side edit must prevent both execution and publication.
    wrapper = work/"edit after link"
    wrapper.write_text('#!/bin/sh\n"$REAL_LD" "$@" || exit 1\nprintf " " >> "$EDIT"\n')
    wrapper.chmod(0o700)
    for target in (entry, lock, lib):
        saved = target.read_bytes()
        with patch.dict(os.environ, REAL_LD=os.environ.get("C100_LD") or "ld",
                        EDIT=str(target), C100_LD=str(wrapper)):
            for args in (build, ["run", *locked, *prebuilt]):
                out, err = run(cli, *args, status=1 if target == lib else 2)
                assert not out and err and product.read_bytes() == original
                target.write_bytes(saved)
    # Successful but missing worker output must not pass as a header.
    # A real header stays private if the entry changes during generation.
    proxy = work/"bin"
    proxy.mkdir()
    for tool in (cli, planner):
        (proxy/tool.name).write_bytes(tool.read_bytes())
        (proxy/tool.name).chmod(0o700)
    driver = proxy/"c100-ir"
    driver.write_text('#!/bin/sh\nif [ "$1" = "$INTERCEPT" ]; then\n'
                      '  [ -n "$EDIT" ] || exit 0\n'
                      '  "$REAL" "$@" || exit 1\n  printf " " >> "$EDIT"\n  exit 0\nfi\n'
                      'exec "$REAL" "$@"\n')
    driver.chmod(0o700)
    saved = entry.read_bytes()
    for command, mode, empty in ((["c-header", *locked], "--c-header-project-locked", b"missing C declarations"),
                                 (check, "--c-header-project-locked", b"missing C declarations"),
                                 (check, "--c-imports-project-locked", b"missing C ABI module"),
                                 (["llvm", *locked, "--c-imports"], "--c-imports-project-locked", b"missing C ABI module")):
        for edit in ("", str(entry)):
            with patch.dict(os.environ, REAL=str(cli.with_name("c100-ir")), EDIT=edit, INTERCEPT=mode):
                out, err = run(proxy/"c100", *command, status=2)
                assert not out and (b"entry changed" if edit else empty) in err
            entry.write_bytes(saved)
    with patch.dict(os.environ, REAL=str(cli.with_name("c100-ir")), EDIT=str(header),
                    INTERCEPT="--c-imports-project-locked"):
        out, err = run(proxy/"c100", *check, status=2)
        assert not out and b"C declarations changed" in err and header.read_bytes() == declaration+b" "
        header.write_bytes(declaration)
    # A header-only file can omit main. A project must have a valid entry.
    entry.write_text("module app; #extern_c i32 start(i32 n);")
    assert clean(cli, "c-header", entry)
    assert not run(cli, "check", entry, "--c-imports", status=1)[0]
    assert not run(cli, "c-header", *graph, status=1)[0]
    rejected = work/"no-entry"
    run(cli, *pin, "-o", rejected, status=1)
    assert not rejected.exists() and product.read_bytes() == original
    print("Project C imports passed differential header, execution, lock and publication checks")


def installed(work, cli, zero):
    work.mkdir()
    src, dep, pin = work/"app.c100", work/"lib dir", work/"deps.lock"
    dep.mkdir()
    lib = dep/"helper.c100"
    lib.write_text("module helper; pub i32 value(){return 40;}")
    root = ("module demo; import helper; #extern_c i32 start(i32 x); "
            "i32 main(){ return start(helper.value()); }\n")
    src.write_text(root)
    adapter, header = work/"@bridge $x.c", work/"imports.h"
    obj, app = work/"@object $y", work/"saved"
    code = """
#include <stdlib.h>
#include <stdio.h>
static _Thread_local int delta=2;
static void done(void) { puts("done"); }
int32_t c100_import_start(int32_t x){
    if(atexit(done)) return -1;
    return x+delta;
}
"""
    adapter.write_text(code)
    graph = [src, "--root", dep]
    clean(cli, "lock", *graph, "--c-imports", "-o", pin)
    locked = [*graph, "--locked", pin]
    header.write_bytes(clean(cli, "c-header", *locked))
    assert header.read_bytes() == clean(zero, "c-header", *graph)
    clean(CC, *WARNINGS, "-include", header, "-c", adapter, "-o", obj)
    expected = b"done\n"
    source = ["--c-imports", adapter]
    prebuilt = ["--c-object", obj]
    for opt in ("0", "2"):
        for flags in (source, prebuilt):
            assert clean(cli, "run", *locked, *flags, "--opt", opt, status=42) == expected
            clean(cli, "build", *graph, *flags, "-o", app, "--opt", opt)
            assert clean(app, status=42) == expected
    previous = app.read_bytes()
    reviewed = work/"@review $z.h"
    contract = header.read_bytes()
    reviewed.write_bytes(contract)
    check = ["--c-declarations", reviewed]
    with patch.dict(os.environ, C100_CC="/missing/cc"):
        assert clean(cli, "run", *locked, *check, *prebuilt, status=42) == expected
        clean(cli, "build", *graph, *prebuilt, *check, "-o", work/"pinned app")
        assert clean(work/"pinned app", status=42) == expected
    assert clean(cli, "run", *graph, *check, *source, status=42) == expected
    guarded = [cli, "build", *locked, "-o", app, *check]
    for malformed in (b"", contract[:-1], contract+b"\0", contract+b"/* extra */\n",
                      contract.replace(b"int32_t a0", b"uint32_t a0"),
                      contract.replace(b"int32_t a0", b"void")):
        assert malformed != contract
        reviewed.write_bytes(malformed)
        for flags in (source, prebuilt):
            out, err = run(*guarded, *flags, status=2)
            assert not out and b"C declarations" in err and app.read_bytes() == previous
    reviewed.unlink()
    reviewed.symlink_to(header)
    run(*guarded, *prebuilt, status=2)
    reviewed.unlink()
    with reviewed.open("wb") as invalid:
        invalid.truncate(8388609)
    run(*guarded, *prebuilt, status=2)
    reviewed.write_bytes(contract)
    alias = work/"alias"
    os.link(reviewed, alias)
    for target in (alias, reviewed):
        run(cli, "build", *graph, *prebuilt, *check, "-o", target, status=2)
        assert reviewed.read_bytes() == contract
    for extra in ([], [*prebuilt, *check], [*source, "--c-declarations"]):
        run(*guarded, *extra, status=2)
    run(cli, "check", *graph, *check, status=2)
    run(cli, "lock", *graph, *check, "--c-imports", "-o", app, status=2)
    # The linker runs after the snapshot. Its output must stay private
    # if another process replaces the contract before publication.
    wrapper = work/"late edit"
    wrapper.write_text('#!/bin/sh\n"$REAL_LD" "$@" || exit 1\nprintf changed > "$HEADER"\n')
    wrapper.chmod(0o700)
    with patch.dict(os.environ, REAL_LD=os.environ.get("C100_LD") or "ld",
                    HEADER=str(reviewed), C100_LD=str(wrapper)):
        out, err = run(*guarded, *prebuilt, status=2)
        assert not out and b"C declarations changed" in err and app.read_bytes() == previous
    reviewed.write_bytes(contract)
    # File adapters must honor the same C100 graph after linking as
    # project adapters, including the object-only path without a header.
    wrapper.write_text('#!/bin/sh\nset -eu\n"$REAL_LD" "$@"\nprintf " " >> "$EDIT"\n')
    for args, targets in (([*locked, *prebuilt], (src, pin, lib)),
                          ([*locked, *source], (pin,)),
                          ([*graph, *source], (lib,)),
                          ([*graph, *prebuilt, *check], (src,))):
        for target in targets:
            saved = target.read_bytes()
            with patch.dict(os.environ, REAL_LD=os.environ.get("C100_LD") or "ld",
                            EDIT=str(target), C100_LD=str(wrapper), TMPDIR=str(work)):
                for command in (["build", *args, "-o", app], ["run", *args]):
                    try:
                        out, err = run(cli, *command, status=2)
                        assert not out and err and app.read_bytes()==previous
                        assert target.read_bytes()==saved+b" " and not list(work.glob(".c100.*"))
                    finally:
                        target.write_bytes(saved)
    assert clean(cli, "run", *locked, *prebuilt, status=42) == expected
    # The C100 entry must already be frozen while staging the adapter.
    tools = work/"copy tools"
    tools.mkdir()
    copier = tools/"cp"
    copier.write_text("""#!/bin/sh
set -eu
"$REAL_CP" "$@"
case "$4" in */adapter.o) printf " " >> "$EDIT" ;; esac
""")
    copier.chmod(0o700)
    with patch.dict(os.environ, PATH=str(tools)+os.pathsep+os.environ["PATH"],
                    EDIT=str(src), REAL_CP=shutil.which("cp")):
        out, err = run(cli, "build", *locked, *prebuilt, "-o", app, status=2)
        assert not out and b"source changed" in err and app.read_bytes()==previous
        assert src.read_bytes()==root.encode()+b" "
        src.write_text(root)
    installed_adapter_symbols(work, cli, locked, obj, app)
    # A separately selected provider is only linked for a trusted adapter.
    consumer = work/"consumer.c"
    consumer.write_text("extern int32_t provider(int32_t);\n"
                        "int32_t c100_import_start(int32_t n){return provider(n);}\n")
    provider = work/"provider.o"
    clean(CC, "-x", "c", "-c", "-", "-o", provider,
          data=b"int delta=2; int provider(int x){return x+delta;}\n")
    clean(cli, "run", *locked, "--c-imports", consumer, "--c-object", provider, status=42)
    # The extra object may own the import and the source may reference it.
    reference = work/"reference.c"
    reference.write_text("int probe(void){return c100_import_start(40);}")
    assert clean(cli, "run", *locked, "--c-imports", reference, *prebuilt, status=42) == expected
    build = [cli, "build", *locked, "-o", app]
    run(*build, "--c-imports", consumer, status=2)
    adapter.write_text(code.replace("int32_t x", "uint32_t x"))
    run(*build, *source, status=2)
    adapter.write_text(code)
    lib.write_text(lib.read_text().replace("40", "38"))
    for flags in (source, prebuilt):
        assert run(*build, *flags, status=1)[1].startswith(b"E0304 at ")
    assert run(*guarded, *prebuilt, status=1)[1].startswith(b"E0304 at ")
    assert run(cli, "c-header", *locked, status=1)[0] == b""
    lib.write_text(lib.read_text().replace("38", "40"))
    for flags in (source, prebuilt):
        run(cli, "build", *graph, *flags, "-o", flags[1], status=2)
        for invalid in (flags, ["--print-result"], ["--async", "task"], ["--linux-loopback"], ["--c-api"]):
            run(*build, *flags, *invalid, status=2)
    bad = work/"bad.o"
    for data in (b"SECTIONS {}", b"\x7fELF", obj.read_bytes()[:18]+b"\xb7"+obj.read_bytes()[19:]):
        bad.write_bytes(data)
        run(*build, "--c-object", bad, status=2)
    bad.unlink()
    bad.symlink_to(obj)
    run(*build, "--c-object", bad, status=2)
    assert app.read_bytes() == previous
    src.write_text(root.replace("return start(helper.value());", "i32 x=start(helper.value());return x/0;"))
    for flags in (source, prebuilt):
        out, err = run(cli, "run", *locked, *flags, status=101)
        assert out == expected and err.startswith(b"T0002 at ["), (out, err)
    print("Standalone CLI foreign objects, explicit adapters, CRT, locks and rollback passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream", type=Path, required=True)
    parser.add_argument("--zero", type=Path, required=True)
    parser.add_argument("--cli", type=Path)
    args = parser.parse_args()
    stream, zero = args.stream.resolve(strict=True), args.zero.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="native imports ") as folder:
        work = Path(folder)
        if args.cli:
            installed(work/"cli", args.cli.resolve(strict=True), zero)
            project_imports(work/"project", args.cli.resolve(strict=True), zero)
            installed_exports(work/"exports", args.cli.resolve(strict=True), stream, zero)
            installed_views(work/"views", args.cli.resolve(strict=True), stream, zero)
        negatives(work, stream, zero)
        mismatches(work, stream, zero)
        floating_environment(work, stream, zero)
        positives(work, stream, zero)
        scratch_budget(work, stream, zero)
    print("Standalone C imports passed header, register, adapter, view, trap and rejection checks")


if __name__ == "__main__":
    main()
