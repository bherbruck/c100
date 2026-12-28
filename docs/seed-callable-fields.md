# Thin callbacks in seed records and arrays

Stages 1–3 can store a named function in a record or fixed array, copy
the aggregate, replace a slot and call through a projection. A function
type alias specifies the slot's parameter types, result, contracts and
effect bound.

```c100
module demo;
type Op = fn(i32) -> i32 #pure;
struct Table { Op[2] steps; };
#pure i32 inc(i32 n) { return n + 1; }
#pure i32 twice(i32 n) { return n * 2; }
#pure i32 main() {
    auto t = Table{steps: [inc, twice]};
    auto copy = t;
    t.steps[0] = twice;
    #check(copy.steps[0](41) == 42);
    return t.steps[0](21);
}
```

Each slot holds one typed function pointer. Record and array copies
preserve values. A `slice<Op>` reads the original slots and a
`slice_mut<Op>` can replace them under the usual exclusive loan. A
projection evaluates its base and checked indices, then loads the callee
before evaluating arguments. An argument can replace that slot without
redirecting the call in progress. The selected function's preconditions
and postconditions run at the usual points.

A direct named initializer may use its inferred effects after the call
graph reaches a fixed point. A stored callback exposes its declared bound.
An unrestricted slot therefore cannot supply a `#pure` slot, even if
the last assignment was a pure function. A call through a field or
index charges the declared bound and does not establish termination.
Whole arrays and slices require equivalent element signatures, including
flags and positional contracts. Distinct wrapper types are rebuilt field
by field from one evaluation, preserving pointer type and slice length.

## Tagged payloads

A named thin callback can occupy the payload of `Option` or either
alternative of `Result`. A match copies the code pointer into the arm's
binding. Postfix `?` can return an error callback unchanged even when
the enclosing function has a different success type.

```c100
module tagged;
type Op = fn(i32) -> i32;
i32 inc(i32 x) { return x + 1; }
Result<i32,Op> apply(Result<Op,Op> choice) {
    return Ok(choice?(41));
}
i32 main() {
    match (apply(Err(inc))) {
        Ok(n) => { return n; }
        Err(f) => { return f(41); }
    }
}
```

Use the same signature declaration for corresponding slots when
passing a complete tag or propagating an error. A simple alias of
`Op` keeps that identity. A fresh `fn` declaration creates a distinct
slot type even with identical parameters. Inline signatures such as
`Option<fn(i32)->i32>` still require stage zero. Live sessions, C
interfaces and freestanding transforms exclude direct callback payloads.

## Seed limits

The seed emits declarations in dependency order. Record, tagged union
and callback dependencies share a maximum height of 32. Cycles are
rejected, including a callback taking a record containing that callback.
Each callback occupies one cell. A stored record can hold 1,023 cells
and a fixed array can hold 256. Signature dependencies count toward
depth even though the function body occupies no space in the record.

Named thin callback aliases take data or [borrowed callback](seed-borrowed.md)
parameters and return data or `void`.
When a signature itself contains a callback sequence, use the same
element declaration on both sides of the signature. The seed treats
such nested sequence types by identity. A borrowed `fn_ref`
can only appear as a parameter. [Captureless lambdas](seed-lambdas.md)
can supply thin callback slots.
[Capturing lambdas](seed-lambdas.md#explicit-captures) can use thin
callbacks but cannot themselves occupy such a slot.

See [the case conversion table](../examples/seed_dispatch.c100) for a
complete program. After building stage zero, run the following from the repository root.

```sh
build/c100 bootstrap
python3 tools/test_seed_callable_fields.py
```

The test extracts the thin-function part of
[the callables example](../examples/callables.c100) before the first
lambda. It compares the interpreter and all four native stages at both
optimization levels, including traps, and checks source diagnostics
and seed limits separately.
