# Direct native live reload

This measures a single-file scalar edit through the first successful
native call. The baseline is [0018f8d](https://github.com/bherbruck/c100/commit/0018f8d1207dcdd40f8f253578ffb3be7dd4bf44),
which recompiles all native functions after an accepted edit.
[93949bf](https://github.com/bherbruck/c100/commit/93949bf54c060a1447c4d0dfeb0967e074de1877)
recompiles the changed function and reuses all callers in a sealed
relocatable object.

The two compiler processes ran on the same shared Linux x86-64 host
with an Intel Xeon Platinum 8573C and a four-CPU quota. Both direct
compilers were built at O2 with LLVM 19.1.7 and GNU ld 2.44. Both
live sessions used llc at O0. Other builds ran concurrently, so these
measurements include scheduling noise.

## Paired edits

Each module has one leaf and all other functions call it. The edit
alternates between `n+k` and `n*2+k` with a fresh literal for every
sample. This shifts the positions of all callers. Both processes
receive the same edit, alternating which runs first. Timing starts
after the file write, immediately before sending `reload`. It ends on
receipt of the value from the last caller. The harness checks every
result, revision and incremental reuse count. Two warmup edits precede
20 measured pairs per size. Times are median / nearest-rank p95 in
milliseconds.

| Functions | Whole module | Incremental | Median speedup | Reused definitions |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 54.515 / 110.590 | 27.938 / 62.599 | 1.95× | 99 |
| 1,000 | 591.739 / 677.591 | 88.920 / 105.736 | 6.65× | 999 |
| 10,000 | 4,734.983 / 6,936.928 | 605.533 / 754.488 | 7.82× | 9,999 |

The first load still compiles the entire module. Each cold value below
is a single observation including startup and the first call. Reload
values stop at the revision reply, before issuing the call.

| Functions | Cold whole | Cold incremental | Reload whole | Reload incremental |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 57.071 | 58.703 | 54.100 / 110.129 | 27.495 / 62.202 |
| 1,000 | 691.141 | 676.296 | 590.896 / 675.905 | 88.122 / 105.257 |
| 10,000 | 4,326.195 | 5,216.258 | 4,733.125 / 6,935.062 | 602.348 / 752.834 |

## Remaining costs

A separate strace run observes a single incremental edit in each
session. The table shows the bytes passed to llc and the time in
milliseconds spent waiting for each child process. These individual
observations include tracing overhead. Do not add them to the paired
medians above.

| Functions | Patch bytes | llc | ld -r | Static link | Probe |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 100 | 4,085 | 56.746 | 5.927 | 5.560 | 1.052 |
| 1,000 | 4,085 | 40.984 | 53.566 | 28.455 | 0.167 |
| 10,000 | 4,085 | 74.578 | 267.000 | 174.143 | 0.182 |

Patch size stays constant in this case. Tool startup is significant
for small modules. At 10,000 functions, merging and linking the complete
object cost more than compiling the patch. Reading the source,
comparing declarations, checking compatibility and mapping a fresh
snapshot also scale with module size. The interpreter remains the
faster path for many small edits. This benchmark measures developer
latency and makes no claim about optimized application throughput.

## Reproduction

Use a trusted standalone compiler at `C100_IR` and absolute paths in
`C100_LLC` and `C100_LD`. From the checkout root, build each revision
twice so its own compiler emits the corresponding host bindings.

```sh
set -eu
mkdir -p build/live-bench
for rev in 0018f8d 93949bf; do
    src=build/live-bench/$rev.c100
    git show "$rev:compiler/seed.c100" > "$src"
    cc=$C100_IR
    for pass in 1 2; do
        dest=build/live-bench/$rev-$pass
        "$cc" --compiler < "$src" > "$dest.ll"
        "$C100_LLC" -O=2 -filetype=obj -o "$dest.o" "$dest.ll"
        "$C100_LD" -static -o "$dest" "$dest.o"
        cc=$dest
    done
done
python3 bench/direct-live-native.py build/live-bench/0018f8d-2 build/live-bench/93949bf-2
python3 bench/direct-live-native.py build/live-bench/0018f8d-2 build/live-bench/93949bf-2 --trace
```

The second command needs strace with seccomp filtering. The
[regression suite](../tools/test_seed_live_native.py) separately checks
which function definitions and external declarations actually reached
llc, along with exact traps and rollback after a failed publication.
