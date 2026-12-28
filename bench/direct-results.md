# Direct checked function performance

See the [0.57 follow-up](direct-frames.md) for the changes to guards and loop storage.

LLVM's `default<O2>` pipeline sped up these checked C100 bodies by
2.49–3.47× across the three source layouts, using the geometric mean
of the six per-workload speedups. **Only GCD reached the 2× C target
in every layout.** The combined matrix case still took 43.23× as long
as C. The original direct builds used `llc -O=2` alone.

This measures a test-only entry to each checked function. It excludes
the public transform ABI, byte conversion, validation of foreign buffers,
scratch setup and transactional staging. Those costs and safety properties
need separate end-to-end tests. Earlier freestanding measurements in
[kernel-results.md](kernel-results.md) and [combined-results.md](combined-results.md)
used a different compiler path and included the transform wrapper.

## Method

The [runner](direct.py) appends an unused `main`, feeds the source to
the static stream compiler and requires one internal function with the
checked depth parameter and two slice arguments. An appended LLVM
`bench` function passes depth zero and the two descriptors. All emitted
guards, arithmetic and trap paths enter the optimizer unchanged.
No alias attributes, constants for buffer lengths or extra range facts
are supplied. Both builds use exactly the same bridged IR and
`llc -O=2 -filetype=obj -relocation-model=pic`. The second build first
runs `opt -passes='default<O2>' -S`. GNU ld links each object with
`-shared -z defs`.

The matching C code uses Clang `-O2 -fPIC -std=c17`. C reads and writes
byte arrays. C100 uses one 64-bit cell per logical byte, increasing the
working set eightfold. Both get disjoint input and output storage, fully
reset before the timer. All variants run in one process on logical CPU 2
of a shared Intel Xeon Platinum 8573C host with Linux x86-64, Python
3.12.14, Clang and LLVM 19.1.7 and GNU ld 2.44.

Times below are median **thread CPU microseconds per call** over 21
randomized rounds after three warmups. Both sides include one Python
ctypes call and timing overhead. Ratios divide the medians. Lower
time ratios are better. Speedup divides the llc median by the opt + llc
median. The [raw samples](direct-results.json) include wall time, tool
versions, source and module hashes, input and output hashes and the
return values. Every call checked the entire original input, exact
expected output, return value and both ends of each allocation outside
the timed region. All matched.

## Issue #3 kernels

The inputs reproduce [kernels.py](kernels.py), including its seed 3100
byte sequence. The runner independently computes each expected buffer
and return value, including the matrix checksum.

| Workload | C | llc | opt + llc | llc / C | opt + llc / C | Speedup |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| fib28 | 923.73 | 7,784.97 | 2,795.72 | 8.43× | 3.03× | 2.78× |
| sieve | 93.77 | 2,482.27 | 693.41 | 26.47× | 7.40× | 3.58× |
| insertion | 564.39 | 15,662.52 | 8,023.74 | 27.75× | 14.22× | 1.95× |
| sum | 10.16 | 1,030.45 | 124.28 | 101.44× | 12.23× | 8.29× |
| gcds | 4,610.57 | 5,431.35 | 4,627.06 | 1.18× | 1.00× | 1.17× |
| square | 257.64 | 24,519.52 | 8,634.27 | 95.17× | 33.51× | 2.84× |
| Geometric mean | | | | 20.32× | 7.13× | 2.85× |

## Issue #4 combined dispatch

The inputs match [combined_driver.c](combined_driver.c), including its
seed 42 stream and overwritten header. Both layouts use the independent
[combined.py](combined.py) oracle and the same measured C function.
Its matrix checksum and input bytes differ from issue #3.

| Workload | C | llc | opt + llc | llc / C | opt + llc / C | Speedup |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| fib28 | 961.58 | 8,231.76 | 2,866.30 | 8.56× | 2.98× | 2.87× |
| sieve | 228.68 | 1,750.69 | 570.49 | 7.66× | 2.49× | 3.07× |
| insertion | 494.33 | 15,885.72 | 8,375.61 | 32.14× | 16.94× | 1.90× |
| sum | 10.23 | 1,097.87 | 250.70 | 107.35× | 24.51× | 4.38× |
| gcds | 4,827.68 | 6,661.35 | 5,205.91 | 1.38× | 1.08× | 1.28× |
| square | 271.89 | 29,812.58 | 11,755.14 | 109.65× | 43.23× | 2.54× |
| Geometric mean | | | | 18.02× | 7.24× | 2.49× |

