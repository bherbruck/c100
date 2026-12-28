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

## Editing the 0.92 compiler

The same 1,478,664-byte source contains 1,394 functions. Both installed
compilers rechecked 122 functions and reused 1,272 after each edit.
The measured medians differ by less than 1% on this busy host. This
comparison shows no clear speedup. Reusing 91% of the bodies still
leaves over half a second of median edit latency in this run.

| Installed compiler | Cold launch (ms) | Median (ms) | p95 (ms) | Rejected edit (ms) | Peak process (KiB) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0.91 | 756.43 | 563.81 | 675.59 | 773.53 | 30,080 |
| 0.92 | 803.58 | 568.70 | 684.65 | 347.62 | 30,000 |

The [21 measured pairs](live-0.92.json) follow two warmups. The clock
starts after writing the file and stops after the first interpreted
`digit(48)` response. Cold launch starts before process creation and
includes the first call. Rejection measures one edit through the
`E0301` diagnostic. A separate call verified the last good result.
Cold and rejected timings are single observations. Linux `wait4`
reports the largest resident set of the server or any reaped child.
This excludes the runner and does not sum simultaneous processes.

Reproduce on Linux with the [0.91](https://github.com/bherbruck/c100/commit/703b4d9)
and [0.92](https://github.com/bherbruck/c100/commit/dde8b75) standalone
compilers. Set the two variables to the absolute paths of their
`bin/c100-ir` executables. Use the 0.92 compiler source for both.
The run used LLVM 19.1.7, GNU ld 2.44, logical CPU 3 and a shared
four-CPU quota. Concurrent builds affected scheduling.

```sh
taskset -c 3 python3 bench/live-compiler.py "$OLD" "$NEW" compiler/seed.c100 --reuse-both
```

The scanner still reads the entire input. The mixed-module planner
compares unchanged source bytes and copies checked VM data for
eligible scalar bodies. More complex functions still require checking.
This benchmark measures the persistent interpreter. See the separate
[native patch measurements](direct-live-native.md) for native work.

## Editing the compiler after the proof coverage changes

Both standalone installations reused 1,319 of 1,451 functions and
rechecked 132 on the same 1,626,607 bytes of compiler source. The median
changed by less than 0.4%. There is no clear speedup. Even with about
91% semantic reuse, an edit still took over half a second through the
first interpreted result. This measurement includes loading the file,
parsing and publication. It cannot attribute the delay to a single pass.

| Compiler source | Cold launch (ms) | Median (ms) | p95 (ms) | Rejected edit (ms) | Peak process (KiB) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `f0834c7` | 559.42 | 581.53 | 613.57 | 663.89 | 32,024 |
| `3161a49` | 511.74 | 579.45 | 604.12 | 642.16 | 32,060 |

Both processes ran on CPU 3 on a shared Linux host with LLVM 19 builds.
The [raw results](live-proof-coverage.json) include source and executable
hashes. The runner checked every revision, response and rollback. Set
`BEFORE` and `AFTER` to the two extracted installation directories.

```sh
git show 3161a49:compiler/seed.c100 > build/edit-source.c100
taskset -c 3 python3 bench/live-compiler.py \
  "$BEFORE/bin/c100-ir" "$AFTER/bin/c100-ir" build/edit-source.c100 \
  --reuse-both --rounds 21
```
