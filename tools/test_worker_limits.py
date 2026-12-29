"""Check worker budget decisions and observe the kernel workers they select."""
import argparse
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from test_seed_native import BUILD, ROOT, ZERO, tool_env
from test_seed_stream import command, compile_module

sys.path.insert(0, str(ROOT / "bench"))
import worker_limits as w


def policy_vectors():
    # Count, request, logical lanes, reason and changed observations.
    top = (1 << 64) - 1
    cases = [
        (0, 0, 0, "Invalid", dict(serial=True)),
        (0, 17, 0, "Invalid", {}),
        (65537, 16, 0, "Invalid", {}),
        (0, 16, 0, "Empty", dict(serial=True)),
        (1, 16, 1, "Length", {}),
        (3, 16, 3, "Length", {}),
        (17, 3, 3, "Requested", {}),
        (17, 16, 1, "Serial", dict(serial=True)),
        (17, 16, 8, "Online", dict(affinity=top)),
        (17, 16, 6, "Affinity", {}),
        (17, 16, 1, "Quota", dict(quota=1)),
        (17, 16, 3, "Quota", dict(quota=399999)),
        (17, 16, 4, "Quota", dict(quota=400000)),
        (17, 16, 2, "User", dict(user=2)),
        (17, 16, 2, "Shared", dict(user=5, callers=2)),
        (17, 16, 3, "Shared", dict(callers=2)),
        (17, 16, 1, "Shared", dict(callers=top)),
        (17, 4, 4, "Requested", dict(online=32, affinity=24, callers=3,
                                     quota=0, unlimited=True)),
        (65536, 16, 16, "Requested", dict(online=top, affinity=top, quota=top,
                                         period=1, user=top)),
        (65536, 16, 1, "Quota", dict(quota=top, period=top)),
    ]
    for name in ("online", "affinity", "user", "callers", "period", "quota"):
        cases.append((9, 3, 1, "Missing", {name: 0}))
    cases.append((9, 3, 1, "Missing", dict(unlimited=True)))
    lines = ["module demo;import workers;i32 main(){"]
    for i, (count, request, active, reason, changes) in enumerate(cases):
        facts = dict(online=8, affinity=6, quota=800000, period=100000, unlimited=False,
                     user=16, callers=1, serial=False)
        facts.update(changes)
        width = request if reason == "Invalid" else active or 1
        lines.append(f"auto p{i}=workers.plan({count},{request},workers.{w.limits(**facts)});")
        lines.append(f"#check(p{i}.active=={active} && p{i}.width=={width} && "
                     f"p{i}.reason==workers.Reason.{reason});")
    return ("\n".join(lines) + "\nreturn 42;}").encode()


def maps(invalid=False):
    src = w.POLICY.read_bytes() + b"""
#pure #terminates u32 copy(u32 x){return x;}
#pure #terminates Option<u32> cancel(u32 x) #requires(x!=6) {
    if(x==2){return None;}
    return Some(x);
}
i32 main(){
    u32[7] input=[1,2,3,4,5,6,7];
    u32[7] output=[0,0,0,0,0,0,0];
"""
    # Width changes between calls, with the second map running locally.
    for i, quota in enumerate([399, 90, 400] if not invalid else [100]):
        n, requested = (0, 17) if invalid else (7, 7)
        facts = w.limits(8, 7, quota, 100, False, 8, 1, invalid)
        src += f"""    auto p{i}=plan({n},{requested},{facts});
    parallel_map(view(input,0,{n}),view_mut(output,0,{n}),copy,p{i}.width);
    #check(output[0]==1 && output[6]==7);
    output[0]=0;
""".encode()
    if not invalid:
        # An earlier cancellation must beat a later worker's precondition
        # failure, with no staged element committed.
        src += b"""
    match(parallel_try_map(view(input,0,7),view_mut(output,0,7),cancel,p2.width)){
        Ok(count)=>{return 1;}
        Err(index)=>{#check(index==1);}
    }
    #check(output[0]==0 && output[6]==7);
"""
    return src + b"return 42;}\n"


def exercise_limits(folder, stream, tools):
    assert w.cpu_max(b"max 100000\n") == (0, 100000, True)
    assert w.cpu_max(b"1234 1000") == (1234, 1000, False)
    for malformed in (b"max 0", b"0 1", b"-1 100", b"max 2\nmax 1", b"3 4 trailing",
                      b"18446744073709551616 1", b"1 18446744073709551616"):
        assert w.cpu_max(malformed) == (0, 0, False)
    probe = folder / "demo.c100"
    probe.write_bytes(policy_vectors())
    (folder / "workers.c100").write_bytes(w.POLICY.read_bytes())
    assert command([ZERO, "run", probe, "--print-result"]) == b"42\n"
    batch = probe.read_bytes() + b"\0" + w.POLICY.read_bytes()
    vectors = command([stream, "--modules-print-result"], batch)
    invalid = maps(True)
    start = invalid.index(b"parallel_map(")
    trap = f"T0006 at [{start},{invalid.index(b';',start)})\n".encode()
    for opt in (0, 2):
        _, exe = compile_module(folder, "vectors", vectors, opt, tools)
        assert command([exe]) == b"42\n"
        for backend, expected in (("serial", 0), ("pool", 4), ("isolated", 11), ("threads", 4)):
            mode = w.MODES[backend]
            module = command([stream, mode], maps())
            _, exe = compile_module(folder, "limited", module, opt, tools)
            trace = folder / "workers.log"
            p = subprocess.run(["strace", "-qq", "-e", "trace=clone,clone3,fork,wait4",
                                "-o", trace, exe], capture_output=True, timeout=30)
            assert (p.returncode, p.stdout, p.stderr) == (0, b"42\n", b""), p
            calls = trace.read_text()
            threads = re.findall(r"^clone\(.*CLONE_VM.*CLONE_THREAD.* = [0-9]+$", calls, re.M)
            forks = re.findall(r"^fork\(\)\s+= [0-9]+$", calls, re.M)
            assert (len(threads), len(forks)) == ((expected, 0) if backend == "threads"
                                                  else (0, expected)), calls[:1000]
            assert "clone3(" not in calls and calls.count("clone(") == len(threads)
            _, exe = compile_module(folder, "invalid", command([stream, mode], invalid), opt, tools)
            assert command([exe], status=101) == trap


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--stream", required=True, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        exercise_limits(Path(tmp), args.stream, tool_env())
    print("Checked worker counts, changing quotas, isolation, replay and invalid requests passed")
