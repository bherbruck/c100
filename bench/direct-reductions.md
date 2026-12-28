# Direct byte storage and guarded reductions

With LLVM optimization the three sum medians went from 3.62–5.08×
Clang's runtime to 0.99–1.01×. Sieve improved in all three layouts.
The combined and split matrix loops are within 3% of each other.
**The 2× target is still open.** Two matrix measurements exceeded it
slightly. These loops multiply strided values and still check both the
offsets and the running totals. A fast path would need separate proofs
of the address range and the accumulator bound. Without the opt pass
even the improved byte sum takes more than 3× C.

## Paired measurements

The [raw data](direct-reductions.json) compare the [0.57 baseline](direct-frames.md)
and the new layout plus [bounded reduction](../docs/seed-native.md#bounded-slice-reductions).
The [layout-only run](packed-results.md) kept per-element overflow checks.
Run these with the same [driver](direct.py) at commit `0d19cc1`. Build
the two stream compilers with llc -O=0 from `2a5b8ac` and `0d19cc1`.
The source for the latter was measured before the version bump.

```sh
python3 bench/direct.py --stream build/before --packed-stream build/after \
    --cpu 2 --rounds 21 --json build/results.json
```

The driver checks the compiler's stride marker, the result and both
buffers. Logical inputs are identical. Both versions keep the original
checked operations available for unsafe bounds. Ratios use median
thread CPU time for 21 rounds with three warm-ups on logical CPU 2
against Clang 19.1.7 -O2. The llc columns use llc -O=2. The opt columns
run LLVM's default O2 pipeline first. The reference column is in
microseconds per call. Timings cover checked functions called through a
private bridge. Public ABI validation, copying and rollback are outside
the measurement. Small differences can vary across runs.

| Case | C μs | llc before | llc after | opt before | opt after |
|---|---:|---:|---:|---:|---:|
| kernels / fib28 | 897.10 | 2.82× | 2.81× | 1.92× | 1.90× |
| kernels / sieve | 92.90 | 7.37× | 5.49× | 2.61× | 1.39× |
| kernels / insertion | 549.45 | 3.60× | 3.82× | 0.88× | 0.84× |
| kernels / sum | 9.56 | 9.99× | 3.19× | 5.08× | 0.99× |
| kernels / gcds | 4457.94 | 1.04× | 1.29× | 1.02× | 1.01× |
| kernels / square | 256.55 | 9.16× | 8.49× | 2.10× | 2.06× |
| combined / fib28 | 892.31 | 2.85× | 2.85× | 1.92× | 1.93× |
| combined / sieve | 232.53 | 2.83× | 2.40× | 1.26× | 1.00× |
| combined / insertion | 459.12 | 4.23× | 4.39× | 1.36× | 1.02× |
| combined / sum | 9.56 | 20.35× | 3.20× | 3.62× | 0.99× |
| combined / gcds | 4794.76 | 1.21× | 1.25× | 0.97× | 0.99× |
| combined / square | 268.38 | 8.50× | 8.21× | 2.05× | 1.98× |
| split / fib28 | 892.31 | 2.83× | 2.89× | 1.91× | 1.95× |
| split / sieve | 232.53 | 2.61× | 2.22× | 1.36× | 0.97× |
| split / insertion | 459.12 | 4.36× | 4.79× | 1.36× | 1.02× |
| split / sum | 9.56 | 9.98× | 3.20× | 3.70× | 1.01× |
| split / gcds | 4794.76 | 1.04× | 1.24× | 0.99× | 0.99× |
| split / square | 268.38 | 8.30× | 8.58× | 2.04× | 2.02× |

## Object text and compilation

Each cost is the median child CPU time across five builds, including
the frontend, LLVM passes, code generation and link. With opt, the
combined and split versions have the same text size in this run.

| Build | Bytes before | Bytes after | ms before | ms after |
|---|---:|---:|---:|---:|
| kernels / llc | 4166 | 4086 | 51.1 | 51.2 |
| kernels / opt | 1408 | 1461 | 84.5 | 82.9 |
| combined / llc | 3254 | 3350 | 43.4 | 43.7 |
| combined / opt | 1375 | 1557 | 78.9 | 74.0 |
| split / llc | 3862 | 3750 | 49.0 | 48.2 |
| split / opt | 1330 | 1557 | 85.4 | 87.7 |
