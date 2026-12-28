# Save to diagnostic and recovery on real C100 sources

Each program ran 800 measured rejection and repair cycles per mode after 80 warm-ups. Times are median / nearest-rank p95 milliseconds. Each row uses the same invalid bytes in all three modes.

| Source | Diagnostic | Samples | Fresh check | Live | Watch | Live repair to value | Watch repair to value |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| seed | E0100 | 200 | 5.845 / 8.034 | 1.892 / 3.012 | 1.853 / 3.042 | 3.272 / 5.278 | 3.169 / 5.507 |
| seed | E0301 | 200 | 5.879 / 8.950 | 2.020 / 3.988 | 2.005 / 3.868 | 3.320 / 4.698 | 3.188 / 5.512 |
| seed | E0400 | 200 | 5.947 / 8.169 | 2.004 / 3.201 | 1.989 / 4.017 | 3.335 / 5.238 | 3.238 / 6.098 |
| seed | E0401 | 200 | 5.838 / 7.880 | 2.014 / 3.642 | 1.987 / 2.981 | 3.296 / 4.687 | 3.179 / 4.235 |
| seed | All | 800 | 5.871 / 8.174 | 1.993 / 3.764 | 1.965 / 3.868 | 3.315 / 4.971 | 3.193 / 5.154 |
| accept | E0100 | 200 | 3.018 / 3.518 | 0.901 / 1.424 | 0.905 / 1.391 | 1.218 / 1.735 | 1.181 / 1.609 |
| accept | E0301 | 200 | 3.129 / 3.703 | 0.904 / 1.480 | 0.950 / 1.722 | 1.208 / 2.204 | 1.196 / 2.699 |
| accept | E0400 | 200 | 3.022 / 3.666 | 0.917 / 1.498 | 0.960 / 1.454 | 1.223 / 1.799 | 1.176 / 1.804 |
| accept | E0401 | 200 | 3.030 / 3.575 | 0.922 / 1.545 | 0.961 / 1.673 | 1.212 / 1.815 | 1.196 / 2.666 |
| accept | All | 800 | 3.049 / 3.639 | 0.912 / 1.498 | 0.936 / 1.648 | 1.214 / 1.831 | 1.184 / 2.098 |

## Peak resident memory

| Source | Bytes | SHA-256 prefix | Fresh check KiB | Live KiB | Watch KiB |
| --- | ---: | --- | ---: | ---: | ---: |
| [compiler/seed.c100](../compiler/seed.c100) | 75,265 | `4530313bf05e815d` | 6,564 | 16,164 | 16,348 |
| [tools/accept.c100](../tools/accept.c100) | 15,193 | `8229c52ca6f64ac4` | 1,964 | 3,728 | 3,980 |

Linux `VmHWM` covers each persistent driver from startup through the last repair. The fresh column takes the largest of four separate untimed checks, one per error. A full pipe pauses each at the JSON write for sampling. Memory excludes the Python harness. The fresh samples and session peaks cover different lifetimes.

## Correctness and scope

All 3,200 measured warm rejections matched the complete ordered fresh diagnostic arrays, including paths, codes, messages and byte spans. Rejections retained the published revision. All 1,600 post-rejection live calls through the original handle returned the old value. All 3,200 measured warm repairs advanced exactly one revision and returned the expected new value, cross-checked with 1,600 fresh evaluations. Watch has no call channel during rejection. Its rollback check uses the retained revision and the next publication and call.

The edits alternate the lower bound in the seed lexer's `digit(48)` between 48 and 49 and the subtraction in the acceptance runner's `hex(65)` between 55 and 54. The values alternate between 1 and 0, and 10 and 11 respectively. Invalid edits rotate through incomplete expressions, unresolved identifiers, type mismatches and out-of-range literals. Leading spaces vary the error spans.

Each clock starts before writing a prepared edit to a sibling temporary file and includes atomic replacement. It stops at the first decoded JSON diagnostic reply or the decoded value after repair. Fresh checks include process launch. Exit checks, reference comparisons and rollback calls occur outside timing. Live and watch use the interpreter and start before timing. Live requires an explicit reload and call. Watch includes Linux notification time and an automatic call on success.

The mode order rotates each cycle. Each driver works in a separate directory with the same relative source filename. These local, serial saves exclude editor work, durability sync, native builds and background verification. Filesystem caches remain warm. Process launch, scheduling, notification and protocol overhead all affect the results. The benchmark calls individual functions in each source.

## Reproduction

INTEL(R) XEON(R) PLATINUM 8573C, Linux 6.18.64 x86_64, Python 3.12.14. Driver `c100 0.11 (stage 0, x86_64-pc-linux-gnu)`, SHA-256 prefix `d924c1e644eb2904`. Linux procfs must expose `VmHWM` and the pipe wait channel.

    make -B CFLAGS='-O2 -g' all
    CFLAGS='-O2 -g' python3 bench/diagnostics.py --samples 200 --warmup 20 --compiler build/c100

The harness copies the driver and both inputs to private temporary directories. Commands below use `$C100` for that copy. Each live session starts with `handle FUNCTION` and `call @SLOT ARG`. Each attempt sends `reload REVISION` then `call @SLOT ARG`. Watch receives saves only.

    "$C100" check seed.c100 --json
    "$C100" live seed.c100
    "$C100" watch seed.c100 --call digit 48
    "$C100" eval seed.c100 digit 48
    "$C100" check accept.c100 --json
    "$C100" live accept.c100
    "$C100" watch accept.c100 --call hex 65
    "$C100" eval accept.c100 hex 65
