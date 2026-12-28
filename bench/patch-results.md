# Native live patches

The cold sample times one new `live --native` process through its first successful publication, including compilation of every function. Each warm edit changes a single return literal in `leaf` and recompiles just that function.

Warm cells show median / nearest-rank p95 wall time in milliseconds for 10 edits after 2 warm-ups at each size.
With ten samples the p95 is the maximum.
Peak memory covers the live process.

| Functions | Cold ms | Warm publication ms | Through first call ms | Peak KiB |
| --- | --- | --- | --- | --- |
| 100 | 95.992 | 60.524 / 67.355 | 60.545 / 67.418 | 1820 |
| 1000 | 284.972 | 62.833 / 74.459 | 62.854 / 74.483 | 9308 |
| 10000 | 2788.778 | 98.889 / 111.060 | 98.963 / 111.116 | 81536 |

Timing starts after the source write, immediately before sending the reload request. Publication includes checking, LLVM emission, Clang compilation, linking and loading. First call includes publication and one `call leaf` response.

Every edit must publish one new function, keep two images and return the new value. Outside the timed interval, a handle saved before the first edit calls `main` through up to 400 unchanged callers and must see the same value. Counters show the observed range for measured edits.

| Functions | Syntax reused | Semantic reused | Semantic checked | IR reused | Proofs reused | Native emitted | Images |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | 100 | 97 | 3 | 99 | 12 | 1 | 2 |
| 1000 | 1000 | 997 | 3 | 999 | 125 | 1 | 2 |
| 10000 | 10000 | 9997 | 3 | 9999 | 1250 | 1 | 2 |

The [seeded generator](edits.py) also includes one record declaration, explaining why the syntax count can equal the total number of functions.

## Reproduction

INTEL(R) XEON(R) PLATINUM 8573C, Linux x86_64, x86_64-pc-linux-gnu.
Python 3.12.14, seed 1729.
Host compiler cc (Debian 14.2.0-19) 14.2.0 with `-O2 -g -Werror`.
Native backend Debian clang version 19.1.7 (3+b1) with `-O0`.

    make -B CFLAGS='-O2 -g -Werror' all
    CFLAGS='-O2 -g -Werror' python3 bench/patch.py --warmup 2 --samples 10 --sizes 100 1000 10000
