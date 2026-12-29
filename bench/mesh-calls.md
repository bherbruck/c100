# Private floating-point calls in the public mesh solver

With the [private call change](https://github.com/bherbruck/c100/commit/2f146d888954e374a23783ed687dfbd4147dbed2),
8,192 faces took **1.83× C17 on the flat grid and 1.84× on relief**
by pooled median thread CPU. Both large meshes stayed under 2× in each
of three runs. The 512-face mesh still took **2.06× C17**. Small inputs,
index rejections and elapsed time also missed the target.

## What changed

The [solver](mesh.c100) passes a sum of squares to `length_scaled`
and uses the result only in multiplication and division. The
[compiler checks](../docs/seed-float.md#private-direct-calls-in-c-exports)
let the arithmetic NaN selections at these two edges disappear.
There is still a selection for every observable arithmetic result.
The operation order and precision, seven Newton steps, depth and fuel
checks, environment guards and transactional wrapper are unchanged.

With LLVM 19 full O2 the optimized module lost one `fcmp uno` and
the integer NaN test on the Newton result. Linked text fell from
3,521 to 3,477 bytes. Geometry stayed at 1,297 bytes. Both compilers
passed all 14 mesh cases, checking results bitwise, input preservation
and guard words. Separate instrumented copies retained one environment
check per valid call and zero on bad indices. The [O0 and O2
tests](../tools/test_seed_import_native.py) exercise both precisions,
including signaling payloads, a second caller, an indirect reference,
borrows, captures and late assignments.

## Public API measurements

Median **thread CPU / elapsed** µs per call, pooling three runs of 101
shuffled rounds after three warmups each. Wins count paired rounds
with lower CPU. The host checks every status and verifies the buffers
after each batch. C17 uses GCC `-O3 -fno-fast-math -ffp-contract=off`
and writes directly to the caller's buffers.

| Input | 0.188 | After | C17 | Wins / 303 |
|---|---:|---:|---:|---:|
| One point | 9.1 / 10.7 | 9.0 / 9.9 | 0.9 / 1.0 | 156 |
| 512 points | 22.6 / 25.1 | 22.6 / 24.7 | 4.5 / 4.7 | 149 |
| 512 faces | 45.2 / 47.3 | 42.6 / 45.7 | 20.6 / 21.1 | 184 |
| Flat 8,192 | 584.6 / 1135.8 | 564.6 / 1155.2 | 308.4 / 345.8 | 179 |
| Relief 8,192 | 580.3 / 996.8 | 555.7 / 977.5 | 301.5 / 348.0 | 187 |
| First index invalid | 131.3 / 135.9 | 131.4 / 138.0 | 2.6 / 2.9 | 154 |
| Last index invalid | 149.4 / 155.4 | 151.1 / 160.6 | 15.4 / 15.9 | 149 |

Ratios use unrounded CPU medians. The flat ratios were 1.92×, 1.84×
and 1.80×, and relief was 1.86×, 1.82× and 1.83×. Flat used 0.4% more
CPU than 0.188 in the first run and 4.6% and 7.1% less in the other
two. Relief used 4–5% less each time. The 512-face results ranged from
2.01× to 2.25× C17. Scheduling on this shared host affected elapsed
time considerably. The flat elapsed median increased. Index rejection
bypasses the numerical work but still pays for [staging](mesh-words.md).

The llc-only pipeline keeps extra instructions. In a separate 41-round
comparison relief rose from 1,401 to 1,445 µs CPU with 20 wins. The
same comparison at full O2 fell from 571 to 515 µs with 30 wins.
Use the full optimization pipeline when evaluating this change.

## Reproduction

Use Linux x86-64 and copy the 0.188 installation's `bin/c100-ir`
from revision `8ba14685` to `build/before`. These measurements used
CPU 4 of a Xeon Platinum 8573C, Debian LLVM 19.1.7, GNU ld 2.44,
GCC 14.2 and Python 3. The [runner](fp_controls.py) records samples
under `thread_ns` and `wall_ns` in nanoseconds per call. Concatenate
the three public sample arrays per workload and compiler, then take
the median. Pair `stream-before` and `stream-after` at each index
for wins. Staging mode reports CPU medians for both pipelines.

~~~sh
git show 2f146d88:compiler/seed.c100 | build/before --compiler >build/after.ll
llc -filetype=obj -O=0 -o build/after.o build/after.ll
ld -static -e _start --build-id=none --fatal-warnings -o build/after build/after.o
for run in 1 2 3
do
    PYTHONPATH=tools python3 bench/fp_controls.py --cpu 4 --rounds 101 \
        --weights build/before --stream build/after --json "build/public-$run.json"
done
PYTHONPATH=tools python3 bench/fp_controls.py --cpu 4 --rounds 41 \
    --staging build/before --stream build/after --json build/pipelines.json
~~~
