# Strict floating-point control checks

## Where public calls spend CPU time

A Linux x86-64 run of [0.179](../docs/0.179.md) split thread CPU
time into user and system time. The 512-point checked body took
**1.77× C17**. The same work through the public transactional adapter
took **5.29×**. Both measurements use full O2. The private test bridge
bypasses ABI validation and rollback and is unsuitable as a public API.

| Input | C17 µs | Checked body µs | Public µs | Public / C17 | Public system share | Minor faults per public call |
|---|---:|---:|---:|---:|---:|---:|
| One point | 1.105 | 1.100 | 9.906 | 8.96× | 61.2% | 1 |
| 512 points | 5.191 | 9.197 | 27.469 | 5.29× | 42.2% | 7 |
| 8,192 faces | 309.474 | — | 892.308 | 2.88× | 12.7% | 137 |
| 8,192 faces, first index invalid | 2.252 | — | 151.072 | 67.09× | 58.4% | 137 |

Each public call incurred one minor fault per 4 KiB staging page
in every retained batch. The C17 and private controls incurred none.
No run recorded a major fault. Both mesh inputs have identical view
sizes. A bad first index still pays for the whole private mapping,
even though the solver returns before doing any geometry.

For 512 points, all three copy loops already use vector loads and
stores on this build. Measure mapping and publication separately
before tuning the copies. For a valid large mesh, most time stays in
user space. Reducing system time alone looks insufficient to reach
the 618.948 µs target. Check indexing and arithmetic in the solver too.
System time includes all kernel work on the thread. This experiment
cannot charge it all to specific syscalls or page faults.

### Measurement details

The [samples](fp-controls.json) under `system_cost_0_179` record the
compiler digest, versions and counts per batch. Build geometry with
the public, body and C17 paths of [fp_controls.py](fp_controls.py).
Use its public and C17 paths for mesh. Run the geometry and mesh
fixtures in table order on CPU 2 with three warmups and 31 measured
rounds per fixture. Shuffle the listed paths each round with
`Random(582).sample` using C17, body if available, then public as the
starting order. Prepare fresh geometry buffers or reset the mesh
outside each timed batch. Check every status, then verify complete
results and guard words outside the timer. The Python call is included.

Times are medians of the per-call thread CPU times in each batch.
For each batch, bracket the thread timer with Linux `getrusage` for
`RUSAGE_THREAD`. The system share divides the sum of system deltas
by the sum of user and system deltas over the retained rounds. These
counters have different granularity from the thread clock. Their
combined totals differed from it by at most 2.5% on this run.
Other jobs shared the machine. Treat the split as approximate.

## Sharing a check with private helpers

