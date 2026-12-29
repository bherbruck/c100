"""Checked worker scopes, serial reference and native ordered failures."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv)>1 else ROOT/"build/c100").resolve()
SAMPLE = (ROOT/"examples/parallel/batch.c100").read_text()


def run(*args, status=0):
    p = subprocess.run(args, cwd=ROOT, text=True, capture_output=True, timeout=60)
    assert p.returncode == status, (args,p.returncode,p.stdout[:500],p.stderr[:500])
    return p


def check_paths(code, trap=None):
    src.write_text(code)
    expected = 101 if trap else 0
    reference = run(CC,"run",src,status=expected).stderr
    if trap:
        assert reference.startswith(trap+" at ["),reference
    for opt in ("0","2"):
        run(CC,"build",src,"--opt",opt,"-o",exe)
        for _ in range(4 if trap=="T0004" else 1):
            assert run(exe,status=expected).stderr==reference


def pair_live(flags):
    from test_seed_parallel_map import PAIR_DISTINCT
    program = PAIR_DISTINCT.split("#check(left")[0] + "return left+right;}"
    src.write_text(program)
    with subprocess.Popen([CC, "live", src, *flags], cwd=ROOT, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        def request(command):
            print(command, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())
        try:
            assert json.loads(proc.stdout.readline())["ok"]
            assert request("call main")["value"] == 43
            src.write_text(program.replace("n+2", "n+3"))
            edited = request("reload 1")
            assert edited["ok"] and edited["revision"] == 2, edited
            assert request("call main")["value"] == 44
            src.write_text(program.replace("other(b)", "other(left)"))
            assert not request("reload 2")["ok"]
            assert request("call main")["value"] == 44
        finally:
            if proc.poll() is None:
                print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=15) == 0


def live(flags):
    pair_live(flags)
    source = SAMPLE.split("#check")[0] + "return cast<i32>(output[0]);}"
    src.write_text(source)
    with subprocess.Popen([CC,"live",src,*flags], cwd=ROOT, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        def request(command=None):
            if command:
                print(command, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())
        try:
            assert request()["ok"]
            assert request("call main")["value"] == 10
            src.write_text(source.replace("x + 5", "x + 4"))
            changed = request("reload 1")
            assert changed["ok"] and changed["revision"] == 2, changed
            if flags:
                assert changed["native_emitted"] == 1, changed
            assert request("call main")["value"] == 9
            src.write_text(source.replace("#pure ", ""))
            rejected = request("reload 2")
            assert not rejected["ok"] and rejected["revision"] == 2, rejected
            assert request("call main")["value"] == 9
            fresh = source.replace("    u32[5] output = [0, 0, 0, 0, 0];\n", "").replace(
                "parallel_map(view(input, 0, 5), view_mut(output, 0, 5), add_five, 3)",
                "auto output = parallel_map(input, add_five)")
            src.write_text(fresh)
            assert request("reload 2")["revision"] == 3
            assert request("call main")["value"] == 10
            src.write_text(fresh.replace("(input, add_five)", "(view(input,0,5), add_five)"))
            rejected = request("reload 3")
            assert not rejected["ok"] and rejected["revision"] == 3, rejected
            assert request("call main")["value"] == 10
            siblings = fresh.replace("auto output = parallel_map(input, add_five)",
                "parallel_map(view(input,0,2), view_mut(input,2,4), add_five, 2)").replace(
                "output[0]", "input[2]")
            src.write_text(siblings)
            assert request("reload 3")["revision"] == 4
            assert request("call main")["value"] == 10
            src.write_text(siblings.replace("view_mut(input,2,4)", "view_mut(input,1,3)"))
            rejected = request("reload 4")
            assert not rejected["ok"] and rejected["revision"] == 4, rejected
            assert request("call main")["value"] == 10
            inplace = fresh.replace("auto output = parallel_map(input, add_five);",
                "parallel for (i in input,3) { input[i]=add_five(input[i]); }").replace(
                "output[0]", "input[0]")
            src.write_text(inplace)
            assert request("reload 4")["revision"] == 5
            assert request("call main")["value"] == 10
            src.write_text(inplace.replace("x + 5", "x + 4"))
            changed = request("reload 5")
            assert changed["ok"] and changed["revision"] == 6, changed
            if flags:
                assert changed["native_emitted"] == 1, changed
            assert request("call main")["value"] == 9
            src.write_text(inplace.replace("input[i]", "input[i+1]", 1))
            rejected = request("reload 6")
            assert not rejected["ok"] and rejected["revision"] == 6, rejected
            assert request("call main")["value"] == 9
        finally:
            if proc.poll() is None:
                print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=15) == 0


def check_bad(code):
    src.write_text(code)
    data = json.loads(run(CC,"check",src,"--json",status=1).stdout)
    assert data["diagnostics"],data


with tempfile.TemporaryDirectory(prefix="parallel map ") as work:
    src=Path(work)/"test.c100"
    exe=Path(work)/"run"
    for workers in [1,3,16]:
        check_paths(SAMPLE.replace("add_five, 3","add_five, "+str(workers)))
    check_paths(SAMPLE.replace("add_five, 3", "add_five"))
    check_paths(SAMPLE.replace("view(input, 0, 5), view_mut(output, 0, 5)", "input, output"))
    # Each job fails a different clause. The reported span must be that
    # of the failing condition at the lowest index on every invocation.
    ordered = SAMPLE.replace("#requires(x <= 4294967290)",
                             "#requires(x != 1) #requires(x != 4) #requires(x <= 4294967290)")
    check_paths(ordered, "T0004")
    check_paths(ordered.replace("[5, 4, 1", "[5, 1, 4"), "T0004")
    for workers in [0,17]:
        check_paths(SAMPLE.replace("add_five, 3","add_five, "+str(workers)),"T0006")
    check_paths(SAMPLE.replace("view_mut(output, 0, 5)", "view_mut(output, 1, 5)"), "T0006")
    empty = SAMPLE.replace("0, 5)", "0, 0)").split("#check")[0]+"return 0;}"
    check_paths(empty)
    check_paths("""module floats;
