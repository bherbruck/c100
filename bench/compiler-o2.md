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

## Checked decimal emission in the compiler

The compiler appends decimal numbers when emitting LLVM IR. The
`//+nums` policy writes digits into a checked product slice, keeping
the previous 11-byte admission rule. This change applies to compiler
products. The standalone guest printer is unchanged.

The control was the fixture-budget revision `500792c4`. The candidate
added only the checked decimal emitter to that revision. Both translated
the same 3,902,644-byte compiler source from the control, SHA-256
`6d4f4a5daf5d6c6dfe732eeabad791f598f9f1bbd3bc16e5c620f71dcf9b588f`.
Each host passed its own repeat-translation check before comparison.

| Frozen source | Before | Checked |
|---|---:|---:|
| Cold compiler emission, median CPU ms | 2,751.83 | 2,752.93 |
| LLVM IR bytes | 15,664,211 | 15,673,281 |
| llc O0 CPU ms, one run | 4,153.99 | 4,201.87 |
| Static link CPU ms, one run | 20.18 | 21.67 |
| Object bytes | 3,889,016 | 3,890,952 |
| Executable bytes | 3,510,096 | 3,510,128 |

For each revision, use its raw compiler at the fixed point. Build both
with LLVM 19.1.7 `llc -filetype=obj -O=0 -o host.o -` and GNU ld 2.44
`ld -static -e _start --build-id=none --fatal-warnings -o host host.o`.
Pin to one CPU and run `./host --compiler < frozen.c100 > frozen.ll`
in three pairs, alternating which revision runs first. Use fresh
processes each time and measure child user plus system CPU with
`getrusage(RUSAGE_CHILDREN)`. Link one emitted module per host with
the same commands. All outputs were identical within each host.
Across hosts, only the compiler-specific decimal helper and adapter
changed. Exclude the region from `@io_number` in the control or
`@digit145` in the candidate through the byte before `@extra142`
when comparing compiler modules. A separate translation of the same
source with `--print-result` produced identical guest LLVM IR.

A focused control compiled this program using each host's `--compiler`
mode. Compare the complete output against concatenated decimal pairs
`str(i) + str(-i)` for every i in `range(400000)`.

```c100
module sample;
i32 io_number(i32 n){return 0;}
i32 io_finish(){return 0;}
i32 main(){
  i32 i=0;
  while(i<400000){
    i32 ignored=io_number(i);
    ignored=io_number(0-i);
    i=i+1;
  }
  return io_finish();
}
```

Use five alternating pairs per build. For O2, insert
`opt -O2 -S -o - -` before llc and change the llc option to `-O=2`.

| 800,000 appends, median CPU ms | Before | Checked |
|---|---:|---:|
| llc O0 | 29.98 | 66.44 |
| opt O2 then llc O2 | 14.80 | 10.40 |

These Linux x86-64 measurements used CPU 2 under shared load.
The execution measurements include process startup and output to
a pipe. Cold compiler emission used 2,694–2,767 CPU ms before and
2,752–2,806 CPU ms after, with wall times of 15–19 seconds across
both hosts. The median difference was smaller than run-to-run
variation. Single compile and link timings are indicative only.

The isolated append loop took 2.22 times as much CPU at O0, about
46 ns extra per number. This remains an O0 optimization target.
At O2 the same loop used about 30% less CPU. The O2 comparison
covers only that loop and does not establish a compiler-wide gain.