## Issue #4 split dispatch

The runner applies `combined.split_program` to the original source.

| Workload | C | llc | opt + llc | llc / C | opt + llc / C | Speedup |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| fib28 | 961.58 | 8,328.29 | 2,801.22 | 8.66× | 2.91× | 2.97× |
| sieve | 228.68 | 1,725.15 | 688.34 | 7.54× | 3.01× | 2.51× |
| insertion | 494.33 | 16,758.29 | 8,537.82 | 33.90× | 17.27× | 1.96× |
| sum | 10.23 | 1,148.29 | 124.24 | 112.28× | 12.15× | 9.24× |
| gcds | 4,827.68 | 7,410.17 | 4,943.78 | 1.53× | 1.02× | 1.50× |
| square | 271.89 | 31,493.68 | 3,656.47 | 115.83× | 13.45× | 8.61× |
| Geometric mean | | | | 18.80× | 5.42× | 3.47× |

## Build cost

Medians of five builds after one warmup, in randomized order. CPU sums
the child user and system times. Wall time sums elapsed subprocess
times. This includes source translation, optional optimization, object
generation and linking, with startup and pipe I/O. Python bridge creation,
object inspection and dynamic loading are outside the build timers. The
C reference links through Clang. Text counts the object's executable
text sections, including the bridge and emitted helpers.

| Source | Build | Text bytes | Object bytes | CPU ms | Wall ms |
| --- | --- | ---: | ---: | ---: | ---: |
| kernels | C | 980 | 2,528 | 79.73 | 80.25 |
| kernels | llc | 4,422 | 6,720 | 49.48 | 50.27 |
| kernels | opt + llc | 2,524 | 4,200 | 104.34 | 105.63 |
| combined | C | 1,188 | 2,720 | 86.33 | 86.73 |
| combined | llc | 3,638 | 5,424 | 46.08 | 46.78 |
| combined | opt + llc | 2,517 | 4,080 | 77.78 | 78.93 |
| split | llc | 4,038 | 6,336 | 51.49 | 52.23 |
| split | opt + llc | 2,155 | 3,936 | 87.51 | 88.50 |

The extra pipeline reduced text by 31–47% but increased median build CPU
time by 32–55 ms. The stream frontend itself spent about 3–5 ms of child
CPU time per translation. These tiny builds include LLVM tool startup.

## Remaining costs

* The optimized combined module still contains 37 calls to `report`.
  Seven pass a constant true condition. Inspection of the matrix inner
  loop shows ten report calls on the successful path per dot-product
  term. The split layout has 26 report calls in the whole module.
  Its optimized square ran 3.21× faster than combined. A useful next
  experiment is to branch to a cold failure path at each guard while
  preserving trap priority and the exact source span.
* Optimized combined IR retains ten stack saves and 17 checked overflow
  sites. The split layout retains ten saves and nine overflow sites.
  Proving ranges and eliminating unnecessary stack operations could
  expose simpler loops. The instruction counts alone cannot attribute
  the runtime difference to any one of these causes.
* The optimized sum took 24.51× C in combined and 12.15× in split.
  Compare the cost of strided cell access and checked accumulation
  separately before changing the slice representation.

An additional untimed check called both issue #4 layouts with a one-byte
input containing opcode 1. Both optimization paths exited with status
101 and T0006 at `[229,236)` in combined and `[2128,2135)` in split.
The different source offsets follow from extracting the helper functions.

## Reproduce

The baseline static compiler was rebuilt byte-for-byte from
[`adfdbc2`](https://github.com/bherbruck/c100/commit/adfdbc2454ee6813f0523938a51ab81423f54f33)
with the stream compiler, LLVM 19.1.7 and GNU ld 2.44. Its SHA-256 is
`483e3078b06317c00174991569c3ec28630e0004a3af1c3d5c7c07c16e96f394`.
Use an installed compatible `c100-ir` to reproduce the baseline, with
`clang`, `opt`, `llc`, `ld` and `size` on PATH. Keep the input to
`llc` on stdin for the same object source name.

```sh
mkdir -p build
git show adfdbc2:compiler/seed.c100 | c100-ir --compiler > build/baseline.ll
llc -filetype=obj -O=0 -o build/baseline.o - < build/baseline.ll
ld -static -e _start --build-id=none --fatal-warnings -o build/baseline build/baseline.o
sha256sum build/baseline
python3 bench/direct.py --stream build/baseline --cpu 2 --rounds 21 \
  --warmup 3 --build-rounds 5 --json build/direct-results.json
```
