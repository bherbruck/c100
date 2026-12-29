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

`alloc(value)` creates a fresh `own T*`. The seed supports `i8`, `u8`,
`i16`, `u16`, `i32`, `u32`, `i64`, `u64`, `isize`, `usize`, `bool`,
nominal enums, [thin function slots](#thin-function-slots),
[copyable structs and fixed arrays](../compiler/README.md#whole-object-ownership),
and [tagged values](#owned-options-and-results). Type aliases preserve
the identity of the payload. A `usize*` cannot be used as a `u64*` even on a 64-bit target, and pointers
to different enum declarations remain distinct.

An explicit owner slot supplies the integer type for `alloc`. For example,
`own u64* p = alloc(18446744073709551615);` stores the full unsigned
maximum. With `auto`, a bare integer defaults to `i32`. An expression
with a known type retains it. The seed checks literals and operations
at the payload width, including the right-hand side of a store to `*p`.

A named owner must be moved explicitly to initialize another owner,
pass ownership into a function or return it. A temporary can be passed
directly. `free(p)` consumes a live owner. A consumed binding can be
filled again. The compiler rejects copying, use after consumption,
double free and overwriting a live owner.

The checker assigns a bit to each owner parameter or local declaration.
A set bit denotes a live owner. Every normal function exit requires
an empty set. A block must discharge all its own locals. Two branches
that reach the same join must agree on the live set. A returning branch
does not contribute to the join.

A loop guard can transfer ownership. In this example `take` consumes
the slot even when the guard is false.

```c100
bool take(own i32* p) {
    bool positive = *p > 0;
    free(p);
    return positive;
}

void drain(own i32* p) {
    while (take(move p)) {
        p = alloc(0);
    }
}
```

Falling through the body or using `continue` must restore the live set
from before the test so the guard can run again. A `break` must match
the live set after the test, just like the false exit. Nested loops
check their own targets. The same rule applies to task handles consumed
by `await`. The conditional side of a short-circuit expression still
cannot consume an owner from the surrounding scope. Both compilers
report `E0500` for that transfer.

For a direct call such as `skip || take(move p)`, the hosted ownership
walk can reach an overwrite or a leaking return on the skipping path
before the argument transfer reaches the join. After rejecting the
move, the standalone checker compares these event counts to choose the
same earlier diagnostic. A tie points to the logical expression.
This comparison covers simple arguments and a straight-line prefix of
the continuation. Complex calls, additional branches and long prefixes
can still produce different spans. The comparison never changes the
live owners or permits a conditional transfer.

## Thin function slots

A pointer can refer to storage holding a thin function value. Reading the
slot copies the function value. Freeing the slot leaves the copy callable.

```c100
module callbacks;
type Op = fn(i32) -> i32 #noalloc;
i32 inc(i32 n) { return n + 1; }

i32 main() {
    own Op* p = alloc(inc);
    #check((*p)(41) == 42);
    auto saved = *p;
    free(p);
    return saved(41);
}
```

Initialization and replacement through a writable pointer check the same
signature, contracts and effects as assignment to an ordinary callback.
Moving or borrowing an existing slot retains the exact callback type,
including its declared effect bound, termination requirement and async
calling convention. Equivalent aliases are allowed. A call through
`(*p)` reads its target once before evaluating the arguments, even when
an argument replaces the value in the slot. An immediate read such as
`(*(&f))(41)` works for a synchronous thin function binding and follows
the same evaluation order.

Use `&f` or `&mut f` on a local thin binding, or borrow a callback field
or array element. A function declaration itself has no addressable slot.
`borrow_fn(f)` borrows the binding through the entire call, so another
argument cannot write to it. Capturing lambdas and `fn_ref` values cannot
be allocated or addressed. A noncapturing lambda is a thin function.

The compiler reserves a separate range above the array payloads in each
pointer access mode for the signature token. The interpreter and direct
LLVM backend use one cell for the function value. Generated C stores the
typed function pointer in an object and takes the address of that object.
No conversion between a code address and an object address is required.

## Pointer parameters in callbacks

Synchronous `fn` and `fn_ref` signatures accept shared, mutable and
owned pointer parameters. The access mode must match the target
signature exactly. A shared or mutable loan lasts through the call,
including evaluation of later arguments. An owned parameter takes a
fresh allocation or an explicit move.

```c100
module transfer;
type Take = fn(own i32*) -> i32;

i32 take(own i32* p) {
    i32 value = *p;
    free(p);
    return value;
}

i32 main() {
    Take consume = take;
    auto p = alloc(42);
    return consume(move p);
}
```

Here `consume(p)` would copy an owner and fails checking. After
`consume(move p)` the caller cannot use or free `p`.

A synchronous callback can also transfer one owner back to its caller.
The signature after the arrow takes a base type, so name the owned
pointer with an alias. A `fn_ref` borrows only the callable. The result
belongs to the caller and can outlive that borrow.

```c100
module factory;
type Owned = own i32*;
type Make = fn_ref(i32) -> Owned;

Owned create(i32 x) { return alloc(x); }
Owned invoke(Make f) { return f(42); }

i32 main() {
    auto make = create;
    auto p = invoke(borrow_fn(make));
    i32 n = *p;
    free(p);
    return n;
}
```

The usual move, loan and exit checks apply to the result of every
indirect call. A stored thin callback contains its code pointer only.
Borrowed pointers cannot be returned. Async callback signatures reject
pointer parameters and owner results. Freestanding and C interfaces
retain their existing restrictions on ownership.

The pointed-to type can itself be a callback. Two different aliases
can name the same signature, including a function inside an `Option`
or `Result`. The comparison checks the nested parameter types, return
type, calling convention, effects, termination and contracts. Parameter
names may differ. A mutable pointer still requires a mutable parameter.

```c100
module dispatch;
type Op = fn(i32 n) -> i32 #requires(n > 0);
type Step = fn(i32 x) -> i32 #requires(x > 0);
type Edit = fn(mut Op*) -> void;

i32 add(i32 x) #requires(x > 0) { return x + 1; }
i32 sub(i32 x) #requires(x > 0) { return x - 1; }
void install(mut Step* p) { *p = sub; }

i32 main() {
    Op current = add;
    Edit change = install;
    change(&mut current);
    return current(43);
}
```

Requiring `x > 1` on both `Step` and `sub` would make the assignment
to `change` invalid. The same checks apply to arrays and slices of
functions in a callback signature. See [callback storage](seed-callable-fields.md#seed-limits).

## Owned options and results

A pointer can refer to a complete `Option<T>` or `Result<T, E>`. This
includes nested tags, records, and fixed arrays inside a tag. The
payloads must be copyable and contain no owners, borrows or closures.
A pointer to `Option<i8>` cannot substitute for one to `Option<u8>`.
Two `Result` pointers must match in both success and error types.

```c100
module mailbox;
type Message = Option<u8>;

void send(mut Message* slot, u8 n) {
    *slot = Some(n);
}

u8 receive(own Message* slot) {
    match (*slot) {
        Some(n) => { free(slot); return n; }
        None => { free(slot); return 0; }
    }
}

i32 main() {
    own Option<u8>* slot = alloc(None);
    send(&mut *slot, 42);
    return cast<i32>(receive(move slot));
}
```

The declared owner supplies the type for `None`. A bare constructor in
`auto slot = alloc(None);` has no type context and gives `E0400`. With
an existing typed value, `auto slot = alloc(value);` copies it. A typed
owner parameter or return slot can supply the constructor's type too.

This context extends into fixed array literals. Given
`type Row=Option<i32>[2];`, both `own Row* p=alloc([None,Some(42)]);`
and `mut Row* q=alloc(r,[None,Some(42)]);` inside `arena r` give
the first `None` its type. Nested rows and a tag carrying a row work
the same way. An inferred `auto p=alloc([None,Some(42)]);` still
fails with `E0400` because the first element lacks a type.

A `match` evaluates its subject once. Each arm works on a copy of the
active payload, so `receive` can release the owner before returning
`n`. A store to `*slot` replaces the complete tag and payload. A tagged
record field can also be borrowed directly with `&record.field` or
`&mut record.field`. The ordinary whole-record loan rules apply.

At a join, every arm that continues must agree on which owners are
live. An arm that returns must discharge its owners first.

## Early returns with owners

The `?` operator can return from a function immediately after evaluating
its operand. At that point, every owner, task and join handle belonging
to the function must have been consumed. This applies even when the
success path frees everything later. A borrow can end on the failure
path. Normal alias checks still apply to the success path.

```c100
module delivery;
type Message = Option<i32>;

Message take(own Message* p) {
    auto saved = *p;
    free(p);
    return Some(saved?);
}

Message adjust(mut Message* p) {
    *p = Some((*p)? + 1);
    return *p;
}

i32 main() {
    Message item = Some(41);
    auto updated = adjust(&mut item);
    match (take(alloc(updated))) {
        Some(n) => { return n; }
        None => { return 0; }
    }
}
```

In `take`, writing `(*p)?` before `free(p)` would abandon the owner
on failure. The compiler rejects it with `E0500`. In `adjust`, the caller owns the storage.
If the value is `None`, propagation skips the store.

Argument order matters. In `consume(move p, next()?)`, the first
argument is still waiting for the call when `next()?` can return.
The seed rejects this case, including when a nested call computes the
second argument. The same rule applies to `consume(alloc(1), next()?)`.
In `consume(move p)?` the call has already taken the owner. In
`alloc(next()?)` the allocation has yet to run. Either form is allowed
if no other owner or handle would escape cleanup.

## Loans

- `&x` and `&mut x` borrow a local of type `T` as `T*` or `mut T*`.
  Use `&*p` and `&mut *p` to reborrow the pointed-to object.
  Passing a named owner to a matching `T*` parameter borrows it for
  the call. Borrow parameters compare the argument's inferred type.
  For a `mut u8*` argument, use `alloc(r, cast<u8>(42))` or bind the
  allocation to a `mut u8*` local first. Direct `alloc(r, 42)` in that
  call would supply `mut i32*`.
- A shared loan permits reads. A mutable loan gives exclusive access
  through its own path. A reborrow follows the same root as its
  parent. The checker keeps a pending write reserved across evaluation
  of its right-hand side.
- A shared pointer can be copied into a [local closure](seed-lambdas.md).
  This includes [whole arrays and tagged values](seed-lambdas.md#array-and-tagged-captures)
  borrowed from a local, an owner or an enclosing field. Copying the
  closure preserves the loan. The checker keeps the loan
  through invocation, including evaluation of later arguments and
  [borrowed callbacks](seed-borrowed.md). Owners and mutable pointers
  cannot be captured.
- A pointer or slice access can conflict with a loan that a later read
  or capture still needs. The checker follows both arms of `if` and
  `match` independently. A write in an arm that returns can precede a
  read in the other arm. Repeating a loop can make that sibling read
  reachable on the next iteration.
- A `break` still reaches code after the loop. A loan declared inside
  the loop starts fresh on each trip, but a nested loop can revisit
  that same loan. A `continue` can reach a read in a sibling arm
  of the same loop on the next iteration. A read outside that loop
  matters only if a path from the loop can reach it. The same checks
  apply when a [suspension](seed-async.md) would invalidate a loan.
- The checker tracks each local pointer, slice or closure loan that fits
  the function’s 1,024 temporary slots. Each branch saves only the
  conflicts for bindings in scope on entry. A loop exit uses that
  entry count even when an inner block declares more loans. The
  temporary budget also covers other expressions, so a function
  with 1,019 shared loans can use all 1,024 slots.

The live checker visits every local binding, capture and parameter
when looking for a conflicting pointer or slice loan. It stops at the
indexed module scope only if that scope matches the current module's
declaration list. A module-level constant must be scalar. A local
constant can still carry a loan and participates in the same checks as
other local bindings.

## Fields and array elements

A named pointer to a struct supports both `p.field` and `(*p).field`.
For a pointer to an array, write `(*p)[i]` and `(*p).len`. These
operations can be nested, as in `p.rows[i].values[j]`. Reads copy
the selected value. Writes update the original object in place,
through a writable owner or mutable loan.

```c100
module counters;
type Row = u8[2];
struct Buckets { Row values; };

#pure u8 get(Buckets* b, usize i) { return b.values[i]; }
void add(mut Buckets* b, usize i) {
    (*b).values[i] = b.values[i] + 1;
}

i32 main() {
    auto p = alloc(Buckets{values:[0,41]});
    add(&mut *p, 1);
    own Row* q = alloc(p.values);
    (*q)[0] = get(p, 1);
    free(p);
    i32 result_code = cast<i32>((*q)[0]);
    free(q);
    return result_code;
}
```

This program returns 42. The second allocation copies the array, so
freeing `p` leaves the contents of `q` intact.

The seed evaluates indices once, from left to right. Each index must
be smaller than the length of its array. An invalid index traps with
`T0006` at that subscript before any later index or right-hand side
runs. An index may update the object through a valid reborrow of the
same pointer. The read observes the updated value. The compiler keeps
loans live throughout index evaluation and rejects moving or freeing
the root there. For a store, it reserves the entire root during the
right-hand side, even when the store targets just one element.

## Borrowing a field or element

Use `&` for a shared loan and `&mut` for an exclusive one. The
operand can select a field, an array element or a nested combination
from a named local, parameter or pointer. A mutable loan needs a
writable source. A shared loan can only be reborrowed for reading.

```c100
module samples;
type Row = u8[2];
struct Record { Row bytes; };

void increment(mut u8* byte) { *byte = *byte + 1; }
#pure u8 read(u8* byte) { return *byte; }

i32 main() {
    auto owner = alloc(Record{bytes:[0,41]});
    auto row = &mut owner.bytes;
    increment(&mut (*row)[1]);
    u8 answer = read(&owner.bytes[1]);
    free(owner);
    return cast<i32>(answer);
}
```

The example returns 42. The first borrow addresses the entire array
field. The call to `increment` reborrows one byte from that array and
updates the owner in place. Once `row` is no longer used, the program
can read through the owner again. The last shared loan ends before
`free`.

The compiler evaluates and bounds-checks each subscript once before
forming the address. This includes subscripts with side effects. A
temporary loan used only to compute an index can end before the
element is borrowed. A loan passed to a call remains live through
evaluation of the later arguments and the call itself.

The checker follows reborrows and copies back to the whole source
object. Multiple shared loans may coexist. An exclusive loan blocks
access through sibling paths, even to a different field or a different
constant index. Moving or freeing an owner also conflicts with a live
loan of any part of that owner. A member name after a dot does not
extend the lifetime of a local with the same spelling.

## Views of array fields

`view` and `view_mut` can select a range of an array field, including
one reached through a chain of fields and checked subscripts. Examples
include `view(batch.rows[i].bytes, lo, hi)` and
`view_mut(entries[j].data, 0, 2)` where `entries` is a mutable slice.
Use `view(*p, lo, hi)` when a named pointer refers to the array itself.

```c100
module frames;
struct Frame { u8[3] bytes; };

i32 main() {
    auto f = Frame{bytes:[0,41,1]};
    auto packet = alloc(f);
    auto payload = view_mut(packet.bytes, 1, 3);
    payload[0] = payload[0] + 1;
    auto byte = view((*packet).bytes, 1, 2)[0];
    free(packet);
    #check(f.bytes[1] == 41);
    return cast<i32>(byte);
}
```

This returns 42. Allocation copies `f`. Writing through `payload`
changes the array in the allocated object, and the local `f` keeps
its original bytes. The shared view reads the updated byte after
the mutable view's last use.

Source indices run once in left-to-right order, followed by the
lower and upper bounds. A failing index traps with `T0006` before
either bound is evaluated. A bad range traps at the view expression
before a later subscript runs. The generated C borrows the selected
array's storage directly.

A view keeps the entire source object borrowed. Even a different
field of the same record conflicts with a live mutable view. The
checker follows shared copies, subviews and element loans back to
that source. A [shared slice capture](seed-lambdas.md#shared-slice-captures)
keeps the loan live through the last use of every closure copy,
including evaluation of later arguments to a borrowed callback.
Moving or freeing an owner while a view is live is rejected.

In `view(p.bytes, 0, 2)[choose(&mut *p)]`, the bounds have already
been checked when `choose` runs. The helper can change the same object
before the element is read. The owner must still be live when the index
returns. Calling `drop(move p)` in its place fails with `E0500` at the
subscript. The compiler keeps a borrowed parent live through the index,
so using a conflicting path to the same object still fails.

### Proving the bounds

A `#terminates` function can form a view of a fixed array field
after proving that each index along its path is in bounds. This
includes a record selected from a slice. Even an empty view must
have a valid source.

```c100
module packets;
struct Packet { u8[4] bytes; };

#terminates u8 last(slice<Packet> packets, usize i) {
    if (i >= packets.len) { return 0; }
    auto data = view(packets[i].bytes, 1, 4);
    return data[2];
}
```

Here the guard proves that packet `i` exists. Its four-byte field
allows the interval `[1, 4)`, which supplies three bytes. The
verifier can follow a shared copy or a direct subview back to its
parent for an upper bound on length. It stops at a field selection.
A three-byte view of one packet gives no guarantee that the original
slice holds three packets.

The loop-free verifier can prove a constant-width interval
`[i, i + n)` or `[i, n + i)` for a `usize` name and a literal width.
For instance, `if (i < 4)` permits `view(packet.bytes, i, i + 1)`.
The verifier checks addition for overflow, verifies that both endpoints
use the same value of `i`, and proves that `i` fits within the length
minus the width. The width must fit before subtraction. A write to `i`
can invalidate the guard. Runtime bounds checks still apply.

For a loop with `#decreases`, guard the index with the length of the
sequence being indexed. The verifier checks the view bounds and the
loop's progress separately. Bounds it cannot establish give `E0700`.
Pointer-based views remain outside the seed's proof profile.

## Borrowing through a slice

A `slice<T>` permits a shared loan of an element. A writable
`slice_mut<T>` also permits an exclusive loan. The selected element
can itself be a struct, so `&s[i].field` and `&mut s[i].field` use the
same rules as projections through fixed arrays.

```c100
module readings;

void increment(mut u8* p) { *p = *p + 1; }
#pure u8 read(u8* p) { return *p; }

i32 main() {
    u8[4] data = [0, 1, 41, 3];
    auto pair = view_mut(data, 1, 3);
    auto target = &mut pair[1];
    increment(target);
    u8 answer = read(&view(data, 2, 3)[0]);
    return cast<i32>(answer);
}
```

The program returns 42. The loan `target` refers to `data[2]`.
It keeps the original array exclusively borrowed until the last use
of `target`, even though the variable `pair` is no longer mentioned.
The subsequent read borrows through a temporary shared view.
The pointer refers to an element of the underlying storage and does
not depend on keeping the temporary slice descriptor alive.

The compiler checks the half-open range when it creates a view, then
checks the index against the view's length. An empty view is valid,
but borrowing any element from it traps with `T0006` at the subscript.
A bad range traps first, before the index expression runs. Indexing
a mutable slice counts as an external effect even for a shared loan.

In `view(p, 0, 1)[choose(p)]`, a temporary borrow of the named slice
`p` by `choose` ends before the element access. If `choose` changes an
element, the read sees that change. A view formed directly from a named
array also permits a temporary reborrow in its index. For example, in
`view(a, 0, 1)[choose(view_mut(a, 0, 1))]` both bounds are checked
before `choose` runs. Suspending in the index or accessing the backing
array through a conflicting path still fails. The same rules apply
when the array is reached through fields and checked subscripts.

When a subview directly initializes a local, the source stays reserved
while both bounds are evaluated. In `auto q = view_mut(p, 0, a.len);`
the last use of `p` can precede the read of its backing array's length.
The rule also applies to projected sources. With `auto r = &mut *owner;`,
a local initialized by `view_mut(r.data, 0, owner.n)` can read the bound
after the projection ends the last use of `r`. Moving the owner or passing
it by mutable reference while computing either bound is still forbidden.
A later use of the parent can make the bound read a loan conflict. Passing that
view to another function also keeps the parent live through the bounds.

## Allocation and effects

The generated C uses typed pointers for loads and stores. The runtime
helper allocates one object of the payload's C type with `malloc`, then
initializes it without converting the value through `int`. It traps with
`T0007` at the allocation span on failure. An explicit `free` releases it.

For `arena r { ... }`, `alloc(r, value)` targets the innermost arena only.
A region loan cannot leave its declaring block. The generated C uses a
fresh block-local object for each such site.
The object's lifetime ends automatically on block exit, including
`return`, `break` and `continue`. The region representation uses the
seed's bounded temporaries and does not model stage zero's dynamic
heap capacity.

Both forms of allocation charge `alloc`. Moving, freeing and
dereferencing an owner or mutable pointer charge `external`.
Reading through a shared pointer can remain pure.

An immediate scalar read such as `*(&x)` or `*(&mut x)` ends its loan as
soon as it has copied the value. In `reset(*(&x), &mut x)`, the first
argument gets the previous value before the second argument borrows
`x`. In the reverse order, the exclusive loan remains live through
the call and prevents a read of `x`. The same checks apply to a scalar
field or array element. For example, `*(&rows[next()].value)` evaluates
the subscript once and checks its bounds before reading the field.

An immediate read can also copy a record, an array or a
tagged value. For example, `auto saved = *(&entry.reply);` copies both
the discriminant and the payload of a `Result`. A later assignment to
`entry.reply` leaves `saved` unchanged.
For a record, `(&row).data` and `(*(&row)).data` read the same field.
In `(*(&row.data))[index()]` the compiler computes the address once
before the call, then checks the index and reads the element. An
index can modify the underlying data through an exclusive loan. The
owner must stay live until the element has been read.
To write, use a named mutable pointer. A temporary such as `*(&mut x)`
is not a writable place.

## Limits and checks

- Use a named pointer to reborrow a field or element or to form a view.
  The seed rejects views of temporary aggregate values. Bind a slice
  before taking a narrower subview.
  The borrowed value must be a supported scalar, enum, thin function,
  struct, fixed array, `Option` or `Result`. Pointers to entire arrays
  support scalar, enum, struct or thin function elements and nested
  rows of those types. A loan of one element also restricts access to
  the entire array while that loan is live.
- Pointer arithmetic, nested pointers and storing pointers in aggregates
  are outside this profile. A synchronous callback may take pointer
  parameters and return a named owner type.
- At most 30 owner and task handle declarations, including parameters,
  may be in scope at once. Leaving a block recycles its declaration slots.
- Pointer operations remain outside the seed's proof profiles for
  `#terminates` and `#prove`. Ordinary runtime `#check` is supported.

```sh
build/c100 bootstrap
python3 tools/test_seed_ownership.py
python3 tools/test_seed_aggregate_ownership.py
python3 tools/test_seed_tagged_ownership.py
python3 tools/test_seed_propagation.py --matrix
python3 tools/test_seed_projected_loans.py
python3 tools/test_seed_loan_captures.py
python3 tools/test_seed_slice_captures.py
python3 tools/test_seed_projected_views.py
python3 tools/test_seed_projected_proofs.py
python3 tools/test_seed_borrowed.py
python3 tools/test_seed_sanitize.py
```

The tests compare diagnostics and byte ranges, generated C across
the three seed stages, and native results at both optimization levels
against the interpreter. They include owner transfers across branches,
refilling moved slots in loops, nested regions, shared captures, integer
extrema, nominal type mismatches, call argument conflicts and rejection
before output publication. They also check nested indices, mutation
during indexing and the order of bounds and arithmetic traps. The
sanitizer suite builds and runs scalar and aggregate cases at both
optimization levels with AddressSanitizer and UndefinedBehaviorSanitizer.
