"""Compare fixed-size arrays and precise bounds traps across the interpreter and self-hosted stages."""
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=30)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def check(path, code=None, stages=STAGES):
    results = set()
    for cc in stages:
        p = run(cc, "check", path, "--json", status=int(bool(code)))
        data = json.loads(p.stdout)
        assert data["ok"] == (not code), data
        if code:
            d = data["diagnostics"][0]
            assert d["code"] == code, (cc, path.read_text(), d)
            results.add((data["revision"], d["file"], d["start"], d["end"]))
        else:
            results.add(data["revision"])
    assert len(results) == 1, (path.read_text(), results)


def compare(path, out, status=0, trap=None):
    check(path)
    vm = run(STAGES[0], "run", path, status=status)
    if trap:
        assert trap in vm.stderr, vm
    units = {run(cc, "emit-c", path).stdout for cc in STAGES[1:]}
    assert len(units) == 1 and b"typedef struct{" in units.pop(), path
    for cc, opt in zip(STAGES[2:], ("0", "2")):
        run(cc, "build", path, "--opt", opt, "-o", out)
        native = run(out, status=status)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (native, vm)


LIB = """module lib.math;
pub type Buffer = u8[3];
pub type Shift = fn(u8[3] x)->Buffer #pure #requires(x.len==3) #ensures(result.len==x.len);
pub #pure u8[3] next(Buffer a) #requires(a.len==3) #ensures(result.len==a.len) {
    usize i=0;
    while(i<a.len) { a[i]=a[i]+1; i=i+1; }
    return a;
}
pub enum Kind {Count, Price};
pub struct Entry {Kind unit; i32 quantity;};
"""

APP = """module app;
import lib.math;
type Local=math.Buffer;
i32 main() {
    const Local a=[1,39,3];
    auto b=a;
    b[1]=b[1]+2;
    math.Shift f=math.next;
    u8[3] c=f(b);
    #check(a[1]==39 && b[1]==41);
    #check(f([1,2,254])[2]==255);
    math.Entry[2] rows=[
        math.Entry{unit:math.Kind.Count,quantity:1},
        math.Entry{unit:math.Kind.Price,quantity:3}
    ];
    auto copy=rows;
    rows[0].quantity=rows[1].quantity;
    #check(copy[0].quantity==1 && rows[0].quantity==3);
    rows[0]=rows[1];
    #check(rows[0].unit==math.Kind.Price);
    b=c;
    return cast<i32>(b[1]);
}
"""

SCOPES = """module scopes;
i32 main(){
    while([true,false][1]){return 1;}
    auto flags=[true,false];
    #check(flags.len==2 && flags[0] && !flags[1]);
    if(false){auto first=[1,2];#check(first[0]==1);}
    else {auto second=[3,4];#check(second[1]==4);}
    auto n=[0,42];
    #check(n[1]==42 || n[2]==0);
    #check(!(false && n[999]==1));
    i16 typed=-123;
    auto values=[-32768,typed,32767];
    #check(values[0]==-32768);
    u64[2] big=[18446744073709551615,42];
    #check(big[1]==42 && big[0]>big[1]);
    return n[1];
}
"""

