"""Prove std.mem, then mutate its safety, result and progress obligations."""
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
    assert len(units) == 1, path
    for cc, opt in zip(STAGES[2:], ("0", "2")):
        run(cc, "build", path, "--opt", opt, "-o", out)
        native = run(out, status=status)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (native, vm)


LIB = ROOT / "std/mem.c100"
COPY = """
#terminates void copy(slice_mut<u8> dst, slice<u8> src)
    #requires(dst.len<=src.len)
{
    usize i=0;
    while(i<dst.len)
        #invariant(i<=dst.len && dst.len<=src.len)
        #decreases(dst.len-i)
    {
        dst[i]=src[i];
        i=i+1;
    }
}
"""
SIGNED = """
#terminates i64 bound(u32 n) #ensures(-1<=result && result<=1) {
    u32 x=n;
    while(x>0) #decreases(x){x=x-1;}
    return VALUE;
}
"""

with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed mem ") as tmp:
    path = Path(tmp) / "app.c100"
    out = Path(tmp) / "app"

    def reject(decl):
        path.write_text("module bad;\n" + decl + "\ni32 main(){return 0;}\n")
        check(path, "E0700")

    check(LIB)
    compare(ROOT / "examples/memory.c100", out)
    path.write_text("module app;import std.mem;" + COPY + """
i32 main(){
    u8[4] dst=[1,2,3,4];
    u8[3] src=[0,128,255];
    copy(view_mut(dst,1,4),view(src,0,3));
    #check(dst[0]==1);
    #check(mem.equal(view(dst,1,4),view(src,0,3)));
    #check(mem.compare(view(src,1,2),view(src,2,3))==-1);
    #check(mem.compare(view(src,2,3),view(src,1,2))==1);
    #check(mem.compare(view(src,0,0),view(src,0,0))==0);
    mem.fill(view_mut(dst,1,3),42);
    mem.fill(view_mut(dst,4,4),12);
    #check(dst[0]==1 && dst[1]==42 && dst[2]==42 && dst[3]==255);
    return 42;
}
""")
    compare(path, out, 42)

    # Neither a proven store address nor a safe source implies the other.
    for bad in ("dst[i+1]=src[i]", "dst[i]=src[i+1]", "dst[i]=src[dst.len]",
                "dst[i/0]=src[i]", "dst[i]=src[i]/0", "dst[i]=src[i]+1"):
        reject(COPY.replace("dst[i]=src[i]", bad))
    reject(COPY.replace("dst.len<=src.len", "src.len<=dst.len"))

    lib = LIB.read_text().replace("module std.mem;", "")
    for old, new in (
        ("bytes[i] = value", "bytes[bytes.len] = value"),
        ("bytes[i] = value", "bytes[i] = bytes[i+1]"),
        ("bytes[i] = value", "bytes[i] = value + 1"),
        ("return -1;", "return -2;"),
        ("return 1;", "return 2;"),
        ("return -1;", "return 0;"),
        ("return 1;", "return 0;"),
        ("result <= 1", "result < 1"),
        ("-1 <= result", "-1 < result"),
        ("result != 0 ||", "result == 0 ||"),
        ("result != 0 ||", "1/0==0 || result != 0 ||"),
        ("!result ||", "result ||"),
        ("return false;", "return true;"),
        ("i <= a.len && i <= b.len", "i == 0 || i <= a.len"),
        ("i <= b.len", "i <= b.len && (1/0==0 || true)"),
    ):
        assert old in lib
        reject(lib.replace(old, new))

    for value in ("-9223372036854775808", "-2", "2", "9223372036854775807"):
        reject(SIGNED.replace("VALUE", value))
    for value in ("-1", "-0", "0", "1"):
        path.write_text("module app;" + SIGNED.replace("VALUE", value))
        check(path)

    # A subview is no longer than its parent. The converse is unsound.
    for body in (
        "u8[2] x=[1,1/0];",
        "auto p=view(bytes,1,0);",
        "auto p=view(bytes,0,bytes.len+1);",
        "auto p=view(bytes,0,other.len);",
        "auto p=view(bytes,0,1/0);",
        "if(i>bytes.len){return;}auto p=view(bytes,i+1,bytes.len);",
        "if(i>=bytes.len){return;}auto p=view(bytes,i+2,bytes.len);",
        "if(i>=other.len){return;}auto p=view(bytes,i+1,bytes.len);",
        "auto sub=view(bytes,0,0);auto p=view(sub,0,bytes.len);",
        "auto sub=view(bytes,0,0);if(i>=bytes.len){return;}auto p=view(sub,0,i);",
        "if(i<bytes.len){if(i==0){return;}}auto p=view(bytes,i+1,bytes.len);",
    ):
        reject("#terminates void f(slice<u8> bytes,slice<u8> other,usize i){" + body + "}")

print("Seed std.mem proofs, signed returns, mutable stores and view bounds passed")
