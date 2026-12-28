# Checked bodies after moving guards and scalar storage

The combined square workload fell from 43.23× C to 1.88× C using the
LLVM optimization pipeline. The split version also measured 1.88×.
The sum still took 3.56–4.61× C across layouts, and the individual
sieve and square workloads remained over 2×. Without the optional
optimizer even the improved sum took 9.94–12.43× C.

## What changed

0.56 emitted a reporting call for every guard. A successful check in
0.57 just branches. Failure still carries its code and byte interval
to the fatal reporter. Scalar variables now have a slot per invocation,
initialized each time their declaration executes. Only loops with dynamic
storage need stack restores. Short-circuit expressions use a phi node at
the join. These changes let LLVM promote counters and accumulators to
registers and remove proven redundant checks. The integer sum still has
a loop-carried overflow branch. Each byte still occupies eight bytes.

## Method and scope

Use the [baseline procedure](direct-results.md) with the same
[runner](direct.py) from commit `2a5b8ac`. Build the stream compiler from
`adfdbc2` for the baseline and `2a5b8ac` for the new measurements.
Both use LLVM 19.1.7 and GNU ld 2.44. The raw [before](direct-results.json)
and [after](direct-frames.json) files include compiler and runner hashes,
three warm-ups, 21 timed calls per case on logical CPU 2, full timing
samples and input and output checksums. Source data and reference outputs
match across reports. These runs took place separately on a shared machine.
Use repeat measurements for small differences.

The table divides median thread CPU time by that run's Clang -O2 median.
The llc columns use llc -O=2 alone. The opt columns also run
`opt -passes='default<O2>'` first. All timings use the private checked
entry, excluding public ABI validation, input conversion and staging.
The combined and split layouts share a C baseline within each run.

| Layout and workload | llc before | llc after | opt before | opt after |
|---|---:|---:|---:|---:|
| kernels / fib28 | 8.43× | 2.23× | 3.03× | 1.77× |
| kernels / sieve | 26.47× | 5.18× | 7.40× | 2.23× |
| kernels / insertion | 27.75× | 2.86× | 14.22× | 0.70× |
| kernels / sum | 101.44× | 12.43× | 12.23× | 4.61× |
| kernels / gcds | 1.18× | 1.03× | 1.00× | 1.01× |
| kernels / square | 95.17× | 7.79× | 33.51× | 2.28× |
| combined / fib28 | 8.56× | 2.23× | 2.98× | 1.83× |
| combined / sieve | 7.66× | 2.18× | 2.49× | 1.06× |
| combined / insertion | 32.14× | 4.23× | 16.94× | 1.97× |
| combined / sum | 107.35× | 9.94× | 24.51× | 3.56× |
| combined / gcds | 1.38× | 1.29× | 1.08× | 1.03× |
| combined / square | 109.65× | 7.40× | 43.23× | 1.88× |
| split / fib28 | 8.66× | 2.24× | 2.91× | 1.85× |
| split / sieve | 7.54× | 2.17× | 3.01× | 1.05× |
| split / insertion | 33.90× | 4.58× | 17.27× | 1.98× |
| split / sum | 112.28× | 10.00× | 12.15× | 3.74× |
| split / gcds | 1.53× | 1.09× | 1.02× | 1.03× |
| split / square | 115.83× | 7.51× | 13.45× | 1.88× |

## Build costs

Object text size is in bytes. Time is median child CPU milliseconds for
five builds including frontend, optional optimizer, code generation and
link. Stream compiler construction is outside the timing.

| Layout and pipeline | Bytes before | Bytes after | ms before | ms after |
|---|---:|---:|---:|---:|
| combined/llc | 3638 | 3254 | 46.1 | 43.6 |
| combined/opt | 2517 | 1375 | 77.8 | 76.6 |
| kernels/llc | 4422 | 4166 | 49.5 | 51.1 |
| kernels/opt | 2524 | 1408 | 104.3 | 82.9 |
| split/llc | 4038 | 3862 | 51.5 | 48.7 |
| split/opt | 2155 | 1330 | 87.5 | 82.3 |
