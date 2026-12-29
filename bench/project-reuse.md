# Editing the root of a standalone project

On a 131-function scalar project, both standalone engines checked one
body and reused the other 130 on every measured edit. Before this change
both checked all 131. Native code generation emitted one body in both
builds. The improvement measured here concerns semantic checking and
checked instructions.

## Results

All times are milliseconds. Each pair shows before → after. Median and
nearest-rank p95 pool edit-to-first-result wall times from both runs of
each compiler. CPU is the mean user plus system time of an entire CLI
command and its children, including cold calls, warmup and validation.
VM commands measured 19 edits each and native commands measured five.

| Project | Engine | Edits per build | Checked per edit | Median | p95 | CPU per command |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| examples/project | VM | 38 | 3 → 1 | 22.710 → 19.215 | 54.518 → 55.805 | 49.934 → 47.779 |
| examples/project | Native | 10 | 3 → 1 | 422.155 → 361.979 | 896.418 → 747.759 | 365.084 → 351.738 |
| Transitive | VM | 38 | 131 → 1 | 140.200 → 90.273 | 203.273 → 165.831 | 312.522 → 259.936 |
| Transitive | Native | 10 | 131 → 1 | 570.037 → 488.205 | 799.959 → 727.931 | 765.975 → 720.989 |

For the transitive VM case the average body phase fell from 68.116 to
21.687 ms per edit, including relocation of the reused instructions.
Planning rose from 0.004 to 2.333 ms. The declarations phase, which
includes reading imports, took 40.444 ms after the change and was the
largest remaining phase. Native body checking fell from 70.543 to
23.679 ms, while the native phase still averaged 390.599 ms.

This was a shared Linux x86-64 machine with a four-CPU quota, concurrent
builds, no CPU pinning and unoptimized compilers. Scheduling and external
tool costs vary substantially. The small project's VM p95 rose slightly
and the native sample count is small. The exact work counts are stronger
evidence than the wall-time differences. These figures do not estimate
optimized release performance.

## Workloads and reproduction

[Raw reports](project-reuse.json) include compiler binary SHA-256 hashes,
individual samples, phase totals and checked results. The [driver](project-reuse.py)
alternates build order across two pairs per workload and engine. Each
command performs two cold calls and one warmup edit before measurement.
The driver uses unlocked projects. Locked edits, stale pins, changed
dependencies, rollback and relocated traps are covered separately by
`tools/test_direct_commands.py` and `tools/test_seed_live.py`.

* [examples/project](../examples/project) changes `42) == 42` to
  `41) == 41` in the entry. Both revisions of `main` return zero.
* The driver generates an entry module with two functions, a one-function
  intermediate module and a leaf with 128 functions. The entry changes
  `step(x)+2` to `step(x)+4`. Calling `entry(39)` returns 42 then 44.

These are the exact Git blobs measured locally before integration of
concurrent watch changes. Both builds include the project benchmark CLI.

| Source | Git blob |
| --- | --- |
| Before compiler/seed.c100 | `c391b77b9167302349432afe95cfeb6cb51be900` |
| After compiler/seed.c100 | `e98cdfe92d989de3f3b382ceb0452c0b6bdc9471` |
| Both tools/direct.c100 | `be52eef9930da29691a9ba1d99b3e1d1289b6113` |
| Both tools/direct.sh | `f7967c507f1953eb64f54744c83f726786ef819f` |

To repeat, prepare two private copies of the same standalone installation
with project benchmark support. Rebuild only `bin/c100-ir` in each using
the corresponding compiler source. This run used LLVM 19.1.7 and GNU ld
2.44. Run the following from the source root with `C100_IR` pointing to
the existing standalone compiler and each source saved under its build
directory.

```sh
set -e
for build in before after; do
  "$C100_IR" --compiler < "$build/seed.c100" > "$build/seed.ll"
  llc -O=0 -filetype=obj -o "$build/seed.o" "$build/seed.ll"
  ld -static -e _start --build-id=none --fatal-warnings -o "$build/bin/c100-ir" "$build/seed.o"
done
nice -n 6 python3 bench/project-reuse.py before/bin/c100 after/bin/c100 > pairs.json
```

## A classifier that imports UTF-8 and JSON

We ran the [classifier](text.c100) from the text benchmark with the
0.133 standard library. The entry has five bodies, including the
benchmark harness. Its imports add 44. Toggling a single return digit
changes the first interpreted answer from 3 to 8 and back.

