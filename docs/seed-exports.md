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

## Direct LLVM exports

Use `--native --c-api` for Linux x86-64 **ABI 1**. Each public entry
takes scalar arguments and returns a scalar through the last pointer,
or has a `void` result and omits that pointer. This covers all integer
widths, `bool`, `f32` and `f64`. The header, symbols, statuses,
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

Selected record or view signatures require ABI 2 and are rejected by
the direct backend. Use the C11 path for those signatures. The direct
library profile excludes allocation, arenas, parallel maps, async tasks
and foreign imports throughout the graph. Unsupported declarations never
trigger a fallback. A private helper can still use a supported local
array, record, tagged value or closure.

### Standalone producer

The [standalone command](direct-dist.md#build-a-scalar-c-library)
builds and checks the complete ABI 1 directory in one step.

```sh
bin/c100 build examples/c-api/numbers.c100 --c-api --opt 2 -o build/numbers
```

Here the example comes from the full source checkout. The standalone
package guide includes a self-contained project example. The CLI exports
all public entry functions by default. Repeat `--export NAME` to select
a subset. Imported helpers remain private. File builds accept `--root DIR`
and `--locked PIN`. Directory builds select `main.c100` with `--project DIR`
and take a lock directory with `--locked PINS`. The standalone compiler
still requires concrete uses of all templates for C exports.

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
python3 tools/test_callbacks.py build/stage3
```

The tests compare generated headers across stages, link callers in both
directions, exercise concurrent traps and rollback, check callback
replacement and verify that a competing output directory remains intact.
