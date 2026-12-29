# Inlining the freestanding argument checks

The compiler now asks LLVM to inline the C100 function that validates
the scratch budget, pointer extents and disjointness before a transform
runs. This keeps the ABI, traps and all six overlap checks intact.
The change affects code layout even in a matrix loop far from the
wrapper. We measured the effect without changing the benchmark source
or the order of floating point or integer operations.

## Isolating the call site

We compiled the same IR three times using LLVM 19.1.7. The only difference
was the call attribute on `@admit44`. The [31-round comparison](admission-inline.json)
randomized execution order on CPU 3. Times are median thread CPU
nanoseconds per matrix call. Each call checks the result.

| Side | C | Combined default | Combined noinline | Combined alwaysinline | Split default | Split noinline | Split alwaysinline |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 4.18 | 20.34 | 23.76 | 20.90 | 20.42 | 23.65 | 20.11 |
| 1 | 11.18 | 28.41 | 31.00 | 27.32 | 27.18 | 31.16 | 27.41 |
| 4 | 102.11 | 123.20 | 130.71 | 122.46 | 136.33 | 133.85 | 125.31 |
| 8 | 536.54 | 627.72 | 639.65 | 619.00 | 777.81 | 644.24 | 612.67 |
| 32 | 24,127.53 | 27,365.46 | 28,589.13 | 27,171.14 | 40,139.67 | 29,565.85 | 28,765.77 |
| 64 | 179,557.50 | 202,222.39 | 211,338.05 | 206,522.18 | 305,322.92 | 211,314.87 | 210,074.39 |
| 96 | 550,273.36 | 657,272.36 | 669,551.82 | 664,588.73 | 1,067,292.27 | 692,284.00 | 677,645.55 |

At side 96 the split median fell 36.5% while combined rose 1.1%.
Both forced choices helped the large split case. Keeping the function
out of line cost more on empty input. Even with inlining, side zero
and side one still miss the 2× target. The tiny cases pay the fixed
cost of validation, staging, checks and publication on every call.

## Full pipeline

The [earlier run](admission-new.json) and [new run](pipeline-inline.json)
used separate sessions on CPU 4 of a shared machine. The optimized
combined and split object hashes match the default and alwaysinline
objects above, respectively. Ratios below are median CPU / elapsed
against optimized C for 31 rounds. The last column compares the two
new layouts. All 18 full O2 pairs stayed within 2×. The codegen-only
path still exceeded 2× CPU for insertion in every layout and sieve
in the original kernels.

| Layout | Workload | Earlier / C | New / C | New combined / split |
|---|---|---:|---:|---:|
| kernels | fib28 | 1.20 / 1.19 | 1.22 / 1.18 | — |
| kernels | sieve | 1.12 / 1.12 | 1.13 / 1.13 | — |
| kernels | insertion | 1.18 / 1.18 | 0.74 / 0.74 | — |
| kernels | sum | 0.90 / 0.90 | 0.87 / 0.88 | — |
| kernels | gcds | 1.01 / 1.00 | 1.02 / 1.00 | — |
| kernels | square | 1.38 / 1.38 | 1.20 / 1.20 | — |
| combined | fib28 | 1.24 / 1.19 | 1.24 / 1.43 | 1.02 / 0.93 |
| combined | sieve | 1.21 / 1.23 | 0.97 / 0.64 | 0.91 / 0.76 |
| combined | insertion | 1.01 / 0.98 | 0.96 / 0.96 | 0.95 / 0.98 |
| combined | sum | 0.71 / 0.69 | 0.80 / 0.77 | 1.29 / 1.31 |
| combined | gcds | 1.04 / 1.10 | 1.05 / 1.11 | 1.00 / 1.07 |
| combined | square | 1.20 / 1.20 | 1.10 / 1.14 | 0.95 / 0.91 |
| split | fib28 | 1.27 / 1.34 | 1.21 / 1.53 | — |
| split | sieve | 1.24 / 1.27 | 1.06 / 0.84 | — |
| split | insertion | 1.04 / 1.05 | 1.02 / 0.98 | — |
| split | sum | 0.90 / 0.90 | 0.62 / 0.59 | — |
| split | gcds | 1.02 / 1.19 | 1.06 / 1.03 | — |
| split | square | 1.71 / 1.80 | 1.16 / 1.25 | — |

Full O2 object generation used 11 fresh builds per configuration.
Each optimized object gained 32 text bytes. None had undefined symbols.

| Layout | Text bytes before / after | Median CPU ms before / after | Median wall ms before / after |
|---|---:|---:|---:|
| kernels | 2680 / 2712 | 248.87 / 238.83 | 599.37 / 505.42 |
| combined | 2424 / 2456 | 225.70 / 219.92 | 561.26 / 503.92 |
| split | 2584 / 2616 | 237.29 / 239.18 | 601.67 / 537.78 |

See [frame thresholds](check-frames.md) for the independent slot count
and tests with a late trap, insufficient scratch and output rollback
on x86-64 and AArch64. The measured speedups depend on LLVM and CPU.

## Reproduction

Use the 0.126 standalone package in a private directory. Rebuild
`bin/c100-ir` from `22c2a5a` with the two passes described in the
[compiler edit comparison](live-words.md). Set `ENGINE` to its
`bin/c100`, `ZERO` to the 0.126 cold driver and put LLVM 19 tools,
GCC, Clang and Rust on the search path. The [earlier run](admission.md)
describes the baseline. The call site experiment used the default
attribute as its starting point. The script accepts either starting
point and reproduced the hashes of all six variants.

```sh
python3 bench/admission.py "$ENGINE-ir" --rounds 31 --cpu 3 --json build/call.json
python3 bench/pipeline.py --cli "$ENGINE" --zero "$ZERO" --compiler-revision 22c2a5a --cpu 4 --rounds 31 --build-rounds 11 --edit-rounds 3 --json build/pipeline.json
```

See [loop placement](placement.md) for a controlled measurement of the same machine code at different link addresses.
