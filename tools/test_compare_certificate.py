"""Check two-slice induction, first-match order, exhaustion and stale evidence."""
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
GOALS = ["both-invariant-entries", "variant-bounds", "both-indices-safe",
         "both-invariant-steps", "add-safe", "strict-decrease", "termination",
         "equal-prefix", "first-difference", "exhaustion", "lexicographic-order",
         "result-range", "zero-implies-equal-lengths"]
BASE = """module lexical;
#pure #terminates i32 lex(slice<u8> a, slice<u8> b)
    #ensures(-1<=result && result<=1)
    #ensures(result!=0 || a.len==b.len)
{
    usize i=0;
    while(i<a.len && i<b.len)
        #invariant(i<=a.len && i<=b.len)
        #decreases(a.len-i)
    {
        u8 x=a[i];
        u8 y=b[i];
        if(x<y){return -1;}
        if(x>y){return 1;}
        i=i+1;
    }
    if(a.len<b.len){return -1;}
    if(a.len>b.len){return 1;}
    return 0;
}
"""
ENTRY = """
i32 probe(){
    u8[3] data=[0,0,255];
    return lex(view(data,0,2),view(data,1,3)) + 10;
}
i32 main(){return probe();}
"""


def run(*args, cc=CC, status=0, native=False):
    p = subprocess.run([cc, *args], cwd=folder, timeout=60, capture_output=True,
                       env=None if native else dict(os.environ, PATH=""))
    assert p.returncode == status, (args, p.returncode, p.stdout[:500], p.stderr[:500])
    return p.stdout


def report(*args, **options):
    data = json.loads(run(*args, "--json", **options))
    assert data["ok"] == (options.get("status", 0) == 0), data
    if not data["ok"]:
        assert not data.get("checked"), data
    elif "rule" in data:
        assert data["rule"] == "slice-compare-v1" and data["checked"] == GOALS, data
        assert data["profile"] == "checked-slice-v1" and data["scope"] == "typed-ast"
        assert {"shared-slice-usize-v1", "lexicographic-induction-v1",
                "integer-total-order-v1", "nonnegative-linear-v1"} <= set(data["trusted"])
        assert not data["whole_program"] and not data["native_code"]
    return data


def oracle():
    d = report("prove", MEM, "--strict", "--certify", "compare", "-o", proof)
    assert d == report("replay-proof", MEM, "compare", proof)
    report("check", MEM, "--require-cert", "compare", proof)
    assert report("replay-proof", MEM, "fill", proof, status=1)["certificate"] == "rejected"
    # Reversing the first pair makes != sufficient for the remaining
    # unequal case. At exhaustion even equality can be tested first.
    for sign, width, variant, step, swapped, equal in product(
            "iu", (8, 16, 32, 64), "ab", ("i+1", "1+i"), (0, 1), (0, 1)):
        text = BASE.replace("a.len-i", variant+".len-i").replace("i+1", step)
        if swapped:
            text = text.replace("x<y){return -1;", "y<x){return 1;")
            text = text.replace("x>y){return 1;", "x!=y){return -1;")
        if equal:
            text = text.replace("a.len<b.len){return -1;", "b.len==a.len){return 0;")
            text = text.replace("    return 0;", "    return -1;")
        source.write_text(text.replace("u8", sign + str(width)))
        issued = report(*issue)
        assert issued["signed"] == (sign == "i") and issued["width"] == width
        assert issued == report(*replay)
    # Aliasing shared slices, empty inputs, equal prefixes, extreme
    # values, a proper prefix and a mismatch overriding the length order.
    for kind, low, high in (("u8", 0, 255), ("i8", -128, 127),
                            ("i64", -2**63, 2**63-1), ("u64", 0, 2**64-1)):
        buf = [low, high, low, low, high, high, low]
        slices = [(0,0), (7,7), (0,1), (0,2), (0,3), (3,6), (3,7), (1,5), (5,7)]
        text = [BASE.replace("u8", kind), "i32 main(){", f"{kind}[7] arr={buf};"]
        for (lo, hi), (start, end) in product(slices, repeat=2):
            a, b = buf[lo:hi], buf[start:end]
            order = (a > b) - (a < b)
            text.append(f"#check(lex(view(arr,{lo},{hi}),view(arr,{start},{end}))=={order});")
        source.write_text("\n".join(text) + "return 0;}")
        report(*issue)
        run("run", source, *flags)
        for level in ("0", "2"):
            exe = folder/"lex"
            run("build", source, *flags, "--opt", level, "-o", exe, native=True)
            run(cc=exe)


