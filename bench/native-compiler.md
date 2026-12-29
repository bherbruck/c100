# A native edit to the compiler

## Two linkers on the same compiler

The native editor can now use [ELF LLD](../docs/seed-live-native.md#select-elf-lld-for-a-session).
On a shared Linux x86-64 host, LLD used **46% less linker CPU time**
on the compiler edit below. The time to first execution did not improve
consistently. Keep the GNU ld default.

| Linker | Session medians, ms | Median edit, ms | P95 edit, ms | Mean CPU for merge + link, ms |
|---|---:|---:|---:|---:|
| GNU ld 2.44 | 729.7, 1,204.1 | 1,093.7 | 1,432.2 | 249.5 |
| ELF LLD 19.1.7 | 1,092.3, 1,311.6 | 1,147.4 | 1,610.6 | 134.2 |

[Raw reports, digests and the measurement patch](native-linkers.json)
cover the [tested source](https://github.com/bherbruck/c100/tree/ba2a670ed73aec6ccf06ee785d8dbb2ab744cc9d).
The compiler and backend tools ran on CPU 4 alongside other builds.
Each session alternated the same lower-bound change in `digit` after
two full reference builds and two warmups. All 44 measured calls matched
their reference. Each edit checked 51 bodies, reused 2,350, emitted one
native body and reused 2,400. Medians and nearest-rank P95 pool the 22
elapsed samples per linker. Scheduling delays are included. Cold builds
ranged from 20.2 to 41.9 seconds.

Run from the tested checkout with an O2 direct installation in `$root`
and absolute paths to LLVM 19 llc, GNU ld and ELF LLD in the variables
below. Use `ld.lld` as the basename of the LLD path.

```sh
for linker in "$bfd" "$lld" "$lld" "$bfd"
do
    taskset -c 4 "$root/bin/c100" bench compiler/seed.c100 \
        --replace '48 <= c' '49 <= c' --native "$llc" "$linker" \
        --samples 11 --warmup 2 --call digit 48
done
```

The CPU column comes from two **separate** sessions of 15 edits each
after two warmups, GNU first. For each child, a test-only compiler
collected the user and system times returned by Linux `wait4`. For GNU
ld the 15 merges used 1.839 CPU seconds and the links used 1.904. For
LLD the totals were 1.043 and 0.971. Both still process the full cached
object. The CPU figure excludes the parent, LLVM, probe and result call.

To repeat the CPU measurement, emit `second.ll` using the fixed-point
compiler with `--compiler` on the tested seed. Apply the JSON field
`probePatch` with `patch -o probe.ll second.ll` on standard input.
Compile `probe.ll` with llc at O2 and link with GNU ld using
`-static -e _start --build-id=none`. Replace only `bin/c100-ir` in a
private copy of the installation. Use the command above once per
linker with `--samples 15`, saving standard error separately. Each
40-byte record contains five little-endian 64-bit words for user
seconds, user microseconds, system seconds, system microseconds and
operation. Operations 1–4 denote llc, merge, link and image execution.
Discard two cold sequences of 1/3/4/4 and two warmups of 1/2/3/4/4.
The remaining records must form 15 groups of 1/2/3/4/4. Sum the two
CPU times for each operation and average the merge and link sum over
those 15 groups.

## One edit to the 0.181 lexer

In [0.181](../docs/0.181.md), each native patch emitted **one function**
and retained 2,394. Both engines rechecked 51 bodies and reused 2,344.
The test changes the lower bound in `digit` so that the byte for
`0` switches from accepted to rejected. Each engine built both versions
from scratch first. Every timed call matched the expected result.

| Engine | Cold builds, s | Median edit, ms | P95 edit, ms | Peak RSS, KiB |
|---|---:|---:|---:|---:|
| Interpreter | 2.28, 2.54 | 379.8 | 492.2 | 69,928 |
| Native | 53.26, 43.75 | 1,900.0 | 2,272.9 | 554,384 |

Over eleven native edits, the relocatable merge took 6.87 s and the
final link took 6.19 s. Together they accounted for **60.7%** of the
21.50 s through first execution. LLVM code generation took 1.23 s
(5.7%). The [publication protocol](../docs/seed-live-native.md#tool-and-process-boundary)
still processes the previous object and produces a complete sealed
executable. A faster function compiler alone would leave both costs.

The [raw reports](native-compiler-0.181.json) include all timings and
source and tool digests. The interpreter ran first, then native, on
CPU 4 of a shared Linux x86-64 host during concurrent builds. These
are elapsed times including scheduling delays. P95 is the largest
sample here. The earlier experiment below used a smaller compiler.

From a standalone installation built at `4cc62746` with LLVM 19.1.7
and GNU ld 2.44, use an available CPU in place of 4 if needed.

~~~sh
taskset -c 4 bin/c100 bench compiler/seed.c100 --replace '48 <= c' '49 <= c' \
    --samples 11 --warmup 2 --call digit 48
taskset -c 4 bin/c100 bench compiler/seed.c100 --replace '48 <= c' '49 <= c' \
    --native "$(realpath "$(command -v llc)")" "$(realpath "$(command -v ld)")" \
    --samples 11 --warmup 2 --call digit 48
~~~

## Earlier comparison of semantic reuse

Editing the lower bound of `digit` in the 1,822-function compiler
changed the first native result for input 48 from 1 to 0. Two
independent full compilations established the reference answers in
each session. Every warmup and measured call matched its reference.

[Raw reports and executable digests](native-compiler.json) cover
two rounds of sessions in the order A, B, B, A on a shared Linux
x86-64 machine with four CPUs. Each session made one warmup edit and
five timed edits. Both variants had the same native patch policy.
The second enabled mixed semantic reuse in single-file native sessions.

| Per edit | A, full checking | B, mixed reuse |
| --- | ---: | ---: |
| Median through first native result | 1,297 ms | 1,015 ms |
| P95 through first native result | 2,321 ms | 1,696 ms |
| Bodies checked | 1,822 | 200 |
| Checked bodies reused | 0 | 1,622 |
| Native definitions emitted | 5 | 5 |
| Native definitions reused | 1,817 | 1,817 |
| Mean declaration work | 207 ms | 115 ms |
| Mean comparison plan | <1 ms | 41 ms |
| Mean body work | 580 ms | 280 ms |
| Mean native generation and link | 479 ms | 565 ms |
| Peak process RSS across sessions | 431,376 KiB | 431,368 KiB |

The median dropped 21.8%. Medians and P95s use nearest ranks 10 and
19 among 20 observations per variant. Elapsed measurements include
scheduling delays from concurrent release tests. Phases use arithmetic
means. Reuse also enables earlier declaration indexing. The native
phase includes the profile checks, LLVM emission and code generation,
relocatable merge, static link and startup probe. This phase accounts
for 49% of B's mean elapsed time. Neither the merge nor the final
link scales solely with the size of the changed function.

## Reusing the callback group

Four declarations used the compiler's thin callback protocol.
A further change retained their dispatch tables across eligible scalar
edits. In a separate five-edit run this left **one definition emitted
and 1,821 reused** each time. Its median was 1,664 ms, with 703 ms
mean native work. This was a separate session under load. The result
establishes the reuse count. It does not demonstrate a latency gain.
The [dispatch regression](../tools/test_seed_live_native.py) exercises
a changed indirect target, a trap, failed edit, changed producer and
removal of a callback site.

## Reproduce

Set `C100_IR` to the standalone 0.113 compiler's absolute path. Use
LLVM 19.1.7 and GNU ld on PATH. The second generation incorporates the
native benchmark transport. The same planner serves all three variants.
The engine uses llc O2. The native live session uses llc O0 for the
program under edit, including both reference builds.

```sh
set -eu
git show deee7d9:compiler/seed.c100 >subject.c100
git show 24e97ac:tools/direct.c100 >driver.c100
"$C100_IR" --compiler <driver.c100 >driver.ll
llc -O=2 -filetype=obj -o driver.o - <driver.ll
ld -static -e _start --build-id=none --fatal-warnings -o planner driver.o
for dir in fast changed group; do
    case "$dir" in
        fast) rev=24e97ac ;;
        changed) rev=5db4fc6 ;;
        group) rev=48ae9af ;;
    esac
    mkdir -p "$dir/bin"
    git show "$rev:compiler/seed.c100" >engine.c100
    git show "$rev:tools/direct.sh" >"$dir/bin/c100"
    chmod +x "$dir/bin/c100"
    cp planner "$dir/bin/c100-plan"
    compiler=$C100_IR
    for level in 0 2; do
        "$compiler" --compiler <engine.c100 >engine.ll
        llc -O="$level" -filetype=obj -o engine.o - <engine.ll
        compiler=$dir/bin/c100-ir
        ld -static -e _start --build-id=none --fatal-warnings -o "$compiler" engine.o
    done
done
for dir in fast changed changed fast fast changed changed fast group; do
    "$dir/bin/c100" bench subject.c100 --replace '48 <= c' '49 <= c' \
        --native "$(realpath "$(command -v llc)")" "$(realpath "$(command -v ld)")" \
        --samples 5 --warmup 1 --call digit 48
done
```
