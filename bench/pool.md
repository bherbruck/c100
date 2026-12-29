# Synchronous map dispatch on Linux x86-64

The [runner](pool.py) measures the direct backend's single-worker loop,
reusable workers and explicit fresh processes at revision `af2a7ed`.
The two process policies request three workers. All three policies check
every output after every batch. See [runtime semantics](../docs/seed-parallel-map.md)
for cancellation, traps, isolation, teardown and limits. The
[uniform and skewed workloads](map-scaling.md) separately compare
the standalone pool with reusable C17, C++20 and Rust threads.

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

## Checked C100 scheduling policy

[Paired runs](pool_policy.py) compare the 0.90 stream compiler at
`9bc8d25` with the checked scheduling policy in `991b967`. These
measurements reuse the three workloads above and explicitly select
the same two O2 pipelines. The candidate compiler came from the
0.90 compiler's `--compiler` output, `llc -O=0` and the static link
command above. Both compilers used identical C100 benchmark inputs.

Each round shuffled the workload order, then ran the two revisions
of each variant back-to-back in randomized order. One initial round
was discarded. The data files record the before and after median
warm latency **per invocation** in nanoseconds. Each median covers
100 tiny or copy batches or 20 geometry batches. The table shows
the median of these per-process medians in microseconds and the
median of the paired after/before ratios. Ratios are computed within
pairs before aggregation. These statistics differ from the pooled
observations in the earlier tables.

| CPUs | Workload at full O2 | Before (µs) | After (µs) | Paired ratio |
| --- | --- | ---: | ---: | ---: |
| 2, 3, 4 | Tiny, pooled | 36.081 | 33.508 | 0.922 |
| 2, 3, 4 | Copy, pooled | 44.936 | 45.259 | 1.007 |
| 2, 3, 4 | Geometry, pooled | 227.029 | 227.906 | 1.003 |
| 2, 3, 4 | Tiny, serial | 0.164 | 0.164 | 0.994 |
| 4 | Tiny, pooled | 9.873 | 9.768 | 0.985 |
| 4 | Copy, pooled | 12.085 | 12.145 | 1.006 |
| 4 | Geometry, pooled | 320.833 | 325.532 | 1.001 |

The [81 three-CPU pairs](pool_policy_three.json) and
[50 one-CPU pairs](pool_policy_one.json) per variant include the
fast pipeline and serial controls. For the full O2 pool, the median
paired ratios for copy and geometry were within 1% of parity. The tiny parallel result
varied with scheduling. In preliminary runs shuffling all revisions
and policies together, full O2 tiny dispatch was 1–6% slower with
the candidate. The paired result above was faster. This variation
does not establish a reliable improvement or slowdown.

To reproduce, point `BEFORE` and `AFTER` at the respective
`c100-ir` executables and run

```sh
taskset -c 4 python3 bench/pool_policy.py --before "$BEFORE" --after "$AFTER" \
    --rounds 50 --output build/policy-one.json
taskset -c 2,3,4 python3 bench/pool_policy.py --before "$BEFORE" --after "$AFTER" \
    --rounds 81 --output build/policy-three.json
```

## Scoped shared-memory comparison

To include three joined Linux threads alongside the original process and serial
policies, use a compiler with `--serial-result` and `--threads-result`
support and a separate folder.

```sh
python3 bench/pool.py --stream build/c100-ir --threads --folder build/pool-threads \
  --output build/pool-threads.json --trials 9
```

Each workload uses one source byte string requesting three workers.
`--serial-result` runs it on the caller without editing the width. The build
record stores the source digest, request, effective worker count and compiler
option. Before timing, the runner checks all 24 case descriptions against
the workload generator. Without `--threads`, the original three-policy run
keeps its explicit width-one serial source.

The harness checks the same results for all four policies under fast and full
O2. The first call includes lazy startup. Later calls reuse threads
and the bounded input and staging mapping. Every timed batch still
includes dispatch, result ordering and the join of its jobs. Process
elapsed time includes final teardown.

Use `--thread-startup` to add a fifth policy, creating and joining new
threads on every map. The same 30 executable variants run in shuffled
order. The tables above predate the thread policies.

```sh
taskset -c 1 python3 bench/pool.py --stream build/c100-ir --threads --thread-startup \
  --folder build/teams --output build/teams.json --trials 3
```

