# Editor response on compiler source

Each server opens [the compiler](../compiler/seed.c100) once (86,173 bytes, 168 functions). Each cycle changes the digit predicate from 48 to 49, introduces an unknown name and repairs it to 48. Only in-memory text changes. Both modes use the same compiler caches.

Wall time in milliseconds from sending a prepared JSON message to decoding the diagnostics. Each cell after open is median / nearest-rank p95 over 30 cycles after 3 warm-up cycles. Open is a single sample after initialization. Bytes exclude framing.

| Update | Max change bytes | Open | Valid edit | Unknown name | Repair |
| --- | ---: | ---: | ---: | ---: | ---: |
| Full | 88,944 | 219.527 | 233.439 / 278.819 | 230.532 / 288.197 | 231.493 / 272.235 |
| Range | 283 | 257.078 | 6.053 / 8.008 | 3.093 / 4.885 | 4.657 / 7.384 |

Every successful edit and repair rechecked one function and reused 167 semantic results and IR bodies. Every rejected edit reported E0301 at the edited position. This measures the local protocol and checking, excluding editor rendering, disk writes and program execution.

Measured with `c100 0.13 (stage 0, x86_64-pc-linux-gnu)` on Linux 6.18.64 x86_64 using Python 3.12.14.

```sh
build/c100 rebuild
python3 bench/editor.py --samples 30 --warmup 3
```
