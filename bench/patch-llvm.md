# Native live patches

The cold sample times one new `live --native` process through its first successful publication, including compilation of every function. Each warm edit changes a single return literal in `leaf` and recompiles just that function.

Warm cells show median / nearest-rank p95 wall time in milliseconds for 50 edits after 5 warm-ups at each size.
Peak memory covers the live process.

| Functions | Cold ms | Warm publication ms | Through first call ms | Peak KiB |
| --- | --- | --- | --- | --- |
| 100 | 46.772 | 8.684 / 9.772 | 8.770 / 9.873 | 27596 |
| 1000 | 249.192 | 11.414 / 12.536 | 11.493 / 13.007 | 35052 |
| 10000 | 2013.475 | 37.522 / 45.272 | 37.590 / 45.359 | 107312 |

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
Native backend `/usr/lib/x86_64-linux-gnu/libLLVM.so.19.1` and GNU ld (GNU Binutils for Debian) 2.44 with `-O0`.

    make -B CFLAGS='-O2 -g' all
    CFLAGS='-O2 -g' python3 bench/patch.py --warmup 5 --samples 50 --sizes 100 1000 10000 --llvm-lib /usr/lib/x86_64-linux-gnu/libLLVM.so.19.1
