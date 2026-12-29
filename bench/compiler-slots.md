# Reusing local slots and literal operands

The [instruction copy](compiler-instructions.md) already preserves local
slot numbers and literal payloads. For those operations the compiler can
skip reading the operand and running the general relocation checks after
a successful copy. It still restores the checked type and token site.
Named constants, moving records and failed copies follow the general
path. Floating literals retain their eligibility check.

On a 2,214-function compiler, mean edit CPU fell by 3.3% for a digit
change and 3.9% for an expression change. The median improved in both
runs, but P95 increased. The new build was faster in only 23 of 41 pairs
in each run on this busy host. This is weak evidence about wall time.

| Edit | Build | Median ms | P95 ms | Mean CPU ms | Peak KiB |
| --- | --- | ---: | ---: | ---: | ---: |
| Digit | Before | 448.79 | 606.48 | 133.41 | 71,632 |
| Digit | After | 403.27 | 630.93 | 129.02 | 71,656 |
| Expression | Before | 587.42 | 754.54 | 160.73 | 72,860 |
| Expression | After | 518.39 | 793.08 | 154.39 | 72,724 |

[Individual samples and hashes](compiler-slots.json) cover reload through
the first interpreted call. Both builds checked 49 functions and reused
2,165 on every measured edit. Two warmups preceded the 41 pairs. The
driver also rejected an unresolved name and called the previous revision.
Separate [VM and native tests](../tools/test_seed_live.py) move a u8
addition in both directions, verify the overflow trap and span, and call
the same handle after a failed reload.

## Reproduce

Build the installed compiler at `0ae0659a` and `5ed1df3b` with LLVM
19.1.7 and GNU ld 2.44 on Linux x86-64. Use llc O2 for the final
compiler object. The measurement used one shared logical CPU on a
Xeon Platinum 8573C. Set BEFORE and AFTER to the installation roots and
SRC to the 3,748,607-byte compiler/seed.c100 from the first checkout.

```sh
for edit in literal instructions
do
  taskset -c 4 python3 bench/live-compiler.py "$BEFORE/bin/c100-ir" "$AFTER/bin/c100-ir" \
    "$SRC" --rounds 41 --reuse-both --edit-cpu --edit "$edit"
done
```
