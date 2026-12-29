# Optimizing the installed compiler for repeated edits

On the 0.127 source at `24bc674`, full O2 reduced median reload time
by 57% in [31 paired edits](compiler-o2.json) to the compiler itself.
Every pair favored the optimized compiler. Both builds checked 46
functions and reused 1,934 per edit. They returned alternating zero and
one for `digit(48)`, rejected the same unresolved name and kept the
last working revision.

| Compiler | Median ms | P95 ms | Cold ms | Rejection ms | Peak process KiB | ELF text bytes |
|---|---:|---:|---:|---:|---:|---:|
| llc O2 | 625.77 | 777.47 | 2,248.36 | 567.03 | 48,064 | 1,618,733 |
| opt O2 then llc O2 | 267.87 | 338.24 | 603.48 | 315.66 | 48,856 | 1,919,108 |

The measurements cover a reload through the first interpreted call on
CPU 3 of a shared Linux x86-64 host. The source contained 2,688,591
bytes. The edit preserves token length. Each cold and rejected edit
has one observation.

## Cost to build the compiler

For one generation with LLVM 19.1.7 and GNU ld, [backend work](compiler-o2-cost.json)
took 17.29 seconds elapsed and 10.80 seconds of CPU for llc and ld.
Adding the optimizer brought the totals to 47.69 and 30.47 seconds.
These single samples exclude emission of the original LLVM text, the
extra generations used during installation and the release checks.
Peak child memory in that file is cumulative across the build steps.
The optimized compiler reproduced the original LLVM text byte for byte.
The codegen-only build matched the packaged executable byte for byte.

## Where time goes

Two separate 11-sample runs recorded [codegen-only](compiler-o2-llc.json)
and [full O2](compiler-o2-full.json) phase totals. In the optimized
compiler, lexing averaged 81.51 ms, declarations 54.79 ms, planning
8.29 ms and body processing 92.99 ms per edit. Relocation accounted
for 47.85 ms of body processing. The new [source comparison](live-words.md)
still scans unchanged text. The lexer and declaration pass still process
the entire file.

## Reproduction

Use the 0.127 installation in `release` and an empty working directory
under `build/`. The installed command `c100 self-rebuild --opt 2 -o NEW`
also verifies the additional generations and rebuilds the other tools.

```sh
set -eu
git show 24bc674:compiler/seed.c100 > input.c100
old="$release/bin/c100-ir"
cp -R "$release" full
"$old" --compiler <input.c100 >original.ll
opt '-passes=default<O2>' -S -o - - <original.ll >optimized.ll
for module in original optimized; do
    llc -filetype=obj -O=2 -o "$module.o" - < "$module.ll"
    ld -static -e _start --build-id=none --fatal-warnings -o "$module" "$module.o"
done
cmp original "$old"
cp optimized full/bin/c100-ir
full/bin/c100-ir --compiler < input.c100 | cmp - original.ll
taskset -c 3 python3 ../../bench/live-compiler.py "$old" full/bin/c100-ir input.c100 \
    --rounds 31 --reuse-both > paired.json
for dir in "$release" full; do
    taskset -c 3 "$dir/bin/c100" bench input.c100 --replace '48 <= c' '49 <= c' \
        --samples 11 --warmup 2 --call digit 48
done
```
