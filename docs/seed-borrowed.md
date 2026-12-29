# Borrowed callbacks in the self-hosted compiler

Stages 1–3 run [the borrowed example](../examples/borrowed.c100)
unchanged. A `fn_ref` parameter allows synchronous code to call a
local function or a closure without copying its environment into an
escaping callback.

```c100
module example;
type Step = fn_ref(i32) -> i32 #pure;
#pure i32 apply(Step op, i32 n) { return op(n); }
#pure i32 twice(fn_ref(i32) -> i32 #pure f, i32 x) {
    return apply(f, apply(f, x));
}
#pure i32 main() {
    i32 delta = 1;
    auto add = fn[&delta](i32 n) -> i32 { return n + delta; };
    i32 value = twice(borrow_fn(add), 40);
    delta = 0;
    return value;
}
```

## Binding and lifetime

Use `borrow_fn(name)` as a complete argument to a borrowed callback
parameter. The name must denote a local plain function slot, a plain
function parameter or a [local closure](seed-lambdas.md#explicit-captures).
Bind a named function or a lambda to a local before borrowing it.
An existing `fn_ref` parameter forwards directly, as `f` does above.
A visible declaration named `borrow_fn` keeps its ordinary meaning.

The caller owns the binding through the call. A borrowed parameter
cannot be reassigned, stored in a local or an aggregate, returned,
captured, reborrowed or used as a generic type argument. A pending
write to the source also forbids borrowing it on the right-hand side.
For a closure, each shared capture stays live through the last
reachable use of every local copy. Borrowing a copy counts as a read.
The checker tracks conflicts through branches and loop backedges.
In the example `delta` can be changed after the call.

The callable's parameters, result and contracts must match. The
borrowed signature sets the effects charged at each invocation. A
rebindable plain slot needs a sufficient declared bound. A concrete
closure is tied to one body, so its inferred effects are checked after
call-graph propagation. The same rule applies to a copy of the closure.

## Passing callbacks through a borrowed parameter

A synchronous `fn_ref` can itself accept thin or borrowed callbacks.
Here `run` calls `apply` through `f` and forwards `op` to it. Each
argument keeps its own context until the call returns.

```c100
module pipeline;
type Step = fn_ref(i32) -> i32;
type Apply = fn_ref(Step, i32) -> i32;
i32 apply(Step op, i32 n) { return op(n); }
i32 run(Apply f, Step op, i32 n) { return f(op, n); }
i32 main() {
    auto f = apply;
    i32 bias = 2;
    auto add = fn[&bias](i32 x) -> i32 { return x + bias; };
    return run(borrow_fn(f), borrow_fn(add), 40);
}
```

The signature for each inner slot must agree on the callable kind,
parameter and result types, effects, termination promise and contract
predicates. Equivalent aliases can use different parameter names.
The outer operation can also return a thin callback. For example,
`type Select = fn_ref(Plain) -> Plain;` can choose a target of type
`Plain` when `Plain` is a named thin function type. Returning a
`fn_ref` or escaping a captured environment remains an error.

## Generated code and limits

In generated C, each borrowed parameter becomes a typed C99 function pointer and a
context pointer. The caller builds a bounded array of pointers to
objects in its own frame. For a plain slot this is the address of the
function-pointer object. For a closure the array identifies the typed
capture fields, including shared bindings and array buffers. Each
borrow site generates an adapter that reads those objects with their
original types and calls the existing implementation. A forwarding
call passes both pointers on unchanged.

There is no heap allocation, executable trampoline or function-pointer
cast through a data pointer. The context consumes one temporary slot
per pointer against the existing 1,024-slot function budget.

The [direct LLVM backend](seed-native.md#closures-and-borrowed-callbacks)
passes a closure's code and context directly. Both generated C and
LLVM count the adapter for a borrowed **thin** function slot as one
checked frame, matching the interpreter. A borrowed closure needs only
its own checked function frame. In either case the target retains its
own guards and contracts. Crossing 512 active frames traps with T0011
at the failed entry. For a thin adapter this is the original
`borrow_fn(binding)` span in the module that created the borrow.
Earlier generated C omitted the thin adapter frame, so deeply recursive
programs using borrowed thin slots can now trap sooner.

- Ordinary functions, generic functions and lambdas accept a named
  `fn_ref` alias or an inline signature as a parameter. Each inline
  signature consumes four additional token-arena slots.
- A borrowed signature takes up to 64 arguments, including callbacks,
  and returns data, a thin callback, an owner or `void`. Use named aliases for
  nested callbacks and for contracts that reference module constants.
  [Pointer parameters](seed-ownership.md#pointer-parameters-in-callbacks)
  retain the declared access mode. Recursive callback signatures and
  indirect termination proofs remain unsupported.
- A [thin callback](seed-callable-fields.md) can accept a named
  `fn_ref` parameter. The thin callback itself can be stored in a
  record or array. No borrowed value travels with it.
- A [shared capture](seed-lambdas.md#array-and-tagged-captures)
  can refer to a whole array, `Option` or `Result`. Its storage
  stays borrowed through the synchronous call and any forwarding.
  A [shared slice](seed-lambdas.md#shared-slice-captures) uses two
  context slots, one for the element buffer and one for the address of
  its length. Both refer to storage that outlives the call.

Run the differential suite after bootstrap.

```sh
build/c100 bootstrap
python3 tools/test_seed_borrowed.py
```

The tests compare all four checking stages, generated C across the
three self-hosted stages, and native execution at both optimization
levels against the interpreter. They include forwarded callbacks,
mutation through a slice, mismatched effects, escape attempts,
host-bridge replacement and exact trap locations.

To test the standalone distribution against the same language cases, use

```sh
python3 tools/test_borrowed.py --standalone build/c100-ir-linux-x86_64/bin/c100
```

The standalone test reads the stack VM's `ir` listing and `emit-llvm`
output. Each logical VM cell carries the callback's target and context.
LLVM passes a two-pointer pair and the C adapter passes each code pointer
with its corresponding context. The test also exercises both live engines
with a body edit and a newly visible `borrow_fn` declaration. The
standalone compiler rechecks callback-heavy body edits in full. The
native engine can still reuse unchanged machine code. The hosted
compiler separately tracks parsed declarations across those edits.
