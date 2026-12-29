# Avoiding redundant declaration scans

For each source snapshot the compiler binds imports, then collects local
type names. The scope head is the last name bound or zero. Every import
qualifier precedes the first declaration, so a head before that declaration
means the module has no local types. The layout, alias and definition
passes can omit their walks of that module. Structural checks still run
during type collection. Every signature, template, constant, contract and
sequence keeps its usual pass. Imported types still resolve in the module
that declares them.

The live test `project_local_types` starts sessions with and without a
local alias in the middle of a three-module graph. It checks that a
recursive alias is reported at its original byte range, a change to the
published type set is rejected, and a subsequent compatible edit works.
Both the interpreter and native engine keep the last good revision callable.

## Results

In both paired runs on the 1,027-function project, skipping empty passes
saved about 4% of command CPU. The effect varied on other inputs. With
32 qualified calls the first comparison cost 2% more CPU, and the larger
repeat cost 4% less. The required-proof case remained expensive. Both
compilers replayed the supplied certificate on every measured edit.

Milliseconds before → after. Declarations are the average time per edit
for the declaration phase, including loading dependencies. Median and
nearest-rank p95 pool edit-to-first-result wall times. CPU is the average
user plus system time per command, including cold checks, warmup, validation
and child processes. Runs shared a Linux x86-64 host with a four-CPU quota
and concurrent builds. The native measurements include only ten edits per
build. These timing differences are observations on that machine.

| Project | Engine | Edits per build | Declarations | Median | p95 | Command CPU |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| examples/project | VM | 100 | 0.453 → 0.237 | 0.712 → 0.726 | 6.137 → 6.149 | 44.400 → 43.130 |
| 131 functions | VM | 100 | 2.669 → 2.347 | 7.204 → 6.955 | 22.161 → 20.956 | 125.689 → 114.906 |
| 1,027 functions | VM | 100 | 25.363 → 22.352 | 45.282 → 43.788 | 75.398 → 63.632 | 778.471 → 744.013 |
| 32 qualified calls | VM | 100 | 21.372 → 21.751 | 40.841 → 43.377 | 65.168 → 66.853 | 725.389 → 742.241 |
| Required certificate | VM | 100 | 93.907 → 95.778 | 225.154 → 224.719 | 286.901 → 287.898 | 2068.864 → 2111.593 |
| examples/project | Native | 10 | 0.172 → 0.151 | 117.530 → 119.587 | 142.766 → 133.042 | 308.798 → 298.880 |
| 131 functions | Native | 10 | 1.648 → 1.605 | 154.792 → 136.082 | 276.332 → 244.080 | 641.677 → 619.612 |
| 1,027 functions, repeat | VM | 200 | 21.399 → 19.219 | 40.889 → 37.627 | 69.889 → 61.750 | 782.322 → 751.274 |
| 32 qualified calls, repeat | VM | 200 | 21.824 → 19.036 | 43.603 → 40.224 | 73.974 → 63.419 | 814.870 → 786.241 |

## Reproduction

Use the same [build and benchmark procedure](project-columns.md#reproduction)
with compiler sources from `8023fe95` and `8e6a4727`. Use the 0.163
launcher from `3911d7c5` for both. The [raw observations](project-scans.json)
contain the SHA-256 of each compiler and all phase totals. Repeat the two
large VM comparisons with eight pairs on logical CPU 3.

```sh
for calls in 0 32
do
  taskset -c 3 python3 bench/project-reuse.py "$before" "$after" \
    --leaf-functions 1024 --pairs 8 --samples 25 --native-samples 0 \
    --qualified-calls "$calls"
done
```
