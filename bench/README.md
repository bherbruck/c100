# Application and compiler measurements

The [project column](project-columns.md) and [declaration scan](project-scans.md)
studies isolate two costs of an edit to the root of a multi-module graph.
Both include raw observations, CPU, time to the first result and p95.

The [transfer study](transfer.md) measures both tiny matrix calls
and all six workloads. The combined llc byte sum fell from 11.24 to
8.50 µs. Empty matrix calls still take more than 3× optimized C.

The [strided fill measurements](fills.md) compare all six workloads
in three layouts. With llc alone the original sieve improved from
2.87× to 1.42× optimized C by median thread CPU. The earlier
[paired shift study](shifts.md) covers insertion sort.
[Very short calls](short.md) have separate ABI costs. An
[admission experiment](tiny-admission.md) saved about one nanosecond
per tiny call but slowed two byte sums, so the compiler stayed unchanged.

The [0.156 and 0.164 comparison](pipeline-0.164.md) repeats the six
workloads and measures execution, compile time and code size around
the 1,024-slot threshold. It includes separate CPU and elapsed timings.

The [0.124 measurements](pipeline-0.124.md) cover issues #3 and #4,
including per-workload combined/split ratios, object size and build cost.

For [standalone release pipelines](pipeline-results.md) compare the six
integer kernels and their combined and split layouts. For [3D point
transforms and bounding boxes](geometry.md) see the strict floating-point
oracle and per-tool measurements. The [public geometry calls](geometry-staging.md)
measure strict loop lowering and the cost of staging borrowed views.
The [strict numerical loops](fp-inputs.md)
measure both precisions after an input call, with separate process and
kernel CPU samples. The [private reduction comparison](fp-reductions.md)
measures the effect of delaying arithmetic NaN packing until the final
bit check on the standalone C-import path. The [indexed mesh study](mesh-views.md)
uses the installed compiler's public borrowed views to process 8,192
triangles and verify every output word. The [process pool study](pool.md)
compares warm and cold calls with serial and isolated execution.
The [uniform and skewed map comparison](map-scaling.md) adds C17,
C++20 and Rust thread controls for the same total work.
The [indexed loop comparison](worker-grain.md#indexed-loops-and-whole-array-maps)
checks identical code and outputs with C100-selected worker counts.
The [UTF-8 and JSON tests](text.md) compare every output word on both
valid and malformed input. The [allocator tests](alloc.md) measure arena
reuse, growing collections and mapping calls. These offline checks verify
results without imposing a speed threshold.

```sh
cli=build/c100-ir-linux-x86_64/bin/c100
python3 bench/pipeline.py --cli "$cli" --zero build/c100 --check
python3 bench/geometry.py --standalone "$cli" --stage0 build/c100 --check --points 128
python3 bench/map_scaling.py --stream build/c100-ir-linux-x86_64/bin/c100-ir --standalone-only --calls 2 --check
python3 bench/mesh_views.py --standalone "$cli" --standalone-only --check
python3 bench/alloc.py --standalone "$cli" --standalone-only --check
python3 bench/text.py --standalone "$cli" --standalone-only --check
```

All four use the extracted standalone installation. The first two also
use the source bootstrap. For the last two, replace `--standalone-only`
with `--stage0 build/c100` to run all six comparison lanes.
Install the matching LLVM tools and the C, C++ and Rust compilers used
for the comparisons. The standalone compiler does not depend on those
comparison compilers.

The [project lock benchmark](project-lock.md) measures the CPU cost of
checking imports, generating locks and verifying locked builds with O0
and O2 compilers.

## Edit latency protocol

The [block reuse study](block-reuse.md) measures the CPU and latency of
compiler edits that preserve or shift token indices.

The [flat record study](live-records.md) measures 31 paired compiler edits
and separates fresh checks from instruction relocation.

The [0.124 compiler edit](compiler-0.124.md) reports paired first results,
body reuse, memory, rollback and phase costs for all 1,959 functions.

See [the 0.98 compiler edit](../docs/0.98.md#measure-the-compiler-editing-itself)
for the installed VM and C99 interpreter on the same lexer change.

The [compiler edit phase measurements](scan-reuse.md) separate verification, semantic checking and other work using a real seed change.

The [temporary compiler comparison](stage1.md) includes stage 1 code
generation and the cost of using that compiler to emit stage 2 IR.

For native execution costs see the [small-copy benchmarks](kernel-results.md), [paired combined and split workloads](combined.md) and [transform staging](staging.md).

Generate 100, 1,000 and 10,000 function modules with a fixed seed. Include a long call chain, broad fan-out and disconnected groups. Measure cold process start separately from warm daemon requests. After 20 warm-ups collect 200 samples per edit class. Report median, p95, peak RSS, reused queries, rechecked functions, emitted bytes, target, CPU, flags and tool versions.

Time from accepted edit to diagnostics, then to first successful call of the changed implementation. Separate native Clang process and link time from interpreter publication. Test a private leaf edit, contract edit, shared record edit, syntax error and repair. Track background verification latency separately. Initial goals on a named reference machine are under 5 ms p95 for warm local checking and 20 ms p95 for compatible interpreter publication on the 1,000-function private edit. These are targets awaiting measurement.

The [mixed generic benchmark](mixed-results.md) separately measures a leaf change, a parameter comment and a template implementation change in the same module.

The [editor benchmark](editor-results.md) compares full document replacement and ranged updates on the actual compiler. It measures the time to receive diagnostics over a local LSP connection, including rejection and repair. See also the [paired version comparison](editor-comparison.md) and the [compiler snapshot retention measurements](retention.md).

The [named session benchmark](tool-sessions.md) measures real edits to the installed C100 language server, with independent clients reusing a function handle across diagnostics, repairs and stale publications.

## Running the protocol

From the repository root on Linux, run the following commands with the same compiler settings for both steps.

    sh bootstrap/stage0.sh
    build/c100 rebuild
    python3 bench/edits.py > bench/results.md

For a quick smoke run, use `python3 bench/edits.py --sizes 100 --warmup 1 --samples 3`. The [recorded run](results.md) uses the full protocol. The benchmark copies the compiler and runtime to a private staging directory and removes generated inputs and binaries on exit.

The generator uses a chain of up to 400 calls, one fan-out function calling an eighth of the module's functions, two users of a shared record, and independently connected pairs. The fan-out targets include mandatory proofs. The live process runs these proofs synchronously, so their latency is included in the reply. There is no background verifier in this build.

| Row | Trial |
| --- | --- |
| cold | Launch a fresh live process and read the first checked generation |
| leaf | Change one private function's returned literal and call the changed function |
| contract | Add a conjunct to a precondition and confirm publication requires restart |
| layout | Extend a record and confirm publication requires restart |
| syntax | Append an unterminated comment and confirm source rejection |
| repair | Submit a malformed comment, then time its repair and a changed return value |

The clock starts after the source write completes, immediately before sending the reload request. It stops after receiving and decoding the reply, then again after the changed function returns. Each call's result and revision must match the edit. Rejections leave the active generation unchanged. They have no first-call measurement. The counters for rejected candidates describe the previous generation, so those cells are left blank. Syntax reuse counts declarations, including the shared record. IR and proof reuse count functions. Semantic counters report bodies replayed and named bodies fully checked. Both record accessors qualify for reuse on a private leaf edit.

Reported percentiles use nearest rank. Peak resident memory is the live process's Linux VmHWM for all edit classes at a given size. Native compilation and linking are separate single samples on the final repaired source and are sensitive to host load. The recorded machine is a shared cloud instance. Compare these figures with repeated runs on the intended development host before drawing performance conclusions.


## Suspended tasks

Run `python3 bench/pending.py` after `make` for the [pending edit benchmark](pending-results.md).
The benchmark checks that an active root pins its current generation,
drains the old code and retries the edit. Native timings include compilation,
linking and loading. Both engines check the result after publication.

## Editing the compiler

Run `python3 bench/seed.py --native-samples 20` for the [real C100 lexer edit](seed-results.md).
The benchmark saves private copies, alternates the digit predicate, checks each return value
and compares fresh evaluation, explicit live reload and automatic watch. See also the
[C99 development build measurements](bootstrap.md).

The [compiler edit comparison](compiler-edits.md) changes the same predicate in
four ways. It shows how moving bytes, tokens or a signature space affects the
number of function bodies checked by each interpreter.


## Function-level native edits

See [standalone tool launch and reap costs](native-launch.md) for paired
measurements of the checked C100 supervisor under shared load.

Run `python3 bench/patch.py` for the [native publication measurements](patch-results.md).
A saved handle exercises an unchanged call chain after every patch. The benchmark checks the number
of emitted functions and loaded images. The cold sample includes startup and a full native build.

The [optional LLVM library](../docs/llvm-live.md) runs the same
[compiler](seed-llvm.md) and [generated](patch-llvm.md) trials. The
measurement includes the system linker. See the command at the end
of each report for the exact sample count and library choice.

## Rejection and repair

Run `python3 bench/diagnostics.py` to reproduce [diagnostics and
recovery](diagnostics-results.md) on the compiler and the acceptance
runner. Add `--raw build/diagnostics.jsonl` to retain individual trials.

## Native executable cache

Build stage zero and run `python3 bench/cache.py > bench/cache-results.md`
to reproduce the [native cache measurements](cache-results.md). The default
run discards one warm-up and records 20 trials per program. For a quick check,
use `python3 bench/cache.py --warmup 0 --samples 1`.

Each trial copies the input into a private temporary directory and launches
four separate `c100 build` processes with `--opt 2 --cache DIR`. The first
build creates a cache record. The second restores it to a new destination.
The third changes the program's final return value to 42 and must create a
second record. The fourth restores the source and must reuse the original
record. The benchmark checks executable bytes, exit status and both output
streams outside the timed interval. Cold means an empty C100 cache. The OS
page cache and host load can still affect the results.

To use a separate toolchain, pass `--compiler /path/to/build/c100` and
`--source-root /path/to/checkout`. The runtime and standard library come
from the compiler's installation. The source root supplies the two examples.

The recorded run used a private copy of the integrated stage-zero binary,
runtime object and standard library to keep the toolchain fixed while other
builds ran on the same machine.

## Background proof replay

```sh
taskset -c 2,3 python3 bench/proof_jobs.py --samples 100 --warmup 5 --json build/jobs.json
```

Choose two available CPUs. A single interpreter session alternates the
order of paired edits, each replacing one function while reusing 16 IR
bodies. Each revision requires 16 quotient certificates. The harness
checks the old and new values through a saved handle and all 16 active
certificates. Measurements include pipe traffic and JSON handling.
Startup, proof construction and writing the edit are outside the timer.

| Time from request through call | Median | p95 |
| --- | ---: | ---: |
| Synchronous reload, new revision | 1.703 ms | 3.766 ms |
| Prepare, previous revision | 0.660 ms | 1.432 ms |
| Prepare, previous call, polling, commit, new revision | 2.246 ms | 2.661 ms |

This 0.25 Linux x86-64 run used a GCC-built stage zero on CPUs 2 and 3.
The worker freed the session to serve the old revision sooner. Reaching
the new revision took longer at the median, including an extra call,
worker startup, status polling and input comparisons. Tail latencies
vary with scheduling. This measures a live interpreter session with a
single client. It excludes native compilation.

## Watching the compiler source

The foreground file watcher loads even a single file through the project
resolver. Building its declaration index once per check removed repeated
linear name lookups. Both versions still checked all 1,600 functions and
returned the expected result after every edit.

On a shared Linux x86-64 host, the median time from replacing the file
to receiving the changed result fell from 3,292 ms to 704 ms (4.68×).
These are wall times including filesystem notification, full checking
and execution. Other builds were active. See the [seven paired observations
and binary hashes](watch-compiler.json). The harness drops one warmup
pair, then alternates the bound in `digit` between 48 and 49. It shuffles
the order of the two independent watchers on each round.

Build direct distributions at `450727f` and `9f3a091` using the same
LLVM and linker. The source input is identical in both revisions' runs.

```sh
git show 450727f:compiler/seed.c100 >build/watch.c100
python3 bench/watch-compiler.py /before/bin/c100 /after/bin/c100 build/watch.c100
```

### Reusing scalar bodies in an interpreted watch

Repeat the same measurement against the indexed watcher on the larger
0.101 compiler. Build the two standalone distributions from `5c591ee`
and `8c9f024` with the same LLVM 19.1.7 and GNU ld. Run this command
from a checkout with the incremental benchmark option.

```sh
git show 5c591ee:compiler/seed.c100 >build/watch.c100
python3 bench/watch-compiler.py /before/bin/c100 /after/bin/c100 build/watch.c100 --incremental --rounds 17
```

| Watch | Bodies checked per edit | Reused | Median ms | p95 ms |
| --- | ---: | ---: | ---: | ---: |
| Indexed | 1,630 | 0 | 1,190.39 | 1,733.58 |
| Indexed and incremental | 157 | 1,473 | 829.36 | 1,108.19 |

The [raw samples](watch-incremental.json) include both cold starts.
The p95 is the nearest rank, which is the maximum for 17 observations.
These paired wall times include other builds on the Linux x86-64 host.
Compare within this run. Absolute timings differ from the earlier
experiment. Each edit still reads and lexes the file, checks signatures
and effects, compares source bytes, relocates eligible VM instructions
and checks every ineligible function.
