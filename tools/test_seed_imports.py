"""Seed C import declarations, checked calls, ABI, effects and publication."""
import os
from pathlib import Path
import tempfile

from test_imports import SAMPLE, ADAPTER, SOURCE, CODE
from test_seed_borrowed import BUILD, NO_TOOLS, STAGES, check, run

ZERO, *SEEDS = STAGES
CALLBACKS = """module callbacks;
type Action = fn(i32) -> i32 #effects(alloc,external,block,io,clock,random,foreign);
#extern_c i32 step(i32 x);
#extern_c u32 bits(f32 x);
#extern_c f64 keep(f64 x);
#extern_c bool separate(slice<u8> a, slice<u8> b);
#extern_c void duplicate(slice_mut<u32> values);
#effects(alloc,external,block,io,clock,random,foreign) i32 apply(Action f){return f(40);}
i32 main(){
  Action callback=step;
  #check(apply(callback)==42);
  #check(bits(f32_from_bits(2143289357))==2143289357);
  #check(f64_bits(keep(-0.0))==9223372036854775808);
  u8[3] bytes=[1,2,3];
  #check(separate(view(bytes,1,3),view(bytes,1,3)));
  u32[3] v=[1,2,3];
  duplicate(view_mut(v,1,3));
  #check(v[0]==1 && v[1]==4 && v[2]==6);
  return 0;
}
"""
CALLBACK_CODE = r"""
#include <string.h>
int32_t c100_import_step(int32_t x) { return x+2; }
uint32_t c100_import_bits(float x) { uint32_t u; memcpy(&u,&x,sizeof u); return u; }
double c100_import_keep(double x) { return x; }
_Bool c100_import_separate(const uint8_t *a, size_t n, const uint8_t *b, size_t m) {
    return a!=b && n==2 && m==2 && a[0]==b[0] && a[1]==3;
}
void c100_import_duplicate(uint32_t *p, size_t n) { while (n) p[--n]*=2; }
"""


def headers(src):
    check(src)
    units = {run(cc, "c-header", src, env=NO_TOOLS)[0] for cc in STAGES}
    assert len(units) == 1, units
    return units.pop()


def exercise(src, adapter, exe):
    headers(src)
    for cc in SEEDS:
        # A prototype is valid in a library check. Native publication
        # requires an explicit C input. No header leaks through emit-c.
        assert not run(cc, "emit-c", src, status=1, env=NO_TOOLS)[0]
        for opt in ("0", "2"):
            run(cc, "build", src, "--c-imports", adapter, "--opt", opt, "-o", exe)
            assert run(exe, env=NO_TOOLS) == (b"", b"")


def refusals(src, adapter, exe):
    before = exe.read_bytes()
    src.write_text(SOURCE)
    for cc in SEEDS:
        for wrong in (CODE.replace("int8_t b,", "uint8_t b,"),
                      CODE.replace("float *floats", "double *floats"),
                      CODE.replace("c100_import_negate", "unrelated")):
            adapter.write_text(wrong)
            run(cc, "build", src, "--c-imports", adapter, "-o", exe, status=2)
            assert exe.read_bytes() == before
        adapter.write_text(CODE)
        for original in (src, adapter):
            alias = exe.with_name("alias")
            os.link(original, alias)
            run(cc, "build", src, "--c-imports", adapter, "-o", alias, status=2)
            alias.unlink()
        for args, status in [([], 1), (["--c-imports", adapter], 2),
                             (["--c-imports", adapter, "--host", "bootstrap/host.c"], 2),
                             (["--c-imports", adapter, "--async", "run"], 2),
                             (["--c-imports", adapter, "--locked", "no-lock"], 2)]:
            run(cc, "build", src, *args, "-o", exe, status=status, env=NO_TOOLS)
            assert exe.read_bytes() == before
        for text in ["module local;i32 main(){return 0;}", SOURCE+"async i32 task(){return 2;}"]:
            src.write_text(text)
            run(cc, "build", src, "--c-imports", adapter, "-o", exe, status=1, env=NO_TOOLS)
            assert exe.read_bytes() == before
        src.write_text(SOURCE)
    assert not list(exe.parent.glob(".c100-seed-*"))


