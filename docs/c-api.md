# Experimental C callers

Stage zero can turn public, synchronous C100 functions into a Linux x86-64
shared library. Use C11 for headers with records. Scalar and scalar-view
headers work with C99. This page covers calls from C into C100.
C100 still checks the whole program, including private code and contracts.
Building the library does not run its code or load it into the compiler.

## Try it

From a checkout with stage zero installed, choose an output directory that
does not yet exist. This example needs Clang to build the library and a C99
compiler to build the caller.

```sh
build/c100 build examples/c-api/numbers.c100 --c-api -o build/api --opt 2
cc -std=c99 -Ibuild/api examples/c-api/caller.c build/api/libc100.so -o build/caller
build/caller
```

The [C program](../examples/c-api/caller.c) calls the
[numbers module](../examples/c-api/numbers.c100), handles a failed
precondition and makes another successful call.

```text
sum = 42
caught T0004
quotient = 42
```

The link above records a library path relative to the checkout. Run the
caller from that directory. For deployment, install the shared object and
choose a trusted dynamic linker search path. Keep its generated header
with that exact build.

## Choosing exports

```sh
build/c100 build examples/c-api/numbers.c100 --c-api --export divide -o build/division
```

With no `--export`, every public root function must qualify. Repeat
`--export NAME` to choose a subset. Imported or private functions may
implement an export, but cannot be named directly. A private `main` is
never invoked as a process entry. An `io_*` name uses its C100 body.

* Both inferred and published effects must be empty, except that functions
  taking at least one mutable view may have `external_write`. A broader
  declared bound such as `#noalloc` alone does not qualify.
* Only non-generic functions may be exported. Async programs, including
  those containing private async functions, are unsupported.
* Up to 64 exports with at most 64 parameters each are supported. The
  module path, function, record and field names must each fit in 128
  ASCII bytes. Each encoded linker symbol is limited to 8,191 bytes.
* Use a file root with optional `--root`, `--opt 0|2`, [`--locked`](lock.md)
  and [`--require-cert`](certificates.md). This profile excludes project entry
  selection, host hooks, raw shared images, the executable cache, async
  entry options and freestanding targets.

## Calling convention

Include `c100.h`. Pass arguments in source order.
For a non-void result, pass a final pointer to writable, properly aligned
storage of the exact C type. Void functions omit that argument. The C
return value is always an `int` status.

```c
int32_t sum;
int status = c100_numbers_add(40, 2, &sum);
if (status == 0) {
    /* sum is now 42 */
}
```

| C100 | C |
| --- | --- |
| `bool` | `bool` from `<stdbool.h>` |
| `i8`, `i16`, `i32`, `i64` | `int8_t`, `int16_t`, `int32_t`, `int64_t` |
| `u8`, `u16`, `u32`, `u64` | `uint8_t`, `uint16_t`, `uint32_t`, `uint64_t` |
| `usize`, `isize` | `size_t`, `ptrdiff_t` |
| `f32`, `f64` | `float`, `double` |
| Public root record `Sample` | `c100_record_Sample` by value |
| `slice<T>` | `const T *`, then `size_t` element count |
| `slice_mut<T>` | `T *`, then `size_t` element count |

The adapter copies scalar bits, including signed zeros and NaN payloads.
C100 floating operations retain strict arithmetic and environment checks.
For example, executing a floating addition under downward rounding returns
14 (T0014). Compile callers for the ordinary LP64 ABI without fast math.

## Records and borrowed views

Export up to 64 public records defined in the root module, each with 1–64
scalar fields. The header declares the struct tag and typedef
`c100_record_NAME` with members `field_NAME` in declaration order. C11
assertions check the field count, member types and offsets, size and
alignment even when another generated header already supplied the type.
Keep same-named records identical across headers used together. Packing
or a conflicting definition can fail compilation. Only fields cross the
boundary. Padding is never copied into C100 or written back to C.

For example, build this root with `--c-api`.

```c100
module samples;
pub struct Reading { f64 value; u8 channel; };
pub void update(slice_mut<Reading> values, f64 x) {
    values[0].value = x;
    #check(values[0].channel != 0);
}
```

A C11 caller can pass a local array.

```c
#include "c100.h"
#include <assert.h>

int main(void) {
    c100_record_Reading values[] = {{1.0, 0}};
    assert(c100_samples_update(values, 1, 2.0) == 3);
    assert(values[0].field_value == 1.0);
    values[0].field_channel = 4;
    assert(c100_samples_update(values, 1, 2.0) == 0);
    assert(values[0].field_value == 2.0);
    return 0;
}
```

Views borrow arrays of supported scalars or records for one synchronous
call. A null pointer is allowed for zero elements. Nonempty shared views
may overlap each other. Mutable views and the result must each be
disjoint from every other nonempty caller range. The adapter checks all
ranges before reading input. It copies each view into private storage
and copies mutable elements and the result back only on success. There
is a combined limit of 1,048,576 eight-byte staging cells per call.
Count one cell per scalar or record field per element, counting each
shared view separately. No caller pointer escapes into the program.

