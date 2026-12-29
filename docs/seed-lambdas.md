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

A lambda parameter can spell out a thin or borrowed callback. A lambda
result can also name a thin callback directly. For example, this
expression forwards a checked callable without changing its signature.

```c100
auto forward = fn(fn(i32)->i32 f) -> fn(i32)->i32 { return f; };
```

The outer arrow introduces the lambda's result. The inner arrows still
require a base type. Use an alias for a callback that itself returns
another function. Signature labels and contracts see the module and
concrete generic arguments. A callback does not inherit the caller's
local variables. Each inline signature occupies four token slots.
Effect bounds, contract compatibility, and the ban on returning
a borrow or a capturing closure also apply to these spellings.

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
follow the final reachable use of both closures. As with slices, a
write in a branch that returns can precede a call in the other
branch. A use earlier in a loop can recur on the next iteration.
A shared capture also conflicts with a write in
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
values to a file-scope function using hidden typed parameters. No
heap or host bridge is needed.

## Array and tagged captures

Capture an array, `Option` or `Result` by value for a snapshot. Use
`&name` in the capture list to borrow the original binding. A shared
pointer can itself be captured by value or shared reference. Either
form keeps the underlying storage borrowed until the last use of
every closure copy, including a [borrowed callback](seed-borrowed.md).

```c100
module packet;
i32 main() {
    auto bytes = [10, 40];
    Option<i32> extra = Some(2);
    auto p = &bytes;
    auto read = fn[p, &extra]() -> i32 {
        match (extra) {
            Some(n) => { return (*p)[1] + n; }
            None => { return (*p)[1]; }
        }
    };
    auto last = read;
    auto answer = last();
    bytes[1] = 0;
    extra = None;
    return answer;
}
```

The example returns 42. Moving either assignment before `last()`
conflicts with the captured loan and produces `E0500`. If the array
is a field in a heap object, the same check prevents moving or freeing
the owner before the last use.

The generated C shares a file-scope type declaration for each captured
tag and its payloads. A shared pointer to an array declared at file
scope passes directly. A locally inferred array uses a read-only element
buffer. The helper reconstructs the immutable array in its own scope.
Array value captures use this same interface.

When an element is itself an array, its type must agree across the
creating block, lifted function and borrowed adapter. The C100 emitter
writes each inferred array declaration once before the function bodies.
The C host concatenates the two private streams after checking succeeds.
A shared slice of rows keeps its original pointer and length.

## Shared slice captures

`fn[s]` copies a shared slice descriptor. `fn[&s]` borrows the descriptor
itself. Both forms borrow the same elements, including through a copy
of the closure or a [forwarded callback](seed-borrowed.md).

```c100
module windows;
type Read = fn_ref() -> i32 #pure;
#pure i32 apply(Read f) { return f(); }

i32 main() {
    auto data = [1, 40, 2];
    auto writable = view_mut(data, 0, 3);
    auto tail = view(writable, 1, 3);
    auto sum = fn[tail]() -> i32 { return tail[0] + tail[1]; };
    auto copy = sum;
    auto answer = apply(borrow_fn(copy));
    writable[0] = 0;
    return answer;
}
```

This returns 42. Moving the write above the call gives `E0500`
because the captured view borrows the whole source, including the
first element. To read a mutable slice from a closure, take a shared
subview before forming the closure, as shown above.

The generated helper takes a typed pointer to the first element
and a `usize` length. These two fields cost two cells regardless
of the slice length. The helper reconstructs a local descriptor without
copying elements or extending their lifetime. An empty slice can be
captured, and any attempt to index it traps with `T0006`.

## Boundaries

- Scalars, enums, records, fixed arrays, tagged values, thin callbacks,
  shared slices and [shared pointers](seed-ownership.md) support both
  capture modes. Mutable slices, owners, mutable pointers and closures
  cannot be captured.
  A captured closure in an explicitly typed array can produce `E0500`
  in the seed and `E0400` in stage zero. Both reject the program.
- A literal can have at most 64 captures totaling at most 256 value
  cells. Shared fields count at the size of their contents. A pointer
  counts as one cell unless its array is reconstructed in the helper,
  in which case the full array counts toward the limit. Environment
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
python3 tools/test_seed_loan_captures.py
python3 tools/test_seed_slice_captures.py
```

The suite compares diagnostic codes and byte ranges, generated C,
interpreter results and native behavior at both optimization levels.
It also checks rejection before native publication and exercises the
parameter, nesting and token limits.
