"""Check all byte predicates against independent accepted sets and exact pins."""
import json
import operator
import os
from pathlib import Path
import random
import shutil
import subprocess
import tempfile

from test_live_certificate import CC, REJECTED, start

ROOT = Path(__file__).resolve().parents[1]
RULE = "byte-predicate-v1"
CLAIMS = ["byte-coverage", "exact-accepted-set", "termination"]
BYTE = set(range(256))
DIGITS = set(b"0123456789")
ALNUM = DIGITS | set(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
HEX = DIGITS | set(b"abcdefABCDEF")
SPACE = set(b"\t\r\n ")
LIBRARIES = {
    "json": {"space": SPACE, "digit": DIGITS, "hex": HEX,
             "delimiter": SPACE | set(b"{}[]:,")},
    "http": {"alpha_num": ALNUM, "hex": HEX, "ows": set(b"\t "),
             "token_byte": ALNUM | set(b"!#$%&'*+-.^_`|~")},
}
LEAF = """module leaf;
pub bool digit(u8 value){return value>=48 && value<=57;}
pub bool alias(u8 x){return x>=48 && x<=57;}
"""
APP = """module app;
import leaf;
bool first(u8 c){return leaf.digit(c) || c==65;}
bool second(u8 c){return c==90 || leaf.digit(c);}
bool test(u8 c){return first(c) || second(c);}
"""
ENTRY = """i32 probe(){if(test(65)){return 1;}return 0;}
i32 main(){#check(probe()==1);return 0;}
"""
BASE = DIGITS | {65,90}


def invoke(*args, status=0, native=False, driver=CC):
    proc = subprocess.run([driver,*args],cwd=tmp,timeout=30,capture_output=True,
                          env=None if native else dict(os.environ,PATH=""))
    assert proc.returncode==status, (args,proc.returncode,proc.stdout[:400],proc.stderr[:350])
    return proc.stdout


def report(*args, **kw):
    d = json.loads(invoke(*args,"--json",**kw))
    assert d["ok"]==(kw.get("status",0)==0), d
    if not d["ok"] and "rule" in d:
        assert d["checked"]==[] and "acceptedMask" not in d and "acceptedBytes" not in d
    return d


def mask(values):
    return f"{sum(1<<n for n in values):064x}"


def pin(name, values):
    return f"{name}@{RULE}={mask(values)}"


def exact(row, values):
    assert row["ok"] and row["rule"]==RULE and row["checked"]==CLAIMS, row
    assert row["scope"]=="typed-ast" and not row["whole_program"] and not row["native_code"]
    assert row["width"]==8 and not row["signed"] and row["profile"]=="checked-byte-v1"
    assert {"unsigned-byte-v1","boolean-table-substitution-v1"}<=set(row["trusted"])
    assert row["acceptedBytes"]==sorted(values) and row["acceptedMask"]==mask(values)


def libraries():
    for mod,cases in LIBRARIES.items():
        module=ROOT/f"std/{mod}.c100"
        rows=report("prove",module,"--certificate-coverage")["functions"]
        checked={row["function"]:row for row in rows if row["rule"]==RULE}
        assert checked.keys()==cases.keys()
        policy=[]
        for name,values in cases.items():
            issued=report("prove",module,"--certify",name,"-o",cert)
            assert issued==report("replay-proof",module,name,cert)==checked[name]
            exact(issued,values)
            path=tmp/name
            path.write_bytes(cert.read_bytes())
            policy.extend(["--require-cert",pin(name,values),path])
        result=report("check",module,*policy)
        assert [r["requiredRule"] for r in result["certificates"]]==[
            pin(name,v).split("@")[1] for name,v in cases.items()]


        # The standard functions are private. Run their unchanged declaration
        # bytes together in a test module with an exhaustive entry point.
        original=module.read_bytes()
        declarations=[original[r["start"]:r["end"]].decode() for r in checked.values()]
        arrays=[]
        assertions=[]
        for name,values in cases.items():
            table=",".join("1" if x in values else "0" for x in range(256))
            arrays.append(f"u8[256] t_{name}=[{table}];")
            assertions.append(f"#check({name}(cast<u8>(i))==(t_{name}[i]==1));")
        src.write_text("\n".join(["module app;",*declarations,"i32 main(){",*arrays,
                                 "usize i=0;while(i<256){",*assertions,"i=i+1;}return 0;}"]))
        for name in cases:
            report("prove",src,"--certify",name,"-o",tmp/name)
        invoke("run",src,*policy)
        exe=tmp/"parity"
        for level in ("0","2"):
            invoke("build",src,*policy,"--opt",level,"-o",exe,native=True)
            invoke(driver=exe)


def generate():
    rng=random.Random(392)
    operators={"<":operator.lt,">":operator.gt,"<=":operator.le,">=":operator.ge,
               "==":operator.eq,"!=":operator.ne}

    def example(atoms):
        if atoms==1:
            value=rng.choice([0,1,15,16,63,64,127,128,239,240,254,255,rng.randrange(256)])
            op=rng.choice(list(operators))
            return f"x{op}{value}",{k for k in BYTE if operators[op](k,value)}
        left=rng.randrange(1,atoms)
        p,a=example(left)
        q,b=example(atoms-left)
        if rng.randrange(2):
            return f"({p}) && ({q})",a&b
        return f"({p}) || ({q})",a|b

    cases=[("x>=0",BYTE),("x<0",set()),("!"*30+"(x==255)",{255}),
           ("&&".join(["x!=0"]*16),BYTE-{0}),("||".join(["x==0"]*16),{0})]
    for i in range(48):
        expr,values=example(rng.randint(1,15))
        if i%2:
            expr,values=f"!({expr})",BYTE-values
        cases.append((expr,values))
    src.write_text("module app;\n"+"\n".join(f"bool p{i}(u8 x){{return {expr};}}"
                     for i,(expr,_) in enumerate(cases)))
    rows=report("prove",src,"--certificate-coverage")["functions"]
    assert len(rows)==len(cases)
    for row,(_,values) in zip(rows,cases):
        exact(row,values)
    return len(cases)


def composition():
    leaf.write_text(LEAF)
    src.write_text(APP+ENTRY)
    issued=report(*issue)
    exact(issued,BASE)
    assert issued==report(*replay)
    assert [(d["module"],d["function"]) for d in issued["dependencies"]]==[
        ("leaf","digit"),("app","first"),("app","second")]
    good=cert.read_text()
    header,first=good.split("\nset ",1)
    rows=("set "+first).splitlines()
    assert len(rows)==16
    # The first four rows prove the imported predicate, followed by
    # the two parents and the root. Reject a flipped bit in each word.
    for word in range(16):
        i=word//4
        fields=rows[i].split()
        j=1+word%4
        fields[j]=str(int(fields[j])^(1<<(word%16)))
        altered=list(rows)
        altered[i]=" ".join(fields)
        cert.write_text(header+"\n"+"\n".join(altered)+"\n")
        assert report(*replay,status=1)["certificate"]=="rejected"
    # Change a dependency row while leaving every result row untouched.
    for index in (0,4,8,12):
        altered=list(rows)
        altered[index]="set 0 0 0 0"
        cert.write_text(header+"\n"+"\n".join(altered)+"\n")
        assert report(*replay,status=1)["certificate"]=="rejected"
    for old,new in [("bind 0 app first","bind 0 app second"),("x==65","x==66"),
                    ("call0 call1 ||","call1 call0 ||"),("byte-predicate-v1","byte-predicate-v2"),
                    ("boolean-table-substitution-v1","admit"),("set 0 ","set 65536 "),
                    ("set 0 ","set 2147483647 "),("set 0 ","set -1 "),("set 0 ","set 00 ")]:
        assert old in good
        cert.write_text(good.replace(old,new,1))
        assert report(*replay,status=1)["certificate"]=="rejected"
    for broken in [good[:-1],good+"set 0 0 0 0\n",good.replace(rows[0]+"\n","",1)]:
        cert.write_text(broken)
        assert report(*replay,status=1)["certificate"]=="rejected"
    # Forge the caller header to match the actual edited program. Its
    # old membership bits no longer follow, despite valid dependencies.
    src.write_text(APP.replace("first(c) || second(c)","first(c) && second(c)"))
    cert.write_text(good.replace("call0 call1 ||","call0 call1 &&"))
    assert report(*replay,status=1)["certificate"]=="rejected"
    src.write_text(APP)
    leaf.write_text(LEAF.replace("57","58"))
    cert.write_text(good.replace("x<=57","x<=58"))
    assert report(*replay,status=1)["certificate"]=="rejected"
    leaf.write_text(LEAF)
    cert.write_text(good)
    src.write_text(APP.replace("leaf.digit","leaf.alias"))
    assert report(*replay,status=1)["certificate"]=="rejected"
    src.write_text(APP+ENTRY)
    cache=tmp/"cache"
    cached=[*issue,"--proof-cache",cache]
    assert not report(*cached)["cacheHit"]
    assert report(*cached)["cacheHit"]
    slot,=[p for p in cache.iterdir() if "bind " not in p.read_text()]
    slot.write_text(slot.read_text().replace("set 0 ","set 1 ",1))
    repaired=report(*cached)
    assert not repaired["cacheHit"] and not repaired["dependencies"][0]["cacheHit"]
    assert cert.read_text()==good
    # Direct replay uses only the installed checker. A malicious issuer
    # that changes any answer cannot authorize its own table.
    install=tmp/"copy"
    (install/"build").mkdir(parents=True)
    (install/"tools").mkdir()
    driver=install/"build/c100"
    shutil.copy2(CC,driver)
    shutil.copy2(ROOT/"tools/cert.c100",install/"tools")
    exact(report(*replay,driver=driver),BASE)
    maker=(ROOT/"tools/derive.c100").read_text()
    forged=maker.replace("io_offer(row[0],row[1],row[2],row[3])","io_offer(0,0,0,0)")
    assert forged!=maker
    (install/"tools/derive.c100").write_text(forged)
    assert report(*issue,status=1,driver=driver)["certificate"]=="rejected"
    assert cert.read_text()==good


def publication():
    src.write_text(APP+ENTRY)
    report(*issue)
    flags=["--require-cert",pin("test",BASE),cert]
    assert report("check",src,*flags)["requiredRule"]==RULE+"="+mask(BASE)
    for denied in (BASE-{90},BASE|{255},set(),BYTE):
        assert report("check",src,"--require-cert",pin("test",denied),cert,status=1)["certificate"]=="rejected"
    for invalid in ("","f"*63,"0"*65,"A"*64,"_"*64,"0"*63+'"'):
        invoke("check",src,"--require-cert","test@"+RULE+"="+invalid,cert,status=2)
    invoke("check",src,"--require-cert","test@ordered-quotient-v1="+mask(BASE),cert,status=2)
    invoke("run",src,*flags)
    exe=tmp/"app"
    build=["build",src,*flags,"--cache",tmp/"native","-o",exe]
    for level in ("0","2"):
        invoke(*build,"--opt",level,native=True)
        invoke(driver=exe)
    binary=exe.read_bytes()
    # Even a newly issued valid artifact cannot silently authorize an
    # expanded set when the publication policy requires the old mask.
    changed=APP.replace("c==90","c==91")
    src.write_text(changed+ENTRY)
    exact(report(*issue),(BASE-{90})|{91})
    invoke("check",src,"--require-cert","test@"+RULE,cert)
    invoke(*build,"--opt","2",status=1)
    assert exe.read_bytes()==binary
    for derive in (False,True):
        src.write_text(APP+ENTRY)
        report(*issue)
        options=["--derive-cert",flags[1]] if derive else flags
        with start("live",src,*options,cc=CC) as (proc,read):
            assert read()["activeCertificate"]["requiredRule"]==RULE+"="+mask(BASE)
            src.write_text(changed+ENTRY.replace("return 1","return 2"))
            report(*issue)
            assert read("reload 1")["error"]==REJECTED
            assert read("call probe")["value"]==1
            src.write_text(APP.replace("c==90","!(c!=90)")+ENTRY.replace("return 1","return 2"))
            report(*issue)
            assert read("reload 1")["revision"]==2
            assert read("call probe")["value"]==2
            proc.stdin.write(b"quit\n")
            assert proc.wait(timeout=10)==0


def synchronous_inputs():
    # Edit a watched input after replay but before the new image returns
    # from clang. File-only foreground publication needs both checks too.
    src.write_text(APP+ENTRY)
    leaf.write_text(LEAF)
    report(*issue)
    original=cert.read_bytes()
    wrapper=tmp/"edit while linking"
    destination=tmp/"destination"
    replacement=tmp/"replacement"
    wrapper.write_text('#!/bin/sh\nset -eu\n'
                       'if test -s "$DEST"; then\n'
                       '  IFS= read -r path < "$DEST"\n'
                       '  cat "$REPLACEMENT" > "$path"\n'
                       'fi\nexec "$COMPILER" "$@"\n')
    wrapper.chmod(0o700)
    env=dict(os.environ, C100_CLANG=str(wrapper), DEST=str(destination),
             REPLACEMENT=str(replacement), COMPILER=os.environ.get("C100_CLANG","clang"))
    with start("live",src,"--native","--require-cert",pin("test",BASE),cert,env=env) as (proc,read):
        active=read()["activeCertificate"]
        updated=APP+ENTRY.replace("return 1","return 2")
        src.write_text(updated)
        for target,changed in ((leaf,LEAF.replace("57","58").encode()),
                               (src,updated.replace("return 2","return 3").encode()),
                               (cert,original+b"!")):
            old=target.read_bytes()
            replacement.write_bytes(changed)
            destination.write_text(str(target)+"\n")
            result=read("reload 1")
            assert target.read_bytes()==changed
            assert result.get("error")=="stale inputs" and result["revision"]==1,result
            assert result["activeCertificate"]==active and read("call probe")["value"]==1
            target.write_bytes(old)
        destination.unlink()
        assert read("reload 1")["revision"]==2 and read("call probe")["value"]==2
        proc.stdin.write(b"quit\n")
        assert proc.wait(timeout=10)==0


def limits():
    src.write_text("module app;bool test(u8 x){return x==0;}")
    report(*issue)
    good=cert.read_bytes()
    leaf.write_text(LEAF)
    for body in ["bool test(i8 x){return x==0;}","bool test(u16 x){return x==0;}",
                 "bool test(u8 x)#requires(x<5){return x==0;}",
                 "bool test(u8 x)#ensures(result){return x==0;}",
                 "bool test(u8 x){return test(x);}",
                 "bool test(u8 x){return alt(x);}bool alt(u8 x){return test(x);}",
                 "bool test(u8 x){return x<0 && test(x);}",
                 "bool test(u8 x){return x+1==0;}",
                 "bool test(u8 x){return leaf.digit(65);}",
                 "bool test(u8 x){return leaf.digit(x+0);}",
                 "bool test(u8 x){return leaf.digit(x) && x/0==0;}",
                 "bool test(u8 x){#check(true);return x==0;}",
                 "bool test(u8 x){return "+"!"*31+"(x==0);}",
                 "bool test(u8 x){return "+"||".join(["leaf.digit(x)"]*9)+";}"]:
        src.write_text("module app;import leaf;"+body)
        assert report(*issue,status=1).get("certificate")=="unsupported",body
        assert cert.read_bytes()==good
    def chain(n):
        return ("module app;bool f0(u8 x){return x==255;}\n"+
                "".join(f"bool f{i}(u8 x){{return f{i-1}(x);}}\n" for i in range(1,n))+
                f"bool test(u8 x){{return f{n-1}(x);}}")
    src.write_text(chain(15))
    exact(report(*issue),{255})
    exact(report(*replay),{255})
    src.write_text(chain(16))
    assert report(*issue,status=1)["certificate"]=="unsupported"


with tempfile.TemporaryDirectory(prefix="byte acceptance ") as directory:
    tmp=Path(directory)
    src=tmp/"app.c100"
    cert=tmp/"proof"
    leaf=tmp/"leaf.c100"
    issue=["prove",src,"--certify","test","-o",cert]
    replay=["replay-proof",src,"test",cert]
    libraries()
    count=generate()
    composition()
    publication()
    synchronous_inputs()
    limits()
    print(f"Verified all 256 inputs for eight library predicates and {count} generated programs, masks and rollback")
