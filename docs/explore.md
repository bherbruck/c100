# Exploring task schedules

Use the checked interpreter to repeat an async entry under different scheduling choices. The entry takes no parameters and returns `i32` or `u32`. Exploration always supplies a finite script of bytes. With no script, reads reach EOF.

```sh
build/c100 schedule examples/async.c100 answer --seed 1 --runs 32
build/c100 schedule examples/cancel.c100 race --input-hex 2a --save build/race.json
build/c100 schedule examples/cancel.c100 race --replay build/race.json
```

The [C100 coordinator](../tools/schedule.c100) runs in the installed compiler. It needs the bundled `std.json` and `std.utf8` modules. It uses no Python, Make, Clang or child processes. The [host adapter](../bootstrap/explore.c) checks arguments, provides two private trace slots and runs each candidate in a fresh executor. The source under test has no access to the coordinator's host calls.

## Selecting runs

| Option | Meaning |
| --- | --- |
| `--root DIR` | Resolve the tested program's imports under this root |
| `--seed N` | Initial unsigned 64-bit seed, default 0 for FIFO |
| `--runs N` | Try 1 through 1,000 consecutive seeds, default 1 |
| `--steps N` | Dispatch budget per run, from 1 through 10,000, default 10,000 |
| `--input-hex HEX` | Up to 32,768 bytes as pairs of hexadecimal digits |
| `--shrink` | Try to reduce a failed check or trap |
| `--save PATH` | Create a new file containing the final trace, refusing to overwrite an existing path |
| `--replay PATH` | Regenerate and compare an existing trace using its own seed, input and budget |

Seeds advance by one with wraparound after 18446744073709551615. Every trial gets ten million interpreter instructions. The coordinator stops on the first trap, failed check or exhausted budget. The run series and shrink trials all use the same source revision. The instruction and dispatch budgets bound the in-process executor. There is no separate wall-clock subprocess timeout.

The JSON report contains `runs`, `reductions` and `trace`. The run count excludes shrink trials. The trace is the same record produced by `run --async FUNCTION --trace`. Its status is `complete`, `limit`, `property` for a failed check, or `trap`. A completed function's return value is recorded as data, including a nonzero return value.

## Shrinking and replaying a failure

Shrinking first tries dropping power-of-two suffixes from the byte script. It then tries clearing each set seed bit from most to least significant and finally tries FIFO. A reduction must preserve the status, trap code and byte span. A seed change must also use no more dispatches. The search is greedy and can leave a smaller witness undiscovered.

For replay, pass the same file and function with `--replay` and optionally `--root`. Omit all other exploration options. The coordinator reads a regular UTF-8 JSON file of at most 2,000,000 bytes. It checks the witness with [std.json](json.md) and requires a matching function, a valid hexadecimal input string and in-range integer values for the budget and seed. The JSON validator allows at most 64 levels of nesting.

Replay prints `reproduced` and the newly generated `trace`. It compares the entire record, including the source revision, ABI, target, dispatch sequence, queue choices, simulated clock, input consumption, cancellation count and result. Object member order and whitespace do not matter. Array order and value types do. The witness supplies data only.

| Exit | Interpretation |
| --- | --- |
| 0 | All requested runs completed, or replay matched even if the recorded program trapped |
| 1 | A source error, an incomplete run or a replay mismatch |
| 2 | Invalid options, an unusable witness, a file error or a tool failure |

Run `python3 tools/test_explore.py build/c100` to compare output and saved witnesses against the [independent Python implementation](../tools/schedule.py). The test runs the installed command with an empty search path and covers maximum inputs, full-width seeds, shrinking, replay edits and concurrent saves.
