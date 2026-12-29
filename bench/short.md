# Short transfers and reduction alignment

[Moving identical machine code](placement.md) identified a link-dependent
performance problem. LLVM 19 estimated the checked reduction would be
cold after repeated validation branches. Asking for alignment alone
left that loop unaligned on the measured x86-64 objects.

The standalone emitter now marks success on transform guards, error
propagation, admission, publication and the guarded scalar reduction
as likely. Static 2000 to 1 branch weights express expected success.
The x86-64 reduction back edge also requests 32-byte
alignment. Both paths remain executable. The observed combined loop
starts at section offset 0x860 and occupies 27 bytes. The split loop
starts at 0x740 and occupies 28. Both sections require 32-byte
alignment. Both loops therefore fit within one 64-byte line at every
permitted placement. Other LLVM versions and workloads may produce
different layouts.

For zero to three input bytes, the wrapper now copies a pair, a
trailing byte, both or neither after validation. It avoids the two
output staging calls for an empty destination. A nonempty output still
uses backup and commit. The [transform suite](../tools/test_seed_transform_native.py)
tests all 25 length pairs through four, including null and protected
page endpoints and a late failing assertion. The tests also check
scratch charges, partial overlaps, bounds, trap order, depth, and the
combined and split threshold variants through 2,400 checks.

## Paired calls

[Raw runs](paired-short-calls.json) used 31 randomized rounds on CPU 3.
Numbers are median thread CPU nanoseconds per full call. Object hashes
match the earlier and current full O2 runs below. Small inputs still
pay for storage, address and overlap checks that the C reference omits.

| Matrix side | Combined before | After | Split before | After | C |
|---:|---:|---:|---:|---:|---:|
| 0 | 18.60 | 14.36 | 18.58 | 13.86 | 3.74 |
| 1 | 25.56 | 22.38 | 25.82 | 21.23 | 10.36 |
| 4 | 113.41 | 118.24 | 118.29 | 114.38 | 93.15 |
| 8 | 576.49 | 578.24 | 573.22 | 571.72 | 491.84 |
| 32 | 25,445.41 | 25,918.07 | 26,792.22 | 25,828.81 | 22,148.63 |
| 64 | 189,626.92 | 195,369.11 | 195,903.66 | 191,638.89 | 165,622.24 |
| 96 | 628,397.73 | 619,752.09 | 624,614.36 | 624,489.09 | 528,851.91 |

Combined and split still cost 3.84× and 3.71× C for empty matrices
and 2.16× and 2.05× for 1×1. The 4×4, 8×8, 32×32 and 64×64 combined
medians increased by up to 4.3%. The paired run measures the whole
change, including the wrapper, branch weights and alignment.

## All six workloads

The [new pipeline run](pipeline-short.json) used the standalone
toolchain built from `1ddce07` with the independent 0.132 C99 control.
It used a shared Xeon Platinum 8573C, CPU 4, LLVM 19.1.7, 31 randomized
rounds and the same [method](pipeline.py) as the
[earlier pipeline run](pipeline-inline.json). Each run has its own C
baseline. Ratios show median thread CPU / wall time. The original
kernels have a separate C reference from the combined and split cases.

| Shape | Workload | Earlier / C | New / C | New combined / split |
|---|---|---:|---:|---:|
| kernels | fib28 | 1.22 / 1.18 | 1.10 / 1.10 | — |
| kernels | sieve | 1.13 / 1.13 | 1.07 / 1.07 | — |
| kernels | insertion | 0.74 / 0.74 | 0.74 / 0.74 | — |
| kernels | sum | 0.87 / 0.88 | 1.00 / 1.02 | — |
| kernels | gcds | 1.02 / 1.00 | 1.02 / 1.10 | — |
| kernels | square | 1.20 / 1.20 | 1.26 / 1.29 | — |
| combined | fib28 | 1.24 / 1.43 | 1.12 / 1.27 | 1.03 / 0.84 |
| combined | sieve | 0.97 / 0.64 | 1.01 / 1.01 | 1.08 / 1.08 |
| combined | insertion | 0.96 / 0.96 | 1.05 / 1.05 | 1.03 / 1.02 |
| combined | sum | 0.80 / 0.77 | 0.72 / 0.71 | 1.12 / 1.13 |
| combined | gcds | 1.05 / 1.11 | 1.03 / 0.91 | 1.00 / 0.97 |
| combined | square | 1.10 / 1.14 | 1.18 / 1.14 | 1.00 / 0.77 |
| split | fib28 | 1.21 / 1.53 | 1.09 / 1.51 | — |
| split | sieve | 1.06 / 0.84 | 0.94 / 0.94 | — |
| split | insertion | 1.02 / 0.98 | 1.02 / 1.03 | — |
| split | sum | 0.62 / 0.59 | 0.64 / 0.62 | — |
| split | gcds | 1.06 / 1.03 | 1.03 / 0.94 | — |
| split | square | 1.16 / 1.25 | 1.19 / 1.49 | — |

All 18 full O2 pairs were inside 2× on both clocks. Codegen alone
still exceeded 2× CPU on sieve in the original and insertion in all
three shapes, reaching 4.51× on split insertion. Elapsed ratios also
exceeded 2× on combined and split fib28. This shared host has noisy
wall times, especially when the compiler suites run concurrently.

## Build cost

Eleven fresh builds per configuration followed one warmup. Median
millisecond values include process launch. All six full O2 objects
had no undefined symbols. The earlier and current numbers come from
separate sessions and do not establish a compiler speedup.

| Shape | Text bytes before → after | Child CPU ms before → after | Elapsed ms before → after |
|---|---:|---:|---:|
| kernels | 2712 → 2488 | 238.83 → 218.96 | 505.42 → 553.06 |
| combined | 2456 → 2616 | 219.92 → 211.58 | 503.92 → 514.38 |
| split | 2616 → 2552 | 239.18 → 224.16 | 537.78 → 571.27 |

## Reproduce

Use two standalone installations at commits `553c05d` and `1ddce07`.
The pipeline also needs a stage-zero executable, Clang, Clang++, GCC,
Rust and LLVM tools on PATH. Select available CPU IDs.

```sh
python3 bench/admission.py --before "$before/bin/c100-ir" "$after/bin/c100-ir" \
    --cpu 3 --rounds 31 --json build/paired-short-calls.json
python3 bench/pipeline.py --cli "$after/bin/c100" --zero "$zero" \
    --cpu 4 --rounds 31 --build-rounds 11 --json build/pipeline-short.json
```
