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
    for src in sorted((ROOT/'std').glob('*.c100')):
        rows=report(src)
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
    assert (total,checked)==(138,17),(total,checked)
    print(f'Coverage matched {total} library declarations and {checked} independent replays')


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
    libraries(temp)
