# Lambdas in the self-hosted compiler

## Thin functions

Stages 1–3 accept a lambda with no capture list as a thin function
value. A literal can be called immediately, passed to a function,
stored in a [callback field or array](seed-callable-fields.md), or
returned through a named alias.

```c100
module sample;
type Op = fn(i32) -> i32 #pure;
Op choose(bool double_it) {
    if (double_it) { return fn(i32 n) -> i32 { return n * 2; }; }
    return fn(i32 n) -> i32 { return n + 1; };
}
i32 main() {
    auto twice = choose(true);
    #check(choose(false)(41) == 42);
    return twice(21);
}
```

A captureless lambda sees the defining module's names, imported public declarations
and any concrete generic type arguments. A parameter cannot shadow a
visible binding. Outer local values are unavailable inside the body.
Passing a slice explicitly observes the usual loan checks. A `break`
or `continue` inside the lambda needs a loop inside that same body.

The seed emits a file-scope C99 prototype and checks each body in its
own function scope. Creating a value never runs the body. Direct calls
and direct conversions to an effect-bounded slot use the same inferred
effects as named functions. A bare `auto` slot can be reassigned and
has an unrestricted bound. Use a typed `#pure` slot to preserve that
guarantee. A lambda has no declared preconditions or postconditions, so
it cannot supply a slot requiring them.

## Explicit captures

Stages 1–3 also run the complete [callables example](../examples/callables.c100).
An explicit list creates a local closure. Capture `x` to keep its value
at construction or `&x` to share the original binding read-only. Both
forms are immutable inside the body. Each nested literal must name
its own captures.

```c100
module capture_example;
#pure i32 main() {
    i32 scale = 6;
    i32 bias = 2;
    auto add = fn[scale, &bias](i32 n) -> i32 { return n * scale + bias; };
    auto copy = add;
    scale = 7;
    #check(copy(6) == 38);
    bias = 0;
    return scale * 6;
}
```

Here both closures keep the value 6. The assignment to `bias` must
follow the final use of either closure. As with slices, the seed uses
a conservative lexical last-use scan. A later occurrence in another
branch can extend a loan. A use earlier in a loop can recur on the
next iteration. A shared capture also conflicts with a write in
progress, including a literal on the right of that same assignment.

Call a closure immediately or bind it to an `auto` or `const auto`
local. A copy retains the identity of its literal and every shared
loan. The seed follows the known body for effect inference, including
calls through copies in `#pure` functions. Creating the closure does
not call its body. Rebinding a closure, capturing it again, returning
it, storing it in an aggregate or converting it to a thin callback
is rejected.

The generated C99 environment is a block-local struct with one typed
field per capture. Copy fields are initialized at the literal. Shared
fields hold pointers to the enclosing bindings. Calls pass the field
values to a file-scope function using hidden typed parameters. For an
array snapshot the callee receives a read-only element buffer and
copies it into its own array wrapper. No heap or host bridge is needed.

## Boundaries

- Capture scalar values, enums, records and thin callbacks by copy
  or shared reference. Fixed arrays and [shared integer pointers](seed-ownership.md)
  support copying. A copied pointer keeps its loan. The seed rejects
  directly captured shared arrays, read-only slices and tagged values
  with `E0200`. Mutable slices and closures cannot be captured.
  A captured closure in an explicitly typed array can produce `E0500`
  in the seed and `E0400` in stage zero. Both reject the program.
- A literal can have at most 64 captures totaling at most 256 value
  cells. Shared fields count at the size of their contents. Environment
  temporaries and hidden parameters count toward the existing 1,024
  temporary budget per function.
- The seed permits up to 64 parameters and 32 nested literals. Each
  literal uses three additional cells in the shared token arena, including
  each concrete generic instance. Exceeding these limits gives `E0200`.
- A termination proof can cover creating the function pointer. Calling
  an unmarked lambda from a `#terminates` function remains unproved.
  Local `#prove` requests in a lambda are checked independently, even if
  the lambda is never called. For example, after
  `if (n == 0) { return 0; }` with `u32 n`, all four stages prove
  `#prove(n > 0);`. A signed value could still be negative after
  the same guard.

After building stage zero, run these checks from the repository root.

```sh
build/c100 bootstrap
python3 tools/test_seed_lambdas.py
```

The suite compares diagnostic codes and byte ranges, generated C,
interpreter results and native behavior at both optimization levels.
It also checks rejection before native publication and exercises the
parameter, nesting and token limits.
