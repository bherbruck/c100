# Editing the compiler through the standalone interpreter

Each edit changed the definition of `digit` in the complete C100 compiler.
Both engines read the same 1,193,795 bytes and checked all 1,052 functions.
The new engine indexes the global scope after signature checking for
modules outside the simple body cache. Local scopes still take precedence
and collisions require exact spelling comparisons.

| Engine | Median | p95 | Semantic checks per edit |
| --- | ---: | ---: | ---: |
| c10ba4e | 979.547 ms | 1,662.091 ms | 1,052 |
| 0dbe85e | 399.794 ms | 630.073 ms | 1,052 |

The median fell by 59%. Two long-lived processes alternated between lower
bounds 48 and 49. After two warmups each, the [runner](live-compiler.py)
randomized their order within 21 pairs. Timing starts after writing the
file and includes the reload request, reading, checking, publication and
the first interpreted call to `digit(48)`. It verifies every result and
revision and tests a rejected edit and rollback outside the timed region.
The p95 is the twentieth sorted sample. See the [raw measurements and
hashes](live-compiler.json). Other builds ran on the same Linux x86-64
machine with no CPU pinning. Use repeated trials for capacity planning.

To repeat, set C100_IR to an installed standalone compiler that accepts
these revisions (the recorded run used a development build from ae47342).
Use LLVM 19 and GNU ld. This measures the interpreter. Native object
compilation, linking and startup are outside the interval.

```sh
mkdir -p build
git show c10ba4e:compiler/seed.c100 >build/before.c100
git show 0dbe85e:compiler/seed.c100 >build/after.c100
for v in before after; do
  "$C100_IR" --compiler <build/$v.c100 >build/$v.ll
  llc -O=2 -filetype=obj -o build/$v.o - <build/$v.ll
  ld -static -e _start --build-id=none -o build/$v build/$v.o
done
python3 bench/live-compiler.py build/before build/after build/before.c100
```

The remaining work includes signature lookup, parsing and semantic
rechecking of complex modules. The [simple function reuse results](live-service.md)
measure a different workload.

See [semantic reuse on the compiler](live-mixed.md) for the subsequent mixed-module comparison.
