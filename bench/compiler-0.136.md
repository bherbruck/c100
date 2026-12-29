# Editing the 0.136 compiler

A one-byte edit to `digit` rechecked 46 functions and reused 1,987
of 2,033 bodies in both installed compilers. Each kept the previous
revision callable after an unresolved name triggered `E0301`.
The [paired run](live-compiler-0.136.json) shows a 6.4% higher median
and a 21.4% lower p95 for 0.136. Total session CPU differed by less
than 1%. The measurements give no clear overall speedup.

| Installed compiler | Cold ms | Median ms | p95 ms | Rejected ms | Session CPU ms | Peak process KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.133 | 1,380.7 | 226.7 | 491.8 | 211.3 | 6,447.5 | 61,688 |
| 0.136 | 1,548.4 | 241.1 | 386.6 | 356.6 | 6,433.5 | 61,928 |

The [driver](live-compiler.py) runs both processes with an empty PATH.
Each reads the same 3,000,717-byte compiler source at `84cd828`.
After two warmups, the runner randomizes order within each of 31
pairs. It times the reload through the first interpreted `digit(48)`
call after writing the source and checks the result alternates between
zero and one. Cold and rejection times are single observations.
CPU includes the entire session and reaped workers. Memory is the peak
for an individual process. Both builds shared a Linux x86-64 Xeon
Platinum 8573C host with a four-CPU quota and concurrent release jobs.

## Where time went

The [separate 0.136 phase run](phases-0.136.json) averaged 317.64 ms
per edit. The 126.98 ms body phase included 5.77 ms resolving references,
43.87 ms relocating instructions and 77.34 ms of remaining checking work.
The three largest phases accounted for 89% of elapsed time.

| Phase | Mean ms |
| --- | ---: |
| Snapshot | 3.40 |
| Lexing | 52.76 |
| Declarations | 102.89 |
| Reuse planning | 11.34 |
| Bodies | 126.98 |
| Finish | 0.24 |
| Publish | 16.16 |
| Execute | 3.87 |

The next opportunity is to avoid processing unchanged declarations.
Even removing the full 77.34 ms of residual checking would leave
240.30 ms in this run. [Native edits](project-reuse.md#native-projects)
also pay for LLVM and linking.

## Reproduce

Use the 0.133 and 0.136 standalone installations built with LLVM 19.1.7
and GNU ld 2.44, with their normal codegen-only compiler builds. Run in
the 0.136 checkout with the two paths set to the installation roots.

```sh
python3 bench/live-compiler.py "$BEFORE/bin/c100-ir" "$AFTER/bin/c100-ir" \
    compiler/seed.c100 --reuse-both --rounds 31
"$AFTER/bin/c100" bench compiler/seed.c100 --replace '48 <= c' '49 <= c' \
    --samples 31 --warmup 2 --call digit 48
```
