"""Check byte-partition replay against every concrete byte and altered proofs."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv)>1 else ROOT/"build/c100").resolve()
POSITION = ROOT/"std/position.c100"


def report(*args, status=0, cc=CC):
    p = subprocess.run([cc,*args,"--json"], cwd=folder, capture_output=True,
                       timeout=15, env=dict(os.environ, PATH=""))
    assert p.returncode == status, (args, p.returncode, p.stdout[:400], p.stderr[:300])
    result = json.loads(p.stdout)
    assert result["ok"] == (status == 0)
    if status == 0 and "rule" in result:
        assert result["rule"] == "byte-partition-v1"
        assert result["checked"] == ["byte-coverage","first-exit","range"]
    return result


def program(ty, cuts):
    s = (f"module bounds;#pure #terminates {ty} f(u8 x)"
         "#ensures(1<=result&&result<=8){")
    for i,(op,k) in enumerate(cuts):
        s += f"if(x{op}{k}){{return {i+1};}}"
    return s + "return 8;}"


def oracle(cuts, results):
    rows = [list(map(int,r.split()[1:])) for r in proof.read_text().splitlines()
            if r.startswith("cut ")]
    assert len(rows)==len(cuts)+1
    for x in range(256):
        arm = next((i for i,(op,k) in enumerate(cuts) if (x<k if op=="<" else x<=k)),len(cuts))
        assert [(a,v) for lo,hi,a,v in rows if lo<=x<hi] == [(arm,results[arm])]


def positive():
    d = report("prove",POSITION,"--strict","--certify","width","-o",proof)
    assert d == report("replay-proof",POSITION,"width",proof)
    oracle([("<",128),("<",224),("<",240)], [1,2,3,4])
    report("check",POSITION,"--require-cert","width",proof)
    for ty in ("u8","u16","u32","u64","usize"):
        for n in range(1,8):
            # Singleton cases near both ends and the longest fallthrough.
            keys = [0,1,2,3,4,5,254] if n % 2 else [0,1,2,3,4,5]
            cuts = [("<=",k) if i%2==0 else ("<",k+1) for i,k in enumerate(keys[:n])]
            src.write_text(program(ty,cuts))
            assert report(*issue) == report(*replay)
            oracle(cuts, [*range(1,n+1),8])


def adversarial():
    src.write_text(base)
    report(*issue)
    original = proof.read_bytes()
    rows = [r for r in original.splitlines(keepends=True) if r.startswith(b"cut ")]

    def reject(data):
        assert data != original
        proof.write_bytes(data)
        d = report(*replay,status=1)
        assert d["certificate"] == "rejected" and not d["checked"], d

    for row in rows:
        reject(original.replace(row,b""))
        for i in range(1,5):
            fields = row.split()
            fields[i] = str(int(fields[i])+1).encode()
            reject(original.replace(row,b" ".join(fields)+b"\n"))
    reject(original.replace(rows[0]+rows[1],rows[1]+rows[0]))
    reject(original.replace(rows[0],rows[1]))
    reject(original+rows[-1])
    reject(original.replace(b"cut 0 ",b"cut 00 "))
    reject(original.replace(b"cut 0 ",b"cut 2147483647 "))
    reject(original.replace(b"finite-partition-v1",b"finite-partition-v2"))
    # A contiguous but incorrect split must fail even with matching returns.
    reject(original.replace(b" 128 ",b" 127 ").replace(b"cut 128 ",b"cut 127 "))
    # Rebind the exact header and include a truthful trace for an exit
    # outside the postcondition. Replay must reject independently.
    for old,new,row,val in (("return 1","return 0",0,0), ("return 8","return 9",2,9)):
        src.write_text(base.replace(old,new))
        altered = original.replace(old.encode(),new.encode())
        reject(altered.replace(rows[row],rows[row][:-2]+f"{val}\n".encode()))
    src.write_text(base.replace("<=8","<=7"))
    reject(original.replace(b"<=8",b"<=7"))
    proof.write_bytes(original)
    for old,new in (("u8 x","u16 x"), ("#ensures","#requires(true)#ensures"),
                    ("return 1;","return 1+0;"), ("return 8;","#check(true);return 8;"),
                    ("x<128","x==128"), ("#terminates",""), ("1<=result","0<result")):
        src.write_text(base.replace(old,new))
        assert report(*replay,status=1)["certificate"] == "unsupported"
    src.write_text(program("usize",[("<",i) for i in range(1,9)]))
    assert report(*replay,status=1)["certificate"] == "unsupported"
    for expr in ("x<0","x<224","x<240","x<=255"):
        src.write_text(base.replace("x<128",expr))
        report(*issue,status=1)
        assert proof.read_bytes()==original


def caching():
    src.write_text(base)
    args = [*issue,"--proof-cache",folder/"cache"]
    assert not report(*args)["cacheHit"]
    src.write_text("// shifted\n"+base.replace("x","lead"))
    assert report(*args)["cacheHit"]
    entry, = (folder/"cache").iterdir()
    entry.write_bytes(entry.read_bytes().replace(b"cut 0 128",b"cut 0 127"))
    assert not report(*args)["cacheHit"]
    for change in (base.replace("x<128","x<=127"),base.replace("usize","u64"),
                   base.replace("x<128","x<129")):
        src.write_text(change)
        assert report(*replay,status=1)["certificate"]=="rejected"
        assert not report(*args)["cacheHit"]
        assert report(*args)["cacheHit"]
    driver = folder/"install/build/c100"
    tools = folder/"install/tools"
    driver.parent.mkdir(parents=True)
    tools.mkdir()
    shutil.copy2(CC,driver)
    shutil.copy2(ROOT/"tools/cert.c100",tools/"cert.c100")
    maker = (ROOT/"tools/derive.c100").read_text()
    (tools/"derive.c100").write_text(maker.replace("io_offer(begin,256,row","io_offer(begin,255,row"))
    before = proof.read_bytes()
    assert report(*issue,cc=driver,status=1)["certificate"]=="rejected"
    assert before == proof.read_bytes()
    assert report(*replay,cc=driver)["certificate"]=="checked"


with tempfile.TemporaryDirectory(prefix="byte proofs ") as tmp:
    folder = Path(tmp)
    src, proof = folder/"source.c100",folder/"piecewise.cert"
    issue = ["prove",src,"--certify","f","-o",proof]
    replay = ["replay-proof",src,"f",proof]
    base = program("usize",[("<",128),("<",224)])
    positive()
    adversarial()
    caching()
print("Byte partition certificates passed width, 35 generated classifiers, every byte and forged traces")
