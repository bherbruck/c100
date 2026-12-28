# Editing the 0.124 compiler

Each compiler rechecked 218 functions and reused 1,741 on every edit
to the full 2,545,267-byte source at `0529d5c`. On this run the candidate
median rose 9.7% and p95 fell 7.8%. The work counts were identical.
Both compilers rejected the invalid edit with E0301 and kept the prior
callable revision.

| Installed compiler | Cold ms | Edit median ms | Edit p95 ms | Rejected ms | Peak process KiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0.117 at 84bdae5 | 2,198.4 | 1,098.4 | 1,711.4 | 751.1 | 46,464 |
| 0.124 at 0529d5c | 3,045.8 | 1,205.5 | 1,578.2 | 875.3 | 46,524 |

[Paired samples](live-compiler-0.124.json) measure 21 edits per engine,
with two warmups. Each iteration randomizes which engine processes
the same source first. The clock starts after the write and stops at
the first interpreted result. The edit changes the lower bound in
`digit` from 48 to 49 and back, alternating the result of `digit(48)`
between zero and one. Cold and rejected times are single observations.

## Where the time goes

A [separate installed run](phases-0.124.json) used 11 timed edits and
two warmups. It recorded an average 593.1 ms checking and relocating
bodies, 276.1 ms lexing, 234.6 ms processing declarations and 96.4 ms
planning reuse. The body phase includes copying instructions, rebinding
references and rebuilding reverse call edges even when a function was
reused. Reducing the remaining 218 checks can save only part of this
time. A useful next measurement separates relocation from fresh checks.

Both runs shared a four-CPU Linux x86-64 environment with concurrent
release builds. Timing includes scheduling delays. These observations
do not establish a change in CPU cost. They cover interpreted edits,
excluding native compilation and linking.

## Reproduce

Build each standalone installation with LLVM 19 and GNU ld. Set
`BEFORE` and `AFTER` to their respective installation directories.
From the source tree at `0529d5c`, run the following on an available CPU.

```sh
taskset -c 2 python3 bench/live-compiler.py "$BEFORE/bin/c100-ir" \
    "$AFTER/bin/c100-ir" compiler/seed.c100 --reuse-both --rounds 21
taskset -c 2 "$AFTER/bin/c100" bench compiler/seed.c100 \
    --replace '48 <= c' '49 <= c' --samples 11 --warmup 2 --call digit 48
```
