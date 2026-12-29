"""Check coverage against the index and independent per-function operations."""
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
CC=Path(sys.argv[1] if len(sys.argv)>1 else ROOT/'build/c100').resolve()
FLAG='--certificate-coverage'


def request(*args,status=0,cc=CC):
    p=subprocess.run([cc,*args],env=dict(os.environ,PATH=''),cwd=ROOT,
                     capture_output=True,timeout=30)
    assert p.returncode==status,(args,p.returncode,p.stderr[:240],p.stdout[:240])
    if not p.stdout:
        assert status==2
        return None
    data=json.loads(p.stdout)
    assert data['ok']==(status==0),data
    return data


def report(src,*args,**opts):
    data=request('prove',src,FLAG,'--json',*args,**opts)
    assert data['schema']==1 and data['scope']=='root-source-functions'
    assert not data['whole_program'] and not data['native_code']
    rows=data['functions']
    counts=Counter(r['certificate'] for r in rows)
    assert data['summary']==dict(total=len(rows),checked=counts['checked'],
                                 unsupported=counts['unsupported'],rejected=counts['rejected'],
                                 failed=counts['tool failure'])
    last=0
    for row in rows:
        assert row['start']>=last and row['end']>row['start']
        last=row['end']
        assert row['ok']==bool(row['checked'])==(row['certificate']=='checked')
        assert not row['native_code'] and not row['whole_program']
    return rows


def libraries(tmp):
    proof=tmp/'standalone.cert'
    checked=total=0
    sources=sorted((ROOT/'std').glob('*.c100'))
    assert len(sources)==26 and ROOT/'std/real.c100' in sources
    for src in sources:
        rows=report(src)
        if src.name=='real.c100':
            assert [(r['function'],r['certificate']) for r in rows]==[('sqrt','unsupported')]
        idx=request('index',src)
        names=[r['name'] for r in idx['symbols'] if r['kind']=='function'
               and r['declaration'] and r['file']==str(src)]
        assert [r['function'] for r in rows]==names,(src,names)
        for row in rows:
            total+=1
            name=row['function']
            proof.unlink(missing_ok=True)
            single=request('prove',src,'--json','--certify',name,'-o',proof,status=int(not row['ok']))
            if row['ok']:
                checked+=1
                assert row==single==request('replay-proof',src,name,proof,'--json')
            else:
                assert row['certificate']=='unsupported' and not proof.exists()
                assert {k:v for k,v in row.items() if k not in ('start','end')}==single
    assert (total,checked)==(209,42),(total,checked)
    print(f'Coverage matched {total} library declarations and {checked} independent replays')


def size_limits(tmp):
    # Use the largest dependency count, sharing a chain between eight
    # call sites. Fill the last byte of the root bundle without changing
    # the executable predicate. The lemma cache erases only root names.
    helpers=["module helpers;", "pub bool f0(u8 x){return x==255;}"]
    helpers.extend(f"pub bool f{i}(u8 x){{return f{i-1}(x);}}" for i in range(1,15))
    (tmp/"helpers.c100").write_text("\n".join(helpers))
    txt=" || ".join(f"helpers.f{i}(x)" for i in range(7,15))
    src=tmp/"caps.c100"
    path=tmp/"caps.cert"
    cache=tmp/"caps-cache"

    def subject(name):
        return f"bool {name}(u8 x){{return {txt};}}\n"

    def issue(name,status):
        return request("prove",src,"--json","--certify",name,"-o",path,
                       "--proof-cache",cache,status=status)

    head="module caps;import helpers;\n"
    src.write_text(head+subject("root"))
    assert issue("root",0)["acceptedBytes"]==[255]
    limit=8192
    fits="root"+"x"*(limit-path.stat().st_size)
    overflow=fits+"x"
    huge="p"*limit
    src.write_text(head+subject(fits)+subject(overflow)+subject(huge)+
                   "bool tail(u8 x){return x<2;}\n")
    good=issue(fits,0)
    assert good["acceptedBytes"]==[255] and good["lemmas"]==16
    saved=path.read_bytes()
    assert len(saved)==limit
    assert request("replay-proof",src,fits,path,"--json")["acceptedBytes"]==[255]
    # One extra byte exceeds the row encoding budget. The larger name
    # exceeds the header budget even before any rows have been replayed.
    for name in (overflow,huge):
        bad=issue(name,2)
        assert bad["failure"]=="artifact-size-limit" and bad["limitBytes"]==limit
        assert not bad["checked"] and not bad["cacheHit"] and "acceptedBytes" not in bad
        assert path.read_bytes()==saved
    first,large,larger,tail=report(src,status=2)
    assert first["acceptedBytes"]==[255]
    for row in (large,larger):
        assert row["certificate"]=="tool failure" and not row["checked"]
        assert row["failure"]=="artifact-size-limit" and row["limitBytes"]==limit
    assert tail["acceptedBytes"]==[0,1] and tail["certificate"]=="checked"
    assert request("prove",src,"--json","--certify","tail","-o",path)==tail