| Build | Bodies checked per edit | Reused | Median ms | P95 ms | CPU ms per command | Peak KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.133 | 49 | 0 | 85.38 | 139.61 | 459.72 | 1,812 |
| With import reuse | 5 | 44 | 34.72 | 66.76 | 269.89 | 3,952 |

The [raw runs](import-prefix.json) include 60 measured edits per build,
in four commands of 15 edits each with two warmups. The command order
was ABBA BAAB. P95 uses nearest rank on pooled edits. CPU is mean
child user plus system time for the whole command, including cold
compilation, warmups and validation. Peak is the largest reported
process high-water mark. The host ran concurrent builds throughout.
The extra snapshots more than doubled peak memory on this small project.

The [compiler control](import-prefix-compiler.json) ran 31 randomized
paired edits of the 2,017-function compiler. Both versions reused 1,971
bodies. Median wall time rose from 649.52 to 661.65 ms and P95 fell
from 944.04 to 939.29 ms. Total session CPU time was 7.81 seconds for
both. The single-file path does not save project pages.

### What qualifies for reuse

The standalone interpreter resolves imports, checks locks, computes
signatures and discovers calls before considering a hit. In a complex
project without templates or a certificate, the compiler compares the
entire source graph and allows only equal-width changes to decimal
digits in simple return statements in the entry. The complete state
before checking the imported bodies must match byte for byte, including
the exact set of written pages across all 23 banks. A new worker starts
with zero-filled banks. It restores the saved state after import checking,
checks every entry body and runs the remaining whole-program checks.
An invalid edit cannot publish the worker's snapshot. Guarded and generic compilations use their existing paths. The scalar project
path above is unchanged.

The two snapshots share the existing 6 MiB lexical storage with the
single-file path. Two pages of metadata leave room for 1,534 pages of
4 KiB in total. An over-budget image or any mismatch falls back to
checking the bodies. The [project tests](../tools/test_seed_live.py)
cover repeated hits, an overflowing return value, a same-size invalid
dependency, recovery, changed dependency behavior and a shorter literal.

### Reproduce

Build the [standalone compiler](../docs/self-rebuild.md) at `63a7a19`
and `1bab6af` using LLVM 19.1.7 with `llc -O=2` and GNU ld. Keep the
same 0.133 tools and library in both installations. From this checkout
run the following with BEFORE and AFTER set to the extracted directories.

```sh
git show 63a7a19:compiler/seed.c100 >build/subject.c100
python3 bench/import-prefix.py "$BEFORE/bin/c100" "$AFTER/bin/c100"
python3 bench/live-compiler.py "$BEFORE/bin/c100-ir" "$AFTER/bin/c100-ir" \
    build/subject.c100 --reuse-both --rounds 31
```

## Native projects

The [first series](import-native.json) and [repeat](import-native-repeat.json)
used the same classifier with the 0.134 library. This version imports 45
functions and defines five. Each compiler processed 72 measured edits in
eight commands, each with two warmups and nine samples. We used the VM
protocol above with native tools enabled. Both versions emitted one
function and reused 49 native bodies on **every** edit.

| Compiler | Checked | Median ms | P95 ms | Mean body phase ms | Mean native phase ms | CPU ms per command |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| dbba1c8 | 50 | 183.65 | 269.84 | 39.82 | 118.60 | 1,313.72 |
| e086128 | 5 | 135.67 | 197.41 | 6.30 | 113.34 | 1,153.83 |

The body phase includes comparing and restoring pages. The native phase
includes LLVM and the linker. It dominates the remaining time. Peak
process memory was 47,612 KiB for both. This shared host ran concurrent
builds, so the measurements do not establish an isolated throughput rate.
Build both revisions using the same procedure as above. Run this twice.

```sh
python3 bench/import-prefix.py "$BEFORE/bin/c100" "$AFTER/bin/c100" \
    --native "$C100_LLC" "$C100_LD"
```

The [native test](../tools/test_seed_live.py) also restricts file
descriptors during a patch. The worker fails without replacing the
previous callable, leaking a descriptor or poisoning the next reload.

### Where the native time goes

A separate [31-edit run](import-native-phases.json) on the same 50
functions timed each tool invocation. With two warmups, every edit
again emitted one function. Mean wall time per edit through the first
result was 209.76 ms. These values include process startup and waiting
on a busy machine. Compare the phase shares within this run.

| Native operation | Mean ms per edit |
| --- | ---: |
| Patch planning, emission and IR write | 1.85 |
| LLVM object generation | 114.25 |
| Relocatable link with the previous object | 20.99 |
| Object seal, final link and executable seal | 23.91 |
| Revision probe | 6.70 |

