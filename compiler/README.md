# Self-hosting C100 seed

Run from a trusted source root on Linux x86-64 with a C99 compiler and Clang. Set `C100_CLANG` to choose the Clang executable.

    sh bootstrap/stage0.sh
    build/c100 bootstrap

The first command builds the C99 driver. The second compiles and runs the [C100 coordinator](build.c100) with its [host adapter](build_host.c). It builds three compilers in a private directory. Before publishing any of them, it requires byte equality for each of these comparisons.

* Stage 2 and stage 3 executables.
* Token boundaries from stages 0–3 for both `compiler/seed.c100` and `compiler/build.c100`.

For release verification, the following command adds two comparisons before publication. It checks the generated C for the hosted seed from stages 1–3 and the optimized LLVM IR from three independent Clang invocations at `-O2`. Keeping those extra translation and optimization passes explicit saves time on routine bootstraps.

    build/c100 bootstrap --verify

The coordinator uses neither Make nor Python. It fixes the locale, time zone, source epoch and flags. Each IR comparison invocation receives the identical verified C bytes on stdin, so the path of a temporary file cannot change the module name. Each verification subprocess must finish successfully within 90 seconds and produce a nonempty output smaller than 64 MiB or the inherited file-size limit, whichever is smaller. Outputs are held in sealed Linux memory files. A source rejection returns 1. A failed comparison or tool returns 2.
Verification errors identify the stage and output being compared. The
coordinator reports the exit status, signal, launch error, timeout or
invalid output size when available. On a busy host a timeout can occur
even if the compiler used much less than 90 seconds of CPU time.

A failed build or comparison preserves all previous stages. Cooperating coordinators serialize installation. They reject existing symlinks or non-regular outputs, prepare rollback links and restore earlier stages on a failed rename. Each rename is atomic. Readers can observe a mixed set during installation, and a crash or a failed rollback can leave one behind. Rerun bootstrap after an interrupted installation.

For independent checks with Python 3 and Make, run the following command.

    make bootstrap

The target builds four stages from source. It needs no downloaded C100 binary or solver.

| Stage | Compiler used | Output |
| --- | --- | --- |
| 0 | Host C99 compiler | build/c100 |
| 1 | Stage 0, LLVM IR and Clang | build/stage1 |
| 2 | Stage 1, checked C and Clang | build/stage2 |
| 3 | Stage 2, checked C and Clang | build/stage3 |

## Reproducing one step

    build/c100 build compiler/seed.c100 --host bootstrap/host.c --opt 2 -o build/stage1
    build/stage1 build compiler/seed.c100 --host bootstrap/host.c --opt 2 -o build/stage2
    build/stage2 tokens compiler/seed.c100
    build/stage2 check tests/cases/min.c100 --json
    build/stage2 emit-c tests/cases/min.c100
    build/stage2 build tests/cases/min.c100 -o build/sample --opt 0
    build/sample

[The bootstrap script](../tools/bootstrap.py) compares lexical token boundaries against stage 0 on the seed and two examples. It compares generated C and Clang LLVM IR from stages 1–3 byte for byte and checks that stage 2 and stage 3 executables match. It runs the acceptance manifest with stages 2 and 3 at both optimization levels, plus positive, negative, host and tool-failure tests. A fixed point shows reproducibility for a specific toolchain. It provides no proof that the translation is correct.

The run fixes the locale, timezone, source epoch, working directory and flags, disables linker build IDs, feeds the generated translation unit on stdin, and checks the chosen Clang version before and after the build. The version and target appear in the log. Exact binary equality across different toolchains, library versions or machines is outside this test. Intermediate C and LLVM files remain in build/ for investigation.

## Direct LLVM builds

The installed self-hosted compiler supports [direct LLVM compilation](../docs/seed-native.md)
for checked scalar and aggregate programs, including loops, contracts,
tasks, parallel maps and ownership. The [stream package](../docs/direct-dist.md)
also supports explicit foreign application objects and freestanding
transforms on Linux x86-64 and AArch64.
Use `build/stage3 emit-llvm FILE` to inspect the IR. The [stream compiler](../docs/self-rebuild.md) now reproduces itself from the complete seed source. The ordinary bootstrap
still uses the broader C backend.

## Frozen profile

[seed.c100](seed.c100) is the complete self-hosted compiler source. The profile covers every feature used by that source.

