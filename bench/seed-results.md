# Editing the compiler's digit predicate

Each trial saves a private copy of [the seed compiler](../compiler/seed.c100) (81,222 bytes, 160 functions). It alternates the lower bound in `digit` between 48 and 49. Every call to `digit(48)` must alternate between 0 and 1. Every warm session must publish exactly the next revision.

## Interpreter

Median / nearest-rank p95 wall time in milliseconds over 200 edits per mode after 20 warm-ups. Reuse counts are minimums per edit. Rechecked bodies and native functions emitted are maxima.

| Mode | Save to value | Rename to value | Save to reload reply | Syntax reused | IR reused | Rechecked | Emitted |
| --- | --- | --- | --- | --- | --- | --- | --- |
| eval | 11.421 / 20.060 | 11.217 / 19.003 | — | — | — | — | — |
| live | 4.825 / 10.293 | 4.693 / 10.155 | 4.752 / 10.121 | 257 | 159 | 1 | — |
| watch | 4.639 / 8.377 | 4.504 / 8.161 | 4.633 / 8.371 | 257 | 159 | 1 | — |

Save-to-value time compared with fresh `eval`

- `live` median 57.7% lower, p95 48.7% lower
- `watch` median 59.4% lower, p95 58.2% lower

Each mode uses the same compiler binary and its own file. The order rotates every round. Save time starts before writing a sibling temporary file. Rename time starts immediately before replacing the source with that file. Both end when the caller decodes the new result. The reload column ends at the first decoded reply. Watch can buffer both replies until the automatic call finishes.

- `eval FILE digit 48` starts and exits a fresh process for each edit. Filesystem caches stay warm.
- `live FILE` receives an explicit reload and then a separate `call digit 48`.
- `watch FILE --call digit 48` detects the atomic save and calls the function automatically. The timer includes file notification and any delay before reloading.

The two persistent sessions start before timing. This comparison includes process startup, cache reuse and protocol costs. It does not isolate the savings from any single compiler pass. It exercises the seed lexer function in C100, without rebuilding the self-hosted compiler executable.

## Native sessions

Separate `--native` trials include object generation, linking and image loading. Each mode ran 30 edits after 2 warm-ups. Percentiles use the nearest rank.

| Mode | Save to value | Rename to value | Save to reload reply | Syntax reused | IR reused | Rechecked | Emitted |
| --- | --- | --- | --- | --- | --- | --- | --- |
| live | 65.779 / 92.268 | 65.583 / 92.097 | 65.585 / 92.172 | 257 | 159 | 1 | 1 |
| watch | 66.358 / 77.730 | 66.117 / 77.477 | 66.352 / 77.723 | 257 | 159 | 1 | 1 |

## Reproduction

INTEL(R) XEON(R) PLATINUM 8573C, Linux x86_64, Python 3.12.14.
Host compiler cc (Debian 14.2.0-19) 14.2.0 with `-O2 -g -Werror`.
Native backend Debian clang version 19.1.7 (3+b1) with `-O0`.

    make -B CFLAGS='-O2 -g -Werror' all
    CFLAGS='-O2 -g -Werror' python3 bench/seed.py --samples 200 --warmup 20 --native-samples 30 --native-warmup 2
