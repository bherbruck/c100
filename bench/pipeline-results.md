# Installed O2 benchmarks for the six integer workloads

See the [0.175 and 0.176 rerun](pipeline-0.176.md) for the regression check after the floating-point changes.

**Full LLVM O2 brought all 18 medians within 1.39× of optimized C17**
on this host, by both thread CPU time and elapsed time. Codegen alone
met the 2× goal in 12 cases. Sieve and insertion sort missed it in
every layout. Across the 18 equally weighted ratios the geometric mean
fell from 1.695× to 1.045× C by thread CPU time. These are six workloads
in three layouts, with no guarantee for other inputs or machines.

| Layout | Fast / C | Full / C | Slowest full / C | Fresh build, fast → full | Text reduction |
|---|---:|---:|---:|---:|---:|
| Issue 3 kernels | 1.837× | 0.996× | 1.19× Fibonacci | 83.70 → 152.72 ms | 38.5% |
| Issue 4 combined | 1.624× | 1.068× | 1.29× Fibonacci | 73.30 → 143.50 ms | 27.8% |
| Issue 4 split | 1.632× | 1.072× | 1.38× insertion | 79.43 → 151.73 ms | 38.7% |

The first two ratios are geometric means of the six thread CPU ratios.
Full optimization added 69–72 ms to median source-to-object wall time.
For the combined fixture it cut median insertion sort wall time from
2,080 to 462 µs per call. The extra build cost pays back in about 44 such calls, before
allowing for linking and startup. For byte sums, full optimization increased thread CPU time in
the combined case from 6.07 to 7.16 µs and in the issue 3 case from
6.94 to 7.46 µs.
The largest combined-to-split ratio under full O2 was 1.33× by thread
CPU and 1.34× by wall time, both for byte sum.

## Steady-state runtime

Numbers are median thread CPU microseconds per call. The last column
compares median elapsed times. Ratios divide by the matching C17 value
on the same clock. Smaller is faster. The six rows cover recursive
Fibonacci at 28, a sieve below 100,000, insertion sort on 2,048 bytes,
the sum of 100,000 bytes, 100,000 Euclidean GCDs and a 96×96 matrix
square.

### Issue 3 kernels

| Workload | C17 | C++17 | Rust | Stage 0 | Fast | Full | Fast / C | Full / C | Full / C wall |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| fib28 | 924.22 | 903.92 | 1,066.57 | 938.88 | 1,675.61 | 1,099.32 | 1.81× | 1.19× | 1.19× |
| sieve | 92.02 | 92.57 | 92.32 | 104.33 | 401.56 | 95.59 | 4.36× | 1.04× | 1.04× |
| insertion | 554.13 | 558.02 | 552.50 | 458.51 | 1,951.24 | 459.41 | 3.52× | 0.83× | 0.83× |
| sum | 9.08 | 9.10 | 9.10 | 7.92 | 6.94 | 7.46 | 0.76× | 0.82× | 0.82× |
| gcds | 4,504.53 | 4,545.81 | 4,480.28 | 4,540.45 | 5,719.77 | 4,628.11 | 1.27× | 1.03× | 1.03× |
| square | 256.77 | 266.40 | 258.92 | 262.51 | 365.20 | 290.19 | 1.42× | 1.13× | 1.13× |

### Issue 4 combined dispatch

| Workload | C17 | C++17 | Rust | Stage 0 | Fast | Full | Fast / C | Full / C | Full / C wall |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| fib28 | 928.21 | 934.46 | 1,105.84 | 1,016.57 | 1,521.65 | 1,201.04 | 1.64× | 1.29× | 1.29× |
| sieve | 222.80 | 222.36 | 232.09 | 225.38 | 468.00 | 231.93 | 2.10× | 1.04× | 1.04× |
| insertion | 466.68 | 461.92 | 459.94 | 463.21 | 2,077.64 | 462.71 | 4.45× | 0.99× | 0.99× |
| sum | 8.21 | 8.23 | 8.23 | 6.03 | 6.07 | 7.16 | 0.74× | 0.87× | 0.87× |
| gcds | 4,710.13 | 4,778.50 | 4,898.69 | 4,704.53 | 5,609.59 | 4,823.05 | 1.19× | 1.02× | 1.02× |
| square | 273.32 | 271.52 | 538.93 | 391.70 | 372.09 | 340.15 | 1.36× | 1.24× | 1.26× |

