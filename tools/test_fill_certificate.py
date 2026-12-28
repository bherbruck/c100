"""Replay one-store induction against typed goals, cache edits and live updates."""
from itertools import product
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT/"build/c100").resolve()
MEM = ROOT/"std/mem.c100"
GOALS = ["invariant-entry", "variant-bounds", "index-safe", "invariant-step",
         "add-safe", "strict-decrease", "exit-equality", "termination",
         "prefix-preservation", "written-value", "exact-coverage"]
BASE = """module paint;
#terminates void paint_all(slice_mut<u8> data, u8 value) {
    usize i=0;
    while(i<data.len) #invariant(i<=data.len) #decreases(data.len-i) {
        data[i]=value;
        i=i+1;
    }
}
"""
ENTRY = """
i32 probe() {
    u8[4] b=[9,8,7,6];
    paint_all(view_mut(b,1,3),23);
    #check(b[0]==9 && b[3]==6 && b[1]==b[2]);
    return cast<i32>(b[1]);
}
i32 main(){return probe();}
"""


def run(*args, cc=CC, status=0, native=False):
    p = subprocess.run([cc, *args], cwd=folder, timeout=30, capture_output=True,
                       env=None if native else dict(os.environ, PATH=""))
    assert p.returncode == status, (args, p.returncode, p.stdout[:500], p.stderr[:500])
    return p.stdout


def report(*args, **options):
    data = json.loads(run(*args, "--json", **options))
    assert data["ok"] == (options.get("status", 0) == 0)
    if not data["ok"]:
        assert not data.get("checked"), data
    elif "rule" in data:
        assert data["rule"] == "slice-fill-v1" and data["checked"] == GOALS, data
        assert data["profile"] == "checked-slice-v1" and data["scope"] == "typed-ast"
        assert {"exclusive-slice-usize-v1", "prefix-induction-v1"} <= set(data["trusted"])
        assert not data["whole_program"] and not data["native_code"]
    return data


def oracle():
    d = report("prove", MEM, "--strict", "--certify", "fill", "-o", proof)
    assert d == report("replay-proof", MEM, "fill", proof)
    report("check", MEM, "--require-cert", "fill", proof)
    assert report("replay-proof", MEM, "find_byte", proof, status=1)["certificate"] == "rejected"
    for kind, width, swap, guard, step, explicit in product(
            "iu", (8, 16, 32, 64), (0, 1), ("i<data.len", "data.len>i"), ("i+1", "1+i"), (0, 1)):
        text = BASE.replace("i<data.len", guard).replace("i+1", step)
        if swap:
            text = text.replace("slice_mut<u8> data, u8 value", "u8 value, slice_mut<u8> data")
        if explicit:
            text = text[:-2] + "    return;\n}\n"
        source.write_text(text.replace("u8", kind + str(width)))
        data = report(*issue, "--strict")
        assert data["width"] == width and data["signed"] == (kind == "i")
        assert data == report(*replay)
        assert f"fil 1 2 {3-swap} 10\n" in proof.read_text()
    # A concrete execution oracle checks every subslice, including empty
    # views at the end, against extreme signed and unsigned values.
    for kind, value in (("u8", 255), ("i8", -128), ("i64", -2**63), ("u64", 2**64-1)):
        text = [BASE.replace("u8", kind), "i32 main(){"]
        for lo in range(6):
            for hi in range(lo, 6):
                before = [1, 2, 3, 4, 5]
                expected = before.copy()
                expected[lo:hi] = [value] * (hi-lo)
                text.append(f"{{ {kind}[5] buf={before}; paint_all(view_mut(buf,{lo},{hi}),{value});")
                text.extend(f"#check(buf[{i}]=={n});" for i, n in enumerate(expected))
                text.append("}")
        source.write_text("\n".join(text) + "return 0;}")
        report(*issue)
        run("run", source, *flags)
        for level in ("0", "2"):
            exe = folder/"paint"
            run("build", source, *flags, "--opt", level, "-o", exe, native=True)
            run(cc=exe)


