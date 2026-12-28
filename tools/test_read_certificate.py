"""Typed byte-reader replay, including both failure variants and byte significance."""
from itertools import product
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from test_live_certificate import CC, REJECTED, run, start
from test_proof_jobs import quit_session, wait

ROOT = Path(__file__).resolve().parents[1]
IO = ROOT/"std/io.c100"
ISOLATED = dict(os.environ, PATH="")
GOALS = ["invalid-offset", "sub-safe", "truncated", "positions-safe", "indices-safe",
         "byte-casts", "multiply-safe", "add-safe", "byte-order", "decoded-value", "termination"]
ENUM = "pub enum Failure {InvalidOffset,Truncated};\n"
HEADER = "module words;\n"+ENUM
READERS = [(f"read_u{width}_{order[0]}e",width,order)
           for width,order in product((16,32),("little","big"))]


def reader(width=32, order="little", name="decode"):
    n = width // 8
    terms = "abcd"[:n]
    digits = terms[::-1] if order == "little" else terms
    expr = digits[0]
    for digit in digits[1:]:
        expr = f"({expr}*256+{digit})"
    text = f"""pub #pure #terminates Result<u{width},Failure> {name}(slice<u8> buf, usize pos) {{
    if(pos>buf.len){{return Err(Failure.InvalidOffset);}}
    if(buf.len-pos<{n}){{return Err(Failure.Truncated);}}
"""
    for i, binder in enumerate(terms):
        at = f"pos+{i}" if i else "pos"
        text += f"    u{width} {binder}=cast<u{width}>(buf[{at}]);\n"
    return text + f"    return Ok({expr});\n}}\n"


BASE = HEADER + reader()
PROBE = """
i32 probe(){
    u8[4] data=[0,0,0,1];
    match(decode(view(data,0,4),0)){
        Ok(value)=>{return cast<i32>(value);}
        Err(code)=>{return -1;}
    }
}
i32 main(){return probe();}
"""


def report(*args, status=0):
    data = json.loads(run(*args,"--json",status=status,env=ISOLATED))
    assert data["ok"] == (status==0), data
    if not status:
        assert data["rule"] == "byte-read-v1" and data["checked"] == GOALS
        assert data["scope"] == "typed-ast" and data["profile"] == "checked-slice-v1"
        assert not data["signed"] and not data["whole_program"] and not data["native_code"]
        assert {"shared-slice-usize-v1","typed-byte-fold-v1","nonnegative-linear-v1",
                "integer-total-order-v1"} <= set(data["trusted"])
    else:
        assert not data.get("checked") and "byteOrder" not in data and "errorType" not in data
    return data


def issue(status=0, cache=None, name="decode"):
    option = [] if cache is None else ["--proof-cache",cache]
    return report("prove",src,"--certify",name,"-o",proof,*option,status=status)


def replay(status=0):
    return report("replay-proof",src,"decode",proof,status=status)


