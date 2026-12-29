# Freestanding objects

Stage zero can turn a synchronous C100 program into a relocatable Linux
x86-64 or AArch64 object with no external symbols to resolve. The [packet example](../examples/packet.c100)
calls the same parser as the [in-memory example](../examples/message.c100).
The embedding application controls where bytes come from and owns all
working memory.

```sh
make
build/c100 build examples/packet.c100 --freestanding --opt 2 -o build/packet.o
nm -u build/packet.o
python3 tools/test_core.py build/c100
```

The `nm` command should print nothing. The test links a C harness, reads a
hosted file, and supplies successively longer prefixes to simulate partial
delivery. It checks lengths 0 through 255 and buffers of 1 through 80 bytes
at both optimization levels. This tests incremental delivery to a stateless
parser. It does not run an async executor.

## Embedding contract

Choose exactly one root entry. Entry functions cannot be generic.
The generated object exports the
corresponding embedding function from [runtime/core.h](../runtime/core.h).

| Root declaration | C entry |
| --- | --- |
| `i32 main()` | `c100_run` |
| `i32 bytes_main(slice<u8> input)` | `c100_run` |
| `i32 transform_main(slice<u8> input, slice_mut<u8> output)` | `c100_transform` |

Freestanding ABI 2 adds the transform entry. The header defines
`C100_CORE_ABI` as 2. Existing `c100_run` objects and callers keep the
same calling convention. The hosted runtime has a separate ABI version.
Freestanding discovery reports `coreABI` and identifies each example by
its `entry`. Transform-only examples are excluded from hosted discovery.

Programs containing allocation, free
or arena instructions are rejected in this profile, including unused
functions that emit those operations. Host replacement and live shared
libraries cannot be combined with this build mode.

```c
#include "runtime/core.h"

int main(void) {
    uint64_t scratch[4096];
    const uint8_t bytes[] = {3, 65, 66, 67};
    int32_t result;
    int trap = c100_run(scratch, 4096, bytes, sizeof bytes, &result);
    if (trap) return trap;
    return result == 3 ? 0 : 1;
}
```

Save the example as `build/embed.c` and link with
`cc -I. build/embed.c build/packet.o -o build/embed`. A successful call
returns zero and writes the signed C100 result. This example expects 3.
The packet program reports truncated input as −1 and oversize input as −2.
A [runtime trap](../runtime/README.md) returns its positive code and leaves
the output untouched. A trap never turns into a typed error.

Provide valid, disjoint buffers for input, scratch and output. The input may
be null when the byte count is zero. Pass a cell count for scratch and a
byte count for input. Reserve one cell per byte, plus each active function's
`slots` from `c100 ir` and one bookkeeping cell per frame. Insufficient space
returns 7. The runtime also uses the native call stack and caps depth at 512.
Each invocation needs its own scratch. The API does not retain pointers or
clear scratch on exit.

Link one generated program per final image. The profile provides no time
budget or isolation against nonterminating code.

## Returning bytes to the host

The [gunzip example](../examples/gunzip.c100) accepts streams produced
by the [C100 gzip writer](gzip.md). See the [decoder profile](compress.md)
for its limits and supported block types. Build the object and a host
program from the checkout root.

```sh
build/c100 build examples/gunzip.c100 --freestanding --opt 2 -o build/gunzip.o
```

Save this caller as `build/expand.c`.

```c
#include "runtime/core.h"

int main(void) {
    static uint64_t scratch[65536];
    const uint8_t bytes[] = {
        31,139,8,0,0,0,0,0,4,3,51,52,50,54,49,53,51,183,176,4,0,38,57,244,203,9,0,0,0
    };
    uint8_t output[16] = {0};
    int32_t n;
    int trap = c100_transform(scratch, 65536, bytes, sizeof bytes,
                              output, sizeof output, &n);
    if (trap) return trap;
    if (n != 9) return 20;
    for (int i = 0; i < n; ++i) if (output[i] != '1' + i) return 21;
    return output[9] == 0 ? 0 : 22;
}
```

```sh
cc -I. build/expand.c build/gunzip.o -o build/expand
build/expand
python3 tools/test_transform.py build/c100
```

The C signature is

```c
int c100_transform(uint64_t *scratch, size_t cells,
                   const uint8_t *input, size_t count,
                   uint8_t *output, size_t capacity, int32_t *result);
```

- Supply four valid, disjoint buffers. Scratch and result must have their
  natural alignment. Either byte pointer may be null for a zero-length
  slice. The runtime checks for missing pointers, overlap, address wrap,
  alignment and insufficient scratch. It cannot establish that a host
  address is mapped, writable or backed by the claimed number of bytes.
- Reserve one scratch cell for each input byte **and** each byte of output
  capacity, plus the active frames described above. The runtime copies
  both buffers into scratch before executing C100. Initialize the entire
  output buffer first. A transform can read its previous contents.
- A positive return is a runtime trap. Validation or scratch failure gives
  7. On any trap `output` and `*result` retain their original contents.
  Scratch can change, including on failure.
- Zero means the C100 function returned normally. The runtime copies the
  entire output slice back and stores the signed C100 return value in
  `*result`. Bytes the program left untouched retain their original
  values. The runtime gives no special meaning to the signed result.
  Even a negative program result commits writes.

