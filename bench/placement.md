# Native loop placement on Linux x86-64

A wrapper edit changed the time for a 96×96 matrix even when LLVM
emitted the same inner loop. Moving the code alone can reproduce that
difference. On this Xeon Platinum 8573C, the gap appeared exactly when
the innermost dot product spanned two 64-byte lines.

| Layout | Inner loop, section offsets | Section shifts that cross a line | Fits, µs | Crosses, µs | Ratio |
|---|---|---|---:|---:|---:|
| Combined | 0x7d0 through 0x7e9 | 23–47 | 651.74 | 943.06 | 1.45× |
| Split | 0x79c through 0x7b7 | 9–35 | 653.12 | 960.19 | 1.47× |

Each entry is the median across placements of the median thread CPU
time per complete call. The largest median for a loop that fit was
683.24 µs. The smallest median for a crossing was 839.28 µs. Optimized C
measured 557.49 and 570.93 µs in the two runs. C stayed at its normal
link address. The [samples](placement.json) include wall times, which
also include substantial scheduling delays on this shared host.

## Reproduce

Use the standalone compiler from commit `47852ea`, LLVM 19.1.7 and
GNU binutils 2.44. Choose an available CPU.

```sh
python3 bench/placement.py --compiler build/c100-ir-linux-x86_64/bin/c100-ir \
    --cpu 3 --rounds 31 --json build/placement.json
```

The [experiment](placement.py) emits each program once with the same O2
pipeline as [the earlier comparison](inline.md). A partial link joins
the code and read-only jump table. The test varies the starting address
from 0x500000 through 0x50003f and verifies every linked section against
the first copy byte for byte. It changes alignment on a temporary test
object only. The fixed driver checks every answer. Each of 31 rounds
randomizes the 64 placements and the C reference. A sample covers
11 calls. Neither layout changes the checks or the scratch policy.

Inspect the original object with `objdump -d`. Locate the loop from
the first zero-extending byte load through the backward conditional
jump after the multiply and add. For each offset in the table, the
first and last instruction bytes land in different lines when
`(shift + start) // 64 != (shift + end) // 64`. Group the per-shift
CPU medians in `results[layout].timings.median_p95_ns` by that test.
Recompute the offsets when changing compiler versions.

The shifts include deliberately unaligned placements. The original
objects have 16-byte section alignment, so even ordinary links can
select both groups. This experiment doesn't distinguish hardware
decode, fetch or cache effects. It doesn't establish a penalty on
other CPUs. It does explain why changing unrelated wrapper code can
move this workload by hundreds of microseconds.

See the [short-transfer comparison](short.md) for the next paired run, guard-page tests, code size and build cost.
