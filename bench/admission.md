# Freestanding calls after moving range checks to C100

Full O2 met the 2× optimized C target on the 18 workload and layout
pairs in issues 3 and 4. The slowest relative result was split matrix
square at 1.71× CPU and 1.80× elapsed. The separate 0×0 and 1×1
calls still exceeded 2×. All six combined kernels stayed within 2×
of split. Code generation alone still missed the CPU target for
insertion in all layouts and sieve in the original kernel suite.

The [before](admission-base.json) compiler is 0.125 at `7b859f5`.
The [after](admission-new.json) compiler is `bcc9015`, built from
C100 source with the installed 0.125 compiler and LLVM 19.1.7.
Both used the same 0.125 stage zero, planner and launcher. All six
codegen and full O2 objects from the second compiler matched the
objects built by the 0.126 installation from `723a259` byte for byte.
The separate [short-call comparison](admission-short.json) used
both complete installations. Each workload checks results and output
buffers against an independent reference. All timed C100 objects
had no undefined symbols.

## Steady state

Pairs show median thread CPU / elapsed ratios over 31 rounds. The
C17 reference used Clang at O2. The final column compares the two
new C100 layouts directly.

| Layout | Workload | Before / C | After / C | After combined / split |
|---|---|---:|---:|---:|
| kernels | fib28 | 1.23 / 1.25 | 1.20 / 1.19 | — |
| kernels | sieve | 1.13 / 1.13 | 1.12 / 1.12 | — |
| kernels | insertion | 1.32 / 1.33 | 1.18 / 1.18 | — |
| kernels | sum | 1.15 / 1.17 | 0.90 / 0.90 | — |
| kernels | gcds | 1.02 / 0.99 | 1.01 / 1.00 | — |
| kernels | square | 1.21 / 1.21 | 1.38 / 1.38 | — |
| combined | fib28 | 1.21 / 1.22 | 1.24 / 1.19 | 0.98 / 0.89 |
| combined | sieve | 0.98 / 0.97 | 1.21 / 1.23 | 0.98 / 0.97 |
| combined | insertion | 0.95 / 0.95 | 1.01 / 0.98 | 0.97 / 0.94 |
| combined | sum | 0.60 / 0.56 | 0.71 / 0.69 | 0.78 / 0.77 |
| combined | gcds | 1.07 / 1.30 | 1.04 / 1.10 | 1.01 / 0.92 |
| combined | square | 1.54 / 1.61 | 1.20 / 1.20 | 0.70 / 0.67 |
| split | fib28 | 1.25 / 1.23 | 1.27 / 1.34 | — |
| split | sieve | 1.03 / 1.03 | 1.24 / 1.27 | — |
| split | insertion | 0.95 / 0.94 | 1.04 / 1.05 | — |
| split | sum | 0.63 / 0.61 | 0.90 / 0.90 | — |
| split | gcds | 1.06 / 1.37 | 1.02 / 1.19 | — |
| split | square | 1.14 / 1.20 | 1.71 / 1.80 | — |

## Object builds

Eleven fresh builds per shape on CPU 4. Times are median child CPU /
elapsed milliseconds. Text sizes are bytes and exclude final linking.

| Layout | Before text | Before ms | After text | After ms |
|---|---:|---:|---:|---:|
| kernels | 2760 | 247.34 / 553.56 | 2680 | 248.87 / 599.37 |
| combined | 2536 | 230.47 / 579.75 | 2424 | 225.70 / 561.26 |
| split | 2488 | 252.09 / 619.26 | 2584 | 237.29 / 601.67 |

The split matrix regression merits attention. The split transform entry
grew from 1,681 to 1,789 bytes. The checked fallback loop now reloads
the base and limit from the stack. The fast loop still has two byte
loads, a multiply and an add. The combined entry shrank from 1,732 to
1,617 bytes. The stage copy helper and recursive function retained
their sizes. These observations locate code changes. They do not
establish which path caused the timing change.

## Short calls

Median thread CPU nanoseconds per call over 31 rounds on CPU 3.
The one-read transform runs through the same checked ABI. It reads the
second byte without computing a matrix result.

| Matrix side | C | Old combined | New combined | Old split | New split | One read |
|---:|---:|---:|---:|---:|---:|---:|
| 0 | 4.25 | 25.73 | 20.46 | 25.28 | 20.48 | 18.15 |
| 1 | 11.73 | 35.04 | 28.34 | 34.07 | 27.97 | 17.95 |
| 2 | 28.24 | 54.90 | 44.70 | 51.78 | 45.98 | 19.71 |
| 4 | 105.39 | 149.74 | 127.76 | 137.00 | 141.69 | 18.11 |
| 8 | 541.94 | 798.89 | 636.51 | 678.87 | 798.37 | 19.89 |

The one-read cost is close to the empty matrix cost. Both still pay
for range validation, staged copies, scratch checks and publication.
The measured CPU ratio for the new combined transform falls from
4.81× at side zero and 2.42× at side one to 1.58× at side two.
Separate runs on a shared host can differ substantially in elapsed
time. The full samples and p95 values are in the JSON files.

## Reproduction

Use the pipeline harness at `bcc9015` for the two recorded runs. The
second compiler replaced only the standalone engine in a private copy
of the first installation. Use the installed compilers for short calls.
Set the paths to Clang, LLVM tools, GNU ld, GCC and Rust as described
in [the pipeline comparison](pipeline-results.md).

```sh
python3 bench/pipeline.py --cli "$OLD" --zero "$ZERO" --compiler-revision 7b859f5 --cpu 4 --rounds 31 --build-rounds 11 --edit-rounds 3 --json build/base.json
python3 bench/pipeline.py --cli "$ENGINE" --zero "$ZERO" --compiler-revision bcc9015 --cpu 4 --rounds 31 --build-rounds 11 --edit-rounds 3 --json build/new.json
python3 bench/entry_cost.py --before "$OLD" --compiler "$NEW" --cpu 3 --rounds 31 --compile-rounds 5 --json build/short.json
```
