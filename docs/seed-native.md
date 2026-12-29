# Direct LLVM builds with the self-hosted compiler

On Linux x86-64, take `build/stage3` from the distribution. The executable
can be copied out of the installed tree. Supply a source file, LLVM
`llc` with the x86 backend, GNU `ld`, and the dynamic libraries needed
by the tools. Set `C100_LLC` and `C100_LD` to override executable lookup.
The isolated job records their versions and the resolved libraries.

```sh
build/stage3 emit-llvm examples/midpoint.c100 --print-result > build/mid.ll
build/stage3 build examples/midpoint.c100 --native --opt 2 --print-result -o build/mid
build/mid
```

The midpoint example checks that the midpoint of 40 and 44 is 42. Its
`main` returns zero. With `--print-result` the executable prints the
signed decimal return value and exits successfully. Without the flag,
it uses the return value as the process exit status. A trap writes its
code and half-open byte interval to standard error, then exits with 101.

Only entries requesting printed results include `printScalar` from
[the C100 runtime policies](../tools/pack-ir.c100). It interprets the
entry's 32 bits as signed except for an `async u32` result, which
prints its full unsigned value. It forms the magnitude in a wider
word, writes backward into a private 12-byte array and passes the
digits, optional minus sign and newline to the output adapter in one
read-only slice. Failed writes exit with status 2.

The ordinary runtime and the compiler format plain errors and traps
with `diagnosticLine` from [the C100 runtime policies](../tools/pack-ir.c100).
It writes a complete line into a private 36-byte buffer. The adapter
supplies the status, code and two unsigned offsets, then writes the
validated suffix to standard error. A bad length or an internal check
failure returns no bytes and exits with status 2. To avoid recursive
reporting, the packer validates the signature and all 27 guard edges
before replacing the failure paths with zero returns. JSON diagnostics,
live replies and recoverable ABI results have separate channels.

## Input profile

