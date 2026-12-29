# Copying 64-bit views across the public boundary

The [x86-64 export change](https://github.com/bherbruck/c100/commit/1da7994102bb87967d731cc518f9df14f073a4ea)
reduced combined staging and publication CPU by **19.9% on 8,192 flat
faces and 25.0% on relief**. The end-to-end result for valid meshes was
inconclusive. Full O2 took **2.34× and 2.41× C17** respectively in the
three-way comparison. Both remain over the 2× target.

## What changed

The [public ABI](../docs/seed-exports.md#direct-llvm-exports) promises
separate private copies. Passing shared caller storage directly into
the checked function would break that guarantee. For `i64`, `u64`,
`isize`, `usize` and `f64`, the private and public layouts match.
The direct Linux x86-64 adapter now uses `rep movsq` for each eligible
range. It transfers whole words with no FP operations or libc dependency.
The indices in this mesh are `u32`, so their widening loop remains.

The [boundary tests](../tools/test_seed_import_native.py) observed the
contents of the mapping before release at O0 and O2. Overlapping shared
inputs occupied separate ranges. Integer extremes, signaling NaNs,
negative zero, untouched elements and guard words survived bit for bit.
A trap after writes kept the private changes out of caller storage.
A null, empty view still acquired and released the minimum mapping.
The ordinary tests also cover alias errors, denied allocation, fuel,
depth, resource limits and concurrent calls. The private mapping, size,
flags, release, checks and output protocol are unchanged.

## Measured phases

The [phase runner](mesh_phases.py) checked the LLVM 19.1.7 module
hashes before inserting thread-clock reads after optimization in a
separate build. These are medians in µs across 101 shuffled rounds.
The combined column sums staging and publication within each call
before taking the median. Wins count paired rounds with lower combined
CPU. Instrumentation can affect code layout and timing.

| Input | Stage before → after | Publish before → after | Combined before → after | Wins |
|---|---:|---:|---:|---:|
| Flat 8,192 | 25.36 → 22.04 | 14.42 → 9.17 | 40.13 → 32.15 | 79 |
| Relief 8,192 | 25.09 → 20.59 | 13.65 → 8.60 | 39.69 → 29.75 | 87 |
| Relief 512 | 1.65 → 1.28 | 0.87 → 0.51 | 2.52 → 1.79 | 96 |
| First index invalid | 25.29 → 20.14 | 9.61 → 6.05 | 35.12 → 26.23 | 92 |
| Last index invalid | 25.00 → 20.41 | 10.05 → 6.45 | 35.21 → 26.91 | 95 |

The flat mesh after the change still took 96.96 µs to map, 34.26 µs
to unmap and 391.93 µs for face calculations in the instrumented run.
These dominate the remaining [phase costs](mesh-phases.md).

## Uninstrumented public calls

Each cell shows median **thread CPU / elapsed** µs per call over
61 randomized batches. The shared host introduced large elapsed-time
variation. Each batch used freshly reset outputs, checked every status
and verified all words and guards afterwards. Both compilers passed all
14 mesh cases. The separate probe-counting build observed one FP
environment check on valid meshes and zero on bad indices both ways.

| Input | Before | Word copies | C17 |
|---|---:|---:|---:|
| One point | 8.58 / 15.40 | 8.27 / 9.54 | 0.86 / 0.87 |
| 512 points | 24.25 / 25.40 | 22.64 / 26.45 | 4.29 / 4.41 |
| Relief 512 | 52.55 / 57.10 | 49.94 / 56.86 | 19.80 / 20.21 |
| Flat 8,192 | 661.61 / 1327.06 | 654.96 / 1684.65 | 279.89 / 296.75 |
| Relief 8,192 | 669.05 / 1575.15 | 672.63 / 1621.33 | 279.54 / 299.18 |
| First index invalid | 132.66 / 133.15 | 125.22 / 125.76 | 2.46 / 2.74 |
| Last index invalid | 154.63 / 155.21 | 148.29 / 148.90 | 15.48 / 15.78 |

A separate pipeline comparison found mixed results too. Full O2 relief
went from 669 to 700 µs and one point from 8.84 to 9.22 µs. With only
llc O2, relief went from 1,419 to 1,409 µs. The first bad index used
about 5% less CPU in both pipelines. The linked full O2 text shrank
from 4,345 to 3,883 bytes for mesh and from 1,560 to 1,228 for geometry.

## Reproduction

Use [the weighted compiler](fp-weights.md#reproduction) as
`build/weighted`. Run from the repository root on Linux x86-64 with
Debian LLVM 19.1.7, GNU ld 2.44, GCC 14.2, Python 3.10+ and an
available CPU. These measurements used CPU 4 of a Xeon Platinum 8573C.

~~~sh
git show 1da79941:compiler/seed.c100 | build/weighted --compiler >build/words.ll
llc -filetype=obj -O=0 -o build/words.o build/words.ll
ld -static -e _start --build-id=none --fatal-warnings -o build/words build/words.o
PYTHONPATH=tools python3 bench/fp_controls.py --cpu 4 --rounds 61 \
    --weights build/weighted --stream build/words --json build/public.json
PYTHONPATH=tools python3 bench/fp_controls.py --cpu 4 --rounds 61 \
    --staging build/weighted --stream build/words --json build/pipelines.json
python3 bench/mesh_phases.py --cpu 4 --stream build/weighted \
    --words build/words >build/phases.json
~~~

The [recorded data](mesh-words.json) group those outputs under
`public`, `pipelines` and `phases`. The first two use nanoseconds per
call. The last follows the [phase format](mesh-phases.md#reproduction)
with `words` and `words_probes` in place of the subview trial.
