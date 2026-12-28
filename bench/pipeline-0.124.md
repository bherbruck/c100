# 0.124 standalone integer benchmarks

The installed compiler with full LLVM O2 met the 2× optimized C target
for all 18 workload/layout pairs on both clocks. The largest ratio was
the combined matrix square at 1.82× CPU and 1.86× elapsed. This workload
also had the highest combined/split ratio at 1.49× CPU and 1.52× elapsed.
All six combined/split medians stayed under 2× on both clocks.

The [measurements](pipeline-0.124.json) cover 31 execution rounds and
11 fresh builds on logical CPU 4 of a shared Xeon Platinum 8573C.
Other release builds ran throughout, so scheduling delays affected elapsed
times. Use thread CPU time for the primary comparison. The
[earlier measurements](pipeline-results.md) used different load conditions.
These results establish performance only for these inputs on this host.

## Steady-state calls

Each pair shows median thread CPU / elapsed microseconds per call or the
corresponding ratios. The codegen column uses llc O2 alone. Full uses the
installed optimizer and llc at O2. The split layout uses the same C17
reference as combined. Ratios use unrounded medians.

| Layout | Workload | C17 | Codegen | Full | Codegen / C | Full / C | Full combined / split |
|---|---|---:|---:|---:|---:|---:|---:|
| kernels | fib28 | 1328.46 / 3035.22 | 2502.98 / 8012.12 | 1692.14 / 3777.55 | 1.88 / 2.64 | 1.27 / 1.24 | — |
| kernels | sieve | 141.29 / 139.58 | 415.00 / 413.82 | 146.19 / 145.36 | 2.94 / 2.96 | 1.03 / 1.04 | — |
| kernels | insertion | 844.79 / 852.27 | 2741.69 / 8524.28 | 1022.02 / 1078.29 | 3.25 / 10.00 | 1.21 / 1.27 | — |
| kernels | sum | 12.95 / 12.36 | 11.20 / 10.58 | 14.35 / 13.81 | 0.87 / 0.86 | 1.11 / 1.12 | — |
| kernels | gcds | 4853.30 / 15662.55 | 6282.87 / 18568.07 | 4903.62 / 16136.97 | 1.29 / 1.19 | 1.01 / 1.03 | — |
| kernels | square | 446.55 / 444.98 | 657.97 / 660.45 | 540.27 / 539.04 | 1.47 / 1.48 | 1.21 / 1.21 | — |
| combined | fib28 | 1351.72 / 2875.92 | 2346.45 / 4405.64 | 1683.93 / 3284.12 | 1.74 / 1.53 | 1.25 / 1.14 | 0.98 / 0.95 |
| combined | sieve | 330.20 / 338.60 | 606.90 / 746.52 | 323.10 / 333.09 | 1.84 / 2.20 | 0.98 / 0.98 | 0.96 / 0.94 |
| combined | insertion | 603.18 / 608.81 | 2818.52 / 4406.64 | 605.27 / 656.93 | 4.67 / 7.24 | 1.00 / 1.08 | 0.97 / 0.75 |
| combined | sum | 13.83 / 13.46 | 9.82 / 9.50 | 8.52 / 8.24 | 0.71 / 0.71 | 0.62 / 0.61 | 1.00 / 1.00 |
| combined | gcds | 5114.91 / 13016.65 | 6537.73 / 18490.70 | 5317.85 / 15973.45 | 1.28 / 1.42 | 1.04 / 1.23 | 0.99 / 1.21 |
| combined | square | 525.30 / 527.11 | 660.72 / 669.29 | 957.56 / 981.82 | 1.26 / 1.27 | 1.82 / 1.86 | 1.49 / 1.52 |
| split | fib28 | 1351.72 / 2875.92 | 2348.05 / 5272.84 | 1711.55 / 3458.99 | 1.74 / 1.83 | 1.27 / 1.20 | — |
| split | sieve | 330.20 / 338.60 | 623.44 / 763.55 | 337.41 / 355.48 | 1.89 / 2.25 | 1.02 / 1.05 | — |
| split | insertion | 603.18 / 608.81 | 2761.18 / 3705.06 | 625.13 / 873.47 | 4.58 / 6.09 | 1.04 / 1.43 | — |
| split | sum | 13.83 / 13.46 | 12.24 / 11.95 | 8.52 / 8.25 | 0.89 / 0.89 | 0.62 / 0.61 | — |
| split | gcds | 5114.91 / 13016.65 | 6731.46 / 16068.39 | 5384.92 / 13246.55 | 1.32 / 1.23 | 1.05 / 1.02 | — |
| split | square | 525.30 / 527.11 | 675.73 / 675.09 | 641.79 / 645.82 | 1.29 / 1.28 | 1.22 / 1.23 | — |

## Source to object

Columns show median child CPU / elapsed milliseconds for fresh builds.
Text counts are bytes. The comparison excludes final linking and startup.

| Layout | Codegen ms | Full ms | Codegen text | Full text |
|---|---:|---:|---:|---:|
| kernels | 119.99 / 379.83 | 231.06 / 781.81 | 4464 | 2760 |
| combined | 110.74 / 385.47 | 219.25 / 824.88 | 3488 | 2536 |
| split | 117.03 / 426.59 | 237.13 / 741.33 | 4016 | 2488 |

Codegen alone still exceeds 2× C by thread CPU for insertion sort in
all layouts and the issue 3 sieve. Full O2 cuts insertion time and
text size at the cost of a longer build. The matrix square in the
combined layout is slower under full O2 on this run. The split form
does not show the same increase. Retain both shapes in the tests.

## Reproduction

Use checkout `2c82dc0` with the standalone compiler built from
`0529d5c`, LLVM and Clang 19.1.7, GCC 14.2 and Rust 1.85.1. Choose an
available CPU. The harness validates results, output buffers and the
freestanding objects before timing. See the JSON for hashes, flags,
individual samples and edit timings.

```sh
python3 bench/pipeline.py --cli build/c100-ir-linux-x86_64/bin/c100 \
  --zero build/c100 --compiler-revision 0529d5cb4bc633f239e8a38d3860cc2850192638 \
  --cpu 4 --rounds 31 --build-rounds 11 --edit-rounds 3 \
  --json build/pipeline-0.124.json
```
