"""Check exclusive views, reborrows, effects and temporary loan lifetimes."""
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
    assert len(units) == 1 and b"*d;" in units.pop(), path
    for cc, opt in zip(STAGES[2:], ("0", "2")):
        run(cc, "build", path, "--opt", opt, "-o", out)
        native = run(out, status=status)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (native, vm)


LIB = """module lib.entries;
pub struct Entry {i32 value; bool touched;};
pub type Entries=slice_mut<Entry>;
pub type Change=fn(Entries data) -> void #noalloc #noblock #requires(data.len>0);
pub #noalloc #noblock void apply(slice_mut<Entry> xs) #requires(xs.len>0) {
    usize i=0;
    while(i<xs.len){
        xs[i].value=xs[i].value+1;
        xs[i].touched=true;
        i=i+1;
    }
}
"""

APP = """module app;
import lib.entries;
void run(entries.Change f, entries.Entries rows) {
    f(view_mut(rows,1,rows.len));
    #check(rows[1].touched);
}
i32 main(){
    auto list=[entries.Entry{value:0,touched:false},entries.Entry{value:40,touched:false}];
    slice_mut<entries.Entry> p=view_mut(list,0,list.len);
    run(entries.apply,p);
    auto q=view_mut(p,1,p.len);
    q[0].value=q[0].value+1;
    #check(!p[0].touched && p[1].value==42);
    view_mut(list,0,list.len)[0].value=1;
    return list[1].value;
}
"""

FUNCS = """
void take(slice_mut<i32> p){p[0]=42;}
void read(slice<i32> p){#check(p[0]==1);}
void pair(slice_mut<i32> x,slice_mut<i32> y){x[0]=y[0];}
void mix(slice_mut<i32> x,slice<i32> y){x[0]=y[0];}
void data(slice_mut<i32> x,i32 v){x[0]=v;}
usize zero(slice_mut<i32> x){return 0;}
usize write_index(slice_mut<i32> x){x[0]=42;return 0;}
usize shared(slice<i32> x){return 0;}
"""
BORROW = "auto a=[1,2];auto p=view_mut(a,0,2);"

RECURSE = """module demo;
#pure usize length(slice_mut<i32> values){return values.len;}
#noalloc void fill(slice_mut<i32> values) #ensures(values.len>0) {
    values[0]=42;
    if(values.len>1){fill(view_mut(values,1,values.len));}
}
i32 main(){
    auto a=[1,2,3];
    auto b=a;
    auto p=view_mut(a,0,a.len);
    auto first=view_mut(p,0,1);
    auto copy=view(first,0,1);
    auto alias=copy;
    #check(alias[0]==1);
    first[0]=40;
    #check(length(p)==3);
    fill(p);
    #check(p[0]==42 && p[1]==42 && p[2]==42);
    b[1]=1;
    #check(a[1]==42 && b[1]==1);
    #check(view_mut(a,a.len,a.len).len==0);
    return a[0];
}
"""

