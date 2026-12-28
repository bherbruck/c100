"""All required root proofs must replay against a single checked candidate."""
from pathlib import Path
import json
import os
import shutil
import tempfile

from test_live_certificate import BASE, CC, IO_ERROR, REJECTED, instrument, run, start

NAMES = ["midpoint", "third", "fourth"]
SECOND = BASE[BASE.index("#pure"):BASE.index("i32 tick")].replace("midpoint","third").replace("/ 2","/ 3")
PROGRAM = BASE + SECOND + SECOND.replace("third","fourth").replace("/ 3","/ 4") + """
i32 main(){return cast<i32>(third(40,52));}
"""
EDIT = PROGRAM.replace("/ 3", "/ 6").replace("n+1", "n+2")


def issue(name, dest=None):
    dest = dest or paths[name]
    reply = json.loads(run("prove", src, "--certify", name, "-o", dest, "--json"))
    assert reply["certificate"]=="checked"
    return dest.read_bytes()


def reset():
    src.write_text(PROGRAM)
    return {name:issue(name) for name in NAMES}


def group(reply, rev, error=None, failed=None):
    assert reply["revision"]==rev and reply["ok"]==(error is None),reply
    assert reply.get("error")==error and reply.get("failedCertificate")==failed,reply
    assert "activeCertificate" not in reply
    if rev:
        assert reply["activeCertificates"]==[
            dict(function=n,revision=rev,scope="typed-ast",status="checked") for n in NAMES],reply
    else:
        assert "activeCertificates" not in reply,reply


def check(status, outcomes):
    reply=json.loads(run("check",src,*flags,"--json",status=status,env=dict(os.environ,PATH="")))
    assert reply["ok"]==(status==0) and "function" not in reply,reply
    assert reply["certificate"]==("checked","rejected","tool failure")[status]
    assert not reply["native_code"] and not reply["whole_program"]
    assert reply["certificates"]==[dict(function=n,status=s) for n,s in zip(NAMES,outcomes)],reply


def standalone():
    proofs=reset()
    check(0,["checked"]*3)
    run("run",src,*flags,status=44)
    run("check",src,*flags,"--require-cert","third",paths["midpoint"],status=2)
    env,log=instrument(folder)
    cache=folder/"cache"
    out=folder/"app"
    def build(status=0):
        run("build",src,*flags,"--cache",cache,"-o",out,status=status,env=env)
    build()
    previous=out.read_bytes(),log.read_bytes()
    build()
    assert previous==(out.read_bytes(),log.read_bytes())
    for n,name in enumerate(NAMES):
        paths[name].write_bytes(proofs[NAMES[(n+1)%3]])
        check(1,["checked"]*n+["rejected"]+["skipped"]*(2-n))
        run("run",src,*flags,status=1)
        build(status=1)
        paths[name].unlink()
        check(2,["checked"]*n+["tool failure"]+["skipped"]*(2-n))
        build(status=2)
        paths[name].write_bytes(proofs[name])
        assert previous==(out.read_bytes(),log.read_bytes())
    # Every selected proof is protected as an input, including the last.
    last=paths[NAMES[-1]]
    alias=folder/"alias"
    os.link(last,alias)
    run("build",src,*flags,"-o",alias,status=2,env=env)
    alias.unlink()
    assert last.read_bytes()==proofs["fourth"]
    record,=cache.glob("*/*.bin")
    record.write_bytes(last.read_bytes())
    run("build",src,*flags[:-1],record,"--cache",cache,"-o",out,status=2,env=env)
    assert record.read_bytes()==proofs["fourth"]
    assert previous==(out.read_bytes(),log.read_bytes())
    log.unlink()
    # Capacity is explicit. Exceeding it is a usage error, never silent truncation.
    names=[f"part{i}" for i in range(16)]
    src.write_text("module many;\n"+"".join(SECOND.replace("third",n) for n in names))
    options=[]
    for n in names:
        paths[n]=folder/n
        issue(n)
        options.extend(["--require-cert",n,paths[n]])
    assert len(json.loads(run("check",src,*options,"--json"))["certificates"])==16
    run("check",src,*options,*flags[:3],status=2)
    pinned=options.copy()
    for i in range(1,len(pinned),3):
        pinned[i]+="@ordered-quotient-v1"
    rows=json.loads(run("check",src,*pinned,"--json"))["certificates"]
    assert rows==[dict(function=n,status="checked",requiredRule="ordered-quotient-v1")
                  for n in names]
    pinned[-2]=names[-1]+"@branch-selection-v1"
    rows=json.loads(run("check",src,*pinned,"--json",status=1))["certificates"]
    assert [r["status"] for r in rows]==["checked"]*15+["rejected"]
    assert rows[-1]["requiredRule"]=="branch-selection-v1"


