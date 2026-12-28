"""Independent oracle, binding, replay and publication tests for integer affine goals."""
import json
import operator
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile

from test_live_certificate import start

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv)>1 else ROOT/"build/c100").resolve()
RULE = "checked-affine-v1"
BASE = """module demo;
i32 sum(i32 a,i32 b) #requires(-30<=a && a<=20) #requires(a<b && b<=100)
    #ensures(-59<=result && result<=120) {
    auto t=a+b;
    return (t-a)+a;
}
"""
ENTRY = "i32 probe(){return sum(-1,1);} i32 main(){#check(probe()==0);return 0;}"
OPS = {"<": operator.lt,"<=": operator.le,">": operator.gt,">=": operator.ge,"==": operator.eq}


def run(*args, status=0, cc=CC, native=False):
    p = subprocess.run([cc,*args],cwd=folder,timeout=30,capture_output=True,
                       env=None if native else dict(os.environ,PATH=""))
    assert p.returncode == status, (args,p.returncode,p.stdout[:480],p.stderr[:240])
    return p.stdout


def report(*args, **options):
    d = json.loads(run(*args,"--json",**options))
    assert d["ok"] == (options.get("status",0) == 0)
    if d.get("rule") == RULE:
        if d["ok"]:
            assert d["scope"] == "typed-ast" and not d["native_code"] and not d["whole_program"]
            assert d["checked"] == ["entry-witness","checked-intermediates","result-bounds"]
            assert {"integer-differences-v1","nonnegative-linear-v1"} <= set(d["trusted"])
        else:
            assert not d["checked"] and "operations" not in d
    return d


def generated():
    # Exhaust every pair that meets each generated function's input box.
    # Compare the actual short-circuit premises, all intermediate bounds
    # and the postcondition. A contradiction is a rejected certificate.
    rng = random.Random(1941)
    body = ["module generated;"]
    answers = {}
    for sign in "iu":
        t = sign+"8"
        lo,hi = (-128,127) if sign=="i" else (0,255)
        for i in range(48):
            name = f"test_{sign}{i}"
            a = rng.randint(lo,hi-18)
            c = rng.randint(lo,hi-18)
            b = a+rng.randint(1,18)
            d = c+rng.randint(1,18)
            op = rng.choice(["<",">=",">","<="])
            p,q,r = rng.choices("+-",k=3)
            last = rng.choice(list(OPS))
            target = rng.choice([lo,hi,a,b,c,d])
            if i%3 == 0:
                # Include many nonempty ordered intervals and cancellations.
                a,b,c,d,op = 0,20,0,20,"<="
                p,q,r,last,target = "+","-","+","<=",40
            body.append(f"""{t} {name}({t} x,{t} y)
                #requires({a}<=x && x<={b} && y>={c} && {d}>=y && x{op}y)
                #ensures(result{last}{target}) {{
                    auto u=x{p}y; return (u{q}x){r}y;
                }}""")
            def compute(l, symbol, right):
                return l+right if symbol=="+" else l-right
            def ok(x,y):
                u = compute(x,p,y)
                v = compute(u,q,x)
                result = compute(v,r,y)
                return (lo<=u<=hi and lo<=v<=hi and lo<=result<=hi and
                        OPS[last](result,target))
            pairs = [(x,y) for x in range(a,b+1) for y in range(c,d+1) if OPS[op](x,y)]
            answers[name] = bool(pairs) and all(ok(*pair) for pair in pairs)
    src.write_text("\n".join(body))
    rows = report("prove",src,"--certificate-coverage",status=1)["functions"]
    assert len(rows)==len(answers)
    for row in rows:
        assert row["rule"]==RULE
        expected = "checked" if answers[row["function"]] else "rejected"
        assert row["certificate"]==expected,(row,expected)
    assert 32<=sum(answers.values())<len(answers)
    return len(answers)


def widths():
    program = ["module extremes;"]
    checks = []
    required = []
    for width in (8,16,32):
        for sign in "iu":
            t = sign+str(width)
            lo,hi = (-(2**(width-1)),2**(width-1)-1) if sign=="i" else (0,2**width-1)
            program.append(f"""{t} inc_{t}({t} x)
                #requires(x<{hi}) #ensures(x<result && result<={hi}) {{return x+1;}}
                {t} fixed_{t}({t} x) #requires(x>={hi}) #ensures(result=={hi})
                {{return (x-{hi})+{hi};}}""")
            for prefix in ("inc_", "fixed_"):
                name = prefix+t
                required.extend(["--require-cert",name+"@"+RULE,folder/name])
            checks.extend([f"#check(inc_{t}({lo})=={lo+1});",
                           f"#check(inc_{t}({hi-1})=={hi});",
                           f"#check(fixed_{t}({hi})=={hi});"])
    src.write_text("\n".join(program+["i32 main(){",*checks,"return 0;}"]))
    for i in range(0,len(required),3):
        name = required[i+1].split("@")[0]
        path = required[i+2]
        issued = report("prove",src,"--certify",name,"-o",path)
        assert issued==report("replay-proof",src,name,path)
        assert issued["rule"]==RULE and issued["signed"]==("_i" in name)
        assert name.endswith(str(issued["width"]))
    run("run",src,*required)
    for level in ("0","2"):
        exe = folder/"extremes"
        run("build",src,*required,"--opt",level,"-o",exe,native=True)
        run(cc=exe)


