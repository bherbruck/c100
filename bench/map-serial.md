# Serial map claims and clock overhead

In the [earlier comparison](map-scaling.md), three empty jobs appeared
over six times slower than C17. Two costs matter at this scale.
The standalone timer enters the kernel. And until this change, a
serial call performed one atomic fetch-add per index plus a final
fetch-add at exhaustion.

The caller now increments its private stack counter with an ordinary
load and store. Both process modes keep atomic claims. The checked
[claim loop](../tools/pack-ir.c100) and [publication rules](../docs/seed-parallel-map.md)
still apply to every invocation.

## Results

Median nanoseconds per warm dispatch on a shared Xeon Platinum 8573C.
Each entry is the median of 15 process medians. The timed region
includes staging and publication. Verification and clearing follow
each timed call.

| Jobs | Width | Fast before | Fast after | Full O2 before | Full O2 after | C17 | C17 syscall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Tiny | 1 | 229 | 209 | 198 | 164 | 30 | 143 |
| Copy | 1 | 3,969 | 2,383 | 2,787 | 1,816 | 601 | 694 |
| Uniform | 1 | 213,445 | 208,013 | 115,665 | 105,877 | 165,996 | 165,119 |
| Skew | 1 | 184,978 | 183,034 | 116,056 | 115,028 | 194,032 | 181,849 |
| Tiny | 3 | 17,133 | 15,206 | 15,605 | 15,461 | 10,435 | 10,819 |
| Copy | 3 | 19,097 | 19,443 | 18,095 | 18,220 | 12,620 | 12,581 |

The three-job and 256-job zero-iteration serial cases improved in all
15 pairs on both pipelines. Full O2 copy fell 35%, yet remained 3.02×
ordinary optimized C17 and 2.62× C17 with a syscall. The optimized
serial IR still had an indirect claim call and an indirect job call
per element. C17 uses a direct loop. Copy also includes staging,
dispatch and checked publication, so the difference cannot be
attributed solely to those calls.

Back-to-back standalone clock stamps measured **132 ns** with full O2.
The timer probe moves just the second timestamp before the batch.
It retains every job and result check. The standard C17 control calls
`clock_gettime`, which can use Linux's vDSO. The second C17 control
requests the same monotonic clock through `syscall(SYS_clock_gettime,...)`.
Full O2 tiny measured 5.47× ordinary C and 1.15× syscall C.
No row subtracts the timer cost. The syscall comparison helps explain
the gap but does not replace the ordinary optimized C baseline.

Width three uses a retained process pool in C100 and a thread team in
C17. Both ran on one CPU. These rows check for gross dispatch regressions
under contention. They establish neither a speedup nor equivalence.
Full O2 tiny was slower in 10 of 15 width-three pairs despite the
slightly lower median across processes. Other builds shared the host
and the quota of four CPUs.

## Reproduce

Use Linux x86-64 with Python 3.10+, GCC 14.2, LLVM 19.1.7 and GNU ld
2.44. Set `before` to the installed C100 0.144 stream compiler at
`b88c74dc`. The measured candidate was built from `0e9c7054`.
Run from this repository with an available CPU number and the LLVM
tools on PATH.

```sh
before=/path/to/baseline/bin/c100-ir
mkdir -p build
"$before" --compiler < compiler/seed.c100 > build/serial.ll
llc -O=0 -filetype=obj -o build/serial.o - < build/serial.ll
ld -static -e _start --build-id=none --fatal-warnings -o build/serial build/serial.o
taskset -c 3 nice -n 3 python3 bench/map_serial.py --before "$before" \
    --after build/serial --output build/map-serial.json
```

The [runner](map_serial.py) generates the [same jobs and expected
results](map_scaling.py) as the original study. The compiler's own
optimization level does not set the benchmark program's optimization
level. Fast uses llc at O2. Full O2 adds the default O2 opt passes
before llc. C17 uses `-O3 -pthread`. For the six measured inputs,
removing the new private claim helper and reverting the callback
arguments restored byte-identical emitted IR to the baseline.

Each executable passes one complete validation run before measurements.
Every round shuffles the groups, then shuffles both programs within
each pair. The first dispatch in every process is discarded. Serial
tiny and copy retain 101 warm calls each, and other cases retain 13.
The [report](map-serial.json) includes the order, input and executable
hashes, tools and per-process warm medians. P95 uses the nearest rank
over those 15 medians, so it is the largest process median.
