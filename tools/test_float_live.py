"""Check guarded IEEE operations and mandatory numerical proof publication."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT/"build/c100").resolve()
PRODUCT = """module sample;
f64 product(f64 x, f64 y)
    #requires(finite(x) && finite(y))
    #requires(abs(x) <= 1000.0 && abs(y) <= 1000.0)
    #ensures(finite(result))
    #ensures(abs(real(result) - real(x) * real(y)) <= rational(1, 1000000000))
{
    return x * y;
}
"""
SOURCE = PRODUCT + """
i32 answer(){return cast<i32>(product(fma(2.0,1.0,0.0),3.0));}
i32 fail(){return cast<i32>(product(0.0/0.0,2.0));}
"""


def run(*args, status=0):
    p = subprocess.run([CC, *args], cwd=ROOT, capture_output=True, text=True, timeout=45)
    assert p.returncode == status, (args, p.returncode, p.stdout[:500], p.stderr[:500])
    return p.stdout


def guards(path):
    path.write_text(PRODUCT)
    d = json.loads(run("prove", path, "--strict", "--json"))
    assert [(x["kind"], x["status"]) for x in d["obligations"]] == [
        ("ensures","proved"), ("accuracy","proved")]
    assert d["obligations"][-1]["mandatory"]
    path.write_text(SOURCE)
    d = json.loads(run("prove", path, "--json"))
    assert all(o["enforcement"] == "guarded" for o in d["obligations"][2:])
    assert [o["kind"] for o in d["obligations"][2:]] == [
        "requires", "requires", "floating conversion"]*2
    assert all(s["kind"] not in ("overflow","nonzero divisor") for s in d["inventory"]["sites"])
    for test in ("x==x","x-x==0.0","x+1.0>x","finite(x)","f64_bits(-x)==f64_bits(x)"):
        path.write_text("module sample; void f(f64 x){#prove(" + test + ");}")
        d = json.loads(run("prove",path,"--json",status=1))
        assert d["obligations"][-1]["enforcement"] == "blocked", d
    path.write_text("module sample; i32 main(){return cast<i32>(fma(1.0,2.0,3.0))-5;}")
    out, cache = path.parent/"program", path.parent/"objects"
    cache.mkdir()
    for _ in range(2):
        run("build",path,"-o",out,"--cache",cache,"--opt","2")
        subprocess.run([out], check=True, timeout=5)
    previous = out.read_bytes()
    run("build",path,"--freestanding","-o",out,status=1)
    assert out.read_bytes() == previous


def live(path, flags):
    path.write_text(SOURCE)
    with subprocess.Popen([CC,"live",path,*flags], cwd=ROOT, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        def request(command=None):
            if command:
                print(command, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        try:
            assert request()["ok"]
            assert request("call answer")["value"] == 6
            assert request("call fail")["trap"] == "T0004"
            for bad in [SOURCE.replace("1000000000","1000000000000"),
                        SOURCE.replace("return x * y","return x + y"),
                        SOURCE.replace("1000.0","1001.0"),
                        SOURCE.replace("2.0,1.0","true,1.0")]:
                path.write_text(bad)
                rejected = request("reload 1")
                assert not rejected["ok"] and rejected["revision"] == 1, rejected
                assert request("call answer")["value"] == 6
            # An unchanged proof-only clause must be reconstituted when
            # parsing the new body, even after a rejected generation.
            path.write_text(SOURCE.replace("2.0,1.0","4.0,1.0"))
            changed = request("reload 1")
            assert changed["ok"] and changed["revision"] == 2, changed
            if flags:
                assert changed["native_emitted"] == 1, changed
            assert request("call answer")["value"] == 12
            assert request("call fail")["trap"] == "T0004"
        finally:
            if proc.poll() is None:
                print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=15) == 0


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="strict live ") as folder:
        path = Path(folder)/"sample.c100"
        guards(path)
        live(path, [])
        live(path, ["--native"])
        if os.getenv("C100_LLVM_LIB"):
            live(path, ["--native","--llvm-lib",os.environ["C100_LLVM_LIB"]])
    print("Strict floating guards, cached execution, proof failure rollback and live patching passed")
