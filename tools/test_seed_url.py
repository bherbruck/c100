"""Check loop frames, scalar joins, indexed stores and HTTP/URL examples."""
import json
from pathlib import Path
import subprocess
import tempfile
from test_url import edges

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


def cases():
    # The caller compares all 74 bytes so a failed conversion must leave
    # its entire destination unchanged, including the guards on both sides.
    yield """
module vectors;
import std.url;
import std.mem;

void test(slice<u8> data, usize cap, bool encode, u8 status, slice<u8> wanted) {
    u8[74] dst = SENTINELS;
    Result<usize,url.UrlError> outcome = Ok(0);
    if (encode) { outcome = url.percent_encode(data,view_mut(dst,1,1+cap)); }
    else { outcome = url.percent_decode(data,view_mut(dst,1,1+cap)); }
    match(outcome){
        Ok(n)=>{#check(status==0 && n==wanted.len);}
        Err(e)=>{
            #check((status==1 && e==url.UrlError.OutputTooSmall) ||
                   (status==2 && e==url.UrlError.TruncatedEscape) ||
                   (status==3 && e==url.UrlError.InvalidEscape));
        }
    }
    #check(mem.equal(view(dst,1,1+wanted.len),wanted));
    #check(dst[0]==165);
    usize i=wanted.len+1;
    while(i<dst.len){#check(dst[i]==165);i=i+1;}
}
""".replace("SENTINELS", str([165] * 74))
    # Split the calls to respect the seed's temporary-cell limit.
    calls = []
    for i, packet in enumerate(edges()):
        if i % 5 == 0:
            if calls:
                yield "}"
            yield f"void batch{i}(){{"
            calls.append(f"batch{i}();")
        mode, size, cap, status, count = packet[:5]
        assert count <= cap
        data = list(packet[5:5 + size]) + [0]
        wanted = list(packet[29:29 + count]) + [0]
        encode = "false" if mode else "true"
        yield f"{{u8[{size+1}] src={data};u8[{count+1}] expect={wanted};"
        yield f"test(view(src,0,{size}),{cap},{encode},{status},view(expect,0,{count}));}}"
    yield "}i32 main(){" + "".join(calls) + "return 0;}"