C is responsible for valid, initialized input objects, valid writable
mutable arrays and output storage, and synchronization during the call.
Address arithmetic checks cannot detect an unmapped page, a dangling
pointer, a forged length within the limit or two virtual mappings of
the same underlying storage. Caller faults and data races are outside
the rollback guarantee.

Returned views, raw pointers, enums, nested records, arrays by value,
callables and tagged values are unsupported across this boundary.

## Statuses

| Status | Meaning |
| --- | --- |
| 0 | Success, result written if present |
| Positive | Numeric [C100 trap code](../runtime/README.md), for example 4 for T0004 |
| `C100_CALL_BAD_OUTPUT` (−1) | Invalid result address |
| `C100_CALL_NO_MEMORY` (−2) | Cannot allocate a fresh invocation or view staging storage |
| `C100_CALL_BAD_VIEW` (−3) | Null nonempty, misaligned or wrapping range, or staging limit exceeded |
| `C100_CALL_ALIAS` (−4) | Overlap involving a writable range |

On a nonzero status, the result and mutable views remain untouched.
No trap unwinds through the caller. Each invocation owns a fresh runtime machine and releases
it on success or trap. Independent threads may call the same library if
they synchronize any shared output storage. Calls use the hosted limits
of 512 frames and 128 MiB of managed storage, plus 10,000,000 checked
instructions per invocation. Exhausting the instruction limit returns
10 (T0010), even for a terminating function. Trap offsets are not exposed.

## Names and publication

The header provides inline functions named `c100_MODULE_FUNCTION`.
The module part encodes each dot as `Zd`, underscore as `Zu` and capital
`Z` as `ZZ`. The function part keeps the original spelling. For example,
`math.words.add32` becomes `c100_mathZdwords_add32`. Use only these inline
calls. The underlying external symbols include the ABI version and exact
type sequence. A changed argument or result type breaks a stale link,
including a change from `usize` to `u64` on LP64. Scalar signatures retain
the `c100abi1_` symbols. Record and view signatures use `c100abi2_`, which
also binds view mutability, record names and ordered field names and
types. Body changes, reordered same-type parameters and contract changes
need caller review because their type signatures can remain identical.

The driver compiles the adapters against the generated header, hides
private slots and runtime helpers with a linker export list, and compares
the shared object's ELF symbol table with the requested exports. It
publishes `c100.h` and `libc100.so` together by a single directory rename
that refuses an existing destination. Use a new directory for each build.
Clang, its linker and the installed runtime remain trusted. A successful
export check establishes neither the honesty of those tools nor the
correctness of the machine code. See the separate [bootstrap host ABI](ffi.md)
for C100 tools that call trusted native services.

Run `python3 tools/test_interop.py` for a real C compiler and linker test,
including two optimization levels, stale signatures, conflicting record
layouts, concurrent calls, rollback, policy checks and failed publication.

## Typed callbacks

On Linux x86-64 with glibc, define `C100_CALLBACKS` before including
`c100.h` and link one copy of `runtime/callback.c` into the caller.
Ordinary headers need no callback runtime, dynamic loader or pthreads.
Each export has a typed pair named `c100cb_type_MODULE_FUNCTION`.
Pass its `invoke` and `context` together. The first argument to the thunk
is the context, followed by the ordinary C arguments and output pointer.
The thunk stays in the caller. Each C100 invocation has a fresh machine,
the original trap status convention and the same transactional view rules.

The default `c100cb_borrow_MODULE_FUNCTION()` borrows the linked export
for synchronous use. It has a null context, cannot be retained or replaced,
and must not be saved by the receiving API. To give another component an
independent lifetime, use `c100cb_register_MODULE_FUNCTION(path, &pair)`.
Registration leaves the pair untouched on failure. Supply fresh storage
for the pair so a successful call cannot overwrite a live reference.

For example, save this caller as `build/callback_client.c` after building
the numbers example above.

```c
#define C100_CALLBACKS
#include "c100.h"
#include <stdio.h>

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    int32_t result;
    c100cb_type_numbers_add borrowed = c100cb_borrow_numbers_add();
    if (borrowed.invoke(borrowed.context, 20, 22, &result)) return 1;
    printf("borrowed = %d\n", result);

    c100cb_type_numbers_add held;
    if (c100cb_register_numbers_add(argv[1], &held)) return 1;
    int status = c100cb_invoke_at_numbers_add(held.context, 1, 40, 2, &result);
    if (!status) printf("registered = %d\n", result);
    int closed = c100cb_unregister(held.context, 1);
    int released = c100cb_release(held.context);
    return status || closed || released;
}
```

```sh
cc -std=c99 -Ibuild/api -Iruntime build/callback_client.c runtime/callback.c \
  build/api/libc100.so -pthread -ldl -o build/callback_client
build/callback_client "$PWD/build/api/libc100.so"
```

A retained-only caller can omit the link to `build/api/libc100.so`.
The caller still needs the generated header. Neither callback form
transfers ownership of any arguments or allows C100 to keep them.

