# Strict floating-point loops after a call

Across two paired Linux x86-64 runs, the standalone compiler's four
checked reductions used **1.28–1.94× the CPU time of C17**. Each run checks
every bit of the final sum. This covers two simple scalar workloads,
each at two widths. It does not establish a general bound or change
the numerical profile's acceptance criteria.

A [follow-up on the cold compiler](fp-cold.md) addresses the
remaining stage-zero frame traffic on these workloads.

## What changed

On [the original revision](https://github.com/bherbruck/c100/commit/bcc2c347),
reading an input length through a C adapter before a loop made the
standalone emitter fall back to straight-line control checks. The loop
read MXCSR and the x87 control word every iteration. The
[first change](https://github.com/bherbruck/c100/commit/909841bb)
keeps the frame bit initially false across a preceding call that cannot
repeat. The first numerical use still checks both controls at the
original source span, after evaluating its operands. A skipped loop
leaves the environment unchecked. A call inside a loop, including in
its condition, can repeat and still invalidates reuse. See the
[control rules](../docs/seed-float.md#floating-point-control-checks-in-native-code)
and [adversarial tests](../tools/test_float_boundaries.py).

Moving those probes off the backedge had a small effect by itself.
For the binary64 constant step, whole-process median CPU fell from
4,507 to 4,412 µs. The inner loop still moved the rounded sum from
an SSE register to an integer register, selected the canonical NaN
with a conditional move, then reloaded the sum into SSE.

The [second change](https://github.com/bherbruck/c100/commit/14b79829)
selects the same exact canonical bits in the floating type before
bitcasting the result for storage. The unordered test remains.
LLVM 19 used a branch on unordered and kept the ordinary recurrence in
SSE. In the second paired process run, the same step fell from 4,519
to 2,205 µs. No arithmetic was reassociated, widened or fused. A
NaN-heavy workload could exercise a different branch distribution.

The independent C99 bootstrap's LLVM emitter already reused control
checks on ordinary additions. For integer-to-float casts the first
change replaces a runtime control probe and general software conversion
per iteration with a guarded conversion directly from the declared
integer width to the target precision. Every supported integer rounds
to a finite value. The interpreter keeps its independent software
conversion. Conversions from floats still use the original checked
runtime implementation in stage zero.

## Measured kernels

Each row gives median kernel CPU in microseconds over 31 measured
rounds after three warmups. A separately compiled function supplies
1,000,003 as the length. Each iteration adds 1.25 or converts and adds
the signed 32-bit integer 16,777,216 + i, starting at i = 0. That range
exercises both tie directions in binary32. Each language uses the
same uncontracted order, precision and expected output bits. The
adapter samples process CPU with Linux `clock()` immediately before
returning the length and after the final bit check. Timing excludes
process startup, printing and shutdown.

| Workload | C17 | Standalone before → after | After / C17 | Cold before → after | After / C17 |
|---|---:|---:|---:|---:|---:|
| f64 step | 655 | 3,004 → 998 | 1.52× | 3,257 → 3,350 | 5.11× |
| f32 step | 663 | 3,088 → 958 | 1.44× | 3,297 → 3,354 | 5.06× |
| i32 to f64 | 726 | 3,405 → 1,362 | 1.88× | 14,191 → 4,634 | 6.38× |
| i32 to f32 | 738 | 3,395 → 1,353 | 1.83× | 16,691 → 4,891 | 6.63× |

In a second 31-round run, the standalone medians in table order
were 766, 1,159, 1,081 and 1,057 µs against 600, 598, 604 and
608 µs C17. Cold medians were 2,822, 2,843, 3,792 and 3,779 µs.
The exact ratios varied with machine load.

In the first run the standalone compiler improved in 123 of 124 paired rounds.
The cold conversions improved in all 62 paired rounds. Cold constant
steps used slightly more median CPU with equal text sizes. Their
loop still uses the original lowering. The cold scratch frame keeps
intermediate loads and stores inside the loop. The standalone converted
loop still checks the signed addition and compares for NaN on each
iteration. There is no assumption of finite input in general code.

In the first kernel run the four standalone executables changed by −8, +4, +20 and +24 bytes
of text in table order. Cold changes were 0, 0, +112 and +48 bytes.
Single full build CPU observations ranged from 224 to 283 ms for the
new standalone, 182 to 208 ms for cold and 100 to 153 ms for C17.
They include the adapter and linking and are too few to infer a
build-time effect.

## Geometry cross-check

The [geometry harness](fp_controls.py) validated all output words and
guards. The 512-point checked body fell from 8.775 to 7.409 µs of
median thread CPU, compared with 4.799 µs C17. Separate counter
builds recorded one probe per call in both versions. The test bridge
omits public staging. The public path, whose lowering is unchanged,
measured 22.185 → 22.006 µs against 5.014 µs C17. It remains over
4× the C time. The [staging measurements](fp-controls.md) detail
the costs of transactional publication.

## Reproduction

The [samples](fp-inputs.json) contain compiler digests, tool versions,
CPU and wall timings, executable text sizes and build observations.
The original standalone and cold executables were measured before
editing the compiler. The `baseline` entry has whole-process medians
of 3,786 / 4,239 / 3,891 / 4,049 µs standalone and
3,927 / 4,529 / 7,766 / 9,374 µs cold, in table order.
Its initial wall timer included subprocess timeout polling. Use CPU for
that comparison. The `guards` and `selection` entries use fresh paired
whole-process runs against the same originals. The `kernel` entry
adds the internal timer for the table. The `repeat` entry runs the same
kernel command a second time. Each run shuffles the variants
per round. This Xeon Platinum 8573C host ran other jobs. Wall times
include substantial descheduling and CPU times also vary between runs.

Use a compatible installed stream compiler for `seed` and place LLVM
19.1.7, GNU ld and GCC 14.2 on PATH. The tested program builds use
full O2 in both C100 paths and C17 O3 with fast math and contraction
disabled. The warm compiler executables themselves use llc O0.
Use a new directory per revision and adjust CPU numbers as needed.

~~~sh
seed=/absolute/path/to/bin/c100-ir
base="$PWD/build/fp-inputs"
for rev in bcc2c347 909841bb 14b79829
do
    tree="$base/$rev"
    mkdir -p "$tree"
    git archive "$rev" | tar -x -C "$tree"
    (
        set -e
        cd "$tree"
        make CFLAGS='-O2 -Werror' build/c100
        mkdir build/bin
        cp -R std build/std
        cp tools/direct.sh build/bin/c100
        chmod +x build/bin/c100
        for tool in c100-ir c100-plan
        do
            source=compiler/seed.c100
            if test "$tool" = c100-plan; then source=tools/direct.c100; fi
            "$seed" --compiler <"$source" >build/module.ll
            llc -O=0 -filetype=obj -o build/module.o build/module.ll
            ld -static --build-id=none -e _start -o "build/bin/$tool" build/module.o
        done
    )
done
old="$base/bcc2c347/build"
new="$base/14b79829/build"
python3 bench/fp_inputs.py "$old/bin/c100" "$old/c100" --launch \
    --cpu 2 --json build/baseline.json
for rev in 909841bb 14b79829
do
    d="$base/$rev/build"
    python3 bench/fp_inputs.py "$d/bin/c100" "$d/c100" --launch \
        --before "$old/bin/c100" "$old/c100" --cpu 2 --json "build/$rev.json"
done
python3 bench/fp_inputs.py "$new/bin/c100" "$new/c100" \
    --before "$old/bin/c100" "$old/c100" --cpu 2 --json build/kernel.json
PYTHONPATH=tools python3 bench/fp_controls.py --stream "$new/bin/c100-ir" \
    --chains "$old/bin/c100-ir" --cpu 1 --json build/geometry.json
python3 tools/test_float_boundaries.py "$new/c100" "$new/bin/c100"
~~~
