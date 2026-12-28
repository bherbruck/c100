# Bootstrap host ABI

For native applications, see [C imports](c-imports.md) and [C callers](c-api.md). This page describes the compiler bootstrap. Stage zero supports explicit native host profiles. It is intended for the seed compiler's trusted byte I/O, storage and process adapter.

```sh
make
build/c100 build compiler/seed.c100 --host bootstrap/host.c -o build/seed --opt 2
build/seed check tests/cases/zero.c100 --json
python3 tools/test_abi.py build/c100
```

An ordinary build compiles the C100 bodies of functions named `io_*`. Supplying `--host FILE.c` explicitly authorizes compiling and linking the specified C implementation. Treat it as trusted native code with the process's permissions. The interpreter and proof checker cannot certify its behavior. Host mode cannot be combined with shared-library output.

[Compressed packaging](gzip.md) uses its own profile in
[tools/gzip_host.c](../tools/gzip_host.c). The file adapter
implements six of the compiler's scalar signatures. It reports mode 1,
returns the input size for `io_read(-2)` and accepts scratch access
only in bank zero. It owns the file snapshot and publication. The C100 writer owns compression and checksums.
Run `package --gzip` only from a trusted installation. It builds and runs
the local writer and adapter before replacing the destination.

## Services and obligations

The [header](../runtime/host.h) defines the ABI. The runtime calls `void c100_host_init(int argc, char **argv)` once before C100 entry. The host can read the process arguments during this invocation of the executable. Argument strings belong to the process. C100 code never receives those pointers.

All bridge arguments and return values are signed 32-bit integers passed by value using the target's C calling convention. Each service must be a private, uncontracted root function of the specified name and arity. The C100 body is a stub replaced in native host builds. Every selected service conservatively permits allocation and external effects. Imported replacements, additional services, effect promises and function contracts on these stubs are rejected. No pointer, callback, aggregate or ownership transfer crosses this boundary.

| C100 signature | Behavior of the supplied adapter |
| --- | --- |
| `i32 io_mode()` | 0 for build, 1 for check, 2 for tokens, 3 for emit-c, 4 for lock |
| `i32 io_host()` | 1 when the seed was asked to link its host, otherwise 0 |
| `i32 io_load(i32 offset, i32 count)` | Loads one project input using path bytes in bank 9 and returns its starting byte offset, or a negative diagnostic number |
| `i32 io_lock(i32 action, i32 begin, i32 end)` | Starts, transfers bytes to or finishes the bounded [lock stream](lock.md) |
| `i32 io_async(i32 begin, i32 end)` | Compares the requested async entry with a source span, selects the task runtime and exposes validated input bytes |
| `i32 io_read(i32 offset)` | Returns one input byte as 0–255, or −1 at file boundaries and outside the loaded sources |
| `i32 io_get(i32 bank, i32 index)` | Reads a checked host-owned integer cell |
| `i32 io_set(i32 bank, i32 index, i32 value)` | Updates a checked cell and returns zero |
| `i32 io_write(i32 ch)` | Emits a byte to the active stream and returns zero |
| `i32 io_number(i32 value)` | Emits decimal digits to the active stream and returns zero |
| `i32 io_error(i32 code, i32 begin, i32 end)` | Reports a source rejection and exits with status 1 |
| `i32 io_finish()` | Finalizes output and returns a command status |

Stage zero checks the C100 signature before invoking Clang and includes the ABI header while compiling the supplied C file. An invalid C100 signature is a source rejection. An incompatible C definition or link failure is a tool failure. These checks cannot enforce the behavior of a dishonest host. The provided [adapter](../bootstrap/host.c) owns its buffers for the process lifetime and bounds its indexing. A private runtime trap leaves the host through the runtime's execution boundary. Host implementations must not unwind through C100, retain C100 addresses or invoke C100 callbacks.

For `io_lock`, action 0 returns zero when locking is disabled or starts
the stream with its configuration header and returns one. Once started,
the adapter rejects further imports. Action 1 transfers source bytes in
`[begin,end)`. Action 2 transfers one byte in `begin` with `end` set to zero.
Action 3 finishes and returns one on mismatch, zero otherwise. I/O errors
exit with status 2. Only `io_finish` publishes the completed lock.

