# Freestanding copies on six kernels

[Issue 3](https://github.com/bherbruck/c100/issues/3) describes a local
experiment. This run uses an independent [C100 fixture](kernels.c100)
and [C reference](kernels.c) for those workloads. The original archive
was unavailable. The number of static calls depends on the fixture.

## Paired measurement

Median microseconds per invocation on Linux x86-64, Intel Xeon Platinum
8573C, logical CPU 2, Clang 19.1.7. The [runner](kernels.py) pins its
process, warms up twice, then shuffles both workloads and implementations
for 11 rounds. Random byte buffers use seed 3100. Each call includes Python
FFI overhead. C100 uses `--freestanding --opt 2` and includes input staging,
scratch work, runtime checks and output publication. C uses `-O2` and
direct byte buffers. Both use the same algorithm, branches and workload
sizes. C has no C100 safety machinery. Preparing buffers, compiling, and
comparing outputs are outside the timed intervals. Other processes shared
this host. These are measurements, with no timing thresholds in CI.

| Workload | Optimized C | bcf2b3d | Small moves | Speedup | Small moves / C |
| --- | ---: | ---: | ---: | ---: | ---: |
| Recursive fib(28) | 1016.373 | 33200.913 | 10666.285 | 3.11× | 10.49× |
| Sieve below 100000 | 132.139 | 17820.702 | 2599.581 | 6.86× | 19.67× |
| Insertion sort, 2048 bytes | 597.982 | 73231.892 | 10944.941 | 6.69× | 18.30× |
| Sum 100000 bytes | 18.207 | 5238.688 | 607.344 | 8.63× | 33.36× |
| Euclidean GCD sum | 4569.731 | 38045.741 | 4947.795 | 7.69× | 1.08× |
| 96×96 matrix square | 393.666 | 75899.648 | 12965.090 | 5.85× | 32.93× |

Geometric mean speedup was 6.17×. Only GCD met the 2× target at this
step. The medians of the initial stock run taken before editing the
emitter are in [the baseline](move-before.json). The table compares
the stock compiler rerun alongside the patch in the [paired run](move-pair.json).

The object shrank from 23,512 to 13,688 bytes. GNU size reported text
of 15,126 and 10,514 bytes. Relocations targeting `c100_move` fell from
218 to zero. The helper definition remains. All return values matched
(317811, 9592, 128, 12739202, 1750000 and 301932295). The runner compares
the entire sieve and sorted arrays on every call, plus an output sentinel.
The matrix returns the sum of the low 16 bits of each dot product.

## Reproduction

Run from the repository root. Keep the baseline compiler beside its own
runtime. Choose an allowed CPU on the test machine.

```sh
git worktree add --detach ../stock bcf2b3d
(cd ../stock && sh bootstrap/stage0.sh)
sh bootstrap/stage0.sh
python3 bench/kernels.py --cpu 2 --compiler stock ../stock/build/c100 \
  --compiler current build/c100 --rounds 11 --warmup 2 --json build/kernels.json
python3 tools/test_small_moves.py build/c100
python3 tools/test_move_object.py build/c100
python3 tools/test_move_object.py build/c100 aarch64-linux-gnu
python3 tools/test_core.py build/c100
python3 tools/test_transform.py build/c100
python3 tools/test_aarch64.py build/c100
```

## What still costs time

Counting calls separately from timing showed 1,028,458 frame entries
in Fibonacci, clearing a cumulative 25,711,570 cells. The other workloads
each enter two frames. The matrix still invokes the checked cast helper
1,769,473 times. The sieve and sum each invoke it 100,000 times. The
sort executes only one cast. Disassembly still shows repeated temporary
stores to the shared scratch frame in the inner loop. Byte elements occupy
64-bit cells there. Scratch staging and copy-back also cost time even
for an empty transform. These counts identify work, not the fraction of
elapsed time attributable to it.

The [follow-up measurements](kernel-results.md) cover checked casts, private
frames, compact staging, guarded reductions and recursive calls.