### Issue 4 split dispatch

| Workload | C17 | C++17 | Rust | Stage 0 | Fast | Full | Fast / C | Full / C | Full / C wall |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| fib28 | 928.21 | 934.46 | 1,105.84 | 1,016.58 | 1,518.30 | 1,205.83 | 1.64× | 1.30× | 1.30× |
| sieve | 222.80 | 222.36 | 232.09 | 243.26 | 496.08 | 231.69 | 2.23× | 1.04× | 1.04× |
| insertion | 466.68 | 461.92 | 459.94 | 468.90 | 1,945.80 | 643.30 | 4.17× | 1.38× | 1.38× |
| sum | 8.21 | 8.23 | 8.23 | 6.15 | 5.99 | 5.39 | 0.73× | 0.66× | 0.65× |
| gcds | 4,710.13 | 4,778.50 | 4,898.69 | 4,719.14 | 5,882.64 | 4,822.93 | 1.25× | 1.02× | 1.02× |
| square | 273.32 | 271.52 | 538.93 | 412.67 | 373.10 | 331.02 | 1.37× | 1.21× | 1.21× |

## Build, edit and startup costs

The build columns report median elapsed time and child CPU time from
source to a fresh object over 11 randomized rounds after one warmup.
Tool startup, planning and publication are included. Linking the
benchmark drivers and Rust's standard library is excluded. Text counts
only `.text` and its subsections in each object. Total object size also
includes metadata. External library code is excluded from both sizes.

Edit time measures three ordinary rebuilds at the original paths, with
the previous object present. A change in the Fibonacci base case from
`n < 2` to `n < 3` alternates with its reversal. The executable must
return 514229 or 317811 respectively. These freestanding invocations
recompile the source in full. This measures an edit loop without any
persistent compiler cache.

Startup measures 31 launches after one warmup of a
[common executable](pipeline_start.c) linked with each object. Its
no-argument path exits without running a kernel. This includes Python
process creation, executable loading, exit and wait time. It is distinct
from loading a shared library or performing the first transform.

| Object | Build wall ms | Build CPU ms | Edit wall ms | Object bytes | Text bytes | Startup µs |
|---|---:|---:|---:|---:|---:|---:|
| kernels/C | 49.50 | 48.86 | 49.38 | 2,528 | 980 | 1085.35 |
| kernels/C++ | 49.90 | 48.26 | 48.81 | 2,536 | 980 | 1072.66 |
| kernels/Rust | 82.09 | 80.43 | 98.02 | 2,472 | 1,003 | 1109.97 |
| kernels/stage0 | 197.04 | 194.76 | 197.89 | 9,864 | 6,813 | 1099.24 |
| kernels/fast | 83.70 | 82.09 | 85.51 | 6,192 | 4,464 | 1108.28 |
| kernels/full | 152.72 | 151.02 | 152.87 | 3,608 | 2,744 | 1056.31 |
| combined/C | 51.83 | 50.39 | 49.97 | 2,720 | 1,188 | 1088.50 |
| combined/C++ | 52.10 | 50.68 | 51.75 | 2,728 | 1,188 | 1050.94 |
| combined/Rust | 81.63 | 80.11 | 80.07 | 4,224 | 930 | 1280.42 |
| combined/stage0 | 184.98 | 182.95 | 199.39 | 7,216 | 4,989 | 1097.08 |
| combined/fast | 73.30 | 71.86 | 73.42 | 4,776 | 3,488 | 1052.27 |
| combined/full | 143.50 | 142.26 | 146.03 | 3,096 | 2,520 | 1109.87 |
| split/stage0 | 193.27 | 191.31 | 195.33 | 9,200 | 6,157 | 1039.31 |
| split/fast | 79.43 | 77.92 | 85.11 | 5,768 | 4,032 | 1069.28 |
| split/full | 151.73 | 150.25 | 158.49 | 3,504 | 2,472 | 1057.54 |

