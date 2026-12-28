# Live edit measurements

INTEL(R) XEON(R) PLATINUM 8573C, Linux x86_64, x86_64-pc-linux-gnu.
Host compiler cc (Debian 14.2.0-19) 14.2.0 with `-O2 -g`.
Native backend Debian clang version 19.1.7 (3+b1) with `-O0`.
Python 3.12.14, seed 1729, 20 warm-ups and 200 samples per row.

Durations are median / p95 in milliseconds. The first call includes publication. Reuse counts are minima among accepted edits. All successfully parsed functions still receive semantic checks.

| Functions | Edit | Reply | First call | Syntax reused | IR reused | Proofs reused | Rechecked |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | cold | 1.643 / 2.050 | — | 0 | 0 | 0 | 100 |
| 100 | leaf | 0.172 / 0.262 | 0.204 / 0.305 | 100 | 99 | 12 | 100 |
| 100 | contract | 0.221 / 0.341 | — | — | — | — | 100 |
| 100 | layout | 0.245 / 0.296 | — | — | — | — | 100 |
| 100 | syntax | 0.105 / 0.175 | — | — | — | — | 0 |
| 100 | repair | 0.171 / 0.231 | 0.201 / 0.285 | 100 | 99 | 12 | 100 |
| 1000 | cold | 4.134 / 4.694 | — | 0 | 0 | 0 | 1000 |
| 1000 | leaf | 1.779 / 2.150 | 1.815 / 2.199 | 1000 | 999 | 125 | 1000 |
| 1000 | contract | 2.374 / 2.654 | — | — | — | — | 1000 |
| 1000 | layout | 2.414 / 2.906 | — | — | — | — | 1000 |
| 1000 | syntax | 0.398 / 0.519 | — | — | — | — | 0 |
| 1000 | repair | 1.791 / 2.307 | 1.830 / 2.354 | 1000 | 999 | 125 | 1000 |
| 10000 | cold | 47.869 / 61.684 | — | 0 | 0 | 0 | 10000 |
| 10000 | leaf | 29.203 / 38.081 | 29.324 / 38.157 | 10000 | 9999 | 1250 | 10000 |
| 10000 | contract | 33.043 / 39.346 | — | — | — | — | 10000 |
| 10000 | layout | 34.896 / 41.352 | — | — | — | — | 10000 |
| 10000 | syntax | 4.675 / 5.840 | — | — | — | — | 0 |
| 10000 | repair | 35.430 / 39.745 | 35.584 / 39.902 | 10000 | 9999 | 1250 | 10000 |

Peak RSS covers the live process. The separate native build uses one Clang compile and one link per size.

| Functions | Peak KiB | LLVM bytes | Executable bytes | Compile ms | Link ms |
| --- | --- | --- | --- | --- | --- |
| 100 | 1428 | 98124 | 59832 | 63.2 | 55.7 |
| 1000 | 7688 | 969774 | 294824 | 178.4 | 55.4 |
| 10000 | 69944 | 9186030 | 2575968 | 1719.8 | 72.5 |
