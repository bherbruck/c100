# Choosing a minimum amount of work per lane

Keeping a three-element identity map on the caller cut the warm median
from 42.28 µs to 0.12 µs with the thread backend. For a 192-element
binary64 copy, one lane also won in both runs. At the same length the
geometry kernel changed winners between runs. Select the minimum per
workload. The default policy remains unchanged.

Each cell gives the warm median / p95 in microseconds. The first pair
compares the original three-lane plan with a minimum of 128 (one lane).
The repeat uses the new policy for all widths. Only geometry was
repeated at a minimum of 96 (two lanes).

| Map | Backend | Original | 128 | Repeat 1 | Repeat 96 | Repeat 128 |
|---|---|---:|---:|---:|---:|---:|
| tiny | threads | 42.282 / 3993.469 | 0.123 / 0.172 | 42.044 / 133.105 | — | 0.122 / 0.149 |
| tiny | pool | 46.941 / 2999.415 | 0.124 / 0.134 | 40.058 / 211.526 | — | 0.138 / 0.174 |
| copy | threads | 42.340 / 189.564 | 0.565 / 0.592 | 47.032 / 3939.445 | — | 0.565 / 0.930 |
| copy | pool | 46.099 / 150.006 | 0.888 / 0.946 | 56.949 / 152.182 | — | 0.755 / 0.955 |
| geometry | threads | 308.874 / 745.282 | 249.367 / 452.221 | 276.183 / 616.895 | 310.323 / 3395.307 | 325.526 / 412.226 |
| geometry | pool | 221.567 / 4018.805 | 308.913 / 543.625 | 240.873 / 3787.110 | 228.340 / 4002.035 | 247.065 / 1103.502 |

## Reproduction

Use the same 0.190 standalone stream compiler for both versions.
At `80a7385f` omit the minimum option. In this checkout run the following
for each of `tiny`, `copy` and `geometry`, first with `threads`, then with
`pool`. Repeat with the backend order reversed, sweeping 1, 96 (geometry
only) and 128 in that order.

```sh
taskset -c 0-2 python3 bench/worker_limits.py --stream build/c100-ir \
  --backend threads --case tiny --request 3 --trials 11 --minimum 128
```

The [raw runs](worker-grain.json) include hashes, limits, first calls and
all warm times. Linux x86-64, Xeon Platinum 8573C, LLVM 19.1.7, GNU ld
2.44, three shared CPUs in the affinity mask, four CPUs of quota.
After a discarded process, each of 11 processes executes one cold call
and 100 warm calls (20 for geometry). The driver checks every element
after every map. The monotonic clock surrounds dispatch through join,
excluding selection and result checks. The interval includes clock
overhead, significant for the shortest calls. Tiny copies three i32
values. Copy and geometry process 192 f64 values each. Geometry checks
transformed coordinates with the integer oracle in [pool.py](pool.py).
Scheduling delays dominate some tails. These runs establish neither
uncontended scaling nor a portable crossover point.

## Indexed loops and whole-array maps

`worker_limits.py --indexed` compares two spellings of the same checked
operation. Both receive a named `usize` selected by C100
[`plan_grain`](../std/workers.c100) from the same snapshot. The original
view-based experiment above remains available without this flag.

```c100
usize lanes = choice.width;
parallel_map(src, dst, job, lanes);
```

```c100
usize lanes = choice.width;
parallel for (k in src, lanes) { dst[k] = job(src[k]); }
```

The [validation records](indexed-builds.json) use compiler source
`4c2a1703`, LLVM 19.1.7, GNU ld and the same CPU model as above.
Affinity allowed three of five online CPUs, the quota allowed four,
and the request and user cap were both 16. Each pair had different
source hashes and byte-identical LLVM and instrumented static binaries.
Sizes below include the timers, checks and startup code. Other compiler
jobs were active on the host, so these records exclude timing results.

| Workload | Backend | Minimum | Planned lanes | Reason | Fast bytes | Full bytes |
| --- | --- | ---: | ---: | --- | ---: | ---: |
| tiny | serial | 1 | 1 | Serial | 24,088 | 14,144 |
| tiny | isolated | 1 | 3 | Affinity | 30,288 | 19,696 |
| copy | threads | 128 | 1 | Grain | 41,584 | 24,616 |
| geometry | pool | 96 | 2 | Grain | 49,760 | 31,272 |
| geometry | threads | 1 | 3 | Affinity | 50,152 | 28,760 |

Run one row in both pipelines on Linux x86-64 with the standalone
compiler and LLVM. Use a matching compiler revision for the metadata.
Substitute the case, backend and minimum from the table for other rows.

```sh
stream=build/c100-ir-linux-x86_64/bin/c100-ir
for flags in --fast ''; do
    taskset -c 0-2 python3 bench/worker_limits.py --stream "$stream" \
        --compiler-revision "$(git rev-parse HEAD)" --indexed --check \
        --backend pool --case geometry --minimum 96 $flags
done
```

The fast pipeline runs llc O2 directly. Full also runs opt's default
O2 passes first. To preserve the diagnostic comparison, the generator
aligns the end of the map call with the loop's closing brace and puts
the verification cursor before either spelling. A difference in
complete LLVM or executable bytes fails validation. Each process
checks every element of every batch against the independent oracle
and resets the destination to a sentinel outside the measured interval.
The plan is computed once before dispatch. Any observed limit change
before or after a process invalidates the experiment.

For throughput, remove `--check` on a controlled host and set
`--trials 11`. Save stdout as JSON. The first order entry is a
discarded validation process for each spelling. Subsequent entries
randomize the pair order per trial. `timings` includes raw nanoseconds
per process (first dispatch followed by warm calls), median and p95,
and `warm_items_per_second` computed from total warm items divided by
total warm dispatch time. Cold here means the first dispatch, excluding
program startup. Timings include the batch call through join and
publication. Since both programs are identical after lowering, any
observed difference between the spellings measures run-to-run noise.
Sweep the workload, minimum, width cap and backend for policy decisions.
