# Stage-zero scalar loop measurements

The C99 bootstrap's optimized LLVM path now runs the four
[strict reductions](fp-inputs.md) in **0.96–1.68× C17 CPU time** across
two paired runs on Linux x86-64. The previous implementation took
4.74–6.85× C17 on the same samples. All 248 paired comparisons took
less CPU after the change. These measurements cover small scalar
loops with one input call. They do not establish the same bound for
aggregate, async or live workloads.

## How the storage affects time

The previous emitter stored intermediate values directly in the
runtime frame. On the i32 to binary64 workload, the optimized loop
still wrote frame cells for the integer expression, temporary
addresses and cast result. The running sum moved between integer and
floating registers for NaN selection. A first experiment changing only
the selection failed to improve both widths consistently.

The new [storage selection](../docs/seed-float.md#scalar-loop-storage-in-stage-zero)
uses distinct zeroed local cells where a local address cannot escape.
LLVM can then promote the cells to registers. Inputs and call windows
stay in the runtime frame and the entire original allocation remains
charged. The checked integer additions, first-use environment probes,
source spans, unordered comparisons and canonical NaN encodings
remain. Selecting the canonical bits in the floating type lets LLVM
keep the running sum in SSE. A branch weight favors ordered results
without ruling out NaNs.

This optimization requires a single-cell result and a synchronous
executable at O2. It skips functions above 128 frame cells or 512
instructions. Callers require a program-wide bound of one cell per
function result. Dynamic memory access, address escape, aggregate
copies and unsupported operations keep the original storage.
[Selector regressions](../tools/test_leaf.py) inspect real LLVM input
to Clang at O0 and O2. They also check multi-cell results, borrowed
locals, stack exhaustion, overflow before conversion, invalid casts,
signed zero, subnormals, signaling NaNs and fused arithmetic. The
[boundary suite](../tools/test_float_boundaries.py) rechecks the
source of a trap when an imported call changes control modes.

## Results

Each duration is the median of 31 kernel CPU samples in microseconds,
after three warmups. Two runs used the same executables for the
compilers and fresh builds of the timed programs. The separate C100
standalone compiler stayed unchanged. It serves as a reference for
the installed path.

| Workload | Run | C17 | Standalone | Cold before | Cold after | Cold after / C17 |
|---|---:|---:|---:|---:|---:|---:|
| f64 step | 1 | 621 | 995 | 3,042 | 631 | 1.02× |
| f64 step | 2 | 634 | 930 | 3,108 | 610 | 0.96× |
| f32 step | 1 | 625 | 1,003 | 3,011 | 623 | 1.00× |
| f32 step | 2 | 618 | 918 | 2,929 | 621 | 1.00× |
| i32 to f64 | 1 | 623 | 1,117 | 4,270 | 994 | 1.60× |
| i32 to f64 | 2 | 643 | 1,208 | 4,248 | 1,022 | 1.59× |
| i32 to f32 | 1 | 623 | 1,230 | 4,244 | 1,049 | 1.68× |
| i32 to f32 | 2 | 630 | 1,214 | 4,246 | 1,056 | 1.68× |

The [raw samples](fp-cold.json) include whole-process CPU, elapsed
time and full build costs. Elapsed times varied considerably under
load on this shared Xeon Platinum 8573C. The table below shows linked
text size in bytes, identical between runs, and the two observed
build CPU times in milliseconds. The latter include the adapter and
linker. Two builds per cell are insufficient to establish a compile
time trend.

| Workload | Text before → after | Build before | Build after |
|---|---:|---:|---:|
| f64 step | 8,107 → 7,715 | 171 / 160 | 173 / 151 |
| f32 step | 8,131 → 7,671 | 171 / 145 | 159 / 160 |
| i32 to f64 | 8,303 → 7,739 | 176 / 183 | 158 / 182 |
| i32 to f32 | 8,255 → 7,687 | 182 / 158 | 168 / 170 |

## Reproduction

Use the [previous procedure](fp-inputs.md#reproduction) to obtain
the standalone driver from 14b79829. The cold reference is 38209a3d,
which has the same compiler source. Use LLVM and Clang 19.1.7,
GNU ld 2.44 and GCC 14.2 on PATH. The [driver](fp_inputs.py)
builds C100 at O2 and C17 at O3 with contraction and fast math off.
It shuffles the variants for each round, runs 1,000,003 iterations
inside the timed region and checks all final bits before accepting
any sample. Select an available CPU in place of 2 if needed.

~~~sh
set -e
direct="$PWD/build/fp-inputs/14b79829/build/bin/c100"
base="$PWD/build/fp-cold"
for rev in 38209a3d c0e4f549
do
    mkdir -p "$base/$rev"
    git archive "$rev" | tar -x -C "$base/$rev"
    make -C "$base/$rev" CFLAGS='-O2 -Werror' build/c100
done
old="$base/38209a3d/build/c100"
new="$base/c0e4f549/build/c100"
for run in 1 2
do
    python3 bench/fp_inputs.py "$direct" "$new" --old-cold "$old" \
        --rounds 31 --cpu 2 --json "$base/run-$run.json"
done
python3 tools/test_leaf.py "$new"
python3 tools/test_recursion.py "$new"
python3 tools/test_float.py "$new"
python3 tools/test_float_live.py "$new"
python3 tools/test_float_boundaries.py "$new" "$direct"
~~~
