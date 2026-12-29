# Eliminating repeated NaN selections in checked C exports

On a shared Linux x86-64 host, [the change](https://github.com/bherbruck/c100/commit/a552d65fd5e48796958ed054bd433f522bb77f53)
reduced median thread CPU per full O2 public call on the flat mesh
from **637 to 600 µs** and on relief from **612 to 585 µs**. At
**2.21× and 2.17× C17** both still miss the 2× goal. The index rejection
cases were slower in this run.

## Why the checks can move

In the [mesh kernel](mesh.c100), the seven Newton steps use only
same-precision arithmetic on their local recurrence. If a step yields
a NaN, every subsequent step yields a NaN too. The [direct C export
rules](../docs/seed-float.md#intermediate-arithmetic-nans) let the
emitter canonicalize that value at the return. They also cover the
ordered sum and intermediate edge vectors. LLVM 19.1.7 reduced the
number of `fcmp uno` instructions in the optimized mesh module from
22 to 6. This static count includes vector instructions and excludes
integer tests at observation sites. It is not a dynamic check count.

All arithmetic, control guards and limits stay in the original order.
Separate probe builds recorded one FP control check on each valid
mesh and none on invalid indices before and after. The compiler
also supplies the [validated view length bound](../docs/seed-exports.md#checked-export-ranges)
to LLVM on private frame loads. The reported timings include both
changes. The [public staging protocol](mesh-words.md) remains intact.

## Measurements

Median **thread CPU / elapsed** µs per call over 101 randomized batches
after three warmups. Wins count batches with lower CPU than the
[previous compiler](mesh-words.md). The shared host introduced large
elapsed-time variation. These are developer measurements, unsuitable
for a release threshold on other machines.

| Workload | Before | After | C17 | Wins |
|---|---:|---:|---:|---:|
| One point | 8.3 / 8.9 | 8.4 / 9.0 | 0.9 / 0.9 | 42 |
| 512 points | 23.1 / 24.7 | 21.6 / 22.2 | 4.5 / 4.6 | 77 |
| 512 faces | 49.6 / 51.8 | 48.4 / 52.8 | 18.8 / 18.9 | 66 |
| Flat 8,192 | 637.4 / 1665.3 | 599.7 / 1619.6 | 271.2 / 284.6 | 77 |
| Relief 8,192 | 611.8 / 1612.2 | 584.8 / 1606.8 | 269.0 / 281.3 | 61 |
| First index invalid | 113.4 / 116.0 | 116.7 / 118.1 | 2.4 / 2.7 | 42 |
| Last index invalid | 143.6 / 145.1 | 148.8 / 156.0 | 15.7 / 15.9 | 45 |

A separate 41-round comparison measured 703 → 692 µs flat and
703 → 661 µs relief, with 26 and 28 wins respectively. The index
rejections rose from 132 → 135 and 150 → 161 µs. Neither rejection
executes floating-point arithmetic. A separate two-compiler run
measured the opposite direction for the first rejection, 127 → 122 µs
at full O2. The source of the rejection variability remains unresolved.

The full O2 mesh library text fell from 3,883 to 3,717 bytes. Geometry
grew from 1,228 to 1,297 bytes. With llc O2 alone, the unoptimized
IR contains extra selections. The 512-face median rose from 88 to
91 µs in the 101-round run and from 86 to 89 µs in the 41-round run.
The llc-only relief medians moved in opposite directions across runs.
The gains above depend on running the LLVM optimization pipeline.

## Reproduction

Use Linux x86-64, Python 3.10+, Debian LLVM 19.1.7, GNU ld 2.44 and
GCC 14.2. Start with `build/words` from [the previous
comparison](mesh-words.md#reproduction). Choose an available CPU.
These measurements used CPU 4 of an Intel Xeon Platinum 8573C.

~~~sh
git show a552d65f:compiler/seed.c100 | build/words --compiler >build/late.ll
llc -filetype=obj -O=0 -o build/late.o build/late.ll
ld -static -e _start --build-id=none --fatal-warnings -o build/late build/late.o
for samples in 41 101
do
    for mode in weights staging
    do
        PYTHONPATH=tools python3 bench/fp_controls.py --cpu 4 --rounds "$samples" \
            "--$mode" build/words --stream build/late --json "build/$mode-$samples.json"
    done
done
for compiler in words late
do
    "build/$compiler" --c-api <bench/mesh.c100 | \
        opt '-passes=default<O2>' -S -o - - | grep -c 'fcmp uno'
done
~~~

The [runner](fp_controls.py) writes `thread_ns` and `wall_ns` in
nanoseconds per call for the three-way `weights` runs. Divide each
median by 1,000. Use the paired `stream-before` and `stream-after`
entries at each index for wins. The `staging` mode compares full O2
with the llc-only path. All 14 mesh cases passed, including bitwise
outputs, unchanged inputs and guard words. The [O0 and O2 boundary
suite](../tools/test_seed_import_native.py) also checks both precisions,
signaling and quiet payloads, skipped loops, signed zero, captures,
borrows, late opaque writes, resource failures and rollback.
