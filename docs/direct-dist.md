# Standalone C100 compiler for Linux x86-64

This directory contains a statically linked compiler, the C100 sources
for the compiler and archive writer, a shell process and file adapter,
and a midpoint example. The compiler reads standard input and emits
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

The direct backend supports checked scalar programs, fixed scalar arrays,
views and simple records. Some language features still require the full
toolchain. There is no C fallback, bundled standard library, runtime
object, interpreter or editor service. The executable sees only its
input and output streams. The compiler accepts at most 2 MiB of input
and buffers up to 64 MiB of output. Use the trusted `--compiler` profile
only when compiling the included tool sources.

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
The second compiler builds and runs the midpoint example and builds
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