def mutate():
    source.write_text(BASE)
    report(*issue)
    original = proof.read_bytes()

    def reject(data):
        assert data != original
        proof.write_bytes(data)
        assert report(*replay, status=1)["certificate"] == "rejected"

    rows = [r for r in original.splitlines(keepends=True) if r.startswith(b"fil ")]
    assert len(rows) == len(set(rows)) == 12
    for row in rows:
        reject(original.replace(row, b""))
        for field in range(1, 5):
            parts = row.split()
            parts[field] = str(int(parts[field])+1).encode()
            reject(original.replace(row, b" ".join(parts)+b"\n"))
    for a, b in zip(rows, rows[1:]):
        reject(original.replace(a+b, b+a))
    for old, new in (
        (b"slice_mut", b"slice"), (b"usize64", b"u64"), (b"u8", b"i8"),
        (b"signature ", b"assume "), (b"exclusive-slice-usize-v1", b"shared-slice-usize-v1"),
        (b"prefix-induction-v1", b"trust"), (b"written once", b"written"),
        (b"exact-coverage", b""), (b"a[i]=v", b"a[0]=v"), (b"fil ", b"ind "),
        (b"fil 1 ", b"fil 01 "), (b"fil 1 ", b"fil 2147483648 "),
        (b"fil 1 2 3 10", b"fil 1 2 2 10"), (b"fil 1 1 6 0", b"fil 1 1 4 0"),
    ):
        reject(original.replace(old, new, 1))
    for data in (original + rows[-1], original[:-1], original + b"\x00", original.ljust(8193,b" ")):
        reject(data)
    # Bind the header to the new, unsafe program. Replay omits symbolic
    # search, so it must reject even a plausible repair of a single row.
    for old, new, goal, changed in (
        ("i=0;", "i=1;", b"i=0\n", b"i=1\n"),
        ("i<data.len", "i<=data.len", b"while i<a.len", b"while i<=a.len"),
        ("i<data.len", "data.len>=i", b"while i<a.len", b"while a.len>=i"),
        ("i=i+1", "i=i+0", b"i=i+1", b"i=i+0"),
        ("i=i+1", "i=i+2", b"i=i+1", b"i=i+2"),
        ("i=i+1", "i=i+2147483647", b"i=i+1", b"i=i+2147483647"),
        ("slice_mut<u8> data, u8 value", "u8 value, slice_mut<u8> data",
         b"parameters a v", b"parameters v a"),
    ):
        source.write_text(BASE.replace(old, new))
        forged = original.replace(goal, changed)
        if new == "i=i+0":
            forged = forged.replace(rows[3], b"fil 10 1 6 1\n")
        if new == "i=i+2":
            forged = forged.replace(rows[5], b"fil 11 1 6 1\n")
        reject(forged)
    proof.write_bytes(original)
    source.write_text(BASE.replace("void ", "async void "))
    assert report(*replay, status=1)["diagnostics"][0]["code"] == "E0400"
    for old, new in (
        ("#terminates ", ""), ("data, u8 value", "data, u8 value, u8 x"),
        ("value) {", "value) #requires(false) {"), ("value) {", "value) #ensures(true) {"),
        ("i=0;", "i=2147483648;"), ("i=0;", "i=0; value=1;"),
        ("#invariant(i<=data.len)", ""), ("i<=data.len", "i<data.len"),
        ("data.len-i", "data.len"), ("i<data.len", "i!=data.len"),
        ("data[i]", "data[0]"), ("data[i]", "data[data.len]"), ("data[i]", "data[i+1]"),
        ("data[i]=value;", "data[i]=0;"), ("data[i]=value;", "data[i]=data[i];"),
        ("data[i]=value;", "data[i]=value; data[i]=value;"),
        ("data[i]=value;", "if(i>0){data[i]=value;}"), ("i=i+1;", "break;"),
        ("i=i+1;", "i=i+1;continue;"), ("i=i+1;", "i=i+1;#check(false);"),
        ("data[i]=value;\n        i=i+1;", "i=i+1;data[i]=value;"), ("u8", "usize"),
    ):
        assert old in BASE
        source.write_text(BASE.replace(old,new))
        d = report(*replay, status=1)
        assert d.get("certificate") == "unsupported", (old, new, d)
    source.write_text(BASE.replace("i=i+1", "i=i+0"))
    report(*issue, status=1)
    assert proof.read_bytes() == original


