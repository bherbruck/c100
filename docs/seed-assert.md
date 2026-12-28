# Local theorems in the seed compiler

`#prove(P);` requires a Boolean expression that is safe and true on every
path reaching the statement. Stages 1–3 check the expression at compile
time and emit no executable code for it. An unresolved theorem blocks
`check`, `emit-c` and `build`. Ordinary `#check` statements and function
contracts keep their runtime guards.

Try the unchanged [count example](../examples/count.c100) from the repository root.

```sh
sh bootstrap/stage0.sh
build/c100 bootstrap
build/stage3 check examples/count.c100 --json
build/stage3 build examples/count.c100 --opt 2 -o build/count
build/count
python3 tools/test_seed_assert.py
```

## How the checker reasons

In `count_to`, the invariant establishes `i <= n` at every loop test.
A false test gives `n <= i`. These two bounds prove `#prove(i == n);`.
A `break` could bypass the false test, so the checker discards the
corresponding exit facts if the loop has a break.

The forward checker tracks unsigned values, copies, literal bounds and
the lengths of named slices and arrays. Assignments create new snapshots.
After two branches rejoin, any possibly changed binding loses its old
bounds. In a function with no `#terminates` or `#decreases` obligation, an
executable check can supply facts to a later assertion on its success path.

```c
u32 advance(u32 i, u32 end) {
    #check(i < end);
    #prove(i + 1 <= end);
    return i + 1;
}
```

The strict upper bound also establishes that the increment fits in
`u32`. Replacing the check with `i <= end` loses that guarantee. The
proof of a Boolean combination follows short-circuit evaluation. Both
operands are type-checked and assumptions about the right operand's
execution path expire at the end of the expression.

## Limits and diagnostics

The expression follows the [contract rules](../spec/language.md#7-contracts-and-verification).
Calls, subscripts, casts and `result` are forbidden in local theorems.
The bounded checker handles a subset of arithmetic and order relations.
Boolean variables, general signed arithmetic and reasoning from arbitrary
helper results can remain unknown. The same
[seed proof limits](../compiler/README.md#restricted-termination-proofs)
apply, including the finite precondition witness search and the requirement
for explicit variants in loops using this forward proof. Stage zero and
the seed may discharge different sets of valid theorems.

In an unmarked function, a refuted assertion gives `E0701` and an
unresolved one gives `E0700`. Unsafe arithmetic can point directly to
the offending operation. A failed `#terminates` obligation gives
`E0700` at the enclosing function. The
[differential tests](../tools/test_seed_assert.py) compare byte spans,
generated C, interpreter results, native results and runtime trap locations.
