# Admission and staging in checked transforms

In the [paired measurements](transfer.json), the combined byte sum
with llc alone fell from **11.24 to 8.50 µs** of thread CPU. Both layouts
still exceed 2× optimized C for empty matrices. The 1×1 split call took
1.92× C, while the combined call took 2.05× C.

The [first admission experiment](tiny-admission.md) simplified several
range calculations together. Here only the output budget test and
subtraction move. The existing input test guarantees
`remaining = cells - input_bytes > 0`. A zero-length output needs no
further charge. With any output, the remaining capacity must strictly
exceed that length before subtraction. All fourteen arithmetic and
depth guards still go through the C100 packer. Scratch alignment,
address wrap, disjointness, frame admission, staging, publication and
failure status are unchanged.

## Why staging matters

That budget change alone moved the loop that copies 16 bytes per
iteration. On the original full O2 sum, the same 17 instruction bytes
moved from offsets `0x910–0x920` to `0x8f0–0x900` in the object.
The final jump crossed a 64-byte boundary. This coincided with a
thread CPU median rise from 11.12 to 13.45 µs in an 11-round run.

The second change applies the existing x86 32-byte loop alignment
request to this transfer loop. A 17-byte loop starting at an address
divisible by 32 fits within one 64-byte line. This is an LLVM hint.
The measured loop moved to `0x900–0x910`. In the final 15-round run,
the original full O2 sum took 10.64 µs before and 11.01 µs after.
The original and final runs each used their own paired control.

The hint leaves load and store alignment at one byte. No AArch64 alignment
request was added. The [earlier placement test](placement.md) explains
why the linked address matters even for otherwise identical code.

For the 11-round control, keep the admission change and use the
original `irCoreTransfer` from `1a020701` before building. The raw data
include its sum samples and original object hashes. Disassemble the
kernel object with `objdump -d` and find the first backward branch in
`stage` to inspect the loop boundaries. Compare section offsets only
for objects with matching hashes.

## Matrix calls

Each cell reports median thread CPU nanoseconds across 21 randomized
rounds of the [full O2 matrix driver](admission.py). Dimensions zero
and one use two and three input bytes, no output bytes and 100,000
checked calls per sample. The C baseline calls the unwrapped dispatcher.
Both C100 layouts include buffer validation, input staging, frame
checks and result publication.

| Side | C | Combined before → after | Split before → after | After / C combined, split |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 4.13 | 14.67 → 13.91 | 13.81 → 13.91 | 3.36, 3.37 |
| 1 | 10.56 | 22.61 → 21.70 | 20.90 → 20.28 | 2.05, 1.92 |
| 4 | 93.60 | 116.76 → 112.71 | 114.26 → 112.21 | 1.20, 1.20 |
| 8 | 490.06 | 552.25 → 547.90 | 558.67 → 550.43 | 1.12, 1.12 |
| 32 | 21,794.56 | 25,182.70 → 25,444.08 | 24,654.72 → 25,170.07 | 1.17, 1.15 |
| 64 | 165,683.32 | 192,506.66 → 187,806.68 | 184,862.89 → 182,883.24 | 1.13, 1.10 |
| 96 | 539,511.45 | 613,376.55 → 614,712.82 | 617,502.73 → 618,922.18 | 1.14, 1.15 |

The new combined version used less CPU than its baseline in 12 of
21 pairs at side zero and 13 of 21 at side one. The new split version
won 9 and 13 pairs. Its empty
call increased by 0.10 ns. A 1×1 split result just below 2× should
not be read as a reliable pass. Both empty matrix results still exceed
3× C. The observed savings are small relative to the remaining
validation, staging and dispatch costs.

## Six-workload controls

Each cell shows median thread CPU ratios for llc O2 / full O2 in
the new build. Full O2 runs LLVM’s default O2 pipeline before llc.
The original kernels have their own Clang O2 baseline. The combined
and split layouts share another. The [driver](transform.py) checks
the returned values and every output byte.

