# Native edits with a shared LLVM library

On Linux x86-64, `live`, `watch` and `serve` can keep LLVM loaded for
the life of a native session. The default backend remains Clang. Neither
checking nor bootstrapping stage zero requires an LLVM shared library.

Use the absolute path of a **trusted system library**. Loading it executes
native code with the same privileges as the compiler. The adapter accepts
LLVM 17–20 with the required C API and x86 target. Tests on this host used
LLVM 17 and 19. The system linker `ld` must be on PATH. For example, on a
system with Debian's LLVM 19 package, run the following commands.

```sh
lib=/usr/lib/x86_64-linux-gnu/libLLVM.so.19.1
build/c100 watch compiler/seed.c100 --native --llvm-lib "$lib" --call digit 48
```

Set both options before the watch action. The first line reports
`"native_backend":"llvm"`. A session continues to use the loaded library
even if the file is replaced. Stop and restart it to change LLVM versions.
Ordinary builds and the self-hosted compiler keep their existing backends.

## What changes during publication

[The loader](../bootstrap/patch.c) still selects changed synchronous
functions and puts references to unchanged functions through slots.
The [adapter](../bootstrap/llvm_object.c) initializes the target once,
then forks a short-lived child for each compilation. The child parses
the generated IR, verifies the module and emits a position-independent
object at optimization level zero. Its LLVM context and module live
until that child exits. This isolates code generation failures from the
active snapshot. The parent links a private shared object with the same
runtime and checks every selected entry before activating it. Async
sessions still replace a complete image after active tasks drain.
A failed load, generation or link rejects publication. There is no
automatic backend change. LLVM verification concerns IR structure.
C100's contracts and proof checks still run before code generation.

## Measurements

On this Linux machine with LLVM 19, both backends ran 50 generated edits
and 30 edits of the compiler. Each cell shows median / p95 milliseconds to the first
correct result. The compiler edit includes the save, while the generated
workload starts immediately after writing the file.

| Workload | Clang | LLVM library and ld |
| --- | ---: | ---: |
| Compiler lexer through watch | [66.358 / 77.730](../bench/seed-results.md) | [15.794 / 20.158](../bench/seed-llvm.md) |
| 10,000 generated functions through live | [83.124 / 107.742](../bench/patch-results.md) | [37.590 / 45.359](../bench/patch-llvm.md) |

Both native paths emitted one function per edit. At 10,000 functions the
library path increased peak driver memory from 81,616 to 107,312 KiB.
The cold sample also took longer, 2,013 ms versus 1,878 ms. Peaks exclude
child processes. The trials were run sequentially on a shared host. They
include system load, compiler startup for the Clang path, object emission,
linking, loading and execution. Results on other machines will vary.
See the linked reports for the command lines and checks.

Run `python3 tools/test_llvm.py build/c100 "$lib"` to test loader errors,
linker failure, handle stability, trap locations, image retirement, compiler
edits and async fallback. The [CI job](../.github/workflows/ci.yml) also
runs this suite with a sanitized driver.
