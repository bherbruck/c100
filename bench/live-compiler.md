# Editing the compiler through the standalone interpreter

Each edit changed the definition of `digit` in the complete C100 compiler.
Both engines read the same 1,193,795 bytes and checked all 1,052 functions.
The new engine indexes the global scope after signature checking for
modules outside the simple body cache. Local scopes still take precedence
and collisions require exact spelling comparisons.

| Engine | Median | p95 | Semantic checks per edit |
| --- | ---: | ---: | ---: |
| c10ba4e | 979.547 ms | 1,662.091 ms | 1,052 |
| 0dbe85e | 399.794 ms | 630.073 ms | 1,052 |

The median fell by 59%. Two long-lived processes alternated between lower
bounds 48 and 49. After two warmups each, the [runner](live-compiler.py)
randomized their order within 21 pairs. Timing starts after writing the
file and includes the reload request, reading, checking, publication and
the first interpreted call to `digit(48)`. It verifies every result and
revision and tests a rejected edit and rollback outside the timed region.
The p95 is the twentieth sorted sample. See the [raw measurements and
hashes](live-compiler.json). Other builds ran on the same Linux x86-64
machine with no CPU pinning. Use repeated trials for capacity planning.

To repeat, set C100_IR to an installed standalone compiler that accepts
these revisions (the recorded run used a development build from ae47342).
Use LLVM 19 and GNU ld. This measures the interpreter. Native object
compilation, linking and startup are outside the interval.

```sh
mkdir -p build
git show c10ba4e:compiler/seed.c100 >build/before.c100
git show 0dbe85e:compiler/seed.c100 >build/after.c100
for v in before after; do
  "$C100_IR" --compiler <build/$v.c100 >build/$v.ll
  llc -O=2 -filetype=obj -o build/$v.o - <build/$v.ll
  ld -static -e _start --build-id=none -o build/$v build/$v.o
done
python3 bench/live-compiler.py build/before build/after build/before.c100
```

The remaining work includes signature lookup, parsing and semantic
rechecking of complex modules. The [simple function reuse results](live-service.md)
measure a different workload.

See [semantic reuse on the compiler](live-mixed.md) for the subsequent mixed-module comparison.

## Editing the 0.92 compiler

The same 1,478,664-byte source contains 1,394 functions. Both installed
compilers rechecked 122 functions and reused 1,272 after each edit.
The measured medians differ by less than 1% on this busy host. This
comparison shows no clear speedup. Reusing 91% of the bodies still
leaves over half a second of median edit latency in this run.

| Installed compiler | Cold launch (ms) | Median (ms) | p95 (ms) | Rejected edit (ms) | Peak process (KiB) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0.91 | 756.43 | 563.81 | 675.59 | 773.53 | 30,080 |
| 0.92 | 803.58 | 568.70 | 684.65 | 347.62 | 30,000 |

The [21 measured pairs](live-0.92.json) follow two warmups. The clock
starts after writing the file and stops after the first interpreted
`digit(48)` response. Cold launch starts before process creation and
includes the first call. Rejection measures one edit through the
`E0301` diagnostic. A separate call verified the last good result.
Cold and rejected timings are single observations. Linux `wait4`
reports the largest resident set of the server or any reaped child.
This excludes the runner and does not sum simultaneous processes.

