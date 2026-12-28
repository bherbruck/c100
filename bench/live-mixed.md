# Semantic reuse on a compiler edit

One edit changed the lower bound of the compiler's own `digit` predicate.
The complete module included 1,149 functions and 1,130,281 source bytes.
The interpreter rechecked 112 bodies after each edit, down from 1,149.
It reused 1,037, including direct callers whose callee changed.

| Compiler | Checked | Reused | Median | p95 |
| --- | ---: | ---: | ---: | ---: |
| d40c11f | 1,149 | 0 | 352.218 ms | 421.598 ms |
| a31400b | 112 | 1,037 | 236.755 ms | 258.406 ms |

The median fell by 32.8%. The second engine also indexed the top-level
scope while checking declarations. [Raw timings and hashes](live-mixed.json)
cover 21 randomized pairs after two warmups. This run shared a four-CPU
Linux x86-64 machine with other builds, using LLVM 19 and GNU ld.
The [measurement protocol](live-compiler.md) includes the first interpreted
call and checks its value on each edit. Both engines rejected an unknown
name and kept the last published result.

## Reproduction

Use a standalone compiler that accepts both sources. The recorded run
used a development build immediately before the 0.77 lock version bump.

```sh
mkdir -p build
git show d40c11f:compiler/seed.c100 >build/before.c100
git show a31400b:compiler/seed.c100 >build/after.c100
for tag in before after; do
  "$C100_IR" --compiler <build/$tag.c100 >build/$tag.ll
  llc -filetype=obj -O=2 -o build/$tag.o - <build/$tag.ll
  ld -static --build-id=none -e _start -o build/$tag build/$tag.o
done
python3 bench/live-compiler.py build/before build/after build/before.c100 --reuse
```

## What still costs time

Both versions read and tokenize the entire file, resolve declarations,
verify dependency and effect constraints and check compatibility.
The new engine compares the exact source bytes of candidate bodies and
copies the instructions and VM metadata it can reuse. This takes time
proportional to module size even for one changed expression. Remaining
bodies include the compiler's aggregate and slice operations. Moving
a declaration to a different token index forces a full mixed-module
check. Projects and proof-gated sessions keep their full checks.

## Skipping repeated scans on a 0.99 source file

The [paired results](live-scan.json) use the same edit on the full 0.99
compiler. Both versions checked 136 functions and reused 1,390 every
time. The optimized engine records the body's opening brace when
reading a declaration. It skips call discovery inside unchanged scalar
bodies after matching all signatures and exact body bytes. The opening
positions belong to one revision. A declaration with a different
length or an unmatched body cannot inherit an old position.

| Engine | Median edit, ms | P95, ms | Cold, ms | Rejected edit, ms |
| --- | ---: | ---: | ---: | ---: |
| e91c595 | 455.52 | 623.76 | 660.83 | 339.88 |
| e29029f | 407.29 | 545.19 | 753.59 | 318.65 |

The median fell 10.6%. Each engine ran 21 timed edits in randomized
pair order after two warmups. Both rejected an unknown name and kept
the previous result. Cold and rejected times each represent one
observation, with a slower cold sample for the new engine. The machine
also ran compiler builds. No improvement in cold cost is established.

Use the 0.99 installed compiler and LLVM 19 on Linux x86-64.
The raw data include both executable hashes and the source hash.

```sh
mkdir -p build
git show e91c595:compiler/seed.c100 >build/before.c100
git show e29029f:compiler/seed.c100 >build/after.c100
for tag in before after; do
  c100-ir --compiler <build/$tag.c100 >build/$tag.ll
  llc -filetype=obj -O=2 -o build/$tag.o - <build/$tag.ll
  ld -static -e _start --build-id=none -o build/$tag build/$tag.o
done
taskset -c 3 python3 bench/live-compiler.py build/before build/after build/before.c100 --reuse-both
```