def mutate():
    source.write_text(BASE)
    report(*issue)
    original = proof.read_bytes()

    def reject(data):
        assert data != original
        proof.write_bytes(data)
        assert report(*replay, status=1)["certificate"] == "rejected", data

    rows = [r for r in original.splitlines(keepends=True) if r.startswith(b"lex ")]
    assert len(rows) == len(set(rows)) == 20
    for row in rows:
        reject(original.replace(row, b""))
        for field in range(1, 5):
            parts = row.split()
            parts[field] = str(int(parts[field])+1).encode()
            reject(original.replace(row, b" ".join(parts)+b"\n"))
    for a, b in zip(rows, rows[1:]):
        reject(original.replace(a+b, b+a))
    for old, new in (
        (b"slice<u8>", b"slice_mut<u8>"), (b"usize64", b"u64"), (b"u8", b"i8"),
        (b"signature ", b"assume "), (b"shared-slice-usize-v1", b"exclusive-slice-usize-v1"),
        (b"lexicographic-induction-v1", b"trust"), (b"first-difference", b"any-difference"),
        (b"lexicographic-order", b""), (b"y=b[i]", b"y=a[i]"), (b"lex ", b"fil "),
        (b"lex 1 ", b"lex 01 "), (b"lex 1 ", b"lex 2147483648 "),
        (rows[9], rows[2]), (rows[6], rows[13]), (rows[14], rows[17]),
    ):
        reject(original.replace(old, new, 1))
    for data in (original + rows[-1], original[:-1], original + b"\x00", original.ljust(8193,b" ")):
        reject(data)
    # Supply matching headers AND coherent executed paths for incorrect
    # programs. A path certificate alone would miss these order failures.
    for old, new, goal, changed, edits in (
        ("i=0;", "i=1;", "i=0\n", "i=1\n", {}),
        ("i<a.len", "i<=a.len", "while i<a.len", "while i<=a.len", {}),
        ("i<b.len", "i<=b.len", "&&i<b.len", "&&i<=b.len", {}),
        ("i=i+1", "i=i+0", "i=i+1", "i=i+0", {3:"10 1 6 1", 10:"26 1 22 1"}),
        ("i=i+1", "i=i+2", "i=i+1", "i=i+2", {5:"11 1 6 1", 12:"27 1 22 1"}),
        ("i=i+1", "i=i+2147483647", "i=i+1", "i=i+2147483647", {}),
        ("x<y", "x<=y", "x<y", "x<=y", {14:"0 1 0 0"}),
        ("x>y", "x<y", "x>y", "x<y", {16:"0 2 2 3"}),
        ("x<y", "x<x", "x<y", "x<x", {15:"0 0 2 3"}),
        ("x<y){return -1;", "x<y){return 1;", "x<y return -1", "x<y return 1", {15:"0 0 0 2"}),
        ("x>y){return 1;", "x>y){return 0;", "x>y return 1", "x>y return 0", {16:"0 2 1 1"}),
        ("a.len<b.len", "a.len<=b.len", "a.len<b.len", "a.len<=b.len", {17:"3 1 0 0"}),
        ("a.len>b.len", "b.len>a.len", "a.len>b.len", "b.len>a.len", {19:"2 2 2 1"}),
        ("return 0;", "return 1;", "return 0", "return 1", {17:"3 1 2 2"}),
    ):
        assert old in BASE and goal.encode() in original
        source.write_text(BASE.replace(old, new))
        forged = original.replace(goal.encode(), changed.encode())
        for index, payload in edits.items():
            forged = forged.replace(rows[index], f"lex {payload}\n".encode())
        reject(forged)
    proof.write_bytes(original)
    for old, new in (
        ("#pure ", ""), ("#terminates ", ""), ("b)", "b, u8 extra)"),
        ("#ensures(-1", "#requires(false) #ensures(-1"),
        ("#ensures(result", "#ensures(true) #ensures(result"),
        ("-1<=result", "0<=result"), ("result<=1", "result<=0"),
        ("result!=0", "result==0"), ("a.len==b.len", "a.len==a.len"),
        ("i=0;", "i=2147483648;"), ("i=0;", "i=0; #check(false);"),
        ("i<=b.len", "i<=a.len"), ("a.len-i", "a.len"),
        ("i<a.len && i<b.len", "i<a.len || i<b.len"), ("i<b.len", "i<a.len"),
        ("x=a[i]", "x=b[i]"), ("y=b[i]", "y=a[i]"), ("y=b[i]", "y=b[0]"),
        ("x=a[i]", "x=a[i+1]"), ("y=b[i]", "y=b[b.len]"),
        ("y=b[i];", "y=b[i]; x=y;"), ("x<y", "x<b[i]"), ("x>y", "x>0"),
        ("return -1;", "return -2;"), ("return -1;", "#check(false); return -1;"),
        ("i=i+1;", "break;"), ("i=i+1;", "i=i+1;continue;"),
        ("a.len<b.len", "i<b.len"), ("u8", "usize"), ("u8", "isize"),
    ):
        assert old in BASE
        source.write_text(BASE.replace(old, new))
        data = report(*replay, status=1)
        assert data.get("certificate") == "unsupported", (old, new, data)
    source.write_text(BASE.replace("x<y){return -1;", "x<y){return 1;"))
    assert report(*issue, status=1)["certificate"] == "rejected"
    assert proof.read_bytes() == original


