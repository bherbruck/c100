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