### Calling a specific generation

An ordinary `pair.invoke(pair.context, ...)` uses the image active when
the call enters the registration. A generation query followed by that
call can cross a replacement. For queued work that must use one revision,
save its generation when queuing, retain a reference to the same context
for the lifetime of the job, and use the generated function shown above.

`c100cb_invoke_at_MODULE_FUNCTION(context, expected, ...)` takes the
ordinary export arguments after the expected generation. It checks the
signature, admission state and generation while holding the same lock
that pins the image. A matching invocation can finish on that image even
if replacement begins immediately. Replacement and unregister both wait
for it. For a correctly typed context, closed admission returns
`C100_CB_CLOSED`. A mismatch on an open handle, including generation zero,
returns `C100_CB_STALE`. Both leave views and output unchanged and skip
the callback. A borrowed callback has no registration and returns
`C100_CB_INVALID` through this interface.

Generation numbers belong to one registration. This check does not grant
a reference, compare library contents or extend any argument lifetime.
The caller still chooses trusted images, synchronizes access to its data,
and releases each reference. The callback pair layout and ordinary
invocation ABI are unchanged. For the new functions use the matching
`runtime/callback.h` and `runtime/callback.c`. Regenerate and review
byte-pinned export headers before updating `--c-declarations`.

### Lifetime and concurrency

* A successful registration owns one reference and starts at generation
  1. Hold a live reference throughout every operation. Before giving
  another owner a copy, call `c100cb_retain(context)` and check for zero.
  Publish the pair with ordinary C synchronization. Each owner calls
  `c100cb_release(context)` once after its last use. A successful final
  release also closes and drains the registration if needed. No pointer
  or copy may be used after its last reference is released.
* `c100cb_generation(context)` returns the currently published generation,
  or zero once admission closes. To replace a callback, call
  `c100cb_replace(context, expected_generation, absolute_path)`. A mismatch
  fails without changing the live registration. A compatible replacement
  advances the generation once, even if the bytes match. Calls admitted
  after that switch use the new image. Earlier calls finish on the
  original image. Successful replacement waits for those earlier calls
  and releases the old image before returning.
* `c100cb_unregister(context, expected_generation)` closes admission
  permanently and waits for in-flight invocations. Only successful return
  guarantees draining. Another thread observing generation zero or
  `C100_CB_CLOSED` may still be racing the drain. Outstanding references
  stay valid for checking closed status and for release. Unregistering
  does not consume a reference.
* One writer per handle may load or retire an image at a time. A caller
  receiving `C100_CB_BUSY` should synchronize with that writer, then read
  the generation again. A handle holds at most two images, 65,536 owner
  references and 65,536 simultaneous invocations per image. There is no
  forced termination of a running callback.
* Invocations and lifecycle changes from inside a callback or loader
  operation on the same thread fail with `C100_CB_RECURSIVE`, including
  calls through another handle. The generation query is read-only.
  These functions are not signal-safe. Use normal returns. Do not unwind,
  jump out, asynchronously cancel a thread, or let foreign exceptions
  escape across the boundary. Synchronize external context storage and
  any borrowed buffers just as for direct calls.

### Loading policy

Only register trusted, self-contained C100 shared libraries and trusted
dependencies. Loading native code can run constructors before signature
checks. This facility does not sandbox a native library. Use an absolute
path to a regular file of at most 64 MiB, without a final symlink. Publish
new files atomically and keep each published file immutable. Each load
uses a fresh sealed Linux memory file. It checks source identity, size
and timestamps again before publication, requires the exact encoded
function symbol, and checks the executable mapping against that file.
A missing export, a name found only in a dependency, a symbol of the wrong
kind or a changed record signature fails closed. The host must provide
`/proc/self/fd`, readable `/proc/self/maps` and executable sealed memory
files. Each registration pins one export. Replacement checks that export's
ABI, leaving contracts, behavior and authorization of the new build to
the caller.

| Callback status | Meaning |
| --- | --- |
| `C100_CB_NO_MEMORY` (−2) | Cannot allocate a handle or its synchronization state |
| `C100_CB_INVALID` (−5) | Invalid argument, missing context or relative path |
| `C100_CB_CLOSED` (−6) | Registration no longer accepts calls |
| `C100_CB_STALE` (−7) | Generation mismatch or changed candidate at publication |
| `C100_CB_BUSY` (−8) | Another lifecycle operation is in progress |
| `C100_CB_IMAGE` (−9) | Library could not be read, snapshotted or loaded |
| `C100_CB_SIGNATURE` (−10) | Wrong context, missing export or unverified symbol ownership |
| `C100_CB_LIMIT` (−11) | Reference, invocation or generation limit |
| `C100_CB_RECURSIVE` (−12) | Nested callback or lifecycle operation |

Run `python3 tools/test_callbacks.py` to exercise both optimization
levels with real C callers. The test pauses both ordinary and
generation-checked calls during replacement and unregister, races a path change during loading and
checks recursive calls, trap recovery, incompatible types, descriptor
cleanup and concurrent readers.
