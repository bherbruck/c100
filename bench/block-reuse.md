# Skipping unchanged function blocks during a compiler edit

The [live checker](../docs/direct-dist.md#reusing-tokens-after-an-edit)
can skip a balanced block in the declaration pass when one restored
run of tokens contains its entire body. The earlier compiler scanned
that block once per revision. Both still resolve the declarations and
apply the same semantic invalidation rules.

Each experiment edited the same 3,191,233-byte compiler at `1a020701`.
Both engines rechecked 46 functions and reused 2,072. The measurement
ends at the first interpreted call of `digit(48)`. Each process also
rejected a name error with E0301 and returned the last good result.

| Edit | Engine | Mean edit CPU ms | Median ms | P95 ms | Cold ms | Rejection ms | Peak process KiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [One byte](block-literal.json) | Before | 132.93 | 297.41 | 384.09 | 1,772.67 | 507.88 | 64,812 |
| One byte | After | 129.02 | 275.09 | 362.67 | 1,489.39 | 478.48 | 65,500 |
| [Two extra tokens](block-parentheses.json) | Before | 134.88 | 241.01 | 426.03 | 1,577.14 | 745.39 | 65,920 |
| Two extra tokens | After | 131.71 | 242.91 | 389.90 | 1,843.49 | 432.33 | 66,648 |

After two warmups, the [runner](live-compiler.py) randomized the order
in each of 41 pairs. Linux user and system CPU ticks include the server
and its reaped workers between the last warmup and the last accepted
reply. The measured totals fell from 545 to 529 ticks and from 553 to
540 ticks at 100 Hz. A tick across 41 samples is about 0.24 ms per edit.
The runner and its file writes are outside that accounting. Peak memory
covers the largest individual process. Cold and rejection times are
single observations.

The change won 28 of 41 one-byte pairs and 25 of 41 edits adding
parentheses. CPU fell 2.9% and 2.4% respectively. Peak memory increased
by about 0.7 MiB. Wall time varied considerably under concurrent release
jobs on this Linux x86-64 host with a four-CPU quota. In particular,
the [initial unpinned trial](block-unpinned.json) regressed on median
and P95, and the [first pinned trial](block-pilot.json) improved the
median but regressed on P95. There is no consistent tail latency win.

A separate 13-sample phase run measured declaration time falling from
[76.38 ms](block-before.json) to [59.68 ms](block-after.json) on average.
Body time also changed from 144.39 to 115.45 ms despite unchanged reuse
counts. Use the paired CPU measurements to assess the size of the gain.

## Reproduction

Use the direct 0.147 installation from `1a020701` for BEFORE and the
same LLVM 19.1.7 llc level 2 and GNU ld for AFTER. Use an available CPU
in place of 3 if necessary. Run from the source checkout.

~~~sh
set -eu
mkdir -p build
git show 1a020701:compiler/seed.c100 >build/source.c100
git show d8244cf2:compiler/seed.c100 >build/updated.c100
cp -R "$BEFORE" build/block-test
new=build/block-test/bin/c100-ir
old="$BEFORE/bin/c100-ir"
"$old" --compiler <build/updated.c100 >build/block.ll
llc -filetype=obj -O=2 -o build/block.o - <build/block.ll
ld -static -e _start --build-id=none --fatal-warnings -o "$new" build/block.o
"$new" --compiler <build/updated.c100 | cmp - build/block.ll
for edit in literal parentheses; do
    taskset -c 3 python3 bench/live-compiler.py "$old" "$new" build/source.c100 \
        --reuse-both --edit-cpu --edit "$edit" --rounds 41
done
for home in "$BEFORE" build/block-test; do
    taskset -c 3 "$home/bin/c100" bench build/source.c100 \
        --replace '48 <= c' '49 <= c' --samples 13 --warmup 2 --call digit 48
done
~~~
