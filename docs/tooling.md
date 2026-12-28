# Tooling migration

[Addendum 002](../spec/C100-Addendum-002.md) defines the destination. The released tools currently mix C100, C99 and Python.

| Task | Current implementation |
| --- | --- |
| Build the development compiler | [C99 source bootstrap](../bootstrap/stage0.sh) via POSIX shell and host C compiler, then a [C100 incremental scheduler](rebuild.md). The [per-file Make build](../bench/bootstrap.md) remains available |
| Edit a C100 function | [Live, watch and shared sessions](live.md), including [automatic updates](live.md#watch-a-shared-session) in the development compiler. [Measured compiler edit](../bench/seed-results.md) and [language server repairs](../bench/tool-sessions.md) |
| Check, interpret, verify, fuzz and emit LLVM | C99 development compiler with Clang for native builds. Native sessions can use the [optional LLVM library](llvm-live.md) and system linker |
| Lock project dependencies | [C100 writer](../tools/lock.c100) over resolved import buffers with a bounded C99 [comparison and publication adapter](lock.md). Stages 1–3 independently walk the graph to create and compare identical host locks |
| Cross-compile a freestanding object | [AArch64](freestanding.md) via Clang and LLD. Python and QEMU run the separate execution suite |
| Recompile the seed | [C100 coordinator](../compiler/build.c100), [C100 compiler](../compiler/README.md), C host services and Clang. Python independently verifies generated code and runs the acceptance suite |
| Format a source | [C100 formatter](../tools/format.c100) in the checked interpreter with a bounded byte and token adapter |
| Run or inspect one file | `c100 test FILE` and `c100 status FILE` use the interpreter and index directly |
| Document a module | [C100 Markdown generator](../tools/doc.c100) using the compiler's checked declarations, errors and effects |
| Library discovery | [C100 query engine](../tools/discover.c100) over checked compiler metadata and resolved example references |
| Schedule exploration | [C100 coordinator](../tools/schedule.c100) using standard JSON support and the interpreter |
| Editor and agent protocols | [C100 MCP](mcp.md) and [LSP](editor.md) handlers with C99 host adapters. Both use the C100 discovery queries |
| Acceptance | [C100 runner](acceptance.md) checks one stage or all four with `c100 test --stage all`. The same runner executes [project tests](acceptance.md#testing-a-local-project-offline) offline with optional locks or [across native stages](acceptance.md#testing-a-project-across-compiler-stages) with Clang. [Scripted async tests](acceptance.md#scripted-async-project-tests) run in either mode. Python supplies independent checks |
| Build and check a clean release | [C100 release coordinator and archive reader](dist.md), the shell bootstrap, host C compiler, Clang and system linker |
| Package stages and sources | [C100 manifest generator and checker](manifest.md), [C100 tar writer](../tools/package.c100) and [C100 gzip writer](gzip.md) with bounded C99 adapters. Clang builds the compressor and freestanding [decoder](compress.md). `package --verify` compares the decoded archive with a fresh tar. Python independently verifies and smoke-tests the distribution |
| Replay an integer certificate | Separate [C100 constructor](../tools/derive.c100) and [kernel](../tools/cert.c100) over a [reconstructed typed goal](certificates.md), with optional [background construction and replay](live-certificates.md#in-memory-construction) in live sessions |
| Time incremental edits | [C100 benchmark coordinator](bench.md) and a C99 clock and compiler adapter for the interpreter and both live native backends |
| Additional test harnesses and benchmark reports | Python standard library |

An installed compiler can already check, run, build, format, document and watch individual C100 programs without Make or Python. The same is true for LSP, MCP, bootstrap and packaging. The full independent validation suite still uses Make and Python. The self-hosted seed resolves [multi-file projects](../examples/project/main.c100). The self-hosted stages can check libraries without an entry point and import `std.base64`, `std.compress`, `std.core`, `std.csv`, `std.http`, `std.io`, `std.json`, `std.math`, `std.mem`, `std.position`, `std.search`, `std.slice`, `std.stream`, `std.text`, `std.url`, `std.utf8` and `std.ws`. The [self-hosted task compiler](seed-async.md) emits C99 polling functions and links the shared C scheduler. Stage zero still owns interpretation and live sessions.

The [source bootstrap CI job](../.github/workflows/ci.yml) starts from a clean checkout. Its restricted PATH contains a shell, the C toolchain and basic filesystem utilities. It supplies Clang separately by absolute path. It exercises cold and warm incremental builds, builds all stages, checks the coordinator and every C100 source in `tools/` with stage 3, builds a [scanline filter](../examples/seed_library.c100) against the installed library, compares the formatter's output on its own source, runs all 26 cases and the locked project example against all four stages and checks discovery, saves and replays a schedule, and runs interpreted and cached native programs before testing LSP and MCP and writing both plain and compressed archives and checking the compressed copy. The same job runs `dist` twice to compare clean builds and test the extracted toolchain. The full CI job also exercises Make, Python and sanitizers.
