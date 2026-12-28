# Live edit measurements

INTEL(R) XEON(R) PLATINUM 8573C, Linux x86_64, x86_64-pc-linux-gnu.
Host compiler cc (Debian 14.2.0-19) 14.2.0 with `-O2 -g -Werror`.
Native backend Debian clang version 19.1.7 (3+b1) with `-O0`.
Python 3.12.14, seed 1729, 20 warm-ups and 200 samples per row.

Durations are median / p95 in milliseconds. The first call includes publication. Reuse counts are minima among accepted edits. Rechecks are maxima. Rejected candidates leave the active counters unchanged.

| Functions | Edit | Reply | First call | Syntax reused | IR reused | Proofs reused | Semantic reuse | Rechecked |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | cold | 1.608 / 1.932 | — | 0 | 0 | 0 | 0 | 100 |
| 100 | leaf | 0.178 / 0.290 | 0.206 / 0.324 | 100 | 99 | 12 | 97 | 3 |
| 100 | contract | 0.259 / 0.374 | — | — | — | — | — | — |
| 100 | layout | 0.282 / 0.364 | — | — | — | — | — | — |
| 100 | syntax | 0.064 / 0.134 | — | — | — | — | — | — |
| 100 | repair | 0.183 / 0.264 | 0.212 / 0.298 | 100 | 99 | 12 | 97 | 3 |
| 1000 | cold | 4.597 / 5.453 | — | 0 | 0 | 0 | 0 | 1000 |
| 1000 | leaf | 2.070 / 2.563 | 2.113 / 2.702 | 1000 | 999 | 125 | 997 | 3 |
| 1000 | contract | 2.956 / 3.712 | — | — | — | — | — | — |
| 1000 | layout | 2.957 / 3.407 | — | — | — | — | — | — |
| 1000 | syntax | 0.464 / 0.626 | — | — | — | — | — | — |
| 1000 | repair | 2.101 / 2.639 | 2.152 / 2.710 | 1000 | 999 | 125 | 997 | 3 |
| 10000 | cold | 59.341 / 81.958 | — | 0 | 0 | 0 | 0 | 10000 |
| 10000 | leaf | 22.494 / 27.482 | 22.574 / 27.524 | 10000 | 9999 | 1250 | 9997 | 3 |
| 10000 | contract | 38.953 / 46.860 | — | — | — | — | — | — |
| 10000 | layout | 35.578 / 46.792 | — | — | — | — | — | — |
| 10000 | syntax | 3.546 / 4.098 | — | — | — | — | — | — |
| 10000 | repair | 18.531 / 20.880 | 18.566 / 20.988 | 10000 | 9999 | 1250 | 9997 | 3 |

Peak RSS covers the live process. The separate native build uses one Clang compile and one link per size.

| Functions | Peak KiB | LLVM bytes | Executable bytes | Compile ms | Link ms |
| --- | --- | --- | --- | --- | --- |
| 100 | 1772 | 85584 | 60536 | 38.0 | 32.4 |
| 1000 | 8856 | 840374 | 283240 | 159.1 | 58.5 |
| 10000 | 80200 | 8074922 | 2470176 | 1603.8 | 57.5 |
