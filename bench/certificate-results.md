# Proof construction and replay

Measured on `c100 0.19 (stage 0, x86_64-pc-linux-gnu)`. Each cell shows median / nearest-rank p95 in microseconds across 100 pairs. Each command runs in a new process.

| Evidence | Derive | Replay | Whole command |
| --- | ---: | ---: | ---: |
| Construct | 121.5 / 162.9 | 437.4 / 692.2 | 4389.9 / 6130.5 |
| Reuse | 0.0 / 0.0 | 490.0 / 637.8 | 3567.5 / 4496.1 |

The input alternates between divisors 2 and 66 in the [midpoint example](../examples/midpoint.c100). They map to the same slot. The first command constructs and checks evidence. The second adds a comment and requires a cache hit and identical certificate bytes. Derivation and replay include loading the corresponding C100 tool. Whole command time also includes process startup, ordinary verification, cache I/O and durable artifact writes. The fixed five-row derivation is small. Filesystem overhead can dominate the saving. No guards are removed.

Run `python3 bench/certificate.py --samples 100` from the source root.
