# Editing the 0.152 compiler

Both installed compilers checked 48 functions and reused 2,121 of 2,169
on every accepted edit. The [paired run](live-compiler-0.152.json)
measured a 6.3% lower median elapsed time and 5.1% less mean CPU time
per edit in 0.152. This is a single run on a shared machine.

| Version | Cold ms | Median ms | P95 ms | Mean CPU ms | Rejected ms | Peak process KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.149 | 2,152.36 | 157.00 | 184.33 | 120.65 | 285.48 | 68,276 |
| 0.152 | 1,185.41 | 147.13 | 180.76 | 114.52 | 285.91 | 68,360 |

The driver alternates one byte in `digit` and times each reload through
the first interpreted call to `digit(48)`. It checks the result and the
revision, randomizes order within each pair and excludes two warmups.
Both servers rejected an unresolved identifier with E0301 and continued
to serve the last good revision. Cold and rejection times are single
observations. The driver starts the old server first. The second may
benefit from a warm filesystem cache. The CPU estimate uses Linux
process ticks for the measured edits. Neither run measures native linking.

## Where time went

The separate [C100 benchmark](phases-0.152.json) averaged 140.85 ms per
edit. Processing declarations, relocating reused instructions and
checking bodies accounted for 104.65 ms. Rechecking fewer bodies alone
would leave most of this work. A useful next experiment is to reuse
declarations when their tokens and resolution context stay identical,
then measure relocation separately on edits that move source spans.

| Phase | Mean ms |
| --- | ---: |
| Snapshot | 2.02 |
| Lexing | 11.28 |
| Declarations | 35.51 |
| Reuse planning | 4.54 |
| Body reference resolution | 4.38 |
| Body relocation | 34.97 |
| Remaining body checks | 34.17 |
| Finish | 0.26 |
| Publish | 13.34 |
| Execute | 0.38 |

## Reproduce

The 3,453,376-byte source is `compiler/seed.c100` at `97d5d20f`.
Install the direct packages built from `34e1c782` and `97d5d20f` with
LLVM 19.1.7 and GNU ld 2.44. Set BEFORE and AFTER to the installation
roots. The paired report contains source and binary digests. The Linux
x86-64 host used a Xeon Platinum 8573C and a four-CPU quota. Both
benchmarks used logical CPU 4 while other builds were running.

```sh
taskset -c 4 python3 bench/live-compiler.py "$BEFORE/bin/c100-ir" "$AFTER/bin/c100-ir" \
    compiler/seed.c100 --rounds 31 --reuse-both --edit-cpu
taskset -c 4 "$AFTER/bin/c100" bench compiler/seed.c100 --replace '48 <= c' '49 <= c' \
    --samples 31 --warmup 2 --call digit 48
```
