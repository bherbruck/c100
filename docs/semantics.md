# Stage-zero checking

The [language draft](../spec/language.md) describes the design target. Stage zero checks the parsed module graph in [check.c](../bootstrap/check.c) and [ownership.c](../bootstrap/ownership.c). These passes run before proof checking and lowering. The finite self-host profile has a smaller language.

## Names and types

Each file has a table of top-level definitions and import qualifiers. The checker registers every global name before resolving types and checking function bodies. An initializer sees the preceding scope. A lambda starts a new local scope with only its explicit captures and parameters. A block restores its incoming scope on exit.

Primitive types are interned. Structs and enums have declaration identity. Aliases resolve to the underlying type.

Integer literals use an integer expectation, then an arithmetic peer, then `i32`. Comparisons infer operand types independently of their boolean result. Constants use unsigned magnitudes and checked encoding to avoid host signed overflow. Function arithmetic retains runtime traps. Function entry and exit contracts, invariants and mandatory proofs admit a restricted expression language. Executable `#check` also admits calls as in [midpoint](../examples/midpoint.c100).

## Callable types and effects

Following [Addendum 001, sections 4 and 4.1](../spec/C100-Addendum-001.md), each callable type records its representation separately from its invocation signature. The checker distinguishes ordinary invocations from [cold async calls](tasks.md). Function type compatibility checks parameter types and ownership modes, result type, guarantees and ordered contracts. Contract parameter names compare by position.

Named functions and captureless lambdas use the thin representation. A stored plain `fn` occupies one eight-byte entry slot on the reference target, including inside records and arrays. Each capturing expression has a distinct concrete type. Its captures remain read-only in capture-list order. A closure cannot become a plain function by dropping its environment. An [erased borrowed callback](../examples/borrowed.c100) has the parameter type `fn_ref(i32) -> i32` or a compatible alias. Pass `borrow_fn(local)` as an immediate argument. The resulting pair contains a private entry and context address. A capturing lambda uses its original implementation. An adapter reads a plain function binding when invoked. The borrow covers every argument evaluated afterward and all invocations in the callee. The callee may call the parameter repeatedly or forward it to another synchronous parameter. It cannot store, capture or return the pair. The caller's binding and transitive shared captures must remain valid through return.

The version 2 effect summary distinguishes three facts.

| Field | Meaning |
| --- | --- |
| Declared | The intersection of written effect bounds, or unknown for an unconstrained callable |
| Inferred | The fixed point of operations in the body and effects of callees, or unknown for a function type with no body |
| Published | The declared bound if present, otherwise the inferred body summary |

The current vocabulary is `alloc`, `external` (also spelled `external_write`), `block`, `suspend`, `spawn`, `io`, `clock`, `random` and `foreign`. A bound such as `#effects(io, alloc)` permits only the listed effects. The empty list permits none. The annotations `#noalloc` and `#noblock` exclude allocation and thread blocking respectively. Neither annotation is a latency guarantee. The async executor charges frame creation, polling and suspension separately. Declaring an effect grants no capability. Unknown has a separate marker, propagates through recursive calls and fails every restricted bound. The checker treats host bridge replacements as unknown. A pure function may still trap.

A direct call can use the target's inferred effects, including when assigning a known function to a constrained slot. Such a decision depends on that narrower fact. Calls through a function variable rely on its declared guarantees because its target may change. For example, a `#noalloc` function accepting an unconstrained callback cannot invoke it. Declaring that parameter as `fn()->void #noalloc` makes the call admissible and rejects allocating arguments. An exported `#noalloc` function with an empty body still publishes permission for external effects, even though its inferred set is empty.

## Tagged values and propagation

`Option<T>` has alternatives `Some(value)` and `None`. The alternatives of
`Result<T,E>` are `Ok(value)` and `Err(error)`. Supply the expected type
through a declaration, parameter or return type. Ambiguous constructors
are errors. Existing functions and variables with these names take
precedence. Parentheses around a constructor name preserve this rule.
For example, `Option<i32> item = (Some)(42);` constructs a present
value unless a binding named `Some` is visible. A constructor name
alone does not denote a function value. Payloads must be copyable and
borrow-free.

