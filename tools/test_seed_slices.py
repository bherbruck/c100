"""Compare shared views, checked subranges and source loan diagnostics across the interpreter and self-hosted stages."""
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
    assert len(units) == 1 and b"typedef struct{const " in units.pop(), path
    for cc, opt in zip(STAGES[2:], ("0", "2")):
        run(cc, "build", path, "--opt", opt, "-o", out)
        native = run(out, status=status)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (native, vm)


LIB = """module lib.rows;
pub struct Row {i32 amount;bool keep;};
pub type Rows=slice<Row>;
pub type Reader=fn(Rows x)->i32 #pure #requires(x.len>0);
pub #pure i32 sum(slice<Row> rows) #requires(rows.len>0) {
    i32 n=0;
    if(rows[0].keep){n=rows[0].amount;}
    if(rows.len==1){return n;}
    return n+sum(view(rows,1,rows.len));
}
"""

APP = """module app;
import lib.rows;
#pure i32 read(rows.Reader f, slice<rows.Row> r) #ensures(r.len==2) {
    return f(r);
}
i32 main(){
    auto a=[
        rows.Row{amount:77,keep:false},
        rows.Row{amount:10,keep:true},
        rows.Row{amount:32,keep:true}
    ];
    const rows.Rows all=view(a,0,a.len);
    auto copy=all;
    slice<rows.Row> tail=view(copy,1,3);
    #check(view(all,0,1)[0].amount==77);
    #check(view(tail,tail.len,tail.len).len==0);
    i32 resultValue=read(rows.sum,tail);
    a[1].amount=0;
    #check(rows.sum(view(a,0,3))==32);
    return resultValue;
}
"""

SCOPE = """module scope;
#pure bool same(slice<i32> left,slice<i32> right){
    if(left.len!=right.len){return false;}
    usize i=0;
    while(i<left.len){
        if(left[i]!=right[i]){return false;}
        i=i+1;
    }
    return true;
}
#pure i32 test(i32[2] a){
    {auto p=view(a,0,2);#check(same(p,p));}
    a[0]=42;
    auto b=a;
    auto s=view(a,0,2);
    b[0]=1;
    #check(!same(s,view(b,0,b.len)));
    a[1]=100;
    a[view(a,0,0).len]=42;
    return a[0];
}
i32 main(){
    const i32[2] original=[0,1];
    i32 answer=test(original);
    #check(original[0]==0);
    return answer;
}
"""