Use a root module with an `i32 main()` entry or select a zero-argument
`async i32` or `async u32` function with `--async NAME`. See
[direct tasks](seed-async.md#direct-llvm-tasks) for input options, FIFO
scheduling, cancellation and per-task stack limits. Supported constructs include
the ten signed and unsigned integer types, `bool`, [scalar binary32 and binary64](seed-float.md#direct-llvm), constant expressions,
parameters, initialized locals, assignment, casts, ordinary direct calls,
recursion, void functions, branches, loops, `break`, `continue` and early
return. The ordinary semantic checker runs. The emitter preserves
`#check`, preconditions, postconditions and loop invariants. The seed
verifier still checks mandatory proof expressions.

Direct compilation also handles nominal enums, thin function pointers,
fixed arrays of integers, floats, Booleans, enums, records or tagged
values with scalar, record, thin callback or fixed-array leaves, and
borrowed views.
For example, `Option<i32>[2]` and
`slice_mut<Result<Option<u8>,u8>>` use the same element layout as a
standalone tagged value. Each array element reserves one discriminant
plus its largest payload, even for `None`. A typed row can start with
`None` or a constructor. An inferred row needs a typed element first.
A tagged element may include fixed arrays of scalars or records,
including matrices. For example, `Option<u8[9]>[2]` uses 20 logical
cells including the two discriminants. Given
`struct Reading {u8[9] sample; bool valid;};`, the type
`Result<Option<Reading>,Reading>[2]` uses 24 logical cells. Each slot
reserves ten record cells plus two discriminants. Forward declarations
get their full width once the record layouts resolve.

Fixed arrays may also separate tagged layers. For example,
`Result<Option<Reading>[2],u8>[2]` reserves 46 logical cells. Each
outer slot has one discriminant and space for two 11-cell options.
For aggregate elements the 32-level tag depth limit counts through
intervening arrays, even across aliases. A scalar-only chain still
allows 48 consecutive tags. Thin callbacks can appear directly in
a tag or in a fixed row carried by a tag. For example, an array of
two `Option<fn(i32)->i32>` values occupies four logical cells.
[Callback signature checks](seed-callable-fields.md#tagged-payloads)
apply even to inactive alternatives. Borrowed callbacks and capturing
closures cannot be stored in these slots. A function or callback can
return `void` directly or through an alias such as `type Done=void;`.
That alias has no storage. It cannot be used as a local, a parameter,
a stored payload, a record field or the target of a pointer or slice. A `Result` resolves both payload types before it
checks storage in declaration order and adds the discriminant.

A fixed array can itself be the element of another array or a view.
A record can contain inline arrays, including arrays of records
with their own array fields. Each stored record or fixed array can
use up to 65,536 logical cells. A record also needs to fit in 1,023
storage words. An unused record or tag declaration can contain larger
scalar, supported tagged and thin callback arrays up to the target
address limit. For example, `type Pair=Option<u8[16385]>[2];` has
32,772 logical cells. A further declaration can use `Pair` inside
a record, fixed array or tag. The compiler checks each extent and
discriminant without allocating LLVM storage. Using this row as a
value, pointer target or view element exceeds the storage budget.
Arrays of records retain the 65,536-cell limit, including nested and
tagged record elements. If a record fits that logical bound but
exceeds 1,023 storage words, its enclosing rows also remain
declaration-only. For example, given `struct Entry {u64[1024] data;};`,
an unused `Option<Entry>[2]` row has 2,050 logical cells. Neither
the inactive `None` branch nor a pointer or slice can be used to
materialize the row.

A declaration such as `Result<u8[16385],Header>[2]` is too large
for a value even before the compiler knows the width of `Header`.
The compiler resolves both alternatives, counts the larger one plus
a discriminant and checks the product against the target address
limit. This check runs even for an unused alias. With a one-cell
header the row needs 32,772 cells. If `Header` contains a single
`u8[65537]` field, it needs 131,076 cells.

Each byte counts as one logical cell. Against the function's 1,024
temporary slots the checker charges an identifier and one slot per
copied cell. Record and array temporaries use their packed
width, rounding up each byte field and row independently. The same rule
applies to arrays of records.
A 2,048-byte array copy takes 257 temporary slots, even as a record's
sole field. A record containing 1,024 `u64` elements exceeds the word
limit. Async spills and VM frames retain the full logical width.
Captured values retain their full logical cost against the closure's
256-cell budget.

In the private direct layout, `u8` arrays store consecutive bytes.
A nine-byte array takes two 64-bit words. The last word has zeroed
padding for whole-value copies. Each nested byte row starts a new word,
so `type Row=u8[3]; type Pair=Row[2];` takes two words. A grid of
three 681-byte rows takes 258 words and 259 temporary slots for a
copy, including inside a poll. Its VM width is 2,043 cells.
Each record field begins on a word
boundary. Views and element loans into byte arrays may start at any
byte. A standalone scalar `u8` field still occupies one word. Tags
reserve their original checked union capacity and zero unused space.
This layout is internal to one compilation and does not change the
public scalar C ABI.

Indexing checks the element count before computing a byte address
or scaling by the physical width of a wider element. Assignments
check the whole destination before evaluating the value to store.
Each by-value argument and result has independent storage, including
when it comes from a field or a subscript.

Shared and exclusive views keep the seed's loan rules and pass a data
address and length. Views of scalars, enums and records can start at a
named array, another named view, a [dereferenced array](../tools/test_seed_ownership_native.py)
such as `view_mut(*t, 0, 2)` or a projected field such as
`view_mut(a.rows[i].x, 1, 3)`.
The view borrows the original storage. See the [record tests](../tools/test_seed_record_native.py)
for copies, nested bounds checks and loan conflicts. Use the explicit
[foreign object modes](seed-imports.md#direct-llvm-imports) for C imports. [Direct C exports](seed-exports.md#direct-llvm-exports)
support scalar ABI 1 and ABI 2 flat records and borrowed views.
The [direct parallel maps](seed-parallel-map.md#direct-llvm-workers)
`parallel_map` and `parallel_try_map` work over supported scalar views,
subject to the same loan and worker rules as the hosted backend.
An import without the explicit foreign mode produces a diagnostic
before any backend process starts. A direct LLVM build never retries
with C. Use `check` for the full seed language. A successful check alone
does not establish support in this backend. Direct expression lowering
limits nesting to 128, including left operands.

Fixed array fields made entirely of nonnegative integer literals are
written directly into the fresh record buffer. A short final byte group
retains zero padding. Mixed arrays keep their own storage and evaluate
each element in order. The [record tests](../tools/test_seed_record_native.py)
exercise records through 8,177 logical cells and 1,023 storage words.
A record with `u64[584]` and `u8[3512]` fields reaches both limits.
Replacing one byte with another `u64` keeps the logical size but
requires 1,024 words. Its declaration compiles and a value fails with
`E0200`. A zero length or an array, record or tagged value beyond the
target address range fails with `E0400`. The JSON checker and editor
identify which layout failed and report the complete offending type
or record declaration, including a public record's `pub` modifier. For
decimal integers beyond `u64`, the checker reports `E0401` on the signed
literal or complete array type before applying destination or layout
limits. A representable integer outside the destination type still
receives a type-specific range diagnostic.

## Owned values and loans

The [ownership checks](seed-ownership.md) apply to allocation, moves,
explicit release, reborrowing and projections. Heap allocation evaluates
the initializer once before reserving storage. An owner transfer
passes the address. A move neither allocates another slot nor returns
the existing one.

The compiler embeds [`mapCells`](../tools/pack-ir.c100) in programs that
allocate or free owners or need [import scratch](seed-imports.md). The
checked C100 function validates a positive word count before multiplying
by eight. The owner ceiling is 1,055 words, enough for a 1,023-word
record plus 32 tag words. A tagged value with only scalar leaves
uses at most 49 words, including its 48 possible tags. The independent
type, temporary and nesting limits still apply. The compiler supplies
the same private width for allocation and release. A 2,048-byte
array requires 256 words. Larger non-byte array parameters remain
subject to the full temporary budget when initializing an owner. Even an empty record uses a physical word.

Programs with owners also embed [`ownerStorage`](../tools/pack-ir.c100).
Each executable has one page-aligned 4,096-byte zero-initialized bank,
plus eight 64-bit state words. For requests up to 512 bytes, C100 tries
each slot once. A successful atomic compare-and-exchange changes a
free slot's state from zero to the exact byte count. All slot addresses
have 512-byte alignment. Release requires the slot's base address and
recorded width. The state becomes 1 while a fixed-size inline primitive
clears all 512 bytes. Only then does the state return to zero. Acquire
and release ordering transfers the cleared bytes to the next claimant.
The scan takes at most eight attempts even under contention.

Releasing an interior address, an inactive slot or a different width
fails. The language's ownership checks prevent stale access after reuse.
These private handles do not authenticate a forged address of the same
width. Neither raw owners nor the bank API cross a C interface.

Larger requests and failed scans use anonymous private Linux mappings.
Imported views keep their separate staging mappings and scratch limits.
Two adapters issue `mmap` and `munmap`. The owner policy rejects a
nonpositive handle, a misaligned or overlapping mapping and a nonzero
release status. A zero-address mapping is released once before failure.
Linux rounds the exact byte request to pages. A failed request traps
with `T0007` at its expression. Releases are never retried. The OS
reclaims remaining mappings and the bank on process exit.

Arena slots use stack storage and the existing loop stack restores.
A borrowed field or element addresses its source storage. Loading an
aggregate by value makes a separate copy. Narrow scalar field projections
access the low bytes of a word on little-endian Linux x86-64. The
[direct tests](../tools/test_seed_ownership_native.py) cover checked
loans, trap order, typed results, full-size arrays, mapping failures
and cleanup. Eight concurrent native callers fill and release the
slots with changing widths. Syscall traces check both slot exhaustion
and a 520-byte request. Faults cover null mappings, nonzero release
status, wrong widths and a trapping initializer.

## Closures and borrowed callbacks

The direct compiler accepts [captureless lambdas](../examples/seed_lambdas.c100),
explicit value and shared captures, and [borrowed callbacks](../examples/borrowed.c100).
The internal LLVM calling convention passes a code pointer and a context
pointer for a closure or `fn_ref`. Captured values occupy the checked
environment on the stack. Copying a record or array takes a snapshot.
A shared capture such as `&x` retains the original binding, and a slice
retains its borrowed data and length. The checker enforces the lifetime
of every copy. A closure can capture a shared loan for its checked lifetime.

Forwarding a borrowed callback preserves both pointers. Borrowing a thin
function slot uses a typed adapter that reads the slot and calls its
current entry. That adapter consumes one checked frame at `borrow_fn`.
A closure already has the required calling convention. See the
[depth rules](seed-borrowed.md#generated-code-and-limits) and
[differential tests](../tools/test_seed_native.py).

## Explicit generic functions

Concrete applications such as `identity::<u32>(42)` use the same
specialization table as the hosted seed. A type alias and its underlying
type share a specialization. The direct backend emits a checked function
for each distinct instance, including mutual recursion and imported
templates. Each concrete body and parameter type must fit the direct
profile. An unused template is syntax-checked without emitting code.
Concrete uses retain expansion limits and argument checks.

Slice bounds count elements. A view of a multi-cell record scales the
index by its physical width only after a successful bounds check.
The [standalone tests](../tools/test_seed_stream.py) compare guards and
trap intervals with the interpreter at both optimization levels.

## Tagged values

The direct path accepts `Option<T>`, `Result<T,E>`, their constructors,
two-arm `match` statements and postfix `?`. Payloads can be scalars
(including binary32 and binary64), supported arrays and records, or
other tagged values. A record can also hold a tagged field. Thin
function pointers can be stored in arrays, records and
[tagged payloads](seed-callable-fields.md#tagged-payloads). The
pointer occupies one cell and keeps its checked signature through
matching, copying and error propagation.
The [dispatch example](../examples/seed_dispatch.c100) copies a table
of function pointers. Indirect calls evaluate and bounds-check the
target before evaluating arguments. The existing type, ownership and
proof checks apply.

Each value uses a discriminant cell followed by space for its largest
payload. Constructors initialize unused cells to zero. A match evaluates
its input once. Mutating the bound payload leaves the source unchanged.
On failure, `?` repacks the error for the caller's success type, skips the
rest of the expression and runs the function's postcondition. See the
[lookup example](../examples/seed_tags.c100) and the
[direct tests](../tools/test_seed_record_native.py).

### Guarded record construction

A loop-free `#terminates` function can return a record containing a signed
integer read from a slice inside an `Ok` or `Some` constructor. For example,
the [cache fixture](../tools/test_semantic_cache.py) checks `input.len > 0`
before returning `Ok(Value{field:input[0]})`. The proof checks the address
of each read against its own slice. It gives no extra bounds on the stored
integer. Using `input[0] + 1` here would leave a possible overflow.

The [proof inventory](proof-inventory.md) visits all field initializers in
declaration order, including nested constructors. A mandatory bounds check
whose formula was discarded keeps the mandatory verifier label. An ordinary
function can still have an unknown bounds obligation. The emitted read keeps
its runtime bounds guard in either case. Loan checks apply to the original
slice throughout the call.

## Checked operations

[The C100 implementation](../compiler/seed.c100) emits integer operands
at their source widths and booleans as `i1`. The checked call graph uses
private functions and an extra depth parameter. A 513th active call traps
at the function span. The default output is an executable.
Use [the library profile](seed-exports.md#direct-llvm-exports) to export scalar functions.

* Addition, subtraction, multiplication and negation inspect the overflow
  bit of signed or unsigned LLVM intrinsics. Division and remainder reject
  zero and the signed minimum divided by minus one before either instruction.
* Casts extend the input and the result to 128 bits according to their
  respective signedness, then require equality. All source integer values
  and destination ranges fit that comparison.
* Argument evaluation follows source order. Conditional edges skip the
  unused side of short-circuit expressions. Every normal return checks
  postconditions against the original parameters and the computed result.
* A loop checks invariants before the condition. Scalar declarations
  reuse slots local to each call and rerun their initializers. Stack
  marks reclaim dynamic aggregate and closure storage on back edges
  and exits, including nested jumps. The
  regression test repeats a nested loop a million times on a 512 KiB stack.
  This does not establish a memory bound for arbitrary source programs.

## Tools and link inputs

The [host adapter](../bootstrap/host.c) feeds the LLVM bytes directly to
the first command's standard input. The output directory contains a
private temporary directory. The commands below abbreviate its path.

```sh
llc -filetype=obj -O=2 -mtriple=x86_64-unknown-linux-gnu -o module.o -
ld -m elf_x86_64 -static -e _start --fatal-warnings --build-id=none -o program module.o
```

`--opt 0` selects `-O=0`. This setting controls LLVM code generation.
There is no separate middle-end optimization pass. The only object is
the one generated from the current program. The C100 emitter supplies
the Linux entry sequence, integer formatting, guard reporting and the
write and exit system calls in the same IR. No C translation unit, C
frontend, assembler subprocess, C header, startup object, runtime object
or standard library is required. Publication follows a successful link.

## Reproduce the comparison

After a cold bootstrap, run the following commands from a checkout.

```sh
sh .github/installed-native.sh
python3 tools/test_seed_native.py
python3 tools/test_seed_cast_native.py
python3 tools/test_seed_array_native.py
python3 tools/test_seed_record_native.py
python3 tools/test_seed_float_native.py
python3 tools/test_seed_modules_native.py
python3 tools/test_seed_parallel_native.py
python3 tools/test_seed_ownership_native.py
python3 tools/test_implementation.py
```

The first test prepares an offline Linux container with the installed
compiler, LLVM code generator, linker, resolved libraries and a tracing
observer. The outer host needs Docker, strace, binutils and shell tools.
The script checks process arguments, file access, static linking, the
midpoint result, separate and fused rounding, overflow, a failed precondition and rejection of an
unsupported C import. Python runs separate differential checks, including
the legacy C and interpreter oracles, without entering that container.

The [component inventory](implementation.md) identifies the remaining
C dependencies. The [direct self-rebuild](self-rebuild.md) compiles
the compiler through this emitter. The cold bootstrap keeps a separate
stage 2 and 3 check for the legacy path.

## Local imports

With the installed file driver, run the following commands from a local
project directory containing a root module and its dependencies.

```sh
stage3 lock main.c100 -o project.lock
stage3 build main.c100 --native --locked project.lock --opt 2 -o program
```

Here `stage3` refers to the installed executable. The same module graph
and lock rules apply to `emit-llvm`. An incompatible dependency or pin
stops the build before publication. A trap in a dependency reports
offsets in that module, measured in bytes from the start of its source.

The standalone compiler can read a graph from a single input stream.
Choose `--modules` to use the application return status or
`--modules-print-result` for decimal output. Separate the source files
by a single NUL byte, with no trailing separator. Start with the root
and supply each new dependency once, in depth-first first-visit order.
For instance, if the root imports left and right, both of which import
shared, supply main, left, shared, right.

```sh
{ cat main.c100 && printf '\\0' && cat left.c100 && printf '\\0' &&
  cat shared.c100 && printf '\\0' && cat right.c100; } |
  ./c100-ir --modules-print-result > program.ll
```

The compiler checks each declared module name, export visibility and
cycle, then rejects leftover input. The 4 MiB input bound applies to
the whole stream. Compile diagnostics refer to positions in the stream.
The stream receives all bytes from the caller. It has no file lookup,
lock directory or installed standard library and rejects `std.*` imports.
See [standalone checking and locks](self-rebuild.md#compiler-services) and
[the graph tests](../tools/test_seed_modules_native.py) for the exact
ordered input, equivalent locked translation, shared imports, trap
locations and rejection cases.

## Bounded slice reductions

The direct emitter recognizes a unit-stride loop that adds each unsigned
8- or 16-bit slice element to an i32 or u32 accumulator. The checked loop
is always emitted. A second path requires the same resolved index,
accumulator and slice bindings throughout the two assignments. It excludes
calls, additional statements, invariants and the fuel-metered export ABI.

If the index is already at or past the end, neither local changes.
Otherwise let the remaining length be n and the largest element be M.
First require n ≤ floor((2^32 − 1) / M). Then use signed 64-bit arithmetic
to check that the initial accumulator plus n × M is no larger than the
destination maximum. Speculative arithmetic has no LLVM nowrap flags.
Every term is nonnegative, so these checks bound every prefix. The index
only advances below the slice length, which also proves each access and
the final increment. The fast path writes the resulting sum and terminal
index. If either bound fails the original loop retains all traps and spans.
See the [boundary and exclusion cases](../tools/test_seed_reductions.py).
