# Generic functions

Stage zero specializes named functions for explicit type arguments. A call like
`id::<u32>(42)` selects the width before checking the literal. Each body is
checked when instantiated. The compiler parses unused templates and registers
their names but cannot certify them for arbitrary types. No type inference,
overloads or traits are involved.

```c
module first;
#pure T id<T>(T x) { return x; }
i32 main() {
    #check(id::<u64>(18446744073709551615) == 18446744073709551615);
    return id::<i32>(42);
}
```

The type arguments must be copyable and borrow-free. Named records, arrays,
ordinary functions and tagged values can be used where their operations are
valid. Borrowed callbacks, owners and capturing lambdas cannot be type
arguments. An imported generic function must be public. The concrete type of
a caller's private record retains the caller's module identity.

The [specializer](../bootstrap/generic.h) checks each concrete signature,
registers it, then queues its body for checking. This permits direct recursion
with identical arguments. It compares resolved types, so aliases equal to
`u16` share an instance with `u16`. Each compilation owns its instance table.
Contract, effect, ownership, proof and layout checks run on concrete bodies.
Live reload compares the target, runtime ABI, declarations and argument
types before reusing compatible IR. Generated slot names are private.

The current bounds are 32 parameters per template, a chain of 48
specializations, 1,024 specializations per compilation and 250,000 expanded
syntax nodes. An expanding recursive instance fails with a diagnostic at the
call. Diagnostics from a specialized body include up to eight distinct
instantiation locations. These limits also apply to deeply nested valid code.

Run `build/c100 run examples/generics.c100` to exercise generic recursion,
two integer widths and error propagation. [Integration tests](../tools/test_generics.py)
also cover cross-module instantiation, repeated calls, failing guards,
optimization levels and live rollback.
