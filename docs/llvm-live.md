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
then forks an isolated worker for up to 128 object emissions. The worker parses
the generated IR, verifies the module and emits a position-independent
object at optimization level zero. It disposes of its context, module
and target machine before acknowledging each request. A worker crash
during a request or a broken channel rejects the edit. The next
compilation starts a new worker. A location-only edit needs no request.
The parent links a private shared object with the same
runtime and checks every selected entry before activating it. An async
slot includes both its constructor and poll function. The [active
generation](live.md#polling-an-async-root) stays pinned until tasks drain.
A failed load, generation or link rejects publication. There is no
automatic backend change. LLVM verification concerns IR structure.
C100's contracts and proof checks still run before code generation.

The driver sends only its own temporary file names over a private
sequenced socket. The worker drops inherited descriptors with Linux
`close_range` and exits on channel closure or parent death. If that
system call is unavailable, each child handles just one request.
Before receiving a request, the worker releases its private copies of
the active and candidate compiler arenas and the spare slab pool. It
needs only the IR file path sent over the socket. The live driver and
any proof worker retain their own copies. On glibc the worker also asks
the allocator to release unused heap pages at startup and after IR inputs
of at least 256 KiB. Driver-only RSS omits the cost of a live worker.

## Distinct edits with a retained worker

The [paired benchmark](../bench/llvm_edits.py) changes an integer
returned by the compiler's digit test and by the language server's
escape decoder. Every edit within a session produces a different
value. It counts only samples with one function rechecked and emitted,
all remaining bodies reused and the expected value returned through
the original handle. Run on Linux with a trusted absolute library path
and select an available logical CPU.

```sh
python3 bench/llvm_edits.py --before ../baseline/build/c100 --cpu 2 \
    --llvm-lib /lib/x86_64-linux-gnu/libLLVM-19.so --json build/edits.json
```

Using the 0.27 source files for both drivers, I ran two rounds with
the order reversed in the second. Each session started with a full
native build and a call, then five warmups and 150 measured edits.
The timer includes writing and replacing the file, reporting publication
and receiving the first correct answer. Each session crossed a worker
retirement. Cold times include process startup. These development
measurements used LLVM 19 on a shared machine under concurrent test load.

| Source | Driver | Edits | Cold ms | Answer p50 / p95 ms | Max sampled sum PSS KiB |
| --- | --- | ---: | ---: | ---: | ---: |
| compiler/seed.c100 | before | 300 | 2523.82 | 21.955 / 46.906 | 50,192 |
| compiler/seed.c100 | current | 300 | 1732.90 | 14.395 / 28.176 | 79,958 |
| tools/lsp.c100 | before | 300 | 395.35 | 15.904 / 17.541 | 19,465 |
| tools/lsp.c100 | current | 300 | 449.69 | 11.655 / 14.425 | 29,317 |

The final column is the largest sampled sum of proportional set sizes
for the idle driver and any worker, including samples on either side of
worker retirement. It omits transient peaks during compilation and
linking. The faster patch path uses more memory between edits. Each
changed body still requires IR parsing, code generation, linking and
loading. No object cache or JIT is involved.

## Memory and worker restart costs

To check the memory effect separately, I used the same 0.28 sources with
the 0.28 release and a development build that releases the inherited
arenas. Two rounds in opposite driver orders used LLVM 19 on CPU 2 and
384 distinct changes per session. No warmups were discarded.

```sh
python3 bench/llvm_edits.py --before ../baseline/build/c100 --cpu 2 \
    --llvm-lib /lib/x86_64-linux-gnu/libLLVM-19.so --rounds 2 --samples 384 \
    --warmup 0 --json build/restarts.json
```

| Source | Driver | Highest sampled PSS KiB | Regular ms | Retire ms | Restart ms |
| --- | --- | ---: | ---: | ---: | ---: |
| Compiler | 0.28 | 83,377 | 11.163 | 13.675 | 22.980 |
| Compiler | Development | 58,757 | 11.374 | 12.436 | 20.906 |
| Language server | 0.28 | 31,271 | 7.911 | 8.696 | 12.878 |
| Language server | Development | 26,111 | 8.124 | 8.877 | 12.360 |

Each timing column reports the median through the first correct call.
There were six worker retirements and six restarts per row. The remaining
756 edits count as regular. The driver and worker used less proportional
memory between edits. Regular edits were slightly slower in this run.
A fresh worker still has to initialize code generation and restart
samples can take about twice as long as regular edits. Concurrent work
on the host can affect these observations.

## Earlier measurements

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
linker failure, worker retirement and crash recovery, background proof gates, handle stability, trap locations, image retirement, compiler
edits and async patches. The [CI job](../.github/workflows/ci.yml) also
runs this suite with a sanitized driver.
