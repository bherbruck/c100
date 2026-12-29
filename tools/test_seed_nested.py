"""Differential layout, access, lifetime and trap checks for nested seed values."""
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
        assert data["ok"] == (not code), (cc, path.read_text(), data)
        if code:
            d = data["diagnostics"][0]
            assert d["code"] == code, (cc, path.read_text(), d)
            results.add((data["revision"], d["file"], d["start"], d["end"]))
        else:
            results.add(data["revision"])
    assert len(results) == 1, (path.read_text(), results)


def compare(path, out, status=42, trap=None):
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


LIB = """module packets;
pub type Apply = fn(Packet) -> Packet #pure;
pub struct Packet { Rows rows; Mark tag; };
pub type Rows = Entry[2];
pub struct Entry { Meta header; u8[3] bytes; };
pub struct Mark {};
pub struct Meta { usize offset; bool valid; };
pub #pure Packet set(Packet p) {
    p.rows[1].header = p.rows[0].header;
    p.rows[1].bytes = [40,41,42];
    return p;
}
"""

APP = """module demo;
import packets;
struct Log { packets.Packet packet; };
#pure #terminates bool valid(packets.Entry entry) { return entry.header.valid; }
Option<Log> wrap(packets.Packet p) { return Some(Log{packet:p}); }
i32 main() {
    const auto h=packets.Meta{offset:2,valid:true};
    const auto row=packets.Entry{header:h,bytes:[1,2,3]};
    auto p=packets.Packet{rows:[row,row],tag:packets.Mark{}};
    p.rows[1].header.valid=false;
    packets.Apply f=packets.set;
    auto log=Log{packet:f(p)};
    #check(!valid(p.rows[1]) && valid(log.packet.rows[1]));
    #check(f(p).rows[1].bytes.len==3 && f(p).rows[1].bytes[1]==41);
    auto copy=log.packet.rows;
    log.packet.rows[1].bytes=log.packet.rows[0].bytes;
    log.packet.rows[1].header.offset=1;
    #check(copy[1].header.offset==2 && log.packet.rows[1].bytes[2]==3);
    log.packet.rows=copy;
    match(wrap(log.packet)){
        Some(item)=>{return cast<i32>(item.packet.rows[1].bytes[item.packet.rows[1].header.offset]);}
        None=>{return 1;}
    }
}
"""

SETUP = """module test;
struct Root { Child child; };
struct Child { u8[2] bytes; };
usize tick(slice_mut<usize> n){n[0]=n[0]+1;return n[0]-1;}
usize change(slice_mut<Root> xs){xs[0].child.bytes[0]=42;return 0;}
u8 fail(){#check(false);return 0;}
Root make(){return Root{child:Child{bytes:[1,2]}};}
i32 main(){
    auto a=[make(),make()];
"""

LOANS = """
    usize[1] n=[0];
    a[tick(view_mut(n,0,1))].child.bytes[tick(view_mut(n,0,1))]=41;
    #check(n[0]==2 && a[0].child.bytes[1]==41);
    auto alias=view_mut(a,0,a.len);
    // Keep a place until the last index has been evaluated. Copying an
    // intermediate value here would observe the old first byte.
    #check(alias[0].child.bytes[change(alias)]==42);
    alias[1].child.bytes[1]=alias[0].child.bytes[0];
    view_mut(a,1,2)[0].child.bytes[0]=5;
    auto data=view(a,1,2);
    #check(data[0].child.bytes[0]==5);
    return cast<i32>(data[0].child.bytes[1]);
}
"""


def stream_example(work, path, out):
    # Exercise the real inline 65-byte Message and decoder in isolation.
    # The async reader and tagged termination proofs are separate features.
    stream = (ROOT / "std/stream.c100").read_text().split("pub async", 1)[0]
    stream = stream.replace("#pure #terminates", "pub #pure")
    for name, src in (("stream", stream), ("text", (ROOT / "std/text.c100").read_text())):
        (work / (name + ".c100")).write_text(
            src.replace("module std.", "module ").replace("import std.", "import ")
            .replace("#terminates", ""))
    payload = ",".join(map(str, [64] + [0] * 63 + [42]))
    path.write_text("""module app;
import stream;
i32 main() {
    u8[65] bytes=[""" + payload + """];
    auto first=stream.decode(bytes,65);
    bytes[64]=0;
    match(first) {
        Ok(msg)=>{
            #check(msg.bytes.len==65 && msg.size==64);
            auto copy=msg;
            copy.bytes[64]=1;
            return cast<i32>(msg.bytes[msg.size]);
        }
        Err(error)=>{return 1;}
    }
}
""")
    compare(path, out)


