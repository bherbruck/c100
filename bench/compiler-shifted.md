# Reusing shifted compiler bodies

On a real edit to the 0.137 compiler, adding two parentheses previously
invalidated all 2,034 functions. The [paired measurements](compiler-paired.json)
now show **46 checks and 1,988 reused bodies** on every edit and undo.
All four [edit shapes](compiler-edits.md) change the result of `digit(48)`
from one to zero. The caller verifies that reversing the edit restores one.

## Paired live sessions

The baseline is the standalone 0.137 compiler at `0c3317f`. The candidate
is the development compiler at `dfdae4f` before the later storage and
planner changes. Both read the same 3,002,723 bytes. Each pair runs both
compilers on the same saved file, with randomized order. Elapsed time
runs from sending the reload through the first interpreted result.

| Edit | Baseline p50 / p95 ms | Candidate p50 / p95 ms | Faster pairs | Session CPU seconds before / after |
| --- | ---: | ---: | ---: | ---: |
| Literal | 224.1 / 366.6 | 191.0 / 267.9 | 13 of 21 | 4.89 / 4.31 |
| Longer | 316.8 / 664.3 | 247.5 / 686.8 | 17 of 21 | 6.27 / 5.20 |
| Parentheses | 683.8 / 1,056.0 | 198.7 / 339.1 | 21 of 21 | 14.93 / 5.00 |
| Signature | 633.9 / 944.9 | 159.8 / 229.2 | 21 of 21 | 13.65 / 3.99 |

Each session includes cold startup, two warmups, 21 measured edits and
a final unresolved name. Both versions reported E0301 and kept the prior
revision callable. Session CPU covers that entire process tree. Times
come from a shared Linux x86-64 machine running other release checks.

The medians improved by 3.44× for parentheses and 3.97× for signature
spacing. The other two edits already reused 1,988 bodies. The longer
edit's p95 increased and the literal result varied across runs.

## Separate phase samples

The [baseline](compiler-edits.json) and [candidate](compiler-shifted.json)
benchmark processes alternated edits and undos for two passes of ten
measurements each. They shared the source and both compiler hashes with
the paired study. The two passes reverse benchmark order. These runs
were separate in time and show more scheduling variation.

| Edit | Baseline p50 ms | Candidate p50 ms | Candidate mean lex / declarations / bodies ms |
| --- | ---: | ---: | ---: |
| Literal | 237.4 | 284.6 | 56.6 / 88.4 / 125.8 |
| Longer | 332.7 | 319.0 | 88.9 / 74.8 / 147.2 |
| Parentheses | 1,047.7 | 290.0 | 70.6 / 74.1 / 152.9 |
| Signature | 885.3 | 244.5 | 40.2 / 71.5 / 107.7 |

For parentheses, the mean body phase fell from 757.2 to 152.9 ms.
The new phase includes 74.8 ms relocating instructions and 73.9 ms
checking bodies. Stage zero still checked just one function on this
edit, with a median of 49.6 ms in the candidate run. The standalone
path reads private snapshots and rechecks complex bodies. These tests
measure compiler responsiveness. The [runtime comparison with C](kernel-results.md)
measures a different workload.

## Reproduce

Set `base` to the extracted standalone 0.137 directory and `zero` to
the release-mode 0.137 C99 executable. Use LLVM 19 and GNU ld on Linux
x86-64. Run from a checkout containing both commits.

```sh
set -eu
mkdir -p build/edit-study
git show 0c3317f:compiler/seed.c100 >build/edit-study/source.c100
git show dfdae4f:compiler/seed.c100 >build/edit-study/candidate.c100
cp -R "$base" build/edit-study/new
after=build/edit-study/new/bin/c100-ir
"$base/bin/c100-ir" --compiler <build/edit-study/candidate.c100 >build/edit-study/new.ll
llc -filetype=obj -O=2 -o build/edit-study/new.o - <build/edit-study/new.ll
ld -static -e _start --build-id=none --fatal-warnings -o "$after" build/edit-study/new.o
"$after" --compiler <build/edit-study/candidate.c100 | cmp - build/edit-study/new.ll
for edit in literal parentheses signature longer
do
    mode=--reuse
    case "$edit" in literal|longer) mode=--reuse-both;; esac
    python3 bench/live-compiler.py "$base/bin/c100-ir" "$after" build/edit-study/source.c100 \
        --edit "$edit" "$mode" --rounds 21 >"build/edit-study/$edit.json"
done
python3 bench/compiler_edits.py "$zero" build/edit-study/new/bin/c100 \
    --source build/edit-study/source.c100 --samples 10 >build/edit-study/phases.json
```
