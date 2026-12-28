"""Exercise installed live revisions on a tool-free PATH."""
import json
import os
from pathlib import Path
import subprocess
import tempfile


def live_commands(folder, edits=80):
    cli = folder / "bin/c100"
    base = """module hot;
const i32 cap=42;
i32 tick(i32 n){return n+1;}
i32 read(){return tick(cap);}
bool on(bool v){return !v;}
u64 wide(u64 n){return n;}
i32 main(){return read();}
"""
    with tempfile.TemporaryDirectory(dir=folder) as work:
        file = Path(work)/"hot $ input.c100"
        file.write_text(base)
        env = dict(PATH="", C100_LLC="/missing", C100_LD="/missing")
        with subprocess.Popen([cli, "live", file], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=env) as proc:
            def request(line):
                if line is not None:
                    proc.stdin.write(line.encode()+b"\n")
                    proc.stdin.flush()
                data = proc.stdout.readline()
                assert data, (line,proc.poll())
                return json.loads(data)

            try:
                before = request(None)
                assert before["ok"] and before["revision"] == 1
                handle = request("handle tick")["handle"]
                assert request("step "+handle)["value"] == 1
                assert request("call on true")["value"] is False
                assert request("call wide 18446744073709551615")["value"] == 2**64-1
                assert request("call tick 2147483647")["trap"] == "T0001"
                for bad in ("call tick -", "call wide -1", "call missing", "step on", "step tick 1",
                            "reload 2", "call @0", "call @9999", "call tick 1 2", "call tick\x001",
                            "reload 2147483648", "x"*40000, "quit now"):
                    response = request(bad)
                    assert not response["ok"] and response["revision"] == 1, (bad[:60], response)
                for invalid in ("module hot; i32 unfinished(",
                                base.replace("n+1", "true"),
                                base.replace("return n+1;", "#prove(false);return n+1;"),
                                base.replace("n+1", "n+2").replace("cap=42","cap=41"),
                                base.replace("tick(i32 n)", "tick(i32 n) #requires(n>0)"),
                                base.replace("module hot", "module other"),
                                base.replace("tick(i32 n){return n+1", "tick(i32 k){return k+1"),
                                base+"i32 other(){return 0;}"):
                    file.write_text(invalid)
                    response = request("reload 1")
                    assert not response["ok"] and response["revision"] == 1, (invalid,response)
                    assert request("call read")["value"] == 43
                file.unlink()
                assert not request("reload 1")["ok"]
                file.symlink_to(cli)
                assert not request("reload 1")["ok"]
                file.unlink()
                file.write_text(base.replace("n+1","1/(n-1)"))
                assert request("reload 1")["ok"]
                assert request("step tick")["trap"] == "T0002"
                assert not request("reload 1")["ok"]
                replace = file.with_suffix(".tmp")
                for i in range(edits):
                    replace.write_text(base.replace("n+1",f"n+{i}"))
                    os.replace(replace,file)
                    response = request(f"reload {i+2}")
                    assert response["ok"] and response["revision"] == i+3, response
                    assert request("call "+handle+" 2")["value"] == 2+i
                    assert request("call main")["value"] == 42+i
                assert request("step tick")["value"] == edits
                assert request("status")["revision"] == edits+2
                same = request(f"reload {edits+2}")
                assert same["semantic_reused"] == same["reused"] == 5 and not same["semantic_checked"]
                assert request("status") == same
                assert request("step tick")["value"] == 2*edits-1
                assert len(os.listdir(f"/proc/{proc.pid}/fd")) == 3
                proc.stdin.write(b"quit\n")
                proc.stdin.flush()
                assert proc.wait(timeout=5) == 0 and not proc.stdout.read() and not proc.stderr.read()
            finally:
                if proc.poll() is None:
                    proc.kill()
        file.write_text("module bad;i32 main(){return false;}")
        bad = subprocess.run([cli,"live",file], capture_output=True, env=env, timeout=10)
        assert bad.returncode == 1 and json.loads(bad.stdout)["diagnostics"]
    print(f"Standalone live session passed {edits} replacements, rollback, handles, traps and recovery")
