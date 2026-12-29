# Editing a 2,554-function compiler in a persistent session

The compatible single-module reload path can reuse a declaration prefix
that the edit planner already compared byte for byte. Both ends must
still have the expected declaration order. An ineligible body forces
the original comparison for its own prefix and the next one. Signature,
effect and body checks still apply. A change that the planner cannot
validate takes the existing fallback.

Both binaries checked 55 functions and reused 2,499 on each measured
edit to `digit`. The edits all toggle the lower bound from 48 to 49.
The parentheses variant also changes grouping. The signature variant
changes whitespace in the header. It leaves the parameter type intact.

## Measurements

Each pair shows `3d6b627f` then `8760d0e9`, in milliseconds. Wall time
starts before sending the reload request and ends after the first
interpreted result. CPU time uses Linux process ticks over the measured
edits. The [raw results](live-prefixes.json) include warm and cold times,
peak memory, hashes and the final rejected edit. The runner verified
that the last committed result remained callable after rejection.

| Run | Edit | Median | P95 | Mean CPU |
| --- | --- | ---: | ---: | ---: |
| 1 | Literal | 374.4 / 357.0 | 553.7 / 634.3 | 157.1 / 154.8 |
| 1 | Parentheses | 401.4 / 380.2 | 503.6 / 507.3 | 167.1 / 161.3 |
| 1 | Signature | 320.0 / 305.5 | 496.0 / 396.1 | 170.0 / 152.6 |
| 2 | Literal | 126.0 / 127.2 | 186.6 / 283.7 | 106.5 / 109.4 |
| 2 | Parentheses | 192.8 / 173.9 | 460.8 / 227.5 | 149.0 / 130.6 |
| 2 | Signature | 149.5 / 135.8 | 340.3 / 314.3 | 143.9 / 133.2 |
| 3 | Literal | 102.3 / 115.5 | 237.6 / 186.5 | 116.9 / 119.2 |
| 3 | Parentheses | 148.7 / 141.1 | 191.1 / 181.8 | 124.3 / 114.7 |
| 3 | Signature | 150.3 / 140.2 | 250.6 / 174.7 | 131.0 / 117.8 |

Parentheses and header edits took less CPU and had a lower median in
all three runs. Literal-only edits had mixed results, including two
higher P95s and two CPU increases of 2–3%. Concurrent builds shared the
CPU quota, particularly in run 1. The new executable added 208 bytes of
text and peak resident memory increased by 224–544 KiB. Copying the
3,659,773-byte snapshot and scanning the module still cost time on edits
that reuse almost every body.

## Reproduction

Use Linux x86-64, LLVM 19.1.7, GNU ld 2.44 and the installed compiler
from `3d6b627f` as `before`. Run from a checkout containing both commits.

```sh
set -eu
mkdir -p build
git show 3d6b627f:compiler/seed.c100 >build/subject.c100
git show 8760d0e9:compiler/seed.c100 >build/candidate.c100
"$before" --compiler <build/candidate.c100 >build/candidate.ll
llc -filetype=obj -O=2 -o build/candidate.o build/candidate.ll
ld -static -e _start --build-id=none --fatal-warnings -o build/after build/candidate.o
build/after --compiler <build/candidate.c100 | cmp build/candidate.ll -
for edit in literal parentheses signature; do
  taskset -c 4 python3 bench/live-compiler.py "$before" build/after \
    build/subject.c100 --rounds 31 --edit "$edit" --edit-cpu --reuse-both
done
```

Run 2 used CPU 1 and reverse edit order. Run 3 used CPU 2 and
51 pairs per variant, starting with parentheses, then literal and
signature. Each measurement uses two warmups and randomized order
within each pair.
