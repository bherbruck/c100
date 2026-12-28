# Live edit measurements

INTEL(R) XEON(R) PLATINUM 8573C, Linux x86_64, x86_64-pc-linux-gnu.
Host compiler cc (Debian 14.2.0-19) 14.2.0 with `-O2 -g`.
Native backend Debian clang version 19.1.7 (3+b1) with `-O0`.
Python 3.12.14, seed 1729, 20 warm-ups and 200 samples per row.

Durations are median / p95 in milliseconds. The first call includes publication. Reuse counts are minima among accepted edits. Rechecks are maxima. Rejected candidates leave the active counters unchanged.

| Functions | Edit | Reply | First call | Syntax reused | IR reused | Proofs reused | Semantic reuse | Rechecked |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | cold | 2.204 / 2.587 | — | 0 | 0 | 0 | 0 | 100 |
| 100 | leaf | 0.325 / 0.474 | 0.347 / 0.503 | 100 | 99 | 12 | 99 | 1 |
| 100 | contract | 0.424 / 0.626 | — | — | — | — | — | — |
| 100 | layout | 0.442 / 0.640 | — | — | — | — | — | — |
| 100 | syntax | 0.109 / 0.188 | — | — | — | — | — | — |
| 100 | repair | 0.299 / 0.503 | 0.323 / 0.827 | 100 | 99 | 12 | 99 | 1 |
| 1000 | cold | 6.079 / 10.789 | — | 0 | 0 | 0 | 0 | 1000 |
| 1000 | leaf | 2.277 / 3.185 | 2.375 / 3.584 | 1000 | 999 | 125 | 999 | 1 |
| 1000 | contract | 2.859 / 4.039 | — | — | — | — | — | — |
| 1000 | layout | 3.055 / 4.512 | — | — | — | — | — | — |
| 1000 | syntax | 0.568 / 0.752 | — | — | — | — | — | — |
| 1000 | repair | 2.263 / 3.072 | 2.342 / 4.005 | 1000 | 999 | 125 | 999 | 1 |
| 10000 | cold | 63.505 / 86.769 | — | 0 | 0 | 0 | 0 | 10000 |
| 10000 | leaf | 25.904 / 31.562 | 25.987 / 31.756 | 10000 | 9999 | 1250 | 9999 | 1 |
| 10000 | contract | 28.023 / 35.827 | — | — | — | — | — | — |
| 10000 | layout | 47.597 / 150.100 | — | — | — | — | — | — |
| 10000 | syntax | 11.301 / 33.833 | — | — | — | — | — | — |
| 10000 | repair | 26.188 / 48.456 | 26.314 / 48.548 | 10000 | 9999 | 1250 | 9999 | 1 |

Peak RSS covers the live process. The separate native build uses one Clang compile and one link per size.

| Functions | Peak KiB | LLVM bytes | Executable bytes | Compile ms | Link ms |
| --- | --- | --- | --- | --- | --- |
| 100 | 1808 | 85584 | 60568 | 57.9 | 64.1 |
| 1000 | 8864 | 840374 | 283280 | 163.8 | 41.1 |
| 10000 | 80208 | 8074922 | 2470208 | 2323.9 | 71.7 |
