# Live edit measurements

INTEL(R) XEON(R) PLATINUM 8573C, Linux x86_64, x86_64-pc-linux-gnu.
Host compiler cc (Debian 14.2.0-19) 14.2.0 with `-O2 -g -Werror`.
Native backend Debian clang version 19.1.7 (3+b1) with `-O0`.
Python 3.12.14, seed 1729, 20 warm-ups and 200 samples per row.

Durations are median / p95 in milliseconds. The first call includes publication. Reuse counts are minima among accepted edits. All successfully parsed functions still receive semantic checks.

| Functions | Edit | Reply | First call | Syntax reused | IR reused | Proofs reused | Rechecked |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | cold | 1.637 / 2.108 | — | 0 | 0 | 0 | 100 |
| 100 | leaf | 0.166 / 0.231 | 0.201 / 0.285 | 100 | 99 | 12 | 100 |
| 100 | contract | 0.172 / 0.279 | — | — | — | — | 100 |
| 100 | layout | 0.163 / 0.241 | — | — | — | — | 100 |
| 100 | syntax | 0.115 / 0.226 | — | — | — | — | 0 |
| 100 | repair | 0.149 / 0.244 | 0.181 / 0.272 | 100 | 99 | 12 | 100 |
| 1000 | cold | 4.263 / 5.009 | — | 0 | 0 | 0 | 1000 |
| 1000 | leaf | 1.992 / 2.538 | 2.034 / 2.579 | 1000 | 999 | 125 | 1000 |
| 1000 | contract | 2.680 / 3.130 | — | — | — | — | 1000 |
| 1000 | layout | 2.717 / 3.455 | — | — | — | — | 1000 |
| 1000 | syntax | 0.397 / 0.541 | — | — | — | — | 0 |
| 1000 | repair | 1.947 / 2.415 | 1.998 / 2.459 | 1000 | 999 | 125 | 1000 |
| 10000 | cold | 48.439 / 57.501 | — | 0 | 0 | 0 | 10000 |
| 10000 | leaf | 28.743 / 31.287 | 28.822 / 31.452 | 10000 | 9999 | 1250 | 10000 |
| 10000 | contract | 33.019 / 40.873 | — | — | — | — | 10000 |
| 10000 | layout | 33.426 / 39.628 | — | — | — | — | 10000 |
| 10000 | syntax | 3.282 / 3.980 | — | — | — | — | 0 |
| 10000 | repair | 29.057 / 30.709 | 29.143 / 30.772 | 10000 | 9999 | 1250 | 10000 |

Peak RSS covers the live process. The separate native build uses one Clang compile and one link per size.

| Functions | Peak KiB | LLVM bytes | Executable bytes | Compile ms | Link ms |
| --- | --- | --- | --- | --- | --- |
| 100 | 1768 | 85584 | 59856 | 44.1 | 49.5 |
| 1000 | 8204 | 840374 | 282560 | 178.1 | 50.6 |
| 10000 | 75448 | 8074922 | 2469496 | 1734.9 | 53.6 |
