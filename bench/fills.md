# Checking strided byte fills in freestanding transforms

In the [paired run](fills.json), the original sieve with llc alone
fell from **2.87× to 1.42× C** by median thread CPU. It was the last
case over 2× on that clock in the [previous six-kernel run](shifts.md).
The earlier run had a different C median and different concurrent work.

## Sieve

Median thread CPU microseconds per call for `2ddbefe` → `4b12241`.
Codegen uses llc at O2. Full O2 adds LLVM's default O2 passes.
The original kernel fills a byte slice and then marks multiples using
a stride fixed for each inner loop. The combined and split workloads
mark multiples against the destination length using a different sieve.

| Layout | Clang O2 C | Codegen before → after | Full O2 before → after |
| --- | ---: | ---: | ---: |
| Original | 135.77 | 389.32 → 193.11 | 141.28 → 142.20 |
| Combined | 318.14 | 599.60 → 444.89 | 337.94 → 326.58 |
| Split | 318.14 | 563.35 → 459.91 | 326.81 → 328.20 |

Codegen previously reloaded the cursor, bounds and slice descriptor and
checked each store and increment. The [guarded loop](../docs/freestanding.md#checked-loop-and-call-shortcuts)
proves the exclusive bound fits and every increment is representable.
It keeps the cursor in a register and stores the actual final cursor,
including any overshoot. If the guard fails, the ordinary checked loop
runs from the original position. An oversized bound alone cannot
determine whether the loop will trap.

The original codegen sieve's elapsed median fell from 389 to 191 µs
and thread CPU P95 fell from 473 to 237 µs. Combined full O2 thread CPU
P95 rose from 342 to 795 µs even as the median fell. P95 is the single
largest of 11 samples here. Concurrent compiler and test jobs shared
the four-CPU Linux environment. These samples cannot establish a stable
tail latency.

## Controls

Each cell shows codegen / full O2 ratios using median thread CPU.
The final column compares the two candidate layouts directly.

| Workload | Original / C | Combined / C | Split / C | Combined / split |
| --- | ---: | ---: | ---: | ---: |
| fib28 | 1.61 / 1.13 | 1.59 / 1.05 | 1.56 / 1.09 | 1.02 / 0.97 |
| sieve | 1.42 / 1.05 | 1.40 / 1.03 | 1.45 / 1.03 | 0.97 / 1.00 |
| insertion | 0.74 / 0.72 | 0.99 / 0.96 | 0.97 / 0.98 | 1.03 / 0.98 |
| sum | 0.83 / 0.78 | 0.86 / 0.60 | 0.64 / 0.72 | 1.36 / 0.83 |
| gcds | 1.32 / 1.01 | 1.31 / 1.04 | 1.37 / 1.04 | 0.96 / 1.01 |
| square | 1.50 / 1.23 | 1.27 / 1.17 | 1.26 / 1.18 | 1.00 / 0.98 |

All 18 workload/layout pairs finished within 2× their own C reference
on both clocks in both pipelines. The worst CPU ratios were 1.61× for
codegen Fibonacci and 1.23× for full O2 square in the original suite.
All combined/split medians stayed within 2×. Combined codegen byte
sum increased from 8.81 to 12.10 µs, and split full O2 byte sum rose
from 8.52 to 10.14 µs. Changes in code placement and shared load make
small unrelated timings difficult to attribute. These six workloads
exclude the [very short matrix calls](short.md) that exceeded 2× C.

## Source to object

Text is measured before linking. Timings are median child CPU
milliseconds per compilation over three builds after one warmup.
All C100 objects had zero undefined symbols.

| Layout | Pipeline | Text bytes before → after | CPU ms before → after |
| --- | --- | ---: | ---: |
| Original | Codegen | 4,848 → 5,008 | 104.39 → 88.83 |
| Original | Full O2 | 2,536 → 2,536 | 167.92 → 167.31 |
| Combined | Codegen | 3,920 → 4,000 | 76.25 → 77.30 |
| Combined | Full O2 | 2,648 → 2,776 | 161.06 → 167.29 |
| Split | Codegen | 4,400 → 4,496 | 81.67 → 86.02 |
| Split | Full O2 | 2,552 → 2,680 | 165.98 → 164.90 |

The original codegen object grew by 160 text bytes. Full O2 text
was unchanged for the original kernels and grew by 128 bytes in each
of the other layouts. Three builds give limited evidence of compile
cost. The [raw results](fills.json) include individual stage times,
elapsed times, compiler hashes and output checks.

## Reproduce

Use the optimized `85a1dd8` compiler from the [shift comparison](shifts.md#reproduce)
as `seed` and its same 0.138 stage-zero control as `zero`. The run used
logical CPU 3 on a shared Xeon Platinum 8573C with LLVM and Clang
19.1.7, GNU ld 2.44 and GCC 14.2. Generate the baseline twice to
incorporate changes to the compiler's stream adapter.

```sh
set -eu
study=build/fills
mkdir -p "$study"
bootstrap="$seed"
for tag in intermediate before after
do
    rev=2ddbefe
    if [ "$tag" = after ]; then rev=4b12241; fi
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

The [driver](transform.py) randomizes order and verifies return values
and every output byte. The original suite warms up four times and the
combined driver warms up three times per process. The [cross-target
tests](../tools/test_seed_transform_native.py) independently check exact
and short scratch, zero-trip ranges, overshoot, maximum strides, bounds
and arithmetic trap order, and late output rollback. Timing is outside
the correctness test gate.
