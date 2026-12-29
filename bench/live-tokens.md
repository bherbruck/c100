# Reusing tokens while editing the C100 compiler

The [paired run](live-tokens.json) timed 31 edits through the first
interpreted result on CPU 3 of a shared Linux x86-64 host.
[Reusing tokens](../docs/direct-dist.md#reusing-tokens-after-an-edit)
improved 26 of 31 pairs. Median latency fell 19.9% and P95 fell 9.8%.
Peak process memory rose by 9,604 KiB. Cold startup also took longer.

| Compiler | Median ms | P95 ms | Cold ms | Rejection ms | Peak process KiB |
|---|---:|---:|---:|---:|---:|
| 7054c96 | 831.28 | 1,148.40 | 2,231.84 | 1,084.22 | 49,148 |
| de5bd7f | 665.77 | 1,035.58 | 2,514.32 | 717.80 | 58,752 |

Both compilers edited the same 2,788,062-byte source at 7054c96.
The driver alternated one digit in the lexer, called `digit(48)`
and checked for alternating results of zero and one. Each edit
checked 46 bodies and reused 1,947. After a failed name resolution
the previous revision still returned the correct value. Cold and
rejected edits have one observation each. These timings cover
same-length edits. They do not predict gains for changed file
lengths, imported modules or different source layouts.

Separate 11-edit runs measured [baseline phases](live-tokens-before.json)
and [cache phases](live-tokens-after.json). Lexing including validation
and snapshot copies averaged 245.60 and 68.57 ms respectively.
With caching, declarations averaged 223.56 ms and body processing
305.89 ms, including 145.45 ms for relocation. Load varied between
runs. Use the paired test for overall speed.

## Reproduction

Set `release` to the absolute path of the 7054c96 standalone installation.
Use llc 19.1.7 and GNU ld. Start in the repository root. Rebuild twice
so the second compiler uses the new adapter.

```sh
set -eu
src=$PWD
mkdir -p build/token-run
cd build/token-run
git show 7054c96:compiler/seed.c100 >input.c100
git show de5bd7f:compiler/seed.c100 >updated.c100
cp -R "$release" cached
old="$release/bin/c100-ir"
new=cached/bin/c100-ir
"$old" --compiler <updated.c100 >first.ll
llc -filetype=obj -O=0 -o first.o - <first.ll
ld -static -e _start --build-id=none --fatal-warnings -o first first.o
./first --compiler <updated.c100 >next.ll
llc -filetype=obj -O=2 -o next.o - <next.ll
ld -static -e _start --build-id=none --fatal-warnings -o "$new" next.o
"$new" --compiler <updated.c100 | cmp - next.ll
taskset -c 3 python3 "$src/bench/live-compiler.py" "$old" "$new" input.c100 \
    --rounds 31 --reuse-both >paired.json
for home in "$release" cached; do
    taskset -c 3 "$home/bin/c100" bench input.c100 --replace '48 <= c' '49 <= c' \
        --samples 11 --warmup 2 --call digit 48
done
```

## Copying unchanged instruction ranges

A [second paired experiment](live-columns.json) held token reuse
constant and varied the transfer of previously checked bodies. The
compiler can copy the three token columns together when token and
byte positions match. It can copy the three instruction columns when
the token numbers and instruction positions match. It still revisits
each operand, remaps callees, rebuilds reverse edges and restores
type references. A later function can move even when its caller stays
at exactly the same offset. Changed layouts retain per-cell relocation.

| Compiler | Median ms | P95 ms | Cold ms | Rejection ms | Peak process KiB |
|---|---:|---:|---:|---:|---:|
| de5bd7f | 979.35 | 1,494.49 | 3,107.59 | 1,386.91 | 58,788 |
| 0508109 | 914.51 | 1,198.87 | 3,147.41 | 1,538.76 | 58,828 |

The range copies won 22 of 31 pairs, reducing the median by 6.6% and
P95 by 19.8%. The single cold and rejected edits took longer. In the
separate [before](live-columns-before.json) and [after](live-columns-after.json)
phase runs, relocation averaged 205.34 and 120.35 ms per edit.
Load differed between experiments, so compare each change only with
its paired baseline. To repeat, keep the same input and build the
cached engine above twice in separate directories, first from de5bd7f
and then from 0508109. Supply those engines to the same benchmark in
that order.

## Declaration passes on the compiler source

In [31 paired edits](live-declarations.json) to `digit` in the 2,008-function
compiler, each build checked 46 functions and reused 1,962. The edited
compiler won 29 pairs on this shared host. Median latency through the
first interpreted call fell 13.6%. CPU time for the whole session fell
12.6%. Both the single cold load and the single rejected edit took longer.
Peak process memory rose 772 KiB.

| Compiler | Median ms | P95 ms | Session CPU ms | Cold ms | Rejection ms | Peak process KiB |
|---|---:|---:|---:|---:|---:|---:|
| 3b03bd7 | 687.20 | 917.49 | 8,558.58 | 2,723.18 | 770.10 | 59,748 |
| f5fdcbc | 593.87 | 732.25 | 7,479.59 | 2,796.16 | 904.54 | 60,520 |

The benchmark uses Linux `wait4` for user and system CPU time. This
includes startup, two warmup edits, the measured calls, the failed edit,
rollback check, exit and reaped descendants. Wall times exclude initial
loading and warmups. These measurements use a different compiler input
from the preceding experiments.

The declaration passes save the end of each balanced block at its
opening token in the candidate's unused instruction site column. A
failed scan publishes nothing. Emitted instructions replace temporary
negative markers with their own source sites. No marker crosses a
reload. The second change narrows syntax classification to rescanned
tokens and both neighbors. This covers pointer stars, tagged types
and captures. Only a previous positive decision for the same classifier
can cover an unchanged range. Every candidate still checks declarations
and goes through ordinary body reuse and publication checks.

Reproduce with the standalone 0.131 installation in `release`, LLVM
19.1.7, GNU ld and a checkout containing both revisions. Adjust the CPU
number if needed. The benchmark driver is an independent Python test.

```sh
set -eu
mkdir -p build/declarations
git show 3b03bd7:compiler/seed.c100 >build/declarations/base.c100
git show f5fdcbc:compiler/seed.c100 >build/declarations/edit.c100
for name in base edit; do
    path=build/declarations/$name
    "$release/bin/c100-ir" --compiler <"$path.c100" >"$path.ll"
    llc -filetype=obj -O=2 -o "$path.o" - <"$path.ll"
    ld -static -e _start --build-id=none --fatal-warnings -o "$path" "$path.o"
    "$path" --compiler <"$path.c100" >"$path.repeat"
    cmp "$path.ll" "$path.repeat"
done
taskset -c 3 python3 bench/live-compiler.py build/declarations/base \
    build/declarations/edit build/declarations/base.c100 --rounds 31 --reuse-both
```