with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed arrays ") as tmp:
    work = Path(tmp)
    path, out = work / "main.c100", work / "app"
    compare(ROOT / "examples/seed_arrays.c100", out)
    (work / "lib").mkdir()
    library = work / "lib/math.c100"
    library.write_text(LIB)
    path.write_text(APP)
    compare(path, out, 42)
    library.write_text(LIB.replace("a[i]=a[i]+1", "a[i]=a[a.len]+1"))
    compare(path, out, 101, b"T0006")
    library.write_text(LIB)
    path.write_text(SCOPES)
    compare(path, out, 42)

    # The first inferred matrix with three rows has type 3301378.
    # Its file-wide C typedef starts at late slot 28722. These two
    # names hash to that same slot in the completed root index.
    # Force lookup of both the displaced name and the next probe,
    # then redeclare the matrix in a different function.
    filler = "".join(f"i32 padding{i}(){{return {i};}}" for i in range(140))
    matrix = "auto rows=[[10,11],[12,13],[14,15]];"
    prefix = ("module overlap;" + filler +
              "i32 A0Ik(i32 x){return x+10;}i32 AVbE(i32 x){return x+17;}"
              "i32 answer(){" + matrix + "return A0Ik(AVbE(rows[2][1]));}")
    path.write_text(prefix + "i32 main(){" + matrix + "return answer()+rows[0][0]-10;}")
    compare(path, out, 42)
    for bad, code in [("return BUMa(0);", "E0301"), ("i32 AVbE=0;return 0;", "E0302"),
                      ("return A0Ik();", "E0400")]:
        path.write_text(prefix + "i32 main(){" + bad + "}")
        check(path, code)
        for stage in STAGES[1:]:
            failure = run(stage, "emit-c", path, status=1)
            assert code.encode() in failure.stderr and not failure.stdout, failure

    items = ",".join(str(i) for i in range(256))
    path.write_text("module limit; i32 main(){u8[256] bytes=[" + items + "];"
                    "bytes[255]=42;#check(bytes.len==256);return cast<i32>(bytes[255]);}")
    compare(path, out, 42)

    # Packing a u8 buffer must retain the entire length, including the
    # partial final word just beyond the original single-byte limit.
    for n in (257, 512, 513, 768, 769, 1000, 1025, 1536, 1793, 2048, 2049, 2305, 3841, 4096, 4097, 7937):
        values = ",".join(str(i % 256) for i in range(n))
        path.write_text(f"module limit;type Buf=u8[{n}];i32 main(){{Buf a=[{values}];"
                        f"#check(a.len=={n} && a[{n-1}]=={(n-1)%256});"
                        "a[a.len-1]=42;return cast<i32>(a[a.len-1]);}")
        compare(path, out, 42)

    # Two full literal tables once exhausted 1024 temporaries. Their
    # aggregate storage still counts, so four tables must be rejected.
    tables = [f"u64[256] tab{i}=[{items}];" for i in range(4)]
    path.write_text("module tables; i32 main(){" + "".join(tables[:2]) +
                    "u64[2] limits=[00042,18446744073709551615];"
                    "#check(limits[1]==18446744073709551615);"
                    "return cast<i32>(tab0[0]+tab1[1]+limits[0]-1);}")
    compare(path, out, 42)
    path.write_text("module tables; i32 main(){" + "".join(tables) + "return 0;}")
    check(path, "E0200", STAGES[1:])

    # Evaluate the base before its index, then check the index before
    # producing a store value. Length queries still evaluate the base.
    for body, trap in [
        ("auto x=a[2];", b"T0006"),
        ("usize i=18446744073709551615; a[i]=1;", b"T0006"),
        ("a[a.len]=1/0;", b"T0006"),
        ("a[0-1]=0;", b"T0001"),
        ("auto x=a[1/0];", b"T0002"),
        ("auto x=[fail(),1/0][3];", b"T0003"),
        ("auto x=[1/0,fail()].len;", b"T0002"),
        ("auto x=[1/0,0][0-1];", b"T0002"),
    ]:
        path.write_text("module bad; i32 fail(){#check(false);return 0;}"
                        "i32 main(){auto a=[1,2];" + body + "return 0;}")
        compare(path, out, 101, trap)

    for body, code in [
        ("auto a=[];", "E0100"),
        ("auto a=[1,];", "E0100"),
        ("auto a=[1,true];", "E0400"),
        ("auto a=[true,1];", "E0400"),
        ("i32[0] a=[1];", "E0400"),
        ("i32[-1] a=[1];", "E0100"),
        ("auto a=[1,2];auto x=a[true];", "E0400"),
        ("auto a=[1,2];auto x=a[-1];", "E0400"),
        ("auto a=[1];i32 i=0;a[i]=2;", "E0400"),
        ("auto a=[1];auto x=a[18446744073709551616];", "E0401"),
        ("auto x=1;auto a=x[0];", "E0400"),
        ("const auto a=[1];a[0]=2;", "E0400"),
        ("auto a=[1,2];a.len=0;", "E0400"),
        ("i32[1] a=[1,2];", "E0400"),
        ("u8[2] a=[1,256];", "E0401"),
        ("u64[1] a=[18446744073709551616];", "E0401"),
        ("i8[1] a=[128];", "E0401"),
        ("bool[2] a=[1,0];", "E0400"),
        ("auto a=[1];auto b=[2,3];a=b;", "E0400"),
        ("auto a=[1];#check(a==a);", "E0400"),
        ("auto a=[1];auto b=a.wrong;", "E0400"),
        ("auto a=[1,2];u8[2] b=a;", "E0400"),
        ("auto a=[[1,2],[3]];", "E0400"),
        ("auto a=[[1,2],[3,4]];a[1]=[5];", "E0400"),
        ("auto a=[[1],[2]];auto r=view(a[1],0,1);a[1][0]=3;#check(r[0]==2);", "E0500"),
        ("auto a=cast<i32>([1]);", "E0400"),
    ]:
        path.write_text("module demo; i32 main(){" + body + "return 0;}")
        check(path, code)

    for decl, code in [
        ("type Row=u8[1];type Rows=Row[2];void f(){Rows r=[[1],[256]];}", "E0401"),
        ("type A=i32[0];", "E0400"),
        ("type A=void[1];", "E0400"),
        ("type A=i32[18446744073709551615];", "E0400"),
        ("type A=i32[18446744073709551616];", "E0401"),
        ("const i32[1] A=[1];", "E0400"),
        ("i32 f(i32[2] a) #requires(a[0]==1){return 0;}", "E0400"),
        ("i32 f() #requires([1].len==1){return 0;}", "E0400"),
        ("type Fn=fn(i32[2])->i32; i32 f(i32[3] a){return 0;} void g(){Fn s=f;}", "E0400"),
        ("type Fn=fn(u8[2])->i32; #pure i32 f(Fn s){return s([1,2]);}", "E0600"),
    ]:
        path.write_text("module demo; " + decl + " i32 main(){return 0;}")
        check(path, code)

    path.write_text("module demo;type A=i32[1];type B=A[2];"
                    "i32 main(){auto nested=[[1],[2]];B b=nested;return b[1][0];}")
    compare(path, out, status=2)

    # Retain former refusal examples for both unused declarations
    # and by-value parameters. Both must check at the new boundary.
    former = [
        ("type A=i32[513];", "A"),
        ("type Row=u8[257];type Table=Row[2];", "Table"),
        ("type Fn=fn(i32)->i32;type Callbacks=Fn[513];", "Callbacks"),
    ]
    for decl, name in former + [
        ("type A=i32[257];", "A"),
        ("type Row=u8[129];type Table=Row[2];", "Table"),
        ("type Fn=fn(i32)->i32;type Callbacks=Fn[257];", "Callbacks"),
        ("type A=i32[1024];", "A"),
        ("type Row=u8[512];type Table=Row[2];", "Table"),
        ("type Fn=fn(i32)->i32;type Callbacks=Fn[1024];", "Callbacks"),
        ("struct Pair{i32 x;i32 y;};type A=Pair[257];", "A"),
        ("struct Box{Rows r;};type Row=Pair[8];type Rows=Row[33];struct Pair{i32 x;i32 y;};", "Box"),
        ("type A=i32[1025];", "A"),
        ("type Row=u8[513];type Table=Row[2];", "Table"),
        ("type Fn=fn(i32)->i32;type Callbacks=Fn[1025];", "Callbacks"),
        ("type A=u8[1025];type T=Option<A>;type P=T*;", "T"),
        ("type T=Result<i32,u8[1025]>;type U=Result<T,T>;", "U"),
        ("type T=Option<u8[1025]>;type P=T*;", "P"),
        ("struct Pair{i32 x;i32 y;};type A=Pair[513];", "A"),
        ("type A=i32[2048];", "A"),
        ("type A=i32[2049];", "A"),
        ("type A=i32[4096];", "A"),
        ("type A=i32[4097];", "A"),
        ("type A=i32[8192];", "A"),
        ("type A=i32[8193];", "A"),
        ("type A=i32[16384];", "A"),
        ("type A=i32[16385];", "A"),
        ("type A=i32[32768];", "A"),
        ("type A=i32[32769];", "A"),
        ("type A=i32[65536];", "A"),
        ("type Row=u8[32768];type Table=Row[2];", "Table"),
        ("type Fn=fn(i32)->i32;type Callbacks=Fn[65536];", "Callbacks"),
        ("type T=Result<u8[65536],u8>;type U=Option<T>;", "U"),
        ("struct Pair{i32 x;i32 y;};type A=Pair[32768];", "A"),
        ("type Row=u8[16384];type Table=Row[2];", "Table"),
        ("type Fn=fn(i32)->i32;type Callbacks=Fn[32768];", "Callbacks"),
        ("type T=Result<u8[32768],u8>;type U=Option<T>;", "U"),
        ("struct Pair{i32 x;i32 y;};type A=Pair[16384];", "A"),
        ("type Row=u8[8192];type Table=Row[2];", "Table"),
        ("type Fn=fn(i32)->i32;type Callbacks=Fn[16384];", "Callbacks"),
        ("type T=Result<u8[16384],u8>;type U=Option<T>;", "U"),
        ("struct Pair{i32 x;i32 y;};type A=Pair[8192];", "A"),
        ("type Row=u8[4096];type Table=Row[2];", "Table"),
        ("type Fn=fn(i32)->i32;type Callbacks=Fn[8192];", "Callbacks"),
        ("type T=Result<u8[8192],u8>;type U=Option<T>;", "U"),
        ("struct Pair{i32 x;i32 y;};type A=Pair[2049];", "A"),
        ("struct R{u8[4097] a;bool b;};", "R"),
        ("type Row=u8[2048];type Table=Row[2];", "Table"),
        ("type Fn=fn(i32)->i32;type Callbacks=Fn[4096];", "Callbacks"),
        ("type T=Result<u8[4096],u8>;type U=Option<T>;", "U"),
        ("struct R{u8[2048] a;bool b;};", "R"),
        ("type Row=u8[1024];type Table=Row[2];", "Table"),
        ("type Fn=fn(i32)->i32;type Callbacks=Fn[2048];", "Callbacks"),
        ("struct Pair{i32 x;i32 y;};type A=Pair[1024];", "A"),
        ("type T=Option<u8[2047]>;", "T"),
        ("type T=Result<u8[2048],u8>;type U=Option<T>;", "U"),
        ("type A=u8[1025];struct R{A x;};", "R"),
        ("struct R{u8[1025] x;};type T=Option<R>;", "T"),
        ("type Row=u8[513];type Table=Row[2];struct R{Table x;};struct S{R r;};", "S"),
    ]:
        path.write_text("module demo; " + decl + " i32 main(){return 0;}")
        check(path)
        path.write_text("module demo; " + decl + f"void use({name} a){{}} i32 main(){{return 0;}}")
        check(path)

    # An unused alias has no storage requirement. Request storage
    # and confirm failure leaves the old binary in place.
    wide = [
        ("type A=i32[65537];", "A"),
        ("type Row=u8[32769];type Table=Row[2];", "Table"),
        ("type Fn=fn(i32)->i32;type Callbacks=Fn[65537];", "Callbacks"),
        ("type Fn=fn()->void;type Table=Fn[1152921504606846975];type Alias=Table;", "Alias"),
    ]
    # Wide array metadata must survive enclosing records, both alternatives
    # of a tag, and another tag or alias. None of these declarations allocates.
    wide += [
        ("type Fn=fn(i32)->i32;type A=Fn[1025];type T=Option<A>;struct R{T x;};", "R"),
        ("type A=u8[65537];struct R{A x;};", "R"),
        ("struct R{u8[65537] x;};type T=Option<R>;", "T"),
        ("type A=u8[65537];type T=Option<A>;type P=T*;", "T"),
        ("type T=Result<i32,u8[65537]>;type U=Result<T,T>;", "U"),
        ("type Row=u8[32769];type Table=Row[2];struct R{Table x;};struct S{R r;};", "S"),
        ("type Fn=fn(i32)->i32;type A=Fn[65537];type T=Option<A>;struct R{T x;};", "R"),
    ]
    for decl, name in former + wide:
        path.write_text("module demo; " + decl + " i32 main(){u8[1] a=[42];return cast<i32>(a[0]);}")
        compare(path, out, status=42)
    for decl in ("type Big=u8[1152921504606846975];type Double=Big[2];",
                 "type Fn=fn()->void;type Table=Fn[1152921504606846976];",
                 "type A=u8[1152921504606846974];type T=Option<A>;type U=Option<T>;",
                 "type A=u8[1152921504606846974];type T=Result<u8,A>;struct R{T a;u8 b;};",
                 "struct R{u8[1152921504606846975] a;u8 b;};",
                 "type Fn=fn(R)->i32;type Table=Fn[1048576];struct R{Table values;};",
                 "type Fn=fn(T)->i32;type Table=Fn[1048576];type T=Option<Table>;"):
        path.write_text("module demo; " + decl + " i32 main(){return 0;}")
        check(path, "E0400")
    for decl in [text + f"void use({name} a){{}}" for text, name in wide] + [
        "type T=Option<u8[1025]>;void f(){T x=None;}",
        "type T=Result<i32,u8[1025]>;void f(){T x=Ok(1);}",
        "type T=Option<u8[1025]>;type H=fn(T)->i32;void f(H h){auto x=h(None);}",
        "type T=Option<u8[65537]>;type P=T*;void f(P a){}",
        "struct Pair{i32 x;i32 y;};type A=Pair[32769];",
        "struct Box{Rows r;};type Row=Pair[8];type Rows=Row[4097];struct Pair{i32 x;i32 y;};",
    ]:
        path.write_text("module demo; " + decl + " i32 main(){return 0;}")
        # The cold IR also rejects the maximal layout as a parameter.
        # Its function-wide storage diagnostic differs from the seed's
        # per-array capacity report. Both must refuse publication.
        if "1152921504606846975" in decl:
            check(path, "E0401", STAGES[:1])
        else:
            check(path, stages=STAGES[:1])
        check(path, "E0200", STAGES[1:])
        out.write_bytes(b"previous output")
        run(STAGES[2], "build", path, "-o", out, status=1)
        assert out.read_bytes() == b"previous output"
print("Seed fixed arrays, bounds traps, aliases, value copies and diagnostics passed")
