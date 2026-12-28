# Editor latency on identical compiler edits

Both installations open the same 0.17 [compiler](../compiler/seed.c100)
with 145,498 bytes and 247 functions. Each cycle changes the lower bound
in `digit`, introduces an unknown name and repairs the original source.
The [client](editor_compare.py) checks the diagnostic and location on
failure. Each valid edit and repair rechecks one function and reuses 246
semantic results and IR bodies.

These are local LSP wall times from sending prepared JSON to decoding
the diagnostics. Each cell shows median / nearest-rank p95 in milliseconds.
Open is one sample per server. The order of the two installations reverses
every round. Both installations use the C100 rebuild command on Linux
x86-64. Other tests were running on the same machine.

## Full and ranged changes

Four fresh servers per version and mode, one warm-up cycle and five
measured cycles each. The maximum change size excludes framing.

| Compiler | Sync | Max bytes | Open | Valid edit | Unknown name | Repair |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `0.16` | Full | 149,877 | 639.368 / 670.575 | 637.559 / 708.867 | 685.854 / 769.231 | 678.477 / 767.818 |
| `0.16` | Range | 282 | 643.736 / 1334.679 | 13.618 / 46.433 | 6.001 / 24.574 | 9.410 / 22.296 |
| `0.17` | Full | 149,877 | 59.133 / 80.771 | 27.148 / 48.415 | 12.345 / 35.232 | 21.490 / 38.312 |
| `0.17` | Range | 282 | 35.049 / 68.906 | 20.947 / 57.843 | 5.368 / 34.477 | 9.596 / 42.974 |

## Ranged changes with CPU affinity

The first run showed slower ranged edits in 0.17. A longer repeat on
one logical CPU used six servers per version, three warm-up cycles and
20 measured cycles each. Both versions were near 10 ms median. The
full-document improvement comes mainly from avoiding repeated scans
of large text fields. There is no clear speedup for small ranged edits.

| Compiler | Sync | Max bytes | Open | Valid edit | Unknown name | Repair |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `0.16` | Range | 282 | 453.152 / 719.510 | 9.891 / 13.901 | 4.687 / 7.479 | 7.285 / 10.002 |
| `0.17` | Range | 282 | 22.776 / 26.827 | 9.735 / 14.180 | 4.129 / 5.767 | 6.933 / 10.415 |

## Reproduction

Keep each compiler beside its matching standard library and tools.
From the 0.17 root, set `OLD` to the absolute path of the 0.16 binary
from commit `da0dabc`. Choose an available logical CPU for the second run.

```sh
build/c100 rebuild
python3 bench/editor_compare.py --samples 5 "$OLD" build/c100
taskset -c 4 python3 bench/editor_compare.py --mode Range --rounds 6 --warmup 3 --samples 20 "$OLD" build/c100
python3 tools/test_lsp.py build/c100 "$OLD"
```
