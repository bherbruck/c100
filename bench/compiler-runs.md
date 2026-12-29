# Reusing byte comparisons during a compiler edit

A large reload already compares the previous and current bytes while
finding a region to lex again. Passing those verified intervals into
the semantic reuse planner reduced its mean elapsed time for both
edits. The overall time to first result improved less. P95 and CPU
time increased for the instruction edit.

| Edit | Mean plan ms | Median edit ms | P95 edit ms | Mean edit CPU ms |
|---|---:|---:|---:|---:|
| Replace a literal | 21.02 → 8.10 | 224.65 → 211.88 | 505.64 → 370.29 | 163.6 → 152.0 |
| Add an instruction | 18.60 → 9.96 | 382.49 → 380.06 | 528.42 → 568.42 | 184.4 → 187.2 |

Both compilers checked 52 functions and reused 2,413. They returned
the same values on every call, rejected an unresolved name and retained
the previous result after rejection. Reuse still requires matching
declarations and a compatible checked body. The [raw observations](compiler-runs.json)
include source and engine hashes, individual edit times and phase totals.

## Reproduce

Use standalone installations built with LLVM 19.1.7 llc at O2 and
GNU ld 2.44 from `3dd8192a` and `1feba15f`. Set BEFORE and AFTER to
the installation directories. Use the same compiler input in both.
The tested Linux x86-64 Xeon Platinum 8573C shared CPU 1 with other
builds. Scheduling delays affect the wall times.

```sh
git show 3dd8192a:compiler/seed.c100 > build/fixed.c100
for edit in literal instructions
do
  taskset -c 1 python3 bench/live-compiler.py "$BEFORE/bin/c100-ir" \
    "$AFTER/bin/c100-ir" build/fixed.c100 --rounds 25 --edit "$edit" \
    --reuse-both --edit-cpu
done
for expr in '49 <= c' '48+1 <= c'
do
  for root in "$BEFORE" "$AFTER" "$AFTER" "$BEFORE"
  do
    taskset -c 1 "$root/bin/c100" bench build/fixed.c100 \
      --replace '48 <= c' "$expr" --samples 13 --warmup 2 --call digit 48
  done
done
```

The first command measures reload through interpreted execution in
25 randomized pairs after two warmups. CPU includes reaped child
processes. The second measures planning separately, summing
`phase_totals_us.plan` over the two sessions per compiler and dividing
by 26. The timing windows differ, so the phase and end-to-end columns
cannot be subtracted from one another.
