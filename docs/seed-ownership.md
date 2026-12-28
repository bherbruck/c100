# Ownership and loans in the self-hosted compiler

Stages 1–3 run the [ownership](../examples/ownership.c100) and
[regions](../examples/regions.c100) examples unchanged. The seed
checks ownership while processing C100 source. It can reject unsafe
code with no C compiler on the search path.

```c100
module boxes;

#pure i32 read(i32* p) { return *p; }

own i32* double(own i32* p) {
    *p = read_twice(*p);
    return move p;
}

i32 read_twice(i32 n) { return n + n; }

i32 main() {
    auto original = alloc(21);
    auto answer = double(move original);
    i32 value = read(answer);
    free(answer);
    return value;
}
```

## Owners

`alloc(value)` returns a fresh `own i32*`. A named owner must be
moved explicitly to initialize another owner, pass ownership into a
function or return it. A temporary can be passed directly. `free(p)`
consumes a live owner. A consumed binding can be filled again. The
compiler rejects copying, use after consumption, double free and
overwriting a live owner.

The checker assigns a bit to each owner parameter or local declaration.
A set bit denotes a live owner. Every normal function exit requires
an empty set. A block must discharge all its own locals. Two branches
that reach the same join must agree on the live set. A returning branch
does not contribute to the join. Loop guards, backedges, `break` and
`continue` preserve the set at loop entry. The conditional side of a
short-circuit expression cannot consume an owner from the surrounding
scope. The seed can consequently reject some programs whose reachable
paths need a finer analysis.

## Loans

- `&x` and `&mut x` borrow a local `i32` as `i32*` or `mut i32*`.
  Use `&*p` and `&mut *p` to reborrow the pointed-to object.
  Passing a named owner to an `i32*` parameter borrows it for the call.
- A shared loan permits reads. A mutable loan gives exclusive access
  through its own path. A reborrow follows the same root as its
  parent. The checker keeps a pending write reserved across evaluation
  of its right-hand side.
- A shared pointer can be copied into a [local closure](seed-lambdas.md).
  Copying the closure preserves the loan. The checker keeps the loan
  through invocation, including evaluation of later arguments and
  [borrowed callbacks](seed-borrowed.md). Owners and mutable pointers
  cannot be captured.
- As with slices, last use is conservative. A later occurrence in a
  different branch can extend a loan. A use earlier in a loop guard
  or body is considered reachable on the next iteration.

## Allocation and effects

The C99 runtime helper allocates one integer with `malloc` and traps
with `T0007` at the allocation span on failure. An explicit `free`
releases it. For `arena r { ... }`, `alloc(r, value)` targets the
innermost arena only. A region loan cannot leave its declaring block.
The generated C uses a fresh block-local integer for each such site.
The object's lifetime ends automatically on block exit, including
`return`, `break` and `continue`. The region representation uses the
seed's bounded temporaries and does not model stage zero's dynamic
heap capacity.

Both forms of allocation charge `alloc`. Moving, freeing and
dereferencing an owner or mutable pointer charge `external`.
Reading through a shared pointer can remain pure.

## Limits and checks

- The payload is a single `i32`. Borrow a named local or dereference a
  named pointer. Pointer arithmetic, projected borrows, nested pointers
  and storing pointers in aggregates are outside this profile.
- At most 30 owner declarations, including parameters, may be in
  scope at once. Leaving a block recycles its declaration slots.
- Keep pointer operations separate from `match`, propagation with
  `?`, and proof requests such as `#terminates` and `#prove` within
  one function. This avoids any unchecked early exit with an owner
  pending in another argument. Ordinary runtime `#check` is supported.

```sh
build/c100 bootstrap
python3 tools/test_seed_ownership.py
python3 tools/test_seed_borrowed.py
```

The tests compare diagnostics and byte ranges, generated C across
the three seed stages, and native results at both optimization levels
against the interpreter. They include owner transfers across branches,
refilling moved slots in loops, nested regions, shared captures,
call argument conflicts and rejection before output publication.