with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed slices ") as tmp:
    work = Path(tmp)
    path, out = work / "main.c100", work / "app"
    compare(ROOT / "examples/seed_slices.c100", out)
    (work / "lib").mkdir()
    library = work / "lib/rows.c100"
    library.write_text(LIB)
    path.write_text(APP)
    compare(path, out, 42)
    library.write_text(LIB.replace("view(rows,1,rows.len)", "view(rows,1,rows.len+1)"))
    compare(path, out, 101, b"T0006")
    library.write_text(LIB)
    path.write_text(APP.replace("view(copy,1,3)", "view(copy,1,1)"))
    compare(path, out, 101, b"T0004")
    path.write_text(SCOPE)
    compare(path, out, 42)

    # Every bound and index is a usize, evaluated once. The lower and
    # upper expressions both run before checking the half-open range.
    for body, trap in [
        ("auto p=view(a,2,1);", b"T0006"),
        ("auto p=view(a,0,4);", b"T0006"),
        ("auto p=view(a,a.len,a.len);auto x=p[0];", b"T0006"),
        ("auto p=view(a,0,1);auto x=view(p,0,2);", b"T0006"),
        ("usize n=18446744073709551615;auto p=view(a,0,n);", b"T0006"),
        ("auto x=view(a,0,1)[1];", b"T0006"),
        ("auto n=view(a,0,4).len;", b"T0006"),
        ("auto p=view(a,0-1,fail());", b"T0001"),
        ("auto p=view(a,4,fail());", b"T0003"),
        ("auto p=view(a,1/0,fail());", b"T0002"),
    ]:
        path.write_text("module bad;usize fail(){#check(false);return 0;}"
                        "i32 main(){auto a=[1,2,3];" + body + "return 0;}")
        compare(path, out, 101, trap)

    for body, code in [
        ("auto p=view(a,0,3);p[0]=42;", "E0400"),
        ("view(a,0,1)[0]=42;", "E0400"),
        ("auto p=view(a,0,3);p=view(a,0,1);", "E0500"),
        ("auto p=view(a,0,3);a[0]=7;#check(p.len==3);", "E0500"),
        ("auto p=view(a,0,3);a=[3,2,1];#check(p.len==3);", "E0500"),
        ("auto p=view(a,0,3);auto b=p;a[0]=9;#check(b[0]==9);", "E0500"),
        ("auto p=view(a,0,3);auto t=view(p,1,2);a[0]=7;#check(t.len==1);", "E0500"),
        ("auto p=view(a,0,3);if(false){a[0]=1;}#check(p[0]==1);", "E0500"),
        ("auto p=view(a,0,3);while(p.len==0){a[0]=8;continue;}", "E0500"),
        ("auto p=view(a,0,3);while(false){#check(p.len==3);a[0]=8;}", "E0500"),
        ("auto p=view(a,0,3);a[1]=p[0];", "E0500"),
        ("a[0]=view(a,0,2)[1];", "E0500"),
        ("auto p=view(view(a,0,3),1,2);", "E0500"),
        ("auto p=view([1,2,3],0,2);", "E0500"),
        ("auto p=view(a[0],0,1);", "E0400"),
        ("auto p=view(a,-1,2);", "E0400"),
        ("auto p=view(a,false,2);", "E0400"),
        ("auto p=view(a,1,3,4);", "E0400"),
        ("auto p=view(a);", "E0400"),
        ("auto p=view();", "E0400"),
        ("slice<u8> p=view(a,0,2);", "E0400"),
        ("slice<i32> p=a;", "E0400"),
        ("auto p=view(a,0,2);auto t=[p];", "E0500"),
        ("auto p=view(a,0,2);#check(p==p);", "E0400"),
    ]:
        path.write_text("module demo;i32 main(){auto a=[1,2,3];" + body + "return 0;}")
        check(path, code)

    for decl, code in [
        ("slice<i32> f(slice<i32> s){return s;}", "E0500"),
        ("type S=slice<i32>;pub S f(S s){return s;}", "E0500"),
        ("type S=slice<i32>;type Bad=fn(S)->S;", "E0500"),
        ("struct S{slice<i32> p;};", "E0500"),
        ("struct S{i32 x;};void mutate(slice<S> s){s[0].x=1;}", "E0400"),
        ("type S=slice<i32>;type Bad=S[1];", "E0500"),
        ("type S=slice<void>;", "E0400"),
        ("type S=slice<i32>;type Bad=slice<S>;", "E0500"),
        ("i32 f(slice<i32> s) #requires(s[0]>0){return s[0];}", "E0400"),
        ("const slice<i32> s=view(a,0,2);", "E0400"),
        ("type F=fn(slice<u8>)->i32;#pure i32 f(F g,slice<u8> x){return g(x);}", "E0600"),
    ]:
        path.write_text("module demo; " + decl + " i32 main(){return 0;}")
        check(path, code)

    # The write cannot reach a read on the other branch, or return
    # to the loop condition after break. Exercise both outcomes.
    for body, expected in [
        ("if(false){a[0]=7;}else{#check(p.len==3);}", 1),
        ("if(true){a[0]=7;}else{#check(p.len==3);}", 7),
        ("while(p.len==0){a[0]=7;break;}", 1),
        ("while(p.len==3){a[0]=7;break;}", 7),
    ]:
        path.write_text("module demo;i32 main(){auto a=[1,2,3];auto p=view(a,0,3);" + body + "return 0;}")
        check(path)
        path.write_text(path.read_text().replace("return 0;", "return a[0];"))
        compare(path, out, status=expected)

    # A read after the join, or a back edge to the loop condition,
    # keeps the loan alive. Failed builds must preserve the old output.
    for body in [
        "if(false){a[0]=7;}#check(p.len==3);",
        "while(p.len==0){a[0]=7;}",
    ]:
        path.write_text("module demo;i32 main(){auto a=[1,2,3];auto p=view(a,0,3);" + body + "return 0;}")
        check(path, "E0500")
        out.write_bytes(b"prior output")
        run(STAGES[2], "build", path, "-o", out, status=1)
        assert out.read_bytes() == b"prior output"

print("Seed read-only slices, checked ranges, calls, loan tracking and rejections passed")
