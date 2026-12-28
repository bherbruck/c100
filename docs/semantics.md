# Stage-zero checking

The [language draft](../spec/language.md) describes the design target. Stage zero checks the parsed module graph in [check.c](../bootstrap/check.c) and [ownership.c](../bootstrap/ownership.c). These passes run before proof checking and lowering. The finite self-host profile has a smaller language.

## Names and types

Each file has a table of top-level definitions and import qualifiers. The checker registers every global name before resolving types and checking function bodies. An initializer sees the preceding scope. A lambda starts a new local scope with only its explicit captures and parameters. A block restores its incoming scope on exit.

Primitive types are interned. Structs and enums have declaration identity. Aliases resolve to the underlying type. Function types compare parameter and result types, promises and structurally equal contracts. Contract parameter names compare by position. A direct function can satisfy a stronger effect requirement if its inferred effects fit. Calls through a function variable use the promises in its type, including when the variable was initialized from a named function. The checker propagates effects through direct call edges until no caller changes. A pure function may still trap.

Integer literals use an integer expectation, then an arithmetic peer, then `i32`. Comparisons infer operand types independently of their boolean result. Constants use unsigned magnitudes and checked encoding to avoid host signed overflow. Function arithmetic retains runtime traps. Function entry and exit contracts, invariants and mandatory proofs admit a restricted expression language. Executable `#check` also admits calls as in [midpoint](../examples/midpoint.c100).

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

- Every projection of a root overlaps every other projection. Distinct fields and disjoint ranges can conflict. Rebinding loans and capturing closures is rejected. Use a fresh lexical binding.
- Borrowed returns, borrowed aggregate fields, nested owners, linear arrays or records, and captures of owners or exclusive references are rejected. A captured shared loan must remain valid until the last use of the closure or its copies.
- Arena allocation targets the innermost active arena. This matches the runtime's stack of region marks. Allocating into an outer region while an inner one is active would require a different storage discipline.
- Fallthrough and ownership checks consider both control-flow edges even for literal conditions. A non-void function relying on an infinite loop to prevent fallthrough may require restructuring. Function conversion checks do not prove logical implication between different contracts.
- The checker bounds resolved type depth at 256 and constant evaluation depth at 512. One structural type comparison can visit up to one million pairs. Resource analysis rejects a function if its event count multiplied by the number of 64-bit resource words exceeds four million. Layout and lowering impose additional storage limits.
- These checks are a compiler implementation with regression tests. They do not establish formal soundness of the implementation or of foreign code.
