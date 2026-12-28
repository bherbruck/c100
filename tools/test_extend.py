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


def generic_growth(tmp,native,library=None):
    src=tmp/'generic.c100'
    (tmp/'maths.c100').write_text('module maths; pub T id<T>(T x){return x;}')
    original="""module root;
import maths;
T bump<T>(T x){return x+1;}
i32 leaf(){return bump::<i32>(41);}
i32 entry(){return maths.id::<i32>(leaf());}
u8 tiny(u8 n){return bump::<u8>(n);}
"""
    src.write_text(original)
    helper='i32 extra(){return bump::<i32>(20);}\n'
    with start(src,native,library=library) as q:
        entry=q('handle entry')['handle']
        tiny=q('handle tiny')['handle']

        def publish(rev,text,ids):
            src.write_text(text)
            result=q(f'reload {rev}')
            assert result['ok'] and result['revision']==rev+1,result
            assert q('handle entry')['handle']==entry and q('handle tiny')['handle']==tiny
            if native:
                assert result['native_emitted']==len(ids),result
                if not library and ids:
                    assert json.loads((tmp/'calls').read_text().splitlines()[-1])==ids
            for slot in [4,5,6]:
                assert not q(f'call @{slot} 1')['ok']

        added=original.replace('i32 leaf',helper+'i32 leaf')
        publish(1,added,[7])
        extra=q('handle extra')['handle']
        assert extra=='@7' and q('call '+extra)['value']==21
        assert q('call '+entry)['value']==42
        # The helper calls an already discovered instance of the same
        # template. A second insertion changes an existing caller as well.
        changed=added.replace(helper,'i32 earlier(){return 3;}\n'+helper)
        changed=changed.replace('bump::<i32>(41)','earlier()+extra()')
        publish(2,changed,[1,8])
        assert q('call '+entry)['value']==24 and q('call '+tiny+' 2')['value']==3
        for bad in (changed+'T newer<T>(T n){return n;}',
                    changed+'u32 more(){return bump::<u32>(2);}',
                    changed.replace('i32 earlier','u8 reorder(){return bump::<u8>(0);} i32 earlier'),
                    changed.replace('bump::<u8>(n)','n'),
                    changed.replace('bump<T>(T x)','bump<T>(T x) #requires(x>0)')):
            src.write_text(bad)
            rejected=q('reload 3')
            assert not rejected['ok'] and 'restart' in rejected['error'],rejected
            assert q('call '+entry)['value']==24 and q('call '+extra)['value']==21
        updated=changed.replace('x+1','x+2')
        publish(3,updated,[4,5])
        assert q('call '+entry)['value']==25 and q('call '+extra)['value']==22
        shifted='// shifted λ\n'+updated
        publish(4,shifted,[])
        trap=q('call '+tiny+' 254')
        assert trap['trap']=='T0001' and trap['start']==shifted.encode().index(b'x+2'),trap