- Dotted module names, offline project and standard library imports. Executables use a root `i32 main()` or an explicitly selected [async entry](../docs/seed-async.md). Libraries can be checked separately. A module can export functions, scalar constants, enums, structs and type aliases with `pub`. Only the root entry starts the program.
- [Hosted binary32 and binary64](../docs/seed-float.md), including direct decimal rounding, bit conversions, explicit fused operations, checked casts and exact product and multiply-add contracts.
- [C exports and callbacks](../docs/seed-exports.md) for the hosted Linux x86-64 ABI.
- [C imports](../docs/seed-imports.md) with checked declarations, generated C11 headers and explicitly selected adapters.
- [Checked parallel batches](../docs/seed-parallel-map.md) with ordered results and synchronous joins.
- The scalar types `i8`, `u8`, `i16`, `u16`, `i32`, `u32`, `i64`, `u64`, `isize`, `usize` and `bool` for constants, locals, parameters and return values. Top-level constants accept [checked scalar expressions](#top-level-constants). Only signed literals may have a leading minus.
- Nominal enums, named scalar aliases, qualified members and equality tests.
- Nominal structs with up to 64 fields, including nested structs and inline arrays, ordered construction and mutable field access.
- Fixed-size arrays of scalars, thin functions and structs with checked indexing, `.len`, assignments and value copies.
- Shared `slice<T>` and exclusive `slice_mut<T>` parameters and locals, checked `view` and `view_mut` ranges, indexed access and `.len`.
- [Tagged values](#tagged-values), exhaustive two-arm matches and early error propagation.
- [Explicit generic functions](#explicit-generic-functions) with checked concrete instances.
- Named parameters, forward calls, mutual recursion and `void` functions.
- Named and inline thin function signatures with scalar, struct, array, slice or callback parameters and a non-borrowed or `void` result. Named functions can accept and return callbacks. Locals, [record fields and array elements](../docs/seed-callable-fields.md) can store, copy and reassign them.
- [Cooperative tasks](../docs/seed-async.md) with direct calls and named async callbacks, scoped spawning, checked suspension, typed results, cancellation, timers and byte input.
- [Owned and borrowed scalars](../docs/seed-ownership.md), [structs and arrays](#whole-object-ownership) and [tagged values](../docs/seed-ownership.md#owned-options-and-results), including moves, mutable access and scoped arena storage.
- [Borrowed synchronous callbacks](../docs/seed-borrowed.md) with data and callback parameters and non-borrowed results. Forward a `fn_ref` parameter directly or pass a local function slot or closure with `borrow_fn`.
- Initialized locals with explicit types or `auto`, optional local `const`, assignment, lexical blocks, `if`/`else`, `while`, `break`, `continue`, `return`, void calls and `#check`. The initializer is checked before the name enters scope. Each block rejects statements after an unconditional jump.
- Checked `cast<T>(x)` between any two supported integer types. The operand is typed independently of the target and evaluated once. An out-of-range conversion traps with `T0009`.
- Checked `#pure`, `#noalloc`, `#noblock` and `#effects(...)` promises on functions, including mutually recursive functions.
- Executable `#requires` and `#ensures` clauses on functions and `#invariant` predicates on loops. A restricted verifier checks `#terminates` functions, unsigned loop variants and [local `#prove` statements](../docs/seed-assert.md). Use stage 0 for general proof reports.
- Arithmetic and ordering on matching integers, equality on matching scalars, and boolean logic with short-circuit evaluation. A typed arithmetic peer or the enclosing declaration, argument or return type selects literal width. Unconstrained integers default to `i32`.
- The compiler rejects extensions beyond this profile. Use stage 0 for the wider development language, including general ownership, live edits and general loop proofs.

For example, both sides of this comparison use `u32`. The leading decimal literal receives its width from the parameter.

```c
module bounds;
bool below_max(u32 x) { return 4294967295 > x; }
i32 main() {
    bool ok = below_max(4294967294);
    #check(ok);
    return 0;
}
```

Each operation checks the range of its own integer type. For example,
combine two bytes by widening each one before doing arithmetic.

```c
module bytes;
#pure u16 combine(u8 low, u8 high) {
    return cast<u16>(low) + cast<u16>(high) * 256;
}
i32 main() {
    #check(combine(255, 255) == 65535);
    return cast<i32>(combine(42, 0));
}
```

An out-of-range literal such as `u8 x = 256;` fails at compile time with
`E0401`. An arithmetic overflow traps with `T0001`, including division or
remainder of the signed minimum by `-1`. Division or remainder by zero
traps with `T0002`. A cast checks its input after the input expression
finishes. For example, given `u8 x = 255;`, `cast<u16>(x + 1)` traps during
addition. Writing `cast<u16>(x) + 1` produces 256.

The address-width types `isize` and `usize` are 64 bits on the supported
target. They are distinct from `i64` and `u64` in assignments, operators
and callback signatures. Use a checked cast to convert between them.
Give a large literal its type before casting, since the input to a cast
is typed independently and an unconstrained literal defaults to `i32`.

```c
module limits;
const i64 LOW = -9223372036854775808;
const u64 HIGH = 18446744073709551615;
i32 main() {
    usize end = cast<usize>(HIGH);
    #check(LOW / 2 == -4611686018427387904);
    return cast<i32>(end - 18446744073709551573);
}
```

A loop jump targets the innermost enclosing loop. A `continue` reevaluates its condition. The checker treats a loop as potentially falling through, even with a literal `true` condition. For example, this function infers `n` as `u32` and checks the conversion to `i32` on return.

```c
module jumps;
i32 main() {
    auto n = cast<u32>(0);
    while (true) {
        n = n + 1;
        if (n < 42) { continue; }
        break;
    }
    return cast<i32>(n);
}
```

Each invocation checks preconditions in source order before running the body.
Postconditions see the original parameter values and, for a non-void
function, the value of `result`. A shared exit checks them in source order
after evaluating the return expression once. A void function reaches the
same exit on either an explicit return or ordinary fallthrough.

```c
module guarded;
i32 next(i32 x)
    #requires(x < 2147483647)
    #ensures(result == x + 1)
{
    x = x + 1;
    return x;
}
i32 main() { return next(41); }
```

Predicates may contain scalar parameters, constants, array and slice lengths,
comparisons, checked arithmetic and boolean logic. Calls and casts in a predicate are rejected.
A false precondition traps with `T0004`, a false postcondition with `T0005`
and a failed body `#check` with `T0003`. Arithmetic traps retain their own
code and expression span. Replaced host stubs cannot carry contracts.

## Top-level constants

Stages 1–3 resolve scalar declarations before checking initializers. A
constant may use another constant from the same module in either source
order, or refer to an imported public constant by its qualified name.
Parentheses in expressions preserve the binding. For example, `(limits).CAPACITY`
refers to the same public constant as `limits.CAPACITY`, and `(palette.Color).Green`
selects the same member as `palette.Color.Green`. This also applies inside
callback contracts. Named aliases retain the underlying scalar type. Enum
members and enum constants compare by equality within their nominal type.

```c
module limits;
const u16 CAPACITY = cast<u16>(PACKETS) * 256;
const u8 PACKETS = 6 * 7;
const bool READY = PACKETS != 0 && CAPACITY / cast<u16>(PACKETS) == 256;
i32 main() {
    #check(READY && CAPACITY == 10752);
    return cast<i32>(PACKETS);
}
```

Each integer operation checks its own width. Overflow, unsigned underflow,
an out-of-range conversion, zero divisors and signed minimum divided by
or reduced modulo −1 give `E0401` before code generation. Ordinary local
initializers still run with executable guards. An integer cast checks
its operand independently, so `cast<u64>(4294967296)` has an invalid
default `i32` literal. Give the operand a wider declaration first.

The checker validates the types, names and literal ranges on both sides
of `&&` and `||`. Evaluation visits the right side only when needed.
For example, `true || 1 / 0 == 0` is valid and `true || missing` is an
error. Every top-level declaration must itself evaluate successfully.
An evaluated cycle receives `E0400`. Calls, addresses and aggregate
initializers are outside the constant language.

The seed caches completed values as unsigned magnitudes with a separate
sign and emits only normalized C literals. Folded unsigned and Boolean
values supply exact bounds and truth values for local range checks.
Contract matching still distinguishes separately declared bindings.
The seed still limits expression checking to 128 nested edges within
one initializer. Constant evaluation uses an explicit stack of up to
512 expression nodes across at most 256 pending declarations. These
two evaluation limits match stage zero. The evaluator reuses completed
dependencies and counts only the branches taken. It uses the poll spill
area before body checking, without changing the runtime frame budget.

## Nominal enums

Each enum declaration creates a distinct scalar type. Its members are
stored as unsigned 32-bit ordinals starting at zero in declaration order.
Only values of the same enum can be compared with `==` or `!=`.
Arithmetic, ordering, integer conversions and explicit ordinal assignments
are rejected. Each enum needs at least one member and each name must be
unique within that enum.

A type alias shares the identity of its target. The compiler resolves
forward references to enums and aliases before checking ordinary function
signatures. For example, both member selections below denote the same value.

```c
module lights;
type Signal = Light;
enum Light { Red, Green, Amber };
const Signal START = Light.Red;
i32 main() {
    #check(START == Signal.Red);
    return 0;
}
```

The [traffic light example](../examples/seed_enums.c100) uses a callback
with a postcondition that compares two enum values. The compiler itself
uses the `Phase` enum to select each pass over the modules.

    build/stage2 build examples/seed_enums.c100 -o build/seed-enums
    build/seed-enums

## Structs and nested values

Each `struct` declaration creates a distinct type. Write every initializer
with its field name and in declaration order. The compiler evaluates them
once, from left to right. Fields can hold integers, booleans, enums, other
structs and fixed arrays of scalars or structs. Aliases, imported types
and forward references work in fields. An empty struct is also valid.

Structs are copied by value in assignments, function calls and returns.
A writable local or parameter allows assignment to one field at a time.
The following program returns 42 and verifies that updating a parameter
preserves the original record.

```c
module scores;
struct Score { i32 value; bool active; };
#pure Score increase(Score s) {
    if (s.active) { s.value = s.value + 1; }
    return s;
}
i32 main() {
    const auto first = Score{value: 41, active: true};
    auto second = increase(first);
    #check(first.value == 41);
    return second.value;
}
```

The [struct example](../examples/seed_structs.c100) also uses enum fields
and a callback. The compiler itself passes a `ModulePath` record between
the import parser and loader. A `pub struct` can be constructed by importers
using the module qualifier, for example `scores.Score{value: 1, active: true}`.

    build/stage2 build examples/seed_structs.c100 -o build/seed-structs
    build/seed-structs

Compare individual fields in ordinary expressions or `#check`. Record
equality, top-level record constants and field selection in `#requires`
or `#ensures` are rejected. Fields can hold named thin callbacks or tagged values.
Borrowed fields remain outside the profile. A struct can declare up to 64 fields. The longest chain
of record, tag and callback dependencies has a depth limit of 32,
counting the outermost declaration. Cycles are invalid, including through aliases and arrays.

The [queue example](../examples/seed_nested.c100) stores an array of
frames, each with a header and its own byte array. Assigning
`queue.frames[slot].bytes[end]` checks `slot` before evaluating `end`.
A trap at either index stops the assignment before its right-hand side.
An assignment to a whole frame copies the header and all bytes.

    build/stage2 build examples/seed_nested.c100 -o build/seed-nested
    build/seed-nested

## Fixed-size arrays

An array type consists of its element type and positive decimal length.
The initializer must supply exactly that many elements. An explicit
element type sets the width of integer literals. With `auto`, the first
typed element sets the width, and an all-literal integer array defaults
to `i32` elements. The type of `.len` and every index is `usize`.

```c
module scores;
type Scores = u8[3];
i32 main() {
    Scores values = [10, 20, 11];
    values[2] = values[2] + 1;
    i32 total = 0;
    usize i = 0;
    while (i < values.len) {
        total = total + cast<i32>(values[i]);
        i = i + 1;
    }
    return total;
}
```

The seed evaluates the array and index once, in that order. An index
greater than or equal to the length traps with `T0006` at the subscript
expression. An assignment checks its destination before evaluating the
value to store. Accessing `.len` evaluates its base, including any calls
or traps. Contracts permit `.len` on array parameters and results. They
reject indexing and array constructors.

Arrays copy by value when assigned, passed or returned. A callback with
an array result uses a named alias for the result type. The seed wraps
each distinct array type in a C struct to preserve these copy semantics.
The compiler itself iterates over a `Phase[7]` array of declaration passes.
The [array example](../examples/seed_arrays.c100) checks that an update in
a callee leaves the caller's original array intact.

    build/stage2 build examples/seed_arrays.c100 -o build/seed-arrays
    build/seed-arrays

A stored fixed array or record can hold up to 65,536 logical cells. A
record must also fit in 1,023 eight-byte storage words. The checker
caches both widths in dependency order. An array counts its length
times the logical size of its element.
A struct counts the sum of its fields, with a minimum of one cell for
an empty struct. For example, a record with a `usize` length and a
`u8[256]` buffer costs 257 cells. An array with one such record fits.
A record with a `u8[512]` buffer and the same length field costs 513
cells. An array of 127 such records fits. 128 elements require
65,664 cells. The seed reports `E0200` with `cells-per-array`, a limit
of 65,536 and a request for 65,664. Stage zero accepts the larger array.
The same gap remains for a parameter of 65,537 single-cell elements.
A row can initially have unit stride while the compiler resolves a
forward reference. The final layout check multiplies in 64 bits and
reports the innermost excessive extent. For instance, 65,536 elements
with 65,537 cells each require 4,295,032,832 cells.
Removing that gap requires separating the checked length of a
declaration from the storage a particular operation needs. In
particular, a parameter can describe a buffer too large for the
compiler's copy, frame or scratch budgets. A declaration-only extent
is never a usable buffer address.

The [frame reader test](../tools/test_seed_array_native.py) checks
callback signatures for 16,384-byte, 32,768-byte and 65,536-byte frames. The
[freestanding test](../tools/test_seed_transform_native.py) processes
all three sizes through the public borrowed-view ABI. Each window starts
halfway through its frame. It checks the final byte, an out-of-bounds lookup,
preservation of the input, and output and result rollback. The fixed
frame itself is not constructed as a local.

The array and temporary limits are independent. A 65,536-cell parameter
can be indexed directly. A `u8[8184]` temporary takes 1,024 slots,
one identifier and 1,023 eight-byte words. Even one extra byte
requires another word and exceeds the temporary budget. Ordinary and async
record copies also use their word count. Each byte field or row inside
a record rounds up independently. For example, a record containing
`u8[2047]` and a trailing `u64` uses 2,048 logical cells, 257 words
and 258 temporary slots. Arrays of records and nested arrays
use the same rule. Three rows of `u8[681]` each need 86 words, so a
copy costs 259 slots including its identifier. A row of `u8[1]` still
uses a full word. Tags reserve their full logical payload, and non-byte
scalar arrays retain their logical charges.
An array of 1,023 `u16` literals uses all 1,024 temporary slots.
A `u16[1024]` literal
requires at least 1,025 and fails with `temporary-slots-per-function`.
Other expressions, retained copies and spills can exhaust the budget
sooner. Values saved across suspension, VM frames, transform scratch
and capture limits continue to count one logical cell per byte.
The checker resolves forward references before enforcing both bounds,
including arrays inside `Option` and `Result`. Nested arrays use a type
alias for each inner dimension. For example, `type Row=u8[3];` and
`type Grid=Row[2];` define a six-cell grid. Indexing checks each dimension
separately. A row copies by value, while `view_mut(grid[1],0,3)` borrows
its storage. Stored arrays use the same 256-edge type limit as aliases.
The 8,192-entry row type table is shared by array types used as
elements of arrays or slices, tagged elements and element types of
arrays with 257 through 65,536 elements.
For the latter, repeated uses share one entry per element type and
256-element length band.

An unused record declaration needs no temporary or runtime storage.
The checker can validate layouts through `2^60 - 1` logical cells, the
number of eight-byte slots that fit in the target's signed 64-bit byte
offset range. It checks each addition before summing fields and counts
a tag as one cell plus its largest alternative. Size overflow gives
`E0400`. Shared child layouts are cached, including the larger branch
of a tag whose payload exceeds the storage limit. The C bridge emits
an opaque declaration for such records and tagged types.

An unused scalar array alias can describe up to 256 dimensions and
`2^60 - 1` cells without allocating a value. The resolved type path
also counts each record field, tag, pointer, slice and function
signature toward the 256-edge language limit. A local scalar array
can use all 256 dimensions. A local array of `fn(i32)->i32` can use
255. Passing either by value uses another edge for the enclosing
function, so the maxima are 255 and 254 respectively. The compiler
reports `E0400` at the overflowing declaration.

Declare the inner rows first. Each unresolved forward
row traverses three syntax nodes in the resolver's separate 256-node
budget. For example, a chain ending in `type A0=i32;` permits 84 forward
rows and rejects 85. Expression nesting and postfix operations also
retain their own bounds.

Layout checking performs division before multiplication to catch overflow.
The compiler records each oversized dimension on its bracket token,
outside the packed value IDs. The editor can display the exact type.
A record field or an `Option` or `Result` alternative can describe such
an array too. For example, `type L=u8[1048576]; type T=Option<L>;`
declares a 1,048,577-cell layout without allocating it. If an array exceeds
the storage limit, the containing record or tag also has no runtime
representation.
Callback signature cycles remain errors. Trying to store a wide array
directly reports `E0200` with the requested width. Arrays of records
still need a materializable layout. The 64-field and 32-level limits still
apply to record declarations.

An attempt to use a larger record as a value, parameter,
return type, slice element in a binding or pointer target in a binding
fails with `E0200`. This includes inactive alternatives of a tagged value.
A 1,023-word synchronous copy and its identifier fit exactly in the
[1,024-slot function budget](#implementation-limits). A function can
forward such a parameter to a `void` callee. A second temporary in
that function exceeds the budget. Captures, arrays, async frames and
the interpreter value stack keep their independent limits.

A record constructor initializes a fixed array of plain nonnegative
integer literals directly in its field. Each literal is range-checked
against the declared element type. Two such `u64[256]` fields require
513 slots for the whole record including its identifier. Introducing a
call, read, cast or arithmetic operation in either table restores the
separate array temporary and ordered element evaluation for that table.
Copying an existing array into a field still charges for the copy.

## Whole-object ownership

An owner can hold a [thin function slot](../docs/seed-ownership.md#thin-function-slots),
a copyable struct, an `Option` or `Result`, or a fixed array of scalars,
enums or structs. Use an alias for the array in a
pointer type, as in
`type Row = u64[2]` and `own Row* p = alloc([1,42])`. Matching a pointer
checks the access mode, the nominal struct or enum identity and the
exact array length and element type. Type aliases preserve this identity.

```c
module bundles;
type Row = u64[2];
struct Box { Row data; };
#pure Box read(Box* p) { return *p; }
void store(mut Box* p, Box b) { *p = b; }
i32 main() {
    auto p = alloc(Box{data:[1,42]});
    auto saved = read(p);
    store(&mut *p, Box{data:[0,0]});
    free(p);
    return cast<i32>(saved.data[1]);
}
```

The example returns 42. A read copies the entire value, so replacing or
freeing the object leaves earlier copies intact. Use `move p` to transfer
ownership. Use `alloc(r, value)` in `arena r` for storage that expires on
scope exit and cannot be freed or transferred.

The generated C evaluates the initializer before allocating storage.
It requests `sizeof *ptr` bytes from `malloc`, including any padding, and
initializes the object through a pointer to its actual C type. Allocation
failure traps with `T0007` at the allocation expression. The existing
cell and temporary limits apply to copies and scoped storage.

The seed also supports [field and element access through named
pointers](../docs/seed-ownership.md#fields-and-array-elements). For
example, `p.data[0] = 42` writes through the owner in the example
above. Use `(*p)[0]` when the payload itself is an array. Shared
loans allow reads. Writes require a writable owner or mutable loan.

Use `&p.data[0]` or `&mut p.data[0]` to [borrow a field or
element](../docs/seed-ownership.md#borrowing-a-field-or-element).
The address refers to the selected part of the object. The loan
checker tracks conflicts across the entire source object. A
[local closure](../docs/seed-lambdas.md#array-and-tagged-captures)
can capture a shared loan of a whole array, `Option` or `Result`.
Structs and arrays cannot contain pointers, borrowed callbacks or slices.

## Read-only slices

A `slice<T>` borrows a contiguous range of an array or a named slice.
Use `view(source, lo, hi)` to borrow the elements from `lo` up to but
excluding `hi`. Both bounds are evaluated once, left to right, as `usize`.
The range must satisfy `lo <= hi && hi <= source.len`. An invalid range
or index traps with `T0006`. Empty ranges at either end are valid.
Elements can be scalars or structs. A slice alias may name a public
element type from another module, for example `type Read=slice<k.N>;`
or `type Write=slice_mut<k.N>;`. The interpreter and LLVM emitter both
require an import of `k` and reject an inaccessible `N` before execution.

Both `view` and `view_mut` can borrow an
[array field or dereferenced array](../docs/seed-ownership.md#views-of-array-fields),
including a path such as `table.rows[i].bytes`. The checker tracks the
loan through the source object. Use a local copy when the original
must remain independently writable.

```c
module scores;
#pure i32 first(slice<i32> scores)
    #requires(scores.len > 0)
{
    return scores[0];
}
i32 main() {
    auto data = [11, 42, 17];
    const auto middle = view(data, 1, 2);
    i32 score = first(middle);
    data[1] = 0;
    return score;
}
```

A shared slice copy refers to the same elements. It can be passed to another
function or callback, [captured by a local closure](../docs/seed-lambdas.md#shared-slice-captures)
or used as the source of a narrower view. Both capture modes keep the
underlying storage borrowed. A shared slice cannot be reassigned,
returned, stored in an aggregate or used to mutate its elements. Store a
temporary array in a local before taking a view.
The generated C represents a shared slice with a pointer to const elements
and a length. No additional allocation is needed.

While a shared view is live, the checker rejects writes to the entire
source array, including writes to disjoint elements. It follows copies
and narrower views back to the original binding. Straight-line code may
write the array after the last possible reference to every alias. The
seed conservatively counts later identifiers with the same spelling,
including occurrences in other branches. A member name immediately
after a dot cannot refer to a local. Earlier uses in the outermost
enclosing loop can be reached again. A block around a local view
makes the end of its lifetime explicit. Stage zero performs more precise
control-flow analysis.

The [binary search example](../examples/seed_slices.c100) passes views
of different lengths to a pure function. Contracts can inspect a slice's
length. Creating a view or indexing its elements inside a contract is
rejected.

    build/stage2 build examples/seed_slices.c100 -o build/seed-slices
    build/seed-slices

## Mutable slices

Use `view_mut(source, lo, hi)` to borrow a writable range of an array
or another mutable slice. The range and index checks are the same
as for shared views. A write checks the destination before evaluating the
value to store. The generated C uses a pointer to writable elements and
a length. The slice cannot be returned or stored in an aggregate.

```c
module scores;
#noalloc void award(slice_mut<i32> scores)
    #requires(scores.len > 0)
{
    scores[0] = scores[0] + 1;
}
i32 main() {
    auto scores = [10, 41];
    auto all = view_mut(scores, 0, scores.len);
    award(view_mut(all, 1, all.len));
    #check(all[1] == 42);
    return scores[1];
}
```

A mutable slice grants exclusive access to its source. While the slice
is live the checker rejects reads or writes through competing paths,
including a second borrow of a disjoint subrange of the same array. You
may pass the slice to a function or callback, or reborrow through it with
`view_mut` or `view`. A mutable child suspends access through its parent
until the child's last possible use. A shared child permits reads and
freezes writes. A mutable slice cannot be copied or rebound. Use a fresh
`view` when a callee expects a shared slice. A `const` binding cannot be
used to mutate elements or passed for mutation.

Borrow an element with `&s[i]` or, for a writable mutable slice,
`&mut s[i]`. A loan can also select a field of the element or index an
immediate view, as in `&view(data, lo, hi)[0]`. The checker follows the
loan through the slice to the original array. See the
[slice element example](../docs/seed-ownership.md#borrowing-through-a-slice)
for lifetime and bounds rules.

The seed keeps each borrowed argument live through subsequent arguments
and the call. It reserves the source while evaluating range bounds and
the destination while evaluating a store. For a local initialized directly
from a subview, the parent slice's last use can precede evaluation of the
bounds. An immediate subscript can reborrow the same source to compute
the index, including an array field inside a record. The temporary borrow
ends before access to the element. A conflicting path through the backing
array or a move of the owner during index evaluation remains invalid.

Indexing a mutable slice, including a read, counts as an external effect
and violates `#pure`. Reading `.len` and creating a view add no effect
by themselves. The compiler checks the mutable or shared parameter mode
when assigning callbacks. It propagates effects through direct calls and
uses the declared callback bound at indirect calls.

The [mutable slice example](../examples/seed_mutable.c100) reborrows the
last element and then resumes use of the parent. The
[ledger example](../examples/ledger.c100) updates a struct field through
a mutable slice and later sums the values through a shared slice.

    build/stage2 build examples/seed_mutable.c100 -o build/seed-mutable
    build/seed-mutable
    build/stage2 build examples/ledger.c100 -o build/seed-ledger
    build/seed-ledger

## Offline project imports

The compiler looks for `import numbers.step;` at `numbers/step.c100`
relative to the project root. The default root is the directory containing
the explicitly supplied source file. Use `--root DIR` on `check`, `emit-c`
or `build` to set one project root for the entire graph. The root source
can have any basename and may be outside that directory.

For example, save this library as `project/numbers/step.c100`.

```c
module numbers.step;
pub const i32 UNIT = 1;
i32 add(i32 a, i32 b) { return a + b; }
pub #pure i32 next(i32 x) { return add(x, UNIT); }
```

Save this entry point as `app.c100` next to the `project` directory.

```c
module demo.app;
import numbers.step;
i32 main() { return step.next(40) + step.UNIT; }
```

    build/stage2 lock app.c100 --root project -o build/example.lock
    build/stage2 check app.c100 --root project --locked build/example.lock --json
    build/stage2 build app.c100 --root project --locked build/example.lock --opt 2 -o build/example
    build/example
    echo $?

The example exits with status 42. The final module component, `step`,
is the only qualifier the import introduces. `step.add` is private.
An exported `pub enum Color { Red, Green };` in that module would make
`step.Color` and `step.Color.Red` visible to importers. A `pub type` alias
can also expose a type under a second name. Imported function signatures
retain their defining types, predicates and checked effect bounds.

Each file must declare the requested module name. The seed visits shared
dependencies once, collects all declarations before checking any body,
and rejects cycles, qualifier collisions and attempts to shadow a visible
name. It refuses symlinks at every imported path component, duplicate
physical files and output paths that would overwrite an input. It performs
no network lookup. Stages 1–3 resolve `std.*` against the installed library
beside the compiler's binary directory. A project cannot substitute its
own standard library. The installed `std.async`, `std.base64`, `std.channels`, `std.compress`, `std.core`, `std.csv`,
`std.http`, `std.io`, `std.json`, `std.math`, `std.mem`, `std.position`, `std.search`,
`std.slice`, `std.stream`, `std.text`, `std.url`, `std.utf8` and `std.ws` sources fit the
seed profile.

    build/stage3 check std/math.c100 --json
    build/stage3 build examples/seed_library.c100 -o build/scanline
    build/scanline

A diagnostic includes the originating filename and its local byte range.
JSON revisions cover the loaded sources in depth-first order. The
`tokens` command scans only the explicitly supplied source. Runtime traps
report byte ranges within the function's own source file.

## Thin callbacks and effects

The [callback example](../examples/callback.c100) passes a named function to
another function. A callback type can also constrain its effects and
carry predicates. This program accepts an unannotated implementation
because the compiler infers that `next` is pure.

```c
module guarded_callback;
type Step = fn(i32 x) -> i32 #pure #requires(x < 100) #ensures(result == x + 1);
i32 next(i32 n) #requires(n < 100) #ensures(result == n + 1) { return n + 1; }
#pure i32 apply(Step step) { return step(41); }
i32 main() { return apply(next); }
```

Synchronous thin signatures can also take another thin function as
an argument or return a named thin alias. For example, a function with
type `fn(Step)->Step` can accept and return the guarded callback above.
Nested parameters may use inline signatures. The inner positions
require identical contracts, termination promises and effect bounds.
The checker caches a pair of equal signatures only after checking
all children. A separate layout comparison cannot establish semantic
equality. A cyclic signature is rejected before the compiler emits it.

Callback parameter names are optional. Contracts compare each predicate
in source order, matching parameters by position and constants by their
declarations. Enum selectors in a guard must use the same type and import
bindings, even when a different alias would produce the same value. The
selected function checks its own guards at runtime.
The compiler emits typed C function pointers and evaluates the callee
before its arguments, each once from left to right. A callback cannot be
cast, compared or used in arithmetic.

A direct call uses the target's inferred effects. An indirect call uses
the declared bound of the slot, even if its initializer was pure. For
example, `auto f = next;` preserves the unbounded declaration of `next`.
Use `Step f = next;` to require purity when assigning the pointer.
The checker rejects an incompatible signature or a stronger demand on
an existing slot with `E0400`. An implementation whose inferred effects
exceed a required bound gives `E0600`.

An explicit `#effects(...)` list on a function or callback can contain
`alloc`, `external` (also spelled `external_write`), `block`, `suspend`,
`spawn`, `io`, `clock`, `random` and `foreign`. An empty list permits no
effects. Repeated names, including aliases for the same bit, are errors.
The bound intersects with `#noalloc`, `#noblock` and `#pure` in any order.
Access through an exclusive slice counts as `external`. Host stubs
replaced under `--host` and unbounded callbacks carry an unknown effect
that exceeds even an explicit list containing all nine names.
The checker propagates new effects through reverse direct-call edges
until the summaries stabilize, including calls inside an unreachable
branch. A pure function may still trap or diverge. A synchronous callback
signature with `#terminates` requires a source that also has that guarantee.
Indirect calls remain outside the seed's termination proof rules. The seed
rejects async termination promises and recursive callback signatures.
Synchronous aliases can accept other callback parameters and return a
thin callback. Nested slots must match exactly, including effects and
contracts.
Local bindings, parameters and function results accept inline thin signatures
such as `fn(i32)->i32`, with the same contract and effect checks as
named types. Parameters also accept inline borrowed signatures or named
`fn_ref` aliases. [Captureless lambdas](../docs/seed-lambdas.md)
produce thin function values with checked bodies and effect bounds.
[Explicit captures](../docs/seed-lambdas.md#explicit-captures) produce
local closures with checked snapshot values and shared loans.

## Explicit generic functions

Use `id::<u8>(42)` to check the literal and function body at a particular
width. A public template can be called with a module qualifier, for
example `math.id::<u8>(42)`. The [generics example](../examples/generics.c100)
also uses a recursive call and propagates an error from a generic function.

```c
module sample;
#pure T id<T>(T x) { return x; }
i32 main() {
    u8 answer = id::<u8>(42);
    return cast<i32>(answer);
}
```

    build/stage3 build examples/generics.c100 -o build/seed-generics
    build/seed-generics

Apply explicit type arguments to a named function. Parentheses may
surround the name, its module qualifier or both. For example,
`(library.first)::<Op>(left, right)` and
`library.first::<Op>(left, right)` share a specialization.
Scalars, enums, structs, fixed arrays, tagged values and thin function
signatures can be type arguments. Use a callback alias or spell out
a supported signature, including its guards and effects.

```c100
module invoke;
type Op=fn(i32)->i32;
i32 inc(i32 n){return n+1;}
T id<T>(T x){return x;}
i32 main(){
    Op f=(id)::<Op>(inc);
    return id::<fn(i32)->i32>(f)(41);
}
```

Both calls to `id` use the same checked instance. A signature with
different contracts, effects or async behavior selects another
instance. Ordinary callback and storage restrictions apply to the
concrete declaration. In particular, a template may use `slice<T>`
only if `T` is a valid slice element. Borrowed values, capturing
closures and `void` cannot be type arguments. The seed
reserves `Option` and `Result` as type parameter names. A generic function
cannot serve as `main`, replace a host stub or be used as a function value.

The compiler resolves each argument in the caller's scope, then checks
the concrete signature and body in the defining module. It binds type
parameters to resolved type identities. A private record therefore keeps
its identity across modules, and two aliases of the same type share one
specialization. Templates share an instance for
[structurally equivalent tagged callback types](../docs/seed-callable-fields.md#tagged-payloads),
including those passed through a pointer. Each call still checks
ownership, access mode and loan lifetimes.
Calls to the same specialization can recurse. Each instance undergoes
the ordinary checks for contracts, effects, loans and required proofs.

A function may declare a thin result directly, including
`fn(T)->T pass<T>(fn(T)->T f){return f;}`. The compiler binds each
inline signature in its specialization's type scope. A guarded parameter
or result sees constants from its defining module, including later
declarations. A capturing closure or borrowed `fn_ref` cannot escape
as this result. When both an ordinary function contract and a template
signature contain an unknown name, the installed checker can diagnose
the signature first. Both compilers reject the program.

A template with no concrete use is parsed independently. The compiler
checks its signature, contracts and statement syntax without registering
an executable function or making a proof claim. Unresolved names in an
unused body are allowed. Each specialization still receives all semantic
checks. The syntax pass supports synchronous and async templates, up to
128 nested parser levels and 128 operations in a single unparenthesized
expression chain. Within an async body, `await(x)` awaits a grouped
expression. A synchronous lambda inside that body still parses `await(x)`
as an ordinary function call. The binding index lists unused async
templates with verification status `unknown`.

Freestanding programs can include an unused async template when its
source meets the target profile. A concrete async implementation still
requires the hosted task runtime. The installed compiler can report
this target restriction before type errors in the specialization.
Interpreted live sessions support async templates through concrete
roots. Native live accepts unused async templates, checks their syntax
and rejects concrete task declarations and async specializations.
[C API builds](../docs/seed-exports.md) allow unused templates alongside
selected concrete exports. Some inline callback types remain outside
the unused-template parser. A template can wrap a thin
callback in `Option<T>` or either slot of `Result<T,E>`. Use named
aliases for nested callable signatures. [Async callbacks](../docs/seed-async.md)
can take or return a thin callback across suspension. The independent
[stage zero](../docs/generics.md) reports the instantiation chain for
more kinds of errors.

The installed compiler's `check --json` reports expanding recursion
as `E0400` at the triggering call. It follows the actual parent chain
to distinguish a cycle from a long acyclic sequence and includes up to
eight specialization locations in source order. A chain that wraps
a scalar in one `Option` per call reaches the same specialization
limit of 48 as the independent compiler. Adding multiple layers per
call can exhaust tagged storage sooner. The diagnostic identifies the
limit reached. A repeated call with the same resolved arguments reuses
its instance.

The limits are 32 type parameters per function, 48 instances along one
expansion path and 1,024 instances per compilation. Each new instance
also consumes space in the shared token arena, including a copy of the
declaration with its original byte spans. A large body can exhaust that
arena before the instance count reaches its limit.

## Tagged values

The [lookup example](../examples/seed_tags.c100) returns a
`Result<Option<usize>, LookupError>`. The inner value distinguishes a hit
from an absent key. The outer value reports empty or unsorted input.

    build/stage3 build examples/seed_tags.c100 -o build/seed-tags
    build/seed-tags

Use `Option<T>` and `Result<T, E>` in function and callback signatures,
aliases and locals. Payloads may be scalars, enums, supported structs,
supported fixed arrays, [thin callbacks](../docs/seed-callable-fields.md#tagged-payloads)
or nested tagged values. The surrounding type
determines what `Some`, `None`, `Ok` and `Err` construct. A `match` checks
both alternatives and copies each payload into an arm-local binding.
Postfix `?` propagates `None` or an error of the same type. Early returns
still check the enclosing function's postconditions.

Parenthesized constructor names such as `((Some))(value)` follow
the same contextual typing, shadowing and ownership checks. The
[diagnostic tests](../tools/test_seed_diagnostics.py) compare the full
JSON reports for rejected pointer and closure payloads, a live owner
on the propagation path and the parser nesting limit.

The hosted compiler also accepts grouped intrinsic calls such as
`((view_mut))(a,0,2)`, `(alloc)((region),value)` and `(free)(p)`.
The same source loan is reserved before evaluating the view bounds.
Region allocations still require the innermost arena, and freeing a
heap owner still consumes it exactly once. The four names `view`,
`view_mut`, `alloc` and `free` remain reserved for ordinary bindings.
Record fields, enum members and callback parameter labels without
contracts may use these names. A callback contract puts the parameters
in expression scope, where the same reserved-name rules apply as in
a function body. Duplicate labels and members are rejected within their
own declaration. Grouping does not make an intrinsic available as a
first-class value or in specifications.

The freestanding profile still rejects `alloc` and `free` tokens,
including as member names. It can report a prohibited outer operation
before a nested allocation or an ownership error in the same expression.

The profile allows up to 8,192 distinct tagged types per compilation.
A chain of `Option` or `Result` with only scalar leaves can nest 48
levels deep. The compiler records this property when it interns each
type, checking both alternatives once. Even a shared graph of this
depth needs at most 49 cells for one value. Tags with other payloads
and the separate record and callback layout walks retain their limit
of 32. Temporary and owner budgets still apply. The profile excludes borrowed
payloads, capturing closures and arrays of tags. A [record field](../docs/seed-ws.md)
can hold a tagged value. Use
[an owner or loan of a tagged value](../docs/seed-ownership.md#owned-options-and-results)
to store or replace the complete value. A match on `*p` copies the
payload before the arm runs. Each arm that continues must leave
the same owners live. At [an early return with `?`](../docs/seed-ownership.md#early-returns-with-owners),
the seed checks all live owners and handles, including earlier
owner arguments still waiting for a call to begin. An operand that
consumes the final owner before returning its tag is safe to propagate.

The verifier checks tagged constructors and their payloads. A marked
function can match a tagged parameter, local, field or marked direct call.
The verifier checks both arms independently. For a loop-free
`#terminates` function containing `#prove`, it can establish an arm
from a local initialized directly with a constructor, or from the normal
continuation of a direct `i32 saved = item?;` declaration. Signed integer
payloads support equality with the saved value or an exact nonnegative
literal and checked addition of a nonnegative literal. Assigning to
a signed local or arm binding replaces that binding's value. Earlier
copies keep their original snapshots. The checker rejects mutable
aliases and discards arm facts at the join. An unreachable arm is still parsed and type-checked. Its assertions
remain visible as selected sites with no generated obligation.

In marked functions, `?` can propagate a named value,
a typed constructor or a marked direct call. Both the loop and loop-free
verifiers check payloads, callee requirements and every implicit return.
An enclosing postcondition on a propagating function must be literal
`true` or an entry Boolean parameter required by a matching `#requires`.
An assigned Boolean parameter in this loop-free proof profile can use
such a postcondition. Body assertions observe the updated value and the
exit checks use the entry snapshot. Other assignment limits remain.
Runtime checks
still execute through the common postcondition epilogue. The direct proof
inventory tracks both exits for an unknown tag. With proof time available
it can select one exit for a constructor or a pure, single-return helper
whose constructor contains no nested propagation.
See the [binary record example](../examples/binary.c100) for generic
helpers that inspect both alternatives of a `Result`.

## Loop guards

A `while` loop may declare multiple `#invariant(predicate)` clauses between
its condition and its body. The compiler checks them in source order
before evaluating the condition on every visit, including the first
visit, fallthrough and `continue`. A false predicate traps with `T0008`.
A `break` or `return` exits without another check. Predicates observe
current values, follow the same expression restrictions as preconditions
and cannot refer to `result`. A `#decreases` clause additionally
requires proof of strict progress at compile time.

## Restricted termination proofs

`#terminates` on a named function requires a proof at compile time even
when the function is private or unused. A failed or unsupported proof
gives `E0700`. The verifier collects proof obligations during checking,
then walks the direct-call graph from marked roots. A named synchronous
helper may omit `#terminates` when it has no effects and consists of a single
return expression over integer and Boolean parameters and result. The
[verified numerical product](../docs/seed-float.md) has a separate rule.
These are local proofs. They do not add a promise to a function type or
qualify a worker for `parallel_map`. Indirect calls, replaced host functions
and recursion remain outside this rule.

For loop-free obligations, `false && expr` and `true || expr` skip
the right operand. A literal `if` condition also excludes obligations
on the impossible arm or fallthrough. The checker inspects at most 128
enclosing facts for this refinement. Type, ownership, effect and call
graph checks still apply to the whole function. In particular, even an
unreachable recursive edge prevents a termination proof.

The seed checks each reached helper before its callers, using its own
preconditions. All calls must establish the callee's preconditions. All
return paths must establish its postconditions. A narrow exception allows
a bare parameter plus a nonnegative integer literal in an unmarked,
contract-free helper. Every incoming call in the proof graph must prove the
sum fits. The argument can be a literal or a name with a sufficient upper
bound from the caller's preconditions or loop-free branch guards. For example,
`#requires(x<2147483647)` on the caller suffices for a call to
`i32 inc(i32 x){return x+1;}` with that same value. A possible intervening
write invalidates the bound. Calls in a forward loop proof still require
an independent helper proof or a literal argument. The private proof never
promotes the helper's own overflow check to a global guarantee in
`prove --strict`. Ordinary calls retain all runtime checks.

The seed allows up to 128 frames, 32 consecutive inferred helpers and
50,000 expanded call edges per root, counting repeated calls separately.
The dynamic 512-frame limit still applies to the whole program. Stage zero
uses an independent acyclicity check and limits nested specialization to
32 levels and 8,192 additional syntax nodes per total function. A proof
that exceeds a limit can give `E0700` even when the other compiler accepts
it. See the [cross-stage cases](../tools/test_seed_termination.py).

The verifier looks for a witness satisfying all preconditions using
four assignments of zero and one to integer, boolean and slice-length
parameters. It checks expression safety, assertions, preconditions at
calls and postconditions on each normal exit. It tracks branch facts
and understands comparisons, simple arithmetic and unsigned midpoints
of ordered bounds. Runtime checks stay in the executable.

An unsigned divisor guarded by `p != 0` is nonzero on the true
edge. The false edge of `p == 0` gives the same fact. This loop-free
rule requires a direct read of the same binding with no possible
intervening assignment on that path. Signed division still needs the
separate minimum-value overflow check.

In loop-free code the verifier tracks upper bounds through immutable
unsigned locals, constant division and remainder, widening and bounded
narrowing casts, addition and multiplication. A guarded unsigned count
can fit a signed result, as in the [gunzip transform](../docs/seed-transform.md). It checks guards on
byte-slice reads and writes. For example, after checking `offset <= bytes.len`
and `bytes.len - offset >= 2`, it allows access to `bytes[offset + 1]`
and the end cursor `offset + 2`. The cursor can equal the length.
See the [endian codecs](../std/io.c100) and the
[negative tests](../tools/test_seed_io.py).

Loop-free proofs also accept widening between signed integer types. For
signed addition, subtraction and multiplication up to `i32`, the checker
can bound each result using both endpoints of its operands. It computes
all four products in `i64`, checks the result against the source operation's
type and rejects an unsafe intermediate even if later arithmetic would
bring the final result into range. For example, if `x` is an `i8`,
`127 - 255 * cast<i16>(x)` reaches 32767 at -128. Raising 127 to 128
would overflow. This interval rule does not multiply `i64` endpoints.

Loop-free functions can reassign signed and unsigned integer locals.
Each assignment checks its right-hand side before invalidating comparisons
across that write. Even a conditional write can invalidate an earlier guard.
The verifier can exclude a write when the current path
and the write require opposite outcomes of one condition occurrence.
An unsigned copy retains the value read at initialization until a
possible assignment to the copy. Unsigned parameter writes require a
function without postconditions. This proof still requires signed parameters
to remain unchanged. It does not infer a fresh equality from a signed
assignment. Fixed byte arrays also admit reads when the verifier proves the
index below the declared length.

The same proof accepts a bare `while(false)` because no path enters its
body. The compiler still checks names, types, loans, effects and call cycles.
Body expressions cannot trap on this path, and no branch facts escape the
body. Writes can still invalidate earlier comparisons conservatively.
This exception requires a literal false condition and no loop annotations.
The forward proof for functions with `#prove` or `#decreases` still requires
a variant on each loop.

For a [view of an array field](../docs/seed-ownership.md#proving-the-bounds),
both the loop-free and forward verifiers check the path to the field
and require `lo <= hi <= field length`. The loop-free verifier can
derive exact lengths from constant intervals, length endpoints and
copies of views. A guarded index can use a literal bound or the known
length of a fixed array. More complex arithmetic can still give `E0700`
even when stage zero proves the same function.

The right operand of `&&` can rely on the left operand being true. For
`||` it can rely on the left operand being false. Those assumptions expire
at the end of the expression. The same rules let a guard such as
`if (at > bytes.len || bytes.len - at < 4) { return false; }` establish
that four bytes are available. For unsigned addition, the verifier can
use `x <= ceiling - y` after checking that the subtraction itself is safe.
It can recognize an immutable literal equal to a type's maximum value.

Other assignments, indirect calls, host replacements and unrecognized
arithmetic remain unsupported in this loop-free fragment.
A proof search has a 50,000-step budget per function and a depth limit
of 48. Valid programs can exceed these limits. Use stage zero for a
broader proof language or an explanation of unresolved obligations.

### Unsigned loop variants

The [lower-bound search](../std/search.c100) works on the interval
`[lo, hi)`. Its invariant states that `lo <= hi` and `hi <= values.len`.
The verifier checks these facts before the loop, forgets the initial
values of `lo` and `hi` and uses the invariant and condition to bound
the midpoint. The update on either path must keep the invariant true
and strictly reduce `hi - lo`. Every `continue` counts as a backedge.

A function with `#decreases` uses a bounded forward proof. Each loop
must declare an unsigned variant of the form `hi - lo` or `hi`. The
verifier supports unit increments, [guarded decrements and division](../docs/seed-assert.md#unsigned-progress),
midpoints with positive literal divisors, reads from named slices and early
returns.
A `break` bypasses the next invariant and condition. The verifier
discards both at that loop's exit. Short-circuit conditions and
checked sums support guarded addition across `u8`, `u16`, `u32`,
`u64` and `usize`. With `x <= cap` and `y <= cap - x`, both `x+y` and
`y+x` fit the type of `cap`. The verifier records the unsigned type
with each sum. A proof that 254 + 2 fits a `u32` cannot justify adding
the same values in `u8`. See [capped backoff](../std/math.c100) and
the guarded strides in
[UTF-16 positions](../std/position.c100).

Marked helpers whose contracts have already been checked can supply a
lower result bound. At each call, the verifier can discharge a conjunction
of unsigned order comparisons using literals, names and lengths of named
sequences. It substitutes the caller's current values for the helper's
parameters. For example, the [CSV reader](../std/csv.c100) checks that a
quoted field ends before or at its closing cursor and that the cursor
fits the input, including the call after a loop. The verifier rejects
unsupported or unresolved preconditions and parameter writes in
functions with postconditions. Use stage zero for more complex proofs.

### Nested loops and assignments

Every nested loop must establish its own invariants and strict progress.
A nested loop may write an enclosing unsigned counter when the outer
snapshot is strictly positive and the current value is proved zero.
For a difference measure both endpoints remain protected. The verifier
scans for possible writes to unsigned variables, gives each such binding
an unknown value at the loop head and retains facts about unchanged
bindings. It checks every resolved assignment against the scan before
accepting the proof. An `if` with two continuing branches forgets the
values of variables assigned on either path. A `match` starts each arm with the incoming bounds and
forgets bounds for variables written in any arm at a continuing join.
The [JSON parser](../docs/seed-json.md) exercises these joins, checks on
slice endpoints and immutable copies of cursor values.

The [URL example](../examples/url.c100) parses an HTTP request and
escapes one component. The [decoder](../std/url.c100) first checks
the input, then writes the result. Inside each pass a loop over two
hexadecimal digits leaves the outer input cursor unchanged. The proof
uses that fact to advance the cursor by three bytes after checking the
escape. The [chunked HTTP example](../examples/chunked.c100) exercises
nested loops over frames and payload bytes. The
[regression tests](../tools/test_seed_url.py) compare the runtime
results with stage zero and check rejection of unsafe changes.

### Byte slices and memory operations

The [memory example](../examples/memory.c100) uses `std.mem` to find a
delimiter, compare a binary prefix and clear the payload. The verifier
checks each array initializer and both endpoints of a view. A child
view can supply an upper bound on an index into an ancestor. The reverse
direction is unsafe because a child may be shorter. For a unit increment
of a `usize` index the verifier requires a strict bound before adding one.

In the unsigned loop fragment the verifier also checks indexed stores
through named mutable slices and fixed arrays. It proves the index lies
below the length and checks the right-hand side separately. A narrowing
unsigned cast needs a bound within the destination type's range. Conditional stores
preserve lengths. The verifier tracks no contents across stores.

The [Base64 decoder](../std/base64.c100) checks
`width <= out.len - pos` before writing. If `width >= 2`, the second
byte fits because `pos + 1 < pos + width <= out.len`. A cursor may
reach the length, while each stored index must be strictly smaller.
See the [example](../examples/base64.c100) and
[boundary tests](../tools/test_seed_base64.py).

A signed literal returned from a loop function can
discharge a comparison in a postcondition. Zero and negative zero compare
equal, including in a disjunction.

## Reproducing the profile checks

After bootstrap, build the midpoint and callback examples.

    build/stage2 build examples/midpoint.c100 --opt 2 -o build/seed-midpoint
    build/seed-midpoint
    build/stage2 build examples/callback.c100 --opt 2 -o build/seed-callback
    build/seed-callback
    echo $?

The callback example returns exit status 42. Run the differential suites
to compare the seed with stage zero at both optimization levels.

    python3 tools/test_seed_types.py
    python3 tools/test_seed_flow.py
    python3 tools/test_seed_contracts.py
    python3 tools/test_seed_invariants.py
    python3 tools/test_seed_effects.py
    python3 tools/test_seed_effect_sets.py
    python3 tools/test_seed_callbacks.py
    python3 tools/test_seed_widths.py
    python3 tools/test_seed_wide.py
    python3 tools/test_seed_constants.py
    python3 tools/test_seed_modules.py
    python3 tools/test_seed_library.py
    python3 tools/test_seed_termination.py
    python3 tools/test_seed_decreases.py
    python3 tools/test_seed_mem.py
    python3 tools/test_seed_generics.py
    python3 tools/test_seed_tags.py
    python3 tools/test_seed_io.py
    python3 tools/test_seed_unicode.py
    python3 tools/test_seed_binary.py
    python3 tools/test_seed_base64.py
    python3 tools/test_seed_url.py
    python3 tools/test_seed_std.py
    python3 tools/test_seed_enums.py
    python3 tools/test_seed_structs.py
    python3 tools/test_seed_arrays.py
    python3 tools/test_seed_nested.py
    python3 tools/test_seed_slices.py
    python3 tools/test_seed_mutable.py
    python3 tools/test_seed_ownership.py
    python3 tools/test_seed_aggregate_ownership.py
    python3 tools/test_seed_tagged_ownership.py
    python3 tools/test_seed_propagation.py
    python3 tools/test_seed_projected_loans.py
    python3 tools/test_seed_loan_captures.py
    python3 tools/test_seed_slice_captures.py
    python3 tools/test_seed_projected_views.py
    python3 tools/test_seed_projected_proofs.py
    python3 tools/test_seed_sanitize.py

## Implementation limits

The scanner validates UTF-8 and records byte spans in indexed buffers. The
parser collects type names, resolves struct layouts, array and slice
types and aliases, collects ordinary declarations and finally checks bodies and
contracts. It resolves names, tracks fallthrough and builds each
expression in token-indexed buffers. It propagates operand types before
emitting typed temporaries and branches in C. The seed accumulates decimal
magnitudes in `u64`, checking each digit before multiplication. It emits
normalized digits directly and uses the C99 `INT64_MIN` macro for the
signed 64-bit minimum. Only the selected arm of a short-circuit expression
evaluates its right operand.
[seed_rt.h](seed_rt.h) checks each arithmetic domain and limits generated
call depth to 512. No generated source reaches Clang until the compiler
accepts the whole file.

The profile accepts up to 1,024 source files, 128 import edges along one
path and 4 MiB across the project, including one byte between files.
The hosted and direct seed compilers charge the same separators. The token budget is
524,285 slots, including one separator between files and any generic
expansions. Lifted lambdas also consume slots. Relative import paths
may use at most 4,095 bytes including the `.c100` extension. The
compiler limits unresolved alias chains to 128, combined block and
expression recursion to 128 and parameters to 64. The 1,024 temporary
slots per function charge one slot per expression temporary plus one for
each scalar cell in a copied record or array. Synchronous copies of arrays
and records charge each `u8` row in groups of eight, including a final
partial group. A slice temporary costs two
slots. A direct synchronous call to a named function with integer
or Boolean parameters and result can retire the argument slots once the
call finishes. All arguments must be nonnegative integer literals,
Boolean literals or integer or Boolean names. The C emitter reserves the
result outside a nested block and declares the argument copies inside it.
All copies must fit alongside the result and any earlier live temporaries.
Other calls retain the conservative per-function charges. The compiler
reports the first error using byte offsets. Integer overloads, inferred function signatures, rich diagnostics
and library-only builds are outside this profile.

### Token and type storage

Each compiler bank has 524,288 cells. Token storage reserves slot
zero and two trailing slots. Task handles, packed callbacks, join handles, enums and
records each have a separate range of declaration numbers above the
token positions. Tagged types keep the full introducing token separate
from the hash chain link. Array IDs store the low eight bits of length
minus one. Above 256 elements, the interned row pairs the element ID with
the upper six bits of that length code. The chain link uses the low 14
bits of the second row word, including zero for the end of a chain.
Bits 14–19 carry the upper length bits and bits 20–28 cache the
element's dimension count (0 through 256). The lookup compares both
keys before reusing a rank. The largest encodable array type ID is
812,670,975, below the first slice ID of 900,000,000.

Pointers use compact element ranks for arrays. The maximum payload
271,736,831 fits the stride of 280,000,000. Ownership and the two loan
modes occupy disjoint ranges ending below 2,140,000,000. Increasing the
token limit requires checking these bounds again, along with the bank
layouts in the host and stream adapters. An installed compiler must
still be able to read the compiler source used for the upgrade. Build
an intermediate release first if that source exceeds its token budget.

### Root name lookup during C generation

After declaration checking, the compiler indexes the completed root
scope of large programs in the late array typedef table. This avoids
scanning thousands of declarations per body reference when regenerating
the compiler. Only an exact match of the linked scope head enters the
index. Local bindings and earlier scopes retain their original order.
A probe cluster exceeding 64 entries leaves the entire index unpublished.

Each slot holds zero, a declaration token, or an array type ID. The
ranges are disjoint. A new file-wide wrapper can replace a declaration
token just as it can occupy an empty slot. If lookup encounters a
wrapper, it restarts at the original root scope. This preserves all
typedef slots and the order and meaning of generated C. The
[array regression](../tools/test_seed_arrays.py) forces two names
and a matrix wrapper into the same bucket.

Five alternating pairs on Linux x86-64 measured a 5.52× median
within-pair CPU speedup for this cold bootstrap step. Every run
emitted 5,497,563 identical bytes of C with SHA-256
`87a55ad4cabff9ebb43c3ad9096d1c15d54c139c37f032cdebcd80f75ad77fac`.
Both stage 1 executables were 7,541,760 bytes. The host was running
other builds, so wall time includes substantial contention.

| Pair | First | CPU seconds, before → after | Wall seconds, before → after |
| ---: | --- | ---: | ---: |
| 1 | Before | 31.538 → 5.634 | 119.960 → 16.658 |
| 2 | After | 30.911 → 5.899 | 86.449 → 16.845 |
| 3 | Before | 19.923 → 3.606 | 67.748 → 12.371 |
| 4 | After | 32.159 → 3.604 | 115.657 → 11.769 |
| 5 | Before | 18.427 → 3.416 | 50.697 → 11.363 |

To repeat, use the 0.157 stage-zero binary and host objects with Clang
19.1.7. In a checkout at `14e1d7da`, build both with the same `--opt 2`
flags. Alternate command order for the following four pairs. Sum user
and system CPU per command and check all outputs against the first.

```sh
git show f69f176d:compiler/seed.c100 >build/before.c100
build/c100 build build/before.c100 --host bootstrap/host.c --opt 2 -o build/old
build/c100 build compiler/seed.c100 --host bootstrap/host.c --opt 2 -o build/fast
time build/old emit-c build/before.c100 --host bootstrap/host.c >build/reference.c
time build/fast emit-c build/before.c100 --host bootstrap/host.c >build/indexed.c
cmp build/reference.c build/indexed.c
```

## Host boundary

The [host bridge](../bootstrap/host.c) supplies checked buffer indices, source bytes, output, process arguments and Clang invocation through the [host ABI](../docs/ffi.md). Its i32 functions replace matching stubs only for an explicit host build. Stages 1–3 require the exact path bootstrap/host.c and literal-return stubs. Ordinary builds never substitute host implementations. Avoid enabling host mode for untrusted inputs.

The generated C references the runtime header in this directory. Rebuild all stages with `build/c100 bootstrap` after changing the header or seed source. Run bootstrap from the repository root. For ordinary builds the compiler passes the installed header to Clang through an open file descriptor under `/proc/self/fd`. Finished ordinary executables use the system C runtime and can run independently of the source tree.
