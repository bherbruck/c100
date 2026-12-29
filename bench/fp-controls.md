# Strict floating-point control checks

## Reuse in synchronous LLVM code

The [guard change](../docs/seed-float.md#floating-point-control-checks-in-native-code)
reduced **15,348 control probes to one** per 512-point transform.
An empty loop still executes none. These results use the strict
[geometry](geometry.md) and [mesh](mesh-views.md) workloads. The
integer-only kernels in issues 3 and 4 exercise no floating operations.
The original and updated direct compilers produced byte-identical
freestanding IR for both `kernels.c100` and `combined.c100`.

The table gives median thread CPU microseconds per public call. Both
C100 paths use the checked C API with transactional outputs. C17 uses
the existing strict C references with the same input and expected
outputs. They check shapes or input indices but lack the C100 ABI
staging, environment traps and per-operation checking.

| Workload | C17 | C100 before | C100 after | Stage zero before | Stage zero after |
|---|---:|---:|---:|---:|---:|
| One point | 0.983 | 7.391 | 7.220 | 2.426 | 2.180 |
| 512 points | 5.535 | 54.282 | 34.151 | 655.113 | 465.974 |
| 512 faces | 19.976 | 129.576 | 89.380 | 1,037.393 | 965.649 |
| 8,192 faces | 295.815 | 1,839.512 | 1,324.431 | 15,922.160 | 15,110.978 |
| First index invalid | 3.998 | 244.316 | 238.263 | 46.232 | 41.305 |

The direct 512-point and nonplanar mesh medians remain
6.17× and 4.48× C17 respectively.
The invalid-index case exercises staging and an early return with no FP
work, so changes there should not be attributed to control checks.

### Separating loop costs

Calling the same 512-point function via the [geometry bridge](geometry.py)
removes public ABI staging. Its checked median fell from 32.473 to
12.500 µs, compared with 4.404 µs for C17 (2.84×).
A separate instrumented module counts dynamic entries to the actual
FP helper, leaving timed modules untouched. One point dropped from 18
checks to one. The finite cloud previously used 18 for the first
point and 30 for each later point. In the direct transform body, LLVM
19 now emits one `stmxcsr` / `fnstcw` pair and 27 conditional branches
instead of ten pairs and 45 branches. The inner loop still tests the
readiness bit, canonicalizes arithmetic NaNs, checks indices and
performs ordered extrema updates. These timings do not isolate the
cost of each remaining operation.

Before LLVM optimization, the number of IR probe sites fell from
10 to 5 for geometry and 45 to 13 for mesh in C100. Stage zero went
from 10 to 4 and 45 to 10. GNU `size` text bytes for the shared
libraries fell from 2,138 to 1,622 and 7,214 to 5,729 in C100,
and 17,019 to 16,843 and 35,319 to 34,799 in stage zero.

### Reproduce the comparison

The [raw samples](fp-controls.json) under `reuse` include compiler
hashes, static sites, dynamic counts, library sizes and thread CPU
nanoseconds. Use the stream driver and the independent stage-zero
driver from before and after `d2478619`. The recorded pre-change
drivers used `8132af7c` and `d9a25119` respectively. All stage-zero
drivers used matching runtime objects. The stream benchmark runs LLVM
`default<O2>` then llc O2, stage zero uses Clang O2, and C17 uses
GCC 14.2 O3 without fast math or contraction. The host used LLVM
19.1.7, binutils 2.44 and CPU 2 of a shared Linux x86-64 Xeon
Platinum 8573C. Three warmups precede 31 randomized rounds.
Each batch checks outputs and input canaries outside the timer.

```sh
python3 bench/fp_controls.py --stream after/bin/c100-ir \
    --reuse before/bin/c100-ir before/build/c100 after/build/c100 \
    --cpu 2 --rounds 31 --json build/reuse.json
```

## Intermediate NaNs in arithmetic chains

Both compilers in this [paired experiment](fp-chains.json) make one
environment probe per 512-point transform. The [updated emitter](../docs/seed-float.md#intermediate-arithmetic-nans)
reduces six static NaN selections in the affine expression to one.
Each product and sum still rounds separately. Compare columns within
this run, as clock speeds and contention differ between experiments.

Median thread CPU microseconds for 512 points, 61 rounds on one Linux
CPU, LLVM 19.1.7 full O2 and GCC 14.2.0 with strict flags.

| Interface | Before | After | C17 | After / C17 |
| --- | ---: | ---: | ---: | ---: |
| Checked body with a test bridge | 7.790 | 5.096 | 2.567 | 1.99× |
| Public call including transactional staging | 20.890 | 18.174 | 2.737 | 6.64× |

The body is near the 2× target on this input. The public call still
spends substantially more time outside the calculation. Both C17
controls use caller buffers directly. They have no publication barrier
or private staging. Raw samples include one-point inputs, probe counts,
compiler digests and tool versions. Each round shuffles implementations.
The harness checks complete output bits outside the timed region.

Run with standalone stream compilers built on either side of this
change. The measured compiler executables used llc O0 on the same
source snapshot apart from the NaN changes.

```sh
python3 bench/fp_controls.py --chains "$OLD_STREAM" --stream "$NEW_STREAM" \
    --rounds 61 --json build/fp-chains.json
```

## Transactional staging

This follow-up keeps private copies and all numerical checks. For
[dense staging](../docs/seed-exports.md) above one page and up to
1 MiB, the Linux x86-64 allocator requests `MAP_POPULATE` on its
existing private anonymous mapping. This lets the kernel prepare
the pages together instead of faulting on the first write to each.
It remains free to ignore the hint. No mapping outlives the call.
Byte-view signatures, tiny calls and the largest mappings retain
demand paging.

The rows show median thread CPU microseconds per public call
before → after. Parentheses count paired wins. Fast uses llc O2.
Full applies LLVM's default O2 passes first. This comparison uses
the same Linux host, CPU 2 and toolchain as the control reuse study.
The two workloads' emitted IR matched outside the mapping helpers.
Each pair used randomized order with seed 846, three warmups and
31 measured rounds. The [raw data](fp-controls.json) under `staging`
include compiler digests, object text sizes and timings in nanoseconds.

| Input | Fast | Full |
|---|---:|---:|
| One point | 8.32 → 8.05 (12/31) | 8.13 → 7.85 (16/31) |
| 512 points | 45.89 → 41.74 (25/31) | 31.54 → 27.93 (26/31) |
| Winding | 10.21 → 10.29 (15/31) | 9.85 → 10.08 (11/31) |
| 64 faces | 22.76 → 22.01 (21/31) | 19.17 → 17.89 (24/31) |
| 512 faces | 112.82 → 106.49 (23/31) | 82.87 → 82.12 (18/31) |
| 8,192 faces | 1,677.68 → 1,736.21 (15/31) | 1,243.35 → 1,214.82 (21/31) |
| Invalid first index | 246.74 → 174.57 (30/31) | 229.09 → 145.58 (31/31) |

The 512-point case saved 11.5% at full O2. An invalid first index
returns after input staging, skipping geometry, and saved 36.5%.
For the 8,192-face mesh, the full O2 median improved by 2.3% while
the fast median rose by 3.5% with 15 wins. That workload shows no
consistent speedup. The smallest calls still use the same flags.
Full O2 added 22 text bytes in geometry and 16 in mesh. The fast
objects each grew by 112 bytes. These samples do not measure latency
under memory pressure or on hosts with different page-fault costs.

Use the two stream compilers from immediately before and after the
staging change, both with FP guard reuse. The timed pre-change driver
was built from `d2478619`. Both workloads produced byte-identical
public API IR with the first rebuilt driver used for timing and its
successor.

```sh
python3 bench/fp_controls.py --staging before/bin/c100-ir \
    --stream after/bin/c100-ir --cpu 2 --rounds 31 --json build/staging.json
```

## Earlier experiment with memory operands

An alternative addressing mode shrank the mesh object by 107 bytes at
full O2 but gave mixed timings. For the nonplanar 8,192-face mesh it took
1.5% more thread CPU time at full O2 and 1.4% less with llc alone.

### Why the checks matter

A reached operation must report T0014 at its own span when the
floating-point controls are incompatible. An entry check can incorrectly
reject a skipped operation or mask an earlier failure. A check reused
across a trusted foreign call can miss a control change, even in a
second iteration of the same loop. The [boundary tests](../tools/test_seed_import_native.py)
exercise independent MXCSR and x87 mode changes after a successful
iteration, sticky flags, a skipped operation, trap ordering, rollback of
a staged write and recovery after restoring the controls.

The experiment leaves every dynamic check in place. The baseline
asks LLVM for two pointer registers addressing local variables. The
trial declares typed memory outputs so that `stmxcsr` and `fnstcw`
can address the stack slots directly. Both versions retain the same
side-effect annotation, memory clobber, instructions, masks and failure
branches. The [runner](fp_controls.py) changes exactly one line of the
emitted helper in a temporary module. This produced byte-identical
modules to a separately tested compiler variant for both workloads.

### Measurements

Median thread CPU microseconds per public call, baseline → trial.
The [raw samples](fp-controls.json) are nanoseconds per call. Fast
uses llc at O2. Full O2 first applies LLVM's default O2 passes.

| Workload | Fast | Full O2 |
| --- | ---: | ---: |
| Single point | 8.21 → 8.11 | 7.91 → 7.83 |
| 512 points | 76.28 → 76.62 | 52.03 → 52.45 |
| Two triangles | 10.15 → 10.01 | 9.75 → 9.92 |
| 64 triangles | 30.42 → 29.89 | 23.18 → 23.04 |
| 512 triangles | 155.49 → 155.67 | 123.14 → 115.88 |
| 8,192 triangles | 2,343.74 → 2,311.09 | 1,772.31 → 1,798.94 |
| Invalid first index, 8,192 triangles | 237.21 → 234.07 | 207.09 → 215.95 |

The 512-triangle improvement at full O2 did not carry over to larger
meshes. Even the invalid first index case moved by 4.3% at full O2.
That case exits before any geometry or floating-point operation, so it
also shows the variability in staging, layout and host load. The
measurements include the Python call and ABI checks. They cannot
isolate the cost of a single control read.

The JSON `text` arrays contain object text bytes for the [affine](geometry.md)
and [mesh](mesh-views.md) workloads respectively. Full O2 changed from
2,021 to 1,998 bytes for affine and 7,113 to 7,006 bytes for mesh.
Fast changed from 4,128 to 4,112 and 8,112 to 8,096 bytes respectively.

### Reproduce

Use the installed 0.143 stream compiler from `18e47ab`, LLVM 19.1.7
and GNU binutils 2.44. The recorded run used CPU 3 on a shared Linux
x86-64 Xeon Platinum 8573C host. Choose an available CPU.

```sh
nice -n 3 python3 bench/fp_controls.py \
    --stream build/c100-ir-linux-x86_64/bin/c100-ir \
    --cpu 3 --rounds 31 --json build/fp-controls.json
```

Both workloads run their complete output and guard checks before
timing. Each row has three warmup batches and 31 measured pairs with
randomized order using seed 846. The runner verifies buffers after
each batch. Timing is separate from CI correctness checks.
