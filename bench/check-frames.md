# Issue 4 frame thresholds in the standalone compiler

The standalone 0.126 engine rejected the 2,400-slot byte-sum fixture
with E0200. Each synchronous check retained temporary storage after
consuming its Boolean. The compiler at `c567791` releases that storage
after each assertion. The same source now passes through all six
sizes. Async spill charges and the limit of 1,024 temporary slots
within a function still apply.

The three counts measure different things. Stage zero assigns 353
logical slots to the unpadded transform and one to each added
`#check(true)`. Its count determines the ABI scratch charge. The
standalone instruction listing shows 20 local slots at every size.
The checker also tracks temporary expression storage. Reusing that
storage leaves the ABI charge intact. At 2,400 logical slots the
transform still requires 2,401 cells before charging callees and
slice copies.

## Combined byte sum

Elapsed microseconds per call and text bytes. Each compiler reported
12,781,826 and left no undefined symbols. Both compilers ran in
randomized order on CPU 3 of a shared Linux x86-64 host. Scheduling
delays affected the high percentiles. The [31-round results](check-frames.json)
record individual samples, tool and source hashes and object metadata.

| Logical slots | Stage zero median | Standalone median | Standalone p95 | Stage zero text | Standalone text |
|---:|---:|---:|---:|---:|---:|
| 353 | 10.494 | 10.405 | 94.197 | 4989 | 2424 |
| 1023 | 10.979 | 11.136 | 96.827 | 11245 | 2424 |
| 1024 | 11.083 | 10.598 | 53.236 | 11261 | 2424 |
| 1025 | 11.416 | 10.019 | 73.853 | 11261 | 2424 |
| 1152 | 11.556 | 10.667 | 91.205 | 12669 | 2424 |
| 2400 | 11.000 | 10.555 | 52.155 | 26397 | 2424 |

The [transform suite](../tools/test_seed_transform_native.py) compares
the generated budget against the independent stage-zero count at
every threshold. It runs the byte sum on x86-64 and emulated AArch64
at O0, codegen O2 and full O2. A separate fixture writes output
before a late failing assertion. It checks exact scratch, one cell
short, result rollback and boundary sentinels at every setting.
[Short calls and compile costs](admission.md) are measured separately.

The [call site study](inline.md) compares three inlining choices on
the same checked IR and repeats the full workload suite.

## Reproduction

Use the benchmark harness from `e644359`. For this comparison the cold
reference used 0.126 at `723a259`. A private copy of its standalone
installation used `c100-ir` built from `c567791` with LLVM 19.1.7 at O0
for the compiler itself. Applications used the full O2 pipeline.

```sh
python3 bench/combined_scale.py --slot-reference "$ZERO" --compiler cold "$ZERO" --compiler scoped "$CLI" --rounds 31 --cpu 3 --json build/scale.json
```
