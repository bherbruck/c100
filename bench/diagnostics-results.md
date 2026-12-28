# Save to diagnostic and recovery on real C100 sources

Each program ran 400 measured rejection and repair cycles per mode after 40 warm-ups. Times are median / nearest-rank p95 milliseconds. Each row uses the same invalid bytes in all three modes.

| Source | Diagnostic | Samples | Fresh check | Live | Watch | Live repair to value | Watch repair to value |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| seed | E0100 | 100 | 6.159 / 8.256 | 2.774 / 4.641 | 2.729 / 4.611 | 4.492 / 7.337 | 4.395 / 7.847 |
| seed | E0301 | 100 | 6.617 / 10.024 | 2.893 / 6.075 | 2.874 / 6.655 | 4.597 / 8.960 | 4.475 / 9.715 |
| seed | E0400 | 100 | 6.690 / 8.518 | 2.905 / 4.257 | 2.864 / 5.019 | 4.565 / 7.984 | 4.468 / 7.549 |
| seed | E0401 | 100 | 6.401 / 8.580 | 2.877 / 4.402 | 2.878 / 4.038 | 4.537 / 5.954 | 4.371 / 9.307 |
| seed | All | 400 | 6.471 / 8.854 | 2.853 / 4.984 | 2.819 / 5.623 | 4.552 / 7.984 | 4.415 / 8.994 |
| accept | E0100 | 100 | 2.810 / 3.842 | 0.950 / 2.257 | 0.904 / 1.686 | 1.247 / 2.539 | 1.159 / 2.574 |
| accept | E0301 | 100 | 2.756 / 3.619 | 0.969 / 2.715 | 0.968 / 3.156 | 1.247 / 2.778 | 1.146 / 1.919 |
| accept | E0400 | 100 | 2.793 / 3.657 | 1.011 / 4.038 | 0.940 / 2.715 | 1.194 / 2.722 | 1.149 / 2.771 |
| accept | E0401 | 100 | 2.746 / 4.521 | 0.944 / 4.119 | 1.005 / 4.297 | 1.264 / 3.373 | 1.175 / 4.974 |
| accept | All | 400 | 2.779 / 3.842 | 0.966 / 3.357 | 0.962 / 3.156 | 1.237 / 3.033 | 1.155 / 3.751 |

## Peak resident memory

| Source | Bytes | SHA-256 prefix | Fresh check KiB | Live KiB | Watch KiB |
| --- | ---: | --- | ---: | ---: | ---: |
| [compiler/seed.c100](../compiler/seed.c100) | 81,222 | `79a92c23a76ac163` | 6,964 | 17,340 | 17,548 |
| [tools/accept.c100](../tools/accept.c100) | 15,193 | `8229c52ca6f64ac4` | 1,968 | 3,788 | 3,940 |

Linux `VmHWM` covers each persistent driver from startup through the last repair. The fresh column takes the largest of four separate untimed checks, one per error. A full pipe pauses each at the JSON write for sampling. Memory excludes the Python harness. The fresh samples and session peaks cover different lifetimes.

## Correctness and scope

All 1,600 measured warm rejections matched the complete ordered fresh diagnostic arrays, including paths, codes, messages and byte spans. Rejections retained the published revision. All 800 post-rejection live calls through the original handle returned the old value. All 1,600 measured warm repairs advanced exactly one revision and returned the expected new value, cross-checked with 800 fresh evaluations. Watch has no call channel during rejection. Its rollback check uses the retained revision and the next publication and call.

The edits alternate the lower bound in the seed lexer's `digit(48)` between 48 and 49 and the subtraction in the acceptance runner's `hex(65)` between 55 and 54. The values alternate between 1 and 0, and 10 and 11 respectively. Invalid edits rotate through incomplete expressions, unresolved identifiers, type mismatches and out-of-range literals. Leading spaces vary the error spans.

Each clock starts before writing a prepared edit to a sibling temporary file and includes atomic replacement. It stops at the first decoded JSON diagnostic reply or the decoded value after repair. Fresh checks include process launch. Exit checks, reference comparisons and rollback calls occur outside timing. Live and watch use the interpreter and start before timing. Live requires an explicit reload and call. Watch includes Linux notification time and an automatic call on success.

The mode order rotates each cycle. Each driver works in a separate directory with the same relative source filename. These local, serial saves exclude editor work, durability sync, native builds and background verification. Filesystem caches remain warm. Process launch, scheduling, notification and protocol overhead all affect the results. The benchmark calls individual functions in each source.

## Reproduction

INTEL(R) XEON(R) PLATINUM 8573C, Linux 6.18.64 x86_64, Python 3.12.14. Driver `c100 0.12 (stage 0, x86_64-pc-linux-gnu)`, SHA-256 prefix `1a3ee7f74add3fde`. Linux procfs must expose `VmHWM` and the pipe wait channel.

    make -B CFLAGS='-O2 -g' all
    CFLAGS='-O2 -g' python3 bench/diagnostics.py --samples 100 --warmup 10 --compiler build/c100

The harness copies the driver and both inputs to private temporary directories. Commands below use `$C100` for that copy. Each live session starts with `handle FUNCTION` and `call @SLOT ARG`. Each attempt sends `reload REVISION` then `call @SLOT ARG`. Watch receives saves only.

    "$C100" check seed.c100 --json
    "$C100" live seed.c100
    "$C100" watch seed.c100 --call digit 48
    "$C100" eval seed.c100 digit 48
    "$C100" check accept.c100 --json
    "$C100" live accept.c100
    "$C100" watch accept.c100 --call hex 65
    "$C100" eval accept.c100 hex 65
