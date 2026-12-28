"""Typed store proofs, including exact frames and both no-write exits."""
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
GOALS = ["invalid-offset", "sub-safe", "truncated", "no-writes-on-error", "positions-safe",
         "indices-safe", "division-safe", "remainder-safe", "byte-casts", "byte-order",
         "encoded-value", "exact-coverage", "outside-unchanged", "next-offset", "termination"]
ENUM = "pub enum Failure {InvalidOffset,Truncated};\n"
HEADER = "module words;\n"+ENUM
WRITERS = [(f"write_u{width}_{order[0]}e",width,order)
           for width,order in product((16,32),("little","big"))]


def writer(width=32, order="little", name="encode"):
    n = width // 8
    text = f"""pub #effects(external) #terminates
Result<usize,Failure> {name}(slice_mut<u8> buf, usize pos, u{width} word) {{
    if(pos>buf.len){{return Err(Failure.InvalidOffset);}}
    if(buf.len-pos<{n}){{return Err(Failure.Truncated);}}
"""
    for i in range(n):
        at = f"pos+{i}" if i else "pos"
        divisor = 256**(i if order == "little" else n-1-i)
        term = f"(word/{divisor})" if divisor > 1 else "word"
        text += f"    buf[{at}]=cast<u8>({term}%256);\n"
    return text + f"    return Ok(pos+{n});\n}}\n"


BASE = HEADER+writer()
PROBE = """
i32 probe(){
    u8[4] data=[0,0,0,0];
    match(encode(view_mut(data,0,4),0,16909060)){
        Ok(next)=>{return cast<i32>(data[0]);}
        Err(code)=>{return -1;}
    }
}
i32 main(){return probe();}
"""


def report(*args, status=0):
    data = json.loads(run(*args,"--json",status=status,env=ISOLATED))
    assert data["ok"] == (status==0), data
    if not status:
        assert data["rule"] == "byte-write-v1" and data["checked"] == GOALS
        assert data["scope"] == "typed-ast" and data["profile"] == "checked-slice-v1"
        assert not data["signed"] and not data["whole_program"] and not data["native_code"]
        assert {"exclusive-slice-usize-v1","typed-byte-store-v1","nonnegative-linear-v1",
                "natural-division-v1","euclidean-remainder-v1",
                "integer-total-order-v1"} <= set(data["trusted"])
    else:
        assert not data.get("checked") and "byteOrder" not in data and "errorType" not in data
    return data


def issue(status=0, cache=None, name="encode"):
    option = [] if cache is None else ["--proof-cache",cache]
    return report("prove",src,"--certify",name,"-o",proof,*option,status=status)


def replay(status=0):
    return report("replay-proof",src,"encode",proof,status=status)


