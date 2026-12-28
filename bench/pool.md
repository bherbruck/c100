# Synchronous map dispatch on Linux x86-64

The [runner](pool.py) measures the direct backend's single-worker loop,
reusable workers and explicit fresh processes at revision `af2a7ed`.
The two process policies request three workers. All three policies check
every output after every batch. See [runtime semantics](../docs/seed-parallel-map.md)
for cancellation, traps, isolation, teardown and limits.

## Three available CPUs

These are microseconds per warm call at the median and p95, with the
owner and workers sharing CPUs 1, 2 and 3. [Raw three-CPU timings](pool-three.json)
include every sample and the first call of every invocation.

| Workload | O2 | Serial | Reused | Fresh |
| --- | --- | ---: | ---: | ---: |
| Tiny | fast | 0.180 / 0.213 | 34.947 / 101.086 | 191.453 / 426.623 |
| Tiny | full | 0.150 / 0.190 | 39.605 / 82.005 | 186.275 / 371.125 |
| Copy | fast | 2.222 / 2.438 | 47.686 / 94.373 | 191.278 / 643.231 |
| Copy | full | 1.673 / 2.090 | 46.647 / 87.722 | 198.906 / 772.729 |
| Geometry | fast | 1,034.278 / 1,774.123 | 534.559 / 813.940 | 1,150.428 / 1,925.871 |
| Geometry | full | 322.791 / 497.837 | 271.796 / 519.676 | 461.392 / 1,002.315 |

With full O2 the warm pool reduced median tiny dispatch time by a
factor of 4.7 relative to fresh processes. The serial path was still
far faster. The first pooled call took a median 339.422 µs versus
205.523 µs for fresh processes. The pool must exchange a readiness
message with each new worker. For geometry, reuse reduced the warm
median by 16% relative to serial execution. The pooled p95 was
slightly higher than the serial p95. The full O2 pipeline also cut
serial geometry time substantially compared with fast O2.

## One available CPU

The owner and all children inherit affinity to CPU 3. This quantifies
scheduling and process costs when parallel execution cannot help.
[Raw one-CPU timings](pool-one.json) include the process elapsed times.

| Workload | O2 | Serial | Reused | Fresh |
| --- | --- | ---: | ---: | ---: |
| Tiny | fast | 0.166 / 0.199 | 10.001 / 15.254 | 99.962 / 499.789 |
| Tiny | full | 0.163 / 0.167 | 9.889 / 18.203 | 102.504 / 299.018 |
| Copy | fast | 1.769 / 2.100 | 12.319 / 29.018 | 101.668 / 172.484 |
| Copy | full | 1.687 / 1.728 | 12.180 / 23.197 | 106.884 / 235.004 |
| Geometry | fast | 952.617 / 1,570.349 | 964.048 / 1,472.618 | 1,080.207 / 1,497.226 |
| Geometry | full | 320.815 / 449.977 | 333.979 / 650.837 | 434.365 / 642.642 |

With full O2, warm tiny calls took about one tenth of fresh process
time. On geometry the reusable pool's median was 4% higher than serial
execution. The results favor a serial policy for trivial work or a
single CPU. The current runtime follows the requested width even for
small jobs.

## Reproduce

Use the self-hosted stream compiler built from this source. The timing
runs below reuse the same 18 statically linked binaries.

```sh
python3 bench/pool.py --stream bin/c100-ir
taskset -c 3 python3 bench/pool.py --output build/pool-one.json
taskset -c 1,2,3 python3 bench/pool.py --output build/pool-three.json
```

The recorded compiler was rebuilt with `--compiler`, `llc -O=0` and
`ld -static --build-id=none -e _start`. Its LLVM matched the output of
the third hosted bootstrap stage. The programs used Debian LLVM 19.1.7
and GNU ld 2.44. The fast pipeline runs `llc -O=2 -filetype=obj`. The
full pipeline first runs `opt -passes='default<O2>' -S`. The runner
chooses these passes explicitly. The 0.88 command used fast O2 by
default. The 0.89 release command uses full O2 by default and allows
`C100_OPT=off` to select the fast pipeline.

The machine was an Intel Xeon Platinum 8573C with a container quota
of four CPU equivalents. CPU affinity restricts scheduling and does
not reserve a core. The reports include the kernel, affinity, quota,
source and executable hashes, compiler versions and randomized order.
Trials used a shared Cloud environment. Expect noise in the tails.

## Workloads and timing

- Tiny maps three `i32` identities. Its primary costs are dispatch,
  synchronization, copying and checked indexing.
- Copy maps 192 `f64` identities. This control includes the same claim
  queue and results path as geometry. It does not isolate memory
  bandwidth from dispatch overhead.
- Geometry maps 192 parameter values onto the cubic curve
  `(x, x², x³)`. For each point, the worker evaluates the three rows
  of 16 affine transforms with explicit `fma` calls and returns their
  coordinate sum. The source specifies 27,648 fused operations per
  dispatch before optimization.
  Coefficients and inputs give integer intermediates within exact
  binary64 range. An independent Python integer calculation supplies
  the expected sums for all 13 distinct input points. This scalar
  workload exercises the transform kernel. It excludes bounding boxes
  and the broader floating-point accuracy matrix from issue #8.

Each variant runs once to warm the system, then in nine independently
launched processes. A fixed shuffle changes the order every round.
The benchmark inserts two Linux `clock_gettime(CLOCK_MONOTONIC)`
calls around the single static `@batch` call in the emitted LLVM.
The interval includes the runtime checks, any worker startup, input
transfer, all job work, acknowledgments and publication. It includes
the fresh workers' teardown when the policy requires that before
publication. It excludes expression evaluation, the outer loop,
result verification and final reusable-pool teardown. Clock overhead
is included, which matters most on the smallest serial calls.

The first call per process is cold. Each tiny and copy process then
makes 100 warm calls, and each geometry process makes 20. Medians
and nearest-rank p95 values use all 900 or 180 warm observations.
Separate process timings cover launch through shutdown, checks and
timing output. The older process-per-batch numbers in issue #9 used
different timing boundaries. Compare policies within this run.
