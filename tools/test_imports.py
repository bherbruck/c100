"""Exercise explicit C imports at the compiler, ABI and publication boundaries."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if __name__=="__main__" and len(sys.argv)>1 else ROOT/"build/c100").resolve()
SAMPLE = ROOT/"examples/c-imports/samples.c100"
ADAPTER = ROOT/"examples/c-imports/adapter.c"
SOURCE = """module probe;
pub struct Pair { i8 k; f32 f; u64 x; bool b; };
#extern_c void initialize();
#extern_c i64 combine(u8 a, i8 b, i16 c, u16 d, i32 e, u32 f, i64 g, u64 h, isize i, usize j, bool k);
#extern_c Pair update(Pair p, slice_mut<Pair> items, slice<i16> values, slice_mut<f32> numbers);
#extern_c f32 negate(f32 x);
#extern_c bool ready();
#extern_c i32 empty(slice<u8> a);
i32 main() {
    initialize();
    #check(ready());
    #check(combine(255,-128,-32768,65535,-2147483648,4294967295,-9223372036854775808,
                   18446744073709551615,-3,4,true)==-9223372036854775808);
    auto negative=negate(0.0);
    #check(f32_bits(negative)==2147483648);
    Pair first=Pair{k:-8,f:0.25,x:42,b:true};
    Pair[3] rows=[first,first,first];
    i16[2] data=[-10,12];
    f32[2] floats=[0.5,1.0];
    Pair ans=update(first,view_mut(rows,1,3),view(data,0,2),view_mut(floats,0,2));
    #check(ans.b && ans.k==-10 && ans.f==0.25 && ans.x==42);
    #check(rows[0].k==-8 && rows[1].k==12 && rows[2].k==-8);
    #check(rows[1].f==5.0 && !rows[1].b && rows[1].x==18446744073709551615);
    #check(floats[0]==0.5 && floats[1]==2.0);
    u8[1] byte=[0];
    #check(empty(view(byte,0,0))==1);
    return 0;
}
"""
CODE = """
static int state;
void c100_import_initialize(void){ state=3; }
_Bool c100_import_ready(void){ return state==3; }
int64_t c100_import_combine(uint8_t a,int8_t b,int16_t c,uint16_t d,int32_t e,uint32_t f,
                           int64_t g,uint64_t h,ptrdiff_t i,size_t j,_Bool k){
    return a==255 && b==-128 && c==INT16_MIN && d==UINT16_MAX && e==INT32_MIN &&
        f==UINT32_MAX && g==INT64_MIN && h==UINT64_MAX && i==-3 && j==4 && k ? g : 1;
}
c100_record_Pair c100_import_update(c100_record_Pair p,c100_record_Pair *rows,size_t n,
                                    const int16_t *data,size_t m,float *floats,size_t count) {
    if(n!=2 || m!=2 || count!=2 || !p.field_b || rows[1].field_x!=42) return p;
    p.field_k=(int8_t)data[0];
    rows[0].field_k=(int8_t)data[1];
    rows[0].field_x=UINT64_MAX;
    rows[0].field_f=5.0f;
    rows[0].field_b=0;
    floats[1]*=2.0f;
    return p;
}
float c100_import_negate(float x){ return -x; }
int32_t c100_import_empty(const uint8_t *p,size_t n){ return n==0 && p!=NULL; }
"""


def run(*cmd, status=0, env=None):
    p=subprocess.run(cmd,cwd=ROOT,capture_output=True,text=True,timeout=60,env=env)
    assert p.returncode==status,(cmd,p.returncode,p.stdout[:500],p.stderr[:500])
    return p.stdout


def exercise(work):
    source, adapter, exe = work/"main.c100",work/"source files.c",work/"app"
    source.write_text(SOURCE)
    adapter.write_text(CODE)
    for src, host in [(SAMPLE,ADAPTER),(source,adapter)]:
        index=json.loads(run(CC,"index",src))
        assert any(s["name"]=="main" and s["effects"]==487 for s in index["symbols"])
        header=work/"adapter.h"
        header.write_text(run(CC,"c-header",src))
        run(os.environ.get("CC","cc"),"-std=c11","-Wall","-Werror","-include",header,
            "-fsyntax-only",host)
        for opt in ("0","2"):
            run(CC,"build",src,"--opt",opt,"--c-imports",host,"-o",exe)
            run(exe)
    saved=exe.read_bytes()
    for wrong in (CODE.replace("int8_t b,","uint8_t b,"),CODE.replace("float *floats","double *floats"),
                  CODE.replace("c100_import_negate","unrelated"),CODE.replace("int32_t e,","int64_t e,")):
        adapter.write_text(wrong)
        run(CC,"build",source,"--c-imports",adapter,"-o",exe,status=2)
        assert exe.read_bytes()==saved
    adapter.write_text(CODE)
    for original in (adapter,source):
        alias=work/"alias"
        os.link(original,alias)
        run(CC,"build",source,"--c-imports",adapter,"-o",alias,status=2)
        assert alias.read_bytes()==original.read_bytes()
        alias.unlink()
    denied=dict(os.environ,C100_CLANG="/missing/compiler")
    for flags in [[],["--shared"],["--freestanding"],["--c-imports",adapter,"--cache",work]]:
        run(CC,"build",source,*flags,"-o",exe,status=2 if "--cache" in flags else 1,env=denied)
        assert exe.read_bytes()==saved
    run(CC,"run",source,status=1)
    run(CC,"eval",source,"main",status=1)
    for bad in ["pub #extern_c i32 f();", "#extern_c i32 main();",
                "#extern_c i32 f() {return 1;}", "#extern_c #pure i32 f();",
                "#extern_c async i32 f();","#extern_c i32 f() #ensures(result==3);",
                "#extern_c i32 f(i32* p);","#extern_c slice<u8> f();",
                "struct Pair{i32 n;};#extern_c Pair f();",
                "pub struct Data{u8[2] a;};#extern_c Data f();",
                "#extern_c i32 f(); #pure i32 g(){return f();}",
                "#extern_c i32 f(); #noalloc i32 g(){return f();}",
                "#extern_c i32 f(); #noblock i32 g(){return f();}",
                "#extern_c i32 f(); #effects(foreign) i32 g(){return f();}",
                "#extern_c void f(slice_mut<u8> a, slice<u8> b); void g(){u8[2] x=[1,2];"
                "f(view_mut(x,0,2),view(x,0,2));}"]:
        source.write_text("module negatives;"+bad)
        report=json.loads(run(CC,"check",source,"--json",status=1,env=denied))
        assert report["diagnostics"], (bad,report)
    source.write_text("module ordinary; i32 main(){return 0;}")
    run(CC,"build",source,"--c-imports",adapter,"-o",exe,status=1,env=denied)
    assert exe.read_bytes()==saved


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="C100 imports ") as tmp:
        exercise(Path(tmp))
    print("C imports passed ABI, layouts, effects, views, incompatible definition and rollback checks")