def task_growth(tmp,native,library=None):
    src=tmp/'tasks.c100'
    old="""module tasks;
async i32 child(i32 n){await yield_now();return 84 / n;}
async i32 entry(){return await child(2);}
i32 sync(){return 42;}
"""
    inserted='async i32 extra(){await yield_now();return await child(3);}\n'
    added=old.replace('async i32 child',inserted+'async i32 child')
    src.write_text(old)
    with start(src,native,library=library) as q:
        entry=q('handle entry')['handle']
        sync=q('handle sync')['handle']
        def answer(handle=entry):
            assert q('start '+handle)['pending']
            return q('drain')

        def publish(rev,text,ids):
            src.write_text(text)
            log=tmp/'calls'
            if native and not library:
                log.write_text('')
            reply=q(f'reload {rev}')
            assert reply['ok'] and reply['revision']==rev+1,reply
            if native:
                assert reply['native_emitted']==len(ids),reply
                if not library:
                    assert [json.loads(row) for row in log.read_text().splitlines()]==([ids] if ids else [])
            assert q('handle entry')['handle']==entry and q('call '+sync)['value']==42
            return reply

        assert q('start '+entry)['pending'] and q('poll')['pending']
        src.write_text(added)
        assert q('reload 1')['error']=='busy'
        assert q('drain')['value']==42 and not q('handle extra')['ok']
        assert publish(1,added,[4])['reused']==3
        extra=q('handle extra')['handle']
        assert extra=='@4' and answer(extra)['value']==28 and answer()['value']==42
        changed=added.replace('async i32 extra','i32 divisor(){return 4;}\nasync i32 extra')
        changed=changed.replace('child(3)','child(divisor())').replace('child(2)','extra()')
        if native and not library:
            src.write_text(changed)
            (tmp/'failure').write_text('binding')
            assert q('reload 2')['error']=='native build failed'
            (tmp/'failure').write_text('')
            assert not q('handle divisor')['ok'] and answer()['value']==42
        publish(2,changed,[2,4,5])
        assert answer()['value']==21 and answer(extra)['value']==21
        assert not q('reload 2')['ok']
        for bad in (old,changed+'pub async i32 fresh(){return 1;}',
                    changed+'async i32 main(){return 1;}',
                    changed+'async i32 fresh(){return missing;}',
                    changed.replace('child(i32 n)','child(i32 n) #requires(n>0)')):
            src.write_text(bad)
            assert not q('reload 3')['ok'] and answer()['value']==21
        zero=changed.replace('return 4;', 'return 0;')
        publish(3,zero,[5])
        moved='// shifted 🕰\n'+zero
        publish(4,moved,[])
        for h in (entry,extra):
            trap=answer(h)
            off=moved.encode().index(b'84 / n')
            assert trap['trap']=='T0002' and (trap['start'],trap['end'])==(off,off+6),trap
        publish(5,changed,[5])
        assert answer()['value']==21
    # Adding the first task would change the program's runtime. Growing
    # the table within a task program still needs an explicit opt-in.
    for initial,text,extend in [(old,added,False),(SOURCE,SOURCE+'async i32 taskfn(){return 0;}',True)]:
        src.write_text(initial)
        with start(src,native,extend,library) as q:
            src.write_text(text)
            assert 'restart' in q('reload 1')['error']


def closure_growth(tmp,native,library=None):
    src=tmp/'closures.c100'
    original="""module closures;
type Fn=fn(i32)->i32;
type Ref=fn_ref(i32)->i32;
i32 base(i32 n){return n+1;}
Fn factory(bool pick){
    if(pick){return fn(i32 x)->i32{return base(x)+2;};}
    return base;
}
i32 apply(Ref f,i32 n){return f(n);}
i32 entry(i32 n){
    i32 a=3;
    i32 b=4;
    auto plus=fn[a,b](i32 x)->i32{return a*x+b;};
    return plus(n)+apply(borrow_fn(plus),n)+factory(true)(n);
}
"""
    helper="i32 helper(i32 n){return base(n)+5;}\n"
    added=original.replace('i32 base',helper+'i32 base')
    edit=added.replace('base(x)+2','helper(x)+2').replace('a*x+b','a*x-b')
    extra="i32 extra(i32 n){return helper(n)/n;}\n"
    more=edit.replace(helper,extra+helper)
    src.write_text(original)
    with start(src,native,library=library) as q:
        base=q('call factory false')['handle']
        anon=q('call factory true')['handle']
        entry=q('handle entry')['handle']
        assert (base,anon,entry)==('@1','@5','@4'),(base,anon,entry)
        def retain(delta,sign):
            assert q('call factory false')['handle']==base
            assert q('call factory true')['handle']==anon
            assert q('call '+base+' 7')['value']==8
            assert q('call '+anon+' 7')['value']==10+delta
            assert q('call '+entry+' 7')['value']==2*(21+sign*4)+10+delta
        def publish(rev,text,ids):
            src.write_text(text)
            reply=q(f'reload {rev}')
            assert reply['ok'] and reply['revision']==rev+1,reply
            if native:
                assert reply['native_emitted']==len(ids),reply
                if ids and not library:
                    assert json.loads((tmp/'calls').read_text().splitlines()[-1])==ids
        retain(0,1)
        publish(1,added,[7])
        assert q('handle helper')['handle']=='@7'
        retain(0,1)
        publish(2,edit,[5,6])
        retain(5,-1)
        if native and not library:
            src.write_text(more)
            (tmp/'failure').write_text('binding')
            assert q('reload 3')['error']=='native build failed'
            (tmp/'failure').write_text('')
            assert not q('handle extra')['ok']
            retain(5,-1)
        publish(3,more,[8])
        extra_id=q('handle extra')['handle']
        assert extra_id=='@8'
        assert q('call '+extra_id+' 2')['value']==4
        retain(5,-1)
        for bad in (original, more.replace('[a,b]','[b,a]'),
                    more.replace('plus','different'),more.replace('i32 a=3','u32 a=3').replace('a*x','cast<i32>(a)*x'),
                    more.replace('return fn(i32 x)->i32{return helper(x)+2;};','return base;'),
                    more+'i32 h(){auto v=fn()->i32{return 1;};return v();}',
                    more+'i32 h(){Fn v=base;return apply(borrow_fn(v),1);}',
                    more+'pub i32 nope(){return 1;}'):
            src.write_text(bad)
            assert q('reload 4')['error']=='incompatible interface, restart required',bad
            retain(5,-1)
        moved='/* shifted 🔧 */\n'+more
        publish(4,moved,[])
        trap=q('call '+extra_id+' 0')
        off=moved.encode().index(b'helper(n)/n')
        assert trap['trap']=='T0002' and (trap['start'],trap['end'])==(off,off+11),trap
        retain(5,-1)
    src.write_text(original)
    with start(src,native,False,library) as q:
        src.write_text(added)
        assert 'restart' in q('reload 1')['error']


