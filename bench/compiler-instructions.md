# Moving instructions during compiler edits

See the follow-up on [local slots and literal operands](compiler-slots.md).

See also the [declaration and formatting measurements](compiler-declarations.md).

Restoring the three VM instruction columns at their new addresses
reduced mean CPU time by 8.6% on an edit that moves instructions.
The compiler still visits every copied instruction. It remaps calls,
rebases branches and checks token references before publication.
The [paired measurements](compiler-instructions.json) include a
literal-only control with unchanged instruction positions.

| Edit | Build | Median ms | P95 ms | Mean CPU ms | Peak process KiB |
| --- | --- | ---: | ---: | ---: | ---: |
| Add an expression | Before | 401.02 | 514.96 | 165.16 | 69,556 |
| Add an expression | After | 374.34 | 488.98 | 150.97 | 69,680 |
| Replace a digit | Before | 290.71 | 516.14 | 125.16 | 68,428 |
| Replace a digit | After | 296.39 | 435.46 | 123.23 | 68,528 |

The expression edit was faster in 25 of 31 pairs. Its median fell by
6.7%. The control was faster in 13 pairs, with a 2.0% higher median.
Wall time varied under concurrent load. Compare within each pair of
builds. These times are independent of the earlier [literal-only
experiment](compiler-0.152.md).

Both builds rechecked 48 bodies and reused 2,121 for every edit.
The driver timed the reload through the first interpreted call and
confirmed rollback on a subsequent E0301. In separate C100 phase runs,
mean relocation time fell from 130.01 to 109.43 ms. Overall P95 in
those unpaired runs increased from 455.90 to 462.17 ms.
The [live tests](../tools/test_seed_live.py) also exercise loops,
source spans, call handles and rejected candidates in native sessions.
The benchmark excludes native code generation.

## Reproduce

Build the standalone tools at `54bcf76b` and `3f15612c` with LLVM
19.1.7 and GNU ld 2.44. The latter build used two direct compiler
generations, with llc O0 for the first and O2 for the second.
The driver records the binary and source hashes. Both sessions read
the 3,453,376-byte source from the first checkout. Set BEFORE and
AFTER to the installation roots and SRC to that file. Run from the
second checkout. The Linux x86-64 Xeon Platinum 8573C host shared a
four-CPU quota with build and validation jobs.

```sh
for edit in instructions literal
do
  taskset -c 4 python3 bench/live-compiler.py "$BEFORE/bin/c100-ir" "$AFTER/bin/c100-ir" \
    "$SRC" --rounds 31 --reuse-both --edit-cpu --edit "$edit"
done
for dir in "$BEFORE" "$AFTER"
do
  taskset -c 4 "$dir/bin/c100" bench "$SRC" --replace '48 <= c' '48+1 <= c' \
    --samples 31 --warmup 2 --call digit 48
done
```
