# Benchmark a C100 source edit

For the [installed standalone equivalent](direct-dist.md#time-edits-to-the-compiler),
replace `build/c100` in the first example with `bin/c100`. The standalone
command reads two private file snapshots. It reports wall time through
checked publication and first execution, including snapshot reads. The
[standalone project benchmark](direct-dist.md#time-edits-to-a-project-entry)
supports entry edits with imports, optional locks and native publication.
Both compilers accept interpreted async calls. The development compiler
below also accepts native async calls and certificate requirements and
uses in-memory edits.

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

Each measured edit also has six wall-clock intervals in `phases_ns`.
Their sum divided by 1000, rounded down, equals that edit's
`times_us` value. Use the samples at the same array index for comparisons.
The median of a sum need not equal the sum of medians.

| Field | Interval |
| --- | --- |
| `parse` | Create the source overlay, parse, resolve imports and check any lock |
| `check` | Check declarations, types, effects, loans and C import shapes |
| `verify` | Check numerical claims, compare interfaces, verify contracts and replay any required certificates |
| `lower` | Choose a compatible baseline and construct or reuse checked IR |
| `prepare` | Resolve arguments, validate inputs, prepare and activate any native patch |
| `execute` | Call the selected function and check for traps |

`thread_cpu_ns` measures CPU use on the calling thread, sampled immediately
outside the elapsed timer. It excludes descheduling, worker threads and
subprocesses such as Clang and the linker. Use elapsed time for user-visible
latency. The additional clocks run only on measured benchmark trials.

Both quantiles use nearest rank, including the lower middle sample for an
even sample count at p50. The default is 30 samples after three warm-up
edits. The limits are 1–256 measured edits and 0–64 warm-ups. Reuse
counts sum only the measured edits. Peak resident memory covers the
driver process, including cold runs and the coordinator. It excludes
child processes. The [distinct-edit comparison](llvm-live.md#distinct-edits-with-a-retained-worker)
samples the memory of both the driver and the LLVM worker.

## Benchmarking a project entry

Use `bench --project DIR` to edit the [application entry](acceptance.md#checking-building-and-running-a-project-entry)
in memory. The installed C100 planner selects `DIR/main.c100` once.
Local imports resolve under `DIR`. No test directory is required and
no test, build hook or setup script runs. A successful benchmark needs
a valid synchronous `main` on both sides. Only the function named by
`--call` executes, together with its callees. It may itself be async.

This example exercises a transitive import without changing either
helper. Choose a new output directory for the optional lock.

```sh
app=examples/project
pins=build/bench-pins
PATH='' build/c100 lock --project "$app" --entry -o "$pins"
PATH='' build/c100 bench --project "$app" --locked "$pins" \
    --replace '42) == 42' '41) == 41' --samples 20 --warmup 3 --call main
build/c100 bench --project "$app" --locked "$pins" --native \
    --replace '42) == 42' '41) == 41' --samples 20 --warmup 3 --call main
```

Add `--llvm-lib ABS_PATH` after `--native` to use a trusted shared
LLVM library. The project profile accepts the same stable-interface
edits in all three engines. Changing a module's imports, adding a
helper or changing a constant declaration is outside this profile.
The ordinary file benchmark still supports reversible editor operations.

### Evidence on both sides of a benchmark

Use the [midpoint project and proof](acceptance.md#entry-certificate-requirements)
from the entry walkthrough. The first command changes only a caller and
requires the existing claim. The second changes the claim itself and
requires fresh construction and replay for each candidate.

```sh
PATH='' build/c100 bench --project build/quotient --locked build/quotient-pins \
    --require-cert midpoint@ordered-quotient-v1 build/quotient.cert \
    --replace '40, 44) == 42' '42, 44) == 43' --call main
PATH='' build/c100 bench --project build/quotient --locked build/quotient-pins \
    --derive-cert midpoint@ordered-quotient-v1 \
    --replace ' / 2;' ' / 4;' --call midpoint 40 48
```

Repeat `--require-cert` or `--derive-cert` for up to 16 distinct root
functions. Rule pins require the exact version. Both snapshots must
satisfy every requirement. Supplied evidence that binds the old
divisor cannot authorize the edited one. No certificate is written.
The second command calls `midpoint` directly and its clean answers are
44 and 42. It makes no claim about other calls, whole-program behavior
or native-code correctness.

A [byte predicate pin](predicate-certificate.md) can include an exact
accepted set. For example, `--derive-cert "digit@byte-predicate-v1=$digits"`
requires both snapshots to accept precisely the bytes in the 64-digit
lowercase hexadecimal mask. Swapping one accepted byte for another
changes this claim even if the number accepted stays the same. The
report preserves the complete mask in `requiredRule`.

### Reading a project report

Planning, acquiring the original root, creating the private edit and
freezing any requested proof inputs occur once, outside the timer.
Each cold, warm-up and measured trial includes normal mandatory checks,
lock verification when selected, construction when requested and replay
of all selected claims before lowering. It includes rechecking the
original entry on disk, the candidate's imports, lock and selected proof
inputs before execution. Native trials also include revalidation after
preparing the private patch and before activation. Compare engines with
the same project, edit, options and call. The file benchmark does less
filesystem work.

The driver checks the input set again before reporting. An observed
change, a rejected claim, a trap or a failed reference comparison
suppresses the entire distribution. Keep the toolchain, sources and
directories trusted and stable. These checks cannot exclude writes
between observations. As in file mode, the C100 coordinator chooses
the trials and computes nearest ranks. The host checks that every
scheduled sample and both reported ranks match the raw observations.

The `project` object records the entry basename, whether a lock was
used, and each selected function's evidence source and optional
`requiredRule`. Its `result_bits` array contains the original then
edited clean return values as 16-digit hexadecimal strings. These
are raw interpreter values, independent of the process exit code.
`totals.certificate_replays` counts selected root requirements across
measured edits only and is omitted when no certificates were requested.
`totals.proof_reused` continues to count reuse of ordinary verification
work.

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