```c
Result<u32, u32> nonzero(u32 x) {
    if (x == 0) { return Err(1); }
    return Ok(x);
}

Result<u32, u32> half(u32 x) {
    u32 n = nonzero(x)?;
    return Ok(n / 2);
}

u32 fallback(u32 x) {
    match (half(x)) {
        Ok(n) => { return n; }
        Err(code) => { return 0; }
    }
}
```

Each arm occurs once. An arm binding is local to its block. For an option,
use `Some(n) => { ... }` and `None => { ... }`. The compiler rejects missing
arms, duplicates and fallthrough between arms. The subject is evaluated
once. Internal storage uses one tag cell followed by space for the larger
payload. This layout stays private.

The `?` suffix evaluates its operand once. Success yields the payload.
Failure returns the same error type or `None` from the enclosing function.
The two success types may differ. This return checks postconditions,
releases arenas and has the same owner obligations as an explicit return.
A runtime trap terminates the invocation. [Tests](../tools/test_extension_flow.py)
cover the return edge, including owners in partially evaluated argument lists.

## Lifetime checks

The checker builds a control-flow graph of accesses, definitions, consumes and scope exits for each function, including short-circuit edges, loop backedges, `break` and `continue`. Each named owner has a live bit. A forward pass requires identical live bits at joins, rejects consumption of a dead owner and rejects a live owner leaving scope. A consumed writable owner can be initialized again.

For loans, a backward pass unions successor sets and iterates to a fixed point. Creating a binding kills its incoming liveness. A use requires the binding to stay live on every predecessor path that reaches that use. The checker tracks a root and parent path for each loan, including copies, closure captures and implicit borrows at calls. A reborrow can access its own ancestors. Other paths must respect live exclusive and shared loans. A temporary argument loan stays live through later arguments. Assignment reserves its destination while evaluating the right side. Scalar reads of that destination remain legal.

These examples all return zero.

| Program | Behavior |
| --- | --- |
| [ledger](../examples/ledger.c100) | Mutates an array of records through a view, then takes a shared view after the last exclusive use |
| [ownership](../examples/ownership.c100) | Captures a shared loan, updates the owner after the last closure call and transfers the owner to a consuming function |
| [regions](../examples/regions.c100) | Leaves an arena through both a loop continue and a return |

Run `python3 tools/test_sema.py build/c100` for positive and negative cases. The diagnostic families include E0301 for unknown names, E0302 for collisions, E0400 for type or control-flow errors, E0401 for range or constant evaluation failures, E0500 for resource errors and E0600 for effect violations.

## Conservative decisions and limits

- The checker treats projections of one root as overlapping except for [proved disjoint map views](parallel-map.md#disjoint-views-of-one-fixed-array). Distinct fields and disjoint ranges can conflict. Rebinding loans and capturing closures is rejected. Use a fresh lexical binding.
- Borrowed returns, borrowed aggregate fields, nested owners, linear arrays or records, and captures of owners or exclusive references are rejected. A captured shared loan must remain valid until the last use of the closure or its copies.
- Arena allocation targets the innermost active arena. This matches the runtime's stack of region marks. Allocating into an outer region while an inner one is active would require a different storage discipline.
- Fallthrough and ownership checks consider both control-flow edges even for literal conditions. A non-void function relying on an infinite loop to prevent fallthrough may require restructuring. Function conversion checks do not prove logical implication between different contracts.
- The checker bounds resolved type depth at 256 and constant evaluation depth at 512. One structural type comparison can visit up to one million pairs. Resource analysis rejects a function if its event count multiplied by the number of 64-bit resource words exceeds four million. Layout and lowering impose additional storage limits.
- These checks are a compiler implementation with regression tests. They do not establish formal soundness of the implementation or of foreign code.
