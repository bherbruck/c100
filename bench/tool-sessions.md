# Editing a C100 language server through named compiler sessions

A tool author changes the handling of an escaped slash in the
[language server](../tools/lsp.c100). How quickly can a second client
see a diagnostic or call the corrected function? The
[benchmark and regression test](tool_sessions.py) uses a private copy of
the installed C100 source and its real standard library imports. Each
request starts a new `c100 client` process. A warm server keeps its
compiler state and a function handle across edits.

## Results

On this host, keeping the server warm reduced median time to the first
correct answer from 20.7 to 16.7 ms in the interpreter and from 281.9 to
73.3 ms with native publication. The native compiler emitted one of 81
functions per repair. Peak server memory rose by about 3.3 MiB in both
engines.

Each cell with two times shows median / nearest-rank p95 over 40 cycles
after four warmups per mode.

| Engine | Session | Diagnostic ms | Publish ms | Answer ms | Syntax | Semantic | Checked | IR | Proof | Emitted | Peak KiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| interpreter | cold | 4.829 / 5.127 | 15.809 / 17.188 | 20.695 / 21.852 | 0 | 0 | 81 | 0 | 0 | — | 6288 |
| interpreter | warm | 2.997 / 4.085 | 14.190 / 15.646 | 16.716 / 18.334 | 137 | 34 | 47 | 80 | 13 | — | 9600 |
| native | cold | 5.226 / 7.151 | 276.297 / 506.804 | 281.898 / 513.853 | 0 | 0 | 81 | 0 | 0 | 81 | 6640 |
| native | warm | 3.150 / 4.287 | 70.685 / 114.272 | 73.265 / 117.471 | 137 | 34 | 47 | 80 | 13 | 1 | 10060 |

The reuse columns show minima for parsed declarations, skipped semantic
checks, copied IR bodies and reused proof results. Checked and emitted
counts are maxima. These counters come from successful publications.
A rejection reports counters for the active revision. Warm native repairs
kept two images, the initial full image and one replacement.

Peak KiB is the maximum Linux `VmHWM` sampled from each successful server
after its first correct answer to a repair. This covers earlier activity
including warmups on a persistent server. Client processes, Python and
separate compiler and linker processes are outside that memory figure.

## Run or test

From a source checkout on Linux x86-64, build stage zero and select an
allowed logical CPU. The default CPU is the lowest one in the affinity set.

```sh
sh bootstrap/stage0.sh
python3 bench/tool_sessions.py --cpu 2 --warmup 4 --samples 40 --json build/tool-sessions.json
```

For a quick regression test of both engines and both directions of the edit,
run `python3 bench/tool_sessions.py --warmup 0 --samples 2`. Add
`--interpreter-only` to run without Clang. A wrong diagnostic, reply, revision,
handle, rollback or reuse check fails the run. There is no timing threshold.
The optional JSON contains every timed sample, counters, answers, expected
diagnostics, host information and the source hash.

Use `--compiler /path/to/installation/build/c100` to test an extracted
distribution with its own `tools/lsp.c100`, standard library and runtime.
The runner never writes to those files. Python supervises the C100
processes, saves edits, checks replies and records times. The measured
computation is the C100 function `simple_escape` used by `cache_text`.
The benchmark omits LSP transport, host I/O and rebuilding a compiler
executable. See the [editor measurements](editor-results.md) for LSP traffic.

## Checks and timing boundaries

1. Clean `c100 eval lsp.c100 simple_escape 47` calls must return 47 for
   the original code and −1 after removing `|| c == 47`. The latter tells
   the fast path to fall back to the normal decoder. A clean
   `c100 check lsp.c100 --json` must diagnose comparing the byte with
   `true` or `false`. The benchmark checks the full E0400 diagnostic,
   including the alternating four- and five-byte spans.
2. Start a warm `c100 serve lsp.c100 --session NAME`, adding `--native`
   for the second engine. Save the result of `c100 client NAME handle
   simple_escape` once. Every subsequent call uses that same handle.
