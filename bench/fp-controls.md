# Experiment with strict floating-point control reads

The direct x86-64 backend keeps its current checks. An alternative
addressing mode shrank the mesh object by 107 bytes at full O2 but
gave mixed timings. For the nonplanar 8,192-face mesh it took 1.5%
more thread CPU time at full O2 and 1.4% less with llc alone.

## Why the checks matter

A reached operation must report T0014 at its own span when the
floating-point controls are incompatible. An entry check can incorrectly
reject a skipped operation or mask an earlier failure. A check reused
across a trusted foreign call can miss a control change, even in a
second iteration of the same loop. The [boundary tests](../tools/test_seed_import_native.py)
exercise independent MXCSR and x87 mode changes after a successful
iteration, sticky flags, a skipped operation, trap ordering, rollback of
a staged write and recovery after restoring the controls.

The experiment leaves every dynamic check in place. The baseline
asks LLVM for two pointer registers addressing local variables. The
trial declares typed memory outputs so that `stmxcsr` and `fnstcw`
can address the stack slots directly. Both versions retain the same
side-effect annotation, memory clobber, instructions, masks and failure
branches. The [runner](fp_controls.py) changes exactly one line of the
emitted helper in a temporary module. This produced byte-identical
modules to a separately tested compiler variant for both workloads.

## Measurements

Median thread CPU microseconds per public call, baseline → trial.
The [raw samples](fp-controls.json) are nanoseconds per call. Fast
uses llc at O2. Full O2 first applies LLVM's default O2 passes.

| Workload | Fast | Full O2 |
| --- | ---: | ---: |
| Single point | 8.21 → 8.11 | 7.91 → 7.83 |
| 512 points | 76.28 → 76.62 | 52.03 → 52.45 |
| Two triangles | 10.15 → 10.01 | 9.75 → 9.92 |
| 64 triangles | 30.42 → 29.89 | 23.18 → 23.04 |
| 512 triangles | 155.49 → 155.67 | 123.14 → 115.88 |
| 8,192 triangles | 2,343.74 → 2,311.09 | 1,772.31 → 1,798.94 |
| Invalid first index, 8,192 triangles | 237.21 → 234.07 | 207.09 → 215.95 |

The 512-triangle improvement at full O2 did not carry over to larger
meshes. Even the invalid first index case moved by 4.3% at full O2.
That case exits before any geometry or floating-point operation, so it
also shows the variability in staging, layout and host load. The
measurements include the Python call and ABI checks. They cannot
isolate the cost of a single control read.

The JSON `text` arrays contain object text bytes for the [affine](geometry.md)
and [mesh](mesh-views.md) workloads respectively. Full O2 changed from
2,021 to 1,998 bytes for affine and 7,113 to 7,006 bytes for mesh.
Fast changed from 4,128 to 4,112 and 8,112 to 8,096 bytes respectively.

## Reproduce

Use the installed 0.143 stream compiler from `18e47ab`, LLVM 19.1.7
and GNU binutils 2.44. The recorded run used CPU 3 on a shared Linux
x86-64 Xeon Platinum 8573C host. Choose an available CPU.

```sh
nice -n 3 python3 bench/fp_controls.py \
    --stream build/c100-ir-linux-x86_64/bin/c100-ir \
    --cpu 3 --rounds 31 --json build/fp-controls.json
```

Both workloads run their complete output and guard checks before
timing. Each row has three warmup batches and 31 measured pairs with
randomized order using seed 846. The runner verifies buffers after
each batch. Timing is separate from CI correctness checks.