In the gunzip example a nonnegative result is the checked byte count.
A result of −2 indicates insufficient output capacity and −1 indicates
another decoder error. Discard the destination on either error. To check
a local archive produced by the C100 writer, append its path to
`python3 tools/test_transform.py build/c100`. The test compares every
decoded byte with Python gzip at both optimization levels.

## Direct stream transforms

From a source checkout, use the standalone Linux x86-64 installation
to build a byte reader or ABI 2 transform for either target.

```sh
mkdir -p build
bin/c100 check bench/combined.c100 --freestanding
bin/c100 build bench/combined.c100 --freestanding --opt 2 -o build/combined.o
bin/c100 build bench/combined.c100 --freestanding --target aarch64-linux-gnu --opt 2 -o build/arm.o
```

The default target is `x86_64-pc-linux-gnu` and the default level is 0.
Checking runs the same lowering without invoking LLVM tools. Building
uses the [standalone pipeline](direct-dist.md#llvm-optimization) at
level 2. Use `C100_OPT=off` for code generation alone.
The planner checks the ELF target, relocatable type and global symbol
table before replacing the destination. The object and two-byte inspection
prefix together must fit in 4 MiB. LLVM and the filesystem remain trusted.
Use `--root DIR` to select the project directory and `--locked PIN`
to require the exact source graph and target. For example, build the
packet parser with the installed standard library.

```sh
bin/c100 lock examples/packet.c100 --freestanding -o build/packet.lock
bin/c100 build examples/packet.c100 --freestanding --locked build/packet.lock -o build/packet.o
```

For a project, place the entry in `main.c100` under the project root.
Select `--entry` for `lock` and `check`. A build already selects the
entry. Supply the same target for every step.

```sh
mkdir -p build/parser
cp examples/packet.c100 build/parser/main.c100
target=aarch64-linux-gnu
bin/c100 lock --project build/parser --entry --freestanding --target "$target" -o build/parser-pins
bin/c100 lock --project build/parser --entry --freestanding --target "$target" --verify build/parser-pins
bin/c100 check --project build/parser --entry --freestanding --target "$target" --locked build/parser-pins --json
bin/c100 build --project build/parser --freestanding --target "$target" --locked build/parser-pins --opt 2 -o build/parser.o
```

The lock directory contains `main.c100.lock`. Its bytes match a file
lock for the same graph and target. A pin for the other target fails with
`E0304`. A project build snapshots the entry and the supplied lock or
makes a private lock. Before publishing the object, it compares the
entry and any supplied pin with those snapshots and rechecks the graph
for the selected target. Keep the input tree stable throughout the build.
Use a host that implements the [entry ABI](../runtime/core.h) to call
the object. This profile has no `run` command or hosted adapters.

[Structured checks](../tools/test_seed_diagnostics.py) compare the installed
CLI with the independent compiler for every source under `examples/`.
The suite supplies the enclosing project root for tests and support
modules. On each target both compilers accept 46 examples and reject
29. Their JSON reports agree on source revision, error code, path, byte
range and message. This is a check of the shipped examples, separate
from the ABI and execution tests below.

When an entry is missing, the standalone compiler first checks helper
bodies in the supported profile. It emits no LLVM output on either a
body error or a missing entry. If a program has multiple errors, the
order can still differ. For instance, the standalone compiler can
report an unsupported floating-point operation or allocation before a
syntax error, a type error or a missing entry.

The standalone x86-64 stream compiler reads standard input and emits
LLVM IR for `c100_run` or `c100_transform` on either target. From a
source checkout with the direct compiler installed at `bin/c100-ir`, run
the following with LLVM 19.

```sh
set -eu
mkdir -p build
bin/c100-ir --transform < bench/kernels.c100 > build/kernels.ll
bin/c100-ir --transform-aarch64 < bench/kernels.c100 > build/arm.ll
for target in kernels arm
do
    opt -passes='default<O2>' -S -o "build/$target.opt.ll" "build/$target.ll"
    llc -O=2 -relocation-model=pic -filetype=obj -o "build/$target.o" "build/$target.opt.ll"
    nm -u "build/$target.o"
done
```

Both `nm` commands should produce no output. Each kernel object exports only
`c100_transform`. It contains the complete entry, validation, staging,
checked calls and publication code. No stage-zero executable, runtime
object, C compiler or target sysroot participates in the build.
The optimization pass is optional. Check command status before using
any redirected output. A source error exits with status 1 and writes
a diagnostic with a byte interval to standard error.

Choose one non-generic root function with a signature from the
[embedding contract](#embedding-contract). Both `i32 main()` and
`bytes_main` export only `c100_run`. For `main`, callers can supply a null
input pointer and zero length. If the caller supplies input, the wrapper
still validates it, copies it and charges one scratch cell per byte.
The language function receives no arguments. A `transform_main` object
exports only `c100_transform`.

The direct profile covers integer and Boolean calculations, enums,
nested records, direct calls, checked casts, contracts, loops and
bounded call depth. A record can contain scalars, tagged values, other
records and fixed arrays. The [queue example](../examples/seed_nested.c100)
updates a header and a byte array within an array of frames. Fixed
arrays and shared or mutable slices can hold scalars, records or
fixed-size rows. The [ledger](../examples/ledger.c100) updates a field
through a mutable view, then sums the records through a shared view.
Only byte slices cross the embedding boundary.

`Option` and `Result` accept scalars, records, fixed arrays, synchronous
thin functions and other tagged values as success or error payloads.
This includes arrays of nested records and arrays of thin functions.
The [lookup example](../examples/seed_tags.c100)
distinguishes a missing value from a failed search with a nested
`Result<Option<usize>, LookupError>`. The [WebSocket parser](../std/ws.c100)
returns a record with an optional mask offset. Both branches of each
tag must fit the profile, including branches absent from the input.

A named local integer, Boolean or enum can be borrowed with `&value`
or `&mut value` and read with `*p`. Exclusive loans also allow `*p = x`.
Internal functions can take a shared or exclusive loan such as `i32*`
or `mut i32*`. The checker enforces exclusivity through the last use,
including uses by a capturing lambda. Loans cannot be returned or
passed across the embedding boundary. For example, this entry returns
42 and needs 12 frame cells including its link.

```c100
module borrowed;

i32 main() {
    i32 a = 41;
    auto p = &a;
    return *p + 1;
}
```

The same scalar loans work for fields and indexed elements. For
example, `&mut rows[i].bytes[j]` checks both indices once and points
into the original byte array. A [temporary view](seed-ownership.md#borrowing-through-a-slice)
such as `&view(data, 2, 3)[0]` borrows the backing storage. Bounds on
the view are checked before the subscript. A shared slice cannot grant
an exclusive loan, and a loan of one field or element also restricts
conflicting uses of its siblings. A write through `&mut dst[i]` changes
the staged output and is discarded if a later operation traps.

A shared or exclusive loan can also name an entire record, including a
nested record or a record in an array or slice. For a named record
pointer `p`, both `p.field` and `(*p).field` access the original field.
A local initialized with `auto copy = *p;` holds an independent snapshot.
Assigning to `*p` requires an exclusive loan and replaces the complete
record. The checker keeps the record borrowed while any loan of a
field is still live.

```c100
struct Header { u8[9] bytes; bool ready; };

void finish(mut Header* p) {
    auto last = &mut (*p).bytes[8];
    *last = 42;
    p.ready = true;
}
```

A named loan `p` can be reborrowed with `&*p`. If `p` is
exclusive, `&mut *p` also grants an exclusive child loan. While that
child is live, the parent cannot be used. A shared child still permits
reads through the parent. For example, the last use of `q` here
precedes the write through `p`.

```c100
void increment(mut i32* p) {
    auto q = &*p;
    i32 old = *q;
    *p = old + 1;
}
```

An immediate read such as `*(&row)` or `*(&mut bytes)` copies the value
before the next operand. The expressions `(&row).field` and
`(*(&row)).field` both read the selected field. To write through a loan,
bind it to a name first.

For an array of scalars, enums, records or fixed-size rows,
`auto p = &mut a;` borrows the entire array. Use `(*p)[i]` to access one element and
`view_mut(*p, lo, hi)` to narrow the loan. As with a record, `auto copy = *p;`
takes an independent snapshot and `*p = copy;` replaces the full array.
An indexed read computes the address before evaluating the index, then
checks the bound and loads the element from the original storage.

Use a type alias for each row shape. A local scalar array can use all
256 levels of the resolved type. Passing it by value allows 255
dimensions, or 254 through a pointer parameter. The same 2,048-cell
budget applies across all dimensions. Each
subscript checks its own bound before evaluating the next index. The
following function takes an exclusive loan of a complete table and
writes through a view of its second row.

```c100
type Row = u8[9];
type Table = Row[2];

void finish(mut Table* table) {
    auto tail = view_mut((*table)[1], 7, 9);
    tail[1] = 42;
}
```

Shared and exclusive loans of `Option` and `Result` refer to the entire
tagged value. Both payload types must satisfy the same restrictions as
a by-value argument. Matching `*p` gives the arm its own payload, so a
write through an exclusive loan can change the variant without affecting
the binding. The following function takes the previous value, leaving
the caller's slot empty.

```c100
i32 take(mut Option<i32>* p) {
    match (*p) {
        Some(n) => { *p = None; return n; }
        None => { return 0; }
    }
}
```

The same rule applies to a successful `(*p)?`. On failure, propagation
returns the error without evaluating the following statement.

A synchronous thin `fn` can name a function or a capture-free lambda.
Programs can pass and return these values, store them in record fields,
arrays and slices, and embed fixed [dispatch tables](../examples/seed_dispatch.c100)
in records. The [offline I/O example](../examples/partial.c100) calls
mock clock, wait and transfer functions through `std.net` driver records.
All targets come from checked code in the object. No callback pointer
crosses the embedding boundary.

The scalar loan rules also apply to [thin function slots](seed-ownership.md#thin-function-slots)
in local bindings, fields, arrays and views. For `type Op = fn(i32) -> i32;`,
an internal helper can read through `Op*` or replace the function through
`mut Op*`. Slot aliases must agree on the signature, contracts and effect
bound. A call such as `(*p)(arg)` loads the target before evaluating
`arg`. If the argument replaces the slot, the current call still uses
the original target. Function declarations, capturing lambdas and
`fn_ref` parameters do not provide addressable thin slots.

A [capturing lambda](../examples/callables.c100) can copy local values
or share them with `&` inside its capture list. Copied captures retain
their original values. Shared captures keep a read-only loan for the
environment's lifetime. A [borrowed callback](../examples/borrowed.c100)
passes a code pointer and a context as a synchronous `fn_ref`. The
callee cannot store or return it. A concrete lambda uses its own entry
and environment. Borrowing a thin function binding adds a typed adapter
that reads the live binding before forwarding to the checked function.

A [tagged callback](seed-callable-fields.md#tagged-payloads) retains its
checked signature when copied, matched or propagated with `?`. Both
`Some(f)` and `Err(f)` can carry a synchronous thin function. The
following example uses a default value if the caller passes `None`.

```c100
type Op = fn(i32) -> i32;

i32 apply(Option<Op> choice, i32 value) {
    match (choice) {
        Some(f) => { return f(value); }
        None => { return value; }
    }
}
```

A tag can also describe an **absent** async callback. For example,
a shared type can represent an immediate answer or work deferred to
a hosted program. Freestanding code can return the immediate answer.

```c100
type Work = async fn(i32) -> i32;
type Answer = Result<i32, Work>;

Answer ready() { return Ok(42); }

i32 read(Answer answer) {
    match (answer) {
        Ok(n) => { return n; }
        Err(unused) => { return -1; }
    }
}
```

The inactive alternative still counts toward the tag's size and the
match binding still costs one scratch cell. An enclosing tag can be
copied, borrowed, matched or propagated with `?`. The direct compiler
rejects a use of the async binding as a standalone value, including
a call. It also rejects async implementations, async function
parameters and arrays of async functions. No task runtime is linked.

The direct profile excludes allocation, floating point, workers and tasks.
A tag cannot store a borrowed callback or a capturing lambda.
Unsupported operations in unused concrete functions also cause rejection.
The wider language profile remains available through the stage-zero driver.

A loan occupies one cell. Taking an address charges one cell for the
unary expression plus the cost of locating the place. A field or indexed
element uses the same path as for an assignment. A reborrow loads the
parent pointer from its binding. A field access through a pointer pays
for that load and the field offset. Reading a whole record or array
with `*p` charges its full logical width, including every byte of a
packed array. An immediate scalar read adds one cell for the loaded value.
Indexing a borrowed array uses the checked pointer and a slice
descriptor. Each descriptor costs two scratch cells regardless of
element width.
An array costs its length times the logical width of its element.
In `table[i][j]`, the first checked index supplies the row address for
the next descriptor. Only a read of the whole row, such as
`auto copy = table[i];`, charges its full logical width.
A thin function occupies one cell. An indirect call evaluates its target
once before its arguments. It reserves an empty environment cell and
argument copies and passes the same remaining depth and scratch budget
as a direct call. A `fn_ref` occupies two cells. A concrete closure
occupies its packed capture size rounded up to whole cells. Its lifted
body reserves one cell per shared address and the full logical width
of each copied value. A thin adapter adds one depth level and charges
its own link, environment, arguments, loaded entry and result. A trap
in the adapter or callback aborts publication like any other failed call.

Reading or writing a field charges the base address and field offset.
In `rows[i].count` the checked index provides that address. There is no
intermediate copy of the row. Each additional field projection costs
one offset. A temporary base also pays for evaluating the complete
record. An inline array initializer reserves the full logical width of
its temporary even when LLVM writes the elements directly into a field.
A tagged value holds a discriminant and space for its largest payload.
For example, `Result<i32, u8[3]>` costs four logical cells even when
the native error payload fits into a single word. Matching a stored tag
gives the binder an independent copy, including nested record arrays.
Each `?` evaluates its operand once and reserves a success slot and
a separate failure result at the enclosing function's full width.
The failure path transfers only the tag and error payload, zeroes any
inactive tail, and runs the enclosing postconditions. The checked frame
includes one copy of each postcondition per return site, including
every propagation site, even when LLVM shares their epilogue.

The raw flags above accept one source or a local module bundle. Separate
sources with a NUL in first-visit depth-first order, root first, without a
trailing separator. An imported `std.*` module requires a project stream.
Use descriptor 3 for the local source directory and 4 for the installation
root containing `std/`. For example, from a source tree with the binary
installed at `bin/c100-ir`, generate and check both targets' pins.

```sh
set -eu
mkdir -p build
bin/c100-ir --lock-project < examples/packet.c100 \
    3< examples 4< . > build/packet.x86.lock
bin/c100-ir --transform-project-locked < examples/packet.c100 \
    3< examples 4< . 5< build/packet.x86.lock > build/packet.x86.ll
bin/c100-ir --transform-aarch64-lock-project < examples/packet.c100 \
    3< examples 4< . > build/packet.arm.lock
bin/c100-ir --transform-aarch64-project-locked < examples/packet.c100 \
    3< examples 4< . 5< build/packet.arm.lock > build/packet.arm.ll
```

The locked forms require a regular pin on descriptor 5 positioned at byte
zero. The pin covers the root name and imports, dependency sources, target
and compiler version. Keep it outside untrusted source directories. The
root body stays editable. The canonical target names in these pins match
stage zero (`x86_64-pc-linux-gnu` and `aarch64-linux-gnu`). Swapping them
fails with E0304. To compile without a pin, use `--transform-project` or
`--transform-aarch64-project` and omit descriptor 5. All four translation
modes support all three root entries. Pin generation checks the graph separately
and does not establish that the direct freestanding profile accepts it.

The caller supplies the same scratch budget at every optimization level.
The emitter counts the checked IR slots for the supported forms, including
copies of function arguments, entry snapshots and postconditions at each
return. Each call consumes its own slots and a link from the remaining
budget after staging, passing the balance by value to nested calls.
A call past depth 512 returns 11 even when scratch also runs out.
LLVM can keep values in registers or on the native stack. The caller
still needs sufficient native stack independently of the scratch count.
The direct compiler uses compact byte storage for staged data and retains
the one-cell-per-byte charge. After the pairwise range checks, one
shared copy helper transfers whole groups of 16 bytes with alignment
one, then any remaining bytes individually. On x86-64 LLVM receives
a 32-byte alignment hint for the copy loop’s instructions. Either buffer
can still start at any byte. A zero length touches no memory. A local
status word propagates the first trap to the caller without publishing
either result.

The [cross-target test](../tools/test_seed_transform_native.py) needs
a stage-zero executable for slot counts, lock comparison and reference
objects, Clang and LLD for independent C callers, and `qemu-aarch64` for
the second architecture.
It compares every workload from issues #3 and #4, including split dispatch,
under llc at O0 and O2 and after LLVM optimization. It also checks ABI
registers, rejection, range validation, scratch boundaries, recursion,
guard failures and rollback. The byte tests run the same caller against both
compilers and check successful reuse of scratch after traps.

```sh
python3 tools/test_seed_transform_native.py --stream bin/c100-ir --zero build/c100
```

### Fixed arrays and the CRC-32 workload

A fixed array of integers, Booleans or enum members supports literals,
indexing, assignment, copies, by-value parameters and returns. The
[normal array and aggregate limits](seed-native.md) still apply. Shared
and mutable views retain their element type. Bounds apply to the
complete `usize` index. Assignment checks its destination before
evaluating the right-hand side. Arguments receive private copies,
including two uses of the same array in a single call.

The checked frame charges one cell per element, even for packed
`u8` storage. Forming a view for an index or a slice charges an address
and a two-cell descriptor. A temporary base also pays for evaluating
the expression. Reading `.len` charges a full value read even when the
length folds to a constant. A temporary used only for its length can
still trap. A failed call leaves the host's output and result unchanged.
The ABI returns a trap number. Hosted diagnostics also carry a source
span.

The test extracts the unchanged `crc32` and its three helpers from
[`std.compress`](../std/compress.c100). Its 256-byte nibble table and
256-word remainder table exercise packed and full-cell access in one
loop. The checked frame for `crc32` needs 1,710 cells plus its link on
both targets. The [complete gunzip transform](seed-transform.md)
uses the same tables, plus checked records and propagation in the
DEFLATE parser. Both targets run the unchanged entry against stored
and fixed-Huffman streams, malformed inputs and short buffers.

Run the paired timing check after the correctness suite.

```sh
taskset -c 3 python3 tools/test_seed_transform_native.py \
    --stream bin/c100-ir --zero build/c100 --benchmark-crc32
```

Each call checks the complete CRC-32 of the same 1 KiB input, returning
the low byte in the output and the upper 24 bits in the result. The
test links the same freestanding caller against both objects. It measures
wall time per process including startup, alternates order, discards one
warmup pair and prints all seven measured pairs. Compilation and linking
are outside the timer. Use an available CPU in place of 3.

| Target | Calls per process | Stage zero O2 median (range), ms | Direct opt O2 + llc O2 median (range), ms |
| --- | ---: | ---: | ---: |
| Linux x86-64 | 1,024 | 334.325 (304.944–352.473) | 10.435 (9.630–26.335) |
| Linux AArch64 on QEMU | 128 | 488.615 (433.041–667.467) | 13.997 (11.590–18.764) |

These measurements used stage zero 0.97, LLVM 19.1.7 and QEMU 10.0.13
on a shared Xeon Platinum 8573C runner with variable load. QEMU timings
include emulation and translation. They describe this harness alone
and cannot predict performance on physical Arm hardware.

### Checked loop and call shortcuts

A sum of `u8` or `u16` elements can compare its index with the slice
length, an invariant `usize` binding or a literal. Before taking a fast
path for a nonempty range, the emitter checks the exclusive bound
against the actual slice length. A failed bound or accumulator guard
runs the original loop, so an earlier overflow can still trap before
a later out-of-bounds index.

For a proven byte sum with `count > 0`, the compiler processes
`(count - 1) & -16` bytes as unaligned groups of 16, leaving 1 to 16
bytes for the scalar loop. Each group sums zero-extended bytes into
an `i32` and contributes at most 4,080. All terms are nonnegative,
so the existing accumulator guard covers every partial sum. The
[ABI measurements](../bench/transform-results.md#byte-sums-and-abi-staging)
include both staging and reduction.

The direct emitter also recognizes an inner loop accumulating byte
products into an `i32` or `u32`. Each index is a product plus an
offset, optionally with a leading bias. One stream advances by one
and the other by an invariant stride. Strides, fixed offsets and the
exclusive bound are `usize` literals or invariant bindings. Only the
counter and accumulator may change in the body. The selector checks
resolved binding identities and the expression tree. Extra statements,
a loop contract or a changing stride keep the ordinary checked path.

For a nonempty range the compiler tests each last index in unsigned
128-bit arithmetic before reading either slice. With `M = 2^64 - 1`,
the largest possible expression is `M*M + 2*M = 2^128 - 1`. A final
value below the slice length therefore proves all the nonnegative
intermediate results fit a `usize`. A separate check bounds the
accumulator by its initial value plus 65,025 per remaining iteration.
If either proof fails the original loop runs from the original counter,
preserving the first trap and all earlier effects.

An ABI 2 transform can fill a mutable byte slice at a fixed or
loop-invariant stride. The selector checks the resolved cursor and
slice bindings, the expression tree and the complete loop body. The
cursor, upper bound and stride are `usize`. The bound can also be the
destination length. The value must be a literal or invariant `u8` name.

```c100
while (i < limit) {
    bytes[i] = value;
    i = i + step;
}
```

An empty interval leaves the cursor unchanged. Otherwise `limit > 0`.
The guarded loop requires `limit <= bytes.len` and evaluates
`(limit - 1) + step` modulo 2⁶⁴ in its guard. A sum below `limit`
means either a zero stride or an overflow. Both cases use the ordinary
checked loop, as do oversized bounds and loops with contracts. When the
guard succeeds, every index is at most `limit - 1` and every increment
fits, including the last one. The final cursor can overshoot the bound.
The logical scratch charge and first trap stay the same.

An ABI 2 transform can shift bytes toward the right while walking
backwards over a mutable slice. The selector checks the exact loop body,
expression tree and resolved bindings. This example uses a `usize` cursor
and a `u8` key. Other integer comparisons against the key also qualify.

```c100
while (i > 0 && bytes[i - 1] > key) {
    bytes[i] = bytes[i - 1];
    i = i - 1;
}
```

A zero cursor exits before reading the slice. For `0 < i < bytes.len`,
each step reads the preceding byte, compares it and conditionally writes
it at the cursor. Two steps share a back edge. Both steps test for zero
after moving the cursor, so the next subtraction and both accesses
stay in range. Loop contracts, extra statements, changes to the stride
and cursors at or past the end use the ordinary checked loop. At exactly
`bytes.len` a false comparison can exit normally while a successful
comparison traps on the write. The original loop preserves this order.
Both paths use the same logical scratch and depth charges.

For ABI 2 transforms, a direct recursive call can return its evaluated
argument locally when the callee opens with `if (x < literal) { return x; }`.
This requires one integer parameter, the same return type, no contracts
and sufficient logical depth and scratch for the nested frame. All other
cases enter the original callee. These shortcuts leave the logical slot
charge unchanged.

A small unary integer function can also expand two levels of direct
self-calls. It must open with an integer comparison against a literal,
return the argument or an integer literal in the first arm, and follow
with one final arithmetic return expression. The selector excludes
contracts, other state, indirect calls, other callees and recursive
calls inside arguments. It allows at most two self-calls in the final
expression and limits expression depth to six. At most seven copies of
the original body can execute inline before a native call is required.

Each expansion checks the depth, then the complete logical scratch
charge. The compiler evaluates arguments and operands in source order,
emitting the ordinary guards at their original expressions. Failure
skips all later work. The deepest calls use the normal checked function.
The original path remains available to every function outside this
profile. See the [paired ABI measurements](../bench/transform-results.md#small-recursive-calls).

## Linux AArch64 objects

The development driver runs on Linux x86-64. Use `--freestanding` on
`check` to validate the core profile without invoking the backend.
The default object target is `x86_64-pc-linux-gnu`. To emit an AArch64
ELF object use a Clang distribution with AArch64 code generation and
the LLD linker (`ld.lld`) on PATH. A target libc or sysroot is unnecessary.

```sh
build/c100 check examples/packet.c100 --freestanding --target aarch64-linux-gnu --json
build/c100 build examples/packet.c100 --freestanding --target aarch64-linux-gnu --opt 2 -o build/arm.o
nm -u build/arm.o
python3 tools/test_aarch64.py build/c100
```

The backend emits and links target-specific objects. The driver checks
the ELF header for a little-endian 64-bit relocatable object of the
requested machine type before publication. A target flag on a hosted
build is an error. Use a [separate dependency lock](lock.md) per target.

The [runtime](../runtime/core.c) uses Clang's setjmp builtins on x86-64.
On little-endian AArch64 Linux, a synchronous AAPCS64 call frame saves
the stack pointer, x19–x30 and the low halves of v8–v15. A trap restores
that frame directly and returns the positive trap number. The saved
stack pointer belongs to one invocation. Its lifetime ends on return.
This profile assumes the ordinary Linux LP64 calling convention, without
mandatory return-address signing, an alternate shadow stack or external
unwinding through C100 frames.

The [execution suite](../tools/test_aarch64.py) links static test images
without libc and runs them on Linux x86-64 and under `qemu-aarch64`.
Set `QEMU_AARCH64` to an alternate emulator path. The tests cover
packet prefixes, scratch exhaustion, traps, repeated invocations, ABI
preservation, callable values, transform writes, rollback and byte decoding at both optimization
levels. The QEMU job is separate from the source bootstrap and host
validation jobs. The AArch64 tests do not cover a physical device,
an OS loader for hosted programs or asynchronous execution.

## Fixed-size moves

The [LLVM emitter](../bootstrap/llvm.c) uses a common path for environment
packing and unpacking, frame copies and indirect loads and stores, returns,
and incoming arguments. Packed widths count bytes. Other widths count
eight-byte cells. An empty transfer touches neither payload. One, two and
four bytes and one through five cells use exact-width loads with alignment
one. Every load precedes every store, including for identical or partially
overlapping ranges. All other sizes call the direction-aware `c100_move`
in [the embedded runtime](../runtime/core.c). Hosted IR keeps LLVM memmove.

Freestanding definitions carry LLVM's `"no-builtins"` attribute. Without
it a series of visible stores, such as initialization of a large zero
array, can turn into a call to libc even under Clang's freestanding flags.
[Object tests](../tools/test_move_object.py) check unresolved symbols
and helper relocations at both optimization levels on both targets.
[Direct IR and source tests](../tools/test_small_moves.py) cover overlap,
unaligned offsets, self-copy, fallback and failed guards. See the
[paired benchmark](../bench/move-results.md) for commands and limits.

Before publishing an object the driver also checks the ELF64 target and
ordinary static symbol table. It requires the selected ABI entry to be a
global function in executable code and rejects undefined entries, including weak
references, after the reserved null entry. This catches unexpected compiler
library calls even on a different supported Clang version. A malformed,
stripped, extended-index or dynamic symbol table fails the build and leaves
the previous object in place. This is a check on a trusted backend's output,
not a general ELF verifier.

## Checked integer conversion

The core backend emits the sign, magnitude, range comparison and result
mask directly in LLVM IR. The source and destination widths are validated
by the IR checker. The range check still branches to the original CAST
trap with its exact source span. [Differential tests](../tools/test_core_cast.py)
compare the generated code against [the runtime](../runtime/cast.h) on
boundary values, noncanonical high bits and arbitrary raw cells. Use
`python3 bench/kernel_counts.py build/c100` to count helper calls separately
from timing on x86-64 with the GNU linker.

## Private loop temporaries

Freestanding synchronous leaf functions containing loops can use local
LLVM storage for up to 128 cells and 512 checked instructions. The driver
still reserves the entire logical frame, keeping the original
scratch requirement, call-depth limit, trap order and spans. The bounded
local array starts zeroed and may use up to 1 KiB of additional native
stack in a leaf. The external input and output buffers follow ABI 2.

The selector requires each address temporary to have one definition.
Every use must load or store the addressed local in the same basic block,
with no jump into the middle. It checks all cells of every operand.
The selected code replaces those pairs with direct frame transfers.
Calls, captures, escaping addresses, indirect access to local addresses,
joins across an address lifetime, oversized frames and unsupported
operations fall outside this whole-frame optimization. [Tests](../tools/test_leaf.py)
inspect the actual selected functions, stress overlapping ranges and
compare loop results, exact scratch thresholds and depth failures.

## Compact loop storage

A second path handles loops that miss whole-frame promotion in an
optimized freestanding [byte transform](../bench/combined.md). It
requires the packed byte checks on every reachable function. The checked
profile excludes escaping frame addresses, indirect calls, captures,
untyped storage and non-scalar results. A direct call can take slice
descriptors referring to staged bytes. It cannot take a pointer to a
promoted cell.

The emitter gives every live-across-block value and addressable local
a unique private cell or its original scratch location. A temporary may
reuse another block's cell only when its first access is a write and
every access belongs to the same block. Branch targets, fallthrough
after branches and code following returns all start new blocks.
Guards can terminate execution but cannot skip a definition and resume
in the same block. The planner first maps persistent cells, then gives
each block the same remaining budget. Excess cells keep their own
scratch offsets. Two-cell transfers load both words before writing
either, including when the descriptor straddles the budget boundary.

Call arguments and results stay in scratch. Every invocation reserves
the original number of cells and checks logical depth. The extra
zero-initialized private array is bounded by 128 cells per activation,
including recursive activations. The native stack also holds machine
state and compiler spills. A caller with a constrained stack must allow
for its maximum nesting depth. Ordinary scratch accounting cannot
measure native stack capacity.

The original typed operations and guard spans remain in place. A
recognized reduction can use the existing guarded fast path, with the
checked loop on guard failure. The emitter sizes its analysis
storage from the largest checked slot and instruction counts. Both are
bounded by the existing IR limit of 1,048,576. It checks the layout of
every reachable function, allocates workspace before writing LLVM and
falls back to ordinary staging for the entire module if an optional
allocation fails. The compiler's workspace grows linearly with these
counts. The generated private array remains bounded by 128 cells.

For a reduction candidate the first unconditional jump after the loop
header must return to that header. The emitter records these disjoint
intervals in one pass, clears each candidate's facts even after partial
failure and offsets cloned labels by the function's instruction count.
This avoids scanning ahead from every block and clearing a full-sized
workspace for each small loop. [Boundary tests](../tools/test_compact.py)
also inject failures at each optional allocation.

## Scratch initialization

In the optimized packed profile, the runtime can reserve a frame without
clearing its entire payload. The hidden helper `c100_reserve` runs the same
depth and capacity checks as `rt_enter`, writes the link at the same offset
and charges the same number of cells. Private storage is still zeroed and
inputs are copied in full. The compiler omits a scratch clear only for a
cell with no reads, a separately initialized home, or a temporary first
written in the same basic block as all its uses. Acyclic dispatchers use
the same analysis without allocating any extra native storage.

Addressable locals and results of direct calls are treated conservatively.
If at most 16 scratch cells still need zeroes, the compiler emits explicit
stores after reservation. More than 16, an incomplete classification or
a program outside the packed profile keeps the full runtime clear.
The cutoff bounds generated code size. No caller may rely on the contents
of scratch after return. [Dirty scratch tests](../tools/test_compact.py)
exercise both sides of the cutoff and a jump over a definition.
See the [small-input measurements](../bench/frame.md).

## Bounded scalar recursion

At optimization level 2 a small, synchronous, unary integer function
may call itself with a scalar argument and an explicit remaining frame
budget. The outer call enters the runtime normally. A nested call must
have both an available depth slot and enough scratch for the original
frame and link cell. The first exhausted limit selects the trap at the
callee's entry span, with depth taking priority on ties. Returning restores
the parent's budget. The compiler proves the callee and empty environment
from the last definitions in the same block. It rejects indirect writes,
escaping frame addresses, loops, captures, effects and other calls.
[Regression tests](../tools/test_recursion.py) check selection, arithmetic
traps, exact capacities, depth and output rollback.

For these recursive bodies the optimizer inlines one level at up to
48 checked IR instructions and three self-call sites. Bodies of at most
27 instructions with exactly two self-call sites can inline a second
level. Seven copies fit the original expansion limit of 192 instructions.
Each copy tests its own remaining budget and keeps the original trap
locations. Calls from the deepest copy target the original body. See
the [entry and recursion measurements](../bench/entry-cost.md) for
code size, timing and the remaining fixed cost of tiny transforms.

## Compact byte staging

An optimized transform can keep the two staged byte buffers contiguous
in scratch. The runtime reserves the same cell count as before, checks all
four caller ranges, copies input and initial output, and publishes only on
success. Slice descriptors remain pairs of cells. Views and indexes use
one-byte stride for this mode. Indexed loads zero-extend a single byte.
See [disjoint transfers and timings](../bench/staging.md) for the runtime copy path.

[Selection](../bootstrap/packed.h) starts with the sole freestanding
entry, `transform_main`. All source definitions still pass through the
frontend, proof gates, checked IR and freestanding restrictions. The
layout check covers the complete set of functions reachable through
direct calls. It includes calls on both sides of a branch, even a branch
that never executes in the test inputs.

The compiler verifies the correspondence between the emitted slot order
and the IR function table. It checks each reachable body's signature,
typed syntax and instructions. Only scalar values, byte slices, their
views and direct calls operating on those representations are eligible.
Every call needs a constant target slot and a zero environment defined
in the same basic block. The IR check tracks both cells of each
descriptor, every address origin and the callee signature. A work queue
visits each target once, including recursive calls. The walk uses space
linear in the number of functions plus the largest reachable body.

If any reachable function fails these checks or the compiler cannot
allocate the workspace, the entire transform keeps ordinary staging.
The compiler makes this decision before writing LLVM. When selecting
compact staging it omits definitions outside the call graph, leaving a
null slot for each so that all surviving IDs stay unchanged. An unused
function working on a local array can therefore coexist with a compact
transform. A reachable call to that function requires ordinary staging.
Hosted compilation, live patches, other freestanding entry types and
`--opt 0` do not use this selection.

[Layout tests](../tools/test_packed.py) compare both paths at scratch
boundaries and on traps. [IR tests](../tools/test_compact.py) exercise
missing targets, table mismatches, workspace failure and the emitted
slot order.

## Guarded reductions

The [loop selector](../bootstrap/reduction.h) recognizes private counted
loops with a unit step, an exclusive integer upper bound and a 32-bit sum
of bytes or products of two bytes. The upper bound, slice descriptors and
any other inputs must be invariant. It requires the packed representation
and permits exactly two local updates, the sum and the counter.

On entry, runtime guards bound each unsigned index calculation at the
last iteration. Only monotone additions and multiplications are allowed,
and each intermediate must fit. For a nonnegative accumulator, the upper
bound on total growth is the number of iterations times 255 or 65,025.
The count is checked before multiplication. When any test fails the
original loop still runs, preserving the first failing operation, trap
and span. Guards themselves never touch a slice element.

One contiguous byte stream can use unaligned 16-byte loads with one
through sixteen scalar iterations remaining. The last scalar pass also
reconstructs the final temporary cells. [Host and cross-target
tests](../tools/test_reduction.py) cover stride, short slices, all tail
sizes, intermediate overflow, negative initial values and trap ordering.
