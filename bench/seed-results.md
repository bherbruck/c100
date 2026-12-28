# Editing the compiler's digit predicate

Each trial saves a private copy of [the seed compiler](../compiler/seed.c100) (23,019 bytes, 70 functions). It alternates the lower bound in `digit` between 48 and 49. Every call to `digit(48)` must alternate between 0 and 1. Every warm session must publish exactly the next revision.

## Interpreter

Median / nearest-rank p95 wall time in milliseconds over 200 edits per mode after 20 warm-ups. Reuse counts are minimums per edit.

| Mode | Save to value | Rename to value | Save to reload reply | Syntax reused | IR reused |
| --- | --- | --- | --- | --- | --- |
| eval | 4.402 / 5.841 | 4.290 / 5.702 | — | — | — |
| live | 2.148 / 2.865 | 2.025 / 2.780 | 2.032 / 2.717 | 104 | 69 |
| watch | 1.768 / 2.363 | 1.644 / 2.216 | 1.763 / 2.360 | 104 | 69 |

Save-to-value time compared with fresh `eval`

- `live` median 51.2% lower, p95 51.0% lower
- `watch` median 59.8% lower, p95 59.5% lower

Each mode uses the same compiler binary and its own file. The order rotates every round. Save time starts before writing a sibling temporary file. Rename time starts immediately before replacing the source with that file. Both end when the caller decodes the new result. The reload column ends at the first decoded reply. Watch can buffer both replies until the automatic call finishes.

- `eval FILE digit 48` starts and exits a fresh process for each edit. Filesystem caches stay warm.
- `live FILE` receives an explicit reload and then a separate `call digit 48`.
- `watch FILE --call digit 48` detects the atomic save and calls the function automatically. The timer includes file notification and any delay before reloading.

The two persistent sessions start before timing. This comparison includes process startup, cache reuse and protocol costs. It does not isolate the savings from any single compiler pass. It exercises the seed lexer function in C100, without rebuilding the self-hosted compiler executable.

## Native sessions

Separate `--native` trials include Clang compilation, linking and image loading. Each mode ran 10 edits after 2 warm-ups. With ten measurements the reported p95 is the maximum.

| Mode | Save to value | Rename to value | Save to reload reply | Syntax reused | IR reused |
| --- | --- | --- | --- | --- | --- |
| live | 286.009 / 387.735 | 285.877 / 387.639 | 285.861 / 387.622 | 104 | 69 |
| watch | 302.735 / 412.986 | 302.640 / 412.802 | 302.728 / 412.979 | 104 | 69 |

## Reproduction

INTEL(R) XEON(R) PLATINUM 8573C, Linux x86_64, Python 3.12.14.
Host compiler cc (Debian 14.2.0-19) 14.2.0 with `-O2 -g -Werror`.
Native backend Debian clang version 19.1.7 (3+b1) with `-O0`.

    make -B CFLAGS='-O2 -g -Werror' all
    CFLAGS='-O2 -g -Werror' python3 bench/seed.py --samples 200 --warmup 20 --native-samples 10 --native-warmup 2
