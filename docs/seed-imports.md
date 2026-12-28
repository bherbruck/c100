# Calling C from a self-hosted build

Use a private `#extern_c` prototype in the root module. Stages 1–3
check these declarations and emit the same C11 header as stage zero.
Only a native build with an explicitly selected, trusted C adapter
can make the calls.

```sh
build/stage3 check examples/c-imports/samples.c100 --json
build/stage3 c-header examples/c-imports/samples.c100 > build/imports.h
build/stage3 build examples/c-imports/samples.c100 \
  --c-imports examples/c-imports/adapter.c --opt 2 -o build/samples
build/samples
python3 tools/test_seed_imports.py
```

The [sample](../examples/c-imports/samples.c100) accepts a record, a
mutable byte view and a signed delta. The [adapter](../examples/c-imports/adapter.c)
defines `c100_import_adjust`, changes the borrowed bytes and returns
an updated record. The executable checks both results and exits with zero.

## What crosses the boundary

* Integer widths and signs are preserved. `usize` and `isize` use
  `size_t` and `ptrdiff_t`. Boolean values use `_Bool`. Stored floating
  words cross as `float` or `double`.
* A record must be a public nonempty root struct with at most 64
  scalar fields. C sees `c100_record_Name` and members named
  `field_name`. Field counts, types, offsets, alignment and total
  size are checked even if another header supplied the record.
  Transfers copy fields individually so padding stays outside C100.
* A view parameter becomes a pointer followed by a `size_t` length.
  The adapter receives a separate contiguous copy for each view,
  with a nonnull pointer even for an empty range. Shared views use
  const-qualified elements. Changes to mutable copies are transferred
  back on normal return. C must never retain, free or resize a borrowed
  pointer, or access it outside its length.
* The total storage limit for views in one call is 1,048,576 cells.
  A scalar costs one cell and each record field costs one cell.
  A failed allocation or an exceeded bound releases earlier buffers
  and traps with T0007 at the declaration.
* Results may be scalar, record or `void`. Raw pointers, owners, enums,
  nested data, function pointers and borrowed results cannot cross.
  The compiler accepts up to 64 imports, 64 distinct ABI records and
  32 parameters per prototype. ABI identifiers are at most 127 bytes.
  Ordinary seed limits on source programs and expression storage apply.

The compiler assumes all synchronous effects for every adapter call,
including allocation, blocking, foreign code and external writes.
This also applies when assigning the function to a callback. An import
cannot promise purity or termination, have contracts, use generic type
parameters or appear in an async build. The trusted compiler host
bridge and dependency lock modes cannot be combined with `--c-imports`.

## Native boundary

The C100 compiler checks effects and types, writes the header and emits
typed wrappers. The host compiles the C adapter separately against that
header and links the resulting object into the generated program. The
adapter never receives the private seed runtime header. A C signature
mismatch or link failure prevents publication. The build also rejects
output aliases of source and adapter files.

The C adapter executes with the program's privileges. Header checks
do not establish the safety of its implementation. Use only trusted
sources, compiler and installation. The profile targets Linux x86-64.

## Linking one additional C dependency

An adapter can call into a separately compiled object or shared library.
For example, build a provider with its own headers and feature macros, then
pass its path alongside `--c-imports`.

```sh
cc -c provider.c -o build/provider.o
build/stage3 build app.c100 --c-imports bridge.c --c-object build/provider.o -o build/app
python3 tools/test_c_object.py build/stage3
```

The host accepts a single trusted regular file with a little-endian
x86-64 ELF64 relocatable or shared-object header. It resolves the path
and passes it directly to the linker, regardless of its suffix. Output
aliases of the dependency are rejected. The linker checks sections,
relocations and symbol resolution. A shared library must also be available
to the dynamic loader at execution time.
