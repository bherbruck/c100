"""Cooperative batch cancellation, ordered errors, admission, and live edits."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT/"build/c100").resolve()
SAMPLE = (ROOT/"examples/parallel/try_map.c100").read_text()
WORKER = """#pure #terminates
Option<u32> job(u32 x) #requires(x != 99) #requires(x != 98) {
    if (x == 0) { return None; }
    return Some(x);
}
"""
CALL = "parallel_try_map(view(input,1,5),view_mut(output,1,5),job,4)"
SOURCE = "module test;\n" + WORKER + """
i32 main() {
    u32[6] input = [99,5,0,6,7,98];
    u32[6] output = [11,12,13,14,15,16];
    auto batch = """ + CALL + """;
    match (batch) {
        Ok(n) => { #check(n == 4); return cast<i32>(output[1]); }
        Err(i) => {
            #check(output[0] == 11 && output[1] == 12 && output[2] == 13);
            #check(output[3] == 14 && output[4] == 15 && output[5] == 16);
            return cast<i32>(i);
        }
    }
}
"""


def run(*args, status=0):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert p.returncode == status, (args, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def compare(code, status=0, trap=None, repeat=1):
    src.write_text(code)
    if trap:
        status = 101
    ref = run(CC, "run", src, status=status)
    if trap:
        assert ref.stderr.startswith(trap + " at ["), ref
    else:
        assert not ref.stderr, ref
    for opt in ("0", "2"):
        run(CC, "build", src, "--opt", opt, "-o", exe)
        for _ in range(repeat):
            got = run(exe, status=status)
            assert (ref.stdout, ref.stderr) == (got.stdout, got.stderr), (ref, got)
    return ref.stderr


def reject(code, error):
    src.write_text(code)
    report = json.loads(run(CC, "check", src, "--json", status=1).stdout)
    assert error in [d["code"] for d in report["diagnostics"]], (code, report)


def live(flags):
    src.write_text(SOURCE)
    with subprocess.Popen([CC, "live", src, *flags], cwd=ROOT, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        def request(command=None):
            if command:
                print(command, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())
        try:
            assert request()["ok"]
            assert request("call main")["value"] == 1  # Err(1), unchanged output
            src.write_text(SOURCE.replace("x == 0", "x == 1"))
            changed = request("reload 1")
            assert changed["ok"] and changed["revision"] == 2, changed
            if flags:
                assert changed["native_emitted"] == 1, changed
            assert request("call main")["value"] == 5  # Ok(4), committed output
            src.write_text(SOURCE.replace("#pure ", ""))
            failed = request("reload 2")
            assert not failed["ok"] and failed["revision"] == 2, failed
            assert request("call main")["value"] == 5
            src.write_text(SOURCE.replace("x == 0", "x == 6"))
            assert request("reload 2")["ok"]
            assert request("call main")["value"] == 2
        finally:
            if proc.poll() is None:
                print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=15) == 0


with tempfile.TemporaryDirectory(prefix="cancel map ") as work:
    src = Path(work)/"test.c100"
    exe = Path(work)/"out"
    compare(SAMPLE)
    compare(SAMPLE.replace("view(input, 0, 4), view_mut(output, 0, 4)", "input, output")
            .replace("normalize, 3", "normalize"))
    compare(SOURCE.replace("5,0,6,7", "0,99,0,98"), repeat=8)
    compare(SOURCE.replace("5,0,6,7", "5,1,6,0"), status=3)
    for width in (1, 4, 16):
        text = SOURCE.replace(",job,4", ",job," + str(width))
        compare(text.replace("5,0,6,7", "5,0,99,0"), status=1, repeat=8)
        a = compare(text.replace("5,0,6,7", "5,99,0,98"), trap="T0004", repeat=8)
        b = compare(text.replace("5,0,6,7", "5,98,99,0"), trap="T0004", repeat=8)
        assert a != b, (a, b)  # two different failing precondition spans
    empty = SOURCE.replace(",1,5)", ",1,1)").replace("n == 4", "n == 0")
    compare(empty, status=12)
    for width in (0, 17):
        compare(empty.replace(",job,4", ",job," + str(width)), trap="T0006")
    compare(SOURCE.replace("output,1,5", "output,0,5"), trap="T0006")
    # ? must propagate the cancelled index before any subsequent writes.
    propagation = "module test;\n" + WORKER + """
Result<usize,usize> collect(slice<u32> data, slice_mut<u32> dst) {
    usize n = parallel_try_map(data,dst,job,3)?;
    dst[0] = 17;
    return Ok(n);
}
i32 main() {
    u32[2] data = [1,0];
    u32[2] dst = [4,5];
    match (collect(view(data,0,2),view_mut(dst,0,2))) {
        Err(i) => { #check(i == 1 && dst[0] == 4 && dst[1] == 5); }
        Ok(n) => { #check(n == 2 && dst[0] == 17 && dst[1] == 8); }
    }
    return 0;
}
"""
    compare(propagation)
    compare(propagation.replace("[1,0]", "[1,8]"))
    compare("""module bits;
#pure #terminates Option<u64> raw(f64 x) { return Some(f64_bits(x)); }
i32 main() {
    f64[2] data = [0.0,-0.0];
    u64[2] dst = [4,5];
    match (parallel_try_map(view(data,0,2),view_mut(dst,0,2),raw,2)) {
        Err(i) => { return 1; }
        Ok(n) => { #check(n == 2 && dst[0] == 0 && dst[1] == 9223372036854775808); }
    }
    return 0;
}
""")
    compare("module shadow; i32 parallel_try_map(bool b) { return 0; }"
            " i32 main() { return parallel_try_map(false); }")
    for old, new in [
        (WORKER, "#pure #terminates u32 job(u32 x){return x;}"),
        (WORKER, "#pure #terminates Option<u32> job(u64 x){return None;}"),
        (WORKER, "#pure #terminates Result<u32,u32> job(u32 x){return Ok(x);}"),
        (WORKER, "#pure #terminates Option<Option<u32>> job(u32 x){return Some(Some(x));}"),
        ("u32[6] output", "u64[6] output"), ("job,4", "job,true"), (",job,4", ""),
        ("#pure ", ""), ("#terminates", ""), ("auto batch", "Result<u32,usize> batch"),
        ("auto batch", "Result<usize,u32> batch"),
        ("parallel_try_map", "parallel_map"),
    ]:
        reject(SOURCE.replace(old, new), "E0400")
    reject(SOURCE.replace("auto batch", "auto f=job; auto batch")
           .replace("job,4", "f,4"), "E0400")
    reject(SOURCE.split("auto batch")[0] + CALL + ";return 0;}", "E0400")
    for old, new in [
        ("view_mut(output", "view_mut(input"), ("view_mut(output", "view(output"),
        ("view(input", "view_mut(input"), ("job,4", "job,cast<usize>(output[1])"),
    ]:
        reject(SOURCE.replace(old, new), "E0500")
    const = SOURCE.replace("auto batch", "const auto dst=view_mut(output,1,5);auto batch")
    const = const.replace(",view_mut(output,1,5),job", ",dst,job")
    reject(const, "E0500")
    reject(const.split("auto batch")[0].replace(WORKER, "#pure #terminates u32 job(u32 x){return x;}")
           + "parallel_map(view(input,1,5),dst,job,4);return 0;}", "E0500")
    for flags in ["#pure", "#noalloc", "#noblock", "#effects(alloc,external,block)"]:
        reject(SOURCE.replace("i32 main", flags + " i32 main"), "E0600")
    reject(SOURCE.replace("i32 main", "#terminates i32 main"), "E0700")
    reject(SOURCE.replace("Some(x)", "Some(x+1)"), "E0700")
    reject(SOURCE.replace("i32 main", "async usize w(){return 2;}async i32 go")
           .replace("job,4", "job,await w()") + "i32 main(){return 0;}", "E0500")
    src.write_text(SOURCE)
    inventory = json.loads(run(CC, "prove", src, "--json").stdout)
    batch, = [item for item in inventory["obligations"] if item["kind"] == "parallel batch"]
    assert batch["enforcement"] == "guarded" and batch["status"] == "unknown"
    run(CC, "prove", src, "--strict", status=1)
    exe.write_bytes(b"previous")
    for flags in [["--freestanding"], ["--cache", work], ["--host", "bootstrap/host.c"]]:
        run(CC, "build", src, *flags, "-o", exe, status=1)
        assert exe.read_bytes() == b"previous"
    live([])
    live(["--native"])
    if os.getenv("C100_LLVM_LIB"):
        live(["--native", "--llvm-lib", os.environ["C100_LLVM_LIB"]])
print("Ordered cooperative cancellation, staged results and live worker replacement passed")
