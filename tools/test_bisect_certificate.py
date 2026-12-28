"""Replay safety and progress for both branches of a narrowing slice search."""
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
SEARCH = ROOT / "std/search.c100"
BASE = SEARCH.read_text().replace("module std.search;", "module lookup;")
NAME = "lower_bound"
GOALS = ["invariant-entry", "variant-bounds", "divisor-nonzero", "midpoint-safe", "index-safe",
         "increment-safe", "both-invariant-steps", "both-strict-decreases", "exit-bound", "termination"]
OPS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
       "==": operator.eq, "!=": operator.ne}
PROBE = """
i32 probe() {
    i32[7] data = [-8, 1, 3, 3, 5, 7, 12];
    #check(lower_bound(view(data,2,2),3) == 0);
    return cast<i32>(lower_bound(view(data,1,6),3));
}
i32 main() { return probe(); }
"""


def run(*args, cc=CC, status=0, native=False):
    p = subprocess.run([cc, *args], cwd=folder, capture_output=True, timeout=30,
                       env=None if native else dict(os.environ, PATH=""))
    assert p.returncode == status, (args, p.returncode, p.stdout[:500], p.stderr[:500])
    return p.stdout


def report(*args, cc=CC, status=0):
    data = json.loads(run(*args, "--json", cc=cc, status=status))
    assert data["ok"] == (status == 0), data
    if status:
        assert not data.get("checked"), data
    elif "rule" in data:
        assert data["rule"] == "slice-bisect-v1" and data["checked"] == GOALS, data
        assert {"shared-slice-usize-v1", "integer-bisection-v1", "natural-division-v1",
                "nonnegative-linear-v1"} <= set(data["trusted"])
        assert data["scope"] == "typed-ast" and not data["whole_program"] and not data["native_code"]
    return data


