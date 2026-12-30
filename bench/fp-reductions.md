# Strict reductions after an imported call

The standalone compiler at `95bbccf4` reduced median CPU time by
**7–8%** for loops that convert an i32 and add the rounded result
on every iteration. The constant-step controls stayed within 1% of
the previous compiler. The four new medians were within 2% of
optimized C17 in both runs. This result applies to the small
[single-accumulator kernels](fp_inputs.py) on this host.

## What changed

The compiler already checks the environment on the first nonempty
iteration after the input call. Before this change, every addition
also tested its own result for NaN and chose the canonical quiet
encoding. The [private local rule](../docs/seed-float.md#intermediate-arithmetic-nans)
now lets these loops normalize the accumulator once at the final bit
check. Each addition still rounds in its declared precision. No
selection moves through an observable call argument.

In the four x86-64 loops, LLVM 19.1.7 dropped a `ucomiss` or `ucomisd`
and the associated parity branch inside the loop. Both versions have
one `stmxcsr` and one `fnstcw` probe site. The conversion loops still
use `cvtsi2ss` or `cvtsi2sd` followed by a separate scalar add. The
new kernel times are similar for both workloads. Removing the branch
gave little benefit on the constant-step controls.

This change is limited to the standalone C-import path. The exported
[geometry and mesh](geometry-staging.md) programs emitted byte-identical
C API IR before and after. The cost of allocating, staging and committing
mutable public views remains a separate performance problem.

## Results

Each row reports medians of 41 shuffled rounds after three warmups,
in microseconds. The kernel timer measures CPU time between the opaque
input call and the result check and return to the timer adapter. Each
process has one thread so its CPU clock measures the work of that thread.
Whole-process CPU and elapsed times include startup and teardown.
The [raw data](fp-reductions.json) include all samples, build costs,
compiler hashes and tool versions.

| Workload | Run | Kernel C17 | Kernel cold | Kernel before → after | Process CPU before → after | Elapsed before → after |
|---|---:|---:|---:|---:|---:|---:|
| f64 step | 1 | 588 | 591 | 592 → 594 | 1766 → 1740 | 3029 → 3012 |
| f64 step | 2 | 589 | 587 | 589 → 590 | 1684 → 1705 | 2929 → 2971 |
| f32 step | 1 | 599 | 598 | 592 → 592 | 1702 → 1741 | 2954 → 2973 |
| f32 step | 2 | 597 | 601 | 592 → 591 | 1724 → 1683 | 2960 → 2945 |
| i32 to f64 | 1 | 585 | 598 | 642 → 593 | 1778 → 1699 | 3035 → 2967 |
| i32 to f64 | 2 | 595 | 593 | 646 → 599 | 1794 → 1752 | 3038 → 3005 |
| i32 to f32 | 1 | 592 | 593 | 642 → 592 | 1746 → 1697 | 3016 → 2960 |
| i32 to f32 | 2 | 610 | 601 | 647 → 602 | 1789 → 1767 | 3074 → 3022 |

The new cast kernels used less CPU in 128 of 164 paired rounds.
The shared Linux x86-64 Xeon Platinum 8573C had five visible CPUs
under a four-CPU quota. Runs used CPU 4 at nice 10. Quota contention
and process launch costs can obscure kernel improvements in elapsed
times. Compare paired observations within each run.

The table gives linked text in bytes and whole-build CPU / elapsed
milliseconds, including the adapter and link. Two builds per variant
cannot establish a compile time trend.

| Workload | Text before → after | Build 1 before → after | Build 2 before → after |
|---|---:|---:|---:|
| f64 step | 1937 → 1897 | 133 / 135 → 160 / 163 | 132 / 133 → 134 / 135 |
| f32 step | 1909 → 1889 | 129 / 130 → 137 / 139 | 132 / 133 → 136 / 137 |
| i32 to f64 | 2001 → 1961 | 133 / 134 → 136 / 138 | 133 / 134 → 136 / 137 |
| i32 to f32 | 1973 → 1937 | 131 / 132 → 135 / 137 | 137 / 139 → 136 / 138 |

## Reproduction

Use a compatible installed stream compiler for `seed`, LLVM and Clang
19.1.7, GNU ld 2.44 and GCC 14.2. The warm compilers use llc O0.
The timed executables use the full LLVM O2 pipeline or C17 O3 with
fast math and contraction disabled. The benchmark checks exact final
bits after 1,000,003 iterations. Choose an available CPU if needed.

~~~sh
set -e
seed=/absolute/path/to/bin/c100-ir
export C100_OPT="$(command -v opt)" C100_LLC="$(command -v llc)"
base="$PWD/build/fp-reductions"
mkdir -p "$base"
git archive 95bbccf4 | tar -x -C "$base"
cd "$base"
make -j1 CFLAGS='-O2 -Werror' build/c100
git -C "$OLDPWD" show 2c12f1ee:compiler/seed.c100 > build/before.c100
for rev in old new
do
    mkdir -p build/$rev/bin
    cp -R std build/$rev/std
    cp tools/direct.sh build/$rev/bin/c100
    chmod +x build/$rev/bin/c100
    src=build/before.c100
    if test "$rev" = new; then src=compiler/seed.c100; fi
    "$seed" --compiler <"$src" >build/seed.ll
    llc -O=0 -filetype=obj -o build/seed.o build/seed.ll
    ld -o build/$rev/bin/c100-ir build/seed.o
    seed=build/old/bin/c100-ir
done
"$seed" --compiler <tools/direct.c100 >build/plan.ll
llc -O=0 -filetype=obj -o build/plan.o build/plan.ll
ld -o build/old/bin/c100-plan build/plan.o
cp build/old/bin/c100-plan build/new/bin/c100-plan
build/new/bin/c100 toolchain
for r in 1 2
do
    nice -n 10 python3 bench/fp_inputs.py build/new/bin/c100 build/c100 \
        --old-standalone build/old/bin/c100 --rounds 41 --cpu 4 \
        --json "build/strict-$r.json"
done
python3 tools/test_float_boundaries.py build/c100 build/new/bin/c100
python3 tools/test_seed_import_native.py --zero build/c100 \
    --stream build/new/bin/c100-ir --cli build/new/bin/c100
~~~
