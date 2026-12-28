# Tooling migration

[Addendum 002](../spec/C100-Addendum-002.md) defines the destination. The released tools currently mix C100, C99 and Python.

| Task | Current implementation |
| --- | --- |
| Build the development compiler | [C99 source bootstrap](../bootstrap/stage0.sh) via POSIX shell and host C compiler, then a [C100 incremental scheduler](rebuild.md). The [per-file Make build](../bench/bootstrap.md) remains available |
| Edit a C100 function | [Live, watch and shared sessions](live.md) in the development compiler. [Measured compiler edit](../bench/seed-results.md) |
| Check, interpret, verify, fuzz and emit LLVM | C99 development compiler with Clang for native compilation and linking |
| Recompile the seed | [C100 coordinator](../compiler/build.c100), [C100 compiler](../compiler/README.md), C host services and Clang. Python independently verifies generated code and runs the acceptance suite |
| Format a source | [C100 formatter](../tools/format.c100) in the checked interpreter with a bounded byte and token adapter |
| Run or inspect one file | `c100 test FILE` and `c100 status FILE` use the interpreter and index directly |
| Document a module | [C100 Markdown generator](../tools/doc.c100) using the compiler's checked declarations, errors and effects |
| Library discovery | [C100 query engine](../tools/discover.c100) over checked compiler metadata and resolved example references |
| Schedule exploration | [C100 coordinator](../tools/schedule.c100) using standard JSON support and the interpreter |
| Editor and agent protocols | Python LSP and MCP servers delegate discovery to the same C100 queries as the CLI |
| Acceptance | [C100 runner](acceptance.md) for installed stages, checked independently by Python |
| Package stages and sources | [C100 tar writer](../tools/package.c100) and [bounded file adapter](../bootstrap/package.c). Python independently verifies the archive, compresses and smoke-tests it |
| Additional test harnesses and benchmark reports | Python standard library |

An installed compiler can already check, run, build, format, document and watch individual C100 programs without Make or Python. Rebuilding the development compiler, testing the toolchain and producing a distribution have separate dependencies. The self-hosted seed resolves [multi-file scalar projects](../examples/project/main.c100). It still requires stage zero for imports of the installed standard library.

The [source bootstrap CI job](../.github/workflows/ci.yml) starts from a clean checkout. Its restricted PATH contains a shell, the C toolchain and basic filesystem utilities. It supplies Clang separately by absolute path. It exercises cold and warm incremental builds, builds all stages, checks the coordinator, rebuild scheduler, formatter, acceptance runner, documentation generator, discovery queries and packager with stage 3, compares the formatter's output on its own source, runs all 26 cases against all four stages and checks discovery, saves and replays a schedule, and runs interpreted and cached native programs before creating a tar archive. The full CI job also exercises Make, Python and sanitizers.
