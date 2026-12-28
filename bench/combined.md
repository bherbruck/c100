# Paired dispatch benchmark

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
