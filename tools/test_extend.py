"""Live addition of private functions with stable handles and native rollback."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from test_patch import CC, WRAPPER

SOURCE = """module root;
import dep;
type Fn=fn(i32)->i32;
i32 leaf(i32 n){return n + 1;}
Fn saved(){return leaf;}
i32 forward(i32 n){return dep.inc(leaf(n));}
i32 invoke(){return forward(40);}
i32 divide(i32 n){return 100 / n;}
"""
HELPER = 'i32 helper(i32 n){return dep.inc(n);}\n'


@contextmanager
def start(src, native, extend=True, library=None, extra=()):
    args=[CC,'live',src,*extra]
    if extend:
        args.append('--extend')
    env=dict(os.environ)
    if native:
        args.append('--native')
        if library:
            args+=['--llvm-lib',library]
        else:
            wrapper=src.parent/'capture'
            wrapper.write_text(WRAPPER)
            wrapper.chmod(0o700)
            (src.parent/'failure').write_text('')
            (src.parent/'calls').write_text('')
            env.update(C100_CLANG=str(wrapper),REAL_CLANG=os.environ.get('C100_CLANG','clang'))
    with subprocess.Popen(args,env=env,text=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as child:
        def request(cmd=None):
            if cmd:
                print(cmd,file=child.stdin,flush=True)
            line=child.stdout.readline()
            assert line,(cmd,child.stderr.read()[:500])
            return json.loads(line)
        try:
            initial=request()
            assert initial['ok'] and initial['revision']==1, initial
            yield request
        finally:
            if child.poll() is None:
                print('quit',file=child.stdin,flush=True)
            assert child.wait(timeout=15)==0


def exercise(tmp,native,library=None):
    src=tmp/'root.c100'
    dep=tmp/'dep.c100'
    dep.write_text('module dep;pub i32 inc(i32 n){return n+1;}')
    src.write_text(SOURCE)
    with start(src,native,library=library) as q:
        def reload(rev,text,emitted=None):
            src.write_text(text)
            reply=q(f'reload {rev}')
            want=emitted is not None
            assert reply['ok']==want and reply['revision']==rev+int(want),reply
            if want and native:
                assert reply['native_emitted']==len(emitted),reply
                if not library and emitted:
                    assert json.loads((tmp/'calls').read_text().splitlines()[-1])==emitted
            return reply

        leaf=q('call saved')['handle']
        forward=q('handle forward')['handle']
        assert q('call invoke')['value']==42
        added=SOURCE.replace('i32 leaf',HELPER+'i32 leaf')
        assert reload(1,added,[7])['reused']>=4
        helper=q('handle helper')['handle']
        assert helper=='@7' and q('call saved')['handle']==leaf
        assert q('call invoke')['value']==42
        assert q('call '+helper+' 7')['value']==8
        assert q('call '+forward+' 7')['value']==9
        # Add another helper before every existing definition and change a
        # previous one. Prior numeric references to root and import must hold.
        changed=added.replace(HELPER,'i32 extra(i32 n){return n+2;}\n'+HELPER)
        changed=changed.replace('n + 1','extra(n)')
        if native and not library:
            (tmp/'failure').write_text('clang')
            assert 'native' in reload(2,changed)['error']
            (tmp/'failure').write_text('')
            assert q('call '+leaf+' 1')['value']==2 and not q('handle extra')['ok']
        reload(2,changed,[1,8])
        assert q('call '+leaf+' 1')['value']==3
        assert q('call '+forward+' 7')['value']==10
        assert q('call '+helper+' 6')['value']==7
        assert q('call invoke')['value']==43
        assert not q('reload 2')['ok']
        for bad in (added, changed.replace('n+2','n+missing'),
                    changed+'pub i32 fresh(){return 2;}',
                    changed.replace('divide(i32 n)','divide(i32 n) #requires(n>0)'),
                    changed+'i32 other(){auto cb=fn()->i32{return 2;};return cb();}',
                    changed+'i32 n(){return 0;}',changed+'const i32 fresh=1;'):
            reload(3,bad)
            assert q('call invoke')['value']==43 and q('call saved')['handle']==leaf
        # A byte-only change should need no backend and retain shifted trap spans.
        shifted='/* shifted */\n'+changed
        reload(3,shifted,[])
        trap=q('call divide 0')
        assert trap['trap']=='T0002' and trap['start']==shifted.index('100 / n')
        reload(4,shifted.replace('n+2','n+5'),[8])
        assert q('call invoke')['value']==46 and q('call '+leaf+' 1')['value']==6
        assert q('call '+helper+' 6')['value']==7
    src.write_text(SOURCE)
    with start(src,native,False,library) as q:
        src.write_text(added)
        assert 'restart' in q('reload 1')['error']


def certified(tmp):
    from test_live_certificate import BASE, issue
    src, proof=tmp/'cert.c100',tmp/'evidence'
    src.write_text(BASE)
    valid=issue(src,proof)
    with start(src,True,extra=('--require-cert','midpoint',proof)) as q:
        src.write_text(BASE.replace('i32 tick','i32 inserted(){return 42;} i32 tick'))
        proof.write_bytes(valid+b'!')
        assert q('reload 1')['error']=='certificate rejected'
        assert not q('handle inserted')['ok'] and q('call tick 0')['value']==1
        proof.write_bytes(valid)
        update=q('reload 1')
        assert update['ok'] and update['native_emitted']==1
        assert q('call inserted')['value']==42


def main():
    with tempfile.TemporaryDirectory(prefix='slot growth ') as folder:
        tmp=Path(folder)
        for native in (False,True):
            exercise(tmp,native)
        certified(tmp)
        if len(sys.argv)>2:
            exercise(tmp,True,sys.argv[2])
    print('Private helper growth, stable callbacks, imports, native selection and rollback passed')


if __name__=='__main__':
    main()
