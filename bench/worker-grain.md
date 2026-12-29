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
