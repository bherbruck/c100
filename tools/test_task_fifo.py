"""Check a Cartesian product of sleeps, cancellation and join orders using a separate FIFO model."""
from collections import deque
from itertools import product
import json
from pathlib import Path
import subprocess
import tempfile


# Each batch starts when the prior batch has drained. All three timers
# are issued at its start, in parent, left, right order. Zero always yields.
def model(data):
    trace = []
    clock = reads = cancels = left = right = 0
    cases = product(range(2), range(4), range(4), range(4), range(4))
    for index, (reverse, mask, parent, b, a) in enumerate(cases):
        ids = (1, 2*index+2, 2*index+3)
        ready = deque()
        sleeping = {}
        cancelled = set()
        answers = {}
        waiting = [2, 1] if reverse else [1, 2]
        blocked = False

        def record(task, event):
            trace.append((ids[task], event, clock, reads, cancels))
        def pause(task, delay):
            if delay:
                sleeping[task] = clock + delay
            else:
                ready.append((task, 'wake'))
            record(task, 'sleep' if delay else 'yield')
        ready.extend([(1, 'start'), (2, 'start')])
        pause(0, parent)
        while ready or sleeping:
            if not ready:
                clock = min(sleeping.values())
                for task in list(sleeping):
                    if sleeping[task] == clock:
                        del sleeping[task]
                        ready.append((task, 'wake'))
            task, action = ready.popleft()
            if task == 0:
                blocked = False
                if action == 'wake':
                    for child in [1,2]:
                        if mask & child and child not in answers:
                            cancels += 1
                            cancelled.add(child)
                            if child in sleeping:
                                del sleeping[child]
                                ready.append((child, 'wake'))
                while waiting and waiting[0] in answers:
                    waiting.pop(0)
                if waiting:
                    blocked = True
                    record(0, 'await')
                else:
                    assert not ready and not sleeping
            elif action == 'start':
                pause(task, a if task == 1 else b)
            elif action == 'wake':
                ready.append((task, 'read'))
                record(task, 'read')
            else:
                present = task not in cancelled and reads < len(data)
                answers[task] = data[reads]+1 if present else 0
                reads += int(present)
                record(task, 'complete')
                if blocked and waiting[0] == task:
                    blocked = False
                    ready.append((0, 'resume'))
        left += (index+1)*answers[1]
        right += (index+1)*answers[2]
    record(0, 'complete')
    return left, right, trace

body = """module tasks;
async i32 reader(u32 delay) {
    await sleep_ticks(delay);
    match(await read_byte()){
        Some(x)=>{#check(!cancelled()); return cast<i32>(x)+1;}
        None=>{return 0;}
    }
}
async i32 probe() {
    i32 i=0; i32 sum1=0; i32 sum2=0;
    while(i<512){
        scope {
            auto x=spawn reader(cast<u32>(i%4));
            auto y=spawn reader(cast<u32>((i/4)%4));
            await sleep_ticks(cast<u32>((i/16)%4));
            if((i/64)%2==1){request_cancel(x); request_cancel(x);}
            if((i/128)%2==1){request_cancel(y);}
            if(i<256){
                auto a=await x;
                auto b=await y;
                sum1=sum1+(i+1)*a; sum2=sum2+(i+1)*b;
            }else{
                auto b=await y;
                auto a=await x;
                sum1=sum1+(i+1)*a; sum2=sum2+(i+1)*b;
            }
        }
        i=i+1;
    }
    #check(sum1==LEFT && sum2==RIGHT);
    return 42;
}
"""

def run(src, data):
    left, right, expected = model(data)
    src.write_text(body.replace('LEFT',str(left)).replace('RIGHT',str(right)))
    args = [src,'--async','probe','--input-hex',data.hex()]
    result = json.loads(subprocess.check_output(['build/c100','run',*args,'--trace'], timeout=30))
    assert result['status']=='complete' and result['value']==42, list(result.items())[-3:]
    actual = [(e['task'], e['event'], e['clock'], e['read'], e['cancel']) for e in result['schedule']]
    assert len(actual)==len(expected), (len(actual),len(expected))
    for i, pair in enumerate(zip(actual,expected)):
        assert pair[0]==pair[1], (i, pair)
    exe = src.with_suffix('.exe')
    for cc in ('c100','stage1','stage2','stage3'):
        for opt in ('0','2'):
            subprocess.run([f'build/{cc}','build',*args,'--opt',opt,'-o',exe], check=True, timeout=60)
            proc = subprocess.run([exe], capture_output=True, timeout=15)
            assert (proc.returncode, proc.stdout, proc.stderr)==(42,b'',b''), (cc, opt, proc)
    return dict(bytes=len(data), scenarios=512, native=8, sums=[left, right],
                steps=len(actual), clock=actual[-1][2], consumed=actual[-1][3],
                cancellations=actual[-1][4])


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(dir='build') as folder:
        src = Path(folder) / 'tasks.c100'
        print(json.dumps([run(src, bytes((113*i+5) % 256 for i in range(n)))
                          for n in [1024, 277, 0]]))