def oracle():
    d = report("prove", SEARCH, "--strict", "--certify", NAME, "-o", proof)
    assert report("replay-proof", SEARCH, NAME, proof) == d
    report("check", SEARCH, *flags)
    # Exercise the extreme mathematical cursor range without materializing
    # large arrays. Check both backedges independently of all data values.
    maximum = (1 << 64) - 1
    for divisor in (2, 3, 2147483647):
        for length in (*range(12), maximum-1, maximum):
            for hi in (1, length//2, length):
                if not 0 < hi <= length:
                    continue
                for lo in (0, hi//2, hi-1):
                    mid = lo + (hi-lo)//divisor
                    assert lo <= mid < hi <= length and mid+1 <= maximum
                    for a, b in ((mid+1, hi), (lo, mid)):
                        assert a <= b <= length and b-a < hi-lo
        source.write_text(BASE.replace("/ 2;", f"/ {divisor};"))
        assert report(*issue) == report(*replay)
        assert f"bis 9 1 8 {divisor-2}\n" in proof.read_text()
    for sign, bits, op, end in itertools.product("iu", (8, 16, 32, 64), OPS, ("lo", "hi")):
        typed = BASE.replace("i32", sign+str(bits)).replace("] < key", f"] {op} key")
        source.write_text(typed.replace("return lo;", f"return {end};"))
        d = report(*issue)
        assert d["width"] == bits and d["signed"] == (sign == "i")
        assert d == report(*replay)
    # The safe loop may compare in any direction. A nonmonotone test
    # still has to terminate and match the two-way reference execution.
    values = [1, 3, 3, 5, 7]
    for op, compare in OPS.items():
        source.write_text(BASE.replace("] < key", f"] {op} key") + PROBE)
        report(*issue)
        lo, hi = 0, len(values)
        while lo < hi:
            mid = lo + (hi-lo)//2
            if compare(values[mid], 3):
                lo = mid+1
            else:
                hi = mid
        run("run", source, *flags, status=lo)
        for level in ("0", "2"):
            exe = folder / "run"
            run("build", source, *flags, "--opt", level, "-o", exe, native=True)
            run(cc=exe, status=lo)


def mutate():
    source.write_text(BASE)
    report(*issue)
    original = proof.read_bytes()

    def reject(data):
        assert original != data
        proof.write_bytes(data)
        assert report(*replay, status=1)["certificate"] == "rejected"

    rows = [line for line in original.splitlines(keepends=True) if line.startswith(b"bis ")]
    assert len(rows) == len(set(rows)) == 13
    for row in rows:
        reject(original.replace(row, b""))
        for field in range(1, 5):
            words = row.split()
            words[field] = str(int(words[field])+1).encode()
            reject(original.replace(row, b" ".join(words)+b"\n"))
    reject(original.replace(rows[0]+rows[1], rows[1]+rows[0]))
    reject(original + rows[-1])
    reject(original[:-1])
    reject(original + b"\x00")
    reject(original.ljust(8193, b" "))
    for old, new in ((b"usize64", b"usize32"), (b"bisect-v1", b"bisect-v2"),
                     (b"integer-bisection-v1", b"trust"), (b"index-safe", b""),
                     (b"bis ", b"ind "), (b"bis 1 ", b"bis 01 "), (b"bis 1 ", b"bis -1 "),
                     (b"bis 1 ", b"bis 2147483648 "), (b"bis 1 ", b"bis 2147483647 "),
                     (b"bis 14 2 7 1", b"bis 15 2 7 1")):
        reject(original.replace(old, new, 1))
    # Rebind the actual changed goal and try to repair the witness too.
    # Replay skips ordinary symbolic search, so the kernel must catch this.
    for old, new, text, forged in (
        ("lo = 0;", "lo = 1;", b"lo=0", b"lo=1"),
        ("while (lo < hi)", "while (lo <= hi)", b"while lo<hi", b"while lo<=hi"),
        ("/ 2;", "/ 0;", b"(hi-lo)/2", b"(hi-lo)/0"),
        ("/ 2;", "/ 1;", b"(hi-lo)/2", b"(hi-lo)/1"),
        ("mid + 1", "mid + 0", b"mid+1", b"mid+0"),
        ("mid + 1", "mid + 2", b"mid+1", b"mid+2"),
        ("mid + 1", "mid + 2147483647", b"mid+1", b"mid+2147483647"),
    ):
        assert old in BASE
        source.write_text(BASE.replace(old, new, 1))
        amended = original.replace(text, forged)
        if new == "mid + 0":  # succeeds on preservation but fails strict decrease
            amended = amended.replace(rows[8], b"bis 15 1 7 1\n")
        if new == "mid + 2":
            amended = amended.replace(rows[10], b"bis 8 1 7 1\n")
        reject(amended)
    proof.write_bytes(original)
    for old, new in (
        ("#pure ", ""), ("#terminates", ""), ("result <=", "result <"),
        ("#ensures", "#requires(false) #ensures"), ("lo = 0;", "lo = 2147483648;"),
        ("hi = values.len;", "hi = lo;"), ("lo <= hi && ", ""), ("hi <=", "lo <="),
        ("#decreases(hi - lo)", "#decreases(hi)"), ("lo + (hi - lo)", "(lo + hi)"),
        ("(hi - lo) /", "(lo - hi) /"), ("/ 2;", "/ 2147483648;"),
        ("values[mid]", "values[hi]"), ("values[mid]", "values[mid + 1]"),
        ("lo = mid", "hi = mid"), ("continue;", "break;"), ("continue;", ""),
        ("hi = mid;", "hi = lo;"), ("hi = mid;", "hi = mid + 1;"),
        ("hi = mid;", "hi = mid; #check(false);"), ("return lo;", "return values.len;"),
    ):
        assert old in BASE
        source.write_text(BASE.replace(old, new, 1))
        assert report(*replay, status=1).get("certificate") == "unsupported", new
    for elem in ("usize", "isize"):
        source.write_text(BASE.replace("i32", elem))
        assert report(*replay, status=1)["certificate"] == "unsupported"
    source.write_text(BASE.replace("slice<i32>", "slice_mut<i32>"))
    assert report(*replay, status=1)["diagnostics"][0]["code"] == "E0600"
    source.write_text(BASE.replace("mid + 1", "mid + 0"))
    report(*issue, status=1)
    assert proof.read_bytes() == original


def cache():
    cached = [*issue, "--proof-cache", folder / "cache"]
    source.write_text(BASE)
    assert not report(*cached)["cacheHit"]
    bound = proof.read_bytes()
    source.write_text("// offset\n" + BASE.replace("values", "items"))
    assert report(*cached)["cacheHit"] and proof.read_bytes() == bound
    slot, = (folder / "cache").iterdir()
    lemma = slot.read_bytes()
    slot.write_bytes(lemma.replace(b"bis 14 2 7 1", b"bis 14 1 7 1"))
    assert not report(*cached)["cacheHit"] and slot.read_bytes() == lemma
    for old, new in (("] < key", "] <= key"), ("i32", "u32"), ("/ 2;", "/ 3;"),
                     ("return lo;", "return hi;")):
        source.write_text(BASE.replace(old, new))
        assert report(*replay, status=1)["certificate"] == "rejected"
        assert not report(*cached)["cacheHit"] and report(*cached)["cacheHit"]
    # A constructor with a bogus integer cut has no authority. Independent
    # replay and a cache hit both work with the constructor removed.
    cc = folder / "install/build/c100"
    tools = folder / "install/tools"
    cc.parent.mkdir(parents=True)
    tools.mkdir()
    shutil.copy2(CC, cc)
    shutil.copy2(ROOT / "tools/cert.c100", tools)
    maker = tools / "derive.c100"
    maker.write_text((ROOT / "tools/derive.c100").read_text().replace(
        "io_offer(14,2,7,1)", "io_offer(14,1,7,1)"))
    bound = proof.read_bytes()
    assert report(*issue, cc=cc, status=1)["certificate"] == "rejected"
    assert proof.read_bytes() == bound
    maker.unlink()
    assert report(*replay, cc=cc)["certificate"] == "checked"
    assert report(*cached, cc=cc)["cacheHit"]


def live(native):
    source.write_text(BASE + PROBE)
    report(*issue)
    cmd = [CC, "live", source, *flags] + (["--native"] if native else [])
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as p:
        def read(command=None):
            if command:
                p.stdin.write(command.encode()+b"\n")
            assert select.select([p.stdout], [], [], 20)[0], command
            return json.loads(p.stdout.readline())
        try:
            assert read()["activeCertificate"]["function"] == NAME
            slot = read("handle probe")["handle"]
            assert read("call " + slot)["value"] == 1
            source.write_text(BASE.replace("] < key", "] <= key") + PROBE)
            stale = read("reload 1")
            assert stale["revision"] == 1 and stale["error"] == "certificate rejected"
            assert read("call " + slot)["value"] == 1
            report(*issue)
            good = proof.read_bytes()
            proof.write_bytes(good.replace(b"bis 9 1 8 0", b"bis 9 1 8 1"))
            assert read("reload 1")["error"] == "certificate rejected"
            assert read("call " + slot)["value"] == 1
            proof.write_bytes(good)
            assert read("reload 1")["activeCertificate"]["revision"] == 2
            assert read("call " + slot)["value"] == 3
            p.stdin.write(b"quit\n")
            assert p.wait(timeout=10) == 0
        finally:
            if p.poll() is None:
                p.terminate()


with tempfile.TemporaryDirectory(prefix="checked bisection ") as tmp:
    folder = Path(tmp)
    source, proof = folder / "lookup.c100", folder / "lookup.cert"
    flags = ["--require-cert", NAME, proof]
    issue = ["prove", source, "--certify", NAME, "-o", proof]
    replay = ["replay-proof", source, NAME, proof]
    oracle()
    mutate()
    cache()
    live(False)
    live(True)
print("Shared-slice bisection passed integer induction, forged rows, cache, rollback and native replay")
