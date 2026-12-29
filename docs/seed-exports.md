# Calling a self-hosted build from C

Stages 1–3 build Linux x86-64 C libraries from the seed language profile.
The compiler writes the [C API](c-api.md) declarations, ABI symbols,
callback thunks and typed wrappers in C100. The host runs the native
compiler and publishes the library and header together.

```sh
build/stage3 build examples/c-api/numbers.c100 --c-api --opt 2 -o build/numbers
cc -std=c99 -Ibuild/numbers examples/c-api/caller.c build/numbers/libc100.so -o build/caller
build/caller
```

Choose a new output directory. By default, all public root functions are
selected. Repeat `--export NAME` for a subset. Selection never bypasses
checking of other code in the module graph. A dependency lock may be
supplied with `--locked FILE`. Stage zero and the [standalone producer](#standalone-producer)
can require proof certificates. The hosted stage 1–3 commands omit this option.

## Direct LLVM exports

Use `--native --c-api` for Linux x86-64. **ABI 1** covers all integer
widths, `bool`, `f32` and `f64`. **ABI 2** adds public flat records
declared in the root module with up to 64 scalar fields, plus borrowed
views of supported scalars and records. Both return a status. A final
pointer receives any non-`void` result, including large records.
The header, symbols, statuses,
`--export` selection, dependency locks and atomic publication follow
the same rules as the C11 build. The library producer runs only LLVM
`llc` and GNU `ld`. A C compiler is needed separately for the example
caller.

```sh
build/stage3 build examples/c-api/numbers.c100 --native --c-api --opt 2 -o build/abi
cc -std=c99 -Ibuild/abi examples/c-api/caller.c build/abi/libc100.so -o build/caller
build/caller
```

`emit-llvm FILE --c-api` writes the implementation module for inspection.
The hosted build lowers position-independent code and links the single
object with `-shared -z defs` and the export list. It treats diagnostics
from `llc` as fatal, including stack-size warnings, and checks the exported
ELF symbols before publishing the directory. The implementation needs
no C header, C runtime object or process entry point.

Each wrapper checks the output address for null, alignment and address
wrap before executing any program code. It supplies a private trap status
and fuel counter to the entire checked call graph, including indirect
calls. Failure returns immediately through each enclosing function,
skipping any remaining operations. Only a successful return stores the
result. Floating inputs and outputs cross as unmodified object bits.
The normal 512-frame and 10,000,000-unit limits apply.

The private context also holds one [floating-point readiness bit](seed-float.md#floating-point-control-checks-in-native-code).
Each public invocation starts unchecked. A successful first operation
can serve later direct calls on the same thread. Indirect calls clear
the bit on entry and return. Separate callers share no control state.

Record parameters pass by value under the System V AMD64 ABI. For
records of up to 16 bytes, the import and export paths share a classifier
for integer and SSE register lanes. If either class lacks space, the
entire record goes on the stack and later arguments can use the remaining
registers. Larger records always go on the stack. Only declared fields
enter the private C100 storage. Successful calls store the result fields
individually, leaving padding alone. A failure preserves every byte of
the caller's result object.

A `slice<T>` or `slice_mut<T>` parameter passes as a pointer followed by
a `size_t` element count. These consume two integer argument positions.
The wrapper checks the result first, then the views in declaration
order. Only a zero count permits a null or misaligned pointer. Shared
views may overlap each other. Every other overlap, including a writable
range that intersects only padding, fails before the first input load.
The combined budget is 1,048,576 eight-byte cells. Count each element
of each view separately, including overlaps and byte views, at one cell
per scalar or per record field.

Calling an export with views requires Linux `mmap` and `munmap`. After
validation the wrapper requests one private anonymous read/write mapping
for the staged cells, at most 8 MiB per call. An all-empty call requests
eight bytes. The kernel rounds the allocation to pages.

On Linux x86-64 the default flags are `MAP_PRIVATE | MAP_ANONYMOUS`
(0x22). For a request larger than one 4,096-byte page and at most
1 MiB, the wrapper also requests `MAP_POPULATE` (0x8022 in total)
if the signature has no byte views. The kernel can then populate pages
during allocation. These calls copy data into every staging cell before
the checked body executes. A packed `u8` view can leave seven bytes per
charged cell unused, so any signature containing one keeps demand paging.
The 1 MiB ceiling also keeps the largest requests on demand paging.

Hosts filtering `mmap` flags must permit both forms for programs using
these views. Population is a hint. It changes neither the size nor
permissions of the mapping. The wrapper never retries a failed request.
A failed mapping returns `C100_CALL_NO_MEMORY` (−2). The wrapper
releases the mapping on both success and trap. The host must permit
cleanup. A syscall filter that blocks `munmap` is unsupported.
Exports without views need no mapping. The checked function sees only
private copies. The wrapper writes mutable elements and the result
back only after a successful call.
See [caller responsibilities and status codes](c-api.md#records-and-borrowed-views).

For direct Linux x86-64 exports, `i64`, `u64`, `isize`, `usize` and
`f64` arrays use exactly one eight-byte word per element in both
layouts. The adapter uses [`rep movsq`](../bench/mesh-words.md) to
copy these views in either direction. The System V ABI requires the
direction flag clear. Each transfer pairs a caller range with fresh
private storage, so no transfer overlaps itself. Shared inputs still
receive separate copies. Zero count reads and writes no data. Narrow
scalars and padded records keep their typed transfers.

Direct exports exclude returned views and array, nested and tagged
fields. The direct library profile excludes C100 allocation, arenas,
parallel maps, async tasks and foreign imports throughout the graph.
Unsupported declarations never trigger a fallback. A private helper can still use a supported local
array, record, tagged value or closure.

### Checked export ranges

Direct libraries with borrowed views use `claimExport` from
[tools/pack-ir.c100](../tools/pack-ir.c100). It checks the result and
each view against an invocation-local table of up to 65 ranges. The
policy bounds counts, strides and staging charges before arithmetic,
checks the address and alignment for nonempty ranges, then compares
half-open byte intervals. The C stride includes padding. An empty view
records `[0,0)` and contributes no cells. Only a successful check saves
a range. A failure returns the first applicable ABI error before mapping
scratch storage or loading caller data.

The policy uses integer addresses only for validation. Private callbacks
read and write the table. After the last range passes, the wrapper reuses
the table's stack space for the invocation. It stores the original view
pointers, counts and checked staging offsets. Loads of those private
counts carry the LLVM range [0, 1048577), since `claimExport` already
checked each count against 1,048,576. This fact never applies to
incoming arguments before validation. Each by-value argument and
the private result also have space in this frame, which remains subject
to the 8,192-byte stack warning. No caller pointer is reconstructed from
an address used in a range comparison.

The checked C100 function `stageExport` validates the final charge, then
requests one private mapping through a syscall callback. Empty views
still need a valid base. A negative mapping result returns −2 directly.
A mapping at address zero is released once before returning −2. For a
positive handle, the policy calls a private function to copy input views
and run the checked body. Status zero permits a second private function
to publish the result and mutable views. A trap skips publication. The
policy releases the mapping once in either case and preserves the call
status. A host that forbids cleanup remains unsupported.

Both functions use a fixed callback set selected by the compiler. The
generated callbacks move typed values, preserving bit patterns and
record padding. The original caller pointers remain private to these
adapters. The policy sees only opaque handles. Libraries without borrowed
views use the existing direct result check and omit both policies.

The [packer](seed-parallel-map.md#regenerate-the-checked-functions)
retains both policies' guards and source spans. The private guard returns
the trap number with bit 32 set. Only values from 0 through 1,048,576
are valid staging offsets. On failure the wrapper returns the low 32
bits, preserving both negative ABI errors and positive trap numbers.
All guards in the staging policy precede acquisition. In a test-only
module the tests force every guard failure and replace the two syscall
callbacks with observers. They check the status, requested size, release
count and caller-visible bytes at release at O0 and O2.

### Standalone producer

The [standalone command](direct-dist.md#build-a-c-library)
builds and checks a directory containing ABI 1 or ABI 2 exports in one step.

```sh
bin/c100 build examples/c-api/numbers.c100 --c-api --opt 2 -o build/numbers
```

Here the example comes from the full source checkout. The standalone
package guide includes a self-contained project example. The CLI exports
all public entry functions by default. Repeat `--export NAME` to select
a subset. Imported helpers remain private. File builds accept `--root DIR`
and `--locked PIN`. Directory builds select `main.c100` with `--project DIR`
and take a lock directory with `--locked PINS`.

If the root declares a public generic function, use `--export` to
select concrete functions. For example, this module can export `next`
with `--export next`. The compiler checks the syntax of `identity` and
emits no code or header entry for it.

```c
module increment;
pub T identity<T>(T value) { return value; }
pub i32 next(i32 n) { return n + 1; }
```

To expose a particular specialization, write a public function with a
concrete signature that calls it, then export that function. Selecting
`identity` directly fails with E0301. Omitting the export list would
include the public template and fails with E0400.

Both standalone build forms [accept certificate requirements](direct-dist.md#require-certificates-for-a-c-library)
for up to 16 distinct root functions, including private helpers. The
driver replays each `--require-cert NAME[@RULE] CERT` against the same checked
entry and dependency lock before emitting the header or LLVM. It checks
the evidence bytes again before publication. A certificate covers only
its stated claims. The normal ABI, effect, loan and trap checks still apply.

The low-level compiler emits the same header and IR in two separate
invocations. For a single module use the commands below. Graphs use
`--c-api-header-project-locked` and `--c-api-project-locked` with
the directory and lock descriptors in the package guide. Raw modes accept
an optional list of names as separate arguments after the mode flag.
Use the same source bytes, names and lock for both commands.
This low-level interface puts the caller in charge of the link and
publication. Both command drivers above perform export verification
and transactional publication.

```sh
set -eu
mkdir build/raw
bin/c100-ir --c-api < examples/c-api/numbers.c100 > build/raw/numbers.ll
bin/c100-ir --c-api-header < examples/c-api/numbers.c100 > build/raw/c100.h
llc -filetype=obj -relocation-model=pic -O=2 -o build/raw/numbers.o build/raw/numbers.ll 2>build/raw/diagnostics
test ! -s build/raw/diagnostics
ld -shared -z defs --fatal-warnings --build-id=none -o build/raw/libc100.so build/raw/numbers.o
```

## Interface and failure behavior

The ABI versions, symbol encoding, status codes and callback registration
interface match the [hosted C API](c-api.md). Scalar calls use ABI 1.
Both producers support ABI 2 flat records and borrowed views. The
generated header checks C11 sizes, alignments, field types and offsets.
Including the header with `C100_CALLBACKS` enables typed borrowed and retained
callbacks using `runtime/callback.h` and `runtime/callback.c`.

* The boundary checks the result pointer and every range before copying
  input. Only shared input ranges can overlap. The total view budget is
  1,048,576 cells, with one cell per scalar or record field. The C caller
  remains responsible for valid initialized objects and synchronization.
* The adapter calls the checked C100 function on private storage. Only
  success updates the result and mutable views. Strict floating values
  cross by copying their object representations. Only declared fields
  cross the record boundary.
* Each calling thread has its own depth, fuel and trap state. A trap
  returns to the local wrapper for cleanup. C callers must not reenter
  the same image from a signal handler. Exports cannot call foreign code.
* The C11 path uses Clang to hide internal helpers. Before
  publishing, the host verifies the complete set of public functions
  using the same ELF checker as stage zero. A failed build leaves no
  published partial library. A concurrent creator of the destination
  wins even if it creates an empty directory.

## Seed limits

The seed API has the 64-function, 64-parameter, 64-record, 64-field and
8,191-byte symbol limits of the hosted interface. It checks inferred
and declared effects. Only writes through an explicit mutable view may
be externally observable. An async declaration, foreign import or
parallel batch anywhere in the program rules out this build profile.
Unused templates in the root and its imports undergo syntax checking.
Every concrete instance receives type, effect, ownership and required
proof checks, including instances used only by private helpers.

Both backends use the native thread stack. Give each
calling thread at least 8 MiB of available stack. The build treats
Clang or LLVM frame warnings above 8,192 bytes as errors. Calls can reach 512
C100 frames. Each export also has 10,000,000 units of fuel, charged on
function entry and each executed loop iteration. Stage zero counts
checked instructions, so long finite computations can exhaust fuel at
different points. Exhaustion returns T0010. Depth overflow returns
T0011. Neither failure publishes changes.

## Verification

```sh
python3 tools/test_seed_native.py
python3 tools/test_seed_stream.py
python3 tools/test_seed_exports.py
python3 tools/test_seed_import_native.py --zero build/c100 --stream bin/c100-ir --cli bin/c100
python3 tools/test_callbacks.py build/stage3
```

The tests compare generated headers across stages, link callers in both
directions, exercise concurrent traps and rollback, check callback
replacement and verify that a competing output directory remains intact.
The installed view tests exercise 64 mutable views plus a result, forced
mapping failure and repeated maximum-size calls with room for only one
mapping at a time. They use Linux `/proc/self/statm` and `RLIMIT_AS` in
the caller to check cleanup after traps. Both optimization levels
also run real calls and instrumented copies of the same module at the
one-page, 1 MiB and 8 MiB boundaries. The instrumented calls check
allocation flags, returned statuses, acquisition counts and releases
for successful, trapping, invalid, aliased and denied invocations.
