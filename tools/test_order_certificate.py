"""Independent order enumeration, evidence binding and mutation tests."""
import itertools
import json
import operator
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv)>1 else ROOT/"build/c100").resolve()
OPS={"<":operator.lt,"<=":operator.le,">":operator.gt,">=":operator.ge,"==":operator.eq,"!=":operator.ne}


def run(*args,status=0):
    p=subprocess.run([CC,*args,"--json"],env=dict(os.environ,PATH=""),capture_output=True,timeout=15)
    assert p.returncode==status,(args,status,p.returncode,p.stderr[:200],p.stdout[:300])
    d=json.loads(p.stdout)
    assert d["ok"]==(status==0)
    return d


def function(kind,first,second,returns):
    return (f"module select; {kind} f({kind} x,{kind} a,{kind} b)"
            "#requires(a<=b)#ensures(a<=result && result<=b){"
            f"if({first}){{return {returns[0]};}} if({second}){{return {returns[1]};}}"
            f"return {returns[2]};}}")


def valid(first,second,returns):
    # Include negative inputs and gaps. Three distinct values are enough
    # for any possible assignment of the three unmodified binders.
    for x,a,b in itertools.product((-128,-3,0,1,127), repeat=3):
        if a>b:
            continue
        values=dict(x=x,a=a,b=b)
        for i,test in enumerate((first,second)):
            if OPS[test[1:-1]](values[test[0]],values[test[-1]]):
                break
        else:
            i=2
        if not a<=values[returns[i]]<=b:
            return False
    return True


with tempfile.TemporaryDirectory(prefix="total order ") as tmp:
    folder=Path(tmp)
    path=folder/"order.c100"
    evidence=folder/"order.cert"
    cache=folder/"library"
    std=ROOT/"std/math.c100"
    first=run("prove",std,"--certify","clamp","--strict","-o",evidence,"--proof-cache",cache)
    assert first["checked"]==["first","second","fallthrough","range"]
    assert first["signed"] and first["width"]==32 and not first["cacheHit"]
    original=evidence.read_bytes()
    assert original.count(b"\nord ")==8
    replay=["replay-proof",std,"clamp",evidence]
    assert run(*replay)["rule"]=="branch-selection-v1"
    # An altered binding, order partition, exit, condition or branch result
    # cannot inherit the previous proof, even if the change is harmless.
    for before,after in [(b"i32",b"u32"),(b"requires a<=b",b"requires b<=a"),
                         (b"x<a",b"x<=a"),(b"return x",b"return a"),
                         (b"ord 0 0 0 2",b"ord 0 0 0 0"),
                         (b"integer-total-order-v1",b"integer-total-order-v2"),
                         (b"ord 2 0 1 1\n",b""),(b"ord 2 0 1 1",b"ord 1 0 2 2")]:
        assert before in original
        evidence.write_bytes(original.replace(before,after,1))
        assert run(*replay,status=1)["certificate"]=="rejected"
    evidence.write_bytes(original)
    assert run("replay-proof",std,"midpoint",evidence,status=1)["certificate"]=="rejected"
    issue=["prove",path,"--certify","f","-o",evidence,"--proof-cache",cache]
    check=["replay-proof",path,"f",evidence]
    fmt=function("i32","x<a","x>b","abx")
    path.write_text(fmt)
    assert run(*issue)["cacheHit"]
    for old,new in [("x<a","x<=a"),("return a","return x"),("a<=b","a>=b"),
                    ("return x;","return x+0;"),("if(x<a)","#check(false);if(x<a)"),
                    ("x>b","x>0"),("i32","u32"),("a<=result","a<result")]:
        path.write_text(fmt.replace(old,new))
        run(*check,status=1)
    for signed,width in itertools.product(("i","u"),(8,16,32,64)):
        path.write_text(function(signed+str(width),"b<x","a>x","bax"))
        d=run(*issue)
        assert d["width"]==width and d["signed"]==(signed=="i")
        assert run(*check)["certificate"]=="checked"
    rng=random.Random(100003)
    def condition():
        return rng.choice("xab")+rng.choice(list(OPS))+rng.choice("xab")
    accepted=rejected=0
    for i in range(96):
        first,second=condition(),condition()
        returns="".join(rng.choices("xab",k=3))
        path.write_text(function("i32",first,second,returns))
        before=evidence.read_bytes()
        if valid(first,second,returns):
            run(*issue)
            run(*check)
            accepted+=1
        else:
            d=run(*issue,status=1)
            assert d["certificate"]=="rejected" and d["checked"]==[]
            assert evidence.read_bytes()==before
            rejected+=1
    assert accepted and rejected
print(f"Order certificate replay passed 8 integer types and {accepted} valid, {rejected} invalid branch programs")
