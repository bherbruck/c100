"""Independent slice induction, artifact binding, cache repair and live publication."""
import itertools
import json
import operator
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
MEM = ROOT / "std/mem.c100"
GOALS = ["invariant-entry", "variant-bounds", "index-safe", "invariant-step",
         "add-safe", "strict-decrease", "early-bound", "exit-bound", "termination"]
OPS = {"==": operator.eq, "!=": operator.ne, "<": operator.lt, "<=": operator.le,
       ">": operator.gt, ">=": operator.ge}
BASE = """module scan;
#pure #terminates usize seek(slice<u8> data,u8 value)
    #ensures(result<=data.len) {
    usize i=0;
    while(i<data.len) #invariant(i<=data.len) #decreases(data.len-i) {
        if(data[i]==value){return i;}
        i=i+1;
    }
    return data.len;
}
"""
ENTRY = """
i32 probe(){
    u8[6] raw=[3,1,2,3,4,3];
    #check(seek(view(raw,1,1),3)==0);
    return cast<i32>(seek(view(raw,1,5),3));
}
i32 main(){return probe();}
"""


def run(*args, status=0, cc=CC, native=False):
    p = subprocess.run([cc, *args], cwd=folder, capture_output=True, timeout=20,
                       env=None if native else dict(os.environ, PATH=""))
    assert p.returncode == status, (args, p.returncode, p.stdout[:500], p.stderr[:500])
    return p.stdout


def report(*args, status=0, cc=CC):
    d = json.loads(run(*args, "--json", status=status, cc=cc))
    assert d["ok"] == (status == 0), d
    if status == 0 and d.get("rule"):
        assert d["rule"] == "slice-scan-v1" and d["checked"] == GOALS, d
        assert d["scope"] == "typed-ast" and not d["whole_program"] and not d["native_code"]
    return d


def oracle():
    d = report("prove", MEM, "--certify", "find_byte", "-o", proof, "--strict")
    assert d == report("replay-proof", MEM, "find_byte", proof)
    for name in ("fill", "compare"):
        assert report("replay-proof", MEM, name, proof, status=1)["certificate"] == "rejected"
    assert report("replay-proof", MEM, "equal", proof, status=1)["certificate"] == "unsupported"
    for sign, width, op, end in itertools.product("iu", (8,16,32,64), OPS, ("i","data.len")):
        typed = BASE.replace("u8", sign+str(width)).replace("==", op)
        source.write_text(typed.replace("return data.len;", f"return {end};"))
        checked = report(*issue)
        assert checked["width"] == width and checked["signed"] == (sign == "i")
        assert checked == report(*replay)
    # Exercise actual outcomes over empty, prefixed and full views. The
    # certificate itself promises the bound, never first-match behavior.
    for op, compare in OPS.items():
        source.write_text(BASE.replace("==", op) + ENTRY)
        report(*issue)
        expected = next((i for i,v in enumerate((1,2,3,4)) if compare(v,3)), 4)
        run("run", source, *flags, status=expected)
        for level in ("0", "2"):
            exe = folder / "scan"
            run("build", source, *flags, "--opt", level, "-o", exe, native=True)
            run(status=expected, cc=exe)


def mutate():
    source.write_text(BASE)
    report(*issue)
    original = proof.read_bytes()

    def reject(data):
        assert data != original
        proof.write_bytes(data)
        d = report(*replay, status=1)
        assert d.get("certificate") == "rejected" and d["checked"] == [], d

    rows = [r for r in original.splitlines(keepends=True) if r.startswith(b"ind ")]
    assert len(set(rows)) == len(rows) == 8
    for row in rows:
        reject(original.replace(row, b""))
        for field in range(1,5):
            words = row.split()
            words[field] = str(int(words[field]) + 1).encode()
            reject(original.replace(row, b" ".join(words) + b"\n"))
    reject(original.replace(rows[1]+rows[2], rows[2]+rows[1]))
    reject(original + rows[0])
    for a,b in ((b"usize64", b"usize32"), (b"ind ", b"lin "), (b"scan-v1", b"scan-v2"),
                (b"linear-induction-v1", b"guess"), (b"ind 1 ", b"ind 01 "),
                (b"ind 1 ", b"ind 2147483648 "), (b"ind 1 ", b"ind 2147483647 "),
                (b"index-safe ", b""), (b"result<=", b"result<")):
        reject(original.replace(a, b, 1))
    # Rebind the exact header AND adapt the evidence to an unsafe loop.
    # Replay must reject each typed counterexample without symbolic search.
    for old, new, text, amended in (
        ("i=0;", "i=1;", b"i=0\n", b"i=1\n"),
        ("i<data.len", "i<=data.len", b"while i<a.len", b"while i<=a.len"),
        ("i=i+1", "i=i+0", b"i=i+1", b"i=i+0"),
        ("i=i+1", "i=i+2", b"i=i+1", b"i=i+2"),
        ("i=i+1", "i=i+2147483647", b"i=i+1", b"i=i+2147483647"),
    ):
        source.write_text(BASE.replace(old, new, 1))
        forged = original.replace(text, amended)
        if new == "i=i+0":  # invariant preserved, variant unchanged
            forged = forged.replace(rows[3], b"ind 10 1 6 1\n")
        reject(forged)
    proof.write_bytes(original)
    for old,new in (
        ("#pure ", ""), ("#terminates ", ""), ("slice<u8>", "slice_mut<u8>"),
        ("#ensures", "#requires(false) #ensures"), ("result<=", "result<"),
        ("#invariant(i<=data.len)", ""), ("i<=data.len", "i<data.len"),
        ("data.len-i", "data.len"), ("data[i]", "data[i+1]"), ("data[i]", "value"),
        ("return i;", "return data.len;"), ("i=i+1;", "i=i+1;continue;"),
        ("i=i+1;", "break;"), ("i=i+1;", "i=1+i;"), ("return data.len;", "return 0;"),
        ("{return i;}", "{return i;}else{}"), ("usize i=0;", "usize i=0;#check(true);"),
    ):
        assert old in BASE
        source.write_text(BASE.replace(old,new,1))
        d = report(*replay, status=1)
        if new == "slice_mut<u8>":
            assert d["diagnostics"][0]["code"] == "E0600", d
        else:
            assert d.get("certificate") == "unsupported", (new,d)
    source.write_text(BASE.replace("i=i+1","i=i+0"))
    report(*issue, status=1)
    assert proof.read_bytes() == original


