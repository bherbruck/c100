# Reusing flat records during compiler edits

Two C100 compiler builds processed the same edit to the 0.124 source
at `0529d5c`. The newer build rechecked **45 of 1,959 functions**,
down from 218, and reused 1,914 checked instruction bodies. The median
time to the first interpreted result fell by 28.7% and p95 by 17.6%.
The new build includes both the lexer changes in `508f44c` and record
reuse in `a753d43`. This comparison measures their combined effect.

| Build | Fresh checks | Reused | Median ms | P95 ms | Cold ms | Invalid edit ms | Peak process KiB |
|---|---:|---:|---:|---:|---:|---:|---:|
| b4c09b2 | 218 | 1,741 | 1,323.77 | 1,672.21 | 2,347.49 | 1,110.94 | 46,572 |
| a753d43 | 45 | 1,914 | 944.25 | 1,377.24 | 2,707.01 | 1,164.27 | 46,752 |

The [paired results](live-records.json) cover 31 measured edits, two
warmups and randomized execution order. Each edit toggles the lower
bound in `digit` between 48 and 49. The benchmark checks that calling
`digit(48)` alternates between one and zero. Both builds rejected the
undefined name with E0301 and retained the last callable revision.
Cold start and rejection each have one observation and were both
slower in the newer build. Other builds ran on this machine throughout.
The trial measures one edit shape, with no change in token count.

## Remaining work per edit

Separate [before](live-records-before.json) and
[after](live-records-after.json) runs used the installed benchmark
command on the same source. Values are elapsed milliseconds per edit,
averaged across 11 samples. These runs were unpaired. Scheduling delays
affect the individual phase times.

| Phase | Before | After |
|---|---:|---:|
| Lex and validate | 353.71 | 255.69 |
| Declarations | 278.72 | 276.88 |
| Plan reuse | 109.43 | 137.69 |
| Resolve calls | 26.17 | 13.00 |
| Copy and relocate | 176.17 | 219.69 |
| Check bodies and remaining setup | 558.78 | 229.71 |

The last three rows partition the body time. After the change, checking
and setup and copying instructions took similar time. Both were smaller
than lexing or processing declarations. Further work should address
these costs independently. The VM still reparses the module and rebuilds
direct call edges. Edits that move declaration token indices still force
a full check in mixed modules.

## Reproduce

Use the 0.124 Linux x86-64 package, LLVM 19.1.7 and GNU ld. Start at the
repository root, set `release` to the absolute installation directory
and choose an available logical CPU. Compiler construction uses llc O2
without a separate optimization pass. The other installed tools stay
unchanged. Run from a checkout containing the three commits.

```sh
set -eu
mkdir -p build/record-study
cd build/record-study
git show 0529d5c:compiler/seed.c100 > input.c100
for rev in b4c09b2 a753d43; do
    cp -R "$release" "$rev"
    git show "$rev:compiler/seed.c100" > "$rev.c100"
    "$release/bin/c100-ir" --compiler < "$rev.c100" > "$rev.ll"
    llc -filetype=obj -O=2 -o "$rev.o" - < "$rev.ll"
    ld -static -e _start --build-id=none --fatal-warnings -o "$rev/bin/c100-ir" "$rev.o"
    taskset -c 2 "$rev/bin/c100" bench input.c100 --replace '48 <= c' '49 <= c' \
        --samples 11 --warmup 2 --call digit 48 > "$rev.json"
done
taskset -c 2 python3 ../../bench/live-compiler.py b4c09b2/bin/c100-ir \
    a753d43/bin/c100-ir input.c100 --reuse-both --rounds 31 > paired.json
```

The [VM and native regression tests](../tools/test_seed_live_native.py)
exercise forward calls, single-cell records, field reads from literals,
relocated division traps, rejected effect and nominal type changes,
non-reusable field writes and rollback. The
compiler edit study timed the interpreter path only.
