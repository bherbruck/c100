# Arena churn and growing collections

[Issue 8](https://github.com/bherbruck/c100/issues/8) asks how allocation
costs compare across languages. [C100](alloc.c100), [C17 and C++20](alloc.c)
and [Rust](alloc.rs) run as ordinary executables. The same C100 source
builds on the standalone compiler and stage zero. It uses an async stdin
entry and performs the work in synchronous functions. This keeps the
standalone executable independent of a C frontend and foreign allocators.

## Reproduce

Use Linux x86-64, Python 3.10+, the installed standalone launcher, matched
LLVM `llc` and `opt`, and GNU `ld`. The first command needs only this
toolchain. The second includes the C99 bootstrap driver and controls.
`--audit` additionally requires `strace` with permission to trace a child.

```sh
cli=build/c100-ir-linux-x86_64/bin/c100
python3 bench/alloc.py --standalone "$cli" --standalone-only --check
python3 bench/alloc.py --standalone "$cli" --stage0 build/c100 --check --audit
```

For a timing run, choose one available CPU, enable Linux scheduler
accounting and allow the parent to read its children's `/proc` entries.
Set the two revisions to the commits behind the supplied compilers.

```sh
python3 bench/alloc.py --standalone "$cli" --stage0 build/c100 \
    --compiler-revision "$STANDALONE_REV" --stage0-revision "$BOOTSTRAP_REV" \
    --cpu 3 --audit --output build/alloc.json
```

Use `C100_LLC`, `C100_OPT`, `C100_LD`, `C100_CLANG`, `CC`, `CXX` and
`C100_RUSTC` (or `RUSTC`) to override tool locations. The default controls
are GCC and G++ at O3 and Rust at opt-level 3 with panic abort. C100
fast uses LLVM code generation at O2. Full adds `default<O2>` first.
The runner checks both pipeline reports. Missing controls appear under
`unsupported`. Build failures, unexpected exits, mismatched data and
failed trace checks make the run fail. The JSON retains the failure.

## Work and validation

Each round produces 1–64 integer values from the current seed. The
recurrence uses the previous value and the element index. A digest over
all elements in order feeds the next round's seed. The two workloads
compute the same sequence with different storage lifetimes.

* **Arena churn** creates two two-word records in a fresh lexical arena
  for each element. Both are live until the end of the iteration. The
  standalone compiler uses local storage for these records. Stage zero
  obtains blocks from its checked region runtime. The C, C++ and Rust
  controls use block-scoped records. Optimizers may eliminate storage.
* **Collection growth** starts with four zeroed words. Appending past
  capacity allocates a double-sized page, copies all previous elements
  and releases the previous page. After exporting all elements, the
  workload releases the last page. C100 uses typed owners, C uses
  `calloc`, C++ uses value-initialized `new[]` and Rust uses `Vec`.
  C100 owners have a static payload type, so the possible capacities
  are explicit in the source. This measures bounded dynamic growth
  through 64 elements. It does not measure an unbounded container.

The [runner](alloc.py) independently computes the sequence without
pages and derives allocation counts and bytes from the lengths. A
batch request has four bytes containing workload, seed and a little-endian
16-bit round count. The program computes the entire batch before it
reads the verification packet. That packet checks all 64 final entries,
including 255 for unused positions, then five little-endian 32-bit
fields holding the digest, allocation and release counts, total requested
bytes and peak live payload bytes. Every timed batch undergoes this
comparison after timing. Intermediate rounds feed the digest. An
independent single-round test for each length verifies its complete
contents. Each build also checks two multiround requests per workload,
nine corrupted responses and five invalid or truncated messages.

Counters describe source-level payloads. They include both pages while
copying and exclude allocator metadata, runtime frames, unused address
space and alignment. The separate untimed audit traces every standalone
`mmap` and `munmap` over lengths 1–64 and checks ordering, exact sizes
and address pairing. Current compilers use [private owner slots](../docs/seed-native.md#owned-values-and-loans)
and must make no owner mapping calls for either workload. A second
untimed build holds eight additional owners through each request. This
forces all collection allocations down the mapping path, validates
the full workload and checks that an injected allocation failure raises
`T0007` at the unchanged first collection allocation. The workload
counters exclude the eight test owners. To audit a compiler from before
the slot optimization, add `--legacy-mappings` to `--audit`. This
requires every collection allocation to have its own matching mapping
and release in the original program. The audit does not trace malloc
calls in the other runtimes. Process `VmHWM` is the kernel's resident high-water
mark in KiB. It includes runtime, loader, code, stack and verification
costs from process start. Linux RSS accounting can miss transient pages.
Each variant and workload uses its own persistent process.

## Timing boundaries

Before timing, every variant passes the complete validation. The raw
JSON stores the shuffled order, input seeds, warmups as negative cycles,
commands, hardware, source hashes and compiler identities.

* Fresh build starts with the source copied into a new directory and ends
  when the executable is published. File caches are warm. The runner
  revalidates every new binary outside the interval.
* Edit latency measures an incremental LSP change of the seed adjustment
  from 17 to 19 through the diagnostic reply. The document is open before
  the timer starts. Both C100 servers supply their own reuse statistics.
  This phase excludes linking and execution. The harness has no equivalent
  editor measurement for the control languages.
* Startup runs from process creation to the first blocking stdin read
  or poll, including parent-side observation. No request has been sent.
* Steady work runs from sending a four-byte command to the next blocking
  read with an empty pipe. The runner checks the process state and syscall
  before sending the expected output. The batch includes command handling
  and workload counters. It excludes the output comparison, startup and
  shutdown. Wall time includes scheduling and observation costs. The
  primary metric uses child CPU nanoseconds from `/proc/PID/schedstat`,
  divided by the round count. P95 uses the nearest rank.

## Recorded results

[Raw trials](alloc-results.json) used standalone source `884d09e`, stage
zero `553c05d` and workload source `d5d0303`. The host was Linux x86-64,
a Xeon Platinum 8573C, LLVM 19.1.7, GCC 14.2 and Rust 1.85.1. The runner
pinned all children to CPU 3 and shuffled the order with seed 20808.
After two warmups per phase, it measured three fresh builds, seven edits,
seven startups and 21 batches of 1,024 rounds. Fresh executables for
each variant had identical hashes across builds. The shared cgroup
recorded throttling during 463 periods across the run. Wall times on
this host are particularly noisy. Rerun on an idle core before drawing
conclusions about small differences.

Build and startup columns show median wall milliseconds. The two work
columns give median / P95 child CPU nanoseconds per round. Memory shows
the highest observed process `VmHWM` in KiB for arena / collection.

| Compiler | Build ms | Startup ms | Arena ns | Collection ns | Peak KiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| C100 fast | 541.73 | 0.628 | 905.7 / 951.3 | 23,390.7 / 25,862.9 | 40 / 44 |
| C100 full O2 | 949.59 | 3.528 | 445.2 / 496.9 | 22,346.9 / 24,836.7 | 36 / 36 |
| C100 stage zero | 783.53 | 4.628 | 4,750.4 / 5,209.0 | 2,101.3 / 2,374.6 | 596 / 608 |
| C17 | 305.91 | 4.985 | 295.2 / 350.6 | 478.8 / 598.0 | 588 / 596 |
| C++20 | 493.36 | 6.902 | 263.2 / 313.4 | 520.4 / 635.9 | 1,600 / 1,608 |
| Rust | 903.33 | 4.401 | 361.8 / 408.2 | 453.2 / 563.6 | 1,088 / 1,120 |

Median edit-to-diagnostics time was 4.76 ms standalone and 2.91 ms
for stage zero. Each variant processed 700,739 elements per workload
after warmups. Arena churn requested 1,401,478 logical allocations
totaling 22,423,648 bytes and peaked at 32 live bytes. Collection
growth requested 87,454 allocations totaling 14,058,048 bytes and
peaked at 768 live bytes. Both released every payload.

Full O2 used **1.51×** C17's median CPU time for arena churn and
**46.68×** for collection growth. The separate audit gives a concrete
optimization target. Across 64 requests per standalone build, arena
churn needed no owner mappings. Collection growth made 260 successful
owner mappings and 260 matching releases, even though each request was
only 32–512 bytes. Each process also mapped one 8,527,872-byte virtual
task stack and released it on exit. This experiment does not isolate
the cost of mapping from copying, guards or allocator policy.

## Bounded owner storage

The [before run](alloc-before-pool.json) used standalone and stage zero
from `e04863d`. The [after run](alloc-pool.json) used the same bootstrap,
launcher and tools with the direct compiler and packed policy source
from `8f5edf6`. To compare them, use the timing command above with
the same runner for both builds and add `--legacy-mappings` only for
the before run. Both runs used CPU 3, seed 20808 and the same trial
counts and flags as the earlier measurements. The runs were consecutive.
Within each, the tool shuffled variants identically. The work phases
matched on every input, expected output, allocation count and byte
count, including warmups. All fresh builds within a variant produced
identical executable hashes. File bytes include the entire executable.
The zero-initialized storage contributes to memory size separately.

| Variant | File bytes | Build ms | Startup ms | Arena ns | Collection ns | Peak KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Fast, before | 32,360 | 687.61 | 1.276 | 873.3 / 1,055.2 | 22,041.0 / 23,006.1 | 44 / 40 |
| Fast, after | 32,760 | 733.73 | 3.924 | 891.6 / 963.7 | 1,095.7 / 1,446.1 | 40 / 52 |
| Full O2, before | 18,992 | 967.71 | 6.081 | 445.8 / 486.5 | 21,333.8 / 23,513.3 | 36 / 36 |
| Full O2, after | 23,232 | 901.70 | 6.569 | 444.1 / 558.1 | 515.4 / 597.7 | 40 / 48 |
| C17, before | 16,232 | 314.57 | 6.025 | 265.3 / 388.1 | 477.5 / 532.0 | 584 / 596 |
| C17, after | 16,232 | 369.24 | 3.988 | 273.8 / 325.8 | 472.4 / 518.8 | 588 / 592 |
| C++20, before | 16,368 | 480.71 | 7.003 | 270.2 / 306.6 | 505.4 / 544.0 | 1,596 / 1,608 |
| C++20, after | 16,368 | 508.84 | 7.621 | 296.6 / 323.7 | 498.9 / 552.1 | 1,596 / 1,604 |
| Rust, before | 500,336 | 1,429.14 | 7.202 | 348.7 / 370.4 | 441.9 / 478.5 | 1,092 / 1,092 |
| Rust, after | 500,336 | 1,019.87 | 2.371 | 337.9 / 384.2 | 437.9 / 525.5 | 1,088 / 1,092 |
| Stage zero, before | 89,592 | 932.12 | 4.734 | 4,537.2 / 4,828.9 | 2,064.5 / 2,304.6 | 596 / 608 |
| Stage zero, after | 89,592 | 715.31 | 8.021 | 4,538.6 / 5,031.7 | 1,907.1 / 2,054.7 | 592 / 608 |

For growth, median CPU time fell **41.39×** with full O2 and **20.12×**
with fast code generation. Full O2 used **1.09×** C17's time for
growth and **1.62×** for arena churn. Fast still used **2.32×** and
**3.26×** respectively. The unchanged C17, C++20, Rust and stage-zero
binaries had identical hashes across the two runs. The shared cgroup
recorded 592 throttled periods before and 540 after. Treat wall times
as observations under contention.

Both standalone pipelines eliminated all 260 owner mappings and 260
releases from the growth audit. Both still performed the paired root
stack operations. Keeping all eight slots occupied restored the exact
old owner mapping trace by size and order and the failure at
`[2073,2089)`. Small allocations still require slot arbitration,
initialization, checks and clearing. The full O2 executable grew by
4,240 bytes. The bank reserves 4,096 bytes plus 64 bytes of state,
before alignment. Peak growth process memory rose by 12 KiB in both
standalone builds. This trial measures at most two concurrent live
payloads, each at most 512 bytes. Larger requests and sustained slot
exhaustion still pay the mapping cost. No throughput result here covers
simultaneous callers.