## What changed in the hot loops

For the issue 3 object, `objdump -d -M intel` shows the codegen-only
insertion loop reloading the key, index, bounds and base pointer from
the stack. The repeated shift runs through `f197` around offsets
`0x6c0–0x732`. Full optimization inlines this loop into
`c100_transform`. At offsets `0x860–0x872` the shift path consists
of a load, a comparison, a branch, a store, a decrement and a back edge.
Its index and key stay in registers. This explains one opportunity
available to full IR optimization. The run does not isolate the
contribution of any single LLVM pass.

Both pipelines already use `psadbw` for byte reductions on this host.
An extra optimizer pass need not improve every workload. Measured
ratios also include ABI overhead and code layout. For the earlier
standalone measurements using hand-invoked LLVM tools, see
[the transform benchmarks](transform-results.md).

## Reproduce the run

Use the repository checkout, the installed direct compiler and a matching
stage zero on Linux x86-64. The runner needs Python 3.10+, Clang and
Clang++, llc, opt, gcc, rustc, nm and size. Omit `--cpu` to choose the
first available logical CPU. For this run the compiler revision was
`81f26696f7368cd756d23212a6cd704dc3b854ed`.

```sh
python3 bench/pipeline.py --cli build/c100-ir-linux-x86_64/bin/c100 \
  --zero build/c100 --compiler-revision "$(git rev-parse HEAD)" \
  --cpu 3 --build-rounds 11 --edit-rounds 3 --rounds 31 --json build/pipeline.json
```

For a deterministic correctness run, use
`python3 bench/pipeline.py --cli build/c100-ir-linux-x86_64/bin/c100 --zero build/c100 --check`.
This builds each object once, checks pipeline identity and validates
all workload outputs without publishing timing samples. Either mode
works from a source archive. The report uses `null` for `source_base`
outside a Git checkout. Set `--compiler-revision` to the compilers'
actual source revision when running from a different tree.

Tool overrides are `C100_LLC`, `C100_OPT`, `C100_CLANG`, `C100_CXX`,
`C100_GCC` and `C100_RUSTC`. Supply an opt executable for the comparison.
[The runner](pipeline.py) sets `C100_OPT=off` for fast trials and the
absolute path to opt for full trials. It checks both `c100 toolchain`
reports, verifies identical frontend IR and independently reproduces
each installed object byte for byte with the requested LLVM passes.
Every C100 object had an empty `nm -u` listing.

The [raw data](pipeline-results.json) records source and binary hashes,
tool versions, flags, per-trial values, nearest-rank p95, RNG seeds and
label order. The host used a shared Intel Xeon Platinum 8573C, logical
CPU 3, LLVM and Clang 19.1.7, GCC 14.2.0, and Rust 1.85.1. The parent
and children share CPU affinity. Scheduling and frequency changes can
affect both clocks. There is no timing threshold in CI.

### Comparisons and checks

* Fast and full use the installed `build --freestanding --opt 2`
  command and `llc -O=2` with position-independent code. Full first
  applies `opt -passes='default<O2>'`. Stage 0 uses its own freestanding
  release build. All C100 calls go through the public `c100_transform`
  ABI, including validation, scratch staging, checked arithmetic and
  publication. The installed compiler requires no C frontend.