#pure #terminates bool is_finite(f64 x){return finite(x);}
i32 main(){
    f64[4] data=[-0.0,1.0/0.0,0.0/0.0,1.0];
    bool[4] out=[false,false,false,false];
    auto src=view(data,0,4);
    auto dst=view_mut(out,0,4);
    parallel_map(src,dst,is_finite,2);
    #check(out[0] && !out[1] && !out[2] && out[3]);
    return 0;
}""")
    for bad in [
        SAMPLE.replace("view_mut(output","view_mut(input"),
        SAMPLE.replace("view_mut(output","view(output"),
        SAMPLE.replace("view(input","view_mut(input"),
        SAMPLE.replace("add_five, 3","add_five, true"),
        SAMPLE.replace(", add_five, 3",""),
        SAMPLE.replace("return x + 5;", "u32 k=0; if(x==0){while(true){k=1;break;}}"
                       "else{while(true){k=1;break;}}while(k!=0){}return x;"),
        SAMPLE.replace("#pure ",""), SAMPLE.replace("#terminates",""),
        SAMPLE.replace("u32[5] output","u64[5] output"),
        SAMPLE.replace("i32 main", "#noalloc i32 main"),
        SAMPLE.replace("i32 main", "#noblock i32 main"),
        SAMPLE.replace("i32 main", "#pure i32 main"),
        SAMPLE.replace("    parallel_map(", "    auto work=add_five; parallel_map(")
              .replace("add_five, 3","work, 3"),
    ]:
        check_bad(bad)
    src.write_text("module large;#pure #terminates u8 keep(u8 n){return n;}"
                   "void run(u8[65537] input){auto output=parallel_map(input,keep);}")
    large = json.loads(run(CC,"check",src,"--json",status=1).stdout)["diagnostics"][0]
    assert (large["code"], large["start"], large["end"]) == ("E0200", 64, 66), large
    assert large["message"] == "Exceeded cells per array (limit 65536, requested 65537)", large
    assert (large["resource"], large["limit"], large["requested"]) == ("cells-per-array", 65536, 65537)
    src.write_text(SAMPLE)
    inventory=json.loads(run(CC,"prove",src,"--json").stdout)
    batch,=[item for item in inventory["obligations"] if item["kind"]=="parallel batch"]
    assert batch["enforcement"]=="guarded" and batch["status"]=="unknown"
    exe.write_bytes(b"previous")
    run(CC,"build",src,"--freestanding","-o",exe,status=1)
    assert exe.read_bytes()==b"previous"
    live([])
    live(["--native"])
    if os.getenv("C100_LLVM_LIB"):
        live(["--native","--llvm-lib",os.environ["C100_LLVM_LIB"]])
    check_paths("module shadow;void parallel_map(i32 a){#check(a==3);}"
                "i32 main(){parallel_map(3);return 0;}")
    from test_seed_parallel_map import hosted_pair
    hosted_pair(CC, exe.parent, False)
    # Force launch and staging failures in the actual worker library.
    run(os.environ.get("CC","cc"),"-std=c99","-O2","-pthread","-Iruntime",
        "-DC100_SHARED","-DMAP_INJECT","-Wl,--wrap=calloc,--wrap=pthread_create,--wrap=pthread_join",
        "runtime/map.c","runtime/trap.c","tools/test_map_threads.c","-o",exe)
    print(run(exe).stdout,end="")
print("Checked parallel scopes, interpreter replay, ordered traps and native workers passed")
