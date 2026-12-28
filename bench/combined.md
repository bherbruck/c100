# Paired dispatch benchmark

See also the [0.30 scratch initialization measurements](frame.md) for matrix dimensions from 0 through 128.

[Issue 4](https://github.com/bherbruck/c100/issues/4) compares two ways to
organize identical loops inside a freestanding byte transform. The
[combined source](combined.c100), [C reference](combined.c) and
[driver](combined_driver.c) are the issue's fixtures. The
[runner](combined.py) generates the split source in a temporary directory,
lifting the five loop bodies into individual functions. Fibonacci is already
a separate function in both versions. The original [kernel benchmark](kernels.py)
uses different fixtures.

## Run

Use Linux x86-64 with Python 3, Clang 19, GCC and GNU binutils. Keep each
compiler in its own build directory with its matching `../runtime/core.c`.
Pick an allowed logical CPU, ideally an idle one. The runner pins itself and
its children to that CPU. By default it uses the first CPU in the affinity set.

```sh
export C100_CLANG="$(command -v clang-19)"
python3 bench/combined.py \
    --compiler before /path/to/old/build/c100 --compiler after build/c100 \
    --cpu 2 --rounds 11 --compile-rounds 5 \
    --json bench/combined-results.json --markdown bench/combined-results.md
```

Omit both `--compiler` options for a single comparison using `build/c100`.
For a quick correctness check, use `--rounds 1 --compile-rounds 1`. Timing
ratios from a single round are unreliable. In a multi-compiler run the speedup
table divides the first compiler's median by each later compiler's median
for the same source. Within each compiler, combined / split above 1 means
the combined transform took longer. The issue's 2× goal is a benchmark
target. There is no timing threshold in the runner.

## Fixtures and checks

| Workload | Input or work | Timed calls per process | Expected return | Output bytes checked |
| --- | --- | ---: | ---: | ---: |
| fib28 | Recursive Fibonacci of 28 | 5 | 317811 | 0 |
| sieve | Sieve below 100000 | 10 | 9592 | 100000 |
| insertion | Sort 2048 bytes and read element 1024 | 5 | 131 | 2048 |
| sum | Sum 100000 bytes including the two header bytes | 100 | 12781826 | 0 |
| gcds | Sum gcd(k, 100000) for k from 1 through 100000 | 3 | 1750000 | 0 |
| square | Square a 96×96 byte matrix, dividing each dot product by 100 | 4 | 145699913 | 0 |

Every process resets the driver's 32-bit linear congruential generator to
seed 42. Insertion uses the stream after the two header bytes. Each C100
variant gets 1,000,000 scratch cells. The C reference operates directly on
the buffers. For every process the runner checks the final return value and
every final output byte against independent Python expectations, including
the sieve flags and sorted byte sequence. A trap, command failure, mismatched
output or undefined symbol stops the run.

## Measurements

* Each round includes every variant once in randomized order using Python's
  `random.Random(5)`. A fresh process performs three warmups and then the
  listed number of timed calls. The driver resets the buffer before each
  call and measures only `run` with `CLOCK_MONOTONIC`, including C100 input
  staging, checks and output commit. The report shows the median and
  nearest-rank p95 of process means in microseconds per call.
* Builds use `c100 build FILE --freestanding --opt 2` or
  `clang -O2 -std=c17 -c`. The runner discards one warmup per variant,
  interleaves fresh compiler invocations and measures wall time through
  object creation. Linking the driver with `gcc -O2 -no-pie` and inspecting
  the last object are outside the build timer.
* Object bytes include all sections. Text bytes sum `.text` and `.text.*`
  from `size -A`. The JSON also records the broader GNU `size` text total.
  Helper counts cover x86-64 PLT32 and PC32 relocations in text sections to
  `rt_*` and `c100_*` symbols. They measure static references, exclude
  metadata and can miss calls resolved locally by the assembler. An absent
  helper has zero counted relocations. All objects must have empty `nm -u`.
* JSON includes machine details, compiler versions and binary hashes, source
  and object hashes, output hashes, all sample series and summaries. The
  generated split source matches the issue script byte for byte with SHA-256
  `384ab90583b1980b92c27a2d7c6f477db0ade4dbe89fdb7ac51fa05138d858a0`.

## Results and remaining costs

[Recorded run](combined-results.md) · [Raw samples](combined-results.json)
· [Storage rules](../docs/freestanding.md#compact-loop-storage)

The run used the 269b464 baseline and the emitter in 13e83c1 on CPU 3,
31 randomized rounds and 11 timed builds per object. Both drivers were
built with GCC using `-O2 -g -Werror`. Timing includes the complete
transform call. Separate copies were built from the two source trees.

The combined function has 353 logical cells and 382 instructions.
The original selector refused frames above 128 cells. A call to
Fibonacci in a disjoint branch also ruled out the loop-only path.
The new plan uses 51 private cells and reserves all 353 logical cells.
The generated LLVM includes a decision comment for each freestanding
function. It records the original size, calls, loops, selected mode,
private count and why each whole or compact plan was declined.
The [two-shape tests](../tools/test_combined.py) compare all output
bytes with C and check rollback, spans on x86-64, alias rejection,
scratch limits and recursive depth. CI checks correctness without
putting a timing threshold on shared runners.

### Independent limits

A [generated IR probe](../tools/test_compact.py) varies one dimension
at a time. It starts with a real byte sum, adds unused cells or true
guards and optionally calls another function on the empty-input path.
Each generated module runs with exact and insufficient scratch. To
capture the emitted LLVM and assembly for both compilers, point OLD at
a separate source checkout of 269b464 with its compiler built.

```sh
python3 tools/test_compact.py "$OLD/build/c100" --baseline "$OLD" --save build/prior
python3 tools/test_compact.py build/c100 --save build/current
```

| Cells | Instructions | Separate call | Prior guarded vector loop | Current guarded vector loop |
| ---: | ---: | --- | --- | --- |
| 127, 128 | 64 | no | yes | yes |
| 129 | 64 | no | no | yes |
| 64 | 511, 512 | no | yes | yes |
| 64 | 513 | no | no | yes |
| 64 | 64 | no | yes | yes |
| 64 | 64 | yes | no | yes |
| 1,024 | 4,096 | yes | no | yes |
| 1,025 | 64 | no | no | yes |
| 64 | 4,097 | no | no | yes |

On Clang 19 x86-64, the optimized sum used a 16-byte LLVM load and a
`psadbw` reduction in assembly. Before the change, the cases just over
each original limit and the disjoint call lacked both. The original
scalar checked path remains available. A separate 256-cell case forces
a descriptor into the last private cell and its length into scratch.

GCD still spends the most time per call and uses a data-dependent
remainder loop. Matrix square had the largest ratio to C, even with
similar times for the two C100 shapes. Neither additional promotion
nor larger frame limits can establish that all remaining checks on
arbitrary input dimensions are redundant. The packed profile limits
and the cost of spilling in blocks with many live values remain areas
for further work.

## Larger frames

After 0.25.1, increasing the number of checked operations exposed a
second limit. The entire program lost packed byte staging if any
function exceeded 1,024 cells or 4,096 instructions. The updated
[analysis](../docs/freestanding.md#compact-loop-storage) uses the
existing IR limits and a heap workspace in the compiler. It leaves the
native private storage budget at 128 cells.

The [size sweep](combined_scale.py) inserts true guards before dispatch,
checks the requested slot counts in the actual IR and runs the same
100,000-byte sum. Each stage must return 12781826 and each object must
have no undefined symbols. Measurements used 21 randomized rounds on
CPU 2, with 100 timed calls after three warmups. Times are medians in
µs per call. [Raw data](combined-scale.json) include object and text
sizes. The 353, 1,023 and 1,024 cell cases already used the compact
path before this change.

| Cells | 6862868 | 6358a4f |
| ---: | ---: | ---: |
| 353 | 5.892 | 5.914 |
| 1,023 | 6.098 | 6.253 |
| 1,024 | 6.186 | 7.247 |
| 1,025 | 540.737 | 5.929 |
| 1,152 | 619.431 | 6.114 |
| 2,400 | 639.649 | 6.572 |

Reproduce with a separate build of 6862868 in PREVIOUS.

```sh
python3 bench/combined_scale.py --compiler before "$PREVIOUS/build/c100" \
    --compiler after build/c100 --cpu 2 --rounds 21 --json build/scale.json
```

The [large source tests](../tools/test_large_frame.py) separate two
reductions with thousands of guards. A second version passes an
address to a helper, forcing ordinary storage. Both versions check
scratch boundaries, trap order and rollback. The cost of high register
pressure, many simultaneously live locals and repeated scratch spills
is outside the scope of this guard-padding experiment.

## Unused declarations

With 0.32 a single array helper could disable compact staging for every
loop, even when nothing called that helper. Reproduce by appending this
declaration to each C100 input.

```c100
u8 spare(){u8[2] pair=[4,5];return pair[1];}
```

The [layout checker](../bootstrap/packed.h) now visits the graph of
validated direct calls from the transform entry. It follows both sides
of branches and checks the descriptor layout before enabling the
one-byte stride. Any incompatible reachable function still requires
ordinary staging for the whole transform. Unreachable declarations
still undergo diagnostics, ownership checks, mandatory proofs, IR
validation and freestanding restrictions.

The [paired report](reach-results.md) compares commit `ce7ae82` with
`999f389` on CPU 2 in a shared Linux VM. The [raw data](reach-results.json)
include input and object hashes, every timing, and static helper
relocation counts. The ordinary test suites ran concurrently. Timing
is evidence for this host. CI checks functional results and layout
selection without a timing threshold.

| Workload | Combined before, µs | Combined after, µs | After / split | After / C |
| --- | ---: | ---: | ---: | ---: |
| Fibonacci | 1,744.781 | 1,772.918 | 1.00× | 1.24× |
| Sieve | 2,425.539 | 305.309 | 0.96× | 0.98× |
| Insertion sort | 10,708.927 | 605.638 | 1.02× | 0.72× |
| Byte sum | 641.177 | 6.263 | 1.05× | 0.75× |
| GCD | 4,979.495 | 4,747.009 | 0.99× | 0.97× |
| Matrix square | 10,888.489 | 494.028 | 0.98× | 1.64× |

Across seven timed builds, combined compile time fell from 385.8 to
278.2 ms at the median and its text shrank from 8,494 to 5,119 bytes.
The split version went from 306.0 to 291.4 ms while its text grew from
5,198 to 6,287 bytes. All objects had zero undefined symbols. On this
toolchain both optimized objects with the helper matched the corresponding
0.32 objects without it byte for byte. The optimization does not reduce
the [fixed cost of short calls](frame.md).

Build each checkout with `sh bootstrap/stage0.sh`. Set OLD to the
absolute path of the 0.32 compiler. From the updated tree run

```sh
python3 tools/test_reach.py build/c100
python3 tools/test_packed.py build/c100
python3 tools/test_compact.py build/c100
python3 bench/combined.py --compiler before "$OLD" --compiler after build/c100 \
    --unused-helper --cpu 2 --rounds 21 --compile-rounds 7 \
    --json build/reach.json --markdown build/reach.md
```

## Scheduling noise

The combined runner reports both elapsed and thread CPU time. Each
measurement uses the same call, checks the same result and compares all
output bytes. The CPU interval encloses both monotonic clock reads.
It excludes time when the thread was descheduled. Use the two metrics
together on a shared build machine. The JSON retains every sample under
`times_us` and `thread_us`, with medians and nearest-rank P95 values
for each. Earlier reports include only elapsed time.