LLVM startup and code generation together accounted for over half the
total time. This measurement cannot separate those two costs. Even
instantaneous LLVM generation would leave both link steps, the image
probe and the cost of checking, publishing and executing the edit.

Use the compiler with `native_totals_us` and the 0.134 library. Create
the same project as the paired run and measure it directly.

```sh
mkdir -p build/text
sed 's/module textbench;/module main;/' bench/text.c100 >build/text/main.c100
echo 'i32 main(){u8[3] src=[34,65,34];return cast<i32>(classify(view(src,0,3)));}' >>build/text/main.c100
"$AFTER/bin/c100" bench --project "$PWD/build/text" --replace 'return 3;' 'return 8;' \
    --samples 31 --warmup 2 --native "$C100_LLC" "$C100_LD" --call main
```

## Name lookup in large scalar projects

The same three-module project exposed a second cost. Even when only
`entry` needed checking, each declaration scanned the module's earlier
names, and each body looked up its signature again. A temporary index
now covers one module's top-level scope during these two passes for
unguarded scalar projects with imports and at least 1,024 tokens in the
module. Collisions still require an exact spelling match.

The [measurements](project-scopes.json) compare `7857de6` → `1743e84`
on the standalone VM. Each row varies the number of definitions in the
leaf. There are three more functions in the graph. Both compilers
checked one body, reused every other body and produced the expected
answers of 42 and 44 on every measured edit.

| Leaf functions | Edits per build | Median ms | P95 ms | CPU ms per command |
| ---: | ---: | ---: | ---: | ---: |
| 128 | 26 | 7.44 → 7.06 | 27.94 → 21.87 | 120.47 → 131.85 |
| 1,024 | 26 | 105.96 → 40.36 | 126.83 → 71.51 | 1,535.97 → 695.56 |
| 2,048 | 26 | 421.26 → 88.79 | 531.74 → 141.42 | 4,807.02 → 1,530.42 |

With 2,048 leaf functions, mean time per edit fell from 198.76 to
61.52 ms in declarations and from 203.32 to 24.07 ms in bodies.
Planning rose from 5.47 to 7.26 ms. Declarations, which include reading
the imports, remain the largest cost. The phase totals cannot isolate
the time spent on file I/O.

A second series used longer commands to check smaller scopes.

| Leaf functions | Edits per build | Median ms | P95 ms | CPU ms per command |
| ---: | ---: | ---: | ---: | ---: |
| 64 | 64 | 2.38 → 2.44 | 2.90 → 3.60 | 69.90 → 68.53 |
| 128 | 64 | 5.07 → 4.37 | 7.48 → 6.10 | 116.07 → 104.26 |
| 256 | 64 | 9.79 → 8.09 | 15.79 → 12.35 | 218.06 → 189.23 |
| 512 | 64 | 28.33 → 13.91 | 39.59 → 18.53 | 587.66 → 320.05 |

At 64 functions both wall-time percentiles increased. At 128 the
CPU difference changed direction between runs. The shared Linux
x86-64 host had a four-CPU quota and concurrent builds. Small differences
and tail estimates are sensitive to scheduling, especially with only 26
edits. These measurements cover a root edit with unchanged dependencies.
They do not estimate native reload times or execution speed relative to C.

### Reproducing the scope measurements

Use the 0.138 standalone installation at `d1435d0` as `base`, LLVM
19.1.7 and GNU ld 2.44. Keep the same CLI and library in both directories
and rebuild each compiler. The driver alternates command order in
successive pairs and also runs a separate example. The linked data
retains only the `transitive` rows for each size.

```sh
set -eu
study=build/project-scopes
mkdir -p "$study"
for rev in 7857de6 1743e84
do
    dir="$study/$rev"
    mkdir -p "$dir"
    cp -R "$base/." "$dir/"
    git show "$rev:compiler/seed.c100" >"$dir/seed.c100"
    "$base/bin/c100-ir" --compiler <"$dir/seed.c100" >"$dir/seed.ll"
    llc -filetype=obj -O=2 -o "$dir/seed.o" - <"$dir/seed.ll"
    ld -static -e _start --build-id=none --fatal-warnings \
        -o "$dir/bin/c100-ir" "$dir/seed.o"
    "$dir/bin/c100-ir" --compiler <"$dir/seed.c100" | cmp - "$dir/seed.ll"
done
before="$study/7857de6/bin/c100"
after="$study/1743e84/bin/c100"
for n in 2048 1024 128
do
    python3 bench/project-reuse.py "$before" "$after" --leaf-functions "$n" \
        --pairs 2 --samples 13 --native-samples 0 >"$study/run$n.json"
done
for n in 64 128 256 512
do
    python3 bench/project-reuse.py "$before" "$after" --leaf-functions "$n" \
        --pairs 4 --samples 16 --native-samples 0 >"$study/repeat$n.json"
done
```

