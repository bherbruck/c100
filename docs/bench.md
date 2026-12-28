# Benchmark a C100 source edit

```sh
build/c100 bench compiler/seed.c100 --replace '48 <= c' '49 <= c' \
    --samples 100 --warmup 10 --call digit 48
```

This command edits the lexer in memory. It accepts exactly one occurrence
of a nonempty byte string and a different replacement. It never writes
the source. Put project options `--root DIR` and `--locked PATH` before
`--call`. Choose a synchronous root function returning an integer or
boolean with at most 256 scalar arguments. Each call has a ten-million
instruction budget.

The [C100 coordinator](../tools/bench.c100) first asks for two independent
clean compilations and calls, edited then original. It alternates the two
snapshots, checking the return value against the corresponding clean call.
Every run uses the [compiler adapter](../bootstrap/bench.c) to re-read
imports, check the candidate with the previous baseline, lower it and
execute the selected function. The benchmark also accepts reversible
private helper additions and constant initializer edits under the
[editor rules](live.md#publication-and-reuse). Both directions must agree
with their own clean result. See the [measured helper insertions](../bench/extensions.md) for live, native and editor costs. Other interface changes, new import contents, a trap,
an invalid program or a mismatched result stop the run without a timing report.

`cold_us` lists original then edited latency. `times_us` contains the
measured cycles in order. The timer starts before loading the root bytes
into the new context and ends on return from interpreter evaluation.
It excludes process startup, reading the initial root file, constructing
the replacement, comparing results, retiring snapshots and formatting JSON.
See the [watch benchmark](../bench/seed-results.md) for filesystem and
native publication costs.

Both quantiles use nearest rank, including the lower middle sample for an
even sample count at p50. The default is 30 samples after three warm-up
edits. The limits are 1–256 measured edits and 0–64 warm-ups. Reuse
counts sum only the measured edits. Peak resident memory covers the
whole process, including cold runs and the coordinator.

With the 0.18 development build on Linux x86-64 under concurrent test
load, the command above measured 7.995 ms p50 and 11.095 ms p95.
The two cold checks and calls took 17.774 ms and 16.248 ms respectively.
Each edit rechecked one function and reused 262 semantic and IR bodies.
Peak resident memory was 39,196 KiB. Timings depend on machine load.