def standard():
    args = []
    cache = folder/"library"
    for repeat in (False,True):
        for name,width,order in READERS:
            dest = folder/name
            d = report("prove",IO,"--strict","--certify",name,"-o",dest,"--proof-cache",cache)
            assert d["width"] == width and d["byteOrder"] == order
            assert d["cacheHit"] == repeat and d["errorType"] == "std.io.ByteError", d
            assert report("replay-proof",IO,name,dest)["byteOrder"] == order
            assert dest.read_text().count("\nbyt ") == 7+3*(width//8)
            if not repeat:
                args.extend(["--require-cert",name,dest])
    run("check",IO,*args)
    name = READERS[0][0]
    assert report("replay-proof",IO,READERS[1][0],folder/name,status=1)["certificate"] == "rejected"
    assert report("replay-proof",IO,"write_u16_le",folder/name,status=1)["certificate"] == "unsupported"
    for width,order,left,right in product((16,32),("little","big"),(0,1),(0,1)):
        text = HEADER + reader(width,order)
        if left:
            text = text.replace("pos>buf.len","buf.len<pos")
        if right:
            text = text.replace(f"buf.len-pos<{width//8}",f"{width//8}>buf.len-pos")
        src.write_text(text)
        d = issue()
        assert d == replay() and d["width"] == width and d["byteOrder"] == order
        assert d["errorType"] == "words.Failure"


def oracle():
    text = [HEADER] + [reader(width,order,name) for name,width,order in READERS]
    text.append("i32 main(){")
    count = 0
    for raw in ([255]*6,[0,128,1,2,3,255],[9,0,0,0,0,9]):
        text.append(f"{{u8[6] buf={raw};")
        for lo,hi in ((0,0),(1,3),(0,6),(1,5)):
            payload = bytes(raw[lo:hi])
            for pos in [*range(len(payload)+2),2**64-1]:
                for name,width,order in READERS:
                    n = width//8
                    ok, err = "#check(false);", "#check(false);"
                    if pos > len(payload):
                        err = "#check(code==Failure.InvalidOffset);"
                    elif len(payload)-pos < n:
                        err = "#check(code==Failure.Truncated);"
                    else:
                        value = int.from_bytes(payload[pos:pos+n],order)
                        ok = f"#check(word=={value});"
                    text.append(f"match({name}(view(buf,{lo},{hi}),{pos})){{"
                                f"Ok(word)=>{{{ok}}} Err(code)=>{{{err}}}}}")
                    count += 1
        text.append("}")
    src.write_text("\n".join(text)+"return 0;}")
    args = []
    for name,_,_ in READERS:
        issue(name=name)
        dest = folder/(name+".cert")
        dest.write_bytes(proof.read_bytes())
        args.extend(["--require-cert",name,dest])
    run("run",src,*args)
    for level in ("0","2"):
        run("build",src,*args,"--opt",level,"-o",folder/"test")
        subprocess.run([folder/"test"],check=True,timeout=10)
    return count


def mutations():
    src.write_text(BASE)
    issue()
    original = proof.read_text()
    rows = [line for line in original.splitlines(keepends=True) if line.startswith("byt ")]
    assert len(rows) == len(set(rows)) == 19

    def reject(text):
        assert text != original
        proof.write_text(text)
        assert replay(1)["certificate"] == "rejected"

    for row in rows:
        reject(original.replace(row,""))
        for j in range(1,5):
            fields = row.split()
            fields[j] = str(int(fields[j])+1)
            reject(original.replace(row," ".join(fields)+"\n"))
    for a,b in zip(rows,rows[1:]):
        reject(original.replace(a+b,b+a))
    for old,new in (
        ("usize64","u64"), ("u32","u16"), ("words.Failure","forged.Failure"),
        ("signature 11","signature 3"), ("Truncated=1","Truncated=2"),
        ("Err(Truncated)","Ok(0)"), ("return Ok(fold)","return Err(fold)"),
        ("little-endian","big-endian"), ("byte-order","unknown"),
        ("typed-byte-fold-v1","typed-byte-fold-v2"), ("byt 0 ","byt 00 "),
        ("byt 1 ","byt 2147483648 "), ("byt 1 1 6 1","byt 1 1 7 1"),
        ("byt 0 1 65535 65535","byt 0 1 65534 131071"),
    ):
        reject(original.replace(old,new,1))
    reject(original+rows[-1])
    # Also forge the exact typed header of an incorrect function. Include
    # matching traces for wrong error tags and unsafe inclusive guards.
    for old,new,before,after,edits in (
        ("pos>buf.len","pos>=buf.len","offset>len","offset>=len",{1:"0 1 1 0"}),
        ("pos>buf.len","pos==buf.len","offset>len","offset==len",{1:"0 1 1 0",2:"0 2 0 2"}),
        ("pos<4","pos<=4","offset<4","offset<=4",{4:"1 1 1 1"}),
        ("pos<4","pos<3","offset<4","offset<3",{}),
        ("Failure.InvalidOffset","Failure.Truncated","Err(InvalidOffset)","Err(Truncated)",{2:"0 2 1 1"}),
        ("Failure.Truncated","Failure.InvalidOffset","Err(Truncated)","Err(InvalidOffset)",{3:"1 0 1 0"}),
        ("pos+1","pos+0","offset+1","offset+0",{9:"4 1 3 3"}),
        ("pos+3","pos+4","offset+3","offset+4",{}),
        ("pos+3","pos+2147483647","offset+3","offset+2147483647",{}),
        ("d*256","d*257","fold*256+b2","fold*257+b2",{}),
        ("d*256","d*2147483647","fold*256+b2","fold*2147483647",{}),
        ("256+b","255+b","fold*256+b1","fold*255+b1",{}),
        ("256+c","256+b","fold*256+b2","fold*256+b1",{16:"1 65536 0 65535"}),
        ("256+a","256+b","fold*256+b0","fold*256+b1",{18:"1 1 65535 65535"}),
    ):
        assert old in BASE and before in original
        src.write_text(BASE.replace(old,new))
        forged = original.replace(before,after)
        for index,fields in edits.items():
            forged = forged.replace(rows[index],"byt "+fields+"\n")
        reject(forged)
    proof.write_text(original)
    for old,new in (
        ("#pure ", ""), ("#terminates ",""), ("usize pos)","usize pos, usize more)"),
        ("usize pos) {","usize pos) #requires(false) {"),
        ("InvalidOffset,Truncated","Truncated,InvalidOffset"),
        ("InvalidOffset,Truncated","InvalidOffset,Truncated,Other"),
        ("Truncated","Short"), ("pos>buf.len","pos>pos"),
        ("buf.len-pos","pos-buf.len"), ("buf.len-pos","buf.len"),
        ("if(pos>","u8 first=buf[pos]; if(pos>"), ("return Err(Failure.Truncated);","return Ok(0);"),
        ("return Err(Failure.Truncated);","#check(false);return Err(Failure.Truncated);"),
        ("pos+1","pos+2147483648"), ("pos+2","pos+1+1"),
        ("cast<u32>(buf[pos])","cast<u32>(0)"), ("buf[pos]","buf[0]"),
        ("u32 b=","a=0;u32 b="), ("d*256","d+256"),
        ("256+b","256-b"), ("+c","+cast<u32>(buf[pos])"),
        ("Ok((((d*256+c)*256+b)*256+a))","Err(Failure.InvalidOffset)"),
    ):
        assert old in BASE
        src.write_text(BASE.replace(old,new))
        data = replay(1)
        assert data.get("certificate") == "unsupported", (old,new,data)
    # A safe but incorrect byte weighting still meets #terminates.
    src.write_text(BASE.replace("256+a","256+b"))
    assert issue(1)["certificate"] == "rejected"
    assert proof.read_text() == original


def cache_and_constructor():
    cache = folder/"cache"
    src.write_text(BASE)
    assert not issue(cache=cache)["cacheHit"]
    old = proof.read_bytes()
    src.write_text("// shifted\n"+BASE.replace("buf","payload"))
    assert issue(cache=cache)["cacheHit"] and proof.read_bytes() == old
    src.write_text(BASE+reader(name="another"))
    assert issue(cache=cache,name="another")["cacheHit"]
    slot, = cache.iterdir()
    slot.write_bytes(slot.read_bytes().replace(b"byt 0 1 65535 65535",b"byt 0 1 65535 65534"))
    assert not issue(cache=cache)["cacheHit"] and proof.read_bytes() == old
    for text in (HEADER+reader(order="big"), HEADER+reader(16), BASE.replace("Failure","Other")):
        src.write_text(text)
        assert replay(1)["certificate"] == "rejected"
        assert not issue(cache=cache)["cacheHit"] and issue(cache=cache)["cacheHit"]
    # The nominal type remains bound even with identical enum members.
    for module in ("first","second"):
        (folder/(module+".c100")).write_text(f"module {module};\n"+ENUM)
        src.write_text(f"module words; import {module};\n"+reader().replace("Failure",module+".Failure"))
        assert replay(1)["certificate"] == "rejected"
        data = issue(cache=cache)
        assert not data["cacheHit"] and data["errorType"] == module+".Failure"
    driver, tools = folder/"install/build/c100", folder/"install/tools"
    driver.parent.mkdir(parents=True)
    tools.mkdir()
    shutil.copy2(CC,driver)
    shutil.copy2(ROOT/"tools/cert.c100",tools/"cert.c100")
    maker = (ROOT/"tools/derive.c100").read_text()
    (tools/"derive.c100").write_text(maker.replace("io_goal(16+j),weight,hi,lo","io_goal(16+j),1,hi,lo"))
    old = proof.read_bytes()
    bad = subprocess.run([driver,"prove",src,"--certify","decode","-o",proof,"--json"],
                         capture_output=True,env=ISOLATED,timeout=10)
    assert bad.returncode == 1 and json.loads(bad.stdout)["certificate"] == "rejected"
    assert proof.read_bytes() == old
    (tools/"derive.c100").unlink()
    subprocess.run([driver,"replay-proof",src,"decode",proof],check=True,env=ISOLATED,timeout=10,
                   capture_output=True)


def live(native):
    src.write_text(BASE+PROBE)
    assert issue()["byteOrder"] == "little"
    with start("live",src,"--require-cert","decode",proof,*(["--native"] if native else [])) as (p,read):
        assert read()["activeCertificate"]["function"] == "decode"
        assert read("call probe")["value"] == 16777216
        src.write_text(HEADER+reader(order="big")+PROBE)
        assert read("reload 1")["error"] == REJECTED
        assert read("prepare 1")["proofJob"]["ticket"] == 1
        assert issue()["byteOrder"] == "big"
        wait(read,1,"rejected")
        assert read("commit 1")["error"] == REJECTED
        assert read("call probe")["value"] == 16777216
        assert read("reload 1")["activeCertificate"]["revision"] == 2
        assert read("call probe")["value"] == 1
        quit_session(p)


with tempfile.TemporaryDirectory(prefix="typed readers ") as tmp:
    folder = Path(tmp)
    src, proof = folder/"words.c100", folder/"words.cert"
    standard()
    count = oracle()
    mutations()
    cache_and_constructor()
    live(False)
    live(True)
print(f"Byte reader replay passed 4 std.io functions, {count} offset cases, forged rows and live edits")