def nested_growth(tmp,native,library=None):
    src=tmp/'nested.c100'
    old="""module nested;
type Fn=fn(i32)->i32;
Fn get(){
    return fn(i32 n)->i32{
        auto twice=fn[n]()->i32{return n+n;};
        return twice()+1;
    };
}
i32 choose(bool first){
    if(first){auto h=fn()->i32{return 42;};return h();}
    auto h=fn()->i32{return 41;};return h();
}
"""
    new=old.replace('Fn get','i32 step(i32 n){return n+2;}\nFn get')
    edit=new.replace('twice()+1','step(twice())')
    src.write_text(old)
    with start(src,native,library=library) as q:
        anon=q('call get')['handle']
        for rev,txt in enumerate([new,edit],1):
            src.write_text(txt)
            row=q(f'reload {rev}')
            assert row['ok'],row
            assert q('call get')['handle']==anon
            assert q('call '+anon+' 4')['value']==8+rev
            assert q('call choose true')['value']==42
        for bad in [edit.replace('twice','two'),edit.replace('return 41','return 40'),
                    edit.replace('fn[n]','fn[&n]')]:
            src.write_text(bad+'i32 extra(){return 0;}')
            row=q('reload 3')
            assert not row['ok'] and 'restart' in row['error'],row
            assert q('call '+anon+' 4')['value']==10
            assert q('call choose false')['value']==41
    # A thin binding needs a generated adapter with no lambda anchor.
    adapter="""module borrowed;
type Fn=fn(i32)->i32;
type Ref=fn_ref(i32)->i32;
i32 leaf(i32 x){return x+1;}
i32 invoke(Ref f){return f(41);}
i32 entry(){Fn f=leaf;return invoke(borrow_fn(f));}
"""
    src.write_text(adapter)
    with start(src,native,library=library) as q:
        src.write_text(adapter+'i32 extra(){return 0;}')
        assert 'restart' in q('reload 1')['error']
        assert q('call entry')['value']==42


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
            task_growth(tmp,native)
            generic_growth(tmp,native)
            closure_growth(tmp,native)
            nested_growth(tmp,native)
        certified(tmp)
        if len(sys.argv)>2:
            exercise(tmp,True,sys.argv[2])
            task_growth(tmp,True,sys.argv[2])
            generic_growth(tmp,True,sys.argv[2])
            closure_growth(tmp,True,sys.argv[2])
            nested_growth(tmp,True,sys.argv[2])
    print('Private helper growth, stable callbacks, imports, native selection and rollback passed')


if __name__=='__main__':
    main()
