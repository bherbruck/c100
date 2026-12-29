# Descending byte shifts in freestanding transforms

The [paired run](shifts.json) compares `b00418f` and `85a1dd8`. Insertion
sort with llc alone fell from **4.62× to 0.99× C** in the combined
program and **4.59× to 1.04× C** in split dispatch. Both forms use
the same loops as [issue #4](https://github.com/bherbruck/c100/issues/4).
The [original kernels](kernels.c100) use a separate C reference.

## Insertion sort

Median thread CPU microseconds per call. Codegen runs LLVM 19 llc
at O2. Full O2 adds `opt -passes='default<O2>'` before llc.

| Layout | Clang O2 C | Codegen before → after | Full O2 before → after |
| --- | ---: | ---: | ---: |
| Original | 746.88 | 2,774.51 → 555.72 | 612.46 → 590.54 |
| Combined | 585.40 | 2,705.19 → 581.25 | 606.31 → 594.78 |
| Split | 585.40 | 2,688.81 → 610.87 | 599.54 → 584.58 |

The earlier codegen path repeatedly loaded the cursor and slice
descriptor, checked the same predecessor twice and checked the write
and decrement. The [new lowering](../docs/freestanding.md#checked-loop-and-call-shortcuts)
uses the checked bindings and a strict runtime range test. It carries
the cursor in SSA and compares each preceding byte once before storing
it. Two guarded steps share a back edge. The ordinary checked loop
remains available for starts at or past the end. At the exact end,
a failed comparison can exit normally while a write must trap.

For combined insertion, codegen P95 thread CPU fell from 3,630 to
654 µs. With 11 rounds P95 is the largest sample. Combined codegen
median elapsed time fell from 4,240 to 581 µs. Other builds shared
the host. Elapsed time includes substantial scheduling delays.

## All six workloads

The first three columns give candidate median thread CPU divided by
the corresponding optimized C median. Each cell shows codegen / full
O2. The last column divides candidate combined time by split time.

| Workload | Original / C | Combined / C | Split / C | Combined / split |
| --- | ---: | ---: | ---: | ---: |
| fib28 | 1.70 / 1.16 | 1.61 / 1.10 | 1.62 / 1.10 | 0.99 / 1.00 |
| sieve | 3.11 / 1.12 | 1.81 / 0.99 | 1.72 / 0.98 | 1.05 / 1.01 |
| insertion | 0.74 / 0.79 | 0.99 / 1.02 | 1.04 / 1.00 | 0.95 / 1.02 |
| sum | 0.91 / 0.80 | 0.62 / 0.66 | 0.71 / 0.66 | 0.87 / 0.99 |
| gcds | 1.32 / 1.00 | 1.34 / 1.04 | 1.29 / 1.06 | 1.04 / 0.98 |
| square | 1.50 / 1.27 | 1.25 / 1.17 | 1.22 / 1.21 | 1.02 / 0.96 |

The original sieve measured **3.11× C** with llc alone before the
[later byte fill change](fills.md). This loop fills
and marks a byte array, outside the guarded shift pattern. Full O2
stayed within 1.27× C for all 18 CPU medians. Codegen elapsed medians
also exceeded 2× C for Fibonacci in all three layouts. All six combined
versus split comparisons stayed within 2× on both clocks and pipelines.
The separate [tiny matrix calls](short.md) still have fixed ABI costs
and were outside this run.

## Source to object

Text bytes exclude final linking. Times are median child CPU
milliseconds per compilation after a warmup. All C100 objects had
zero undefined symbols. Clang used `memset` in the original C reference.

| Layout | Pipeline | Text bytes before → after | CPU ms before → after |
| --- | --- | ---: | ---: |
| Original | Codegen | 4,752 → 4,848 | 81.77 → 85.22 |
| Original | Full O2 | 2,488 → 2,536 | 154.00 → 152.04 |
| Combined | Codegen | 3,808 → 3,920 | 72.39 → 75.77 |
| Combined | Full O2 | 2,616 → 2,648 | 144.68 → 158.01 |
| Split | Codegen | 4,304 → 4,400 | 77.50 → 77.72 |
| Split | Full O2 | 2,552 → 2,552 | 158.00 → 157.13 |

Combined full O2 text grew by 32 bytes and median build CPU by about
9%. Split full O2 text stayed constant. Build medians use only three
trials. Changes to unrelated loops can also reflect placement and load.

## Reproduce

The shared Xeon Platinum 8573C ran Linux x86-64 on logical CPU 3.
Use the standalone 0.138 installation from `d1435d0` as `base`, the
matching stage-zero compiler as `zero`, LLVM and Clang 19.1.7, GNU ld
2.44 and GCC 14.2. The first two builds incorporate the previous
release's adapter change and establish the baseline. The final build
changes only C100 source for loop selection and lowering.

```sh
set -eu
study=build/shifts
mkdir -p "$study"
bootstrap="$base/bin/c100-ir"
for tag in intermediate before after
do
    rev=b00418f
    if [ "$tag" = after ]; then rev=85a1dd8; fi
    git show "$rev:compiler/seed.c100" >"$study/source.c100"
    "$bootstrap" --compiler <"$study/source.c100" >"$study/seed.ll"
    llc -filetype=obj -O=2 -o "$study/seed.o" - <"$study/seed.ll"
    ld -static -e _start --build-id=none --fatal-warnings -o "$study/$tag" "$study/seed.o"
    bootstrap="$study/$tag"
    if [ "$tag" != intermediate ]; then
        "$bootstrap" --compiler <"$study/source.c100" | cmp - "$study/seed.ll"
    fi
done
nice -n 3 python3 bench/transform.py --zero "$zero" --before "$study/before" \
    --after "$study/after" --rounds 11 --build-rounds 3 --cpu 3 --json "$study/run.json"
```

The [driver](transform.py) randomizes order, checks return values and
compares full output buffers. It uses four warmups for the original
suite and three per driver process for combined and split. The
[cross-target tests](../tools/test_seed_transform_native.py) also check
the boundary cursor, a maximum unsigned cursor, short scratch, late
rollback, all six comparison shapes and rejection of similar loops
with changed bindings, strides or contracts. The performance numbers
are observations on this host. Correctness tests impose no timing gate.
