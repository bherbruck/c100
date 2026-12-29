# Checked UTF-8 scanning and JSON parsing

These [issue 8](https://github.com/bherbruck/c100/issues/8) workloads compare
[C100](text.c100), [C17 and C++20](text.c) and [Rust](text.rs) on identical
inputs through borrowed-view calls. The C100 implementation imports the
actual [UTF-8](../std/utf8.c100) and [JSON](../std/json.c100) modules. The
standalone compiler builds both shared libraries with LLVM and GNU ld.
The C100 path has no C implementation of either kernel.

## Reproduce

On Linux x86-64, use Python 3.10+, an installed standalone compiler and
matching LLVM llc and opt. This deterministic check exercises codegen-only
and full O2, requires no C frontend and writes no timing report.

```sh
python3 bench/text.py --standalone bin/c100 --standalone-only --check
```

Use a matching checkout with a stage-zero compiler and Clang, GCC,
G++, Rust and glibc to run the comparison. Measurements also use the
system strace utility with permission to trace a child process. Choose an
available CPU. The reference run used logical CPU 2. Supply the actual
compiler source revisions when recording a run.

```sh
python3 bench/text.py --standalone bin/c100 --stage0 build/c100 --check
python3 bench/text.py --standalone bin/c100 --stage0 build/c100 --cpu 2 \
  --standalone-revision "$STANDALONE_COMMIT" --stage0-revision "$BOOTSTRAP_COMMIT" \
  --output text-results.json
```

Override tool locations with `C100_LLC`, `C100_LD`, `C100_OPT`,
`C100_CLANG`, `CC`, `CXX`, `C100_RUSTC` (or `RUSTC`) and `STRACE`.
The runner explicitly sets `C100_OPT=off` for fast and selects the supplied
opt path for full O2. Both build with `--c-api --opt 2`. It checks
`toolchain` to prevent mislabeled pipelines. Stage zero uses its own
Clang-based `--c-api --opt 2` build. The controls use GCC and G++ at O3
on one portable implementation and Rust at opt-level 3 with panic abort.
Omit `--stage0` when unavailable. A requested tool or variant failing is
a run failure. A timing run writes partial results and the error.

## Work and verification

- **UTF-8** scans 34,194 bytes of mixed ASCII and multibyte text, including
  NUL, combining sequences and U+10FFFF. Each call writes all 22,930
  Unicode scalars as u32 words. C100 calls `utf8.decode` repeatedly. Invalid
  test inputs return the valid prefix followed by U+110000. Python's
  strict decoder supplies the independent expected values and error offsets.
- **JSON** processes 40,424 bytes of newline-delimited JSON. Each call
  validates 160 objects, 160 arrays and 20 malformed documents. C100
  uses `json.validate`, checking the entire document and reporting one
  root kind per line or zero for invalid syntax. This measures bounded
  structural parsing without materializing a tree or converting numbers.
  The controls use handwritten recursive descent. Rust uses its standard
  UTF-8 validator before iterating characters or parsing each line. The
  oracle uses Python's JSON parser with nonfinite literals rejected, a
  64-container depth limit and strict Unicode scalar checks.
- **Edge cases** exercise 16 UTF-8 inputs and 40 JSON documents, including
  overlong, surrogate, truncated and out-of-range encodings, malformed
  escapes and numbers, all root kinds, trailing tokens and depth 64/65.
  ctypes compares all output words, input bytes, guards and statuses for
  each library before timing and again for each fresh build.
- **Touch** calls a C100 export with the same input and output lengths,
  changing just the first output word. It estimates export and staging
  overhead separately for each workload. It is a diagnostic probe.
  No time is subtracted from the reported workload totals.

## Measurement boundaries

The [runner](text.py) records three randomized rounds of fresh shared
library builds into new directories with filesystem caches left warm.
Each of 11 subsequent rounds shuffles every language and workload pair
using seed 80208. Each sample starts a new [measurement host](text-host.c)
pinned to the same CPU. Startup runs from Python launching the process
through dynamic loading and symbol lookup, before opening the fixture.
The host checks two untimed warmups, poisons output, then times 16 calls
with the same hot buffers. It verifies all bytes after each batch.
The raw elapsed and thread CPU fields cover the whole batch.
The host performs no parsing, validation or allocation inside that loop
apart from the call itself. Export guards and staging are included.
C, C++ and Rust consume caller buffers directly.

Peak RSS uses Linux `VmHWM` per host, including mapped code, the loader,
inputs and verification buffers. Kernel RSS accounting can be coarse
for short processes. A separate instrumented run counts glibc
malloc, calloc, realloc and non-null free calls in one warm export.
It also records direct mmap, munmap and brk activity from a marked
strace interval. These counters are separate because the allocator
can itself map pages. They exclude startup, stack storage, and private
allocators that bypass the observed interfaces. Requested bytes
are cumulative. The ordinary timing host has no allocation hooks.

## Recorded run

[Raw samples](text-results.json) include the trial order, flags, tool
versions, revisions, binary and fixture digests, and both project reports.
This run used C100 0.132, LLVM 19.1.7, GCC 14.2 and Rust 1.85.1 on a
shared Xeon Platinum 8573C. Other builds ran concurrently. Affinity
limited migration but did not prevent contention. Compare median
thread CPU time for computational cost. The wall times include substantial
descheduling and should be repeated on an idle machine.

| Variant | UTF-8 CPU µs | UTF-8 wall µs | CPU / C | JSON CPU µs | JSON wall µs | CPU / C |
|---|---:|---:|---:|---:|---:|---:|
| C17 | 52.08 | 90.63 | 1.00× | 103.17 | 257.04 | 1.00× |
| C++20 | 51.84 | 88.45 | 1.00× | 111.38 | 365.22 | 1.08× |
| Rust | 89.59 | 103.19 | 1.72× | 111.38 | 364.71 | 1.08× |
| C100 fast | 575.43 | 1,469.84 | 11.05× | 731.64 | 1,510.12 | 7.09× |
| C100 full | 342.80 | 769.20 | 6.58× | 348.62 | 669.38 | 3.38× |
| Stage zero | 8,871.26 | 21,664.76 | 170.35× | 15,654.48 | 35,687.48 | 151.74× |

The table below gives median wall time for builds and startup. Startup
pools the two text workloads, excluding touch. Peak RSS is the maximum
observed per workload across its 11 hosts. Library sizes include
toolchain-specific metadata and runtime code.

| Variant | Build ms | Startup ms | Library bytes | UTF-8 peak KiB | JSON peak KiB |
|---|---:|---:|---:|---:|---:|
| C17 | 592.2 | 1.73 | 19,296 | 924 | 764 |
| C++20 | 511.6 | 1.92 | 15,168 | 920 | 760 |
| Rust | 1,321.9 | 2.10 | 11,335,384 | 1,168 | 1,004 |
| C100 fast | 1,149.1 | 1.86 | 39,936 | 1,024 | 776 |
| C100 full | 1,502.0 | 1.92 | 22,000 | 1,024 | 764 |
| Stage zero | 4,012.8 | 1.80 | 247,336 | 1,564 | 1,284 |

Neither standalone path met the 2× C goal. Each made zero observed
heap calls and one anonymous mapping per call, releasing it on return.
The 456,992 UTF-8 and 326,112 JSON bytes match eight staged bytes per
view element. C17, C++20 and Rust made zero observed heap or mapping
calls. Full O2 touch took 83.96 µs CPU for UTF-8 and 22.72 µs for JSON,
about 24% and 7% of the respective full calls. Staging is particularly
expensive for the wide decoded output. The gap also warrants profiling
the checked decode and token loops and their tagged returns. Preserving
trap rollback and validation is essential in any staging optimization.

Stage zero made 41,365 UTF-8 and 57,664 JSON heap calls with matching
free counts, requesting 61,598,800 and 38,031,192 cumulative bytes.
Touch alone made three heap calls per workload. The reference
[runtime](../runtime/trap.c) reserves frame blocks with calloc, so
source-level restrictions on heap effects do not eliminate this cost.

### Edit to first checked result

A separate interpreted `bench --project` run turns the same source into
a project entry, adds a scalar call classifying the JSON string `"A"`
and alternates the string kind result between 3 and 8. Both engines
reported the expected two results. This measures incremental checking
through execution, independent of shared-library build or launch.

| Engine | p50 ms | p95 ms | Functions checked | Semantic / IR / proof reuses |
|---|---:|---:|---:|---:|
| Standalone VM | 28.300 | 48.823 | 539 | 0 / 0 / 0 |
| Stage zero | 2.255 | 5.935 | 11 | 528 / 528 / 473 |

Across 11 timed edits, standalone checked all 49 functions on each
edit. Hosted checked one per edit. This imported program exposes a
reuse gap even when only the local classifier changes. The C, C++ and
Rust controls have no corresponding incremental session here. The
runner records fresh builds for those compilers.

## Standard library changes

The [paired runner](text-stdlib.py) tests just the two C100 standard
modules with the same installed compiler, ABI, caller and inputs before
and after the change. Use a Git checkout containing the original library
at `e04863d`, a matching LLVM opt in `C100_OPT`, and a compiler for the
measurement host. The runner works in a temporary copy of the installed
bin and std directories, leaving the installed files unchanged.

```sh
python3 bench/text-stdlib.py --standalone bin/c100 --baseline e04863d \
  --candidate 266996b --cpu 2 --output text-stdlib.json
```

The UTF-8 decoder checks each continuation byte as soon as it becomes
available. This preserves the first error and avoids constructing an
intermediate tagged result for each byte. The separate validation routine
counts ASCII runs directly, retaining the number of continuation bytes
seen so far. The JSON structural parser advances over punctuation with a
known width and kind. The public tokenizer and parser share the same six
punctuation mappings. The parser still checks forward progress, bounds,
nesting and token order on each iteration.

Both checked libraries run the original UTF-8 and JSON workloads.
A separate exported wrapper measures `utf8.validate` on the same mixed
text and an equal-length ASCII buffer. Compact and spaced JSON controls
use 1,024 copies of the same nested value with and without whitespace.
Each compiler mode verifies all outputs against the original oracles
before timing. Each of 15 randomized rounds pairs the two libraries in
random order, using two warmups and 16 calls per sample. The
[raw results](text-stdlib.json) record the order within each pair and
thread CPU nanoseconds per batch. No timings from the earlier run are
used in this comparison.

Median thread CPU µs per exported call, standalone 0.133 on CPU 2
of the same shared Xeon host. The percentages compare medians within
a compiler mode. The controls are different inputs, so compare each
row only to its own baseline.

| Workload | Fast before | Fast after | CPU saved | Full O2 before | Full O2 after | CPU saved |
|---|---:|---:|---:|---:|---:|---:|
| UTF-8 scalar output | 566.48 | 508.04 | 10.3% | 316.56 | 257.84 | 18.6% |
| UTF-8 mixed count | 560.99 | 302.42 | 46.1% | 259.42 | 137.95 | 46.8% |
| UTF-8 ASCII count | 562.81 | 130.58 | 76.8% | 269.84 | 53.33 | 80.2% |
| JSON documents | 738.28 | 616.28 | 16.5% | 336.69 | 304.07 | 9.7% |
| Compact JSON | 577.96 | 398.82 | 31.0% | 252.63 | 194.95 | 22.8% |
| Spaced JSON | 677.33 | 552.56 | 18.4% | 291.55 | 242.72 | 16.7% |

The [first experiment](text-stdlib-punctuation.json) used
`--candidate 8675969`. It improved compact input but increased CPU on
spaced JSON by 8.6% fast and 19.7% full. A space before a delimiter
sent the parser back through token construction. The final version
skips leading and interior whitespace directly. After the root closes,
the tokenizer checks for trailing errors without extending the value's
span. Both compilers proved all 440 obligations and 46 termination
checks in a probe importing the two modules with a terminating main.
The paired benchmark isolates library changes. A fresh cross-language
run is required to assess the 2× goal on another host or release.
