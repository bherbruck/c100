# Project edits with a required quotient certificate

Both the VM and native workers now check two of 132 bodies for an
edit to the entry. They reuse 130 checked bodies and instructions,
check the edited function and the certified midpoint again, then
replay the supplied certificate. Neither build reused a proof.
Both native builds emitted one body and reused 131 on each edit.

Times in milliseconds compare before → after. Median and p95 are
nearest ranks over all edit-to-first-result samples in two runs per
build. CPU is the mean user and system time for the entire command
including children, two cold calls, one warmup edit and validation.

| Engine | Edits per build | Checked per edit | Median | p95 | CPU per command |
| --- | ---: | ---: | ---: | ---: | ---: |
| VM | 38 | 132 → 2 | 46.038 → 32.383 | 75.388 → 67.478 | 310.891 → 237.478 |
| Native | 10 | 132 → 2 | 189.291 → 192.272 | 279.538 → 211.716 | 695.395 → 694.578 |

VM body time averaged 24.016 → 10.260 ms per edit. Planning rose from
0.002 to 0.697 ms. Declarations, including import loading, averaged
16.847 ms after the change. Native body time fell from 22.219 to
10.612 ms, but the native phase still averaged 140.691 ms. The native
median rose by about 1.6%. These measurements used unoptimized compilers
with concurrent builds on a shared Linux x86-64 host with a four-CPU
quota. The small native sample and scheduling noise limit timing
conclusions. The work counts held across every run.

## Reproduction

Use the [transitive project setup and compiler rebuild commands](project-reuse.md#workloads-and-reproduction)
with the launcher from `2d22ab9` in both installations. The before
compiler source is `bbe4c9f:compiler/seed.c100` and the after source is
`2d22ab9:compiler/seed.c100`. This measurement used LLVM 19 and GNU ld.

```sh
python3 bench/project-reuse.py before/bin/c100 after/bin/c100 \
    --quotient --pairs 2 --samples 19 --native-samples 5 > pairs.json
```

The driver adds a guarded midpoint to the entry module and issues its
certificate once with the before compiler. All runs use that file with
the ordered-quotient-v1 selector. The edit changes `step(x)+2` to
`step(x)+4` and back. Calling `entry(39)` must alternate between 42 and
44. [Raw measurements](guarded-reuse.json) include phase totals, work
counts, compiler hashes and individual samples. The installed CLI tests
also cover changed divisors, a second contract, asynchronous code,
edited proof text and stale lock inputs.
