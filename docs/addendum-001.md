# Addendum 001 implementation status

[Revision 2](../spec/C100-Addendum-001.md) applies to the stage-zero compiler. The bootstrap acceptance manifest stays unchanged. The [self-hosted profile](../compiler/README.md) now includes project imports, nominal enums, [nested structs](../examples/seed_nested.c100), fixed arrays, shared slices, mutable reborrows, [installed library imports](../examples/seed_library.c100), explicit effects, [tagged values](../examples/seed_tags.c100), [guarded byte operations](../std/io.c100), loop guards and bounded unsigned loop proofs. Names from proposed extensions can still be used as ordinary identifiers.

## Changes in this release

| Area | Previous behavior and resolution | Regression tests |
| --- | --- | --- |
| Calls | [Lowering](../bootstrap/ir.c) used an entry and environment for every function. The current ABI uses a single 8-byte entry for plain functions and captureless lambdas. Concrete closures carry only inline capture fields. | [ABI checks](../tools/test_abi.py), [interpreter and native example](../examples/callables.c100) |
| Effects | [Type checking](../bootstrap/check.c) now distinguishes declared, inferred and published effects. Direct calls can depend on the inferred body summary. Indirect calls use the slot bound. Unknown is conservative. | [Semantic tests](../tools/test_sema.py) |
| Live updates | [Live sessions](../bootstrap/live.c) check the target, runtime ABI, optimization, engine, effect schema, callable interface and closure identity and layout. A returned thin function uses a stable handle. A rejected edit keeps the prior generation. | [Reload and rollback](../tools/test_live.py) |
| Ownership | [Loan analysis](../bootstrap/ownership.c) already preserves roots and liveness at joins. [Lowering](../bootstrap/ir.c) routes normal exits through a shared arena unwind operation. Traps terminate the invocation. | [Driver tests](../tools/test_driver.py), [region example](../examples/regions.c100) |
| Library | [Resolution](../bootstrap/main.c) previously searched the project for every import. Installed modules now own the `std.*` namespace. [Parsing](../bootstrap/parse.c) accepts `slice` as a module qualifier while preserving slice types. | [Import tests](../tools/test_driver.py), [strict proofs](../tools/test_proof.py) |
| Discovery | The [index](../bootstrap/index.c) emits checked signatures, effects, contracts and call dependencies. [CLI, LSP and MCP](discovery.md) share this data and verified examples. | [Protocol tests](../tools/test_service.py), [C100 MCP tests](../tools/test_mcp.py) |

The [function body cache](live.md#publication-and-reuse) can replay eligible type checks on a live update. The checker still recomputes effects. Changes can invalidate a direct caller even if the callee keeps its published effect bound. Capture layout checks are conservative because the host retains only thin handles and scalar state. A change with ambiguous expression identity can require a restart.

## Extension gates

Stage zero 0.48 supports synchronous and cooperative async execution. The baseline
self-hosting corpus is unchanged. These additional tests run under `make test`.

| Slice | Implemented behavior | Tests |
| --- | --- | --- |
| A | Effect summary version 2 with intersecting `#effects`, `#noblock`, `#noalloc` and `#pure` bounds. Unknown cannot satisfy a restricted bound. Async and synchronous callable types are distinct. | [Type and effect cases](../tools/test_extension_sema.py) |
| §4.1 | Two-word `fn_ref` parameters can borrow local closures and thin bindings, with forwarding and contract checks. | [Callbacks and rejected escapes](../tools/test_borrowed.py) |
| B | Copyable [Option and Result values](semantics.md), exhaustive match and propagation through postconditions and cleanup. | [Flow checks](../tools/test_extension_flow.py) |
| C | [Explicit specialization](generics.md), recursion through identical instances, concrete type reuse and bounded expansion. | [Generics](../tools/test_generics.py) |
| D | Twenty [portable modules](../std/README.md), [bounded gzip decoding](compress.md), [UTF-16 positions](position.md), [Base64](base64.md), [URL components](url.md), [HTTP](http.md), [WebSocket](ws.md), [JSON](json.md), [CSV](csv.md), byte operations, UTF-8 validation, endian conversion, typed length-prefixed parsing, compiler-derived discovery and [freestanding objects](freestanding.md). | [Gzip](../tools/test_compress.py), [embedding](../tools/test_core.py), [memory](../tools/test_mem.py), [binary I/O](../tools/test_io.py), [discovery](../tools/test_service.py) |
| E | Cold constructors, explicit suspension, checked frames, live state and join consumption. | [Async semantics](../tools/test_async_sema.py) |
| F | FIFO execution, scoped children, explicit joins and pinned live generations. | [Differential and live tests](../tools/test_async.py) |
| G | [Async messages](stream.md) over scripts, standard input, files or [TCP input](tcp.md), cooperative cancellation, virtual timers, seed exploration, replay and shrinking. | [Hosted input](../tools/test_stdin.py), [schedule checks](../tools/test_schedule.py), [async metadata](../tools/test_async_metadata.py) |
| H | Native LLVM coroutines and interpreter parity on Linux x86-64. Freestanding and hosted linkage checks. | [Pending-task measurements](../bench/pending-results.md), [layout probes](../tools/test_abi.py) |

Stages 1–3 now implement a [cooperative subset](seed-async.md). The [self-hosting suite](../tools/test_seed_async.py) checks all six async examples and rejected escapes.

The [task profile](tasks.md) supports scripted streams, Linux standard input and an explicit regular file. A [bounded byte FIFO](channels.md) supports a single coordinator. [Cooperative yields and bounded backoff](tasks.md#yielding-and-planning-retries) use explicit scheduler calls.
General event adapters, parallel task migration, owner-carrying tagged
payloads, the wider hosted and protocol libraries and a general C callback
interface remain outside this release. The [AArch64 profile](freestanding.md)
runs freestanding code under QEMU on Linux. Hosted execution, async tasks
and native reload remain x86-64 features.

## Reproduce the checks

Run from the repository root on Linux x86-64 with Clang and Python available.

```sh
make clean
make -j4 CFLAGS='-O2 -g -Werror'
make test
make sanitize
make dist
```

The distribution step compares bootstrap stages and checks the extracted toolchain, including standard imports and API discovery.
