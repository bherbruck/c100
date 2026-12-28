# End-to-end transform benchmarks

In the first paired run, all 18 workload medians met the 2× optimized C target in the direct
build **with LLVM optimization** on this machine. The slowest ratio was
1.89× C by thread CPU time and 1.95× C by wall time. With llc alone,
several workloads still exceeded 2× C, particularly insertion sort and
the contiguous sum. These results are specific to the inputs, machine
and toolchain. The target concerns medians, with no latency guarantee
for individual calls. The [follow-up](#follow-up-on-cached-bounds)
met the target for all 18 CPU medians and 17 of 18 wall medians.
The [byte sum and staging run](#byte-sums-and-abi-staging) after
recursive expansion met the target for all 18 medians on both clocks.

Both direct compilers use the public `c100_transform` ABI in
[runtime/core.h](../runtime/core.h). Timing includes validation,
input and output staging, scratch and depth checks, arithmetic, bounds
checks and output publication. The optimized C references have direct
access to caller buffers. Earlier [checked-body measurements](direct-results.md)
excluded the ABI costs.

## Runtime

The tables report median thread CPU microseconds per call. Stage 0 is
the C99 bootstrap compiler at version 0.58 with `--freestanding --opt 2`.
The direct compilers are `781adb9` before and `3898174` after
[guarded loop and call shortcuts](../docs/freestanding.md#checked-loop-and-call-shortcuts).
The llc columns use `llc -O=2` on the emitted LLVM. The opt columns
also run `opt -passes='default<O2>'` first. Both ratios compare the
optimized direct build with Clang on the corresponding clock.
Lower ratios are better.

The [raw measurements](transform-results.json) include individual clocks,
p95, tool versions, compiler and source hashes, outputs, object metadata
and build stage timings. The [runner](transform.py) pins the parent and
children to logical CPU 2 on an Intel Xeon Platinum 8573C. It uses Clang,
llc and opt 19.1.7 and GCC 14.2.0. Each workload has 31 randomized rounds.

### Issue 3 kernels

The original [ctypes harness](kernels.py) runs four warmups and uses
262,144 scratch cells. It resets each output outside the timed region
and checks the input, every output byte, the end guard and the result.
The runner independently verifies expected values. The C reference
uses Clang `-O2 -std=c99 -shared -fPIC` and all calls include ctypes
and timing overhead.

| Workload | C | Stage 0 | llc before | llc after | opt before | opt after | CPU / C | Wall / C |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| fib28 | 1,342.05 | 1,366.59 | 4,226.30 | 2,969.56 | 2,989.13 | 2,535.12 | 1.89× | 1.90× |
| sieve | 136.46 | 146.24 | 661.82 | 646.75 | 251.11 | 252.84 | 1.85× | 1.95× |
| insertion | 781.32 | 590.33 | 2,663.88 | 2,659.20 | 598.44 | 623.85 | 0.80× | 0.80× |
| sum | 13.70 | 12.73 | 105.76 | 110.18 | 19.38 | 18.66 | 1.36× | 1.38× |
| gcds | 4,712.95 | 4,686.47 | 6,577.54 | 6,083.25 | 4,656.05 | 4,721.54 | 1.00× | 1.01× |
| square | 436.61 | 451.97 | 3,256.35 | 661.75 | 1,057.90 | 543.57 | 1.24× | 1.24× |

### Issue 4 combined dispatch

The unchanged [driver](combined_driver.c) and [measurement loop](combined.py)
use one million scratch cells, three warmups per process and respectively
5, 10, 5, 100, 3 and 4 timed repetitions per workload. Each sample is
the mean per call for that process. The harness verifies the returned
value and complete final output against the expected data. The same
GCC-built driver calls Clang `-O2 -std=c17` or a freestanding object.

| Workload | C | Stage 0 | llc before | llc after | opt before | opt after | CPU / C | Wall / C |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| fib28 | 1,353.94 | 1,391.25 | 3,949.13 | 2,833.96 | 3,513.67 | 2,478.72 | 1.83× | 1.83× |
| sieve | 340.34 | 312.96 | 761.98 | 769.18 | 329.41 | 346.21 | 1.02× | 1.01× |
| insertion | 641.48 | 630.99 | 2,869.05 | 2,832.19 | 1,117.69 | 629.80 | 0.98× | 0.98× |
| sum | 13.79 | 10.70 | 109.63 | 107.34 | 18.23 | 17.50 | 1.27× | 1.26× |
| gcds | 4,978.56 | 5,119.92 | 6,391.82 | 6,543.84 | 5,219.70 | 5,155.56 | 1.04× | 1.04× |
| square | 280.64 | 389.63 | 2,317.53 | 485.08 | 576.36 | 460.40 | 1.64× | 1.64× |

### Issue 4 split dispatch

The split variant uses the same C baseline, inputs, driver and clocks.
The existing `split_program` extracts helper functions without changing
the loop bodies.

| Workload | C | Stage 0 | llc before | llc after | opt before | opt after | CPU / C | Wall / C |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| fib28 | 1,353.94 | 1,391.24 | 3,971.27 | 2,877.75 | 3,521.43 | 2,472.89 | 1.83× | 1.81× |
| sieve | 340.34 | 327.74 | 759.67 | 746.90 | 328.80 | 328.31 | 0.96× | 0.96× |
| insertion | 641.48 | 628.83 | 2,837.72 | 2,868.37 | 624.20 | 635.47 | 0.99× | 0.97× |
| sum | 13.79 | 10.29 | 109.65 | 109.39 | 17.12 | 18.36 | 1.33× | 1.32× |
| gcds | 4,978.56 | 5,147.39 | 6,471.33 | 6,721.19 | 5,208.26 | 5,222.93 | 1.05× | 1.05× |
| square | 280.64 | 423.40 | 2,293.51 | 521.19 | 566.49 | 503.27 | 1.79× | 1.79× |

## Build costs

Median milliseconds across 11 measured object builds following one
warmup in randomized order. The runner records elapsed time and summed
child CPU time, including compiler launch. Timing ends at the object,
before linking the benchmark caller. The kernels C object here uses
the same C flags with `-c` in place of `-shared`. Its text excludes a
libc `memset` dependency. All C100 objects had empty `nm -u` output.

| Source | Build | Text bytes | Object bytes | Child CPU ms | Wall ms |
| --- | --- | ---: | ---: | ---: | ---: |
| kernels | C | 980 | 2528 | 68.42 | 90.11 |
| combined | C | 1188 | 2720 | 69.85 | 91.40 |
| kernels | stage0 | 6813 | 9864 | 286.08 | 362.31 |
| kernels | before-llc | 3156 | 4872 | 66.81 | 86.99 |
| kernels | before-opt | 2302 | 3128 | 150.55 | 213.99 |
| kernels | after-llc | 3444 | 5176 | 69.71 | 92.57 |
| kernels | after-opt | 2494 | 3320 | 154.49 | 205.51 |
| combined | stage0 | 4989 | 7216 | 268.87 | 317.95 |
| combined | before-llc | 2324 | 3600 | 55.87 | 77.74 |
| combined | before-opt | 2088 | 2640 | 131.90 | 164.21 |
| combined | after-llc | 2628 | 3912 | 58.41 | 80.33 |
| combined | after-opt | 2391 | 2944 | 140.69 | 183.72 |
| split | stage0 | 6157 | 9200 | 287.26 | 394.20 |
| split | before-llc | 2916 | 4640 | 61.99 | 79.74 |
| split | before-opt | 2103 | 3104 | 145.00 | 201.23 |
| split | after-llc | 3172 | 4904 | 68.18 | 96.08 |
| split | after-opt | 2423 | 3424 | 153.76 | 194.30 |

## Interpretation and limits

* The guarded product loop brings the kernels square from 7.46× to
  1.52× C even with llc alone. The optimized version fell from 2.42×
  to 1.24×. The check covers both final indices and the accumulator
  before entering the fast loop. The original checked path handles
  possible overflow, short slices and all other failed guards.
* Small recursive calls previously entered a frame and read the nested
  status for each base case. A guarded identity return reduced optimized
  Fibonacci from 2.23× to 1.89× C in kernels. A depth or scratch failure
  still takes the original callee path. Contracts exclude the shortcut.
* The new optimized objects add 192–320 text bytes. LLVM optimization
  takes roughly twice the compile CPU time of llc alone. LLVM retains
  a per-element overflow branch in the kernels sieve when the source
  compares the index with a cached length. The contiguous sum still
  pays for a separate input copy. Other timing changes can reflect
  code layout, optimizer decisions and host contention. This run
  cannot isolate them.
* The [direct ABI suite](../tools/test_seed_transform_native.py)
  independently checks both architectures, including dirty scratch,
  exact frame limits, depth ties, signed accumulation, maximum-width
  index arithmetic, trap ordering, guard retention and rollback.

## Reproduce

Use the two static stream compilers built from the revisions above.
Both were built with llc at O0 on Linux x86-64. Provide the stage-zero
0.58 driver with its matching runtime and make LLVM 19, GCC, GNU nm
and size available. From the source checkout, run

```sh
mkdir -p build
python3 bench/transform.py --zero /path/to/0.58/c100 \
  --before /path/to/781adb9/stream --after /path/to/3898174/stream \
  --cpu 2 --rounds 31 --build-rounds 11 --json build/transform-results.json
```

## Follow-up on cached bounds

The sieve saves the output length in a local variable. Its final count
therefore missed the guarded sum for a comparison against `slice.len`.
A [second paired run](transform-bounds.json) compares `3898174` with
`6b97d01`, which also accepts an invariant `usize` binding or literal
and checks the nonempty range against the actual slice length. It uses
the same 31 timing rounds, 11 build rounds, harnesses and machine.

The kernels sieve dropped from 259.03 to 217.29 µs per call with opt,
a 16% reduction. The optimized object gained 64 text bytes. The table
shows kernel medians in thread CPU microseconds.

| Workload | C | Stage 0 | llc before | llc after | opt before | opt after | CPU / C | Wall / C |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| fib28 | 1,266.45 | 1,350.26 | 2,861.20 | 2,514.98 | 2,027.40 | 1,999.89 | 1.58× | 1.58× |
| sieve | 126.83 | 140.99 | 722.93 | 576.65 | 259.03 | 217.29 | 1.71× | 1.72× |
| insertion | 771.35 | 575.10 | 2,589.76 | 2,635.38 | 488.65 | 563.14 | 0.73× | 0.73× |
| sum | 12.70 | 12.59 | 94.36 | 96.57 | 17.41 | 17.26 | 1.36× | 1.37× |
| gcds | 4,624.96 | 4,666.74 | 5,841.45 | 5,960.55 | 4,630.95 | 4,661.27 | 1.01× | 1.01× |
| square | 413.28 | 411.19 | 628.97 | 609.19 | 505.54 | 474.72 | 1.15× | 1.16× |

Across the three layouts, all 18 optimized CPU medians were within
1.94× C on this run. **17 of 18 wall medians met 2× C.** Combined
Fibonacci measured 2.007× C by wall time and 1.940× C by CPU time.
The combined and split object hashes each matched their respective
pre-change hashes in both pipelines. They illustrate the timing
variation possible even on identical code. Reproduce this comparison
with the command above using the `3898174` stream for `--before` and
the `6b97d01` stream for `--after`.

## Small recursive calls

The next [paired run](transform-recursion.json) used the same harness
and settings with the `6b97d01` stream before and `a048f73` after.
Bounded expansion of small unary integer recurrences reduced the cost
of entering a native frame. The maximum optimized ratio across all
18 workloads was 1.36× C on both clocks. Fibonacci now meets the target
even with llc alone. Sieve, insertion sort and the contiguous sum still
exceed 2× C in the llc-only build.

Fibonacci medians below are thread CPU microseconds per call. The two
ratio columns compare the new optimized object to the C reference on
the corresponding clock.

| Layout | C | llc before | llc after | opt before | opt after | CPU / C | Wall / C |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| kernels | 902.53 | 2,011.74 | 1,627.80 | 1,359.01 | 1,084.08 | 1.20× | 1.20× |
| combined | 1,234.94 | 2,613.13 | 2,187.36 | 2,340.95 | 1,515.97 | 1.23× | 1.23× |
| split | 1,234.94 | 2,681.91 | 2,267.82 | 2,303.92 | 1,538.87 | 1.25× | 1.25× |

Expansion has a code size cost. Optimized text sizes in bytes and
median object build CPU times in milliseconds follow.

| Layout | Text before | Text after | CPU ms before | CPU ms after |
| --- | ---: | ---: | ---: | ---: |
| kernels | 2558 | 2894 | 152.10 | 159.64 |
| combined | 2391 | 2727 | 146.92 | 138.37 |
| split | 2423 | 2759 | 134.69 | 167.13 |

## Byte sums and ABI staging

The [paired run](transform-vector.json) compares `a048f73` with `41acebc`
using the same ABI, runner and settings. The new compiler transfers
validated data in groups of 16 bytes and emits a horizontal reduction
for [guarded byte sums](../docs/freestanding.md#checked-loop-and-call-shortcuts).
The two costs interact because every input byte also passes through
scratch. For x86-64, llc selected `psadbw` to sum groups of bytes.

The sum rows give median thread CPU microseconds per call. The last
two columns compare the new optimized object to C on each clock.

| Layout | C | llc before | llc after | opt before | opt after | CPU / C | Wall / C |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| kernels | 9.39 | 59.86 | 6.98 | 11.65 | 7.48 | 0.80× | 0.78× |
| combined | 8.92 | 64.28 | 6.32 | 11.18 | 7.84 | 0.88× | 0.87× |
| split | 8.92 | 67.44 | 6.23 | 10.40 | 5.66 | 0.63× | 0.63× |

Text sizes in bytes and median object build CPU times in milliseconds
include the single shared transfer function.

| Layout | Pipeline | Text before | Text after | CPU ms before | CPU ms after |
| --- | --- | ---: | ---: | ---: | ---: |
| kernels | llc | 4292 | 4464 | 79.77 | 80.25 |
| kernels | opt | 2894 | 2744 | 163.74 | 164.90 |
| combined | llc | 3380 | 3488 | 67.38 | 70.34 |
| combined | opt | 2727 | 2520 | 155.49 | 154.03 |
| split | llc | 3924 | 4032 | 75.75 | 77.82 |
| split | opt | 2759 | 2472 | 164.84 | 165.68 |

All 18 optimized medians remained within 1.60× C on both clocks.
Fibonacci measured 1.19×, 1.41× and 1.34× C on thread CPU for kernels,
combined and split. The largest regression was optimized split insertion
sort, from 1.02× to 1.60×. Disassembly shows the same six instructions
in its inner loop at different offsets. Code layout is a possible
contributor. This run does not isolate a cause.

With llc alone, sums fell from 6.37–7.56× to 0.70–0.74× C on thread CPU.
Insertion sort across the three layouts and the kernels sieve still took
more than 2× C. Their inner loops retain stack traffic for mutable locals
in the llc-only objects. The optimized pipeline can keep those counters
in registers and eliminate redundant checks.
