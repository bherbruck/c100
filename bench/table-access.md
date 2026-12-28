# Compiler table access and edit latency

The Linux x86-64 compiler chose its 13-bank or 23-bank table limit
from the active interface on every read and write. It now makes that
choice once after argument processing. The index and bank still have
independent unsigned bounds checks. [Boundary probes](../tools/test_seed_stream.py)
test every mode through 149 and both extremes at O0 and O2.

## Measurements

Both binaries edited the same 2,145,118-byte compiler at `deee7d9`.
Changing the lower bound in `digit` checked 200 functions and reused
1,622. Every first result matched the cold execution. The invalid edit
in the paired run reported E0301 and preserved the prior result.
[Raw timings and digests](table-access.json) were collected under
concurrent release builds on a four-CPU Linux x86-64 machine with
LLVM 19.1.7 and GNU ld. Scheduling delays affect both elapsed runs.

| Metric | Before | After |
| --- | ---: | ---: |
| Paired edit median, 11 samples each | 506 ms | 436 ms |
| Paired edit p95 | 622 ms | 573 ms |
| Paired run cold start | 955 ms | 836 ms |
| Paired run rejected edit | 440 ms | 418 ms |
| Peak process RSS | 42,060 KiB | 42,340 KiB |
| Installed bench median, 20 edits each | 855 ms | 616 ms |
| Installed bench p95 | 1,168 ms | 904 ms |
| Median CPU for a cold index | 816 ms | 653 ms |
| Median CPU for a cold check | 828 ms | 683 ms |
| Median CPU for LLVM emission | 1,038 ms | 851 ms |

The paired median fell 13.8%. In the separate installed sessions the
new engine averaged 302 ms resolving calls, checking and relocating
bodies, 161 ms scanning and 128 ms checking declarations per edit.
The full scan and body processing still dominate this workload.
The LLVM emission comparison matched all 10,885,803 bytes. Text size
grew by 13 bytes and writable data by four bytes. These measurements
cover the compiler and its interpreter. They exclude native linking.

## Reproduce

Use the standalone compiler built from `deee7d9` as C100_IR and two
copies of that installation in `control` and `installed`. Both
compilers execute the same C100 frontend at `cfcc31a`. Only the
second executable contains the new table adapter emitted by the first.

```sh
set -eu
git show deee7d9:compiler/seed.c100 >source.c100
git show cfcc31a:compiler/seed.c100 >candidate.c100
previous=$C100_IR
for dir in control installed; do
    "$previous" --compiler <candidate.c100 >engine.ll
    llc -O=2 -filetype=obj -o engine.o - <engine.ll
    ld -static -e _start --build-id=none --fatal-warnings -o "$dir/bin/c100-ir" engine.o
    previous=$dir/bin/c100-ir
done
a=control/bin/c100-ir
b=installed/bin/c100-ir
size "$a" "$b"
for trial in 1 2; do
    for dir in control installed installed control; do
        "$dir/bin/c100" bench source.c100 --replace '48 <= c' '49 <= c' \
            --samples 5 --warmup 2 --call digit 48
    done
done
python3 bench/scope_lookup.py "$a" "$b" source.c100 --rounds 2
python3 bench/live-compiler.py "$a" "$b" source.c100 --rounds 11 --reuse-both
```

The installed reports use nearest ranks 10 and 19 over each engine's
20 concatenated observations. The paired test randomizes order and
includes client communication. Its p95 is the largest of 11 observations.