def cache_and_constructor():
    cache = folder/"proofs"
    args = [*issue, "--proof-cache", cache]
    source.write_text(BASE)
    assert not report(*args)["cacheHit"]
    original = proof.read_bytes()
    source.write_text("// offset\n"+BASE.replace(" x=", " item=").replace("if(x", "if(item"))
    assert report(*args)["cacheHit"] and proof.read_bytes() == original
    slot, = cache.iterdir()
    slot.write_bytes(slot.read_bytes().replace(b"lex 3 1 2 1", b"lex 1 1 2 1"))
    assert not report(*args)["cacheHit"] and proof.read_bytes() == original
    for alt in (BASE.replace("a.len-i", "b.len-i"), BASE.replace("i+1", "1+i"),
                BASE.replace("x<y", "y>x"), BASE.replace("u8", "i16")):
        source.write_text(alt)
        assert report(*replay, status=1)["certificate"] == "rejected"
        assert not report(*args)["cacheHit"] and report(*args)["cacheHit"]
    driver, tools = folder/"install/build/c100", folder/"install/tools"
    driver.parent.mkdir(parents=True)
    tools.mkdir()
    shutil.copy2(CC, driver)
    shutil.copy2(ROOT/"tools/cert.c100", tools/"cert.c100")
    maker = (ROOT/"tools/derive.c100").read_text()
    # Pretend that only the first slice is exhausted in the equal case.
    (tools/"derive.c100").write_text(maker.replace("offer_lex(3,1,0,0)", "offer_lex(1,1,0,0)"))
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
            assert select.select([child.stdout], [], [], 30)[0], cmd
            return json.loads(child.stdout.readline())
        try:
            assert read()["activeCertificate"]["function"] == "lex"
            assert read("call probe")["value"] == 9
            source.write_text(BASE.replace("x<y","y>x") + ENTRY.replace("10","20"))
            assert read("reload 1")["error"] == "certificate rejected"
            assert read("call probe")["value"] == 9
            report(*issue)
            assert read("reload 1")["activeCertificate"]["revision"] == 2
            assert read("call probe")["value"] == 19
            child.stdin.write(b"quit\n")
            assert child.wait(timeout=10) == 0
        finally:
            if child.poll() is None:
                child.terminate()


with tempfile.TemporaryDirectory(prefix="lexicographic replay ") as tmp:
    folder = Path(tmp)
    source, proof = folder/"lex.c100", folder/"lex.cert"
    issue = ["prove", source, "--certify", "lex", "-o", proof]
    replay = ["replay-proof", source, "lex", proof]
    flags = ["--require-cert", "lex", proof]
    oracle()
    mutate()
    cache_and_constructor()
    live()
print("Slice comparison passed 128 typed loops, first differences, exhaustion, forged rows and live rollback")
