"""Grow the real compiler's live function table, checking every saved handle."""
import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
from time import perf_counter_ns

from seed import expect, receive, send
from edits import ROOT


def measure(cc, source, samples, warmup, native, library):
    marker = 'i32 digit(i32 c) {'
    left, right = source.split(marker)
    original, rest = right.split('\n}', 1)
    assert '48 <= c' in original
    helpers = ''
    images = 1
    records = []
    with tempfile.TemporaryDirectory() as folder:
        src = Path(folder)/'seed.c100'
        src.write_text(source)
        cmd = [cc, 'live', src, '--extend']
        if native:
            cmd.append('--native')
            if library:
                cmd += ['--llvm-lib', library]
        start = perf_counter_ns()
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
            try:
                first = receive(child)
                expect(first, ok=True, revision=1)
                total = first['semantic_checked']
                send(child, 'handle digit')
                handle = receive(child)['handle']
                send(child, 'call '+handle+' 48')
                expect(receive(child), value=1, revision=1)
                cold = (perf_counter_ns()-start)/1e6
                for rev in range(1, samples+warmup+1):
                    helper = f'accept_digit_{rev}'
                    body = original.replace('48 <= c', f'{48+rev%2} <= c')
                    helpers += 'i32 '+helper+'(i32 c) {'+body+'\n}\n'
                    new = (left+helpers+marker+' return '+helper+'(c);\n}'+rest).encode()
                    staged = src.with_suffix('.next')
                    start = perf_counter_ns()
                    staged.write_bytes(new)
                    os.replace(staged,src)
                    send(child, f'reload {rev}')
                    update = receive(child)
                    ready = perf_counter_ns()
                    send(child, 'call '+handle+' 48')
                    called = receive(child)
                    done = perf_counter_ns()
                    expect(update, ok=True, revision=rev+1, semantic_checked=2,
                           semantic_reused=total+rev-2, reused=total+rev-2)
                    expect(called, ok=True, revision=rev+1, value=1-rev%2)
                    if native:
                        # All preceding helpers remain live. At capacity we
                        # consolidate two prior images into the new one.
                        compact = images == 32
                        images = images - 1 if compact else images + 1
                        emitted = update['native_emitted']
                        if compact:
                            assert 4 <= emitted < total+rev, update
                        else:
                            assert emitted == 2, update
                        assert update['native_images'] == images, update
                        assert not update['native_full'] and update['native_compacted'] == emitted-2, update
                    records.append(dict(revision=rev+1, warmup=rev<=warmup,
                        publication_ms=(ready-start)/1e6, value_ms=(done-start)/1e6,
                        reused=update['reused'], emitted=update.get('native_emitted'),
                        images=update.get('native_images')))
                peak = next(int(row.split()[1]) for row in Path(f'/proc/{child.pid}/status')
                            .read_text().splitlines() if row.startswith('VmHWM:'))
            finally:
                if child.poll() is None:
                    send(child, 'quit')
                if child.wait(timeout=10):
                    raise RuntimeError(cmd)
    return dict(engine=first.get('native_backend','interpreter'), functions=total,
                initial_ms=cold, peak_kib=peak, records=records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=20)
    parser.add_argument('--warmup',type=int,default=3)
    parser.add_argument('--compiler',type=Path,default=ROOT/'build/c100')
    parser.add_argument('--llvm-lib')
    parser.add_argument('--json',type=Path)
    args = parser.parse_args()
    if not 1 <= args.samples <= 256 or not 0 <= args.warmup <= 64:
        parser.error('expected 1–256 samples and 0–64 warmups')
    source = (ROOT/'compiler/seed.c100').read_text()
    results = [measure(args.compiler,source,args.samples,args.warmup,native,args.llvm_lib)
               for native in (False,True)]
    if args.json:
        args.json.write_text(json.dumps(results,indent=2)+'\n')
    print('| Engine | Cold ms | Publish ms | First value ms | Peak KiB | Consolidations |')
    print('| --- | ---: | ---: | ---: | ---: | ---: |')
    for row in results:
        values = row['records'][args.warmup:]

        def stats(field):
            times = sorted(r[field] for r in values)
            return f'{times[(len(times)-1)//2]:.3f} / {times[math.ceil(.95*len(times))-1]:.3f}'

        merges = sum((r['emitted'] or 0)>2 for r in values)
        print('|',row['engine'],f"| {row['initial_ms']:.3f} |",stats('publication_ms'),
              '|',stats('value_ms'),'|',row['peak_kib'],'|',merges,'|')


if __name__=='__main__':
    main()