URL = ROOT / "std/url.c100"
HTTP = ROOT / "std/http.c100"
check(URL)
check(HTTP)
with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed loop ") as tmp:
    path = Path(tmp) / "app.c100"
    out = Path(tmp) / "app"
    for name in ("url", "http", "chunked"):
        compare(ROOT / "examples" / f"{name}.c100", out)
    path.write_text("\n".join(cases()))
    compare(path, out)

    path.write_text("""
module loops;
#terminates void scan(slice_mut<u8> dst, bool stop) {
    usize i=0;
    while(i<dst.len) #invariant(i<=dst.len) #decreases(dst.len-i){
        usize j=0;
        while(j<3) #invariant(j<=3) #decreases(3-j){
            if(!stop){dst[i]=cast<u8>(j);}
            (j)=j+1;
            continue;
        }
        i=i+1;
    }
}
i32 main(){
    u8[2] dst=[42,43];
    scan(view_mut(dst,0,2),true);
    #check(dst[0]==42 && dst[1]==43);
    scan(view_mut(dst,0,2),false);
    #check(dst[0]==2 && dst[1]==2);
    return 0;
}
""")
    compare(path, out)

    for module, changes in (
        (URL, (
            ("pass = pass + 1;", "pass = pass;"),
            ("2 - pass", "pass"),
            ("i = i + 1;", "i = i;"),
            ("i = i + 3;", "i = i + 4;"),
            ("j = j + 1;", "j = j;"),
            ("#invariant(j <= 2)", "#invariant(j < 2)"),
            ("digits[j];", "digits[j+1];"),
            ("digits[j] = d - 55;", "digits[j+1] = d - 55;"),
            ("digits[1]);", "digits[2]);"),
            ("c % 16", "c % 17"),
            ("c / 16", "c / 0"),
            ("d = d - 32;", "d = d - 98;"),
            ("d - 55;", "d - 66;"),
            ("d < 48 ||", "d < 47 ||"),
            ("value > 255", "value > 256"),
            ("* 16 +", "* 258 +"),
            ("output.len - written < 3", "output.len - written < 2"),
            ("input.len - i < 3", "input.len - i < 2"),
            ("output[written + 2]", "output[written + 3]"),
            ("written >= output.len", "written > output.len"),
            ("written = written + 3;", "written = written + 4;"),
            ("input[i + 2]", "input[i + 3]"),
        )),
        (HTTP, (
            ("end - i != 7", "end - i != 6"),
            ("end - i != 7", "end - i == 7"),
            ("end - i < 8", "end - i < 7"),
            ("end - i < 3", "end - i < 2"),
            ("bytes[start + i]", "bytes[start + i + 1]"),
            ("offset + MAX_HEADER_BYTES", "offset + MAX_HEADER_BYTES + 1"),
            ("end + 2", "end + 3"),
            ("i = next;", "i = i;"),
            ("pos = pos + 1;", "pos = pos;"),
            ("out[written] = bytes[pos]", "out[written] = bytes[pos+1]"),
            ("out[written] = bytes[pos]", "out[written+1] = bytes[pos]"),
            ("written <= out.len", "written < out.len"),
        )),
    ):
        source = module.read_text().replace("module std." + module.stem + ";", "module changed;")
        for old, new in changes:
            assert old in source
            path.write_text(source.replace(old, new, 1))
            check(path, True)

    for decl in (
        "void f(u32 n){while(n>0)#decreases(n){u32 i=n;while(i>0)#decreases(i){i=i-1;}}}",
        "void f(u32 n){while(n>0)#decreases(n){u32 i=n;while(i>0)#decreases(i){continue;}n=n-1;}}",
        "void f(u32 n){while(n>0)#decreases(n){u32 i=n;while(i>0)#decreases(i){break;}continue;}}",
        "void f(u32 n){while(n>0)#decreases(n){u32 i=n;while(i>0)#decreases(i){break;}"
        "#check(i==0);n=n-1;}}",
        "void f(u32 n){while(n>0)#decreases(n){u32 i=n;while(i>0)#decreases(i){i=i-1;}"
        "break;}#check(n==0);}",
        "void f(u32 n){u8 d=0;while(n>0)#decreases(n){d=d+1;n=n-1;}}",
        "void f(u32 n){u8 d=0;while(n>0)#decreases(n){((d))=d+1;n=n-1;}}",
        "void f(u32 n){u8 d=0;while(n>0)#decreases(n){u32 i=n;while(i>0)#decreases(i){"
        "d=255;break;}d=d+1;n=n-1;}}",
        "void f(u32 n,bool b){u8 d=0;while(n>0)#decreases(n){if(d<255){if(b){d=255;}"
        "d=d+1;}n=n-1;}}",
        "void f(u32 n){u8[1] a=[1/0];while(n>0)#decreases(n){n=n-1;}}",
        "void f(u32 n){u8[1] a=[0];while(n>0)#decreases(n){usize i=0;"
        "while(i<2)#decreases(2-i){a[i]=42;i=i+1;}n=n-1;}}",
        "void f(slice<u8> a,slice<u8> b,usize i,usize end){"
        "if(i>=end || end>b.len){return;}u8 x=a[i];}",
        "void f(slice<u8> b,usize i,usize end){if(i>=end || end>b.len){return;}"
        "i=end;u8 x=b[i];}",
        "void f(slice<u8> b,usize i,usize end){if(i>end || end>b.len || end-i!=2){return;}"
        "u8 x=b[i+2];}",
        "void f(slice<u8> a,slice<u8> b){if(b.len<1){return;}auto x=view(a,0,b.len-1);}",
    ):
        path.write_text("module invalid;#terminates " + decl)
        check(path, True)
    out.write_bytes(b"previous")
    run(STAGES[2], "build", path, "-o", out, status=1)
    assert out.read_bytes() == b"previous"

print("Seed URL, HTTP and chunked examples, loop frames, casts and bounded arrays passed")