def rejects(src):
    cases = {
        "E0100": ["pub #extern_c i32 f();", "#extern_c async i32 f();",
                  "#extern_c i32 f() {return 1;}", "#extern_c #effects() i32 f();",
                  "#extern_c i32 f<T>(T x);", "#extern_c i32 f() #ensures(result==3);"],
        "E0302": ["#extern_c i32 f(); #extern_c i32 f();", "#extern_c i32 g(i32 v,i32 v);"],
        "E0400": ["#extern_c i32 main();", "#extern_c i32 f(i32* p);", "#extern_c void f(void x);",
                  "#extern_c own i32* f();", "#extern_c i32 f(Option<u8> a);",
                  "pub struct Data{u8[2] bytes;};#extern_c void f(Data d);",
                  "pub struct Empty{};#extern_c Empty f();",
                  "struct Hidden{ i32 code; };#extern_c i32 f(slice<Hidden> p);",
                  "pub enum E{A};#extern_c E f();", "#extern_c void " + "x"*128 + "();"],
        "E0500": ["#extern_c slice<u8> f();", "#extern_c void f(own i32* x);",
                  "#extern_c void f(slice_mut<u8> a, slice<u8> b);"
                  "void g(){u8[2] x=[1,2];f(view_mut(x,0,2),view(x,0,2));}"],
        "E0600": ["#extern_c i32 f();type C=fn()->i32 #pure;i32 main(){C c=f;return c();}",
                  "#extern_c i32 f();#pure i32 main(){auto c=f;return c();}"],
        "E0700": ["#extern_c i32 f();#terminates i32 main(){return f();}"]
    }
    for flag in ["#pure", "#noblock", "#noalloc", "#effects(foreign)",
                 "#effects(alloc,external,block,io,clock,random)"]:
        cases["E0600"].append("#extern_c i32 f();i32 g(){return f();}"+flag+" i32 main(){return g();}")
    for code, texts in cases.items():
        for text in texts:
            src.write_text("module bad;" + text)
            check(src, code)
            for cc in SEEDS:
                assert not run(cc, "c-header", src, status=1, env=NO_TOOLS)[0]
    src.with_name("foreign.c100").write_text("module foreign;#extern_c i32 f();")
    src.write_text("module local; import foreign; i32 main(){return 0;}")
    check(src, "E0400")


def bounds(src):
    for n in (32, 33):
        params = ",".join(f"u8 a{i}" for i in range(n))
        src.write_text("module parameters; #extern_c void f("+params+");")
        if n == 32:
            headers(src)
        else:
            check(src, "E0400")
    src.write_text("module functions;" + "".join(f"#extern_c i32 f{i}();" for i in range(64)))
    headers(src)
    src.write_text(src.read_text()+"#extern_c i32 extra();")
    check(src, "E0400")
    records = "".join(f"pub struct S{i}{{u8 field;}};" for i in range(65))
    declarations = "".join(f"#extern_c S{2*i} f{i}(S{2*i+1} data);" for i in range(32))
    src.write_text("module types;" + records + declarations)
    headers(src)
    src.write_text(src.read_text()+"#extern_c S64 extra();")
    check(src, "E0400")
    fields = "".join(f"u8 x{i};" for i in range(64))
    src.write_text("module wide;pub struct Wide{"+fields+"};#extern_c Wide f();")
    assert b"C100_RECORD_Wide_FIELD_COUNT 64" in headers(src)


def layout(src):
    # The second header has to check the type and field count even if
    # the first one already defined the C record tag. Same sizeof here.
    def generate(extra):
        src.write_text("module pair;pub struct P {u64 x;"+extra+"};#extern_c P f();")
        return headers(src)

    cc = os.environ.get("CC", "cc")
    unit = src.with_suffix(".c")
    original = generate("i8 y;")
    for extra, status in [("i8 y;", 0), ("u8 y;", 1), ("i8 y;u8 z;", 1)]:
        unit.write_bytes(generate(extra) + original)
        run(cc, "-std=c11", "-fsyntax-only", unit, status=status)


def staging(root):
    # Ordinary seed arrays are much smaller than the ABI safety bound.
    # Check the shared allocation helper at the exact limit and one over.
    src, exe = root/"bound.c", root/"bound"
    src.write_text("""
int main(int argc, char **argv) {
    (void)argv;
    c100_views views = {.start=7,.end=19};
    void *empty = c100_stage_view(&views,0,64,1);
    void *rows = c100_stage_view(&views,16384,64,64);
    if (!empty || !rows || views.used != 2 || views.cells != 1048576) return 1;
    if (argc > 1) (void)c100_stage_view(&views,1,1,1);
    c100_release_views(&views);
    return views.used != 0;
}
""")
    run(os.environ.get("CC","cc"), "-std=c11", "-DC100_IMPORTS", "-include",
        "compiler/seed_rt.h", src, "-o", exe)
    run(exe)
    assert run(exe, "over", status=101)[1] == b"T0007 at [7,19)\n"


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed C adapter ") as tmp:
        folder = Path(tmp)
        src, adapter, exe = folder/"input.c100", folder/"@tag 'adapter.c", folder/"app"
        exercise(SAMPLE, ADAPTER, exe)
        for text, code in [(SOURCE, CODE), (CALLBACKS, CALLBACK_CODE)]:
            src.write_text(text)
            adapter.write_text(code)
            exercise(src, adapter, exe)
        refusals(src, adapter, exe)
        rejects(src)
        bounds(src)
        layout(src)
        staging(folder)
    print("Seed C import ABI, contracts, views, effects and rollback checks passed")


if __name__ == "__main__":
    main()
