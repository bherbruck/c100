# Native executable cache measurements

INTEL(R) XEON(R) PLATINUM 8573C, Linux x86_64, Python 3.12.14.
c100 0.11 (stage 0, x86_64-pc-linux-gnu), Debian clang version 19.1.7 (3+b1), `--opt 2 --cache DIR`.
Each program uses 1 warm-up and 20 measured trials for each of the four phases.

Build times are median / nearest-rank p95 in milliseconds. The ratio divides the empty-cache median by the first-hit median. Sizes refer to the original program.

| Input | Empty cache | Hit | Edited miss | Restored hit | Cold / hit | ELF bytes | Record bytes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `examples/json_tokens.c100` | 737.409 / 873.226 | 21.954 / 25.671 | 721.440 / 865.196 | 23.171 / 25.079 | 33.59× | 66408 | 1122371 |
| `tools/discover.c100` | 214.004 / 301.823 | 2.887 / 3.618 | 196.662 / 289.700 | 2.925 / 4.474 | 74.14× | 41664 | 227830 |

Each trial starts with a fresh cache directory. Each build starts a separate compiler process and writes a new executable path. Timings include startup, checking, LLVM IR generation, cache access and publication, plus Clang and linking on misses. The benchmark leaves the OS page cache in place.

The JSON example validates a document and checks its token stream. The discovery tool uses its ordinary stub implementations without a host bridge. Their expected exit statuses are 0 and 1 respectively. Editing the final return changes each status to 42, then restoring the original source restores its previous status.

Source writes, record inspection, byte comparisons and execution are outside the timed interval. Both hits must match the original executable byte for byte. The edit must produce different bytes and add a second record. Existing records must retain their identities, sizes and modification times. Every run must match the expected exit status and have empty stdout and stderr.

## Standalone Linux x86-64 builds at 0.96

With [the installed cache](../docs/build-cache.md#standalone-builds),
the median first hit took 268 ms for JSON tokens and 170 ms for
discovery. Ordinary uncached builds took 514 ms and 184 ms respectively.
The discovery timings overlap substantially. Neither result implies a
speedup for every edit. Misses include extra snapshot, lock and record
work and took longer than ordinary builds. Hits still run the frontend,
verify the dependency lock, identify tools and check the executable.

This run used compiler source `642f184` on CPU 3 of a shared host while
other validation jobs ran. The small sample makes p95 the slowest
observation in each column. Repeat on your machine with `CLI` set to
the absolute path of the installed `bin/c100` executable.

```sh
taskset -c 3 python3 bench/cache.py --standalone --compiler "$CLI" --samples 11
```

INTEL(R) XEON(R) PLATINUM 8573C, Linux x86_64, Python 3.12.14.
c8b2eb3edafb5f93e8b56493920ab96b94578189c6c42b554c9e99c231c5e745, {"schema":1,"pipeline":"default<O2>","llc":"19.1.7","opt":"19.1.7","level":2}, `--opt 2 --cache DIR`.
Each program uses 1 warm-up and 11 measured trials for each phase.

Build times are median / nearest-rank p95 in milliseconds. The ratio divides the empty-cache median by the first-hit median. Sizes refer to the original program.

| Input | Empty cache | Hit | Edited miss | Restored hit | Uncached | Cold / hit | ELF bytes | Record bytes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `examples/json_tokens.c100` | 628.508 / 1010.093 | 268.336 / 596.348 | 630.798 / 1228.887 | 276.734 / 430.183 | 514.186 / 755.039 | 2.34× | 14928 | 341143 |
| `tools/discover.c100` | 231.179 / 306.273 | 169.798 / 219.455 | 258.523 / 350.425 | 146.048 / 357.840 | 184.325 / 311.573 | 1.36× | 8912 | 49933 |

Each trial ends with an uncached build on the restored source. Its executable must match the cold and warm outputs byte for byte. The compiler identifier hashes the launcher, planner and compiler in that order.

Each trial starts with a fresh cache directory. Each build starts a separate compiler process and writes a new executable path. Timings include startup, checking, LLVM IR generation, cache access and publication, plus LLVM optimization, code generation and linking on misses. The benchmark leaves the OS page cache in place.

The JSON example validates a document and checks its token stream. The discovery tool uses its ordinary stub implementations without a host bridge. Their expected exit statuses are 0 and 1 respectively. Editing the final return changes each status to 42, then restoring the original source restores its previous status.

Source writes, record inspection, byte comparisons and execution are outside the timed interval. Both hits must match the original executable byte for byte. The edit must produce different bytes and add a second record. Existing records must retain their identities, sizes and modification times. Every run must match the expected exit status and have empty stdout and stderr.
