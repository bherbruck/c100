# Relocating checked compiler bodies

Both compilers rechecked 49 functions and reused 2,226 on every successful
edit to the 3,776,556-byte compiler. The new path skips unchanged branch
and guard operands after a bulk copy. It also restores links on scalar
binary operations and casts directly. A change to instruction count still
moves branch destinations. Moving record declarations can change types.

| Edit in digit | Version | Median ms | P95 ms | Mean CPU ms |
| --- | --- | ---: | ---: | ---: |
| Replace 48 with 49 | Before | 357.38 | 566.68 | 129.02 |
| Replace 48 with 49 | After | 347.59 | 510.85 | 125.88 |
| Replace 48 with 48+1 | Before | 414.27 | 762.06 | 150.20 |
| Replace 48 with 48+1 | After | 399.08 | 732.40 | 149.02 |

These 51 paired, randomized edits per variant include the first interpreted
call to `digit(48)`. Both servers rejected an unresolved identifier and
served the previous revision. CPU time includes workers and uses Linux
process ticks at 100 Hz. The CPU differences are small, 2.4% and 0.8%.
Concurrent builds shared the four-CPU quota. An earlier 17-pair pilot
measured a 1.4% *higher* median for the second edit. Wall-clock speedups
of this size are uncertain.

The [raw runs](live-relocation.json) also include separate, sequential
17-edit C100 phase profiles. For the instruction edit the new engine spent
133.67 ms per edit in relocation and 99.85 ms checking bodies. Even with
97.8% reuse, traversing copied instructions remains costly. The literal
edit profiles varied widely with machine load. Their median rose from
308 to 480 ms, with both relocation and checking taking about 49% longer.
Measure whole-column reuse and expression link restoration separately next.

## Reproduce

Use the installed 0.161 compiler from `bcbaa872`
as DRIVER, the path to `bin/c100-ir`. Use LLVM 19.1.7 and GNU ld 2.44
on Linux x86-64. Both servers receive identical source bytes.

```sh
git show 8060f4e9:compiler/seed.c100 >before.c100
git show c120e8c6:compiler/seed.c100 >after.c100
for engine in before after
do
    "$DRIVER" --compiler <"$engine.c100" >"$engine.ll"
    opt -passes=verify -disable-output "$engine.ll"
    llc -filetype=obj -O=2 -o "$engine.o" - <"$engine.ll"
    ld -static -e _start --build-id=none -o "$engine" "$engine.o"
done
for edit in literal instructions
do
    taskset -c 4 python3 bench/live-compiler.py ./before ./after before.c100 \
        --rounds 51 --reuse-both --edit-cpu --edit "$edit"
done
```

For each engine, replace `bin/c100-ir` in a private copy of the installation.
Use that copy's `bin/c100` as CLI.

```sh
for expr in '49 <= c' '48+1 <= c'
do
    taskset -c 4 "$CLI" bench before.c100 --replace '48 <= c' "$expr" \
        --samples 17 --warmup 2 --call digit 48
done
```
