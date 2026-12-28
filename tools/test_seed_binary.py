"""Check marked tagged helpers, scalar mutation and ordered loop calls."""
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


def check(path, error=False, stages=STAGES):
    results = set()
    for cc in stages:
        p = run(cc, "check", path, "--json", status=int(error))
        data = json.loads(p.stdout)
        assert data["ok"] != error, data
        if error:
            d = data["diagnostics"][0]
            assert d["code"] == "E0700", (cc, path.read_text(), d)
            results.add((data["revision"], d["file"], d["start"], d["end"]))
        else:
            results.add(data["revision"])
    assert len(results) == 1, (path.read_text(), results)


def compare(path, out):
    check(path)
    vm = run(STAGES[0], "run", path)
    units = {run(cc, "emit-c", path).stdout for cc in STAGES[1:]}
    assert len(units) == 1, path
    for cc, opt in zip(STAGES[2:], ("0", "2")):
        run(cc, "build", path, "--opt", opt, "-o", out)
        native = run(out)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (native, vm)


CSV = ROOT / "std/csv.c100"
BINARY = ROOT / "examples/binary.c100"
check(CSV)

with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed binary ") as tmp:
    path = Path(tmp) / "app.c100"
    out = Path(tmp) / "app"
    compare(BINARY, out)
    compare(ROOT / "examples/csv_fields.c100", out)

    path.write_text("""
module probe;
#terminates Result<T,u8> forward<T>(Result<T,u8> item) {
    auto saved=item;
    return Ok(saved?);
}
#terminates u8 bounded(usize i, usize j) {
    u8[2] buf=[22,42];
    i=j;
    if(i>=buf.len){return 0;}
    return buf[i];
}
#terminates u8 find(slice<u8> bytes,usize offset)
    #requires(offset<bytes.len)
{
    return bytes[offset];
}
#terminates bool walk(Option<u8> needle, slice<u8> bytes){
    usize i=0;
    while(i<bytes.len) #invariant(i<=bytes.len) #decreases(bytes.len-i){
        match(needle){
            Some(n)=>{if(find(bytes,i)==n){return true;}}
            None=>{return false;}
        }
        i=i+1;
    }
    return false;
}
i32 main(){
    match(forward::<u8>(Ok(42))){Ok(v)=>{#check(v==42);} Err(e)=>{return 1;}}
    match(forward::<u8>(Err(5))){Ok(v)=>{return 2;} Err(e)=>{#check(e==5);}}
    #check(bounded(42,1)==42);
    #check(bounded(1,42)==0);
    u8[3] data=[1,2,3];
    auto bytes=view(data,0,3);
    #check(walk(Some(3),bytes));
    #check(!walk(Some(4),bytes));
    #check(!walk(None,bytes));
    return 0;
}
""")
    compare(path, out)

    for src, old, new in (
        (BINARY, "data[11]", "data[12]"),
        (BINARY, "data[9]", "data[9/0]"),
        (BINARY, "out, next, 65535", "out, next+1, 65535"),
        (BINARY, "next = io.write_u32_le", "next = next/0; next = io.write_u32_le"),
        (CSV, "at <= bytes.len", "at < bytes.len"),
        (CSV, "start <= end", "start < end"),
        (CSV, "start, i, after,", "start, after, i,"),
        (CSV, "start, i, after,", "start, i, after+1,"),
        (CSV, "after >= bytes.len", "after > bytes.len"),
        (CSV, "after >= bytes.len ||", "after >= bytes.len &&"),
        (CSV, "i = after + 1;", "i = after + 2;"),
        (CSV, "i = i + 1;", "i = i;"),
        (CSV, "i = i + 1;", "i = i + 1; i = i + 1;"),
    ):
        contents = src.read_text().replace("module std.csv;", "module sample;")
        assert old in contents
        path.write_text(contents.replace(old, new, 1))
        check(path, True)

    for decl in (
        "void f(Option<u32> x){match(x){Some(n)=>{#check(false);}None=>{}}}",
        "void f(Option<u32> x){match(x){Some(n)=>{}None=>{#check(false);}}}",
        "Option<u32> f(Option<u32> x){return Some(x?+1);}",
        "Option<u32> f(Option<u32> x)#ensures(false){return Some(x?);}",
        "Result<u8,u8> f(Result<u8,u8> x){return Ok(x?/0);}",
        "u8 f(){u8 i=0;i=255;return i+1;}",
        "u8 f(bool b){u8 i=0;if(b){i=255;}return i+1;}",
        "u8 f(u8 i)#requires(i<255){i=255;return i+1;}",
        "u8 f(u8 i){if(i<255){i=1;i=255;return i+1;}return 0;}",
        "u8 f(u8 i,bool b){if(i<255){if(b){i=255;}return i+1;}return 0;}",
        "u8 f(u8 i,Option<u8> x){if(i<255){match(x){Some(v)=>{i=v;}None=>{}}"
        "return i+1;}return 0;}",
        "void f(usize i,usize end){if(i<end){i=end;#check(i<end);}}",
        "u8 f(u8 i)#ensures(result==i){i=0;return i;}",
        "u8 f(){u8[1] b=[1];usize i=0;i=1;return b[i];}",
        "u8 f(usize i){u8[1] b=[1];if(i>=b.len){return 0;}i=b.len;return b[i];}",
        "u8 f(slice<u8> x,usize i){if(i>x.len){return 0;}usize n=x.len-i;"
        "if(n<2){return 0;}i=x.len;return x[i+1];}",
        "u8 f(slice<u8> x,usize i){if(i>x.len){return 0;}usize n=x.len-i;"
        "n=2;if(n<2){return 0;}return x[i+1];}",
        "void f(u32 n,Option<u32> x){while(n>0)#decreases(n){"
        "match(x){Some(i)=>{n=n-1;}None=>{}}}}",
        "void f(u32 n,Option<u32> x){while(n>0)#decreases(n){"
        "match(x){Some(i)=>{n=n-1;}None=>{continue;}}}}",
        "void g(usize x,usize y)#requires(x<y){}"
        "#terminates void f(usize n){while(n>0)#decreases(n){n=n-1;g(0,n);}}",
        "void g(usize x,usize y)#requires(x<=y)#requires(x<y){}"
        "#terminates void f(usize n){while(n>0)#decreases(n){g(n,n);n=n-1;}}",
        "void g(slice<u8> b,usize i)#requires(i<b.len){}"
        "#terminates void f(slice<u8> a,slice<u8> b){usize i=0;"
        "while(i<a.len)#invariant(i<=a.len)#decreases(a.len-i){g(b,i);i=i+1;}}",
        "void g(slice<u8> b,usize i)#requires(i<b.len){}"
        "#terminates void f(slice<u8> a){usize i=0;"
        "while(i<a.len)#invariant(i<=a.len)#decreases(a.len-i){i=i+1;g(a,i);}}",
        "void g(usize x,usize y)#requires(x<y){}"
        "#terminates void f(usize n){while(n>0)#decreases(n){g(0,n);g(n,0);n=n-1;}}",
    ):
        path.write_text("module invalid;#terminates " + decl)
        check(path, True)

    # Failed propagation can leave before the backedge. Success must
    # still establish ordinary progress and return through the epilogue.
    path.write_text("""module loop;
        #terminates Option<u8> scan(Option<u8> x,u32 n,bool gate)
            #requires(gate) #ensures(gate) {
            u32 i=n;
            while(i>0) #decreases(i) {u8 k=x?;i=i-1;}
            return Some(1);
        }
        i32 main(){
            match(scan(None,2,true)){Some(x)=>{return 1;} None=>{}}
            match(scan(Some(0),2,true)){Some(y)=>{return 0;} None=>{return 2;}}
        }
    """)
    compare(path,out)
    path.write_text(path.read_text().replace("i=i-1;", "i=i;"))
    check(path,True)
    # Both implicit and explicit exits must establish the postcondition.
    path.write_text("module limited;#terminates Option<u8> f(Option<u8> x)"
                    "#ensures(true){return Some(x?);}i32 main(){return 0;}")
    compare(path, out)
    path.write_text(path.read_text().replace("#ensures(true)", "#ensures(false)"))
    check(path, True)
    out.write_bytes(b"previous")
    run(STAGES[2], "build", path, "-o", out, status=1)
    assert out.read_bytes() == b"previous"

print("Seed marked binary and CSV examples, writes, exits and ordered preconditions passed")