In 0.178 the public mesh solver checks floating-point controls **once
per successful call**, down from 24,578 checks on 8,192 faces. The
512-face case went from 1,538 to one. The direct C API keeps a
[private readiness bit](../docs/seed-float.md#floating-point-control-checks-in-native-code)
beside each call's status and fuel. The first reached numerical
operation checks the controls. Private direct calls can reuse that
check. Invalid indices at either end still trigger zero checks. The
unoptimized mesh IR has 13 static sites in both versions.

### Full O2 public calls

Median thread CPU microseconds per call on one logical CPU, over 31
paired rounds. Wins count the rounds in which the direct 0.178 build
used less CPU time than 0.177. Ratios compare it with strict C17.

| Input | C17 | Direct 0.177 → 0.178 | Change | Wins | Direct / C17 | Stage zero 0.177 → 0.178 |
|---|---:|---:|---:|---:|---:|---:|
| One point | 1.056 | 7.478 → 7.495 | +0.2% | 18/31 | 7.10× | 2.258 → 2.259 |
| 512 points | 5.337 | 26.571 → 27.359 | +3.0% | 11/31 | 5.13× | 490.478 → 493.462 |
| 512 faces | 19.870 | 70.121 → 61.383 | -12.5% | 24/31 | 3.09× | 981.852 → 998.408 |
| 8,192 faces, nonplanar | 297.858 | 1,069.508 → 936.438 | -12.4% | 23/31 | 3.14× | 15,363.520 → 15,274.716 |
| 8,192 faces, first index invalid | 4.283 | 178.929 → 171.399 | -4.2% | 15/31 | 40.02× | 46.476 → 44.299 |

The 512-point transform has no private calls to optimize. It was
slower in 20 rounds. The separate checked-body measurement moved
from 8.159 to 8.164 µs, **1.69×** its own 4.817 µs C17 control.
Both bodies checked the controls once. The test bridge bypasses
public range validation, private staging and publication. It also
changes code generation and batch size. The difference from the
public call cannot be attributed to copying alone.

To reach 2× C17, the public transform needs to save another 16.685 µs
and the large mesh 340.722 µs at these medians. A bad first index
still incurs full staging and won fewer than half its pairs.
Range checks, private storage, checked indexing and serial divisions
remain worth measuring separately. The C17 control uses caller
memory directly and lacks C100's rollback guarantee.

### A single store with the same views

A separate 0.178 run kept the public signature and both shape checks.
It replaced the loop in [geometry.c100](geometry.c100) with
`dst[0] = src[0];`. The two builds use the same buffer lengths.
The caller checked success, all input and output bits and both guard
words on each array after every batch. In the control all destination
words except the first must retain their initial bits.

| Input | Full transform | One store |
|---|---:|---:|
| One point | 7.937 µs | 8.391 µs |
| 512 points | 23.581 µs | 15.367 µs |

The one-store version still took 65% of the full median on 512 points.
It exercises range validation, mapping, staging, publication and the
host call. This experiment does not separate those costs. Use these
within-run comparisons separately from the C17 ratios above.

The [raw data](fp-controls.json) under `one_store_0_178` include
the complete control source, compiler digest and thread CPU nanoseconds
per call. Both modules used the full O2 path of [fp_controls.py](fp_controls.py)
on CPU 2 with the [geometry inputs and caller](geometry.py). Randomize
each pair with Python's `Random(904).sample`, sampling the full transform
and control in that list order. Run the one-point case first with 64
calls per batch, then the 512-point case with 16. Discard three warmup
pairs for each case before retaining 31.

### Reproduce the export comparison

Build matching independent bootstrap and standalone compilers for
0.177 and 0.178. Use each bootstrap with its own runtime objects.
The [samples](fp-controls.json) under `release_0_177_to_0_178`
include the compiler digests, versions, raw thread CPU times in
nanoseconds, library sizes and separately instrumented probe counts.
The run used LLVM 19.1.7, GNU ld 2.44 and GCC 14.2 on a shared host.

```sh
python3 bench/fp_controls.py --reuse before/bin/c100-ir before/build/c100 after/build/c100 \
  --stream after/bin/c100-ir --cpu 2 --rounds 31 --json build/export-reuse.json
```

[Counter tests](../tools/test_seed_import_native.py) exercise zero
iterations, repeated public calls and checks on both sides of an
indirect call. [Boundary tests](../tools/test_float_boundaries.py)
alternate incompatible and restored x87 and MXCSR modes and verify
earlier checks, skipped work, unchanged outputs and recovery.

## Paired release builds, 0.175 to 0.176

**The direct 512-point transform body reached 1.77× C17. Its public
call still took 5.91× C17.** The public 8,192-face mesh took 3.62×.
Both public calls used about 45% less thread CPU time than in 0.175.

This comparison uses the installed stream compilers and independent
C99 bootstrap compilers from `0046578e` and `83970062`, each with
matching runtime objects. Version 0.176 combines control reuse
(`d2478619`, both emitters) and deferred intermediate NaN packing
(`0d20dec0`, direct only). Neither release includes the later Linux
prefault change. The individual experiments below use different
compiler pairs. Their speedups cannot be added to these measurements.

### Public C ABI

Median thread CPU microseconds per call, with the same inputs and
strict C17 control in each row. Ratios use unrounded medians.

| Input | C17 | Direct 0.175 → 0.176 | Direct / C17 in 0.176 | Stage zero 0.175 → 0.176 | Stage zero / C17 in 0.176 |
|---|---:|---:|---:|---:|---:|
| One point | 0.927 | 7.272 → 6.999 | 7.55× | 2.354 → 2.109 | 2.27× |
| 512 points | 5.256 | 56.666 → 31.066 | 5.91× | 625.140 → 505.662 | 96.21× |
| 512 faces | 20.270 | 131.563 → 76.507 | 3.77× | 1,087.957 → 1,006.287 | 49.64× |
| 8,192 faces, nonplanar | 301.215 | 1,995.888 → 1,088.920 | 3.62× | 16,363.290 → 15,546.254 | 51.61× |
| 8,192 faces, first index invalid | 5.071 | 273.748 → 269.476 | 53.14× | 47.787 → 45.055 | 8.88× |

Direct 0.176 beat 0.175 in 30/31 rounds on 512 points, 29/31 on
512 faces and 31/31 on 8,192 valid faces. To reach 2× C17 it still
needs to cut 20.555 µs (66.2%), 35.967 µs (47.0%) and 486.490 µs
(44.7%) respectively from those public medians. Stage zero remains
farther from the target on all three. C17 checks shape or index
validity but uses caller memory directly and lacks the C100 trap
and rollback guarantees.

### What still costs time

The [test bridge](geometry.py) passes the views straight to the
direct compiler's checked transform body. Its separately timed C17
control avoids comparing runs with different batch sizes. There is
no bridged measurement for stage zero or mesh.

| Input | C17 | Direct body 0.175 → 0.176 | Body / C17 in 0.176 | Dynamic FP probes per call |
|---|---:|---:|---:|---:|
| One point | 0.912 | 1.013 → 0.961 | 1.05× | 18 → 1 |
| 512 points | 4.448 | 32.465 → 7.853 | 1.77× | 15,348 → 1 |

The 512-point body saved 75.8% and beat its predecessor in every
round. The gap between the public and bridged 0.176 medians is about
23 µs. This includes differences in code generation and measurement
overhead, so it cannot be assigned wholly to copying. The public
wrapper validates all views, maps 24,720 bytes of private cells
and copies both views in, then copies the destination back only
after success. That is 37,056 bytes of logical transfers per call.

The large mesh stages 560,208 bytes across four views even when the
first index is invalid. The solver returns 4 before reaching any FP
operation, with ABI success and unchanged outputs. This control
favored 0.176 in only 15/31 pairs. It points to mapping and copying
as the next public costs to investigate, while the valid mesh also
does substantial extra work in the checked face loops.

The direct mesh counts show where probes remain. The nonplanar mesh
fell from 534,185 to **24,578 probes** per public call. The 512-face
mesh fell from 33,765 to 1,538. Both now make three probes per face
plus two in the solver. Both invalid index cases used zero in both
versions, including a bad index in the last face.

The 0.176 mesh assembly still reads MXCSR and the x87 control word
inside the face loop. Each nondegenerate face makes a fresh check,
calls `length_scaled` with its own check, then checks again after
that call. The [0.178 comparison](#sharing-a-check-with-private-helpers)
measures reuse within a single public call.
There are also checked indices and serial divisions in that loop.
Probe counts alone do not apportion the time among these costs.

For stage zero, [shared-library lowering](../bootstrap/llvm.c) still
emits a [fuel call](../runtime/trap.c) per checked IR instruction.
That path deserves a separate profile before attributing the large
remaining gap to floating-point work. Any optimization must preserve
fuel exhaustion at the same source span.

### Checks and reproduction

The [raw data](fp-controls.json) under `release_0_175_to_0_176`
include compiler SHA-256 digests, tool versions, every thread CPU
sample in nanoseconds and probe counts. The probe counters run in
separate copies of the transform and mesh. The mesh counts come
from a second invocation with the same compiler hashes and library
sizes. Only the original 31-round run supplies timing samples.

The table compares static helper sites in unoptimized IR and GNU
`size` text bytes in the public libraries. For stage zero the runner
counts sites in the ordinary
module with a stub entry point. A static site may execute many times.

| Emitter and workload | Static FP sites | Library text bytes |
|---|---:|---:|
| Direct geometry | 10 → 5 | 2,138 → 1,693 |
| Direct mesh | 45 → 13 | 7,214 → 5,219 |
| Stage zero geometry | 10 → 4 | 17,019 → 16,843 |
| Stage zero mesh | 45 → 10 | 35,319 → 34,799 |

Both releases and C17 passed all 11 [geometry](geometry_oracle.py)
and 14 [mesh](mesh_views.py) fixtures. Checks compare complete output
bits including NaNs, subnormal ties and signed zeros, input bytes,
canaries, statuses and malformed geometry view rollback on the public
C100 paths. Every timed batch rechecks results and buffers. At O0 and
O2 each release passed [192 control paths and 28 staged calls](../tools/test_float_boundaries.py)
across both emitters, including control changes on calls, skipped
operations, exact T0014 spans and preservation of caller data.
The [probe tests](../tools/test_seed_import_native.py) also confirmed
the 0.176 counts on loops with and without work and rechecks after
foreign calls and indirect callbacks. The 23 [IEEE and trap fixtures](../tools/test_seed_float_native.py)
also matched the 0.176 stage-zero interpreter at both llc levels
using the installed stream compiler, including fused rounding,
non-contracted chains and conversion failures.

Use a build directory for each revision containing `c100`, its
runtime objects and the extracted standalone package. The run used
CPU 2 on a shared Linux x86-64 Xeon Platinum 8573C, LLVM and Clang
19.1.7, binutils 2.44 and GCC 14.2. Direct uses LLVM `default<O2>`
then llc O2. Stage zero uses Clang O2. C17 uses O3 with fast math
and contraction disabled. Each row used three warmups and 31 rounds
in randomized order with seed 846. Treat these as paired observations
on this host, including the calling overhead.

```sh
direct=c100-ir-linux-x86_64/bin
nice -n 4 python3 bench/fp_controls.py --stream "$after/$direct/c100-ir" \
    --reuse "$before/$direct/c100-ir" "$before/c100" "$after/c100" \
    --cpu 2 --rounds 31 --json build/paired.json
for root in "$before" "$after"; do
    python3 tools/test_float_boundaries.py "$root/c100" "$root/$direct/c100"
done
```

## Follow-up on the combined compiler

This separate [staging comparison](fp-controls.json) under
`staging_after_0_176` starts at the 0.176 stream compiler above.
It compares a local candidate at `4a2bf05c` containing bounded
[Linux prefaulting](../docs/seed-exports.md). Both sides already
include control reuse and deferred NaN packing. The earlier
`staging` experiment below predates the NaN change.

The table shows median thread CPU microseconds per public call.
Parentheses count pairs in which the candidate used less time.
Both pipelines use llc O2. Full also runs LLVM `default<O2>`.
This run used the same hardware, tools and CPU as the release
comparison with three warmups, 31 randomized pairs and all output
and guard checks. It has no C17 column. Use only within-row pairs
for this comparison.

| Input | Fast | Full |
|---|---:|---:|
| One point | 8.23 → 7.96 (19/31) | 7.96 → 8.15 (11/31) |
| 512 points | 39.85 → 36.43 (24/31) | 28.02 → 23.45 (24/31) |
| Two faces | 10.10 → 10.19 (14/31) | 9.56 → 9.54 (14/31) |
| 64 faces | 22.09 → 20.49 (23/31) | 17.25 → 15.73 (25/31) |
| 512 faces | 95.56 → 91.29 (20/31) | 70.27 → 65.39 (23/31) |
| 8,192 faces, nonplanar | 1,402.97 → 1,339.42 (25/31) | 1,055.34 → 970.79 (27/31) |
| 8,192 faces, first index invalid | 254.17 → 178.20 (29/31) | 235.66 → 141.58 (31/31) |

Full O2 saved 16.3% on 512 points and 8.0% on the valid nonplanar
mesh. The invalid index control saved 39.9% without doing any geometry.
The one-point and two-face inputs stay below the prefault threshold
and showed mixed results, including a 2.4% slower full O2 singleton.
Prefaulting is a Linux hint and results can vary with memory pressure.

For both workloads the emitted IR matched byte for byte outside the
mapping helpers. Full O2 object text grew from 1,576 to 1,598 bytes
for geometry and 5,118 to 5,134 for mesh. Fast object text grew by
112 bytes each. These are object sizes before linking, unlike the
shared-library sizes above.

The candidate's [page and fault tests](../tools/test_seed_import_native.py)
passed at O0 and O2. They exercise the actual mapping path and
instrumented variants for flag selection, failure cleanup and
rollback. A successful map still provides private scratch. All
caller-visible writes still wait for success.

Run in the `4a2bf05c` checkout with `after` set to the same 0.176
build directory as above. The first translation uses 0.176's older
compiler templates. Translating twice picks up the candidate templates.
The resulting compiler reproduced its LLVM byte for byte.

```sh
base="$after/c100-ir-linux-x86_64/bin/c100-ir"
stream="$base"
for stage in once post; do
    "$stream" --compiler <compiler/seed.c100 >"build/$stage.ll"
    llc -filetype=obj -O=0 -o "build/$stage.o" "build/$stage.ll"
    ld -static -e _start --build-id=none -o "build/$stage" "build/$stage.o"
    stream="build/$stage"
done
build/post --compiler <compiler/seed.c100 | cmp - build/post.ll
nice -n 4 python3 bench/fp_controls.py --stream build/post --staging "$base" \
    --cpu 2 --rounds 31 --json build/staging-after.json
```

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

## Live native workers

We compared the 0.193 stream compiler with the activation-local check
on Linux x86-64 using LLVM 19 and GNU ld. The benchmark captures the
actual module and call packet submitted by each compiler, checks
against the VM and rebuilds the worker at the shipping `llc -O=0`.
Each sample launches a fresh worker for 250,000 iterations of binary64
addition and multiplication followed by a checked integer conversion.
The expected result is 500001. We discard one warm-up pair, randomize
the order within each pair and measure child CPU and elapsed time
including process startup. Builds and tracing are outside the timer.

| Pairs | CPU | Median worker CPU (ms), before → after | Median elapsed (ms), before → after |
| ---: | ---: | ---: | ---: |
| 31 | 2 | 73.882 → 72.284 | 91.370 → 78.370 |
| 51 | 1 | 73.547 → 72.319 | 82.752 → 82.922 |

The two runs reduced median CPU time by 2.2% and 1.7%. Other builds
shared the host. Elapsed results varied too much to claim a wall time
improvement. Text grew from 10,430 to 10,494 bytes and the object grew
from 19,432 to 19,496 bytes. The loop now needs one control probe in
place of 500,001. The per-instruction fuel debits, operand stack traffic
and calls to checked runtime helpers remain. This measures operation
execution in a live worker and excludes publication and client latency.

[Raw samples](fp-live.json) can be reproduced with both stream compilers,
`strace`, LLVM, GNU binutils and an allowed CPU number.

```sh
python3 bench/fp_controls.py --live /old/bin/c100-ir --stream /new/bin/c100-ir \
    --cpu 2 --rounds 31 --json /tmp/live.json
```

A separate test instruments the worker at O0 and O2. It counts probes
on taken and skipped branches and across nested calls, enables
flush-to-zero at a chosen probe and checks the exact failing span.
The timing runs use the original worker code.