def mixed():
    # Change the goal type, number of rows and rule between invocations.
    # An earlier successful replay must never replace a later verdict.
    root = Path(__file__).resolve().parents[1]
    source = "module mix;\n"
    for stem in ("math", "core"):
        source += (root/"std"/(stem+".c100")).read_text().split(";",1)[1]
    src.write_text(source)
    names = ["midpoint", "clamp", "select_u32"]
    options = []
    files = {}
    for name in names:
        files[name] = folder / (name+".mixed")
        issue(name, files[name])
        options.extend(["--require-cert", name, files[name]])
    # A newly published revision must also load a fresh checker.
    driver = folder/"build/c100"
    checker = folder/"tools/cert.c100"
    driver.parent.mkdir()
    checker.parent.mkdir()
    shutil.copy2(CC, driver)
    shutil.copy2(root/"tools/cert.c100", checker)
    with start("live",src,*options,cc=driver) as (proc, read):
        assert [x["function"] for x in read()["activeCertificates"]] == names
        good = files["clamp"].read_bytes()
        changed = good.replace(b"ord 0 0 0 2", b"ord 0 0 0 1")
        assert good != changed
        files["clamp"].write_bytes(changed)
        rejected = read("reload 1")
        assert rejected["failedCertificate"]=="clamp" and rejected["error"]==REJECTED
        assert rejected["revision"]==1 and read("call clamp 90 40 42")["value"]==42
        files["clamp"].write_bytes(good)
        checker.unlink()
        failed = read("reload 1")
        assert failed["revision"]==1 and failed["error"]==IO_ERROR, failed
        shutil.copy2(root/"tools/cert.c100", checker)
        assert read("reload 1")["revision"]==2
        assert read("call select_u32 false 0 42")["value"]==42
        proc.stdin.write(b"quit\n")
        assert proc.wait(timeout=10)==0


def live(native):
    reset()
    env,log=instrument(folder)
    args=["live",src,*flags]
    if native:
        args.append("--native")
    paths["fourth"].unlink()
    group(json.loads(run(*args,status=2,env=env)),0,IO_ERROR,"fourth")
    assert not log.exists()
    issue("fourth")
    with start(*args,env=env) as (proc,read):
        group(read(),1)
        calls=log.read_bytes() if native else None
        saved=read("handle third")["handle"]
        assert read("step tick")["value"]==1
        src.write_text(EDIT)
        group(read("reload 1"),1,REJECTED,"third")
        assert read("call "+saved+" 40 52")["value"]==44
        issue("third")
        paths["fourth"].write_bytes(b"invalid")
        group(read("reload 1"),1,REJECTED,"fourth")
        assert read("step tick")["value"]==2
        if native:
            assert log.read_bytes()==calls
        issue("fourth")
        group(read("reload 1"),2)
        assert read("call "+saved+" 40 52")["value"]==42
        assert read("step tick")["value"]==4
        paths["midpoint"].unlink()
        group(read("reload 1"),2,"stale revision")
        group(read("reload 2"),2,IO_ERROR,"midpoint")
        group(read("status"),2)
        proc.stdin.write(b"quit\n")
        assert proc.wait(timeout=10)==0
    if native:
        log.unlink()


def watch():
    reset()
    with start("watch",src,*flags,"--step","tick") as (_,read):
        group(read(),1)
        assert read()["value"]==1
        for rev,name in enumerate(reversed(NAMES),1):
            paths[name].unlink()
            group(read(),rev,IO_ERROR,name)
            issue(name)
            group(read(),rev+1)
            assert read()["value"]==rev+1


def shared():
    reset()
    session=f"claims-{os.getpid()}"
    def request(*cmd):
        return json.loads(run("client",session,*cmd))
    with start("serve",src,"--session",session,*flags) as (proc,read):
        group(read(),1)
        src.write_text(EDIT)
        group(request("reload","1"),1,REJECTED,"third")
        assert request("call","third","40","52")["value"]==44
        issue("third")
        group(request("reload","1"),2)
        assert request("call","third","40","52")["value"]==42
        group(request("stop"),2)
        assert proc.wait(timeout=10)==0


with tempfile.TemporaryDirectory(prefix="multiple proofs ") as tmp:
    folder=Path(tmp)
    src=folder/"main.c100"
    paths={n:folder/(n+".cert") for n in NAMES}
    flags=[arg for n in NAMES for arg in ("--require-cert",n,paths[n])]
    standalone()
    mixed()
    live(False)
    live(True)
    watch()
    shared()
print("Certificate sets passed capacity, cache and output guards, native rollback, watch and shared reload")
