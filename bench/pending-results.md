# Edit latency with suspended children

INTEL(R) XEON(R) PLATINUM 8573C, Linux x86_64, x86_64-pc-linux-gnu.
Host compiler cc (Debian 14.2.0-19) 14.2.0 with `-O2 -g -Werror`.
Native backend Debian clang version 19.1.7 (3+b1) with `-O0`.
Python 3.12.14, seed 1729, 20 warm-ups and 200 samples per row.

Each cell shows median / nearest-rank p95 in milliseconds from the first reload request after writing the edit. Times are cumulative.

| Functions | Engine | Edit | Busy reply | Old root drained | Diagnostics or publication | New root returned |
| --- | --- | --- | --- | --- | --- | --- |
| 100 | interpreter | invalid | 0.031 / 0.093 | 0.069 / 0.152 | 0.321 / 0.486 | — |
| 100 | interpreter | valid | 0.029 / 0.093 | 0.059 / 0.138 | 0.221 / 0.321 | 0.285 / 0.425 |
| 100 | native | invalid | 0.030 / 0.131 | 0.070 / 0.198 | 0.323 / 0.472 | — |
| 100 | native | valid | 0.044 / 0.116 | 0.102 / 0.186 | 69.870 / 99.868 | 70.023 / 99.981 |
| 1000 | interpreter | invalid | 0.040 / 0.123 | 0.089 / 0.210 | 2.437 / 2.896 | — |
| 1000 | interpreter | valid | 0.055 / 0.213 | 0.136 / 0.266 | 2.613 / 3.314 | 2.724 / 3.481 |
| 1000 | native | invalid | 0.072 / 0.238 | 0.164 / 0.294 | 2.379 / 2.876 | — |
| 1000 | native | valid | 0.044 / 0.202 | 0.077 / 0.252 | 202.957 / 271.842 | 203.197 / 271.994 |

Two children in [the example](../examples/async.c100) suspend in the same function on virtual timers at ticks 1 and 3. Their parent waits for the first child. The benchmark adds the seeded call graph and proof obligations from [edits.py](edits.py). It changes the suspended function’s return expression to use an undefined name or a new increment. Each trial checks the busy reply, drains the prior generation to tick 3, verifies its original result and retries the reload. The timers add no real sleep.

Invalid edits must return E0301 and preserve the revision. Valid edits must advance the revision and return the updated sum on a new run. Native publication includes Clang compilation, linking and loading the new image. Peak RSS covers the live process. Reuse counts are minimums for valid edits.

| Functions | Engine | Peak KiB | Syntax reused | IR reused |
| --- | --- | --- | --- | --- |
| 100 | interpreter | 1888 | 100 | 99 |
| 100 | native | 2048 | 100 | 99 |
| 1000 | interpreter | 9272 | 1000 | 999 |
| 1000 | native | 9788 | 1000 | 999 |

Reproduce on Linux from the project root.

    make -B CFLAGS='-O2 -g -Werror' all
    CFLAGS='-O2 -g -Werror' python3 bench/pending.py --warmup 20 --samples 200 --sizes 100 1000
