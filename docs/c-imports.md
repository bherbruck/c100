# Import C functions into a C100 executable

A private `#extern_c` prototype selects a synchronous C11 adapter on
Linux x86-64. Only an explicit native build links the named C file.
Use trusted code. A native adapter runs with the process's permissions.

```sh
src=examples/c-imports/samples.c100
build/c100 check "$src"
build/c100 c-header "$src" >build/imports.h
cc -std=c11 -include build/imports.h -fsyntax-only examples/c-imports/adapter.c
build/c100 build "$src" --c-imports examples/c-imports/adapter.c --opt 2 -o build/sample
build/sample
```

The [C100 program](../examples/c-imports/samples.c100) passes a record,
a mutable subrange and a signed delta to the [adapter](../examples/c-imports/adapter.c).

```c100
#extern_c Sample adjust(Sample s, slice_mut<u8> bytes, i16 delta);
```

The compiler includes the generated prototypes and a private adapter
before compiling the supplied file. An incompatible definition fails the
build. Callers can inspect the public declarations using `c-header`.
No path supplied by the C100 source can request an adapter. For the
other direction see [C callers](c-api.md).

## Trusted boundary

* The target C compiler owns calling convention details, including narrow
  integers, floating arguments and aggregate returns. The public name is
  `c100_import_adjust`. Each parameter uses its C scalar or record type.
  A view expands to a pointer and a `size_t` element count.
* Integer words map to the corresponding fixed-width C integer types.
  `usize` and `isize` map to `size_t` and `ptrdiff_t`. `bool`, `f32` and
  `f64` map to `_Bool`, `float` and `double`. A procedure can return `void`.
  Every C scalar result must have a valid representation of its declared
  type. The adapter must maintain the strict floating environment.
* Public root records of scalar fields use `c100_record_Name` and
  `field_name`. The header checks field count, exact field types, offsets,
  total size and alignment. The adapter copies fields individually so
  record padding never becomes C100 data.
* Views are borrowed for one synchronous call. Shared input expands to a
  pointer to const elements. A mutable view requires an exclusive loan.
  The bridge stages elements in private arrays and writes back only the
  mutable arrays on normal return. Each pointer expires at return, even for
  an empty view. The C function must honor bounds and constness. Never
  save, free or transfer these pointers, unwind through the bridge, or
  call back into C100.
* The total staging budget for views is 1,048,576 C100 cells. An exhausted
  budget or allocation fails with T0007 before the adapter runs. A later
  C100 trap cannot undo external actions performed by C.
* The prototype implies all synchronous foreign effects, including
  external writes, allocation, blocking, I/O, clock and random access.
  Effects propagate to callers. An import cannot assert purity, give
  itself a C100 proof contract, or be the program entry point.

Use at most 64 prototypes in the root module, 32 parameters per import,
64 public records of up to 64 scalar fields each, and 127 bytes per
ABI identifier. The compiler rejects pointers, callbacks, retained
loans, returning views and nested aggregates. This profile excludes
cooperative tasks, interpreter execution, live replacement, execution
during verification, build caching and freestanding targets.
See [the conformance cases](../tools/test_imports.py) for rejection
paths and preservation of previous output.

## Link a precompiled dependency

Use `--c-object PATH` once with `--c-imports ADAPTER.c` when a native
dependency needs a separate translation unit. For example, a provider
can set its own feature-test macros before including system headers.

```sh
cc -std=c11 -O2 -c provider.c -o build/provider.o
build/c100 build main.c100 --c-imports adapter.c --c-object build/provider.o -o build/program
```

Use a trusted Linux x86-64 relocatable object or shared library. The
driver checks the ELF header, resolves an absolute path, and gives the
linker one input. No C100 source can select the file. The generated
declarations cover the adapter boundary. The host developer must ensure
ABI compatibility between the adapter and its provider. Keep all input
paths and dependencies stable through linking. With a shared library
also provide the trusted library and its dependencies at execution time.
The distribution does not bundle them. A link failure leaves any
previous executable in place.