| Workload | Original / C | Combined / C | Split / C | Combined / split |
| --- | ---: | ---: | ---: | ---: |
| fib28 | 1.57 / 1.06 | 1.59 / 1.08 | 1.58 / 1.08 | 1.00 / 1.00 |
| sieve | 1.42 / 1.05 | 1.30 / 0.97 | 1.38 / 1.00 | 0.94 / 0.97 |
| insertion | 0.76 / 0.77 | 1.02 / 1.02 | 0.98 / 0.98 | 1.05 / 1.05 |
| sum | 0.82 / 0.84 | 0.62 / 0.63 | 0.61 / 0.64 | 1.01 / 0.99 |
| gcds | 1.31 / 0.99 | 1.33 / 1.05 | 1.35 / 1.04 | 0.99 / 1.01 |
| square | 1.55 / 1.33 | 1.23 / 1.16 | 1.24 / 1.15 | 0.99 / 1.01 |

Combined llc byte sum improved in all 15 pairs. Its P95 fell from
12.88 to 9.40 µs. Split llc sum fell from 8.57 to 8.39 µs. Full O2
sum moved from 8.62 to 8.65 µs combined and 9.36 to 8.76 µs split.
Other workloads moved both ways. Original llc insertion rose from
530.75 to 563.67 µs and GCD rose from 5,831.65 to 6,154.38 µs.

The maximum combined / split ratio was 1.05 by thread CPU and 1.33
by elapsed time. Elapsed llc Fibonacci exceeded the C target at
4.03× combined and 3.38× split. Both corresponding CPU ratios were
below 1.60×. Multiple jobs competed for CPU 2 on this shared Linux
x86-64 Xeon Platinum 8573C. With 15 samples the P95 is the maximum.
These measurements do not establish stable tail latency.

## Source to object

Median child CPU milliseconds over three builds after one warmup,
using LLVM and Clang 19.1.7 and GCC 14.2. All C100 objects had zero
undefined symbols. The combined llc build spent 13% more CPU while
the combined full O2 build spent 6% less. Three observations offer
little precision on compilation costs.

| Layout | Pipeline | Text bytes before → after | CPU ms before → after |
| --- | --- | ---: | ---: |
| Kernels | llc | 5,008 → 5,040 | 86.21 → 88.97 |
| Kernels | Full O2 | 2,536 → 2,520 | 159.54 → 174.90 |
| Combined | llc | 4,000 → 4,048 | 76.74 → 87.02 |
| Combined | Full O2 | 2,776 → 2,616 | 158.71 → 149.22 |
| Split | llc | 4,496 → 4,528 | 83.99 → 91.57 |
| Split | Full O2 | 2,680 → 2,616 | 169.32 → 170.15 |

## Reproduce

Use the extracted standalone 0.147 stream compiler built from
`1a020701` as `before` and the 0.146 stage-zero binary as `zero`.
The raw data include the measured source hashes for the new
compiler and packer. The second compiler generation incorporates the
regenerated diagnostic formatter. Compare its self-emitted LLVM with
the direct input to its build.

```sh
set -eu
study=build/transfer
mkdir -p "$study"
compile_transfer_compiler() {
    "$1" --compiler <compiler/seed.c100 >"$study/compiler.ll"
    llc -filetype=obj -O=2 -o "$study/compiler.o" - <"$study/compiler.ll"
    ld -static -e _start --build-id=none --fatal-warnings -o "$2" "$study/compiler.o"
}
compile_transfer_compiler "$before" "$study/mid"
compile_transfer_compiler "$study/mid" "$study/after"
"$study/after" --compiler <compiler/seed.c100 | cmp - "$study/compiler.ll"
python3 bench/transform.py --zero "$zero" --before "$before" --after "$study/after" \
    --cpu 2 --rounds 15 --build-rounds 3 --json "$study/controls.json"
python3 bench/admission.py --before "$before" "$study/after" \
    --cpu 2 --rounds 21 --json "$study/matrix.json"
```

The [public ABI tests](../tools/test_seed_transform_native.py) compare
the integer admission policy with an independent exact interval oracle
for 51,416 inputs at llc O0, llc O2 and full O2. The physical probes
check protected pages, exact scratch capacity, late traps, unchanged
outputs on failure and the three source layouts on x86-64 and QEMU
AArch64. The [policy tests](../tools/test_seed_parallel_native.py)
also check the last available scratch cell with and without output.
