# Standalone C100 compiler for Linux x86-64

This directory contains a statically linked compiler, the C100 sources
for the compiler and archive writer, the standard library sources,
a shell process and file adapter, a midpoint example and a locked
four-import example. The compiler reads standard input and emits
LLVM IR on standard output. Install LLVM llc and GNU ld to create
executables. The compiler itself uses no dynamic libraries.

## Compile a program from the extracted directory

Use a new writable directory for generated artifacts. With LLVM 19 and
GNU binutils 2.44 on Linux x86-64, the following prints `0`.

```sh
set -eu
mkdir -p build
bin/c100-ir --print-result < examples/midpoint.c100 > build/main.ll
llc -filetype=obj -O=2 -o build/main.o - < build/main.ll
ld -static -e _start --build-id=none --fatal-warnings -o build/main build/main.o
build/main
```

Omit `--print-result` to return the program result as an exit status.
Source rejections exit with status 1 and an error code and byte interval
on standard error. A program trap exits with 101. Check each command's
status before using its file. A failed command can leave an empty file.

The direct backend supports checked scalar programs, integer and floating-point
arithmetic, views and records containing arrays. Some language features still require the full
toolchain. Checking a standard module does not guarantee native lowering
of all its features. There is no C fallback, installed runtime object,
interpreter or editor service. Single-source and bundled modes use only
standard streams. Project modes accept explicit directory descriptors. The compiler accepts at most 2 MiB of input
and buffers up to 64 MiB of output. Use the trusted `--compiler` profile
only when compiling the included tool sources.

## Project input

Use Linux x86-64 with openat2 support (Linux 5.6 or later). Supply the
regular entry file on standard input, its project directory on descriptor
3 and the trusted installation root containing std/ on descriptor 4.
Use the extracted directory itself as that root. For a local-only project
an empty directory also works. These descriptors are
explicit inputs only in project modes. The linker remains a separate step.

From the extracted installation, check the shipped lock and compile the
example using `std.core`, `std.math`, `std.search` and `std.slice`. The
program exercises midpoint, clamp and binary search and prints `0`.

```sh
set -eu
mkdir -p build
bin/c100-ir --check-project-locked < examples/modules.c100 \
    3< examples 4< . 5< examples/modules.lock
bin/c100-ir --project-locked-print-result < examples/modules.c100 \
    3< examples 4< . 5< examples/modules.lock > build/modules.ll
llc -filetype=obj -O=2 -o build/modules.o - < build/modules.ll
ld -static -e _start --build-id=none --fatal-warnings -o build/modules build/modules.o
build/modules
```

To reproduce the lock without overwriting the shipped copy, run

```sh
bin/c100-ir --lock-project < examples/modules.c100 3< examples 4< . > build/modules.lock
cmp examples/modules.lock build/modules.lock
```

Use `--project` for an unlocked translation or `--project-print-result`
to request decimal output. The corresponding locked modes are
`--project-locked` and `--project-locked-print-result`. Use
`--check-project-locked` to verify the graph without emitting IR.
All three take a regular pin file positioned at its beginning on
descriptor 5. A mismatch gives E0304. The root body remains editable.
Create and store the pin separately from untrusted source. Keep the
source tree stable during the build.

The compiler derives relative filenames from module identifiers.
It refuses symlinks, project shadows of standard imports and repeated
file identities under different names. The directory roots may coincide
when working in the trusted installation itself. A standard module used
as the entry file must match its installed file identity. The limit is
1,024 files and 2 MiB combined, counting one separator byte per import
loaded. The pin is compared incrementally outside that bound. Diagnostics
index the root followed by first visits in depth-first order with these
separators. A runtime trap indexes the module that contains the trap.

## Build or reproduce this distribution

From a trusted full installation containing `build/stage3`, or from this
extracted directory containing `bin/c100-ir`, run

```sh
sh tools/package-ir.sh
sh tools/package-ir.sh --check
```

The first command atomically publishes `build/c100-ir-linux-x86_64.tar`.
The second rebuilds everything in a private directory and compares with
that archive. To check a downloaded, trusted archive, copy the original
into `build/` with this name and run only the second command. A difference
returns status 1. Neither a comparison nor a failed rebuild overwrites
the archive. Reproducing bytes requires the same compiler sources, LLVM,
linker and target. Comparison does not authenticate a download.

The shell selects the local direct compiler if present. Otherwise it
starts with the full installation's self-hosted stage 3. The compiler
translates `compiler/seed.c100`, then its output translates that source
again. Both generations must match in IR, object and executable bytes.
The second compiler checks every standard module against the staged
installation. An additional import of the complete catalog checks that
every module declares its expected name. Packaging requires the exact
list of standard sources in the adapter and rejects symlinked inputs.
The full distribution generates `examples/modules.lock`. A repack
requires the original pin to match. The compiler builds and runs both
examples, including the locked import graph, then compiles
`tools/package.c100` with its stream services. This C100 writer receives
an ordered list of names and length-prefixed bytes, validates the names,
and emits a deterministic ustar archive with zero timestamps. Its input
limit of 2 MiB includes the manifest, compiler, source files and framing.

The adapter requires a POSIX shell and Linux utilities `mkdir`, `mktemp`,
`cp`, `cmp`, `cat`, `wc`, `mv` with `-T`, and `rm`. Set `C100_LLC` and
`C100_LD` to executable paths to select the backend and linker. Keep
sources and tools stable throughout. No C frontend, stage zero, Make,
Python or external archiver runs during packaging. Extract the archive
with a separate tar reader. The full distribution remains unchanged.
