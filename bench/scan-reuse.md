# Where a single compiler edit spends time

The [phase report](../docs/bench.md) measures each edit through its first
interpreted result. A change to the lower bound in the compiler's
`digit` predicate rechecked one function and reused 466 checked bodies
and 466 IR bodies. The verifier still walked those bodies to look for
mandatory directives.

The new implementation records when a completed scan found no
`#prove`, `#decreases` or nested function. Only a semantically reused,
byte-identical block can carry that fact forward. Termination promises,
tasks, specializations, host replacements, explicit reports, strict
proofs and time-limited proofs still take the full path. The numerical
gate runs before this decision. The [regression](../tools/test_semantic_cache.py)
introduces an invalid directive, retries with a valid one and changes
a dependency to invalidate it. Both cold and live checks must reject
the same edits and preserve the previous callable version.

## Paired runs

[Raw samples](scan-reuse.json) contain 124 measured edits for each
compiler. Values are median and nearest-rank P95 in milliseconds.

| Measurement | Before | After |
| --- | ---: | ---: |
| Edit through first result | 43.446 / 76.226 | 29.749 / 67.708 |
| Calling thread CPU | 11.798 / 14.443 | 9.758 / 11.553 |
| Parse and imports | 6.782 / 32.614 | 3.394 / 26.938 |
| Check | 16.995 / 45.452 | 15.831 / 45.308 |
| Verify and compare interfaces | 6.423 / 31.040 | 0.423 / 27.715 |
| Lower | 1.654 / 17.116 | 1.289 / 3.421 |

Median thread CPU fell 17%. Type and loan checking, including rebinding
reused bodies, still accounts for the largest median elapsed interval.
The machine was also running other release checks. Scheduling affected
elapsed measurements, including phases untouched by the change.
Separate medians do not add up to an end-to-end median. These results
do not cover filesystem events, native patch compilation or link time.

## Reproduce

Use Linux x86-64 and GCC 14. Build separate worktrees at `a192d6d`
(before) and `d183412` (after) using
`make CFLAGS='-O2 -g -Werror' all`. Both have the same seed and the same
timers. Run the command below in each worktree, alternating the order
before/after, after/before, before/after, after/before. Each invocation
makes both cold reference calls and checks every measured result.
Choose an available logical CPU and use it for all runs.

```sh
taskset -c 4 build/c100 bench compiler/seed.c100 \\
  --replace '48 <= c' '49 <= c' --samples 31 --warmup 5 --call digit 48
```

Concatenate each compiler's four distributions in sample order. Sort
each metric independently. Read ranks 62 and 118, counting from one.