### Thread startup comparison

These full O2 medians in microseconds use compiler `29eb8b92`, LLVM 19.1.7
and GNU ld 2.44 on a shared Xeon Platinum 8573C host. All workers were
pinned to CPU 1 to measure scheduling overhead. Each executable had
one discarded invocation and three measured invocations, giving three
first calls and 300 warm samples per workload (60 for geometry).

| Workload | First, fresh | First, reused | Warm, fresh | Warm, reused | Warm, process pool | Warm, serial |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Tiny | 1438.80 | 4780.86 | 58.58 | 6.26 | 14.05 | 0.14 |
| Copy | 170.83 | 97.54 | 60.46 | 10.32 | 17.45 | 0.30 |
| Geometry | 3094.34 | 6524.34 | 411.32 | 331.66 | 370.23 | 326.83 |

Reuse cut warm median time by 89% for tiny, 83% for copy and 19%
for geometry. Serial won each single-CPU comparison. First calls varied
widely and geometry's warm p95 increased from 4.85 to 6.18 ms. This
run leaves multicore speedup and tail latency under load open.

### Paired affinity and tail latency

`pool_affinity.py` runs each full O2 executable from the five-policy set
on the first CPU and on all three CPUs of the supplied mask. Both runs
use the same executable bytes. Each round shuffles workloads and
randomizes the order within each pair. The first pair for each executable
warms the host and is discarded. Every invocation starts a fresh process,
checks all outputs, and records the first map separately.

```sh
python3 bench/pool.py --stream build/c100-ir --threads --thread-startup \
  --folder build/teams
taskset -c 0-2 python3 bench/pool_affinity.py --folder build/teams \
  --output build/pool-affinity.json --trials 9
```

The [paired observations](pool-affinity.json) use compiler `a82d8e7e`
and LLVM 19.1.7. For each workload and policy the table reports pooled
warm median and p95 in microseconds from nine processes per mask
(900 maps per mask, or 180 for geometry). CPU usage counts child
user and system time divided by total elapsed time over whole process
runs, including startup and shutdown. A value over one indicates
concurrent CPU use. The throttle count records runs during which the
shared cgroup reported any quota throttling. These counts apply to
the group, so they cannot attribute individual delays to a worker.

| Workload | Policy | Median / p95, one CPU | Median / p95, three CPUs | CPU usage, three | Throttled, three |
| --- | --- | ---: | ---: | ---: | ---: |
| Tiny | Serial | 0.11 / 0.11 | 0.11 / 0.14 | 0.02 | 1/9 |
| Tiny | Fresh | 44.46 / 3883.71 | 49.67 / 7941.85 | 0.05 | 6/9 |
| Tiny | Reused | 4.60 / 3942.77 | 7.83 / 11953.47 | 0.01 | 4/9 |
| Copy | Serial | 0.19 / 0.20 | 0.19 / 0.19 | 0.05 | 0/9 |
| Copy | Fresh | 45.57 / 4024.55 | 52.04 / 7547.64 | 0.06 | 6/9 |
| Copy | Reused | 6.44 / 3883.17 | 7.93 / 6656.27 | 0.02 | 5/9 |
| Geometry | Serial | 234.97 / 14598.90 | 234.94 / 732.37 | 0.14 | 2/9 |
| Geometry | Fresh | 314.62 / 5016.27 | 439.81 / 13139.98 | 0.08 | 7/9 |
| Geometry | Reused | 262.46 / 8090.52 | 2735.62 / 11457.59 | 0.06 | 6/9 |

The host allowed four CPU-seconds per second across five logical CPUs.
Of the 135 measured processes on each mask, 62 on one CPU and 77 on
three overlapped a cgroup throttling event. This includes both process
backends, whose results are also in the JSON. Even the serial geometry
p95 varied from 14.60 ms to 0.73 ms across masks.

With three CPUs available, reused geometry workers took longer in all
nine paired comparisons of within-process warm medians. Those medians
ranged from 387 to 4,287 µs, with CPU use averaging only 0.06 cores
over the process runs. This is a contention result. It does not establish
scaling on idle cores or support a worker selection threshold. Rerun on
reserved, separately pinned cores with sufficient dedicated quota before
using the tails for a latency budget.
