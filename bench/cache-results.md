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