with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed mutable ") as tmp:
    work = Path(tmp)
    path, out = work / "main.c100", work / "app"
    compare(ROOT / "examples/seed_mutable.c100", out)
    compare(ROOT / "examples/ledger.c100", out)
    (work / "lib").mkdir()
    library = work / "lib/entries.c100"
    library.write_text(LIB)
    path.write_text(APP)
    compare(path, out, 42)
    library.write_text(LIB.replace("xs[i].value=", "xs[xs.len].value="))
    compare(path, out, 101, b"T0006")
    library.write_text(LIB)
    path.write_text(APP.replace("view_mut(rows,1,rows.len)", "view_mut(rows,1,1)"))
    compare(path, out, 101, b"T0004")
    path.write_text(RECURSE)
    compare(path, out, 42)

    # Delegation borrows each argument for that invocation. Independent
    # roots can be borrowed together. Parent access resumes at last use.
    path.write_text("module demo;" + FUNCS + "i32 main(){" + BORROW + """
        auto b=[0];
        read(view(p,0,1));
        take(p);
        take(p);
        pair(view_mut(b,0,1),p);
        #check(b[0]==42);
        auto x=view_mut(p,1,p.len);
        x[0]=x[0]+1;
        #check(p[1]==3);
        p[zero(p)]=42;
        return a[0];
    }""")
    compare(path, out, 42)

    for body, trap in [
        ("auto bad=view_mut(p,1,0);", b"T0006"),
        ("auto bad=view_mut(p,0,18446744073709551615);", b"T0006"),
        ("auto t=view_mut(p,2,2);t[0]=1;", b"T0006"),
        ("view_mut(p,1,2)[1]=1/0;", b"T0006"),
        ("view_mut(p,0,3)[1/0]=0;", b"T0006"),
        ("p[0-1]=1/0;", b"T0001"),
        ("auto t=view_mut(p,1/0,0-1);", b"T0002"),
        ("p[1]=2147483647;p[1]=p[1]+1;", b"T0001"),
    ]:
        path.write_text("module demo;i32 main(){" + BORROW + body + "return 0;}")
        compare(path, out, 101, trap)

    for body in [
        "auto q=p;",
        "const auto q=p;",
        "auto copied=[p];",
        "auto x=a[0];p[0]=x;",
        "auto n=a.len;take(p);",
        "a[0]=p[0];",
        "auto b=view(a,0,1);take(p);",
        "auto b=view_mut(a,1,2);take(p);",
        "auto q=view_mut(p,1,2);p[0]=7;take(q);",
        "auto q=view(p,0,1);p[0]=7;read(q);",
        "auto q=view(p,0,1);auto r=q;take(p);read(r);",
        "auto q=view(p,0,1);auto r=view_mut(q,0,1);",
        "auto q=view_mut(view_mut(a,0,1),0,1);",
        "auto q=view_mut(p,0,p.len);while(false){take(p);take(q);}",
        "while(false){take(p);a[0]=1;}",
        "pair(p,p);",
        "pair(view_mut(p,0,1),view_mut(p,1,2));",
        "mix(p,view(p,0,1));",
        "data(p,p[0]);",
        "data(view_mut(a,0,1),a[1]);",
        "take(view_mut(p,zero(p),p.len));",
        "take(view_mut(p,shared(view(p,0,1)),p.len));",
        "take(view_mut(p,0,a.len));",
        "auto x=view(p,0,1)[a.len-1];",
        "p[0]=cast<i32>(zero(p));",
        "view_mut(a,0,2)[0]=view(a,0,2)[1];",
        "p[0]=view_mut(p,0,p.len)[1];",
    ]:
        path.write_text("module demo;" + FUNCS + "i32 main(){" + BORROW + body + "return 0;}")
        check(path, "E0500")

    for body, code in [
        ("const auto a=[1];auto p=view_mut(a,0,1);", "E0500"),
        ("auto a=[1];const auto p=view_mut(a,0,1);p[0]=42;", "E0400"),
        ("auto a=[1];const auto p=view_mut(a,0,1);take(p);", "E0500"),
        ("auto a=[1];const auto p=view_mut(a,0,1);auto t=view_mut(p,0,1);", "E0500"),
        ("auto a=[1];auto p=view(a,0,a.len);take(p);", "E0400"),
        ("auto a=[1];auto p=view(a,0,a.len);take(view_mut(a,0,1));read(p);", "E0500"),
        ("auto a=[1];auto p=view_mut(a,0,1);read(p);", "E0400"),
    ]:
        path.write_text("module demo;" + FUNCS + "i32 main(){" + body + "return 0;}")
        check(path, code)

    for decl, code in [
        ("slice_mut<i32> f(slice_mut<i32> s){return s;}", "E0500"),
        ("type S=slice_mut<u8>;S f(){u8[2] a=[1,2];return view_mut(a,0,2);}", "E0500"),
        ("type S=slice_mut<i32>;type T=fn(S)->S;", "E0500"),
        ("struct S{slice_mut<i32> p;};", "E0500"),
        ("type S=slice_mut<i32>;type A=S[1];", "E0500"),
        ("#pure i32 f(slice_mut<i32> s){return s[0];}", "E0600"),
        ("#pure void f(){auto a=[1];auto p=view_mut(a,0,1);p[0]=1;}", "E0600"),
        ("void write(slice_mut<i32> s){s[0]=1;}"
         "#pure void f(slice_mut<i32> s){write(s);}", "E0600"),
        ("type F=fn(slice_mut<u8>)->void #noalloc;"
         "#pure void use(F f,slice_mut<u8> p){f(p);}", "E0600"),
        ("type F=fn(slice_mut<i32>)->void;void r(slice<i32> s){}"
         "void g(){F t=r;}", "E0400"),
        ("type F=fn(slice_mut<i32>)->void #pure;void f(slice_mut<i32> s){s[0]=1;}"
         "void g(){F t=f;}", "E0600"),
    ]:
        path.write_text("module demo;" + decl + "i32 main(){return 0;}")
        check(path, code)

    # The original slice is last used to create the local subview.
    # In an index, a temporary reborrow ends before loading the element.
    for body, result in [
        ("auto x=view_mut(p,0,a.len);return 0;", 0),
        ("auto x=(view_mut(p,0,a.len));x[0]=42;return a[0];", 42),
        ("auto y=view(p,0,1)[zero(p)];return 0;", 0),
        ("return view(p,0,1)[write_index(p)];", 42),
        ("return view_mut(p,0,1)[write_index(p)];", 42),
        ("return view(a,0,1)[write_index(view_mut(a,0,1))];", 42),
        ("auto q=&mut view_mut(a,0,2)[zero(view_mut(a,0,1))];*q=42;return a[0];", 42),
    ]:
        path.write_text("module demo;" + FUNCS + "i32 main(){" + BORROW + body + "}")
        compare(path, out, result)
    # A later use of the parent, access via a different path, or a
    # callee that still needs the slice must remain a conflict.
    for body in ["auto x=view_mut(p,0,a.len);take(p);",
                 "auto x=view_mut(p,0,a.len)[0];",
                 "auto x=view(p,0,1)[zero(view_mut(a,0,1))];",
                 "take(view_mut(p,0,a.len));"]:
        path.write_text("module demo;" + FUNCS + "i32 main(){" + BORROW + body + "return 0;}")
        check(path, "E0500")
        out.write_bytes(b"previous output")
        run(STAGES[2], "build", path, "-o", out, status=1)
        assert out.read_bytes() == b"previous output"

print("Seed mutable slices, exclusive loans, parent lifetimes, callback effects and traps passed")