3. Each cycle saves a broken edit followed by a repair that changes
   the answer. Each save starts a new wall clock just before writing
   a temporary sibling and replacing the source by rename. The warm
   server receives `c100 client NAME reload REVISION`. The cold comparison
   starts a fresh named server for each save. Filesystem caches stay warm.
   Cold and warm order switches every two cycles to balance both repairs.
4. Diagnostic time ends when the rejection JSON is decoded. The warm
   server must retain the previous status and the old answer. The broken
   cold server must exit 1 with revision zero. Both must report the same
   diagnostic as the clean check.
5. On a repair, publication time ends at the decoded success reply.
   Answer time runs from the same save through
   `c100 client NAME call HANDLE 47`, including a handle lookup for
   each new cold server. The warm server must advance exactly one
   revision. Native times include code generation, linking and loading.
6. Outside the timer, save the previous valid implementation and try to
   publish it using the now stale revision. Require `stale revision`,
   identical status and handle, the repaired answer and a successful
   control call for byte 110 returning 10. Stop each accepted server
   through a separate client.

Recorded on a shared Intel Xeon Platinum 8573C, logical CPU 2, Linux
6.18.64 x86-64, C100 0.25.2 stage zero built with GCC 14.2.0 `-O2 -g`,
Clang 19.1.7 `-O0` for native sessions and Python 3.12.14. Tail latencies
include process startup and host scheduling noise.

## Which checks remain after a repair?

The [0.26 baseline](https://github.com/bherbruck/c100/commit/43eda0b)
rechecked 47 functions on each repair. The edit changes one function.
In the other 46 functions, the first unsupported signature component
was a result type in 29 cases, a slice in 15 and an option in two.
Supporting read-only slice parameters, length and indexing alone would
have made just three additional bodies eligible.

The [revised checker](https://github.com/bherbruck/c100/commit/1c51556)
rebinds the tagged values and restores each match arm in its own
scope. It recomputes loan analysis for functions that use slices.
It also checks the complete dependency chain before accepting a
[previous symbolic proof](../docs/verification.md#incremental-mandatory-checks).
The [combined driver](https://github.com/bherbruck/c100/commit/4b08e39)
includes the [parser and arena changes](bench.md#reusing-syntax-and-cleared-storage).

The following in-memory benchmark uses the same slash edit with one space
as the replacement. Each of 240 samples per compiler includes the first
interpreted answer. Time starts inside the running process. Saving files,
starting clients, generating native code and retiring the previous
snapshot are outside this timer. The protocol benchmark above measures
the end-to-end path.

| Driver | p50 ms | p95 ms | Type checks reused | Rechecked | IR reused | Symbolic proofs reused | Peak KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 43eda0b | 12.577 | 18.036 | 34 | 47 | 80 | 13 | 11,556 |
| 1c51556 | 3.304 | 4.544 | 80 | 1 | 80 | 47 | 11,580 |
| 4b08e39 | 2.161 | 2.984 | 80 | 1 | 80 | 47 | 11,708 |

The [raw runs](tool-rechecks.json) cover all six driver orders once,
with five untimed warmups before each 40-sample block. Each timed edit
must produce the same result as the corresponding independent cold
execution. Select ranks 120 and 228 from each driver's 240 sorted
microsecond samples. Peak resident memory is the largest value in the
six runs. This was a shared Linux x86-64 host with GCC 14.2.0 on logical
CPU 2. Individual run medians vary with host load.

To reproduce, build each revision in its own checkout with
`sh bootstrap/stage0.sh --release`. Use the same source and standard library
for each driver. Run this from the repository root with the directory
containing the three checkouts as argument 1.

```sh
set -eu
for order in 'baseline replay combined' 'replay combined baseline' \
             'combined baseline replay' 'combined replay baseline' \
             'baseline combined replay' 'replay baseline combined'
do
    for name in $order
    do
        taskset -c 2 "$1/$name/build/c100" bench tools/lsp.c100 \
            --replace ' || c == 47' ' ' --warmup 5 --samples 40 --call simple_escape 47
    done
done
```

Use directory names `baseline`, `replay` and `combined` in table order.
The [functional tests](../tools/test_bench.py) assert the expected reuse
and the [invalidation tests](../tools/test_semantic_cache.py) compare
diagnostics with fresh builds. Machine timings stay outside the CI gates.
