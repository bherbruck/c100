# Captureless lambdas in the self-hosted compiler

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

A lambda sees the defining module's names, imported public declarations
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

## Boundaries

- The seed rejects explicit copy and shared captures with `E0200`.
  The [callables example](../examples/callables.c100) runs through
  `double_it` in the seed test. Its first `fn[factor]` needs stage zero.
- The seed permits up to 64 parameters and 32 nested literals. Each
  literal uses three additional cells in the shared token arena, including
  each concrete generic instance. Exceeding these limits gives `E0200`.
- A termination proof can cover creating the function pointer. Calling
  an unmarked lambda from a `#terminates` function remains unproved.
  Local `#prove` requests in a lambda are checked independently, even if
  the lambda is never called. Proof coverage can differ between stages.
  For example, after `if (n == 0) { return 0; }` with `u32 n`, the seed
  proves `#prove(n > 0);` while stage zero reports `E0700` for unknown.
  This difference also occurs in ordinary named functions.

After building stage zero, run these checks from the repository root.

```sh
build/c100 bootstrap
python3 tools/test_seed_lambdas.py
```

The suite compares diagnostic codes and byte ranges, generated C,
interpreter results and native behavior at both optimization levels.
It also checks rejection before native publication and exercises the
parameter, nesting and token limits.
