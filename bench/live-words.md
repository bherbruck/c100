# Comparing the compiler source during edits

The standalone interpreter compares the candidate source with the prior
snapshot before reusing checked instructions. A byte loop crossed the
runtime interface for each byte of every eligible body. The C100 loop
now requests eight bytes per comparison on the single-file path.
The Linux adapter compares two unaligned words after checking both
offsets against both the mapping capacity and the corresponding file
length. It can decline the request. The C100 loop then compares bytes,
as it does for short tails, older adapters and graphs with module
boundaries. A hash match never authorizes reuse.

The [paired results](live-words.json) time a reload through the first
interpreted call of `digit(48)` over the compiler at `2ae9879`
(2,662,626 bytes). Every edit checked 46 of 1,978 functions and reused
1,932. Both builds rejected an unresolved name and kept the old result.
The new compiler won 24 of 31 pairs. Its median fell 15.1% and p95 fell
10.2%. The process high-water mark was 48,120 KiB in both runs.

| Engine | Median ms | P95 ms | Cold ms | Invalid edit ms |
|---|---:|---:|---:|---:|
| 2ae9879 | 734.92 | 872.05 | 1,958.48 | 937.10 |
| c93bf07 | 624.03 | 783.04 | 1,508.69 | 691.19 |

Cold and rejected edits have one observation each. This workload changes
a digit without changing token count. It measures one CPU on a shared
host during release testing.

## Separating the phases

The installed benchmark command recorded [before](live-words-before.json)
and [after](live-words-after.json) runs of 11 edits each. The mean time
spent planning reuse fell from 59.15 to 36.80 ms. Other phases varied
considerably. The new run spent 175.42 ms lexing, 201.72 ms processing
declarations and 301.90 ms on bodies including 140.87 ms relocating
instructions. These runs were consecutive and unpaired. Their overall
medians went in the opposite direction, from 498.95 to 720.74 ms.
Scheduling and the remaining work on unchanged functions make the
paired trial more useful for the overall comparison.

## Reproduction

Use the standalone 0.126 installation, LLVM 19.1.7 and GNU ld. Set
`release` to the absolute installation directory. The first generation
updates the runtime adapter. The second rebuilds with that adapter.

```sh
set -eu
mkdir -p build/words
cd build/words
git show 2ae9879:compiler/seed.c100 > input.c100
for rev in 2ae9879 c93bf07; do
    cp -R "$release" "$rev"
    git show "$rev:compiler/seed.c100" > "$rev.c100"
    for level in 0 2; do
        "$rev/bin/c100-ir" --compiler < "$rev.c100" > "$rev.ll"
        llc -filetype=obj -O="$level" -o "$rev.o" - < "$rev.ll"
        ld -static -e _start --build-id=none --fatal-warnings -o "$rev/bin/c100-ir" "$rev.o"
    done
    "$rev/bin/c100-ir" --compiler < "$rev.c100" | cmp - "$rev.ll"
done
taskset -c 2 python3 ../../bench/live-compiler.py 2ae9879/bin/c100-ir \
    c93bf07/bin/c100-ir input.c100 --reuse-both --rounds 31 > paired.json
for rev in 2ae9879 c93bf07; do
    taskset -c 2 "$rev/bin/c100" bench input.c100 --replace '48 <= c' '49 <= c' \
        --samples 11 --warmup 2 --call digit 48 > "$rev.json"
done
```

The [live tests](../tools/test_seed_live.py) cover unaligned changes,
every final fragment length, identity hits, failed replacements, shifted
callers and the four MiB input limit.

See the [256-byte block study](live-blocks.md) for larger compiler edits.