def failures(tmp):
    src=tmp/'mixed.c100'
    (tmp/'dep.c100').write_text('module dep; pub i32 f(){return 0;}')
    body="""module mixed;
import dep;
i32 lo(i32 x,i32 a,i32 b) #requires(a<=b)#ensures(a<=result && result<=b){
if(x<a){return x;} if(x>b){return b;}return x;}
T identity<T>(T x){return x;}
i32 use(){return identity::<i32>(dep.f());}
u32 mid(u32 a,u32 b)#requires(a<=b)#ensures(a<=result&&result<=b){return a+(b-a)/2;}
"""
    src.write_text(body)
    rows=report(src,status=1)
    assert [r['function'] for r in rows]==['lo','identity','use','mid']
    assert [r['certificate'] for r in rows]==['rejected','unsupported','unsupported','checked']
    # Unavailable independent tools cannot confer any successful claims.
    driver=tmp/'bin/c100'
    driver.parent.mkdir()
    shutil.copy2(CC,driver)
    assert [r['certificate'] for r in report(src,status=2,cc=driver)]==[
        'tool failure','unsupported','unsupported','tool failure']
    prefix='// shifted ⛱\n'
    src.write_text(prefix+body)
    for row,old in zip(report(src,status=1),rows):
        for k in ('start','end'):
            assert row[k]==old[k]+len(prefix.encode())
    src.write_text('module mixed;')
    assert not report(src)
    src.write_text('module mixed; i32 run(){#prove(false);return 0;}')
    bad=request('prove',src,FLAG,'--json',status=1)
    assert bad['diagnostics'] and 'functions' not in bad
    src.write_text(body.replace('return x;} if','return a;} if'))
    assert report(src)[0]['ok']
    lock=tmp/'modules.lock'
    subprocess.run([CC,'lock',src,'-o',lock],check=True,capture_output=True)
    assert report(src,'--locked',lock)==report(src)
    src.write_text(prefix+src.read_text())
    assert report(src,'--locked',lock)==report(src)  # the root remains editable
    (tmp/'dep.c100').write_text('module dep; pub i32 f(){return 1;}')
    assert 'functions' not in request('prove',src,FLAG,'--json','--locked',lock,status=1)
    out=tmp/'unchanged'
    out.write_bytes(b'ok')
    for args in [(),('--json',FLAG),('--json','--certify','mid','-o',out),
                 ('--json','-o',out),('--json','--proof-cache',tmp),
                 ('--json','--timeout','1'),('--json','--exhaustive','mid')]:
        assert request('prove',src,FLAG,*args,status=2) is None
    assert out.read_bytes()==b'ok'


with tempfile.TemporaryDirectory(prefix='certificate inventory ') as folder:
    temp=Path(folder)
    failures(temp)
    size_limits(temp)
    libraries(temp)
