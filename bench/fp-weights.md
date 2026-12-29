# Keeping the checked mesh solver on LLVM’s hot path

Branch weights lowered median thread CPU time for the [8,192-face
relief mesh](mesh-views.md) by **15.6%** and the flat grid by **16.0%**.
The public solver still took **2.32× and 2.35× C17** respectively.
These are full O2 measurements on one shared Linux x86-64 host.

## What changed

With [0.183](../docs/0.183.md), LLVM 19.1.7 assigned an inlining threshold
of 45 to the call to `length_scaled` inside `face`. The call follows
a sequence of checks. LLVM estimated an inline cost of 130 in `face`
and 95 after later simplifications. The assembly kept a separate
call per nondegenerate face and a loop over seven Newton steps.

[The lowering change](https://github.com/bherbruck/c100/commit/8af01d3ea4cc2a304a898150b0702e345639564b)
gives successful C API guards a 2000 to 1 weight over traps and gives
arithmetic NaNs a 1 to 2000 weight on canonicalization. These are hints,
with no fast-math flags. LLVM raised the threshold to 225, inlined the
helper and completely unrolled the seven steps. The optimized solver
still has ordered scalar divisions. Other targets and LLVM versions
may make different choices.

Removing only these two metadata definitions and their attachments
from the emitted geometry and mesh IR recovered the original bytes
for both kernels. The original branches, source operands, fuel and
depth accounting, FP checks, storage policy and publication order
are intact. Separate instrumented builds measured one FP probe per
valid mesh and zero on the index rejections, before and after. All
14 mesh cases passed, including full bit comparisons, unchanged inputs,
guard words and preserved sentinels. The [boundary tests](../tools/test_seed_import_native.py)
also check signed zero and canonical binary32 and binary64 NaNs at O0 and O2.

## Public calls

Each cell shows **thread CPU / elapsed** microseconds per call.
The columns are separate medians over 41 randomized rounds after three
warmups. [Raw samples](fp-weights.json) include batch sizes, tool
versions, source and compiler digests, control counts and size results.
The optimized C17 builds use the same arithmetic order with contraction
disabled. They lack the public C100 staging and rollback costs.

| Input | C17 | Before | Weighted |
|---|---:|---:|---:|
| One point | 0.883 / 0.910 | 8.316 / 8.558 | 8.279 / 8.304 |
| 512 points | 4.619 / 4.653 | 23.728 / 23.788 | 23.735 / 23.814 |
| 512 faces | 20.200 / 20.257 | 62.088 / 62.824 | 49.942 / 50.043 |
| 8,192 flat | 286.589 / 287.508 | 801.174 / 831.736 | 672.876 / 688.523 |
| 8,192 relief | 291.202 / 300.727 | 800.046 / 981.442 | 675.133 / 717.613 |
| First index invalid | 2.430 / 2.689 | 135.482 / 136.173 | 130.608 / 132.155 |
| Last index invalid | 14.503 / 14.724 | 146.457 / 146.903 | 146.894 / 147.379 |

The weighted solver used less CPU in 40 of 41 flat rounds and 39 of
41 relief rounds. The 512-point comparison was effectively unchanged.
The early return still pays for the [private staging pages](fp-controls.md).
It costs about 131 µs even when no geometry runs. Further work should
measure staging and the remaining bounds and NaN checks separately.
The early return does not establish an exact cost for any one component.

## Reproduction

Use an installed 0.183 stream compiler for `old` and LLVM 19 tools
on PATH. Change CPU 4 to an available CPU. The test runner uses
Python for independent timing and validation. The compiler rebuild
uses the installed compiler, LLVM and the linker.

~~~sh
old=/absolute/path/to/0.183/bin/c100-ir
mkdir -p build
git show 8af01d3e:compiler/seed.c100 | "$old" --compiler >build/weighted.ll
llc -filetype=obj -O=0 -o build/weighted.o build/weighted.ll
ld -static -e _start --build-id=none --fatal-warnings -o build/weighted build/weighted.o
PYTHONPATH=tools python3 bench/fp_controls.py --weights "$old" \
    --stream build/weighted --cpu 4 --rounds 41 --json build/weights.json
"$old" --c-api <bench/mesh.c100 >build/before.ll
build/weighted --c-api <bench/mesh.c100 >build/after.ll
sed -e '/^!2[36] = /d;s/, !prof !2[36]$//' build/after.ll | cmp - build/before.ll
for version in before after
do
    opt '-passes=default<O2>' -pass-remarks-missed=inline \
        '-pass-remarks=inline|loop-unroll' -S "build/$version.ll" -o "build/$version-opt.ll"
    llc -O=2 -relocation-model=pic "build/$version-opt.ll" -o "build/$version.s"
done
~~~

For the separate compilation comparison, run `opt -passes='default<O2>' -S -o - -`
and pass its output bytes to `llc -relocation-model=pic -filetype=obj -O=2 -o OBJECT -`.
Exclude remarks, frontends and linking. Pin to CPU 4, use Python
`Random(947).sample(["before", "after"], 2)` for each pair and discard
the first of ten pairs. Bracket both processes with child user plus
system CPU time and a monotonic wall clock. The independent
`compile_cpu_wall_us` samples give median CPU **219.886 → 225.739 ms**
and wall **583.698 → 586.217 ms**. Object text fell from 4,452 to
4,232 bytes. The linked mesh library’s text fell from 4,569 to 4,345
bytes while geometry grew from 1,505 to 1,560 bytes.
