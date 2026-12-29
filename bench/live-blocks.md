# Larger reads for live edits

The standalone compiler asks its Linux reader to compare 256 bytes at
a time. Operation 64 checks both offsets, both file sizes and the 4 MiB
mapping boundaries before loading any words. A mismatch in a prefix
block causes the scanner to locate the first differing eight-byte word.
The suffix and body comparisons require equality across their whole
ranges. A declined block request falls back to words and individual
bytes. Project reads also check the module boundaries described below.

## Paired compiler edits

Changing one byte in `digit` checked 46 functions and reused 2,101 in
both versions. A subsequent unresolved name produced E0301 in both,
and the previous revision stayed callable. The [recorded run](live-blocks.json)
measured an 8.2% lower median and 8.8% lower mean edit CPU time. The
new reader was faster in 32 of 51 pairs. The p95 rose by 1.23 ms.

| Reader | Median ms | p95 ms | Mean CPU ms | Cold ms | Rejected ms | Peak KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Eight bytes | 363.49 | 584.03 | 144.31 | 3,141.58 | 642.20 | 66,424 |
| 256 bytes | 333.84 | 585.26 | 131.57 | 3,019.22 | 612.01 | 66,936 |

Each measurement covers reload through the first interpreted call of
`digit(48)`. The [runner](live-compiler.py) alternates 48 and 49 as the
lower bound, performs two warmups and randomizes order within each pair.
CPU time covers both servers' respective accepted edits and reaped
workers. Memory is the peak for a single process. Cold and rejection
times are single observations. Other builds shared the four-CPU quota
on this Linux x86-64 machine. Native compilation is outside the timer.

A separate experiment passed verified lexer ranges through the compiler
to skip duplicate comparisons. Combined with the larger reads, it won
26 of 51 pairs and raised p95 from 541 to 598 ms. The shipped version
keeps independent byte checks in the reuse planner.

## Reproduction

Use the 0.150 standalone compiler as `C100_IR`, LLVM 19.1.7 and GNU ld.
The second generation includes the adapter emitted by the first one.
Use an available CPU in place of 3 if needed.

```sh
mkdir -p build
git show 6ee7a08f:compiler/seed.c100 > build/base.c100
git show ee3d4040:compiler/seed.c100 > build/blocks.c100
prev=$C100_IR
for stage in first second; do
    "$prev" --compiler < build/blocks.c100 > build/$stage.ll
    llc -filetype=obj -O=2 -o build/$stage.o - < build/$stage.ll
    ld -static -e _start --build-id=none --fatal-warnings -o build/$stage build/$stage.o
    prev=build/$stage
done
build/second --compiler < build/blocks.c100 > build/third.ll
cmp build/second.ll build/third.ll
taskset -c 3 python3 bench/live-compiler.py "$C100_IR" build/second \
    build/base.c100 --reuse-both --rounds 51 --edit-cpu
```

## Imported bodies

Project modes 90 and 91 can compare contiguous ranges in the directory
reader. Every eight-byte load first checks the corresponding separator
flags. Any flag declines the request, so the logical reader still sees
module EOFs. The published bytes remain immutable. The reader checks
both lengths and the 4 MiB limit for both offsets, even on an
unaligned access. The raw range tests exercise both optimization levels,
including null snapshots, unsigned wraparound and exact upper limits.

The following measurements use the transitive workload from
[project-reuse.py](project-reuse.py) with 128 leaf functions. Padding
adds spaces inside each leaf body. Each edit changed one function,
checked one and reused 130. Each pair alternates compiler order.
The plan column is the median of per-command mean planning times.
Median and nearest-rank p95 pool the measured edit times. CPU is the
median for a whole command with its children, including warmup and cold
work. All times are milliseconds, before → after.

| Engine | Padding | Edits per build | Plan | Median | p95 | CPU per command |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| VM | 0 | 95 | 0.247 → 0.499 | 9.810 → 10.489 | 41.250 → 40.019 | 114.126 → 105.423 |
| VM | 1024 | 95 | 4.548 → 0.890 | 52.090 → 61.007 | 95.098 → 98.331 | 436.299 → 433.351 |
| Native | 0 | 10 | 0.205 → 0.189 | 164.318 → 153.145 | 256.021 → 230.732 | 569.696 → 631.406 |
| Native | 1024 | 10 | 4.034 → 0.205 | 194.286 → 190.341 | 234.972 → 386.630 | 728.516 → 712.097 |

Planning improved on the large bodies. The whole edit shows mixed
results on this shared Linux x86-64 host under concurrent builds.
In particular, the declaration phase still includes loading, validating
and lexing the imports. The native sample is too small to characterize
the tail. To repeat with two installations built at LLVM 19.1.7 O2,
use the parent compiler and the compiler introducing these project reads.

```sh
for n in 0 1024
do
  python3 bench/project-reuse.py "$before" "$after" --body-padding "$n" \
    --pairs 5 --samples 19 --native-samples 0 >"vm$n.json"
  python3 bench/project-reuse.py "$before" "$after" --body-padding "$n" \
    --pairs 2 --samples 9 --native-samples 5 --llc "$C100_LLC" --ld "$C100_LD" >"mixed$n.json"
done
```

## Reusing an imported token stream

The next experiment adds a raw token snapshot for unchanged imports of
at least 16 KiB. The [project rules](../docs/direct-dist.md#reuse-scalar-bodies-across-imports)
describe the byte and token checks. A diagnostic build recorded the
successful range operations on a 26,000-space function. The initial load
saved the columns. Each of two further loads restored and saved them.
The timing runs used ordinary binaries without tracing.

Repeating the commands above on the compiler from `2bcb3480` and the
version adding this snapshot yielded the following transitive results
in milliseconds. The declaration phase includes import reads, scanning
and resolution. Its column gives the median per-command mean. The same
one function was checked and the same 130 reused in all measurements.

| Engine | Padding | Edits per build | Declarations | Median | p95 | CPU per command |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| VM | 0 | 95 | 6.474 → 7.793 | 15.842 → 12.818 | 42.285 → 54.080 | 118.663 → 131.586 |
| VM | 1024 | 95 | 59.676 → 55.692 | 72.907 → 67.319 | 106.559 → 93.483 | 427.209 → 403.485 |
| Native | 0 | 10 | 4.559 → 3.562 | 157.145 → 124.389 | 192.228 → 237.755 | 669.693 → 565.847 |
| Native | 1024 | 10 | 75.957 → 54.976 | 294.971 → 254.498 | 345.191 → 301.718 | 751.701 → 760.706 |

Only the padded imports qualify. The smaller controls show substantial
timing variation with other builds on the host. The sample supports
skipping the scanner on an exact match. It does not establish a native
CPU improvement. Fresh resolution, checking declarations and loading
native objects still take place.
