# Larger reads for live edits

The standalone compiler asks its Linux reader to compare 256 bytes at
a time. Operation 64 checks both offsets, both file sizes and the 4 MiB
mapping boundaries before loading any words. A mismatch in a prefix
block causes the scanner to locate the first differing eight-byte word.
The suffix and body comparisons require equality across their whole
ranges. A declined block request falls back to words and individual
bytes. Project graphs continue to use module-aware reads.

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
