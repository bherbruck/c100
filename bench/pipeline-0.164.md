# Freestanding performance from 0.156 to 0.164

The [0.156 baseline](pipeline-0.156.json) and [0.164 candidate](pipeline-0.164.json)
repeat issues [#3](https://github.com/bherbruck/c100/issues/3) and
[#4](https://github.com/bherbruck/c100/issues/4) after the compiler
and runtime changes between releases. Both runs use the same six
workloads in three layouts. Full means LLVM opt O2 followed by llc O2.
Fast uses llc O2 alone.

Both releases met the 2× C target for all 18 full O2 medians on both
clocks. In 0.164 the highest full O2 ratio was 1.24× on the matrix
square. Every combined median stayed within 2× of its split counterpart
on both clocks, in both releases and both pipelines.

With llc alone, all 18 CPU medians stayed within 2× C. The same
two cases exceeded that target on elapsed time in each run. In 0.164
the Fibonacci combined and split medians reached 2.88× and 3.28× C
on elapsed time, compared with 1.58× and 1.59× on CPU. The corresponding
C100 objects matched byte for byte across versions for all six builds.
Changes in scheduling and machine load can affect these comparisons.
This rerun measures the current margin after the
[earlier large-frame fix](combined-results.md).

## Per-call medians

Pairs give thread CPU / elapsed time. CPU measures the calling thread.
Elapsed time includes scheduling delays on a shared host running release
builds. The CPU timer encloses the elapsed timer. Each series has 31
rounds. Compare ratios within a run using unrounded times. The combined
C17 function also serves as the reference for split. The harness checks
results and output buffers. The tiny matrix cases in the
[transfer study](transfer.md) remain outside this comparison.

### Full O2

| Layout and workload | 0.156 µs | 0.164 µs | 0.156 / C | 0.164 / C | 0.156 combined / split | 0.164 combined / split |
|---|---:|---:|---:|---:|---:|---:|
| kernels fib28 | 1449.79 / 1455.06 | 1410.81 / 1407.89 | 1.05 / 1.05 | 1.05 / 1.04 | — | — |
| kernels sieve | 144.53 / 143.79 | 141.43 / 140.88 | 1.04 / 1.04 | 1.03 / 1.04 | — | — |
| kernels insertion | 624.85 / 623.79 | 600.10 / 599.88 | 0.70 / 0.70 | 0.72 / 0.73 | — | — |
| kernels sum | 11.71 / 11.25 | 11.38 / 10.75 | 0.87 / 0.90 | 0.88 / 0.87 | — | — |
| kernels gcds | 4613.52 / 8572.25 | 4663.37 / 12647.72 | 1.00 / 0.99 | 1.01 / 1.00 | — | — |
| kernels square | 548.09 / 546.05 | 546.98 / 545.22 | 1.22 / 1.22 | 1.24 / 1.24 | — | — |
| combined fib28 | 1437.15 / 2206.76 | 1406.16 / 1415.79 | 1.09 / 1.63 | 1.07 / 1.07 | 1.01 / 1.00 | 1.00 / 1.00 |
| combined sieve | 325.82 / 327.30 | 329.19 / 331.92 | 1.01 / 1.00 | 1.01 / 1.01 | 0.97 / 0.98 | 0.98 / 0.99 |
| combined insertion | 552.89 / 551.43 | 569.19 / 570.11 | 0.94 / 0.93 | 0.97 / 0.97 | 0.97 / 0.96 | 1.02 / 1.02 |
| combined sum | 8.43 / 8.15 | 8.58 / 8.31 | 0.63 / 0.62 | 0.60 / 0.59 | 0.99 / 1.00 | 0.99 / 0.99 |
| combined gcds | 5198.21 / 9307.13 | 5173.29 / 14532.60 | 1.05 / 1.04 | 1.05 / 0.78 | 1.01 / 0.98 | 1.00 / 1.04 |
| combined square | 616.79 / 618.03 | 617.51 / 619.25 | 1.15 / 1.15 | 1.17 / 1.17 | 1.00 / 1.00 | 1.00 / 1.01 |
| split fib28 | 1426.32 / 2198.68 | 1403.89 / 1414.53 | 1.08 / 1.63 | 1.07 / 1.07 | — | — |
| split sieve | 334.52 / 334.29 | 334.28 / 334.28 | 1.04 / 1.03 | 1.02 / 1.02 | — | — |
| split insertion | 568.19 / 572.04 | 558.31 / 557.82 | 0.96 / 0.96 | 0.95 / 0.95 | — | — |
| split sum | 8.55 / 8.13 | 8.64 / 8.40 | 0.64 / 0.62 | 0.61 / 0.60 | — | — |
| split gcds | 5161.80 / 9470.27 | 5156.29 / 13928.66 | 1.04 / 1.05 | 1.04 / 0.75 | — | — |
| split square | 615.12 / 616.47 | 616.75 / 615.33 | 1.15 / 1.15 | 1.17 / 1.17 | — | — |

### Code generation only

| Layout and workload | 0.156 µs | 0.164 µs | 0.156 / C | 0.164 / C | 0.156 combined / split | 0.164 combined / split |
|---|---:|---:|---:|---:|---:|---:|
| kernels fib28 | 2122.02 / 2131.09 | 2091.44 / 2086.57 | 1.54 / 1.55 | 1.55 / 1.55 | — | — |
| kernels sieve | 199.58 / 198.60 | 189.19 / 188.42 | 1.44 / 1.44 | 1.38 / 1.39 | — | — |
| kernels insertion | 608.42 / 606.26 | 580.30 / 577.64 | 0.69 / 0.68 | 0.70 / 0.70 | — | — |
| kernels sum | 11.38 / 10.91 | 11.62 / 10.76 | 0.85 / 0.87 | 0.90 / 0.87 | — | — |
| kernels gcds | 6203.40 / 10273.96 | 6042.10 / 14052.94 | 1.35 / 1.19 | 1.31 / 1.12 | — | — |
| kernels square | 656.88 / 655.30 | 659.75 / 657.34 | 1.46 / 1.46 | 1.50 / 1.50 | — | — |
| combined fib28 | 2087.31 / 2895.99 | 2068.23 / 3796.51 | 1.58 / 2.14 | 1.58 / 2.88 | 1.00 / 0.99 | 0.99 / 0.88 |
| combined sieve | 433.74 / 434.97 | 438.62 / 438.12 | 1.34 / 1.33 | 1.34 / 1.34 | 0.97 / 0.95 | 0.97 / 0.97 |
| combined insertion | 556.03 / 559.06 | 563.04 / 569.21 | 0.94 / 0.94 | 0.96 / 0.97 | 1.01 / 1.01 | 0.99 / 1.01 |
| combined sum | 8.62 / 8.26 | 8.74 / 8.46 | 0.65 / 0.63 | 0.61 / 0.60 | 1.04 / 1.04 | 1.02 / 1.02 |
| combined gcds | 6566.13 / 16105.61 | 6573.52 / 19475.01 | 1.33 / 1.79 | 1.33 / 1.05 | 1.00 / 1.29 | 1.01 / 1.04 |
| combined square | 652.86 / 653.69 | 652.88 / 664.56 | 1.22 / 1.22 | 1.24 / 1.26 | 1.00 / 1.00 | 1.00 / 1.02 |
| split fib28 | 2080.71 / 2935.90 | 2081.76 / 4329.62 | 1.57 / 2.17 | 1.59 / 3.28 | — | — |
| split sieve | 448.53 / 458.64 | 453.38 / 453.63 | 1.39 / 1.41 | 1.39 / 1.39 | — | — |
| split insertion | 549.61 / 551.51 | 566.46 / 565.55 | 0.93 / 0.93 | 0.96 / 0.96 | — | — |
| split sum | 8.28 / 7.91 | 8.56 / 8.28 | 0.62 / 0.61 | 0.60 / 0.59 | — | — |
| split gcds | 6590.27 / 12444.87 | 6508.58 / 18665.87 | 1.33 / 1.39 | 1.32 / 1.00 | — | — |
| split square | 652.97 / 653.01 | 653.97 / 652.30 | 1.22 / 1.22 | 1.24 / 1.24 | — | — |

## Compile cost and size

Times give median child CPU / elapsed milliseconds for 11 builds and
three rebuilds after changing the Fibonacci recursion threshold. The
edits regenerate the whole object. These are separate from live edit
measurements. All six standalone objects in each run had no undefined
symbols. Size pairs give object / text bytes.

| Layout | 0.156 bytes | 0.164 bytes | 0.156 build ms | 0.164 build ms | 0.156 edit ms | 0.164 edit ms |
|---|---:|---:|---:|---:|---:|---:|
| kernels/full | 3352 / 2520 | 3352 / 2520 | 218.78 / 542.07 | 226.98 / 600.43 | 230.53 / 562.14 | 220.48 / 821.65 |
| kernels/fast | 6712 / 5040 | 6712 / 5040 | 127.99 / 329.75 | 130.74 / 338.92 | 121.41 / 299.89 | 127.40 / 492.64 |
| combined/full | 3192 / 2616 | 3192 / 2616 | 219.54 / 568.85 | 223.25 / 575.29 | 215.47 / 555.98 | 214.10 / 785.44 |
| combined/fast | 5272 / 4048 | 5272 / 4048 | 118.28 / 296.33 | 117.31 / 288.63 | 116.72 / 304.14 | 117.64 / 440.70 |
| split/full | 3648 / 2616 | 3648 / 2616 | 231.79 / 600.82 | 233.16 / 632.36 | 228.05 / 575.30 | 233.24 / 902.30 |
| split/fast | 6200 / 4528 | 6200 / 4528 | 124.03 / 313.16 | 123.10 / 315.41 | 122.99 / 307.27 | 121.28 / 465.42 |

## Combined frame sweep

The [full](frames-full-0.164.json) and [code generation only](frames-fast-0.164.json)
sweeps time 100 byte sums per round after three warmups. Each size has
31 rounds, plus five timed fresh builds checked against the first object.
All returned 12,781,826. Every corresponding baseline and candidate
object was byte-identical, with no undefined symbols. Adding true checks
increases stage zero's logical slot count and the number of instructions.
The standalone compiler reports 20 local slots throughout. Adding checks
can move source spans, so hashes can differ across sizes.

Full O2 kept the text at 2,616 bytes across the sweep. Code generation
alone increased from 4,048 to 18,576 bytes, with a local timing increase
around 1,024 slots. Both versions showed it. The 2,400-slot calls were
faster than the 1,025-slot calls even with the larger object. Size alone
does not explain the throughput. Repeated builds at 2,400 slots took
more CPU with llc alone than with the optimizer enabled.

| Mode and slots | 0.156 µs | 0.164 µs | 0.156 build ms | 0.164 build ms | Object / text bytes |
|---|---:|---:|---:|---:|---:|
| full 353 | 8.83 / 8.80 | 8.61 / 8.34 | 229.29 / 656.89 | 225.84 / 612.07 | 3192 / 2616 |
| full 1023 | 8.59 / 8.43 | 8.71 / 8.44 | 233.48 / 625.73 | 236.38 / 607.04 | 3192 / 2616 |
| full 1024 | 8.91 / 8.64 | 9.09 / 9.67 | 240.49 / 640.77 | 260.37 / 737.54 | 3192 / 2616 |
| full 1025 | 8.43 / 8.16 | 8.55 / 8.27 | 232.69 / 599.73 | 250.18 / 663.40 | 3192 / 2616 |
| full 1152 | 8.61 / 8.36 | 8.70 / 8.78 | 251.97 / 756.90 | 257.37 / 731.54 | 3192 / 2616 |
| full 2400 | 8.73 / 8.48 | 8.76 / 8.57 | 306.43 / 807.69 | 264.48 / 699.19 | 3192 / 2616 |
| fast 353 | 8.83 / 8.51 | 8.92 / 8.66 | 112.53 / 278.63 | 114.01 / 279.64 | 5272 / 4048 |
| fast 1023 | 8.89 / 8.54 | 8.71 / 8.44 | 210.80 / 530.26 | 231.86 / 351.83 | 10008 / 8784 |
| fast 1024 | 10.81 / 10.53 | 10.12 / 9.78 | 238.98 / 410.47 | 250.61 / 412.78 | 10040 / 8816 |
| fast 1025 | 10.47 / 10.19 | 10.55 / 10.17 | 231.83 / 508.32 | 222.86 / 447.08 | 10040 / 8816 |
| fast 1152 | 10.61 / 10.21 | 10.45 / 10.12 | 233.83 / 548.00 | 223.03 / 571.68 | 10936 / 9712 |
| fast 2400 | 9.48 / 9.16 | 9.23 / 8.93 | 474.80 / 736.39 | 450.30 / 619.75 | 19800 / 18576 |

## Reproduction

Use Linux x86-64, LLVM and Clang 19.1.7, GCC 14.2 and Rust 1.85.1.
The shared Xeon Platinum 8573C runs used logical CPU 3. Choose a
permitted CPU and point old and new at the two standalone CLI binaries,
with cold bootstrap executables in oldzero and newzero. The JSON files
include hashes, timings, flags and tool versions. A preliminary run was
discarded when the bootstrap executable changed during measurement. The
rerun used an isolated copy of the rebuilt tools. Use the harness from
`9e8a38e2` and set C100_LLC and C100_OPT to the LLVM tools.

```sh
python3 bench/pipeline.py --cpu 3 --cli "$old" --zero "$oldzero" \
  --compiler-revision 34d48440ee4196817ae0658141377b45539a7127 --json build/old.json
python3 bench/pipeline.py --cpu 3 --cli "$new" --zero "$newzero" \
  --compiler-revision 677552f8bde892ad687a65c57d65f694e4b951c8 --json build/new.json
for mode in full fast
do
  (
    if [ "$mode" = fast ]; then export C100_OPT=off; fi
    python3 bench/combined_scale.py --cpu 3 --rounds 31 --build-rounds 5 \
      --compiler main "$old" --compiler candidate "$new" \
      --slot-reference "$oldzero" --json "build/scale-$mode.json"
  )
done
```
