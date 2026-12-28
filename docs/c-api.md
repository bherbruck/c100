# Experimental C99 callers

Stage zero can turn public, synchronous C100 functions into a Linux x86-64
shared library for ordinary C99 callers. This is a one-way, scalar interface.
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

* Both inferred and published effects must be empty. A checked `#pure`
  declaration or a function with no declared bound and no inferred effects
  qualifies. A broader declared bound such as `#noalloc` alone does not.
* Only non-generic functions may be exported. Async programs, including
  those containing private async functions, are unsupported.
* Up to 64 exports with at most 64 parameters each are supported. The
  module path and each exported name must each fit in 128 ASCII bytes.
* Use a file root with optional `--root`, `--opt 0|2`, [`--locked`](lock.md)
  and [`--require-cert`](certificates.md). This profile excludes project entry
  selection, host hooks, raw shared images, the executable cache, async
  entry options and freestanding targets.

## Calling convention

Include `c100.h`. A function accepts its arguments by value in source order.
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

| C100 | C99 |
| --- | --- |
| `bool` | `bool` from `<stdbool.h>` |
| `i8`, `i16`, `i32`, `i64` | `int8_t`, `int16_t`, `int32_t`, `int64_t` |
| `u8`, `u16`, `u32`, `u64` | `uint8_t`, `uint16_t`, `uint32_t`, `uint64_t` |
| `usize`, `isize` | `size_t`, `ptrdiff_t` |

There is no implicit conversion for enums, aggregates, pointers, slices,
callables or tagged values across this boundary. Use a typed scalar wrapper
in the C100 module. C is responsible for valid arguments and output
storage. The adapter can detect a null pointer but cannot validate other
C addresses or contain a fault in the caller.

| Status | Meaning |
| --- | --- |
| 0 | Success, result written if present |
| Positive | Numeric [C100 trap code](../runtime/README.md), for example 4 for T0004 |
| `C100_CALL_BAD_OUTPUT` (−1) | Null result pointer, function not invoked |
| `C100_CALL_NO_MEMORY` (−2) | Cannot allocate a fresh invocation |

On a nonzero status, the result remains untouched. No trap unwinds through
the caller. Each invocation owns a fresh runtime machine and releases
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
including a change from `usize` to `u64` on LP64. Body changes, reordered
same-type parameters and contract changes need caller review because
their type signatures can remain identical.

The driver compiles the adapters against the generated header, hides
private slots and runtime helpers with a linker export list, and compares
the shared object's ELF symbol table with the requested exports. It
publishes `c100.h` and `libc100.so` together by a single directory rename
that refuses an existing destination. Use a new directory for each build.
Clang, its linker and the installed runtime remain trusted. A successful
export check establishes neither the honesty of those tools nor the
correctness of the machine code. The separate [bootstrap host ABI](ffi.md)
is the limited facility for C100 tools to call trusted native services.

Run `python3 tools/test_interop.py` for a real C compiler and linker test,
including two optimization levels, stale signatures, concurrent calls,
guard recovery, policy checks and failed publication.
