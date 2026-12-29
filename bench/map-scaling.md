# Uniform and skewed parallel maps

The [earlier study](pool.md) compares serial dispatch, retained
processes and fresh processes. This [issue 8](https://github.com/bherbruck/c100/issues/8)
experiment adds equal-work distributions and optimized C17, C++20
and Rust thread controls. All workers and their owner shared a single
logical CPU in this run. The comparison measures overhead. Multicore
scaling needs a separate run with more CPUs.

A [follow-up experiment](map-serial.md) isolates clock overhead and
measures the change to private serial counters. The timings here
predate that change.

## Reproduce

Use Linux x86-64, Python 3.10+, GNU ld and matching LLVM llc and opt.
The correctness run uses only the installed standalone stream compiler
and these backend tools. The timing run adds Clang for stage zero and
the three reference compilers. Substitute the actual compiler revision
and CPU IDs available on the host.

```sh
stream=build/c100-ir-linux-x86_64/bin/c100-ir
python3 bench/map_scaling.py --stream "$stream" --standalone-only --calls 2 --check
taskset -c 3 nice -n 3 python3 bench/map_scaling.py --stream "$stream" \
    --stage0 build/c100 --compiler-revision b88c74dc --calls 13 --rounds 9 \
    --output build/map-scaling.json
```

For a multicore trial repeat the second command with a wider CPU set
such as `taskset -c 1,2,3` and a different output file. Omit `--stage0`
if unavailable. Override `CC`, `CXX`, `RUSTC` and `C100_CLANG` as
needed. The [runner](map_scaling.py) records unavailable controls.
A failed build or a wrong output fails the experiment.

## Workload and checks

All languages run a scalar recurrence. Job `j` starts at
`x = steps * 1024 + j + 1`. Starting with `y = x`, it performs
`x / 1024` integer iterations of `y = (y % 65521) * 251 + 17`.
The intermediate result fits in u32. Each C100 worker has a proof
of termination with the decreasing measure `n - i`. All reported
builds retain their ordinary checks.

| Workload | Jobs | Iterations per job | Total iterations |
| --- | ---: | --- | ---: |
| Tiny | 3 | 0 | 0 |
| Copy | 256 | 0 | 0 |
| Uniform | 256 | 128 | 32,768 |
| Skew | 256 | 0 for 255 jobs, then 32,768 | 32,768 |

The last heavy job gives the scheduler no opportunity to overlap
it with earlier claims on the same queue. Tiny and copy expose the
fixed dispatch cost and the extra work of transferring, claiming
and publishing more results. Neither is a pure memory bandwidth test.
All configurations receive the same words. The Python integer oracle
computes distinct nonzero results for all indices in a batch. Each
process checks every result after every map, then clears the public
destination. A separate complete invocation of each configuration
must succeed before timing starts.

## Warm dispatch

Median elapsed microseconds per call, pooling the twelve warm calls
from each of nine processes. Width one is the direct serial loop.

| Engine | Workers | Tiny | Copy | Uniform | Skew |
| --- | ---: | ---: | ---: | ---: | ---: |
| Standalone fast | 1 | 0.232 | 3.886 | 210.044 | 184.779 |
| Standalone fast | 3 | 15.632 | 19.654 | 237.065 | 205.319 |
| Standalone full O2 | 1 | 0.194 | 2.704 | 115.611 | 115.930 |
| Standalone full O2 | 3 | 15.365 | 18.184 | 133.486 | 136.048 |
| C17 | 1 | 0.031 | 0.565 | 166.327 | 179.802 |
| C17 | 3 | 9.506 | 12.168 | 126.948 | 127.543 |
| C++20 | 1 | 0.030 | 0.473 | 164.373 | 179.889 |
| C++20 | 3 | 10.088 | 11.702 | 126.555 | 126.910 |
| Rust | 1 | 0.032 | 0.247 | 102.200 | 113.475 |
| Rust | 3 | 23.297 | 26.559 | 141.948 | 140.774 |

The three-worker full O2 median was 1.05× threaded C17 for uniform
work and 1.07× for skew. For the same workloads it cost 15% and 17%
more than C100's own serial loop. Serial tiny and copy were still
6.3× and 4.8× their respective C17 times. The serial tiny difference
is about 0.16 µs, comparable to the cost of reading the clock.

The threaded C17 uniform result is faster than its serial loop even
with one CPU. In the measured C17 executable, GCC 14 emitted integer
division for the inlined remainder in `main`, but used multiplication
and a shift in `worker`. The paths have different machine code. The
one-CPU run cannot establish parallel acceleration.

## First dispatch

Median elapsed microseconds for the first map of each process,
including worker startup at width three.

| Engine | Workers | Tiny | Copy | Uniform | Skew |
| --- | ---: | ---: | ---: | ---: | ---: |
| Standalone fast | 3 | 1,782.40 | 774.98 | 5,244.47 | 932.70 |
| Standalone full O2 | 3 | 4,064.78 | 541.70 | 7,227.74 | 5,919.20 |
| C17 | 3 | 4,775.67 | 3,777.82 | 4,395.19 | 4,842.13 |
| C++20 | 3 | 5,983.04 | 6,197.98 | 6,259.72 | 6,072.60 |
| Rust | 3 | 4,510.47 | 1,931.08 | 7,944.52 | 5,865.23 |

The first full O2 tiny dispatch measured 4,065 µs versus 15.37 µs
once warm. The first full O2 serial tiny dispatch measured 1.10 µs.
This shared host had severe scheduling delays. Even the warm full O2
pool had a P95 of 2,709 µs for tiny calls and 4,007 µs for uniform
calls. The latter compares with 2,191 µs for C17. First-call differences
also reflect the order and timing of other jobs. These samples cannot
establish stable worker startup costs.

## Whole-process comparison

Median elapsed microseconds per process for all thirteen calls,
including setup and teardown. This is the only shared timing
boundary with stage zero.

| Engine | Workers | Tiny | Copy | Uniform | Skew |
| --- | ---: | ---: | ---: | ---: | ---: |
| Standalone fast | 1 | 1,533 | 1,619 | 13,042 | 11,806 |
| Standalone fast | 3 | 7,704 | 24,589 | 17,784 | 21,292 |
| Standalone full O2 | 1 | 1,512 | 4,193 | 6,861 | 8,527 |
| Standalone full O2 | 3 | 8,648 | 5,680 | 10,598 | 22,316 |
| C17 | 1 | 6,614 | 7,978 | 16,289 | 24,310 |
| C17 | 3 | 7,971 | 7,267 | 16,365 | 10,052 |
| C++20 | 1 | 6,758 | 7,922 | 14,498 | 14,488 |
| C++20 | 3 | 33,202 | 9,562 | 11,345 | 9,535 |
| Rust | 1 | 9,731 | 15,896 | 24,624 | 19,915 |
| Rust | 3 | 11,719 | 29,058 | 38,531 | 18,557 |
| Stage zero | 1 | 11,579 | 7,364 | 16,737 | 15,377 |
| Stage zero | 3 | 20,370 | 12,668 | 10,789 | 11,703 |

## What the clocks cover

The recorded run used an Intel Xeon Platinum 8573C, CPU 3, on a
shared Linux x86-64 host with a four-CPU quota. The compilers were
C100 0.144 at `b88c74dc`, LLVM and Clang 19.1.7, GNU ld 2.44,
GCC and G++ 14.2, and Rust 1.85.1.

Standalone fast uses llc at O2. Full O2 first runs LLVM's default O2
passes. Both use the [same instrumentation](pool.py) around the
generated batch call. Only timestamps and reporting are added to
the emitted module. A width of one runs on the calling thread.
Width three starts three Linux worker processes on the first call
and reuses them through the final map.

The [C17 and C++20](map_scaling.c) controls use the same pthread code
with O3. The [Rust control](map_scaling.rs) uses scoped standard library
threads at optimization level 3 with panic abort. One worker runs the
serial loop. At width three each control starts three threads on the
first call. One start barrier and one completion barrier synchronize
the team. A shared atomic counter hands out indices in ascending
order. Every job writes a distinct staged word. The caller publishes
the results after all jobs finish. The controls trust their local
buffers and implement the successful computation only. They do not
provide C100's process isolation or its failure and cancellation rules.

Each dispatch interval includes the clock reads, job work, coordination
and publication. It excludes post-call validation and final team
teardown. C100 reads the monotonic clock by syscall. C and C++ use
`clock_gettime`, and Rust uses `Instant`. Clock overhead can dominate
tiny serial calls. The first map includes worker creation in the
parallel cases. The remaining maps run with the same team.

All configurations also record process elapsed time and the change
in child CPU usage reported by Linux. These measures include launch,
input setup, result checks and teardown. The controls read the packet from stdin. C100 embeds the
arrays. Stage zero builds the same checked C100 source at O2 with
its hosted runtime. It starts fresh pthreads per map, including at
width one. A separate trace of the three-worker skew executable
confirmed 39 thread launches for its thirteen batches. Stage zero has
no public batch timing hook, so only the whole-process comparison
includes it.

The [JSON](map-scaling.json) includes tool versions, compiler and
source hashes, packet hashes, program hashes, CPU affinity and the
randomized order in each round. Each observation contains process
wall nanoseconds, process CPU nanoseconds and, where supported,
the first dispatch followed by all warm dispatches in nanoseconds.
The trial order uses seed 8491. Timing is outside the CI gate.
