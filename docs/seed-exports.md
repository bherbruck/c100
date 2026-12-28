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
supplied with `--locked FILE`. Proof certificate gating is available
in stage zero only.

## Interface and failure behavior

The ABI versions, symbol encoding, status codes and callback registration
interface match the [hosted C API](c-api.md). Scalar calls use ABI 1.
ABI 2 adds public flat scalar records and borrowed scalar or record
views. A view passes as a pointer and element count. The generated
header checks C11 sizes, alignments, field types and offsets. Including
the header with `C100_CALLBACKS` enables typed borrowed and retained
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
* Clang builds the shared object with hidden internal helpers. Before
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
Generic templates still require a concrete use, even with a selection
list, and cannot be exported directly.

The seed backend emits C11 and uses the native thread stack. Give each
calling thread at least 8 MiB of available stack. The build treats
Clang frame warnings above 8,192 bytes as errors. Calls can reach 512
C100 frames. Each export also has 10,000,000 units of fuel, charged on
function entry and each executed loop iteration. Stage zero counts
checked instructions, so long finite computations can exhaust fuel at
different points. Exhaustion returns T0010. Depth overflow returns
T0011. Neither failure publishes changes.

## Verification

```sh
python3 tools/test_seed_exports.py
python3 tools/test_callbacks.py build/stage3
```

The tests compare generated headers across stages, link callers in both
directions, exercise concurrent traps and rollback, check callback
replacement and verify that a competing output directory remains intact.
