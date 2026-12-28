# Editing declarations in the self-hosted compiler

The test edits [compiler/seed.c100](../compiler/seed.c100) in a private
session. This revision has 278 functions and 183,642 source bytes.
Both drivers used that same input on Linux x86-64 with Clang 19.1.7
and Python 3.12.14. Other tests shared the machine. Treat elapsed times
as observations on this host. The reuse counts are checked separately.

## Language server

The [editor client](editor.py) sends range edits and waits for diagnostics.
Times are median / nearest-rank p95 milliseconds over 30 cycles after
three warm-up cycles. The baseline driver is [0.21](https://github.com/bherbruck/c100/commit/e4a5308a14267329fb82fd82e0ad8cdddedd08a4).

| Edit | 0.21 ms | 0.22 ms | Semantic checks in each | IR reuse 0.21 → 0.22 |
| --- | ---: | ---: | ---: | ---: |
| Insert helper | 9.427 / 12.331 | 7.962 / 10.842 | 1 | 0 → 278 |
| Remove helper | 9.708 / 11.465 | 8.831 / 10.279 | 0 | 0 → 278 |
| Change constant | 10.439 / 13.767 | 10.031 / 13.350 | 1 | 0 → 276 |
| Restore constant | 10.630 / 14.004 | 9.951 / 13.307 | 1 | 0 → 276 |

Inserting a caller of `digit` saved 1.465 ms at the median. Changing
`INSTANCE_BUCKETS` from 96 to 97 still invalidates its consumer.
Functions with clauses also get fresh IR on a constant change. The
compiler still reads the document, matches declarations, replays
eligible checks and copies instructions with updated source spans.
Counting reused bodies alone overstates the wall-time savings.

## Saved lexer handle

The [live benchmark](extensions.py) starts one session per engine,
retains a handle to `digit`, then inserts a new private helper before
it on each save. It rewrites `digit` to call the new helper. The answer
for byte 48 must alternate even through the original handle. Each edit
checks two functions and reuses the other bodies. The ordinary native
path emits exactly two functions per patch.

The timer starts before writing a replacement file. Publication includes
the explicit reload round trip. First value also includes the call and
response. Cold time is one startup through the initial call. Other
times are median / nearest-rank p95 milliseconds over 20 insertions
after three warm-ups. The interpreter row is from the paired Clang run.

| Engine | Cold ms | Publication ms | First value ms | Peak KiB |
| --- | ---: | ---: | ---: | ---: |
| Interpreter | 21.136 | 7.214 / 7.778 | 7.270 / 7.835 | 36,748 |
| Clang | 1366.758 | 65.672 / 72.601 | 65.692 / 72.625 | 37,076 |
| LLVM 19 library | 1055.022 | 19.976 / 21.833 | 20.400 / 22.710 | 62,652 |

The library path avoids launching Clang for each update. It still
produces, links and loads a shared image. The handle call adds little
to publication latency. Growth has a separate worst case. A 33-edit
LLVM run without warm-ups retained 32 images before insertion 32
consolidated all 310 functions into one image. First value took
1,270.178 ms on that edit and 29.122 ms on the next two-function
patch. The median and p95 for that run were 23.292 and 31.633 ms,
so neither statistic captures the compaction pause.

## Reproduction

```sh
build/c100 rebuild
python3 bench/editor.py --samples 30 --warmup 3
python3 bench/extensions.py --samples 20 --warmup 3 --json build/clang.json
lib=/lib/x86_64-linux-gnu/libLLVM-19.so
python3 bench/extensions.py --samples 20 --warmup 3 --llvm-lib "$lib" --json build/llvm.json
python3 bench/extensions.py --samples 33 --warmup 0 --llvm-lib "$lib" --json build/stress.json
```

For the baseline, build 0.21 in a separate checkout, copy this revision's
`compiler/seed.c100` into that checkout and rerun the editor command there.
The older driver has no live extension mode.
