# A native edit to the compiler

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
