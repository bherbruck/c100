"""Check tagged byte codecs and prove their bounds at every compiler stage."""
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


IO = ROOT / "std/io.c100"
TEXT = ROOT / "std/text.c100"
check(IO)
check(TEXT)
INVALID_OFFSET = 18446744073709551615

with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed byte io ") as tmp:
    path = Path(tmp) / "app.c100"
    out = Path(tmp) / "app"
    compare(ROOT / "examples/message.c100", out)

    # Exercise all byte orders, exact endpoints, failure atomicity and
    # truncated reads. Use unmarked match in the client of the proved API.
    program = ["module app;import std.io;i32 main(){"]
    for bits, order, value in ((16, "le", 0xFE01), (16, "be", 0xFFFF),
                               (32, "le", 0xFFFFFFFF), (32, "be", 0x89ABCDEF)):
        count = bits // 8
        name = f"u{bits}_{order}"
        encoding = value.to_bytes(count, "little" if order == "le" else "big")
        data = "[" + ",".join(["17"] * (count + 1)) + "]"
        program.append(f"""
        {{
            u8[{count+1}] raw={data};
            match(io.write_{name}(view_mut(raw,0,raw.len),1,{value})){{
                Ok(next)=>{{#check(next==raw.len);}} Err(e)=>{{return 1;}}
            }}
            match(io.write_{name}(view_mut(raw,0,raw.len),2,0)){{
                Ok(next)=>{{return 2;}} Err(e)=>{{#check(e==io.ByteError.Truncated);}}
            }}
            match(io.write_{name}(view_mut(raw,0,raw.len),{INVALID_OFFSET},0)){{
                Ok(next)=>{{return 3;}} Err(e)=>{{#check(e==io.ByteError.InvalidOffset);}}
            }}
            #check(raw[0]==17);
        """)
        for i, byte in enumerate(encoding, 1):
            program.append(f"#check(raw[{i}]=={byte});")
        program.append(f"""
            auto src=view(raw,0,raw.len);
            match(io.read_{name}(src,1)){{
                Ok(n)=>{{#check(n=={value});}} Err(e)=>{{return 4;}}
            }}
            match(io.read_{name}(src,2)){{
                Ok(n)=>{{return 5;}} Err(e)=>{{#check(e==io.ByteError.Truncated);}}
            }}
            match(io.read_{name}(src,{INVALID_OFFSET})){{
                Ok(n)=>{{return 6;}} Err(e)=>{{#check(e==io.ByteError.InvalidOffset);}}
            }}
        }}
        """)
    path.write_text("\n".join(program) + "return 42;}")
    compare(path, out, 42)

    # Unsigned widening, nested constructors and a narrow remainder.
    path.write_text("""module codec;
#pure #terminates Result<Option<u16>,u8> build(bool ok,u8 a,u8 b,u64 code){
    if(!ok){return Err(cast<u8>(code % 256));}
    return Ok(Some(cast<u16>(a)*256+cast<u16>(b)));
}
i32 main(){
    match(build(false,0,0,18446744073709551615)){
        Err(e)=>{#check(e==255);}
        Ok(n)=>{return 1;}
    }
    match(build(true,255,255,0)){
        Err(e)=>{return 2;}
        Ok(n)=>{match(n){Some(x)=>{#check(x==65535);} None=>{return 3;}}}
    }
    return 42;
}
""")
    compare(path, out, 42)

    def mutate(src, old, new, code="E0700"):
        name = "module std." + src.stem + ";"
        original = src.read_text().replace(name, "module app;")
        assert old in original
        path.write_text(original.replace(old, new, 1))
        check(path, code)

    mutate(IO, "bytes.len - offset < 2", "2 > bytes.len - offset", None)
    mutate(IO, "bytes.len - offset < 2", "bytes.len - offset <= 1", None)
    for old, new in (
        ("if (offset > bytes.len)", "if (offset < bytes.len)"),
        ("if (offset > bytes.len) { return Err(ByteError.InvalidOffset); }", ""),
        ("bytes.len - offset < 2", "bytes.len - offset < 1"),
        ("bytes.len - offset < 4", "bytes.len - offset < 3"),
        ("offset + 3", "offset + 4"),
        ("offset + 1", f"offset + {INVALID_OFFSET}"),
        ("b * 256 + a", "b * 257 + a"),
        ("b * 256 + a", "b * 256 + a + 1"),
        ("d * 256 + c", "d * 257 + c"),
        ("d * 256 + c", "d * 256 + c + 1"),
        ("value % 256", "value % 257"),
        ("value % 256", "value"),
        ("value % 256", "value % 256 + 1"),
        ("value % 256", "value / 0 % 256"),
        ("value / 256", "value / 0"),
        ("value % 256", "value % 0"),
        ("bytes[offset + 1] =", "bytes[offset + 2] ="),
        ("bytes[offset] =", "bytes[offset / 0] ="),
        ("return Ok(offset + 2)", "return Ok(offset + 3)"),
    ):
        mutate(IO, old, new)
    for old, new in (("bytes.len < 1", "bytes.len < 0"),
                     ("bytes[0]", "bytes[1]"), ("bytes[0]", "bytes[1/0]"),
                     ("bytes.len - 1", "bytes.len - 2")):
        mutate(TEXT, old, new)

    for decl in (
        "Option<i32> f(){return Some(1/0);}",
        "Result<i32,u8> f(i32 x){return Ok(x+1);}",
        "Result<i32,u8> f(u8 n){return Err(n+1);}",
        "Result<Option<i32>,u8> f(i32 x){return Ok(Some(x+1));}",
        "Option<i32> f()#ensures(false){return Some(42);}",
        "Result<i32,u8> f(){return Err(cast<u8>(256));}",
        "u8 f(u64 x){return cast<u8>(x%257);}",
        "u64 f(u64 x){return x*2;}",
        "u64 f(){u64 y=18446744073709551615;return y+1;}",
        "i32 g(i32 x)#requires(x>0){return x;}"
        "#terminates Option<i32> f(i32 x){return Some(g(x));}",
        "void f(slice_mut<u8> b,usize i){if(i>=b.len){return;}b[i]=b[i]+1;}",
        "u8 f(slice<u8> a,slice<u8> b,usize i){if(i>a.len){return 0;}"
        "if(a.len-i<2){return 0;}return b[i+1];}",
    ):
        path.write_text("module unsafe;#terminates " + decl)
        check(path, "E0700")

print("Seed std.io, std.text, constructors, byte bounds, casts and arithmetic passed")