def cache():
    cache_dir = folder / "proofs"
    args = [*issue, "--proof-cache", cache_dir]
    source.write_text(BASE)
    assert not report(*args)["cacheHit"]
    original = proof.read_bytes()
    source.write_text("// moved\n" + BASE.replace("data","items"))
    assert report(*args)["cacheHit"] and proof.read_bytes() == original
    slot, = cache_dir.iterdir()
    slot.write_bytes(slot.read_bytes().replace(b"ind 11 1 6 0", b"ind 11 1 6 1"))
    assert not report(*args)["cacheHit"] and proof.read_bytes() == original
    for changed in (BASE.replace("==","!="), BASE.replace("u8","i8"),
                    BASE.replace("return data.len;", "return i;")):
        source.write_text(changed)
        assert report(*replay, status=1)["certificate"] == "rejected"
        assert not report(*args)["cacheHit"] and report(*args)["cacheHit"]
    driver = folder/"install/build/c100"
    tools = folder/"install/tools"
    driver.parent.mkdir(parents=True)
    tools.mkdir()
    shutil.copy2(CC, driver)
    shutil.copy2(ROOT/"tools/cert.c100", tools/"cert.c100")
    maker = (ROOT/"tools/derive.c100").read_text()
    (tools/"derive.c100").write_text(maker.replace("io_offer(base+11,1,base+6,drop)", "io_offer(base+11,1,base+6,1)"))
    before = proof.read_bytes()
    assert report(*issue, cc=driver, status=1)["certificate"] == "rejected"
    assert proof.read_bytes() == before
    (tools/"derive.c100").unlink()
    assert report(*replay, cc=driver)["certificate"] == "checked"


def live(native):
    source.write_text(BASE + ENTRY)
    report(*issue)
    args = [CC, "live", source, *flags]
    if native:
        args.append("--native")
    with subprocess.Popen(args, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          bufsize=0) as p:
        def read(command=None):
            if command:
                p.stdin.write(command.encode()+b"\n")
            assert select.select([p.stdout], [], [], 15)[0], command
            return json.loads(p.stdout.readline())
        try:
            assert read()["activeCertificate"]["function"] == "seek"
            assert read("call probe")["value"] == 2
            source.write_text(BASE.replace("==","!=") + ENTRY)
            old = read("reload 1")
            assert old["revision"] == 1 and old["error"] == "certificate rejected", old
            assert read("call probe")["value"] == 2
            report(*issue)
            good = proof.read_bytes()
            proof.write_bytes(good.replace(b"ind 5 1 6 0", b"ind 5 1 6 1"))
            assert read("reload 1")["error"] == "certificate rejected"
            assert read("call probe")["value"] == 2
            proof.write_bytes(good)
            assert read("reload 1")["activeCertificate"]["revision"] == 2
            assert read("call probe")["value"] == 0
            p.stdin.write(b"quit\n")
            assert p.wait(timeout=10) == 0
        finally:
            if p.poll() is None:
                p.terminate()


with tempfile.TemporaryDirectory(prefix="scan certificate ") as tmp:
    folder = Path(tmp)
    source, proof = folder/"scan.c100", folder/"seek.cert"
    issue = ["prove",source,"--certify","seek","-o",proof]
    replay = ["replay-proof",source,"seek",proof]
    flags = ["--require-cert","seek",proof]
    oracle()
    mutate()
    cache()
    live(False)
    live(True)
print("Slice induction passed 96 typed scans, malformed evidence, forged goals, cache and live checks")