For `io_async`, `(0,0)` tests whether an async entry was requested. A
nonempty span compares the name with the exact bytes in `[begin,end)`.
The C100 compiler resolves the declaration and checks its signature.
`(-1,-1)` marks the program as requiring the task runtime, even if the
selected entry is synchronous. `(-2,-2)` returns a script length in bytes
or selects standard input (−1) or a file supplied to the executable (−2).
`(-2,i)` reads a checked script byte. The compiler emits numeric byte
values. Host argument strings never become generated C source.

## Project source loading

The seed resolves dotted imports and writes a relative filename such as
`numbers/step.c100` into bank 9, one ASCII byte per cell. It passes the
first cell and byte count to `io_load`. The adapter validates the path and
opens each component relative to a project directory descriptor. It
rejects symlink traversal and requires a regular file. The project root
defaults to the directory of the root source and can be set with
`--root DIR`. An explicit root source still comes from the command line.

For `std/` paths the adapter resolves the installation from
`/proc/self/exe` and uses its parent above the binary directory.
The special offset −1 verifies that an explicitly named `std.*` root
matches the installed file at the path stored from cell zero. This
returns zero on success without loading a second copy. A conflicting
project file or a mismatched standard root gives −302.

Offset zero remains the start of the root source. Each successful load
appends bytes after an EOF separator, so all earlier offsets remain valid.
The diagnostic adapter translates absolute offsets to a filename and local
byte range. In JSON mode it hashes source contents with a separator after
each loaded file. A negative load result reports unavailable standard
modules (`-200`), invalid or unavailable paths (`-301`), or a repeated
physical file or source-count limit (`-303`). The compiler handles import
cycles and reuses previously resolved modules without reloading them.

The adapter provides thirteen banks of 288,000 signed 32-bit cells. Banks
0–8 retain their existing uses. The seed uses banks 10 and 11 for public
visibility and resolved type bindings. Bank 12 holds auxiliary compiler state. See the [seed profile](../compiler/README.md)
for size limits, supported declarations and a complete project example.

## Build coordinator

The exact `--host compiler/build_host.c` argument selects a separate service list for [the coordinator](../compiler/build.c100). It accepts `io_build_stage(from, to)`, `io_compare_stages(a, b)`, `io_verify_all()`, `io_verify_stage(kind, stage)` and `io_publish_stage(i)` with signed 32-bit values and status results. The host requires consecutive builds and a stage 2/3 executable comparison. Verification kinds 0 and 1 select seed and coordinator token dumps in stage order 0–3. With `--verify`, `io_verify_all()` returns 1 and requires kinds 2 and 3, generated seed C and Clang IR, in pairs for each of stages 1–3. Otherwise it returns 0. Only after every comparison succeeds can three consecutive publication requests install the batch. See [bootstrap checks](../compiler/README.md) for resource limits and the optional optimized IR comparison. This profile cannot access the seed source-loading services. Run `build/c100 bootstrap` only in a trusted checkout. It compiles and executes repository code with the current user's permissions.

## Layout and portability

The native host bridge runs on little-endian Linux x86-64. Scalar values occupy 64-bit cells with significant bits at the low end. The bridge reads the low 32 bits of each argument cell and zero-extends the returned bit pattern to a cell. Slot zero holds a private environment pointer and is omitted from C arguments. Internal views occupy an address and a count. In runtime ABI 2, a stored thin function occupies one 8-byte entry slot. A concrete capturing closure contains inline fields with natural alignment in capture order. The type identifies its implementation. The private environment argument is supplied only during invocation. Neither a slot nor a closure can serve as a C function pointer. A record stores its fields in declaration order, with no inter-field padding beyond each field's cell width.

The ABI suite checks a freestanding C layout probe and compiles the generated LLVM for [ledger](../examples/ledger.c100) to ELF objects for x86-64 and AArch64 Linux. It verifies the object machine identifiers, frame offsets and record strides. The AArch64 probe overrides the emitted target triple only for object generation. It does not link or execute a runtime on that target. Native host calls, invalid signatures and preservation of prior output on failure are tested on x86-64. The [freestanding byte input adapter](freestanding.md) uses its own explicit build mode and has a separate [QEMU execution suite](../tools/test_aarch64.py). General FFI, live function-handle export, foreign callbacks and cross-target execution remain outside this profile.