* Clang compiles the existing [kernel](kernels.c) and
  [dispatch](combined.c) references at `-O2 -std=c17`. The
  [C++17 build](pipeline.cpp) compiles those same loops as C++ with C
  linkage. This controls for algorithm choice. It does not measure
  alternative C++ library algorithms. The [Rust implementation](pipeline.rs)
  uses checked slices with the same algorithms and inputs. Only the ABI
  range conversion requires unsafe code. Rust uses `-C opt-level=2`
  and aborts on panic. The references access caller buffers directly.
* The [issue 3 suite](kernels.c100) uses the repository's six
  reconstructions of the original workloads. Python calls the shared
  objects via ctypes with 262,144 scratch cells for C100. Four warmups
  precede 31 randomized rounds. The input, return value, output bytes
  and sentinel are verified after every call. Allocation, reset and
  validation are outside the timer. Each call includes Python FFI overhead.
* The [issue 4 fixture](combined.c100) uses the original
  [driver](combined_driver.c) with one million scratch cells for C100.
  [The split generator](combined.py) moves the five loop branches into
  helpers. Each process performs three warmups, then 5, 10, 5, 100, 3
  or 4 calls in table order. Each sample is that process's mean per call.
  The driver resets output outside the timer. The runner checks the
  final answer and complete output after each process. Each workload
  gets 31 randomized implementation orders. Both C100 shapes use the
  same C, C++ and Rust baselines.
* Both harnesses complete a separate correctness pass before runtime
  measurements. Independent Python oracles compute all expected
  results. The matrix fixtures return checksums, with different
  reductions in issues 3 and 4. The fixtures are compared within each
  family.

## Repeating the measurements with 0.94

The [0.94 run](pipeline-0.94.json) uses the installed compiler from
`2c92b31` and the benchmark checkout at `e58854e`. The intervening commit
changes certificate coverage counts in a test and its documentation.
The three full O2 objects and the combined C control are byte-identical
to the original run. We used logical CPU 3 on a shared builder, 31 runtime
rounds, 11 build rounds and three edit rounds. Use the same command above
with `--cpu 3` and the corresponding compiler revision.

| Layout | Codegen O2 / C | Full O2 / C | Worst full O2 / C | Full build median | Text bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Issue 3 kernels | 1.775× | 1.003× | 1.25× square | 231.26 ms | 2,744 |
| Issue 4 combined | 1.563× | 1.031× | 1.24× Fibonacci | 217.59 ms | 2,520 |
| Issue 4 split | 1.582× | 1.093× | 1.78× insertion | 234.29 ms | 2,472 |

Ratios use thread CPU time and the same aggregation as above. The worst
elapsed median relative to C was 1.79× for split insertion sort. The
largest combined-to-split ratios were 1.30× by thread CPU and 1.31× by
elapsed time for byte sum. All 18 full O2 medians stayed below 2× C on
both clocks. The change in absolute build times across these runs
includes concurrent builds. These measurements support the relative
runtime target on this matrix. They do not isolate a compiler speed
change between releases.

## Repeating the measurements with 0.96

The [0.96 run](pipeline-0.96.json) uses `24cdc9d` for both the installed
compiler and the checkout. Use the command above with `--cpu 3` and
`--compiler-revision 24cdc9d`. The shared builder ran 31 runtime rounds
and 11 build rounds. All three full O2 objects match 0.94 byte for byte.

| Layout | Codegen O2 / C | Full O2 / C | Worst full O2 / C | Full build median | Text bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Issue 3 kernels | 1.767× | 1.025× | 1.26× square | 204.22 ms | 2,744 |
| Issue 4 combined | 1.590× | 1.050× | 1.29× Fibonacci | 204.91 ms | 2,520 |
| Issue 4 split | 1.649× | 1.064× | 1.32× Fibonacci | 206.80 ms | 2,472 |

The table uses thread CPU medians for execution. All 18 full O2 medians
were within 2× optimized C on both clocks. Byte sum had the largest
combined-to-split ratio at 1.31× CPU and 1.33× elapsed. Differences
between these builds and the prior run include load variation. This
comparison covers the six workloads and their tested shapes only.