def chain(depth, reverse):
    decls = ["struct R0{u8 x;};"]
    for i in range(1, depth):
        decls.append(f"struct R{i}{{R{i-1}[1] items;}};")
    if reverse:
        decls.reverse()
    return "".join(decls)


with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed nested ") as tmp:
    work = Path(tmp)
    path, out = work / "main.c100", work / "app"
    compare(ROOT / "examples/seed_nested.c100", out, 0)
    (work / "packets.c100").write_text(LIB)
    path.write_text(APP)
    compare(path, out)
    path.write_text(SETUP + LOANS)
    compare(path, out)
    stream_example(work, path, out)

    # Exact trap code and byte span across every access path. Evaluation
    # stops on the first failed check, before any later index or RHS.
    for body, trap in [
        ("a[2].child.bytes[1/0]=fail();", b"T0006"),
        ("a[0].child.bytes[2]=fail();", b"T0006"),
        ("a[0].child.bytes[1/0]=fail();", b"T0002"),
        ("a[1].child.bytes[0]=fail();", b"T0003"),
        ("auto n=a[2].child.bytes.len;", b"T0006"),
        ("auto v=make().child.bytes[18446744073709551615];", b"T0006"),
        ("auto v=a[2].child.bytes[0-1];", b"T0006"),
        ("view_mut(a,0,1)[1].child.bytes[2]=fail();", b"T0006"),
    ]:
        path.write_text(SETUP + body + "return 0;}")
        compare(path, out, 101, trap)

    for body, code in [
        ("auto n=a[0].child.unknown;", "E0301"),
        ("a[0].child.bytes[false]=1;", "E0400"),
        ("a[1].child.bytes[1]=256;", "E0401"),
        ("a[1].child.bytes=[1];", "E0400"),
        ("a[1].child.bytes.len=2;", "E0400"),
        ("const auto x=a[0];x.child.bytes[0]=1;", "E0400"),
        ("make().child.bytes[0]=1;", "E0400"),
        ("auto s=view(a,0,1);s[0].child.bytes[1]=1;", "E0400"),
        ("auto s=view(a,0,1);a[0].child.bytes[1]=1;auto b=s.len;", "E0500"),
        ("auto p=view_mut(a,0,1);p[0].child.bytes[a.len-1]=1;", "E0500"),
        ("auto p=view_mut(a,0,1);auto b=p[0].child.bytes[a.len-1];", "E0500"),
        ("auto p=view_mut(a,0,1);p[0].child.bytes[0]=cast<u8>(change(p));", "E0500"),
    ]:
        path.write_text(SETUP + body + "return 0;}")
        check(path, code)

    for decl, code in [
        ("struct S{S[1] self;};", "E0400"),
        ("struct S{T child;};struct T{S parent;};", "E0400"),
        ("struct S{Items items;};type Items=T[2];struct T{S parent;};", "E0400"),
        ("struct S{T child;};struct T{slice<u8> bytes;};", "E0500"),
        ("struct S{T child;};struct T{slice_mut<u8> bytes;};", "E0500"),
        ("struct S{u8[1] data;};struct T{u8[1] data;};struct W{S value;};"
         "void f(T item){auto w=W{value:item};}", "E0400"),
        ("struct S{T child;};struct T{u8[1] bytes;};"
         "void f(S s) #requires(s.child.bytes.len==1){}", "E0400"),
        ("struct S{T child;};struct T{u8[1] bytes;};"
         "#pure void f(slice_mut<S> s){s[0].child.bytes[0]=0;}", "E0600"),
    ]:
        path.write_text("module demo;" + decl + "i32 main(){return 0;}")
        check(path, code)

    value = "R0{x:1}"
    for i in range(1, 32):
        value = f"R{i}{{items:[{value}]}}"
    leaf = "root" + ".items[0]" * 31 + ".x"
    for reverse in (False, True):
        path.write_text("module demo;" + chain(32, reverse) +
                        f"i32 main(){{auto root={value};{leaf}=42;return cast<i32>({leaf});}}")
        compare(path, out)

    # Scalar reads and stores do not copy all 256 bytes at each step.
    path.write_text("module demo;struct Box{u8[256] data;};"
                    "i32 main(){auto box=Box{data:[" + ",".join(map(str, range(256))) +
                    "]};box.data[255]=box.data[42];return cast<i32>(box.data[255]);}")
    compare(path, out)

    # Exactly 512 transitive cells. A repeated child is emitted just once.
    dag = "struct R0{};" + "".join(
        f"struct R{i}{{R{i-1} a;R{i-1} b;}};" for i in range(1, 10))
    path.write_text("module demo;" + dag + "i32 main(){return 0;}")
    compare(path, out, 0)
    unit = run(STAGES[3], "emit-c", path).stdout
    assert unit.count(b"typedef struct{") == 10, unit[:500]

    # The same DAG can describe an unused 1024-cell declaration.
    path.write_text("module demo;" + dag + "struct Huge{R9 a;R9 b;};i32 main(){return 0;}")
    compare(path, out, 0)

    copies = "struct S{u8[256] data;};void f(S s){auto a=s;auto b=a;auto c=b;auto d=c;}"
    for width in (256, 2040):
        path.write_text("module demo;" + copies.replace("256", str(width)) + "i32 main(){return 0;}")
        compare(path, out, 0)

    # Shared tagged aliases above the value limit still need bounded
    # layout checks. Expanding this graph would visit 2^31 leaves.
    unused = "struct S{u8[8192] a;u8 other;};"
    path.write_text("module demo;" + unused + "i32 main(){return 0;}")
    compare(path, out, 0)
    aliases = "type X0=S;" + "".join(f"type X{i+1}=Result<X{i},X{i}>;" for i in range(31))
    path.write_text("module demo;" + unused + aliases + "i32 main(){return 0;}")
    compare(path, out, 0)

    for op in ("view", "view_mut"):
        path.write_text("module demo;struct S{u8[2] data;};void f(S s){auto x="
                        + op + "(s.data,0,2);}i32 main(){return 0;}")
        check(path)
        path.write_text(path.read_text().replace("void f", "#terminates void f"))
        check(path)

    # Preserve both former over-limit layouts, then check the last
    # fitting width and the next larger width for each array stride.
    oversized = []
    for n, width in ((129, 65), (256, 128), (257, 129), (512, 256), (513, 257),
                     (1024, 512), (1025, 513), (2048, 1024), (2049, 1025),
                     (4096, 2048), (4097, 2049), (8192, 4096), (8193, 4097),
                     (16384, 8192), (16385, 8193), (32768, 16384), (32769, 16385)):
        forward = (f"struct Outer{{Rows values;}};type Rows=Row[{n}];"
                   "struct Row{i32 a;i32 b;};")
        nested = f"struct Row{{u8[{width}] data;}};type Rows=Row[4];"
        for decl, cells in ((forward, 2 * n), (nested, 4 * width)):
            if cells > 65536:
                oversized.append((decl, "E0200"))
            else:
                path.write_text("module demo;" + decl + "i32 main(){return 0;}")
                compare(path, out, 0)

    # A record field may now hold a fixed array of tagged values.
    # Keep the original declaration and exercise a real projection.
    rows = "type Item=Option<i32>;struct S{Item[1] values;};"
    path.write_text("module demo;" + rows + "i32 main(){S s=S{values:[Some(42)]};"
                    "match(s.values[0]){Some(x)=>{return x;}None=>{return 1;}}}")
    compare(path, out)

    # Larger aggregate sizes, fields with unsupported storage and
    # unsupported proof requests fail before publishing C.
    for decl, code in [
        (chain(33, False), "E0200"),
        (chain(33, True), "E0200"),
        (dag + "struct Huge{R9 a;R9 b;};void take(Huge x){}", "E0200"),
        *oversized,
        (unused + "void take(S x){}", "E0200"),
        (unused + aliases + "void take(X31 x){}", "E0200"),
        (copies.replace("256", "2041"), "E0200"),
        (rows.replace("[1]", "[65537]") + "void take(S x){}", "E0200"),
        ("struct S{u8[2] data;};#terminates void f(S s){s.data[0]=1;}", "E0700"),
    ]:
        path.write_text("module demo;" + decl + "i32 main(){return 0;}")
        check(path, stages=STAGES[:1])
        check(path, code, STAGES[1:])
        out.write_bytes(b"previous output")
        run(STAGES[2], "build", path, "-o", out, status=1)
        assert out.read_bytes() == b"previous output"

print("Seed nested record and array layouts, copies, checked projections, loans and limits passed")
