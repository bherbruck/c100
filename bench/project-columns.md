# Moving reused project bodies after a root edit

In the 1,027-function VM project, copying the reused token and instruction
columns in bulk reduced mean relocation time by 69%. Median edit to first
result fell by 17%, while p95 increased by 8%. Declarations took 24.04 ms
per edit after the change, compared with 13.31 ms for body processing
including relocation. The next opportunity is to avoid repeating declaration
work for unchanged dependencies.

The engine reuses the existing checked range operation. Unsupported ranges
still take the scalar path. Source offsets and instruction targets are
adjusted separately. The stable dependency graph, revision checks and
proof replay requirements are unchanged. The project_column_moves test
in tools/test_seed_live.py shifts bodies across five edits, checks trap
locations and exercises stale-import rollback in both engines.

## Measurements

Times in milliseconds, before → after. Median and nearest-rank p95 pool
wall times per edit. Relocation is the mean within the body phase. CPU
is mean user plus system time for an entire invocation including child
processes, cold checks, warmup and validation. VM commands timed 25 edits
each and native commands timed five.

| Project | Engine | Edits per build | Relocation | Median | p95 | CPU per command |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| examples/project | VM | 100 | 0.073 → 0.022 | 0.827 → 0.879 | 5.119 → 4.421 | 48.279 → 44.903 |
| 131 functions | VM | 100 | 0.997 → 0.324 | 7.726 → 7.002 | 26.573 → 27.006 | 142.238 → 134.171 |
| 1,027 functions | VM | 100 | 11.111 → 3.395 | 56.069 → 46.398 | 69.258 → 74.960 | 806.813 → 759.594 |
| 32 qualified calls | VM | 100 | 9.715 → 3.408 | 63.001 → 56.785 | 75.979 → 73.304 | 861.536 → 822.530 |
| Required certificate | VM | 100 | 11.473 → 4.001 | 182.363 → 183.043 | 256.782 → 207.508 | 2295.313 → 2266.227 |
| examples/project | Native | 10 | 0.019 → 0.023 | 87.038 → 85.897 | 95.709 → 91.913 | 315.966 → 314.338 |
| 131 functions | Native | 10 | 3.206 → 0.163 | 98.651 → 92.347 | 112.057 → 96.012 | 627.178 → 628.449 |

Both builds reused 1,026 bodies on every 1,027-function edit. Every guarded
edit replayed the supplied ordered-quotient certificate. Its median was
essentially flat. Each native 131-function edit emitted one function and
reused 130. The native phase alone averaged 88.96 ms after the change.
The native samples are small and command CPU barely changed. This shared
Linux x86-64 machine had a four-CPU quota and concurrent builds.

## Reproduction

Use the same 0.163 CLI for both runs. Starting from the 0.162 installation,
build the compiler from commits `3911d7c5` and `cecc04fe`. For each tree,
use `c100 dist --from .` with LLVM 19.1.7 and GNU ld 2.44. Use the resulting
`bin/c100-ir` in separate copies of the first distribution. These are
fixed-point compiler modules lowered with llc -O=2, without a separate
optimization pass. The [raw runs](project-columns.json) include both engine
hashes, phase totals, work counts and timing samples. Each pair reverses
the order of the previous pair. The example VM row uses pair-128.

```sh
run_pair() {
  taskset -c 4 python3 bench/project-reuse.py "$before" "$after" "$@"
}
for n in 128 1024
do
  run_pair --leaf-functions "$n" --pairs 4 --samples 25 --native-samples 0
done
run_pair --leaf-functions 1024 --pairs 4 --samples 25 --native-samples 0 --qualified-calls 32
run_pair --leaf-functions 1024 --pairs 4 --samples 25 --native-samples 0 --quotient
run_pair --leaf-functions 128 --pairs 2 --samples 5 --native-samples 5 --llc "$C100_LLC" --ld "$C100_LD"
```