Reproduce on Linux with the [0.91](https://github.com/bherbruck/c100/commit/703b4d9)
and [0.92](https://github.com/bherbruck/c100/commit/dde8b75) standalone
compilers. Set the two variables to the absolute paths of their
`bin/c100-ir` executables. Use the 0.92 compiler source for both.
The run used LLVM 19.1.7, GNU ld 2.44, logical CPU 3 and a shared
four-CPU quota. Concurrent builds affected scheduling.

```sh
taskset -c 3 python3 bench/live-compiler.py "$OLD" "$NEW" compiler/seed.c100 --reuse-both
```

The scanner still reads the entire input. The mixed-module planner
compares unchanged source bytes and copies checked VM data for
eligible scalar bodies. More complex functions still require checking.
This benchmark measures the persistent interpreter. See the separate
[native patch measurements](direct-live-native.md) for native work.

## Editing the compiler after the proof coverage changes

Both standalone installations reused 1,319 of 1,451 functions and
rechecked 132 on the same 1,626,607 bytes of compiler source. The median
changed by less than 0.4%. There is no clear speedup. Even with about
91% semantic reuse, an edit still took over half a second through the
first interpreted result. This measurement includes loading the file,
parsing and publication. It cannot attribute the delay to a single pass.

| Compiler source | Cold launch (ms) | Median (ms) | p95 (ms) | Rejected edit (ms) | Peak process (KiB) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `f0834c7` | 559.42 | 581.53 | 613.57 | 663.89 | 32,024 |
| `3161a49` | 511.74 | 579.45 | 604.12 | 642.16 | 32,060 |

Both processes ran on CPU 3 on a shared Linux host with LLVM 19 builds.
The [raw results](live-proof-coverage.json) include source and executable
hashes. The runner checked every revision, response and rollback. Set
`BEFORE` and `AFTER` to the two extracted installation directories.

```sh
git show 3161a49:compiler/seed.c100 > build/edit-source.c100
taskset -c 3 python3 bench/live-compiler.py \
  "$BEFORE/bin/c100-ir" "$AFTER/bin/c100-ir" build/edit-source.c100 \
  --reuse-both --rounds 21
```

## Checking the live image publication policy

This comparison isolates the move from the original `live_spawn` adapter
to [checked C100](../tools/pack-ir.c100) in `66f8b2fc`. Both emitters
compiled the same 3,553,618 bytes of compiler source from `aa3aef92`.
The generated LLVM modules differed only in the code for isolated
calls and image replacement. The checked module grew by 8,918 bytes.
Both builds used LLVM 19.1.7 with `llc -O=2` and GNU ld 2.44. This measures the standalone interpreter with no separate
`opt` pass.

| Policy | Rechecked | Reused | Median (ms) | p95 (ms) | Mean CPU (ms) | Executable (bytes) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 48 | 2,125 | 934.23 | 1,200.73 | 134.29 | 2,124,176 |
| Checked C100 | 48 | 2,125 | 935.48 | 1,221.09 | 135.24 | 2,124,432 |

The [paired runner](live-compiler.py) alternated the lower bound in
`digit` between 48 and 49 and checked each revision and result.
It ran two warmups and 21 measured pairs in a seeded random order,
then rejected an invalid identifier and called the previous revision.
The [raw data](live-compiler-image.json) include executable and source
hashes, individual times and CPU ticks. Each timed interval starts
after the file write and ends on the first interpreted call. CPU
time includes the server and its reaped children. It comes from Linux
`/proc` with a resolution of 10 ms across the measured batch.

Both processes shared CPU 2 with other builds. Wall times include
scheduling delays. The checked build was faster in 9 of the 21 pairs.
Its median increased by 0.13% and its mean CPU cost increased by 0.71%,
a difference of two clock ticks across all 21 edits. The observed
changes are small compared with the variation between pairs. This run
does not establish a speedup or a reliable regression.

To repeat, set `C100_IR` to the absolute path of a compatible standalone
compiler and run from the repository root. Build the private emitters
at O0 and the timed executables at O2. Keep both the frontend and the
edit target fixed when switching emitters.

```sh
mkdir -p build/image-check
cd build/image-check
git show aa3aef92:compiler/seed.c100 > before.c100
git show 66f8b2fc:compiler/seed.c100 > after.c100
for stage in before after; do
    "$C100_IR" --compiler < "$stage.c100" > "$stage-emit.ll"
    llc -filetype=obj -O=0 -o "$stage-emit.o" - < "$stage-emit.ll"
    ld -static -e _start --build-id=none --fatal-warnings \
        -o "$stage-emit" "$stage-emit.o"
    "./$stage-emit" --compiler < before.c100 > "$stage.ll"
    llc -filetype=obj -O=2 -o "$stage.o" - < "$stage.ll"
    ld -static -e _start --build-id=none --fatal-warnings \
        -o "$stage" "$stage.o"
done
taskset -c 2 nice -n 3 python3 ../../bench/live-compiler.py \
    ./before ./after before.c100 --rounds 21 --reuse-both --edit-cpu
```

## Checking shifted live ranges in C100

The compiler now checks the signed displacement and extent of each
live column transfer in `columnTarget`. Both builds edited the same
4,013,965-byte compiler from `6f28f72b`. The instruction edit changed
`48 <= c` to `48+1 <= c` in `digit` and shifted later rows. The literal
control changed only `48` to `49`. Each revision checked 49 functions,
reused 2,281 and returned the expected first interpreted result.
Both sessions rejected the final invalid edit and retained the last
accepted result.

| Edit | Range policy | Median (ms) | p95 (ms) | Mean CPU (ms) | Peak process (KiB) |
| --- | --- | ---: | ---: | ---: | ---: |
| Instructions | Original | 2,792 | 2,976 | 285.56 | 75,808 |
| Instructions | Checked C100 | 2,706 | 3,224 | 285.56 | 77,156 |
| Literal | Original | 2,188 | 3,662 | 244.44 | 74,660 |
| Literal | Checked C100 | 2,040 | 2,602 | 236.67 | 75,940 |

The [paired runner](live-compiler.py) took nine pairs per edit after
two warmups. On the instruction edit, the server and its reaped
workers used 257 Linux CPU ticks of 10 ms each with either policy.
The literal control used 220 and 213 ticks. CPU 2 was shared with
other builds, and p95 here is the slowest observation. These short,
contended runs do not resolve a speed difference.

Each Linux x86-64 compiler translated its own source and reproduced
its LLVM output byte for byte. The comparison includes changes to
the emitter as well as the runtime. Both used LLVM 19.1.7 at
`llc -O=0` and GNU ld 2.44. The executables grew from 3,564,064 to
3,572,320 bytes. To repeat, set `C100_IR` as above and run from the
repository root.

```sh
mkdir -p build/range-check
cd build/range-check
git show 6f28f72b:compiler/seed.c100 > before.c100
git show 5b0dea4f:compiler/seed.c100 > after.c100
git show 96b79f6a:bench/live-compiler.py > live-compiler.py
for stage in before after; do
    host="$C100_IR"
    for out in "$stage-emit" "$stage"; do
        "$host" --compiler < "$stage.c100" > "$out.ll"
        llc -filetype=obj -O=0 -o "$out.o" - < "$out.ll"
        ld -static -e _start --build-id=none --fatal-warnings -o "$out" "$out.o"
        host="./$out"
    done
    "$host" --compiler < "$stage.c100" | cmp "$stage.ll" -
done
for edit in instructions literal; do
    taskset -c 2 nice -n 1 python3 live-compiler.py ./before ./after before.c100 \
        --rounds 9 --edit "$edit" --reuse-both --edit-cpu
done
```

## Reading the previous generation

We kept the existing routing code. A shorter path to action 14 in a
single-file worker did not reduce CPU usage in either 31-pair run.
Both versions rechecked 50 functions and reused 2,302 per edit on the
same 3,651,454 bytes of compiler source. Each sample includes the first
interpreted result. The runner also checks a rejected edit and rollback.

| Edit | Route | Mean CPU (ms) | Median (ms) | p95 (ms) | Peak process (KiB) |
| --- | --- | ---: | ---: | ---: | ---: |
| [Literal](live-previous-literal.json) | Original | 135.16 | 919.31 | 1,292.19 | 68,788 |
| Literal | Shorter | 143.55 | 1,011.64 | 1,377.60 | 68,800 |
| [Instruction shift](live-previous-instructions.json) | Original | 162.26 | 1,131.41 | 1,555.81 | 69,952 |
| Instruction shift | Shorter | 165.48 | 1,148.25 | 1,412.68 | 69,952 |

The shift improved the observed p95 on this shared host, but neither
median improved. Each executable was 1,967,872 bytes. This control
changes two branches together and cannot isolate their individual costs.
It does not remove the per-cell calls, coordinate checks, or mailbox
requirement. Measuring the cost of those calls separately would help
determine whether batching reads is worthwhile.

To reproduce from the repository root, set `DIRECT` to the installed
0.174 `bin/c100-ir`. Use LLVM 19.1.7 and GNU ld 2.44. The experiment
rebuilds both compilers in a temporary directory.

```sh
set -eu
dir=$(mktemp -d)
git show 41cadef0:compiler/seed.c100 > "$dir/before.c100"
git show 41cadef0:tools/pack-ir.c100 > "$dir/pack.c100"
cp bench/live-compiler.py "$dir/"
cd "$dir"
sed -i '/The proof planner has no live image/i\    // The single-file live worker queries the previous generation\n    // for each relocated instruction. This ordinary route still\n    // requires a mailbox and the checked liveCoordinate grant.\n    if (action==14 \&\& service==56) { return 0; }' pack.c100
sed '/%request = sub i32 %action, 56/i\    //|  %previous_query = icmp eq i32 %action, 14\n    //|  br i1 %previous_query, label %protocol, label %page_request\n    //|page_request:' before.c100 > draft.c100
compile() {
    "$1" --compiler < "$2.c100" > "$3.ll"
    llc -filetype=obj -O=2 -o "$3.o" - < "$3.ll"
    ld -static -e _start --build-id=none -o "$3" "$3.o"
}
compile "$DIRECT" pack pack
{ printf PKE1; cat draft.c100; printf '\000'; cat pack.ll; printf '\000END1'; } |
    ./pack --archive > after.c100
for variant in before after; do
    compile "$DIRECT" "$variant" first
    compile ./first "$variant" "$variant"
    "./$variant" --compiler < "$variant.c100" | cmp "$variant.ll" -
done
for edit in literal instructions; do
    taskset -c 1 python3 live-compiler.py ./before ./after before.c100 \
        --rounds 31 --edit "$edit" --reuse-both --edit-cpu
done
```
