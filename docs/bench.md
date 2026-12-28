# Benchmark a C100 source edit

```sh
build/c100 bench compiler/seed.c100 --replace '48 <= c' '49 <= c' \
    --samples 100 --warmup 10 --call digit 48
```

This command edits the lexer in memory. It accepts exactly one occurrence
of a nonempty byte string and a different replacement. It never writes
the source. Put project options `--root DIR` and `--locked PATH` before
`--call`. Choose a synchronous root function returning an integer or
boolean with at most 256 scalar arguments. Each call has a ten-million
instruction budget. You can also select a zero-argument async `i32` or
`u32` root. The timer includes creating a fresh scheduler, running through
completion and releasing the task state. Scripted input is empty and the
clock is virtual. A trap stops the trial and reports the current source
location.

```sh
build/c100 bench examples/async.c100 --native --replace 'return x;' 'return x+2;' --samples 20 --warmup 3 --call answer
```

This edit changes a child function used twice by the same parent. Each
successful trial checks the result against a clean execution. The separate
[suspension benchmark](../bench/pending.py) measures a request made
while earlier children are still running.

See the [task and compiler edit comparison](../bench/task-replay.md) for
paired timings and the cost of rebuilding ownership and task state.

The [C100 coordinator](../tools/bench.c100) first asks for two independent
clean compilations and calls, edited then original. It alternates the two
snapshots, checking the return value against the corresponding clean call.
Every run uses the [compiler adapter](../bootstrap/bench.c) to re-read
imports, check the candidate with the previous baseline, lower it and
execute the selected function. The interpreter benchmark also accepts reversible
private helper additions and constant initializer edits under the
[editor rules](live.md#publication-and-reuse). Both directions must agree
with their own clean result. See the [measured helper insertions](../bench/extensions.md) for live, native and editor costs. Other interface changes, new import contents, a trap,
an invalid program or a mismatched result stop the run without a timing report.

`cold_us` lists original then edited latency. `times_us` contains the
measured cycles in order. The timer starts before loading the root bytes
into the new context and ends on return from the selected function.
It excludes process startup, reading the initial root file, constructing
the replacement, comparing results, retiring snapshots and formatting JSON.
See the [watch benchmark](../bench/seed-results.md) for filesystem and
native publication costs.

Both quantiles use nearest rank, including the lower middle sample for an
even sample count at p50. The default is 30 samples after three warm-up
edits. The limits are 1–256 measured edits and 0–64 warm-ups. Reuse
counts sum only the measured edits. Peak resident memory covers the
driver process, including cold runs and the coordinator. It excludes
child processes. The [distinct-edit comparison](llvm-live.md#distinct-edits-with-a-retained-worker)
samples the memory of both the driver and the LLVM worker.

## Native edit timing

```sh
build/c100 bench compiler/seed.c100 --native --replace '48 <= c' '49 <= c' \
    --samples 20 --warmup 3 --call digit 48
build/c100 bench compiler/seed.c100 --native --llvm-lib /lib/x86_64-linux-gnu/libLLVM-19.so \
    --replace '48 <= c' '49 <= c' --samples 20 --warmup 3 --call digit 48
```

In native mode the C100 coordinator uses the same alternating snapshots
and timing policy. Choose a program with a stable interface
and identical imports. Each cold build starts with an empty native table.
The timed interval includes compiling the selected bodies, linking,
loading, activating the private table and the first call. After each cold
measurement the driver also evaluates the clean program in the interpreter.
Only matching results can become references for later patches. No public
session or saved callback is modified. Errors stop the benchmark without
producing a timing report.

The JSON `engine` is `clang` or `llvm`. For the measured edits,
`totals.native_emitted` counts all emitted functions, including
`totals.native_compacted` unchanged functions from image consolidation.
`totals.native_full` counts patches emitting every function.
`totals.peak_images` gives the largest number of images retained by a
measured generation. Memory excludes separate compiler and linker
processes. See the [consolidation measurements](../bench/compaction.md)
for a different experiment that keeps inserting new helpers.

## Reusing syntax and cleared storage

A warm edit still reads the source, constructs a fresh tree and rebases
every retained span. The lexer now finds the common prefix and suffix
by comparing 256-byte blocks and then individual bytes at each boundary.
The normal trivia scan, declaration checks and full-token retry still
decide which declarations can be copied. Cloning skips absent children.
The revision hash pass recognizes nonzero ASCII with no carriage returns.
Any other input takes the full UTF-8 and line-ending validation path.

The interpreter benchmark and `live`, `serve` and `watch` now use the
editor's bounded pool of cleared arena blocks. The pool belongs to one
session. Only retired storage can return to it, after clearing. The limit
is 24 MiB of spare blocks per session, independent of live allocations,
native images and pending proof jobs. Oversized blocks go back to the
allocator. The pool is drained on session close.

### Seed compiler measurements

The two drivers used the same 206,184-byte seed compiler with 307
functions. Each accepted edit changed the lower bound of `digit`,
rechecked one function and reused 306 semantic results and 306 IR bodies.
The in-memory benchmark checked each answer against a clean call. The
editor also replaced the lower bound with an unknown name, checked the
diagnostic and repaired the edit.

| Measurement in ms | 0.26 at `43eda0b`, p50 / p95 | Updated, p50 / p95 |
| --- | ---: | ---: |
| In-memory edit through first answer | 7.288 / 9.507 | 6.008 / 7.020 |
| Editor range edit through diagnostics | 8.770 / 10.532 | 6.927 / 8.856 |
| Editor unknown name | 4.820 / 6.434 | 3.189 / 4.476 |
| Editor repair | 9.049 / 11.049 | 6.977 / 8.953 |

The first row combines six runs per binary of the first command below,
reversing binary order each round. Select ranks 300 and 570 of 600 sorted
`times_us` entries. Median cold reference time across the twelve clean
calls changed from 25.125 to 22.945 ms. Maximum peak process memory
changed from 47,972 to 48,676 KiB. The in-memory timer excludes retiring
the previous snapshot, including clearing blocks. Editor times include
retirement and use the median and nearest-rank p95 of 40 requests per
edit class. The LSP already used a pool in 0.26.

Build both drivers with GCC 14.2.0, `-O2 -g`, in separate checkouts and
use the same seed file for each. These runs used Linux x86-64 on a shared
Intel Xeon Platinum 8573C, logical CPU 4, with Python 3.12.14 supervising
the editor. Host scheduling affects tail latency. Select an available CPU.

```sh
before=../baseline/build/c100
for driver in "$before" build/c100
do
    taskset -c 4 "$driver" bench compiler/seed.c100 \
        --replace '48 <= c' '49 <= c' --samples 100 --warmup 10 --call digit 48
done
taskset -c 4 python3 bench/editor_compare.py "$before" build/c100 \
    --rounds 4 --samples 10 --warmup 2 --mode Range
```

## Declaration ranges

On the 193,898-byte [seed compiler](../compiler/seed.c100) at `bd18bc5`,
the lexer used to copy every token of an unchanged declaration on each
edit. The [range implementation](live.md#publication-and-reuse) copies
the syntax tree and retains a token count. These measurements include
the first call to `digit(48)` for the in-memory benchmark and end at
diagnostic receipt for the editor and live rejection tests.

| Experiment | Before, median / p95 ms | Ranges, median / p95 ms |
| --- | ---: | ---: |
| In-memory edit and call | 9.017 / 11.750 | 6.617 / 8.378 |
| LSP range edit | 9.568 / 11.936 | 8.164 / 9.160 |
| LSP unresolved name | 5.962 / 7.576 | 4.407 / 5.389 |
| LSP repair | 9.690 / 11.634 | 8.118 / 9.427 |
| Live incomplete expression | 4.032 / 4.865 | 3.203 / 4.337 |

The first row pools six runs of the command at the top of this page for
each binary. Reverse their order each round. Sort the 600 measured
`times_us` values per binary and select ranks 300 and 570. Each edit
rechecked one function and reused 293 semantic results and IR bodies.
The median of the 12 clean reference compilations and calls per binary
was 19.816 ms before and 20.329 ms after. Cold builds still scan
the entire source. These are local timings under concurrent load,
with both drivers pinned to logical CPU 3 on Linux x86-64, Intel Xeon
Platinum 8573C. They are sensitive to allocator state and scheduling.

For reproduction use a separate checkout at `bd18bc5` and build both
drivers with `make CFLAGS='-O2 -g -Werror' all`. Use the same source for
both and select an available CPU. The editor comparison alternates
server order. The separate diagnostic runs used the baseline first.

```sh
before=../baseline/build/c100
taskset -c 3 python3 bench/editor_compare.py "$before" build/c100 \
    --rounds 4 --samples 10 --warmup 2
for driver in "$before" build/c100
do
    taskset -c 3 python3 bench/diagnostics.py --compiler "$driver" \
        --samples 20 --warmup 3
done
```

## Earlier interpreter results

With the 0.18 development build on Linux x86-64 under concurrent test
load, the command above measured 7.995 ms p50 and 11.095 ms p95.
The two cold checks and calls took 17.774 ms and 16.248 ms respectively.
Each edit rechecked one function and reused 262 semantic and IR bodies.
Peak resident memory was 39,196 KiB. Timings depend on machine load.