def limits():
    # All 29 rows. Every lower and upper bound needs both coefficients,
    # reaching 2048 in each dimension. All eight premises are in scope.
    pre = "#requires(x<=x)"*4+"#requires(-5<=x&&x<=8)#requires(-5<=y&&y<=8)"
    post = "#ensures(-20480<=result&&result<=32768)#ensures(result>=-20480&&result<=32768)"
    ops = "auto a0=x+y;"+"".join(f"auto a{j}=a{j-1}+a{j-1};" for j in range(1,12))
    code = "module demo;i32 sum(i32 x,i32 y)"+pre+post+"{"+ops+"return a11;}"
    src.write_text(code)
    issued = report(*issue)
    assert issued==report(*replay) and issued["operations"]==12
    proof = cert.read_text()
    assert proof.count("\naff ")==29 and "aff 10 2048 12 2048" in proof
    for old,new in [("return a11;","return a11+a11;"),(pre,pre+"#requires(x<9)"),
                    (post,post+"#ensures(result<=32768)"),("i32","i64"),
                    ("a0=x+y","a0=x*y"),("a0=x+y","a0=cast<i32>(x)+y"),
                    ("auto a0","x=x+1;auto a0"),("auto a0","#check(true);auto a0"),
                    ("a0=x+y","a0=x"),("x<=x","x==x"),("x<=x","x+1>=x"),
                    ("result<=32768","result!=8"),("x<=x","x<=y||x>y")]:
        src.write_text(code.replace(old,new,1) if old!="i32" else code.replace(old,new))
        assert report(*issue,status=1).get("certificate")=="unsupported",new
        assert cert.read_text()==proof
    # Force ordered_signature to match first, but its body is arithmetic.
    src.write_text("""module demo;u32 sum(u32 x,u32 y)
        #requires(x<=y)#ensures(x<=result&&result<=y){return (y-x)+x;}""")
    assert report(*issue)["rule"]==RULE
    assert report(*replay)["rule"]==RULE


def tamper():
    src.write_text(BASE)
    base = report(*issue)
    assert base==report(*replay) and base["operations"]==3
    assert base["preconditions"]==4 and base["postconditions"]==2
    proof = cert.read_text()
    for old,new in [("checked-integer-v1","checked-order-v1"),("forall v1 v2 i32","forall v1 v2 u32"),
                    ("v1<v2","v1<=v2"),("v1+v2","v2+v1"),("v3<=120","v3<120"),
                    ("v3=v6","v3=v4"),("integer-differences-v1","free"),
                    ("aff 32768 20 32768 100","aff 32768 20 32768 20"),
                    ("aff 32768 20","aff 65536 20"),("aff 5 2 7 1","aff 5 1 7 1"),
                    ("aff 5 2 7 1","aff 5 2 8 1"),("aff 5 2","aff 9 2"),
                    ("aff 5 2","aff 5 8193"),("aff 5 2","aff 5 2147483647"),
                    ("aff 5 2","aff 5 -1"),("aff 5 2","aff 5 02"),
                    ("aff 3 1 0 0","aff 3 1 1 0"),("aff 3 1 0 0","aff 3 2 4 1"),
                    ("aff 5 2 7 1","aff 7 1 5 2"),("aff 5 2 7 1","aff 0 0 0 0")]:
        assert old in proof
        cert.write_text(proof.replace(old,new,1))
        assert report(*replay,status=1)["certificate"]=="rejected",new
    for bad in (proof[:-1],proof+"aff 0 0 0 0\n",proof.split("\naff")[0]+"\n"):
        cert.write_text(bad)
        report(*replay,status=1)
    cert.write_text(proof)
    for old,new in [("a+b","b+a"),("#requires(-30<=a && ","#requires(-30<=a)#requires("),
                    ("a<b","a<=b"),("t-a","t-b"),("<=120","<=121"),("i32 sum","#pure i32 sum"),
                    ("(t-a)+a","t+(a-a)"),("return (t-a)+a","return t")]:
        src.write_text(BASE.replace(old,new))
        assert report(*replay,status=1)["certificate"]=="rejected",new
    # Modify BOTH checked goal and certificate header, keeping the entry
    # witness valid. The old coefficients cannot establish tighter bounds.
    for old,new,claim,forged in [("-59","-58","-59","-58"),
                                 ("a<b","a<=b","v1<v2","v1<=v2")]:
        src.write_text(BASE.replace(old,new))
        cert.write_text(proof.replace(claim,forged))
        assert report(*replay,status=1)["certificate"]=="rejected"
        assert report(*issue,status=1)["certificate"]=="rejected"
    # Patching all bounds to agree with a contradictory input set cannot
    # give an entry witness, even if each numeric goal is a tautology.
    src.write_text("module demo; i32 sum(i32 x)#requires(x<1&&x>=0)#ensures(result==x){return x+0;}")
    report(*issue)
    cert.write_text(cert.read_text().replace("v1<1","v1<0"))
    src.write_text(src.read_text().replace("x<1","x<0"))
    assert report(*replay,status=1)["certificate"]=="rejected"
    assert report(*issue,status=1)["certificate"]=="rejected"
    for left,right in (("result","x"),("x","result")):
        src.write_text(f"module demo;i32 sum(i32 x)#requires(x<0)#ensures({left}=={right}){{return x+1;}}")
        assert report(*issue,status=1)["certificate"]=="rejected"
    for expr in ("(x+1)-1","(x-1)+1","(x+x)-x","(x-255)+255"):
        src.write_text(f"module demo;u8 sum(u8 x)#ensures(result==x){{return {expr};}}")
        assert report(*issue,status=1)["certificate"]=="rejected"
    # A folded mathematical result cannot hide an unsafe intermediate
    # even when the goal header and an entry witness are supplied anew.
    src.write_text("module demo;u32 sum(u32 x)#requires(x<4294967295)#ensures(result==x){return (x+1)-1;}")
    report(*issue)
    src.write_text(src.read_text().replace("x<","x<="))
    cert.write_text(cert.read_text().replace("v1<4294967295","v1<=4294967295"))
    assert report(*replay,status=1)["certificate"]=="rejected"
    src.write_text("module demo;i32 sum(i32 x)#requires(x<=-2147483648)"
                   "#ensures(result==-2147483648){return (x-(-2147483648))+(-2147483648);}")
    assert report(*issue)==report(*replay)
    assert "aff 0 0 32768 0" in cert.read_text()
    # Every initializer, including a dead one, needs both safety bounds.
    src.write_text("module demo; i8 sum(i8 x)#ensures(result==x){i8 t=127+1;return x+0;}")
    assert report(*issue,status=1)["certificate"]=="rejected"