Pool `times_us` within each build and size in each series. Use nearest
ranks for both percentiles and divide by 1,000 for milliseconds. Divide
each summed `phase_totals_us` field by the measured edit count and by
1,000. Average `command_cpu_us` across commands, including both cold
calls, one warmup and validation, and divide by 1,000. Compare CPU
within a row because the series use different edit counts per command.

## Many qualified calls in one edited body

The previous project calls a single function in its dependency. To
measure the cost of resolving imported names, the driver can also
generate a two-module graph. With `--qualified-calls 512`, the edited
entry calls `leaf.f0` through `leaf.f511` in order, passing each result
to the next function. The edit switches the final addition from 2 to
4. The answers to `entry(39)` are 553 and 555. These early declarations
are near the end of a linked search through the leaf, so this stresses
lookup more than a typical edit. The compiler still checks the edited
body and reuses all other bodies.

The [paired reports](project-qualified.json) compare `bb70235` →
`a82d2e7` in the `restricted` series. The two compilers used the same
optimized build procedure and measurement definitions as the preceding
scope study. Each version handled 20 VM edits per row, in two commands
of ten edits each. A zero call count selects the original three-module
transitive control. The first three rows have only one large module.

| Leaf functions | Direct calls | Median ms | P95 ms | CPU ms per command | Mean body phase ms |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 64 | 32 | 7.92 → 7.84 | 27.29 → 32.20 | 58.31 → 62.72 | 0.79 → 1.67 |
| 128 | 0 | 12.00 → 13.40 | 34.66 → 29.68 | 95.33 → 100.39 | 2.23 → 1.94 |
| 512 | 1 | 32.38 → 36.14 | 70.31 → 51.17 | 294.31 → 265.23 | 12.99 → 9.03 |
| 512 | 256 | 44.25 → 36.15 | 80.09 → 70.43 | 343.34 → 303.00 | 22.62 → 9.85 |
| 1,024 | 512 | 96.63 → 66.36 | 154.41 → 117.77 | 811.58 → 658.41 | 52.01 → 21.93 |
| 2,048 | 512 | 265.54 → 180.38 | 405.67 → 237.16 | 1,926.94 → 1,431.35 | 150.16 → 55.73 |

At 2,048 leaf functions, mean declaration time was 97.91 → 89.26 ms.
The largest gain was in body checking. Peak reported RSS was 7,424 →
7,468 KiB. Shared lookup uses the existing bucket and chain storage and
one frame cell for the active module. Each match must fall in the
target module's token interval and pass an exact spelling comparison.
Visibility checks still run. The [tests](../tools/test_seed_live.py)
force identical names in different modules to share a bucket.

An earlier version at `92d43d3` shared the index even when only one
module was large. With the same 2,048/512 workload the `initial` series
measured a median of 186.92 → 125.10 ms and p95 of 292.48 → 168.32 ms.
The `repeat` series included 48 edits per build for the three smaller
cases. All three medians rose. The final version keeps the original
local index when only one module is large. Small cases still vary in
both directions, including higher CPU at 64 and 128 leaf functions.
Concurrent builds shared the four-CPU Linux host. Compare builds within
a row. The sample sizes and scheduling noise limit p95 estimates.

### Reproducing the qualified-call measurements

Use the same `base` and build loop above with `bb70235`, `92d43d3` and
`a82d2e7` as the revisions. The raw data keeps the requested workload
from each report, excluding the example project in the control runs.

```sh
before="$study/bb70235/bin/c100"
measure_scope_calls() {
    series=$1
    revision=$2
    pairs=$3
    samples=$4
    shift 4
    for counts
    do
        python3 bench/project-reuse.py "$before" "$study/$revision/bin/c100" \
            --leaf-functions "${counts%-*}" --qualified-calls "${counts#*-}" \
            --pairs "$pairs" --samples "$samples" --native-samples 0 \
            >"$study/$series-$counts.json"
    done
}
measure_scope_calls initial 92d43d3 2 10 64-32 512-1 512-256 1024-512 2048-512
measure_scope_calls repeat 92d43d3 4 12 64-32 128-0 512-1
measure_scope_calls restricted a82d2e7 2 10 64-32 128-0 512-1 512-256 1024-512 2048-512
```
