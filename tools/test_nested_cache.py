"""Exercise rebinding of nested inline values across discarded snapshots."""
from pathlib import Path
import tempfile
from test_semantic_cache import counts, session

SOURCE = """module nested;
enum Flag { Left, Right };
struct Cell { Flag flag; i32[2] digits; };
type Row = Cell[2];
struct Box { Row row; Option<Flag> hint; };
type Both = Result<Option<Row>,Option<Cell>>;
Cell make(i32 v){return Cell{flag:Flag.Right,digits:[v,2]};}
Both get(i32 v){
    if(v<0){return Err(Some(make(9)));}
    if(v==0){return Ok(None);}
    return Ok(Some([make(v),make(4)]));
}
Both forward(i32 v){auto item=get(v)?; return Ok(item);}
i32 read(slice<Cell> cells,usize index){return cells[index].digits[0];}
i32 answer(i32 v){
    match(forward(v)){
        Ok(opt)=>{
            match(opt){
                None=>{return 0;}
                Some(row)=>{
                    Box box=Box{row:row,hint:Some(Flag.Right)};
                    match(box.hint){
                        None=>{return -1;}
                        Some(flag)=>{
                            if(flag!=box.row[1].flag){return -2;}
                            return read(view(box.row,0,2),0)*10+box.row[1].digits[0];
                        }
                    }
                }
            }
        }
        Err(missing)=>{
            match(missing){
                Some(c)=>{return c.digits[0];}
                None=>{return -3;}
            }
        }
    }
}
i32 trap(){auto cells=[make(1),make(2)];return read(view(cells,0,2),2);}
i32 bump(){return 0;}
"""


def exercise(src, native):
    with session(src,SOURCE,7,native) as (query, reload):
        for i in range(6):
            candidate = '/* 🌐 */\n'*i + SOURCE.replace('make(4)', f'make({i+1})')
            counts(reload(i+1,candidate), 6, 1)
            for value, answer in ((4,41+i), (0,0), (-1,9)):
                response = query(f'call answer {value}')
                assert response['value']==answer, response
            trap = query('call trap')
            assert trap['trap']=='T0006', trap
            assert candidate.encode()[trap['start']:trap['end']]==b'cells[index]',trap
        for broken in (candidate.replace('Cell[2]', 'Cell[3]'),
                       candidate.replace('i32[2] digits','i32[1] digits'),
                       candidate.replace('make(i32 v)','make(bool v)'),
                       candidate+'i32 Some(i32 x){return x;}',
                       candidate.replace('Box box=', 'Box box2=')):
            assert not reload(7,broken)['ok']
            assert query('call answer 4')['value']==46
        counts(reload(7,candidate.replace('make(9)','make(8)')),6,1)
        assert query('call answer -1')['value']==8


# The 127-node type fits the walk. The 255-node type and a nested
# callback field must take the full path on every generation.
FALLBACK = """module fallback;
type A=i32;
type B=Result<A,A>;
type C=Result<B,B>;
type D=Result<C,C>;
type E=Result<D,D>;
type F=Result<E,E>;
type G=Result<F,F>;
type H=Result<G,G>;
H big(H x){ return x; }
G smaller(G x){return x;}
type Op=fn(i32)->i32;
struct Call { Op op; };
struct Table { Call[2] slots; };
Table keep(Table t){return t;}
i32 bump(){return 1;}
"""

with tempfile.TemporaryDirectory() as tmp:
    src = Path(tmp)/'nested.c100'
    exercise(src, False)
    exercise(src, True)
    with session(src, FALLBACK, 4) as (query, reload):
        for rev in range(1, 5):
            counts(reload(rev, FALLBACK.replace('return 1;', f'return {rev+1};')), 1, 3)
            assert query('call bump')['value']==rev+1
print('Nested arrays, tags, nominal fields and slice calls survived rebasing, rollback and trap checks')


def library_edits(src, native):
    dep = src.parent/'wire.c100'
    library = """module wire;
pub enum Reason { Absent, Other };
pub struct Header { i32[2] cells; };
pub struct Packet { Header head; };
pub Result<Packet[2], Reason> packets(){
    auto h=Header{cells:[3,7]};
    auto p=Packet{head:h};
    return Ok([p,p]);
}
"""
    source = """module app;
import wire;
Result<Option<wire.Packet[2]>,wire.Reason> forward(){
    auto p = wire.packets()?;
    return Ok(Some(p));
}
i32 answer() {
    match(forward()){
        Ok(item)=>{
            match(item){
                Some(row)=>{return row[1].head.cells[0];}
                None=>{return 0;}
            }
        }
        Err(error)=>{return -1;}
    }
}
"""
    dep.write_text(library)
    with session(src,source,3,native) as (query,reload):
        for rev in range(1,6):
            dep.write_text('/*shift*/'*rev+library.replace('[3,7]',f'[{rev+1},7]'))
            counts(reload(rev,source),2,1)
            assert query('call answer')['value']==rev+1
        dep.write_text(library.replace('i32[2] cells','i32[2] digits').replace('cells:[','digits:['))
        assert not reload(6,source)['ok']
        assert query('call answer')['value']==6
        dep.write_text(library)
        counts(reload(6,source),2,1)
        assert query('call answer')['value']==3


with tempfile.TemporaryDirectory() as tmp:
    for native in (False,True):
        library_edits(Path(tmp)/'app.c100',native)
print('Nested imported wrappers, old layout rejection and repair passed')
