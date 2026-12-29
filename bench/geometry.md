# Strict 3D transforms and bounds

This first floating-point workload for [issue 8](https://github.com/bherbruck/c100/issues/8)
takes a row-major 3×4 affine matrix and interleaved binary64 points. It
writes every transformed coordinate and the six extrema of the resulting
axis-aligned bounding box. [C100](geometry.c100), [C17 and C++20](geometry.c)
and [Rust](geometry.rs) process the same input and output layout.

## Run

For measurements after floating-point check reuse, see the
[paired direct library runs](fp-controls.md#sharing-a-check-with-private-helpers).
Those runs separate checked arithmetic from staging and publication.

Use a Linux x86-64 checkout, Python 3.10 or later, a standalone C100
installation with the `toolchain` command, matched LLVM `llc` and `opt`,
and GNU `ld`. Use the installed launcher in place of `bin/c100`. A
deterministic check of the standalone compiler needs no C frontend.

```sh
python3 bench/geometry.py --standalone bin/c100 --standalone-only --check --points 128
```

For the comparison, supply a reference checkout's stage-zero driver,
its adjacent runtime and Clang. The runner also looks for GCC, G++ and
rustc. Override each executable with `CC`, `CXX`, `RUSTC`, `C100_CLANG`,
`C100_LLC`, `C100_OPT` or `C100_LD` as needed. Choose an idle CPU from
the allowed affinity set. The recorded host used CPU 3.

```sh
python3 bench/geometry.py --standalone bin/c100 --stage0 build/c100 \
    --compiler-revision 81f26696f7368cd756d23212a6cd704dc3b854ed \
    --cpu 3 --output build/geometry.json
```

Set `--compiler-revision` to match the binaries in use. The runner also
hashes them and the workload sources. Omit `--stage0` if it is unavailable.
Missing comparison toolchains are listed in `unsupported`. A failed build,
unexpected trap or mismatched result fails the command and records a
failure. Use `--check` for validation alone. No timing threshold gates CI.

## Accuracy and edge cases

The strict operation order for each component is
`((a*x + b*y) + c*z) + d`, with a separate nearest-even rounding at
each multiply and add. A NaN poisons both bounds of its axis. Arithmetic
NaNs use the canonical quiet encoding. Equal extrema retain the first
value, including its zero sign. There is no relaxed arithmetic run.

[Fixtures and oracle](geometry_oracle.py) use the independent
[integer and rational IEEE model](../tools/test_numerical_profile.py).
Every input is defined by its bits, exact decimal conversion or a fixed
32-bit recurrence. Tests cover a singleton, repeated points, collinear
and planar sets, cancellation that detects accidental contraction,
opposite zeros, subnormal ties, overflow, infinities and NaN payloads.
The default timed cloud contains 4,096 points with mixed magnitudes.

Two checks apply independently.

1. Every output word must match the strict oracle bit for bit. This
   includes all points and all bounds, even in nonfinite cases. The
   harness checks the entire input and both buffer canaries. It initializes
   every destination word to a wrong value before validation. Ordinary
   standalone fast and full executables also check the edge fixtures and a
   malformed view must trap with T0003. Stage zero checks rollback on
   malformed source and destination lengths.
2. For each finite component, evaluate the real expression over the
   **stored** operands with exact fractions, without intermediate rounding.
   Let `S = |a*x| + |b*y| + |c*z| + |d|`, `u = 2^-53` and
   `η = 2^-1074`. Require `|error| <= 8*u*S + 6*η`. At most four
   roundings affect each term, so `(1+u)^4 - 1 < 8*u`. The six operations
   each contribute at most an additional half-subnormal spacing for
   gradual underflow, with room for subsequent rounding. Min and max
   cannot increase the largest absolute coordinate error, so each
   wholly finite axis uses its largest coordinate budget for its bounds.
   The report counts the real comparisons and records maximum absolute
   error and maximum fraction of the budget. Nonfinite results still
   require exact IEEE encodings.

## What the timings include

All variants pass full validation before timed trials. Every fresh build
is also revalidated outside its measured interval. The JSON retains the
actual shuffled order, negative-numbered warmups, raw nanoseconds, flags,
hardware, compiler hashes and source revision. Medians exclude warmups.

* **Fresh build** starts after writing the source in a new directory.
  It measures compiler launch through shared object creation. Standalone
  times include the test adapter and LLVM pipeline. The OS file cache is
  warm. The library byte count includes runtime code and debug sections.
* **Edit to diagnostics** opens the C100 module in a fresh LSP session
  before starting the clock. It changes the minimum input length from 15
  to 18 and stops on diagnostics. Each trial records the server's own
  reuse counters. Neither server incrementally relinks the timed library
  here. No equivalent native edit path is claimed for the other languages.
* **Startup** measures library loading and the first cloud call in a new
  process. Python startup, buffer preparation and output validation are
  outside the interval. Loading and first-call times are also separate.
* **Steady state** measures batches of 32 calls on the same resident
  buffers. This includes Python's foreign call overhead in every variant.
  The report records wall and calling-thread CPU nanoseconds per batch.
  Divide a batch time by 32 for one cloud or by 131,072 for one point at
  default settings.

Standalone fast uses checked LLVM and `llc -O=2`. Full adds
`opt -passes=default<O2>`. The standalone public export profile at
the measured revision lacks slice arguments. As in [direct.py](direct.py),
a test-only LLVM wrapper constructs two slice descriptors over aligned,
initialized, disjoint arrays, sets depth to zero and calls the unique
checked body. The original module, checks, FP environment guards and
arithmetic stay intact. A private empty main enables executable IR
emission. The wrapper does no transformation, staging or rollback.
It is only suitable for trusted test buffers. A separate native worker
isolates the reporter from process-ending traps.

Stage zero uses its public `--c-api --opt 2` slice export. This includes
range checks, private copy-in and commit on success, so it measures a
different boundary. C17 and C++20 compile the same implementation with
`-O3 -fno-fast-math -ffp-contract=off`. Rust uses optimized slices and
ordinary strict operations. These references rely on the caller for valid
buffers and the default floating-point environment. None imports a C100
kernel or supplies missing functionality to C100.

## Recorded run

[Raw results](geometry-results.json) use workload `2a92cc6` and C100
`81f2669` on an Intel Xeon Platinum 8573C under Linux x86-64. The runner
and children were pinned to CPU 3. Other checks used different CPUs on
the same host. LLVM and Clang were 19.1.7, GCC and G++ 14.2.0, rustc
1.85.1. Each phase discarded two warmups per variant. The table shows
median wall times across three fresh builds, seven loads and 21
steady-state batches. The last two columns divide each batch time by
131,072 points. P95 uses the twentieth ordered batch of 21.

| Variant | Build (ms) | Load + first cloud (µs) | Median ns/point | P95 ns/point |
| --- | ---: | ---: | ---: | ---: |
| C100 fast | 48.72 | 473.23 | 83.10 | 96.98 |
| C100 full O2 | 76.29 | 314.29 | 42.06 | 58.43 |
| C100 stage-zero public API | 152.44 | 4,324.44 | 934.36 | 1,057.35 |
| C17 | 57.48 | 168.38 | 4.14 | 4.77 |
| C++20 | 80.40 | 141.68 | 4.11 | 6.57 |
| Rust | 229.64 | 412.90 | 4.94 | 8.17 |

The separate seven edit trials had medians of 1.140 ms for the standalone
server and 0.761 ms for stage zero. The edited body was the only function.

All six variants matched all 12,435 output words. Of these, 12,407 also
had a finite real comparison. On the timed cloud, maximum absolute error
was 3.7761×10⁻⁶ and the largest fraction of the stated budget was 0.373.
Absolute errors depend on scale. The cancellation fixture includes
operands of magnitude 10¹⁰⁰ and reached 2.78×10⁸³ absolute error while
using at most 0.125 of its budget. Subtracting nearly equal large terms
can also erase a small residual entirely.

Full O2 took 10.16 times the C17 steady-state time. Inspecting its LLVM
and assembly shows ten floating environment checks per coordinate for
ordinary finite points after the first. Three multiplies, three additions
and four comparisons each read MXCSR and the x87 control word. These
checks and the bounds branches warrant separate investigation. The
timings do not isolate their individual costs. This measurement covers
point transforms and boxes only. Triangle normals and mesh processing
remain separate workloads.

## Interpreting the floating-point checks

A reached operation must still report T0014 at its own source location
if the floating-point controls are unsupported. Moving a trap to entry
could penalize a skipped branch or mask an earlier bounds trap.
The current checks observe the control state. They cannot make a read
and the following arithmetic instruction atomic. LLVM can schedule
several control reads ahead of the arithmetic. Embedding callers must
keep the controls stable, including across signal handling. No checks
were removed for this benchmark.
