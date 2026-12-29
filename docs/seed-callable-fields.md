# Thin callbacks in seed records and arrays

Stages 1–3 can store a named function in a record or fixed array, copy
the aggregate, replace a slot and call through a projection. A record
field can use a named type alias or an inline signature. Both specify
the parameter types, result, contracts and effect bound.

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

## Inline fields

```c100
module guarded;
struct Box { fn(i32 n)->i32 #requires(n>floor) step; };
const i32 floor=0;
i32 inc(i32 x) #requires(x>floor) { return x+1; }
i32 main() {
    Box box=Box{step:inc};
    return box.step(41);
}
```

The compiler resolves an inline signature's parameter and result types
during layout. Its predicates see the declaring module's constants,
including later declarations. A field that forces a tagged alias from
another module uses that alias's own scope. Parameter labels can differ
when equivalent contracts refer to the same parameter positions. A
callback can return `void`. A `void` parameter is rejected at its
complete declaration, including any label. Duplicate parameter labels
take precedence over that storage error.

A thin field stores one pointer. Its complete signature still participates
in cycle detection, the 32-level record and callback layout limit, and
the 32,768-cell bound on each by-value array. On a recursive layout,
the diagnostic follows local aliases in declaration order, checking a
callback's result before its parameters. It highlights the declaration
revisited on the active path, including its `pub` modifier. The diagnostic
walk is bounded at 128 declarations. If it cannot reconstruct the path,
the compiler reports the canonical declaration it was checking.

Calling through the field
checks access modes, owner transfers and outstanding loans. A capturing
closure or a borrowed `fn_ref` cannot initialize a thin field. Synchronous
and asynchronous signatures have distinct calling conventions.

## Tagged payloads

A thin callback can occupy the payload of `Option` or either alternative
of `Result`. Use a named alias or an inline signature such as
`Option<fn(i32)->i32>`. A match copies the code pointer into the arm's
binding. Postfix `?` can return an error callback unchanged even when
the enclosing function has a different success type.

An explicit array element type can supply the success type for a direct
constructor with `?`. In a function returning `Result<i32,u8>`,
`Step[1] steps=[Ok(inc)?];` requires `inc` to satisfy the full `Step`
signature, including its contracts. The same rule covers stored records
and nested rows. An error leaves before later elements are evaluated.
A live owner, task or join on that edge still prevents compilation.
Inferred arrays need a concrete element type before that constructor.

```c100
module tagged;
type Op = fn(i32) -> i32;
i32 inc(i32 x) { return x + 1; }
Result<i32,Op> apply(Result<Op,fn(i32)->i32> choice) {
    return Ok(choice?(41));
}
i32 main() {
    match (apply(Err(inc))) {
        Ok(n) => { return n; }
        Err(f) => { return f(41); }
    }
}
```

Copying a tag or propagating an error can cross equivalent callback
declarations. The check descends through nested tags and through tagged
callback parameters and results. For example, given equivalent `A` and
`B` signatures, a `Result<Option<A>,u8>` value can be passed to a
`Result<Option<B>,u8>` parameter. Each slot must agree on parameter
and result types, async convention, effect bounds, termination flags
and positional contracts. Parameter names may differ.

The same comparison covers fixed rows and borrowed views of tags.
For example, `Option<A>[2]` can initialize `Option<B>[2]` when the
two callback aliases agree. Every dimension and the access mode must
match. A row can also be a payload, as in `Option<A[2]>[2]`.
An empty slot does not bypass the signature check. A reload that
introduces an incompatible conversion between stored rows leaves the
previous revision callable.

Heap and arena allocation copy an existing array at its original
type. A destination with equivalent callback aliases is permitted for
both direct and tagged rows. The copy has independent storage, while
the owner's move and release checks and the arena's lifetime rules
still apply.

The C backend shares compatible wrapper typedefs so indirect calls
use matching C function types. Copying evaluates the source once and
reads only the active alternative. The direct backend uses the same
cell layout for equivalent signatures. The checker compares contracts
separately after binding their predicates.

Pointers to equivalent tagged callback types preserve the original
address, ownership and access mode. A shared loan cannot grant a
mutable loan, and transferring an owner still requires a move.
Record identity and the restrictions on borrowed callbacks and
capturing closures also apply.
Live sessions accept named and inline thin signatures inside tags.
An interactive VM task can retain a tagged async callback across a
suspension. [Native live execution](seed-live-native.md#thin-functions)
and [freestanding transforms](freestanding.md) require synchronous
callbacks for execution. Freestanding functions can pass tagged
callbacks internally. An async signature is allowed in an inactive
alternative such as `None` in `Option<async fn(i32) -> i32>`. It cannot
supply an async implementation or a callable value. The embedding
boundary and C interfaces exclude callback payloads.

## Seed limits

The seed emits declarations in dependency order. Record, tagged union
and callback dependencies share a maximum height of 32. Cycles are
rejected, including a callback taking a record containing that callback.
Each callback occupies one cell. A stored record or fixed array can hold
32,768 logical cells. A record must also fit in 1,023 storage words.
Signature dependencies count toward depth even though the function
body occupies no space in the record.

Synchronous callback aliases take data,
[pointer](seed-ownership.md#pointer-parameters-in-callbacks), thin callback
or [borrowed callback](seed-borrowed.md) parameters and return data,
a thin callback, an owner or `void`. A pointer parameter or result adds
its pointee to the signature dependencies, including when the pointee
is another callback.
A callback can itself take an array or slice of thin functions.
Equivalent callback declarations are interchangeable when the array
length or slice access mode also matches. This applies to pointers to
a whole callback array and to arrays stored inside a tag.

```c100
module slots;
type Op = fn(i32) -> i32;
type Step = fn(i32) -> i32;
type Table = Op[2];
type Pair = Step[2];
type Edit = fn(mut Table*) -> void;

i32 inc(i32 n) { return n + 1; }
i32 dec(i32 n) { return n - 1; }
void patch(mut Pair* p) { (*p)[1] = inc; }

i32 main() {
    Table slots = [dec, dec];
    Edit update = patch;
    update(&mut slots);
    return slots[1](41);
}
```

A generic instance for `Table` can also serve `Pair`. The compiler looks
up candidate instances by array length, then compares the complete
element signatures. A different guard requires a separate instance.
Changing a guard on only one of two previously interchangeable aliases
can break an assignment. Live reload rejects that edit and keeps the
previous code. A consistent change to the callable interface requires
restarting the session.

Multidimensional tables must have the same rank and matching lengths
on each axis. A `Table[3]` and a `Pair[3]` from the example above can share a
generic instance. An array of two rows of three callbacks cannot
replace three rows of two. A mutable slice of rows also requires a
mutable source. The 256-edge resolved type limit allows 255 dimensions
for a local table of `fn(i32)->i32` and 254 for a by-value parameter.
The 32,768-cell limit applies across all rows.

When addressed, callback arrays of up to 256 elements use one interned
row per element declaration. They share the 8,192 row limit with wide
and nested arrays.

A borrowed `fn_ref` can only appear as a parameter. [Captureless lambdas](seed-lambdas.md)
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