def standard():
    args = []
    cache = folder/"library"
    for repeat in (False,True):
        for name,width,order in WRITERS:
            dest = folder/name
            d = report("prove",IO,"--strict","--certify",name,"-o",dest,"--proof-cache",cache)
            assert d["width"] == width and d["byteOrder"] == order
            assert d["cacheHit"] == repeat and d["errorType"] == "std.io.ByteError", d
            assert report("replay-proof",IO,name,dest)["byteOrder"] == order
            assert dest.read_text().count("\nwrt ") == 13+4*(width//8)
            if not repeat:
                args.extend(["--require-cert",name,dest])
    run("check",IO,*args)
    for other in ("read_u16_le","write_u16_be"):
        assert report("replay-proof",IO,other,folder/"write_u16_le",status=1)["certificate"] == "rejected"
    for width,order,left,right in product((16,32),("little","big"),(0,1),(0,1)):
        text = HEADER + writer(width,order)
        if left:
            text = text.replace("pos>buf.len","buf.len<pos")
        if right:
            text = text.replace(f"buf.len-pos<{width//8}",f"{width//8}>buf.len-pos")
        src.write_text(text)
        d = issue()
        assert d == replay() and d["width"] == width and d["byteOrder"] == order
        assert d["errorType"] == "words.Failure"


def oracle():
    # Check the complete backing object with two sentinels outside the
    # view, including a zero-length slice and every short remainder.
    text = [HEADER]
    calls, args = [], []
    for name,width,order in WRITERS:
        text.append(writer(width,order,name))
        text.append(f"""
void test_{name}(usize size,usize pos,u{width} word,u8[8] expect,usize end,Failure error){{
    u8[8] raw=[21,22,23,24,25,26,27,28];
    match({name}(view_mut(raw,1,size+1),pos,word)){{
        Ok(next)=>{{#check(next==end && end!=0);}}
        Err(code)=>{{#check(end==0 && code==error);}}
    }}
    usize i=0;
    while(i<8){{#check(raw[i]==expect[i]); i=i+1;}}
}}
""")
        n, top = width//8, 2**width-1
        cases = [(6,pos,top) for pos in (*range(8),2**64-1)]
        cases.extend((size,0,0) for size in range(n+1))
        cases.extend((6,1,word) for word in (0,1,255,256,0xFE800135 & top,top>>1))
        for size,pos,word in cases:
            image = list(range(21,29))
            error = "InvalidOffset" if pos > size else "Truncated"
            end = 0
            if pos+n <= size:
                end = pos+n
                image[pos+1:end+1] = word.to_bytes(n,order)
            calls.append(f"test_{name}({size},{pos},{word},{image},{end},Failure.{error});")
    src.write_text("\n".join(text+["i32 main(){",*calls,"return 0;}"]))
    for name,_,_ in WRITERS:
        issue(name=name)
        dest = folder/(name+".cert")
        dest.write_bytes(proof.read_bytes())
        args.extend(["--require-cert",name,dest])
    run("run",src,*args)
    for level in ("0","2"):
        run("build",src,*args,"--opt",level,"-o",folder/"test")
        subprocess.run([folder/"test"],check=True,timeout=10)
    return len(calls)


def mutations():
    src.write_text(BASE)
    issue()
    original = proof.read_text()
    header, *rows = original.rstrip("\n").split("\nwrt ")
    assert len(rows) == 29

    def reject(text):
        assert text != original
        proof.write_text(text)
        assert replay(1)["certificate"] == "rejected"

    def assemble(head, evidence):
        return "\nwrt ".join([head,*evidence])+"\n"

    # Some rows are repeated with different roles. Change one occurrence at a time.
    for i,row in enumerate(rows):
        reject(assemble(header,rows[:i]+rows[i+1:]))
        for j in range(4):
            fields = row.split()
            fields[j] = str(int(fields[j])+1)
            reject(assemble(header,rows[:i]+[" ".join(fields)]+rows[i+1:]))
        if i:
            reject(assemble(header,rows[:i-1]+[row,rows[i-1]]+rows[i+1:]))
    reject(assemble(header,rows+rows[-1:]))
    for old,new in (
        ("slice_mut","slice"), ("usize64","u64"), ("u32","u16"), ("words.Failure","other.Failure"),
        ("signature 521 2 2","signature 521 0 0"), ("Truncated=1","Truncated=2"),
        ("Err(Truncated)","Ok(0)"), ("little-endian","big-endian"),
        ("no-writes-on-error","unchecked"), ("offset+4) only","offset+3) only"),
        ("typed-byte-store-v1","typed-byte-store-v2"), ("wrt 0 ","wrt 00 "),
        ("wrt 1 ","wrt 2147483648 "), ("wrt 4 1 3 0","wrt 4 1 99 0"),
    ):
        reject(original.replace(old,new,1))
    # Change both the actual source and its goal. Even matching artifacts
    # and compensating edited evidence must not certify a false statement.
    for old,new,before,after,edits in (
        ("pos>buf.len","pos>=buf.len","offset>len","offset>=len",{1:"0 1 1 0"}),
        ("pos<4","pos<=4","offset<4","offset<=4",{4:"1 1 1 1"}),
        ("pos<4","pos<3","offset<4","offset<3",{}),
        ("Failure.InvalidOffset","Failure.Truncated","Err(InvalidOffset)","Err(Truncated)",{2:"0 2 1 1"}),
        ("Failure.Truncated","Failure.InvalidOffset","Err(Truncated)","Err(InvalidOffset)",{3:"1 0 1 0"}),
        ("pos+1","pos+0","offset+1","offset+0",{9:"4 1 3 3",25:"1 2 2 8"}),
        ("pos+3","pos+4","offset+3","offset+4",{}),
        ("pos+3","pos+2147483647","offset+3","offset+2147483647",{}),
        ("word/256","word/0","value/256","value/0",{18:"1 1 0 255"}),
        ("word/256","word/1","value/256","value/1",{18:"1 0 1 255"}),
        ("word/65536","word/256","value/65536","value/256",{19:"2 1 256 255"}),
        ("word/65536","word/2147483647","value/65536","value/2147483647",{19:"2 2 2147483647 255"}),
        ("word%256","word%0","value%256","value%0",{}),
        ("word%256","word%257","value%256","value%257",{17:"0 0 1 256"}),
        ("word%256","word%255","value%256","value%255",{17:"0 0 1 254"}),
        ("pos+4","pos+3","return Ok(offset+4)","return Ok(offset+3)",{15:"4 1 3 1"}),
        ("pos+4","pos+5","return Ok(offset+4)","return Ok(offset+5)",{}),
    ):
        assert old in BASE and before in header
        src.write_text(BASE.replace(old,new,1))
        reject(assemble(header.replace(before,after,1),[edits.get(i,row) for i,row in enumerate(rows)]))
    proof.write_text(original)
    for old,new in (
        ("#terminates",""), ("u32 word)","u32 word, usize more)"),
        ("u32 word) {","u32 word) #requires(false) {"),
        ("InvalidOffset,Truncated","Truncated,InvalidOffset"),
        ("InvalidOffset,Truncated","InvalidOffset,Truncated,Other"),
        ("Truncated","Short"), ("pos>buf.len","pos>pos"),
        ("buf.len-pos","pos-buf.len"), ("buf.len-pos","buf.len"),
        ("if(pos>","buf[0]=0; if(pos>"), ("return Err(Failure.Truncated);","return Ok(0);"),
        ("return Err(Failure.InvalidOffset);","buf[0]=0;return Err(Failure.InvalidOffset);"),
        ("return Err(Failure.Truncated);","buf[0]=0;return Err(Failure.Truncated);"),
        ("pos+1","pos+2147483648"), ("pos+2","pos+1+1"),
        ("buf[pos]","buf[0]"), ("buf[pos]","word=0;buf[pos]"),
        ("word%256","0"), ("word/256","word+256"), ("word/256","word/word"),
        ("return Ok","buf[pos]=0;return Ok"), ("return Ok","buf[0]=0;return Ok"),
        ("Ok(pos+4)","Err(Failure.InvalidOffset)"), ("Ok(pos+4)","Ok(pos)"),
    ):
        assert old in BASE, old
        src.write_text(BASE.replace(old,new))
        data = replay(1)
        assert data.get("certificate") == "unsupported", (old,new,data)
    # Safe but wrong transformations still meet #terminates.
    for old,new in (("word/256","word/65536"),("pos+4","pos+3"),("pos+1","pos+0"),
                    ("word%256","word%255"),("pos<4","pos<=4")):
        src.write_text(BASE.replace(old,new))
        assert issue(1)["certificate"] == "rejected"
        assert proof.read_text() == original


def cache_and_constructor():
    cache = folder/"cache"
    src.write_text(BASE)
    assert not issue(cache=cache)["cacheHit"]
    old = proof.read_bytes()
    src.write_text("// shifted\n"+BASE.replace("buf","payload"))
    assert issue(cache=cache)["cacheHit"] and proof.read_bytes() == old
    src.write_text(BASE+writer(name="another"))
    assert issue(cache=cache,name="another")["cacheHit"]
    slot, = cache.iterdir()
    slot.write_bytes(slot.read_bytes().replace(b"wrt 5 6 0 14",b"wrt 5 6 1 14"))
    assert not issue(cache=cache)["cacheHit"] and proof.read_bytes() == old
    for text in (HEADER+writer(order="big"), HEADER+writer(16), BASE.replace("Failure","Other"),
                 BASE.replace("word%256","(word/1)%256")):
        src.write_text(text)
        assert replay(1)["certificate"] == "rejected"
        assert not issue(cache=cache)["cacheHit"] and issue(cache=cache)["cacheHit"]
    # The nominal type remains bound even with identical enum members.
    for module in ("first","second"):
        (folder/(module+".c100")).write_text(f"module {module};\n"+ENUM)
        src.write_text(f"module words; import {module};\n"+writer().replace("Failure",module+".Failure"))
        assert replay(1)["certificate"] == "rejected"
        data = issue(cache=cache)
        assert not data["cacheHit"] and data["errorType"] == module+".Failure"
    driver, tools = folder/"install/build/c100", folder/"install/tools"
    driver.parent.mkdir(parents=True)
    tools.mkdir()
    shutil.copy2(CC,driver)
    shutil.copy2(ROOT/"tools/cert.c100",tools/"cert.c100")
    maker = (ROOT/"tools/derive.c100").read_text()
    (tools/"derive.c100").write_text(maker.replace("io_offer(j,j,low,255)","io_offer(j,j,1,255)"))
    old = proof.read_bytes()
    bad = subprocess.run([driver,"prove",src,"--certify","encode","-o",proof,"--json"],
                         capture_output=True,env=ISOLATED,timeout=10)
    assert bad.returncode == 1 and json.loads(bad.stdout)["certificate"] == "rejected"
    assert proof.read_bytes() == old
    (tools/"derive.c100").unlink()
    subprocess.run([driver,"replay-proof",src,"encode",proof],check=True,env=ISOLATED,timeout=10,
                   capture_output=True)


def live(native):
    src.write_text(BASE+PROBE)
    assert issue()["byteOrder"] == "little"
    with start("live",src,"--require-cert","encode",proof,*(["--native"] if native else [])) as (p,read):
        assert read()["activeCertificate"]["function"] == "encode"
        assert read("call probe")["value"] == 4
        src.write_text(HEADER+writer(order="big")+PROBE)
        assert read("reload 1")["error"] == REJECTED
        assert read("prepare 1")["proofJob"]["ticket"] == 1
        assert issue()["byteOrder"] == "big"
        wait(read,1,"rejected")
        assert read("commit 1")["error"] == REJECTED
        assert read("call probe")["value"] == 4
        assert read("reload 1")["activeCertificate"]["revision"] == 2
        assert read("call probe")["value"] == 1
        quit_session(p)


with tempfile.TemporaryDirectory(prefix="typed writers ") as tmp:
    folder = Path(tmp)
    src, proof = folder/"words.c100", folder/"words.cert"
    standard()
    count = oracle()
    mutations()
    cache_and_constructor()
    live(False)
    live(True)
print(f"Byte writer replay passed 4 std.io functions, {count} offset cases, forged rows and live edits")
