# Packed byte arrays in direct LLVM

Reducing the byte stride from eight to one lowered median optimized sum
time by 7–16% across these three layouts. Sum still took 3.00–4.53× the
time of optimized C. Packing alone leaves a scalar dependency on every
iteration. In the kernels loop LLVM 19 emitted `movzbl`, `addl` and
`jo` in both builds. The pointer increment shrank from eight bytes to one,
but the overflow branch still runs for every value. A further optimization
would need to prove the addition safe or keep a checked fallback.

## Paired body timings

The [runner](direct.py) compares the direct compiler at `2a5b8ac` with
the packed compiler in this change, including its freestanding
`"no-builtins"` function attribute. That attribute keeps LLVM from
introducing an external `memset` in the packed sieve. This experiment
measures the two compiler builds together with their storage layouts.
It does not isolate the effect of any single instruction.

As in the [earlier experiment](direct-results.md), the test-only bridge
calls checked internal bodies at depth zero. Both sides exclude public
ABI conversion and transactional staging. A 100,000-byte slice spans
800,000 bytes in the baseline, 100,000 bytes in both packed C100 and C.
The runner resets each input and output, then checks each result, every
input and output byte and the guards outside the timed interval.

Values are median thread CPU microseconds per call over 21 randomized
rounds following three warmups, pinned to CPU 2 on an Intel Xeon Platinum
8573C. C uses Clang 19 with `-O2`. The llc columns use LLVM 19 with
`-O=2`. The opt columns also apply `default<O2>` before llc. The final
column divides packed opt time by C time. Shared machine timings vary.
The [samples](packed-results.json) include all wall and CPU measurements,
compiler and input hashes, tool versions, returns and build stages.

| Source | Workload | C | llc | Packed llc | opt | Packed opt | Packed opt / C |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| kernels | fib28 | 1,150.54 | 2,981.86 | 2,906.47 | 2,267.89 | 2,347.56 | 2.04× |
| kernels | sieve | 126.46 | 725.60 | 561.51 | 290.12 | 170.65 | 1.35× |
| kernels | insertion | 676.54 | 2,402.75 | 2,511.31 | 575.88 | 556.09 | 0.82× |
| kernels | sum | 10.35 | 131.29 | 148.07 | 53.70 | 46.93 | 4.53× |
| kernels | gcds | 4,613.76 | 4,664.00 | 4,645.83 | 4,670.05 | 4,651.61 | 1.01× |
| kernels | square | 377.88 | 2,895.53 | 2,716.81 | 893.93 | 642.20 | 1.70× |
| combined | fib28 | 1,159.86 | 2,905.98 | 2,771.59 | 2,025.86 | 1,990.42 | 1.72× |
| combined | sieve | 297.63 | 728.77 | 561.20 | 348.30 | 309.67 | 1.04× |
| combined | insertion | 577.97 | 2,456.49 | 2,366.88 | 994.33 | 590.68 | 1.02× |
| combined | sum | 13.74 | 157.20 | 176.77 | 48.99 | 41.27 | 3.00× |
| combined | gcds | 4,872.15 | 6,313.14 | 6,113.56 | 5,051.05 | 5,023.65 | 1.03× |
| combined | square | 501.88 | 3,621.77 | 3,135.07 | 776.48 | 812.92 | 1.62× |
| split | fib28 | 1,159.86 | 2,989.52 | 2,750.93 | 2,127.22 | 1,830.86 | 1.58× |
| split | sieve | 297.63 | 679.86 | 545.75 | 337.63 | 267.15 | 0.90× |
| split | insertion | 577.97 | 2,477.26 | 2,505.36 | 1,005.03 | 576.51 | 1.00× |
| split | sum | 13.74 | 137.00 | 134.58 | 54.15 | 50.50 | 3.68× |
| split | gcds | 4,872.15 | 5,364.89 | 5,222.50 | 4,978.26 | 5,009.18 | 1.03× |
| split | square | 501.88 | 3,210.96 | 3,516.47 | 913.41 | 677.52 | 1.35× |

The packed llc-only kernels and combined sum regressed on this run. The
optimized kernels sieve fell from 2.29× to 1.35× C, while optimized kernels
Fibonacci moved from 1.97× to 2.04× C. Timing close to the target needs
repeat measurements. No across-the-board 2× claim follows from this run.

## Build costs

Object text bytes and median child CPU milliseconds cover five measured
builds after a warmup. CPU time includes the stream compiler, optional
optimization, code generation and linking.

| Layout | Pipeline | Text | Packed text | CPU ms | Packed CPU ms |
| --- | --- | ---: | ---: | ---: | ---: |
| kernels | llc | 4166 | 4134 | 56.22 | 51.51 |
| kernels | opt | 1408 | 1397 | 102.53 | 86.23 |
| combined | llc | 3254 | 3254 | 51.70 | 52.75 |
| combined | opt | 1375 | 1365 | 94.94 | 83.69 |
| split | llc | 3862 | 3862 | 53.12 | 52.06 |
| split | opt | 1330 | 1349 | 100.19 | 94.50 |

## Reproduce

Build each static stream compiler with LLVM 19 at `-O=0` and GNU ld.
Use the same runner for both compilers. It detects the private layout
marker before passing the appropriate buffers.

```sh
python3 bench/direct.py --stream /path/to/2a5b8ac/stream \
  --packed-stream /path/to/packed/stream --cpu 2 --rounds 21 \
  --json build/packed-results.json
```
