# Disjoint copies at the transform boundary

The [packed runtime](../runtime/core.c) validates the four caller ranges
before accessing any byte. C99 `restrict` applies separately to input
staging, output initialization and successful copy-back. Clang can omit
redundant alias checks. General `c100_move` still supports overlap.

The [tests](../tools/test_packed.py) compare adjacent subranges of one
allocation in either order, a one-byte overlap, a negative return and
rollback after two stores at both optimization levels.

## Results

In the [six-workload comparison](staging-combined.md), combined text
fell from 5,119 to 4,751 bytes and split text from 6,287 to 5,919.
No object had undefined symbols. Median compilation over seven builds
after a warmup took 383.7 and 393.2 ms for combined, 402.8 and 410.0
ms for split, before and after respectively. Each combined execution
median stayed within 1.26× of optimized C and changed by under 3%.
Other builds were running on this machine. The [raw samples](staging-combined.json)
show substantial variation. There is no clear overall speedup.

The [boundary benchmark](staging.py) returns the first byte and copies
the final input byte to the first output byte when both slices are
nonempty. Empty input returns zero. The [driver](staging_driver.c)
checks the result, input, output and canaries after each batch. Times
are median nanoseconds per call over 31 randomized rounds with eight
warmups per process. Thread CPU time excludes scheduling delays.

| Input / output bytes | CPU before | CPU after | Wall before | Wall after |
| --- | ---: | ---: | ---: | ---: |
| 0 / 0 | 20.32 | 20.26 | 20.89 | 21.30 |
| 1 / 0 | 27.49 | 26.62 | 28.42 | 27.08 |
| 2 / 0 | 26.92 | 27.07 | 27.76 | 27.66 |
| 3 / 0 | 27.77 | 27.26 | 28.95 | 28.66 |
| 7 / 7 | 42.19 | 41.27 | 44.56 | 43.59 |
| 15 / 15 | 45.81 | 45.06 | 47.52 | 46.22 |
| 16 / 16 | 39.03 | 36.64 | 39.19 | 37.28 |
| 31 / 31 | 48.79 | 47.91 | 49.25 | 48.59 |
| 33 / 32 | 40.00 | 38.40 | 42.03 | 39.25 |
| 64 / 64 | 38.81 | 36.37 | 39.01 | 37.50 |
| 128 / 128 | 44.98 | 43.15 | 89.36 | 68.37 |
| 254 / 250 | 68.71 | 70.04 | 68.91 | 70.06 |
| 512 / 512 | 96.46 | 96.51 | 98.08 | 100.06 |
| 1000 / 0 | 66.69 | 65.94 | 66.72 | 66.34 |
| 2048 / 2048 | 277.16 | 274.00 | 283.99 | 282.92 |
| 65536 / 65536 | 9,782.83 | 9,831.20 | 10,111.28 | 9,999.61 |
| 100000 / 0 | 4,867.61 | 4,867.51 | 5,009.13 | 4,950.23 |

See [all samples and runtime hashes](staging-results.json). The
[small matrix sweep](staging-frame.json) still missed the 2× target
for 0×0 and 1×1. Combined medians fell from 27.13 to 25.14 ns and
from 40.12 to 39.57 ns. C took 3.60 and 10.80 ns. Range checks, trap
setup and frame accounting remain even when there is no inner loop.

## Reproduce

Set `OLD` to a separate [0.36](https://github.com/bherbruck/c100/commit/f33d2b8)
installation. This experiment used identical 0.36 stage-zero binaries
next to different `runtime/core.c` sources to isolate the runtime change.
Both ran on an Intel Xeon Platinum 8573C under Linux x86-64 with Clang
19.1.7 and GCC 14.2. Choose logical CPUs available on the host.

```sh
python3 bench/staging.py --before "$OLD/build/c100" --cpu 4 --json build/staging.json
python3 bench/frame_cost.py --before "$OLD/build/c100" --cpu 3 --json build/staging-frame.json
python3 bench/combined.py --compiler before "$OLD/build/c100" --compiler after build/c100 --cpu 3 --rounds 21 --compile-rounds 7 --json build/staging-combined.json --markdown build/staging-combined.md
```

See the [follow-up range measurements](buffer-validation.md) for the cost of validating the four ranges.