def cache_and_constructor():
    cache = folder/"proofs"
    args = [*issue, "--proof-cache", cache]
    source.write_text(BASE)
    assert not report(*args)["cacheHit"]
    original = proof.read_bytes()
    source.write_text("// offset\n"+BASE.replace("data","items"))
    assert report(*args)["cacheHit"] and proof.read_bytes() == original
    slot, = cache.iterdir()
    slot.write_bytes(slot.read_bytes().replace(b"fil 0 3 1 14", b"fil 0 3 0 14"))
    assert not report(*args)["cacheHit"] and proof.read_bytes() == original
    for alt in (BASE.replace("i<data.len","data.len>i"), BASE.replace("i+1","1+i"),
                BASE.replace("#terminates", "#noalloc #terminates"), BASE.replace("u8", "i16")):
        source.write_text(alt)
        assert report(*replay, status=1)["certificate"] == "rejected"
        assert not report(*args)["cacheHit"] and report(*args)["cacheHit"]
    driver, tools = folder/"install/build/c100", folder/"install/tools"
    driver.parent.mkdir(parents=True)
    tools.mkdir()
    shutil.copy2(CC, driver)
    shutil.copy2(ROOT/"tools/cert.c100", tools/"cert.c100")
    maker = (ROOT/"tools/derive.c100").read_text()
    # A faulty constructor asserts that the updated singleton was never written.
    (tools/"derive.c100").write_text(maker.replace("io_offer(1,2,source,10)", "io_offer(1,2,0,10)"))
    old = proof.read_bytes()
    assert report(*issue, cc=driver, status=1)["certificate"] == "rejected"
    assert proof.read_bytes() == old
    (tools/"derive.c100").unlink()
    assert report(*replay, cc=driver)["certificate"] == "checked"


def live():
    source.write_text(BASE + ENTRY)
    report(*issue)
    with subprocess.Popen([CC, "live", source, *flags], cwd=folder, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, bufsize=0) as child:
        def read(cmd=None):
            if cmd:
                child.stdin.write(cmd.encode()+b"\n")
            assert select.select([child.stdout], [], [], 15)[0], cmd
            return json.loads(child.stdout.readline())
        try:
            assert read()["activeCertificate"]["function"] == "paint_all"
            assert read("call probe")["value"] == 23
            source.write_text(BASE.replace("i+1","1+i") + ENTRY.replace("23","37"))
            assert read("reload 1")["error"] == "certificate rejected"
            assert read("call probe")["value"] == 23
            report(*issue)
            assert read("reload 1")["activeCertificate"]["revision"] == 2
            assert read("call probe")["value"] == 37
            child.stdin.write(b"quit\n")
            assert child.wait(timeout=10) == 0
        finally:
            if child.poll() is None:
                child.terminate()


with tempfile.TemporaryDirectory(prefix="exclusive fill ") as tmp:
    folder = Path(tmp)
    source, proof = folder/"paint.c100", folder/"paint.cert"
    issue = ["prove", source, "--certify", "paint_all", "-o", proof]
    replay = ["replay-proof", source, "paint_all", proof]
    flags = ["--require-cert", "paint_all", proof]
    oracle()
    mutate()
    cache_and_constructor()
    live()
print("Mutable fill replay passed 128 typed loops, subviews, tampering, cache repair and live rollback")
