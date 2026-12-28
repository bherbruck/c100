# Frame initialization on short calls

The [original workloads](combined.md) hide fixed overhead. The combined
matrix dispatcher reserves 353 cells even when there are no products to
compute. In 0.29 the runtime cleared the entire frame on each entry.
[Selective initialization](../docs/freestanding.md#scratch-initialization)
retains the depth check, scratch charge and all observable initial values.

The [driver](frame_driver.c) links the same C, combined and split objects
as the [six-workload comparison](frame-comparison.md) on this host. Each
sample averages a batch of calls after three warmups. It supplies zero
output capacity, poisons scratch before warmup and checks every result
against a separate exact calculation. All dimensions keep even an
all-255 result within signed 32 bits. The header and data use the
fixture's seed. Order varies within each of 31 rounds. Times are median
nanoseconds per call. P95 uses the nearest rank on batch means. See
[all samples, source hashes and build timings](frame-results.json).

| Dimension | C | Combined 0.29 | Combined 0.30 | P95 0.30 | Split 0.29 | Split 0.30 | Combined / C |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 2.28 | 42.17 | 14.44 | 18.29 | 43.35 | 23.71 | 6.33× |
| 1 | 5.78 | 66.72 | 20.25 | 23.08 | 47.04 | 28.42 | 3.50× |
| 4 | 50.36 | 109.24 | 84.09 | 89.67 | 104.24 | 90.51 | 1.67× |
| 8 | 265.88 | 388.03 | 355.48 | 421.02 | 383.53 | 365.29 | 1.34× |
| 16 | 1630.85 | 1954.39 | 1924.51 | 2092.12 | 2124.96 | 2108.12 | 1.18× |
| 32 | 11532.90 | 13580.33 | 13734.54 | 16815.85 | 13572.20 | 13427.78 | 1.19× |
| 64 | 82343.26 | 113722.21 | 114088.45 | 126201.47 | 111756.32 | 109624.03 | 1.39× |
| 95 | 271526.55 | 375772.27 | 376348.73 | 413158.36 | 369737.91 | 371784.82 | 1.39× |
| 96 | 267798.64 | 373783.73 | 373625.55 | 409563.91 | 348262.18 | 351163.09 | 1.40× |
| 97 | 282521.30 | 423617.20 | 406747.00 | 449695.60 | 414777.50 | 409992.30 | 1.44× |
| 128 | 628452.75 | 757639.75 | 735008.75 | 770029.00 | 747747.50 | 738492.25 | 1.17× |

The 1×1 combined call improved by 3.30×. Both 0×0 and 1×1 still cost
more than twice as much as C. The C function reads its argument directly.
The C100 entry also validates buffers, establishes trap recovery, stages
bytes, charges scratch and publishes the result. The split dispatcher
pays for another checked call. For larger inputs, indexing and checked
arithmetic dominate. Small differences on large matrices vary between
runs and do not establish a faster inner loop.

In the separate [paired run](frame-comparison.md), combined text grew
128 bytes and split text grew 192 bytes. Median combined compile time
was 174.6 ms before and 175.7 ms after. The combined object referenced
the reservation helper twice and the split object seven times. Neither
had undefined symbols. All six combined medians were within 2× of both
split and C.

## Reproduce

Use a separate checkout at `4726431` for 0.29. Build both drivers with
`sh bootstrap/stage0.sh`. Set `OLD` to the 0.29 driver path. Choose an
available CPU. These measurements used logical CPU 2 on an Intel Xeon
Platinum 8573C, Clang 19.1.7 and GCC 14.2.0 on Linux x86-64.

```sh
python3 bench/frame_cost.py --cpu 2 --before "$OLD" --rounds 31 --compile-rounds 7 --json build/frame.json
python3 bench/combined.py --compiler before "$OLD" --compiler after build/c100 --cpu 2 --rounds 21 --compile-rounds 7 --markdown build/comparison.md
```

Since 0.40 the driver records both elapsed and thread CPU nanoseconds
for each batch. The existing `times_ns`, `median_ns` and `p95_ns` fields
remain elapsed times. The corresponding `cpu_` fields exclude waiting
for a CPU. Their interval includes the two elapsed-clock reads, amortized
across the batch. Historical tables above use the elapsed clock alone.
