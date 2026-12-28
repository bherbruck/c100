# Addendum 001 implementation status

[Revision 2](../spec/C100-Addendum-001.md) applies to the synchronous stage-zero compiler. The bootstrap acceptance manifest and the [self-hosted profile](../compiler/README.md) stay unchanged. Names from proposed extensions can still be used as ordinary identifiers.

## Changes in this release

| Area | Previous behavior and resolution | Regression tests |
| --- | --- | --- |
| Calls | [Lowering](../bootstrap/ir.c) used an entry and environment for every function. ABI 2 uses a single 8-byte entry for plain functions and captureless lambdas. Concrete closures carry only inline capture fields. | [ABI checks](../tools/test_abi.py), [interpreter and native example](../examples/callables.c100) |
| Effects | [Type checking](../bootstrap/check.c) now distinguishes declared, inferred and published effects. Direct calls can depend on the inferred body summary. Indirect calls use the slot bound. Unknown is conservative. | [Semantic tests](../tools/test_sema.py) |
| Live updates | [Live sessions](../bootstrap/live.c) check the target, runtime ABI, optimization, engine, effect schema, callable interface and closure identity and layout. A returned thin function uses a stable handle. A rejected edit keeps the prior generation. | [Reload and rollback](../tools/test_live.py) |
| Ownership | [Loan analysis](../bootstrap/ownership.c) already preserves roots and liveness at joins. [Lowering](../bootstrap/ir.c) routes normal exits through a shared arena unwind operation. Traps terminate the invocation. | [Driver tests](../tools/test_driver.py), [region example](../examples/regions.c100) |
| Library | [Resolution](../bootstrap/main.c) previously searched the project for every import. Installed modules now own the `std.*` namespace. [Parsing](../bootstrap/parse.c) accepts `slice` as a module qualifier while preserving slice types. | [Import tests](../tools/test_driver.py), [strict proofs](../tools/test_proof.py) |
| Discovery | The [index](../bootstrap/index.c) emits checked signatures, effects, contracts and call dependencies. [CLI, LSP and MCP](discovery.md) share this data and verified examples. | [Protocol tests](../tools/test_service.py) |

All declarations still receive semantic analysis on each live update. Changes can invalidate a direct caller even if the callee keeps its published effect bound. Capture layout checks are conservative because the host retains only thin handles and scalar state. A change with ambiguous expression identity can require a restart.

## Extension gates

The synchronous part of slice A is available, including rejection of allocating callbacks in a `#noalloc` slot. The effect vocabulary currently covers allocation and external effects. Borrowed callback erasure, `#noblock`, `#effects` and async signatures remain proposals.

Slices B and C defer typed errors, exhaustive matching, propagation and generic functions. The four [portable modules](../std/README.md) and public index provide part of D. Its typed length parser awaits B. There is no separate freestanding runtime. Slices E through H defer suspension, structured tasks, cancellation, async replay and additional execution targets. The AArch64 test compiles objects only.

## Reproduce the checks

Run from the repository root on Linux x86-64 with Clang and Python available.

```sh
make clean
make -j4 CFLAGS='-O2 -g -Werror'
make test
make dist
```

The distribution step compares bootstrap stages and checks the extracted toolchain, including standard imports and API discovery.
