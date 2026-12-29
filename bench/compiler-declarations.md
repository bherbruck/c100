# Declaration scans during a compiler edit

On the same compiler input, the combined change reduced mean CPU
time per accepted edit by 7.2% and median elapsed time by 8.4%.
The new server was faster in 30 of 41 pairs. P95 increased by 3.4%.
The host ran several other builds during the measurements.
The [observations](compiler-declarations.json) include every elapsed
sample, CPU ticks, memory estimates and the binary and source digests.

The [first change](../docs/direct-dist.md#reusing-tokens-after-an-edit)
lets the layout and alias passes skip ordinary headers between type
declarations within one candidate. The second skips formatting C
output discarded by live modes. Each row uses the same baseline binary.
The independent trials had different host load, so compare within a row.

| Change | Pairs | Mean CPU ms before → after | Median ms before → after | P95 ms before → after |
| --- | ---: | ---: | ---: | ---: |
| Skip repeated scans | 31 | 120.00 → 117.10 | 272.78 → 250.19 | 336.40 → 301.15 |
| Suppress formatting | 31 | 137.42 → 120.00 | 269.22 → 231.76 | 505.06 → 399.05 |
| Both | 41 | 121.71 → 112.93 | 267.08 → 244.56 | 306.07 → 316.34 |

Every accepted edit checked 48 functions and reused 2,129. The benchmark
alternates the first literal in the comparison in `digit`, checks the
revision and calls `digit(48)` through the interpreter. Each session
also rejected an unresolved name and returned the previous result.
For the combined run the cold observations were 1,446 and 1,210 ms.
The rejected edits took 523 and 542 ms. Peak process memory was 69,032
and 69,084 KiB. Cold and rejection times are single observations.

In a separate 31-edit run the C100 benchmark recorded 69.09 → 53.44 ms
per edit in declarations and 71.24 → 59.34 ms in body checking.
Instruction relocation still took 54.59 → 55.04 ms. These are arithmetic
means of elapsed phase times measured in two sequential sessions.
The phase run also had a slower P95, 317 → 409 ms. Neither experiment
measures native compilation or link time.

## Reproduce

Use Linux x86-64, LLVM 19.1.7 and GNU ld 2.44. The original host was a
Xeon Platinum 8573C with a four-CPU quota. Use the standalone build
at `ed679cf2` for BEFORE and its 3,557,614-byte `compiler/seed.c100`
as SRC. For AFTER use the same package with its stream compiler rebuilt
at `e96061d4`, `61d2134e` or `ed59e224` respectively. The direct build
used llc O0 for the first generation and O2 for the second and compared
the second and third LLVM outputs. Use 31 rounds for the individual
trials. The driver randomizes the order within each pair and discards
two warmups.

```sh
taskset -c 4 python3 bench/live-compiler.py "$BEFORE/bin/c100-ir" "$AFTER/bin/c100-ir" \
    "$SRC" --rounds 41 --reuse-both --edit-cpu
for dir in "$BEFORE" "$AFTER"
do
  taskset -c 4 "$dir/bin/c100" bench "$SRC" --replace '48 <= c' '49 <= c' \
    --samples 31 --warmup 2 --call digit 48
done
```
