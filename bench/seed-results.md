# Editing the compiler's digit predicate

Each trial saves a private copy of [the seed compiler](../compiler/seed.c100) (75,265 bytes, 150 functions). It alternates the lower bound in `digit` between 48 and 49. Every call to `digit(48)` must alternate between 0 and 1. Every warm session must publish exactly the next revision.

## Interpreter

Median / nearest-rank p95 wall time in milliseconds over 200 edits per mode after 20 warm-ups. Reuse counts are minimums per edit. Rechecked bodies and native functions emitted are maxima.

| Mode | Save to value | Rename to value | Save to reload reply | Syntax reused | IR reused | Rechecked | Emitted |
| --- | --- | --- | --- | --- | --- | --- | --- |
| eval | 10.091 / 12.116 | 10.007 / 11.986 | — | — | — | — | — |
| live | 3.266 / 4.550 | 3.187 / 4.470 | 3.196 / 4.234 | 242 | 149 | 1 | — |
| watch | 3.942 / 5.166 | 3.880 / 5.077 | 3.938 / 5.162 | 242 | 149 | 1 | — |

Save-to-value time compared with fresh `eval`

- `live` median 67.6% lower, p95 62.4% lower
- `watch` median 60.9% lower, p95 57.4% lower

Each mode uses the same compiler binary and its own file. The order rotates every round. Save time starts before writing a sibling temporary file. Rename time starts immediately before replacing the source with that file. Both end when the caller decodes the new result. The reload column ends at the first decoded reply. Watch can buffer both replies until the automatic call finishes.

- `eval FILE digit 48` starts and exits a fresh process for each edit. Filesystem caches stay warm.
- `live FILE` receives an explicit reload and then a separate `call digit 48`.
- `watch FILE --call digit 48` detects the atomic save and calls the function automatically. The timer includes file notification and any delay before reloading.

The two persistent sessions start before timing. This comparison includes process startup, cache reuse and protocol costs. It does not isolate the savings from any single compiler pass. It exercises the seed lexer function in C100, without rebuilding the self-hosted compiler executable.

## Native sessions

Separate `--native` trials include object generation, linking and image loading. Each mode ran 50 edits after 2 warm-ups. Percentiles use the nearest rank.

| Mode | Save to value | Rename to value | Save to reload reply | Syntax reused | IR reused | Rechecked | Emitted |
| --- | --- | --- | --- | --- | --- | --- | --- |
| live | 59.711 / 69.282 | 59.628 / 69.204 | 59.657 / 69.203 | 242 | 149 | 1 | 1 |
| watch | 61.534 / 77.128 | 61.408 / 76.652 | 61.528 / 77.122 | 242 | 149 | 1 | 1 |

## Reproduction

INTEL(R) XEON(R) PLATINUM 8573C, Linux x86_64, Python 3.12.14.
Host compiler cc (Debian 14.2.0-19) 14.2.0 with `-O2 -g`.
Native backend Debian clang version 19.1.7 (3+b1) with `-O0`.

    make -B CFLAGS='-O2 -g' all
    CFLAGS='-O2 -g' python3 bench/seed.py --samples 200 --warmup 20 --native-samples 50 --native-warmup 2
