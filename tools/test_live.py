"""Check stable slots, transactional publication and 1,000 edits against cold processes."""
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile

CC = Path(sys.argv[1] if len(sys.argv)>1 else "build/c100").resolve()
BASE = """module hot;
i32 tick(i32 x){return x+1;}
i32 answer(){return tick(41);}
i32 main(){return answer();}
"""


def session(src, native):
    src.write_text(BASE)
    with subprocess.Popen([CC,"live",src] + (["--native"] if native else []),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        def request(line):
            print(line, file=proc.stdin, flush=True)
            response = proc.stdout.readline()
            assert response, line
            return json.loads(response)

        try:
            assert json.loads(proc.stdout.readline())["revision"] == 1
            handle = request("handle answer")["handle"]
            assert request("call " + handle)["value"] == 42
            assert request("step tick")["value"] == 1
            src.write_text(BASE.replace("+1", "+3"))
            assert request("reload 1")["reused"] == 2
            assert request("step tick")["value"] == 4
            assert request("call " + handle)["value"] == 44
            assert request("reload 1")["error"] == "stale revision"
            for edit in ("/*", "wrong", "+2147483648"):
                src.write_text(BASE.replace("+1", edit))
                assert not request("reload 2")["ok"]
                assert request("call " + handle)["value"] == 44
            src.write_text(BASE.replace("x+1", "x/0"))
            assert request("reload 2")["ok"]
            assert request("step tick")["trap"] == "T0002"
            src.write_text(BASE.replace("return x+1;", "while(true){}return x;"))
            assert request("reload 3")["ok"]
            assert request("step tick")["trap"] == "T0010"
            src.write_text(BASE)
            assert request("reload 4")["ok"]
            assert request("step tick")["value"] == 5
            if native:
                return
            rev = 5
            rng = random.Random(100)
            old = 42
            for i in range(1000):
                x = rng.randrange(1,170)
                candidate = BASE.replace("+1", f"+{x}")
                incompatible = False
                if i % 17 == 0:
                    candidate = "/*" + candidate
                elif i % 13 == 0:
                    candidate = candidate.replace("x+", "y+")
                elif i % 11 == 0:
                    candidate = candidate.replace("i32 x)", "i32 x,i32 y)")
                    candidate = candidate.replace("tick(41)", "tick(41, 0)")
                    incompatible = True
                elif i % 7 == 0:
                    candidate = "/* 🌊 */\n" + candidate
                elif i % 5 == 0:
                    candidate = candidate.replace("x+", "#error")
                src.write_text(candidate)
                clean = subprocess.run([CC, "check", src, "--json"],capture_output=True,timeout=5)
                expected = json.loads(clean.stdout)
                patch = request(f"reload {rev}")
                assert patch["diagnostics"] == expected["diagnostics"], (i,patch,expected)
                assert patch["ok"] == (expected["ok"] and not incompatible), (i,patch,expected)
                if patch["ok"]:
                    rev += 1
                    cold = subprocess.run([CC,"run",src],capture_output=True,timeout=5)
                    assert not cold.stderr and cold.returncode == 41+x
                    old = cold.returncode
                assert patch["revision"] == rev
                assert request("call " + handle)["value"] == old
        finally:
            if proc.poll() is None:
                print("quit",file=proc.stdin,flush=True)
            assert proc.wait(timeout=10)==0


with tempfile.TemporaryDirectory() as tmp:
    for native in (False,True):
        session(Path(tmp)/"edit.c100",native)
print("1,000 incremental/clean comparisons and interpreter/native slot, state and rollback tests passed")
