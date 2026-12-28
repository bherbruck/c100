# Incremental type checking on task edits

Two paired runs compare [0.31](https://github.com/bherbruck/c100/commit/07f77c4)
with [ordered header and task replay](https://github.com/bherbruck/c100/commit/1661b68).
The edited async leaf yields once and returns either 42 or 43 to the root.
Each additional function creates a cold call, spawns it in a scope and
joins it. Those siblings take part in checking but do not execute.
The same drivers also edit the 0.31 compiler lexer and language server.

Times below are median / p95 microseconds from loading the replacement
bytes through the first interpreted result. Each column pools two
100-edit runs in the order before, after, after, before. Each process
starts with two clean reference runs and discards ten warmups. The C100
[coordinator](../docs/bench.md) checks every answer against the corresponding
clean result. Times exclude process startup, file watching and retirement.
Quantiles use nearest rank. The [first run](task-replay.json) and
[repeat](task-replay-repeat.json) include all samples, both cold times,
peak process RSS, reuse counts and driver and source hashes.

| Source | First before | First after | Repeat before | Repeat after |
| --- | ---: | ---: | ---: | ---: |
| 2 async functions | 4 / 4 | 4 / 4 | 4 / 4 | 4 / 4 |
| 100 | 219 / 293 | 178 / 258 | 217 / 292 | 178 / 242 |
| 1,000 | 3,869 / 7,774 | 3,309 / 7,553 | 3,634 / 4,065 | 3,086 / 5,783 |
| 4,000 | 20,874 / 25,190 | 16,181 / 19,075 | 16,789 / 17,895 | 13,434 / 14,674 |
| Compiler | 8,687 / 12,597 | 9,149 / 12,044 | 6,428 / 7,639 | 6,250 / 10,444 |
| Language server | 2,256 / 6,216 | 2,136 / 6,126 | 2,159 / 2,378 | 2,103 / 2,905 |

The async cases went from checking every body to checking one and
replaying the others. Both drivers reused all unchanged IR. The two
real edits already reused 368 and 80 type checks respectively. The
compiler median moved in opposite directions in the two runs. P95
increased on the repeat for both real programs and the 1,000-function
case. Other tests ran concurrently. These figures do not establish a
general speedup on compiler sources.

## Where time goes

Replaying task types alone made little difference. In an instrumented
4,000-function run, name matching and replay took about 4.0 ms and a
second interface walk took about 1.0 ms. Comparing ordered headers and
passing the exact comparison result through the same update reduced
those steps to about 2.6 ms and under 0.02 ms. Changes to header order
or inputs take the dependency path. Saved slots, closures and inferred
effects still have separate compatibility checks.

Reconstructing the tree still took about 3.2 ms and the full ownership
and suspension checks about 2.4 ms. The checker rebuilds call edges and
task handles even in replayed bodies. The previous and candidate trees
remain separate. Peak process memory was about 112 MiB for 4,000 tasks
in both versions. The component times came from temporary monotonic
clock probes in a separate build. The paired measurements above use
uninstrumented release builds.

## Reproduce

Build the two commits in separate source directories using
`sh bootstrap/stage0.sh --release` with GCC 14.2. Set OLD and NEW to
the respective roots. From the checkout containing the
[comparison script](task_replay.py), choose an available logical CPU
and run the command twice with different output names. The measurements
used CPU 2 on a Xeon Platinum 8573C, Linux x86-64.

```sh
python3 bench/task_replay.py --before "$OLD/build/c100" --source-root "$OLD" \
    --compiler "$NEW/build/c100" --cpu 2 --json build/task-replay.json
```
