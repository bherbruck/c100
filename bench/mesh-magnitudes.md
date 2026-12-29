# Private magnitudes in the checked mesh solver

On 8,192 faces, the [direct export change](https://github.com/bherbruck/c100/commit/2de3be86f6980d2e46c08ffd4f1962701e146274)
reduced full O2 median thread CPU by **15–18%** in two 101-round
comparisons. The first run took **1.87× C17 flat and 1.88× on relief**.
The repeat took **2.002× and 1.92×**. The flat case therefore still
misses the 2× target in one run. Small inputs and index rejections
remain well outside that target.

## Where the work went

[The solver](mesh.c100) chooses the largest cross-product magnitude
before dividing each component by it. An arithmetic NaN in this
private calculation can change neither an ordered comparison nor the
canonical result of a later division by taking a different payload.
The [compiler rules](../docs/seed-float.md#intermediate-arithmetic-nans)
let LLVM remove the intermediate payload selections. The source and
the magnitude have independent checks for uses that expose bits.
The arithmetic order, input validation, private mapping, copies,
rollback, fuel and depth checks are unchanged.

LLVM 19's optimized module went from six to four `fcmp uno` instructions.
That count includes vector comparisons and excludes integer tests.
Linked mesh text fell from 3,717 to 3,521 bytes. Geometry stayed at
1,297 bytes. All 14 mesh cases passed with bitwise results, input and
guard checks. Separate instrumented modules recorded the same
environment checks before and after, one per valid mesh and zero on
invalid indices. The [O0/O2 tests](../tools/test_seed_import_native.py)
exercise both formats, including a backedge that replaces an arithmetic
NaN with a signaling input, late captures, borrows and branch joins.

## Public calls

Entries are median **thread CPU / elapsed** µs per call. Wins count
paired rounds with lower CPU after the change. Each round ran the
three implementations in shuffled order after three warmups. The C17
control uses GCC `-O3 -fno-fast-math -ffp-contract=off`. It writes
directly to the supplied buffers and avoids the transaction overhead.

| Input | 0.187 | After | C17 | Wins / 101 |
|---|---:|---:|---:|---:|
| One point | 8.5 / 8.7 | 8.5 / 8.8 | 0.9 / 0.9 | 54 |
| 512 points | 21.5 / 23.5 | 21.7 / 23.0 | 4.4 / 4.5 | 48 |
| 512 faces | 47.7 / 47.8 | 43.4 / 43.6 | 20.1 / 20.2 | 76 |
| Flat 8,192 | 644.7 / 655.6 | 538.6 / 552.6 | 287.7 / 292.1 | 86 |
| Relief 8,192 | 651.2 / 658.5 | 555.8 / 562.8 | 295.6 / 298.1 | 93 |
| First index invalid | 124.6 / 125.7 | 127.5 / 128.0 | 2.3 / 2.6 | 51 |
| Last index invalid | 144.7 / 145.7 | 136.2 / 136.7 | 16.3 / 16.6 | 71 |
| Flat 8,192 repeat | 720.3 / 1684.2 | 588.0 / 1475.0 | 293.7 / 361.6 | 76 |
| Relief 8,192 repeat | 676.6 / 1691.4 | 574.8 / 1509.4 | 299.0 / 324.7 | 80 |

Elapsed time varied substantially on this shared machine. Ratios use
unrounded CPU medians. The repeated first-index rejection rose from
131.1 to 134.9 µs CPU with 50 wins. That path skips the face loop.
In a separate 41-round comparison it fell from 128.0 to 124.8 µs.
The direction is inconclusive. With llc O2 alone, relief **regressed**
from 1,339.8 to 1,392.6 µs CPU with 15 wins. Full O2 brought it down
from 670.7 to 548.7 µs in that comparison. The full pipeline removes
the compile-time choices introduced by the emitter.

## Reproduction

Use the Linux x86-64 0.187 installation at `04950980` as
`build/before` (its `bin/c100-ir` executable). This run used CPU 4 on
an Intel Xeon Platinum 8573C, Debian LLVM 19.1.7, GNU ld 2.44,
GCC 14.2 and Python 3. The [runner](fp_controls.py) records samples in
nanoseconds per call under `thread_ns` and `wall_ns` for `--weights`.
The `--staging` comparison reports thread CPU for both pipelines.

~~~sh
git show 2de3be86:compiler/seed.c100 | build/before --compiler >build/after.ll
llc -filetype=obj -O=0 -o build/after.o build/after.ll
ld -static -e _start --build-id=none --fatal-warnings -o build/after build/after.o
for run in 1 2
do
    PYTHONPATH=tools python3 bench/fp_controls.py --cpu 4 --rounds 101 \
        --weights build/before --stream build/after --json "build/public-$run.json"
done
PYTHONPATH=tools python3 bench/fp_controls.py --cpu 4 --rounds 41 \
    --staging build/before --stream build/after --json build/pipelines.json
for compiler in before after
do
    "build/$compiler" --c-api <bench/mesh.c100 | \
        opt '-passes=default<O2>' -S -o - - | grep -c 'fcmp uno'
done
~~~
