# Live native launch and reap costs

These paired runs compare the original LLVM process supervisor to
the checked C100 policy in `//+exec`. Each fresh standalone compiler
uses the same pinned tools and 100-function module. An edit alternates
`n+1` and `n*2+2` in a leaf preceding 99 callers. A call through
`f98` must return 8 or 16 as appropriate. The runner requires exactly
one semantic recheck and one emitted native function per edit, 99
reused functions, and phase totals accounting for all elapsed time.

Six pairs alternate process order. Each process records two cold
measurements, one warmup and five timed edits. The edit percentiles
pool the 30 timed samples per side, with nearest rank for P95. Times
are milliseconds on a shared Xeon Platinum 8573C, pinned to CPU 2
with a shared four-CPU quota, LLVM 19.1.7, GNU ld 2.44 and unoptimized
standalone hosts. [Raw pairs and binary hashes](native-launch.json)

| Measurement | LLVM supervisor | Checked C100 |
| --- | ---: | ---: |
| Cold median | 822.86 | 825.12 |
| Edit to publication median | 286.23 | 312.30 |
| Edit through execution median | 296.34 | 326.92 |
| Edit through execution P95 | 373.54 | 499.97 |
| Range of per-process edit medians | 280.94–328.95 | 254.31–391.31 |
| Process CPU median | 454.01 | 488.41 |

The compiler reports cumulative native phases per process. These
are arithmetic means per timed edit, including wait time.

| Native phase | LLVM supervisor | Checked C100 |
| --- | ---: | ---: |
| Prepare | 0.40 | 4.43 |
| llc | 196.10 | 227.55 |
| Relocatable merge | 37.36 | 36.21 |
| Final link | 34.33 | 35.31 |
| Probe | 2.48 | 2.21 |
| **Total** | **270.67** | **305.71** |

Four of six pairs had higher median edit latency after migration.
Five had higher command CPU time. CPU is the change in child user plus
system time over the entire command, including cold startup, warmup,
all edits and reaped descendants. The increase warrants investigation.
Most of the wall-time difference falls inside the llc phase, which
includes launching llc, code generation, scheduling and waiting.
With concurrent workloads and five edits per process these data cannot
isolate the cost of the supervisor itself or establish a stable P95.

## Reproduction

Use the raw standalone `c100-ir` executable as `HOST` and absolute
`C100_LLC` and `C100_LD` tool paths on Linux x86-64. The two source
blobs bracket the launch/reap change. Build each twice, then verify
that another pass emits identical compiler IR. Run from a Git checkout
with the historical source objects available.

```sh
set -eu
mkdir -p build
make_host() {
    git cat-file blob "$2" > "build/$1.c100"
    compiler=$HOST
    for stage in 1 2; do
        "$compiler" --compiler < "build/$1.c100" > "build/$1.ll"
        "$C100_LLC" -filetype=obj -O=0 -o "build/$1.o" - < "build/$1.ll"
        compiler=build/$1-$stage
        "$C100_LD" -static -e _start --build-id=none --fatal-warnings \
            -o "$compiler" "build/$1.o"
    done
    "$compiler" --compiler < "build/$1.c100" | cmp "build/$1.ll" -
}
make_host before 2bc3581953d1e6d4a563727ce674dd4652a27134
make_host after de4e123caaaa1e37b1442b4d1f102d77b0dcf1be
taskset -c 2 nice -n 1 python3 bench/native-launch.py \
    build/before-2 build/after-2 --llc "$C100_LLC" --ld "$C100_LD"
```

Select an available logical CPU if 2 is unavailable. No timing
threshold is imposed.