def publication():
    src.write_text(BASE+ENTRY)
    cached = [*issue,"--proof-cache",folder/"lemmas"]
    assert not report(*cached)["cacheHit"]
    assert report(*cached)["cacheHit"]
    proof = cert.read_text()
    slot, = (folder/"lemmas").iterdir()
    slot.write_text(slot.read_text().replace("aff 5 2","aff 5 1"))
    assert not report(*cached)["cacheHit"] and cert.read_text()==proof
    assert report(*cached)["cacheHit"]
    flags = ["--require-cert","sum@"+RULE,cert]
    assert report("check",src,*flags)["requiredRule"]==RULE
    assert report("check",src,"--require-cert","sum@ordered-quotient-v1",cert,
                  status=1)["certificate"]=="rejected"
    run("run",src,*flags)
    with start("live",src,*flags,cc=CC) as (proc,read):
        assert read()["activeCertificate"]["requiredRule"]==RULE
        src.write_text(BASE.replace("a+b","b+a")+ENTRY.replace("sum(-1,1)","sum(0,1)"))
        assert read("reload 1")["error"]=="certificate rejected"
        assert read("call probe")["value"]==0
        assert not report(*cached)["cacheHit"]
        assert read("reload 1")["revision"]==2
        assert read("call probe")["value"]==1
        proc.stdin.write(b"quit\n")
        assert proc.wait(timeout=10)==0
    # A certificate cannot waive mandatory source checks in another function.
    src.write_text(BASE+ENTRY+"\nvoid broken(){#prove(false);}")
    cert.write_text(proof)
    report(*replay)
    for args in (issue,["check",src,*flags]):
        assert report(*args,status=1)["diagnostics"][0]["code"]=="E0701"
    # Replay does not invoke the constructor. A malicious constructor can
    # propose but cannot approve a modified multiplier or a forged point.
    src.write_text(BASE+ENTRY)
    private = folder/"private"
    (private/"tools").mkdir(parents=True)
    (private/"build").mkdir()
    driver = private/"build/c100"
    shutil.copy2(CC,driver)
    shutil.copy2(ROOT/"tools/cert.c100",private/"tools")
    assert report(*replay,cc=driver)["rule"]==RULE
    maker = (ROOT/"tools/derive.c100").read_text()
    for old,new in [("cast<i32>(u),cast<i32>(j)","0,cast<i32>(j)"),
                    ("x = x-lower;","x = 0;")]:
        assert old in maker
        (private/"tools/derive.c100").write_text(maker.replace(old,new))
        assert report(*issue,cc=driver,status=1)["certificate"]=="rejected"
        assert cert.read_text()==proof


with tempfile.TemporaryDirectory(prefix="affine replay ") as tmp:
    folder = Path(tmp)
    src = folder/"demo.c100"
    cert = folder/"sum.cert"
    issue = ["prove",src,"--certify","sum","-o",cert]
    replay = ["replay-proof",src,"sum",cert]
    generated_count = generated()
    widths()
    limits()
    tamper()
    publication()
    print(f"Affine replay matched {generated_count} generated functions, exact bounds and publication checks")
