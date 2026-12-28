"""Six transform kernels against direct optimized C. No timing assertions."""
import argparse
import ctypes as ct
import json
import math
import os
from pathlib import Path
import random
import re
from statistics import median
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / 'bench'
LABELS = ('fib28', 'sieve', 'insertion', 'sum', 'gcds', 'square')
CELLS = 262144


def meta(obj):
    def output(*args):
        return subprocess.check_output([*args, obj], text=True)
    undefined = output('nm', '-u')
    if undefined.strip():
        raise RuntimeError(undefined)
    # Count relocation targets, never the definition of c100_move.
    refs = re.findall(r'R_(?:X86_64_(?:PLT32|PC32)|AARCH64_(?:CALL26|JUMP26))\s+\S+\s+c100_move\b',
                      output('readelf', '-rW'))
    return dict(move_sites=len(refs), bytes=obj.stat().st_size,
                text=int(output('size').splitlines()[1].split()[0]))


def run(args, tmp):
    clang = os.environ.get('C100_CLANG', 'clang')
    compilers = dict(args.compiler)
    if not compilers:
        compilers = {'current': ROOT / 'build/c100'}
    if 'C' in compilers or len(compilers) < len(args.compiler):
        raise ValueError("Use distinct labels other than C")
    cpu = args.cpu if args.cpu is not None else min(os.sched_getaffinity(0))
    os.sched_setaffinity(0, {cpu})
    libraries = {}
    objects = {}
    for i, (label, cc) in enumerate(compilers.items()):
        obj = tmp / f'{i}.o'
        lib = tmp / f'{i}.so'
        subprocess.run([cc, 'build', HERE/'kernels.c100', '--freestanding', '--opt', '2',
                        '-o', obj], check=True)
        objects[label] = meta(obj)
        subprocess.run([clang, '-shared', obj, '-o', lib], check=True)
        fn = ct.CDLL(str(lib)).c100_transform
        fn.argtypes = [ct.c_void_p,ct.c_size_t]*3 + [ct.c_void_p]
        libraries[label] = fn
    lib = tmp / 'reference.so'
    subprocess.run([clang, '-O2', '-std=c99', '-shared', '-fPIC', HERE/'kernels.c',
                    '-o', lib], check=True)
    ref = ct.CDLL(str(lib)).reference
    ref.argtypes = [ct.c_void_p,ct.c_size_t]*2
    times, thread, expected = measure(libraries, ref, args.rounds, args.warmup, args.staging)
    labels = ['C', *libraries]
    print('CPU', cpu, 'objects', objects)
    print('Median microseconds', *labels)
    for name, row in times.items():
        print(name, *(f'{median(row[tag]):.3f}' for tag in labels), 'result', expected[name][0])
    if args.json:
        args.json.write_text(json.dumps(dict(cpu=cpu, staging=args.staging, rounds=args.rounds, warmup=args.warmup,
            clang=subprocess.check_output([clang, '--version'], text=True).splitlines()[0],
            objects=objects, times_us=times, thread_us=thread, results={k:v[0] for k,v in expected.items()}), indent=2)+'\n')


def measure(libraries, ref, rounds, warmup, staging=False):
    """Share the timed calls and validation with the direct ABI comparison."""
    scratch = (ct.c_uint64 * CELLS)()
    result = ct.c_int32()
    rng = random.Random(3100)
    inputs = [(bytes([0,28]), b''), (b'\1', b'\xa5'*100000),
              (b'\2', rng.randbytes(2048)), (b'\3'+rng.randbytes(100000), b''),
              (b'\4', b''), (b'\5'+rng.randbytes(96*96), b'')]
    if staging:
        # An unknown tag returns -1 after dispatch while the ABI still
        # stages and publishes the same number of input and output bytes.
        inputs = [(b'\xff' + data[1:], initial) for data, initial in inputs]
    labels = ['C', *libraries]
    times = {k: {tag: [] for tag in labels} for k in LABELS}
    thread = {k: {tag: [] for tag in labels} for k in LABELS}
    expected = {}
    for cycle in range(rounds + warmup):
        for idx in rng.sample(range(6), 6):
            name = LABELS[idx]
            src, initial = inputs[idx]
            buf = ct.create_string_buffer(src)
            out = ct.create_string_buffer(len(initial)+1)
            params = (buf, len(src), out, len(initial))
            core = (scratch, CELLS, *params, ct.byref(result))
            for tag in rng.sample(labels, len(labels)):
                out.raw = initial+b'\x7f'
                if tag == 'C':
                    begin_cpu = time.thread_time_ns()
                    start = time.perf_counter_ns()
                    answer = ref(*params)
                    elapsed = time.perf_counter_ns()-start
                    cpu_ns = time.thread_time_ns()-begin_cpu
                else:
                    fn = libraries[tag]
                    begin_cpu = time.thread_time_ns()
                    start = time.perf_counter_ns()
                    trap = fn(*core)
                    elapsed = time.perf_counter_ns()-start
                    cpu_ns = time.thread_time_ns()-begin_cpu
                    assert trap == 0, (tag, name, trap)
                    answer = result.value
                actual = (answer, out.raw)
                assert expected.setdefault(name, actual) == actual, (name, tag, answer)
                assert buf.raw == src+b'\0' and out.raw[-1] == 127
                if cycle >= warmup:
                    times[name][tag].append(elapsed/1000)
                    thread[name][tag].append(cpu_ns/1000)
    if staging:
        for name, (_, initial) in zip(LABELS, inputs):
            assert expected[name] == (-1, initial+b'\x7f')
    else:
        assert expected['fib28'][0] == 317811 and expected['sieve'][0] == 9592
        assert expected['insertion'][1][:-1] == bytes(sorted(inputs[2][1]))
        assert expected['sum'][0] == sum(inputs[3][0][1:])
        assert expected['gcds'][0] == sum(math.gcd(i,100000) for i in range(1,100001))
    return times, thread, expected


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compiler', nargs=2, metavar=('LABEL','PATH'), action='append', default=[])
    parser.add_argument('--rounds', type=int, default=11)
    parser.add_argument('--warmup', type=int, default=2)
    parser.add_argument('--cpu', type=int)
    parser.add_argument('--staging', action='store_true',
                        help='time dispatch and buffer staging with each original buffer size')
    parser.add_argument('--json', type=Path)
    options = parser.parse_args()
    if options.rounds < 1 or options.warmup < 0:
        parser.error('rounds must be positive and warmup nonnegative')
    with tempfile.TemporaryDirectory() as folder:
        run(options, Path(folder))
