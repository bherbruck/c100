"""Check exact campaign inputs, reducer order and isolation of the C100 planner."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("compiler", type=Path)
parser.add_argument("--before", type=Path)
args = parser.parse_args()
CC = args.compiler.resolve(strict=True)
OLD = args.before and args.before.resolve(strict=True)
MASK = (1 << 64)-1
TYPES = ('bool', 'u8', 'i8', 'u16', 'i16', 'u32', 'i32', 'u64', 'i64')


def invoke(*cmd, binary=CC, status=0):
    p = subprocess.run([binary, *cmd], cwd=work, capture_output=True, timeout=40,
                       env=dict(os.environ, PATH=''))
    assert p.returncode == status, (cmd, p.returncode, p.stderr[:400], p.stdout[:400])
    return p.stdout


def fuzz(*opts, status=0):
    cmd = ('fuzz', source, 'probe', *opts)
    output = invoke(*cmd, status=status)
    if OLD:
        assert output == invoke(*cmd, status=status, binary=OLD), cmd
    return json.loads(output)


def word(state):
    z = state & MASK
    z = ((z ^ (z >> 30))*0xbf58476d1ce4e5b9) & MASK
    z = ((z ^ (z >> 27))*0x94d049bb133111eb) & MASK
    return z ^ (z >> 31)


def target(typ, body):
    source.write_text(f'module corpus; #pure void probe({typ} x) {{ {body} }}')


with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    source = work/'probe.c100'
    invoke('prove', ROOT/'std/fuzz.c100', '--strict')
    invoke('run', ROOT/'examples/fuzz.c100')
    for typ in TYPES:
        signed = typ.startswith('i')
        width = 1 if typ == 'bool' else int(typ[1:])
        hi = (1 << (width-int(signed)))-1
        values = (0, hi, -hi-1 if signed else 1, hi-1, 1, -1 if signed else hi, hi//2+1)
        for n in dict.fromkeys(values):
            lit = str(bool(n)).lower() if typ == 'bool' else n
            target(typ, f'#check(x != {lit});')
            r = fuzz('--runs', '49', status=1)
            assert r['accepted'] == values.index(n)+1 and r['witness']['args']==[n], (typ, n, r)
            assert not r['reductions']
    # Odd trials mutate the first coverage sample. Even trials draw an entire word.
    for seed in (0, 1, MASK):
        for trial in (49, 50, 304, 305, 306, 1023):
            offset = (trial-49)//2*4 + (3 if trial%2 else 4)
            x = word(seed + offset*0x9e3779b97f4a7c15)
            if trial%2:
                t = next(t for t in range(49, trial+1, 2)
                         if word(seed+((t-49)*2+3)*0x9e3779b97f4a7c15)%64 == x%64)
                x = 1 << (x%64)
                if x in (1, 1<<63):
                    continue
            else:
                t = trial
            target('u64', f'if (x == {x}) {{ #check(false); }}')
            r = fuzz('--runs', '1024', '--seed', str(seed), status=1)
            assert r['accepted'] == t+1 and r['witness']['args']==[x], (seed, t, r)
    target('i64', '#check(x < 12345);')
    r = fuzz('--runs', '2', status=1)
    assert r['witness']['args']==[12345] and r['reductions']==63-bin(12345).count('1')
    source.write_text('module corpus; #pure void probe() {}')
    assert fuzz('--runs', '517')['accepted']==517
    source.write_text('module corpus; #pure void probe(' +
                      ','.join(f'{TYPES[i%len(TYPES)]} x{i}' for i in range(32)) + ') {}')
    assert fuzz('--runs','517')['accepted']==517
    # A broken coordinator cannot publish a successful report or create
    # a partial witness. Replay needs no campaign.
    install = work/'install'
    for sub in ('build','std','tools'):
        (install/sub).mkdir(parents=True)
    driver = shutil.copy2(CC, install/'build/c100')
    shutil.copy2(ROOT/'std/fuzz.c100', install/'std')
    tool = install/'tools/fuzz.c100'
    original = (ROOT/'tools/fuzz.c100').read_text()
    target('u32', '#check(false);')
    witness = work/'witness'
    cmd = ('fuzz',source,'probe','--save',witness)
    for body in ('return 0;', 'return io_batch(3,3,257);', 'return io_reduce(0,64);',
                 'return io_edge(0,0,0,0,1);', 'return io_edge(0,65536,0,0,0);',
                 'auto ran=io_batch(3,3,1); #check(false); return 0;'):
        tool.write_text(original.split('i32 main()')[0]+'i32 main(){'+body+'}')
        assert not invoke(*cmd,binary=driver,status=2) and not witness.exists()
    tool.write_text(original)
    invoke(*cmd,binary=driver,status=1)
    tool.unlink()
    assert json.loads(invoke('replay',source,witness,binary=driver))['reproduced']
print('Scalar edge cases, random and mutated trials, reduction, planner isolation and replay passed')
