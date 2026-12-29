# Where the 8,192-face mesh solver spends CPU time

Two runs of the [weighted standalone compiler](fp-weights.md) put the
public mesh solver at **2.46× C17 on the flat grid and 2.36× on relief**
by median thread CPU per batched call. The 2× target remains open.
The face loop accounts for roughly half of the extra CPU. Mapping,
copying and releasing private buffers account for most of the rest.
Replacing nine coordinate bounds checks with three checked subviews
gave inconsistent gains. The shipped solver and compiler are unchanged.

## Public calls without probes

Each entry below is **thread CPU / elapsed** in µs per call. The first
three columns pool 202 randomized single calls per build. The last two
pool 46 batches per build with 32 calls apiece, or 128 on the 512-face
grid. Medians are taken independently. Timing includes the host call
and status checks. Buffer setup and verification run outside timing.

| Input | C17 | C100 | C100 subviews | C17 batch | C100 batch |
|---|---:|---:|---:|---:|---:|
| Flat 8,192 | 257.0 / 260.6 | 668.6 / 738.7 | 657.1 / 693.6 | 315.3 / 1278.7 | 774.9 / 2609.3 |
| Relief 8,192 | 265.9 / 271.3 | 692.4 / 792.5 | 683.7 / 747.6 | 282.8 / 773.1 | 668.1 / 1963.1 |
| Relief 512 | 19.3 / 19.9 | 46.6 / 47.5 | 46.3 / 47.2 | 20.1 / 46.7 | 49.6 / 115.4 |
| First index invalid | 4.4 / 5.5 | 159.3 / 167.8 | 160.3 / 166.5 | 2.0 / 2.1 | 134.0 / 266.5 |
| Last index invalid | 17.8 / 19.1 | 183.5 / 188.3 | 179.2 / 193.2 | 16.0 / 16.4 | 154.9 / 280.9 |

On this busy shared host,
scheduling heavily affected batched elapsed times. Single-call thread
CPU was **2.60× C17** on both large grids. For the two runs separately
the corresponding batched ratios were 2.42× and 2.40× on flat, then
2.37× and 2.31× on relief. The ratio of pooled medians can fall outside
that range.

The coarser Linux `getrusage(RUSAGE_THREAD)` counters gave median
**user / system** times of 682 / 133 µs on flat and 612 / 87 µs on
relief for C100. C17 measured 312 / 0 and 290 / 0 µs. Separate
medians and coarse accounting mean these figures will not sum to the
thread-clock medians. Short rejection paths are particularly noisy
in these counters.

## Phase measurements

A separate build places thread-clock reads at phase boundaries.
There are no probes inside loops. Each cell gives median thread
CPU in µs. Dashes indicate work absent from the control.

| Phase | Flat C100 | Flat C17 | Relief C100 | Relief C17 |
|---|---:|---:|---:|---:|
| Private mapping | 113.0 | — | 122.3 | — |
| Enter and stage | 26.8 | — | 27.6 | — |
| Preflight | 31.9 | 24.5 | 31.7 | 24.8 |
| Faces | 371.7 | 191.3 | 378.7 | 195.1 |
| Ordered sum | 19.9 | 7.9 | 19.8 | 7.8 |
| Summary and extrema | 33.0 | 28.7 | 33.1 | 28.7 |
| Return and publish | 12.7 | — | 13.3 | — |
| Release mapping | 33.9 | — | 34.1 | — |
| Whole instrumented call | 690.9 | 275.4 | 718.7 | 279.1 |

The whole call includes ABI admission, host overhead and time outside
the markers. Instrumentation can affect register allocation, scheduling
and optimization. The whole-call medians rose about 3–7% on the large
grids. Use phase differences as estimates. On the first and last bad
index C100 spent only 0.3 and 17.8 µs respectively between staging
and publication. Neither call entered the face loop. A bad index is
an ordinary solver result, so ABI success still publishes the private
outputs with their sentinel bits intact.

The [trial](mesh_phases.py) gives the private `face` helper three
shared subviews of length three in place of the original shared view
and three offsets. Preflight already validates the indices. LLVM 19
reduced comparisons against the position length from nine to three
in the face loop and object text from 4,232 to 4,168 bytes. The trial
won only 105 of 202 paired single calls on flat and 112 on relief.
It won 21 and 25 of 46 paired batches respectively. The remaining
loop includes ordered divisions, seven Newton steps and canonical NaN
selection. These measurements do not isolate any one instruction.
The data support examining both the arithmetic dependency chain and
private allocation cost before spending more effort on index checks.

## Reproduction

Use the [weighted compiler build instructions](fp-weights.md#reproduction)
through the link of `build/weighted` at revision `8af01d3e`. The
[runner](mesh_phases.py) checks SHA-256 digests of both optimized
LLVM modules and the C control before inserting snapshot-specific
probes into private copies. It rejects mismatched IR. Use Linux
x86-64, Debian LLVM 19.1.7, GNU ld 2.44, GCC 14.2 and Python 3.10+.
The recorded CPU was an Intel Xeon Platinum 8573C. Choose an available
CPU in place of 4 when needed.

~~~sh
for run in 1 2
do
    python3 bench/mesh_phases.py --stream build/weighted --cpu 4 \
        >"build/mesh-phases-$run.json" || exit 1
done
~~~

Both uninstrumented and probed controls use C17 O3 with contraction
and fast math disabled. The standalone builds use `opt` default O2
and `llc` O2. Each run verifies all [14 fixtures](mesh-views.md#checked-inputs)
on all five builds before timing. It checks the result of every call,
then checks the full output bits, inputs, guard words and sentinels
after every timed single call and batch. Each series discards three
warmups. Each run uses the same deterministic shuffle seed.

The [raw data](mesh-phases.json) contain the two run objects in order.
Single rows begin with elapsed and thread CPU nanoseconds. For probe
builds they continue with thread CPU nanoseconds in the phase order
above, excluding the whole call and absent phases. On rejected inputs
C100 records mapping, staging, preflight through return, publication
and release. Rejected C17 rows omit phase data. Batch rows store
elapsed and thread CPU nanoseconds followed by user and system
microseconds for the entire batch. Divide by `calls` for per-call values.
