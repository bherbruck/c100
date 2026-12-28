# Native live patches

The cold sample times one new `live --native` process through its first successful publication, including compilation of every function. Each warm edit changes a single return literal in `leaf` and recompiles just that function.

Warm cells show median / nearest-rank p95 wall time in milliseconds for 50 edits after 5 warm-ups at each size.
Peak memory covers the live process.

| Functions | Cold ms | Warm publication ms | Through first call ms | Peak KiB |
| --- | --- | --- | --- | --- |
| 100 | 85.825 | 54.363 / 62.844 | 54.442 / 62.916 | 2000 |
| 1000 | 188.550 | 56.103 / 64.804 | 56.124 / 64.826 | 9376 |
| 10000 | 1878.285 | 83.067 / 107.631 | 83.124 / 107.742 | 81616 |

Timing starts after the source write, immediately before sending the reload request. Publication includes checking, LLVM emission, object generation, linking and loading. First call includes publication and one `call leaf` response.

Every edit must publish one new function, keep two images and return the new value. Outside the timed interval, a handle saved before the first edit calls `main` through up to 400 unchanged callers and must see the same value. Counters show the observed range for measured edits.

| Functions | Syntax reused | Semantic reused | Semantic checked | IR reused | Proofs reused | Native emitted | Images |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | 100 | 99 | 1 | 99 | 12 | 1 | 2 |
| 1000 | 1000 | 999 | 1 | 999 | 125 | 1 | 2 |
| 10000 | 10000 | 9999 | 1 | 9999 | 1250 | 1 | 2 |

The [seeded generator](edits.py) also includes one record declaration, explaining why the syntax count can equal the total number of functions.

## Reproduction

INTEL(R) XEON(R) PLATINUM 8573C, Linux x86_64.
Python 3.12.14, seed 1729.
Host compiler cc (Debian 14.2.0-19) 14.2.0 with `-O2 -g`.
Native backend Debian clang version 19.1.7 (3+b1) with `-O0`.

    make -B CFLAGS='-O2 -g' all
    CFLAGS='-O2 -g' python3 bench/patch.py --warmup 5 --samples 50 --sizes 100 1000 10000
