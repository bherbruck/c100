# Range claims for simple integer maps

At 3,072 bytes the median warm map took 56.8 µs on three threads
and 60.8 µs on three retained processes. The respective baselines
were 82.5 and 116.7 µs. The 95th percentile rose for the two smallest
threaded batches that used ranges. CPU contention makes the tails
noisy. No latency guarantee follows from these results.

## Reproduce

The baseline stream came from the standalone installation at
`8f7f3961`. The candidate used the source at `c76d76ed` compiled by
the 0.187 stream with llc at O1. The benchmark builds every timed
program through LLVM 19.1.7 default O2, llc O2 and GNU ld. Paths in
the following example name the baseline installation and candidate
checkout respectively.

```sh
prior=/path/to/0.187/bin/c100-ir
mkdir -p build
"$prior" --compiler <compiler/seed.c100 >build/compiler.ll
llc -O=1 -filetype=obj -o build/compiler.o build/compiler.ll
ld -static -e _start --build-id=none -o build/stream build/compiler.o
taskset -c 0-2 python3 bench/map_scaling.py --stream build/stream \
    --range-baseline "$prior" --calls 41 --rounds 16 --output build/ranges.json
```

The [raw observations](map-ranges.json) include digests, tool versions,
CPU affinity, execution order, elapsed and child CPU times. The host
was a shared Intel Xeon Platinum 8573C. The [runner](map_scaling.py)
randomized all 16 variants in each round after a separate validation
run. Each process performed a first call and 40 warm calls. The table
pools 640 warm samples per variant. Times in µs include dispatch,
staging, joins and publication. An identity job copies each nonzero
input byte. The caller verifies every byte and clears all destinations
outside the interval. This measures scheduler overhead on uniform
work, not speedup over an ordinary copy.

| Backend | Bytes | Before median | After median | Before p95 | After p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Threads | 2,047 | 74.1 | 73.4 | 3,822.0 | 2,038.7 |
| Threads | 2,048 | 69.6 | 52.4 | 2,513.4 | 3,315.5 |
| Threads | 2,049 | 70.2 | 51.6 | 2,300.1 | 3,432.8 |
| Threads | 3,072 | 82.5 | 56.8 | 2,979.7 | 2,896.4 |
| Processes | 2,047 | 89.6 | 82.7 | 3,875.2 | 2,526.9 |
| Processes | 2,048 | 81.6 | 45.5 | 2,164.2 | 1,505.7 |
| Processes | 2,049 | 86.0 | 70.7 | 3,802.8 | 3,749.8 |
| Processes | 3,072 | 116.7 | 60.8 | 3,383.3 | 754.8 |

## Why restrict range claims?

A pilot grouping arbitrary workers on the [skew fixture](map-scaling.md)
showed a failure mode. Putting all 32,768 iterations in the first eight
jobs let a single range own all the expensive work. On 256 items the
warm median rose from 101 to 150 µs with threads and from 107 to 151 µs
with processes. Those exploratory observations motivated a narrower
rule. They are separate from the measurements in the table.

Only [eligible modules](../docs/seed-parallel-map.md#range-claims)
can select eight items per ticket. The 2,047-item control keeps
single-item claims. At 2,048 items three workers make 256 real claims
and three terminal claims. At 2,049 items the last claim owns just
one byte. The [counter test](../tools/test_seed_parallel_native.py)
reads the final counter after the joins at O0 and O2 in four modes
and checks each destination. It also checks that a second, conditional
worker disables grouping. A fixed cutoff leaves cost prediction,
work stealing and a serial crossover study open.
