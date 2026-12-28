# Six freestanding workloads after issue 3

All six C100 medians were within 2× the matching Clang -O2 C median
on this host. The geometric mean of the six time ratios was 1.02× C.
Relative to the original C100 compiler the geometric mean speedup was
82.15×. This includes several separate optimizations after the
[small-copy change](move-results.md).

The maintainer's original benchmark archive was unavailable. The
[C100 fixture](kernels.c100) and [C reference](kernels.c) implement the
algorithms in [issue 3](https://github.com/bherbruck/c100/issues/3)
independently. Counts and absolute times are specific to this fixture.

## Paired run

Median µs per call. The last column is the current C100 nearest-rank
95th percentile in µs. Ratios use medians. The target applies to median
latency in this run. It gives no guarantee about an individual call.

| Workload | C | Stock | Moves only | Current | Stock / current | Current / C | Current p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Recursive fib(28) | 982.868 | 34334.351 | 11346.934 | 1379.197 | 24.89× | 1.40× | 1897.903 |
| Sieve below 100000 | 128.073 | 14788.705 | 2299.929 | 124.288 | 118.99× | 0.97× | 179.150 |
| Insertion sort, 2048 bytes | 672.888 | 74963.768 | 10602.157 | 506.944 | 147.87× | 0.75× | 752.030 |
| Sum 100000 bytes | 12.270 | 5187.877 | 685.780 | 14.328 | 362.08× | 1.17× | 22.074 |
| Euclid GCD sum | 4616.883 | 39581.041 | 4944.715 | 4816.600 | 8.22× | 1.04× | 5232.210 |
| 96×96 matrix square | 345.658 | 73497.139 | 9955.749 | 311.618 | 235.86× | 0.90× | 500.117 |

The [runner](kernels.py) pinned Linux x86-64 execution to logical CPU 2
on a shared Intel Xeon Platinum 8573C with Clang 19.1.7. It randomized
both implementation and workload order over 31 rounds after 4 warmups.
All four implementations ran in one process. Timings include Python FFI,
C100 scratch work, input and output staging, runtime checks and output
publication. The reference uses direct byte buffers. Compilation, setup
and validation are outside the timer. No timing threshold runs in CI.

Every return value matched C. The runner also compared the entire sieve
and sorted buffers, verified the input and output sentinel, and checked
independent expected results. The matrix returns a checksum of all dot
products. See [all samples and results](kernel-results.json), the
[pre-change run](move-before.json) and the [first paired run](move-pair.json).
Host load changed during testing. Small differences around parity may
reflect that variation.

## Object code

Each cell shows object bytes / text bytes / relocations to c100_move
using GNU stat, size and readelf. The helper definition itself does not
count. All twelve objects had empty nm -u output.

| Target | Level | Stock | Moves only | Current |
| --- | --- | ---: | ---: | ---: |
| x86-64 | O0 | 31880 / 21838 / 224 | 24600 / 19934 / 0 | 22560 / 17854 / 0 |
| x86-64 | O2 | 23512 / 15126 / 218 | 13688 / 10514 / 0 | 9728 / 7143 / 0 |
| AArch64 | O0 | 31440 / 21036 / 224 | 22704 / 17664 / 0 | 20976 / 15888 / 0 |
| AArch64 | O2 | 22488 / 12216 / 216 | 12904 / 8164 / 0 | 10624 / 6340 / 0 |

## Remaining costs

- **Recursion** still has a checked call tree. The separate
  [instrumented run](kernel_counts.py) counted 2 physical frame entries
  and 170 cleared cells for fib, down from 1,028,458 and 25,711,570.
  Nested calls still consume logical depth and scratch. Before inlining
  one level the [31-round run](kernel-pre-inline.json) measured 2.08× C
  on fib. This was the last kernel above the target.
- **Byte movement** is visible even when the entry immediately returns.
  A [41-round run](kernel-staging.json) used an unknown tag with the
  original buffer sizes. The sum's dispatch and staging median fell from
  21.876 to 3.184 µs, and the sieve's from 43.101 to 6.212 µs. These are
  separate runs. Subtracting medians would not isolate exact copy time.
- **Integer and memory work** remain. The GCD loop still performs dependent
  remainders. Sieve marking and matrix accesses are strided. The six
  optimized kernels each used two physical frames, with no calls to the
  cast or move helpers. The checked casts now lower directly to IR.
- **Eligibility** matters. General aggregates, escaped addresses, other
  call shapes and unsupported loops keep conservative paths. Dynamic
  guards restore checked iteration when a range cannot be proven.
  [Backend notes](../docs/freestanding.md) describe these limits.
  Timings here do not establish performance for the hosted backend,
  AArch64 hardware or arbitrary programs.

## Reproduction

Run from the source tree containing these results. The measured compiler
revision was 8730994. Keep each executable beside its own runtime.

```sh
git worktree add --detach ../stock bcf2b3d
git worktree add --detach ../moves 9627fdb
(cd ../stock && sh bootstrap/stage0.sh)
(cd ../moves && sh bootstrap/stage0.sh)
sh bootstrap/stage0.sh
python3 bench/kernels.py --cpu 2 --compiler stock ../stock/build/c100 \
  --compiler moves ../moves/build/c100 --compiler current build/c100 \
  --rounds 31 --warmup 4 --json build/kernel-results.json
python3 bench/kernels.py --cpu 2 --staging --compiler stock ../stock/build/c100 \
  --compiler current build/c100 --rounds 41 --warmup 5 --json build/staging.json
python3 bench/kernel_counts.py build/c100
for arch in x86_64-pc-linux-gnu aarch64-linux-gnu
do
  for opt in 0 2
  do
    for cc in ../stock/build/c100 ../moves/build/c100 build/c100
    do
      "$cc" build bench/kernels.c100 --freestanding --target "$arch" --opt "$opt" -o build/kernel.o
      stat -c%s build/kernel.o
      size build/kernel.o
      readelf -Wr build/kernel.o | grep -c c100_move || true
      nm -u build/kernel.o
    done
  done
done
```

The x86-64 tests and the AArch64 execution suite require Clang. The
cross-target suite additionally uses LLD and qemu-aarch64. Select an
allowed logical CPU on a different machine.
