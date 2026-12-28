# Stage zero

Run `sh bootstrap/stage0.sh` or `make` at the repository root. The build compiles the C99 core and a Linux host adapter. The resulting `build/c100` uses no solver, LLVM library or third-party package. Native builds launch Clang by argument vector and link the matching private runtime object. Native live sessions can opt into the [LLVM shared library](../docs/llvm-live.md) and system linker.

## Command reference

The `check`, `run` and `build` commands accept [`--require-cert FUNCTION ARTIFACT`](../docs/build-certificates.md), including cached builds.
The `live`, `watch` and `serve` commands accept [`--require-cert FUNCTION ARTIFACT`](../docs/live-certificates.md).

| Command after `build/c100` | Purpose |
| --- | --- |
| `rebuild` | [Incrementally rebuild stage zero](../docs/rebuild.md) from the source root |
| `dist [--check]` | [Build a clean distribution](../docs/dist.md), verify, extract, test and reproduce it before publication or byte comparison |
| `package --manifest` or `package --check-manifest` | [Generate or check the release file list](../docs/manifest.md) without building the stages |
| `package [--gzip]` | Write a deterministic tar with all four stages and sources. [Compression](../docs/gzip.md) requires a trusted installation and Clang |
| `bootstrap` | Build stages 1–3 from a trusted checkout and compare the last two executables |
| `check FILE [--json]` | Check a library or executable including mandatory proofs |
| `build FILE -o PATH [--opt 0\|2]` | Emit textual LLVM IR, compile and link. Default optimization is 0 |
| `build FILE --cache DIR -o PATH` | Reuse [checked native build results](../docs/build-cache.md) in a trusted local directory |
| `build FILE --freestanding -o PATH` | Produce a [relocatable core object](../docs/freestanding.md) with caller-provided storage |
| `run FILE --async FUNCTION --input-file PATH` | Read one [regular file](../docs/stream.md). For `build`, omit PATH and pass it to the binary |
| `run FILE --async FUNCTION --stdin` | Use standard input for [hosted reads](../docs/tasks.md#hosted-standard-input). On `build` the executable reads at run time |
| `run FILE --async FUNCTION [--input-hex HEX] [--trace]` | Drive a cooperative task. Native `build` also accepts the entry and script options |
| `schedule FILE FUNCTION [--seed N] [--runs N] [--save PATH]` | [Explore or replay a bounded schedule](../docs/tasks.md) |
| `run FILE` | Execute the root `i32 main()` in the checked interpreter |
| `eval FILE FUNCTION [ARGS...]` | Call a scalar function with decimal or boolean arguments and print its result |
| `tokens FILE` | Print half-open byte ranges of nontrivia tokens |
| `ir FILE` and `llvm FILE` | Dump checked instructions or textual LLVM IR to stdout |
| `index FILE` | Return declarations, resolved uses, type names, signatures and effects as JSON |
| `prove FILE [--strict] [--timeout MS] [--exhaustive FUNCTION] [--json]` | Check safety and contract obligations |
| `prove FILE --certify FUNCTION -o ARTIFACT [--proof-cache DIR] [--strict] [--json]` | Issue checked [integer evidence](../docs/certificates.md) |
| `replay-proof FILE FUNCTION ARTIFACT [--json]` | Check supplied evidence against the selected typed function |
| `bench FILE --replace FROM TO [--samples N] [--warmup N] --call FUNCTION [ARGS...]` | [Time incremental edits](../docs/bench.md) through the first interpreted result |
| `fuzz FILE FUNCTION [--seed N] [--runs N] [--fuel N] [--save PATH] [--from PATH]` | Exercise a pure scalar function, report and shrink a failing input |
| `replay FILE PATH` | Reproduce a saved witness against matching source |
| `watch FILE [--native [--llvm-lib ABS_PATH]] [--call FUNCTION ARGS... \| --step FUNCTION]` | [Check and optionally call on save](../docs/live.md) |
| `serve FILE --session NAME [--native [--llvm-lib ABS_PATH]]` | Start a [shared live process](../docs/live.md#sharing-a-warm-compiler) |
| `client NAME COMMAND [ARGS...]` | Send one request to a named session |
| `live FILE [--native [--llvm-lib ABS_PATH]]` | Start a versioned line-oriented session |
| `test [FILE \| --lint \| --stage 0\|1\|2\|3\|all]` | Run the [C100 acceptance suite](../docs/acceptance.md), lint its manifest or execute one file |
| `fmt FILE` | Run the [C100 formatter](../tools/format.c100) with tokenized braces. Writes to stdout |
| `fmt FILE --check` | Compare a regular file with the formatter output without rewriting it |
| `fmt --project DIR --check [--locked LOCKDIR]` | [Check reachable project files](../docs/acceptance.md#checking-project-formatting) once per physical source |
| `doc FILE` | Run the [C100 Markdown generator](../tools/doc.c100) on checked declarations |
| `doc --project DIR [--locked LOCKDIR]` | [Document public functions](../docs/acceptance.md#documenting-a-project-offline) from test roots and their local dependencies in one Markdown document |
| `status [FILE]` | Report target and ABI information or the current source index |
| `search TEXT`, `describe ID`, `examples ID`, `capabilities` | [Discover installed public APIs](../docs/discovery.md) with optional `--target TRIPLE` and `--json` |
| `lsp` and `mcp [ROOT]` | Start the [C100 language server](../docs/editor.md) or [C100 agent service](../docs/mcp.md) over stdio |

Imports map `a.b` to `a/b.c100` under the root file's directory. Use `--root DIR` with check, build, run, prove, index, watch or live to set a different import root. Each module has one source. Imports that resolve outside that directory, name mismatches, cycles and duplicate qualifiers are rejected. Access public imports using the final module component.

The toolchain resolves `std.*` separately in `../std` relative to the stage-zero executable. Project files cannot replace those modules. The final component in `std.slice` can qualify calls such as `slice.is_empty(bytes)`. The type spelling `slice<u8>` is unchanged.

Use `--host bootstrap/host.c` with build only for the [trusted self-hosting profile](../docs/ffi.md). Use `--shared` to produce a native live image with the private slot ABI. The two options are exclusive. Standalone executable builds require a root `main`.

Successful commands exit 0. Source errors exit 1. Invalid invocations, file and tool errors exit 2. Run propagates the low byte of the program result. A [trap](../runtime/README.md) exits 101 with a code on stderr. Evaluation prints the full scalar and exits 0. Fuzz and replay have [additional outcomes](../docs/verification.md).

## Module documentation

`build/c100 doc examples/generics.c100` checks the module and writes Markdown to stdout. The installed C100 renderer attaches adjacent line comments, preserves the declared signatures and reports declared type parameters, typed error alternatives and inferred effects. Each template appears once in source order. Async functions distinguish creation effects from poll effects. The [adapter](document.c) uses the [index](index.c) effect and error formatting routines and the checked module's spans. Only the tool runs in the interpreter. A rejected input produces JSON diagnostics instead of a partial document. Output is limited to 64 MiB.

## Formatting

The compiler runs the installed C100 formatter in its interpreter. The user file is input data. The [adapter](format.c) supplies source bytes, lexer brace positions and a private output buffer. Braces in comments never affect indentation. Each level uses four spaces. Output uses LF, trims line-end whitespace and goes to stdout only after success. The tool limits indentation to 512 levels, generated output to 64 MiB and execution to four billion VM instructions. It requires no Clang or Python and never writes the input file. The Python implementation remains an independent regression oracle.

## Pipeline

1. [Source storage](source.c) owns immutable file bytes, half-open spans, deterministic diagnostics and the snapshot arena. [Parsing](parse.c) validates tokens and builds bounded declaration trees. The driver loads imports before checking.
2. [Resolution and typing](check.c) collect signatures, evaluate checked constants, resolve names, check contracts and propagate effects. [Resource analysis](ownership.c) computes backward loan liveness and forward ownership on control-flow edges.
3. [Verification](proof.c) and [bounded linear reasoning](linear.c) discharge mandatory claims before lowering. Optional reports include the path, source and enforcement decision.
4. [Lowering](ir.c) preserves left-to-right evaluation in typed frame slots. Arguments, operands, return values and entry snapshots occupy separate cells. An assignment computes its place before its right-hand side. Branches implement short-circuit operators. Every normal exit crossing an arena releases its allocations. Checked numerical instructions encode width and signedness.
5. The [interpreter](interp.c) executes those instructions with a fuel budget. The [LLVM emitter](llvm.c) produces explicit branches, overflow intrinsics and guarded division. [Native publication](native.c) uses a private directory beside the destination and renames the executable only after a successful link. A failed build preserves an existing executable.

This implementation uses frame offsets for mutable storage and LLVM SSA temporaries for scalar operations. It does not build a separate optimizing SSA graph. Async calls use the [cooperative executor](../docs/tasks.md). The persistent query database is future work. On Linux the private host adapter uses POSIX process and file interfaces and `/proc/self/exe`.

Input files are bounded to 16 MiB, one million tokens, parser descent of 128, and a constructed tree height of 512. Additional [checker limits](../docs/semantics.md) and [runtime limits](../runtime/README.md) apply. Resource exhaustion at the host level can stop compilation.
