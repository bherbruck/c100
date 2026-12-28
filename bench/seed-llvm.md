# Editing the compiler's digit predicate

Each trial saves a private copy of [the seed compiler](../compiler/seed.c100) (75,265 bytes, 150 functions). It alternates the lower bound in `digit` between 48 and 49. Every call to `digit(48)` must alternate between 0 and 1. Every warm session must publish exactly the next revision.

## Interpreter

Median / nearest-rank p95 wall time in milliseconds over 200 edits per mode after 20 warm-ups. Reuse counts are minimums per edit. Rechecked bodies and native functions emitted are maxima.

| Mode | Save to value | Rename to value | Save to reload reply | Syntax reused | IR reused | Rechecked | Emitted |
| --- | --- | --- | --- | --- | --- | --- | --- |
| eval | 9.346 / 12.250 | 9.267 / 12.161 | — | — | — | — | — |
| live | 3.263 / 4.399 | 3.181 / 4.299 | 3.183 / 4.266 | 242 | 149 | 1 | — |
| watch | 3.979 / 5.068 | 3.876 / 4.957 | 3.975 / 5.062 | 242 | 149 | 1 | — |

Save-to-value time compared with fresh `eval`

- `live` median 65.1% lower, p95 64.1% lower
- `watch` median 57.4% lower, p95 58.6% lower

Each mode uses the same compiler binary and its own file. The order rotates every round. Save time starts before writing a sibling temporary file. Rename time starts immediately before replacing the source with that file. Both end when the caller decodes the new result. The reload column ends at the first decoded reply. Watch can buffer both replies until the automatic call finishes.

- `eval FILE digit 48` starts and exits a fresh process for each edit. Filesystem caches stay warm.
- `live FILE` receives an explicit reload and then a separate `call digit 48`.
- `watch FILE --call digit 48` detects the atomic save and calls the function automatically. The timer includes file notification and any delay before reloading.

The two persistent sessions start before timing. This comparison includes process startup, cache reuse and protocol costs. It does not isolate the savings from any single compiler pass. It exercises the seed lexer function in C100, without rebuilding the self-hosted compiler executable.

## Native sessions

Separate `--native` trials include object generation, linking and image loading. Each mode ran 50 edits after 2 warm-ups. Percentiles use the nearest rank.

| Mode | Save to value | Rename to value | Save to reload reply | Syntax reused | IR reused | Rechecked | Emitted |
| --- | --- | --- | --- | --- | --- | --- | --- |
| live | 12.972 / 16.529 | 12.892 / 16.464 | 12.868 / 16.435 | 242 | 149 | 1 | 1 |
| watch | 13.777 / 15.123 | 13.702 / 15.034 | 13.772 / 15.119 | 242 | 149 | 1 | 1 |

## Reproduction

INTEL(R) XEON(R) PLATINUM 8573C, Linux x86_64, Python 3.12.14.
Host compiler cc (Debian 14.2.0-19) 14.2.0 with `-O2 -g`.
Native backend `/usr/lib/x86_64-linux-gnu/libLLVM.so.19.1` and GNU ld (GNU Binutils for Debian) 2.44 with `-O0`.

    make -B CFLAGS='-O2 -g' all
    CFLAGS='-O2 -g' python3 bench/seed.py --samples 200 --warmup 20 --native-samples 50 --native-warmup 2 --llvm-lib /usr/lib/x86_64-linux-gnu/libLLVM.so.19.1
