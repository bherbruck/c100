# Tooling migration

[Addendum 002](../spec/C100-Addendum-002.md) defines the destination. The [Linux x86-64 installation](direct-dist.md) rebuilds its own compiler
and tools without a C compiler. The [source bootstrap](../README.md#first-installation-from-source)
can produce that same installation on a machine without C100.
Keep the reference driver for independent comparisons.

## Standalone toolchain

| Workflow | Implementation and limits |
| --- | --- |
| Validate an installation | [`ci --plan` and `ci`](direct-dist.md#validate-the-installed-toolchain) cover locked inputs, examples, trials, proof replay, both native levels and self-verification. |
| Rebuild an installation | The C100 compiler emits LLVM IR. A shell adapter invokes LLVM and GNU ld. `self-rebuild --verify` compares stage 2 and 3 IR, objects, executables and rebuilt tools. |
| Check, build, test and run | The C100 checker, VM and native emitter handle files and project entries. `test` runs the installed manifest. [`test --examples`](direct-dist.md#test-the-published-library-examples) checks references and executes published examples. Synchronous file and project builds support [executable reuse](build-cache.md#standalone-builds). [Supported profiles](direct-dist.md) differ by mode. |
| Diagnose and prove | `check --json` reports the first error. [Project proofs](acceptance.md) and [coverage](seed-certificates.md) use standalone checking. The [proof comparison](proof-inventory.md#example-coverage) requires each positive stage-zero decision on the measured examples. Unknown obligations and omitted formula graphs remain explicit. |
| Fuzz and replay | The [standalone VM](direct-dist.md#fuzz-and-enumerate-checked-functions) runs file and project campaigns, shrinks traps and replays cases in its own format. |
| Discover libraries | The C100 planner joins checked exports to installed examples for [status, search, describe, examples and capabilities](direct-dist.md#discover-the-installed-standard-library). |
| Inspect checked instructions | [`ir`](direct-dist.md#inspect-checked-instructions) prints the standalone VM program with module-relative spans, typed operands and guards. |
| Inspect source | [File queries](direct-dist.md#inspect-declarations-and-references) can check locks and return declaration and reference spans, concrete APIs, checked calls and task events using the MCP binding engine. The compact function list remains the default for a single file. |
| Resume async work | [Named servers](direct-dist.md#resume-a-task-from-another-client) retain a pending interpreter task across clients. [Watched servers](direct-dist.md#save-an-edit-while-a-task-runs) queue edits until the task releases its generation. Native sessions remain synchronous. |
| Upgrade a checkout | [Use an installed compiler and planner](direct-dist.md#build-a-clean-source-checkout-with-an-installed-compiler) to rebuild the standalone package with LLVM and GNU ld. |
| Edit a project | C100 handles formatting, documentation, [editor queries on unsaved entries](seed-editor.md#editing-a-project-entry), optional lock checks, watch, live reload and shared sessions. Check command-specific limits before switching a project. |
| Cross-compile | [ABI 2 transforms](freestanding.md#direct-stream-transforms) support x86-64 and AArch64 object builds. The separate execution oracle uses QEMU and a foreign caller. |
| Use platform services | C100 owns the [loopback API](seed-platform.md) with a separate TLS provider. Foreign C source explicitly requests a C compiler. Precompiled foreign objects can use the linker directly. |

The default switch requires the remaining language, diagnostics, proof,
runtime, tooling and packaging checks in [issue 6](https://github.com/bherbruck/c100/issues/6).
The [installed diagnostic tests](../tools/test_seed_diagnostics.py) also
run the generated semantic, async and extension cases from the hosted
test suites. They require the same outcome, source revision and first
error including its path and byte range. The comparison ignores wording
and subsequent diagnostics. The hosted suites retain their own checks
on the expected errors and the extension programs' execution results.

The [shared live test](../tools/test_live.py) applies the same 1,000
seeded edits to the hosted and installed interpreters. It compares
acceptance, source revision, error codes and byte ranges against fresh
checks, then tests the published handle after every edit. Successful
edits also run cold. The shorter state and rollback sequence runs with
native compilation in both installations. The hosted closure and
declaration tests run separately.

The [independent source comparison](../tools/test_seed_parity.py)
measures acceptance and primary errors. For generic instantiations it
compares the ordered JSON caller frames separately. Frame order, owning
file, byte range and wording must agree. The `callerFrames` counts cover
inputs with at least one caller and the total number of callers. The
underlying error can sort before, after or between those frames. The installed `check --json` reports up to eight caller frames
for a failing specialization in one file or an imported graph. These
include calls inside lifted lambdas. The raw stream's `--check` reports
only the underlying failure. The optional execution checks run synchronous
and async entries through both interpreters and fresh standalone builds
at O0 and O2. Each executable must match exit status and the exact
result or trap bytes, including spans. The `nativeO0` and `nativeO2`
sections count synchronous outcomes. In `async`, `debugResult` and
`debugTrap` count O0 runs and `nativeResult` and `nativeTrap` count O2.
Each count has its own regression check. The same explicitly identified
infinite loops are excluded at both levels.
Its totals change as the validation suite grows. A matching count alone
cannot establish equivalent traps, resource bounds or code generation.

### Reproduce the standalone check comparison

The [CI workflow](../.github/workflows/ci.yml) runs both comparisons in
`installed-parity` alongside the offline and runtime tests in
`installed-checks`. Each job starts from its own clean checkout, verifies
the bootstrap and builds a standalone archive. The parity job still runs
the imported corpus if the isolated corpus finds a difference. It
also uses its verified stages to run
`python3 tools/test_seed_parallel_native.py` while the other job
performs the offline audits. Once the archive comparison in the parity
job passes, a corpus failure cannot skip the worker tests.
A third job, `installed-rebuild`, independently builds and hashes the tar
archive for the command planner and self-rebuild tests. It runs the
rollback tests even if the command planner tests fail, then checks the
archive again on success. The `installed-native` check requires all three
jobs to succeed and all three tar archives to have the same SHA-256 digest.

Open a [validation run](https://github.com/bherbruck/c100/actions/workflows/ci.yml)
to see **Installed compiler parity** in the job summary. Each comparison
shows its step outcome and corpus digest alongside the archive digest.
The execution tables count matched results and matched traps separately.
Adapter requirements and excluded loops appear below each table. The
counts cover only the selected entry points. Consult the step log for
differences, a failed baseline check or an interrupted comparison.

With a freshly built bootstrap, unpacked standalone compiler, matching
LLVM `opt` and `llc`, and GNU `ld` on PATH, run

```sh
direct=build/c100-ir-linux-x86_64/bin
python3 tools/test_seed_parity.py --zero build/c100 --stream "$direct/c100-ir" \
    --cli "$direct/c100" --require-parity --compare-vm --compare-native --verify-llvm "$(command -v opt)" \
    --baseline docs/check-parity.json --report build/check-parity.json
python3 tools/test_seed_parity.py --imports --zero build/c100 --cli "$direct/c100" \
    --require-parity --compare-vm --compare-native --verify-llvm "$(command -v opt)" --baseline docs/import-parity.json --report build/import-parity.json
```

The isolated pass also emits and verifies library IR for ten generated
array parameter cases (2,049, 4,096, 4,097, 8,192, 8,193, 16,384, 16,385, 32,768, 32,769 and 65,536 cells)
and a public library of 2,049 pure slice accessors calling one later declaration.
A separate regression requires each generated input to occur exactly
once. Python literal discovery alone misses computed strings. The large
library tests binding and token positions across the 2,048 boundary
independently of how densely the compiler packs its own IR templates.

Both commands also compare the token streams of every entry file, even
when it fails checking. With an unavailable root, the scanner must return
the same ordered half-open byte spans as the bootstrap. On a lexical
failure it must return the first code and byte range without partial
output. The `tokens` counts distinguish successful scans, rejected scans
and total spans. Each imported variant counts its entry once.

The second command checks imported graphs. Its baseline keeps separate
counts for standard modules, examples, tests, benchmarks, tools,
compiler sources and literal graphs. More accepted
examples cannot offset a lost rejection in the literal corpus. The gate
also checks verified emissions, explicit adapters, interpreter and native
results, traps and revision mismatches. The corpus hash records the
specific inputs, so review changes to it even when counts are unchanged.

The import runner probes every installed
standard module and stages repository programs with local dependencies.
For instance, the mesh driver imports a sibling module and the rounding
tool imports `tools.ieee` from the source root. The runner then pairs
static module literals with each possible dependency from the same
Python test file. Some combinations are intentionally invalid or
incomplete. Each graph runs in a fresh directory. The test compares
acceptance, revision and the first error's code, file and byte range.
The second command compares LLVM emission for every accepted graph.
It verifies the standalone module with LLVM. For an `i32 main()` entry
it also compares both interpreters and the O0 and O2 executables. It checks exact outputs, statuses,
trap codes and byte ranges. Foreign programs must reject a missing
adapter. Only run these options on trusted sources. Omit the three
execution and verification flags for check-only operation. The
[report](import-parity.json) records the corpus digest, counts by source
group and the input origin of each check difference.

The [0.168 comparison](0.168.md#comparison-with-the-independent-bootstrap)
found no checker differences in 1,237 individual inputs and 1,743 graphs.
The separate `arrayCapacity` probes cover the [0.153 array parameter gap](0.153.md#array-parameter-capacity-gap).
At that release the installed compiler rejected 2,049 and 4,096 cells,
while the independent bootstrap accepted both.
These are finite regression corpora. The reports enumerate foreign
adapter requirements and unbounded loops separately from matching runs.

For the first command, the [recorded report](check-parity.json)
lists the remaining differences and the SHA-256 of each differing input. The corpus digest covers the concatenated
binary digests of the inputs in scan order. Compare digests before
comparing totals across versions. The scan includes import-free files under
`examples`, `tests`, `bench`, `tools` and `compiler`, then unique import-free module
literals from the Python validation sources. An identical literal
cannot double-count a file. Each group has its own acceptance and
rejection coverage gate. The two suites together cover every C100
source in those five directories. The gate also checks that every C100
file in the source distribution appears in a suite, including the
standard module probes. The compiler, bootstrap coordinator and tools
run as ordinary programs with their source stubs. This compares the
compiler's own tokens, bindings, emitted IR validity and stubbed entry
result. The [self-rebuild](self-rebuild.md) exercises actual compilation
through the installed platform adapter. Some literals are deliberately
unfinished or malformed. With the installed CLI, both suites require the same
primary message on lexical and syntax rejections.
The report counts exact primary messages by code under `primaryMessages`.
Each count has its own baseline. For matching codes and spans,
`messageDifferences` lists all other primary message pairs with their
input hashes. The baseline rejects new pairs, including changed wording on
previously recorded inputs. With the installed CLI, `--require-parity`
requires both primary and secondary difference lists to be present
and empty, even without a baseline. The comparison requires Python
assertions to be enabled in every mode.
For imported graphs the hash includes each
relative filename and its bytes. Qualified names come from bounded
identifier tokens, excluding comments and spaces. The original byte
range still covers the full expression or import clause.

The installed parity reports also compare secondary diagnostics in
order, including their position among generic caller frames, owning
file, code, message and byte span. The reports record matching counts
in `secondaryDiagnostics` and preserve both lists on a mismatch in
`secondaryDifferences`. The [termination cases](seed-assert.md#termination-diagnostics-and-concrete-overflow)
distinguish an unknown result from a replayed counterexample.

Repeated scalar `Option` expansion reaches the same 48-instance limit
on both paths. More than one tagged layer per call can exhaust the
[standalone storage limits](../compiler/README.md) sooner.
The [diagnostic suite](../tools/test_seed_diagnostics.py)
covers incomplete headers, bodies and imported files. It compares
whole JSON reports on the acceptance manifest. Broader comparisons
of wording and secondary diagnostics remain open.

With `--cli`, each accepted input also goes through
`index --bindings` in the installed compiler. The import comparison
does the same for every accepted graph with `--verify-llvm`. The job compares
revision, executor, target and runtime ABI with stage zero, then
compares complete rows for templates, named declarations, generic
specializations, call sites, parallel maps and task events.
The comparison checks the
hosted `firstUse.file` against the input path. It maps the root to
the CLI's null marker, project paths to names relative to the staged
root and standard paths to the corresponding installed modules. It compares all other API fields directly,
including the first-use byte span. Row order may differ. Duplicate rows
and per-instance type arguments count.

The comparison requires every hosted `symbols` row, including all
specialized declarations and repeated name uses. It normalizes the
root filename and reduces the standalone type display to the hosted
type category. Additional template declarations, arena names and
parameter uses in accuracy annotations are counted separately. The
report counts references to project and standard library definitions
separately. A change to either count is visible even when the total
number of symbol rows stays the same. The editor and MCP tests also
exercise name resolution across imports.

The LLVM check reads the independent compiler's checked root API and
selects synchronous `main` functions without parameters returning `i32`.
It resolves local and imported result aliases with the symbol index.
The same rule applies to imported graphs. A comment cannot supply an
entry point. CI requests LLVM from both backends for every accepted
input, including libraries, without a foreign adapter. It verifies the
standalone IR and checks for the process entry in executables and its
absence in libraries. The reports count library cases in `libraryLLVM` and
synchronous programs in `llvm`. Cases requiring an explicit C adapter count separately. The
bootstrap driver reports E0600 and the raw emitter reports E0700 for those
cases. Neither may publish partial output. CI enforces the recorded minimum
number of verified programs and fails on any new emission refusal outside
that adapter boundary. Emission checks do not execute library functions.
Async entries have a separate execution comparison below.

With `--compare-vm`, the job runs each verified main in the direct
interpreter. It compares the full signed decimal result or the trap
code and byte span with stage zero. Neither interpreter gets a foreign
adapter, host input or executable search path. The job treats a timeout
as a failure.

With `--compare-native`, each program that has a stage-zero execution
result is also built with `c100 build --print-result` at `--opt 0` and `--opt 2` using
the installed CLI and the same LLVM optimizer. No object cache or
foreign adapter is requested. The test runs each fresh executable with
empty standard input and an empty PATH. It compares the exit status,
standard output and standard error byte for byte, including full-width
results and trap spans. The baseline records separate minimum counts
for successful results and traps.

The same interpreter comparison also selects each distinct name
declared as a zero-argument async function returning `i32` or `u32`
in the checked root API of each accepted module or import graph.
This includes local and imported result aliases. For a graph it uses
the installed `emit-llvm --async` and `eval` commands with the same
project root as the reference run. The test runs each entry with an
empty input script and verifies the standalone LLVM IR. The native comparison requires the
same result or trap as stage zero. Counts in `async` are per entry.
The two intentionally endless entries in one digest-pinned module
receive IR verification only. An entry calling foreign code requires
an explicit adapter and must fail cleanly without one.

The recursive task in the [live tests](../tools/test_seed_live.py)
creates children until the engine runs out of storage. Its native test
sets a 256 MiB address space ceiling to bound stack reservations. All
three engines must report T0007 at the full declaration. They can reach
the limit at different task counts. The [interpreter test](../tools/test_seed_interpret.py)
separately checks the 4,096-task boundary.

Two synchronous inputs have explicit resource expectations tied to their exact
source digests. An intentionally endless loop runs only in the direct
VM, where it must hit the instruction limit at the loop condition.
Ordinary stage-zero runs have no instruction limit. The million-iteration
nested loop must return 1,000,001 in stage zero and exhaust direct VM
fuel at the inner increment with the default limit. The job then runs
the same input with [an explicit budget](direct-dist.md#evaluate-a-function)
of 100 million instructions and requires 1,000,001 in the VM. Only
that digest receives a second run. The report records the successful
comparison in `matchedResultWithExplicitFuel`. The
[native test](../tools/test_seed_native.py) also requires 1,000,001
at O0 and O2.

The installed command runs with an empty PATH. Its revision must match
the reference and its first code and byte range must match the direct
stream. CI requires zero differences, including previously recorded
exceptions. A separate [diagnostic suite](../tools/test_seed_diagnostics.py)
checks both installed commands on the compiler source, tools, examples,
manifest and replay inputs. It checks each standard module via an import
and verifies that an ordinary project file cannot shadow it. Execution,
storage, proof and service parity have independent release gates.

## Source-bootstrap distribution and development tools

| Task | Current implementation |
| --- | --- |
| Rebuild the direct compiler | [C100 compiler and stream adapter](self-rebuild.md), LLVM code generation and GNU ld |
| Build a scalar application without C | [C100 LLVM emitter](seed-native.md), LLVM `llc` and GNU `ld` in a separate [installed-toolchain job](../.github/installed-native.sh) |
| Validate a checkout | [C100 validation plan](ci.md), bounded command adapter and isolated source job |
| Build the development compiler | [C99 source bootstrap](../bootstrap/stage0.sh) via POSIX shell and host C compiler, then a [C100 incremental scheduler](rebuild.md). The [per-file Make build](../bench/bootstrap.md) remains available |
| Edit a C100 function | [Live, watch and shared sessions](live.md), including [automatic updates](live.md#watch-a-shared-session) in the development compiler. [Measured compiler edit](../bench/seed-results.md) and [language server repairs](../bench/tool-sessions.md) |
| Check, interpret, verify and emit LLVM | C99 development compiler with Clang for native builds. Native sessions can use the [optional LLVM library](llvm-live.md) and system linker |
| Check, [watch](live.md#watching-a-project-entry), [share](live.md#sharing-a-project-entry), build or run a [project entry](acceptance.md#checking-building-and-running-a-project-entry) | The C100 coordinator selects `main.c100` with optional entry locks. Stage zero interprets or produces native code using Clang |
| [Prove a project entry](acceptance.md#proving-the-project-entry) | C100 entry selection and lock planning with stage-zero symbolic verification and snapshot checks |
| Check all project test roots | The [C100 project coordinator](acceptance.md#checking-a-project-without-executing-tests) checks each root and its imports with the development compiler, including optional lock verification. No project code runs |
| Lock project dependencies | [Atomic test lock sets](lock.md#a-lock-directory-for-project-tests) use the shared C100 project inventory. [C100 writer](../tools/lock.c100) over resolved import buffers with a bounded C99 [comparison and publication adapter](lock.md). Stages 1–3 independently walk the graph to create and compare identical host locks |
| Cross-compile a freestanding object | [AArch64](freestanding.md) via Clang and LLD. Python and QEMU run the separate execution suite |
| Recompile the seed | [C100 coordinator](../compiler/build.c100), [C100 compiler](../compiler/README.md), C host services and Clang. Python independently verifies generated code and runs the acceptance suite |
| Check project formatting | The [C100 project coordinator](acceptance.md#checking-project-formatting) schedules distinct local files for read-only checking with the C100 formatter |
| Format a source | [C100 formatter](../tools/format.c100) in the checked interpreter with a bounded byte and token adapter |
| Run or inspect one file | `c100 test FILE` and `c100 status FILE` use the interpreter and index directly |
| Document a module or [project](acceptance.md#documenting-a-project-offline) | [C100 Markdown generator](../tools/doc.c100) using the compiler's checked declarations, errors and effects |
| Library discovery | [C100 query engine](../tools/discover.c100) over checked compiler metadata and resolved example references |
| Test library examples | [C100 example runner](acceptance.md#testing-published-library-examples) checks the published catalogue and runs each referenced example once with the stage-zero interpreter |
| Fuzz and replay a project | [Entry selection](verification.md#fuzzing-a-project-entry), [campaign planning and reduction order](../tools/fuzz.c100) in C100. The C99 host evaluates checked IR, stores the corpus and writes witnesses |
| Schedule exploration | [C100 coordinator](../tools/schedule.c100) using standard JSON support and the interpreter |
| Editor and agent protocols | [C100 MCP](mcp.md) and [LSP](editor.md) handlers with C99 host adapters. Both use the C100 discovery queries |
| Acceptance | [C100 runner](acceptance.md) checks one stage or all four with `c100 test --stage all`. The same runner executes [project tests](acceptance.md#testing-a-local-project-offline) offline with optional locks or [across native stages](acceptance.md#testing-a-project-across-compiler-stages) with Clang. [Scripted async tests](acceptance.md#scripted-async-project-tests) run in either mode. Python supplies independent checks |
| Build and check a clean release | [C100 release coordinator and archive reader](dist.md), the shell bootstrap, host C compiler, Clang and system linker |
| Package stages and sources | [C100 manifest generator and checker](manifest.md), [C100 tar writer](../tools/package.c100) and [C100 gzip writer](gzip.md) with bounded C99 adapters. Clang builds the compressor and freestanding [decoder](compress.md). `package --verify` compares the decoded archive with a fresh tar. Python independently verifies and smoke-tests the distribution |
| Check certificate coverage | The [module scan](certificate-coverage.md#check-a-module) and [project scan](acceptance.md#project-certificate-coverage) invoke the installed C100 constructor and replay kernel on independent proofs without writing artifacts |
| Replay an integer certificate | Separate [C100 constructor](../tools/derive.c100) and [kernel](../tools/cert.c100) over a [reconstructed typed goal](certificates.md), with optional [background construction and replay](live-certificates.md#in-memory-construction) in live sessions |
| Time incremental edits to [projects](bench.md#benchmarking-a-project-entry) and individual files | [C100 benchmark coordinator](bench.md) and a C99 clock and compiler adapter for the interpreter and both live native backends, including [async roots](../bench/async-patches.md) |
| Additional test harnesses and benchmark reports | Python standard library |

The source-bootstrap distribution runs these workflows without Make or
Python. The independent validation suite also uses Python and Make.
The C-hosted stages can check libraries without an entry point and resolve
[multi-file projects](../examples/project/main.c100). In those stages the
[task compiler](seed-async.md) emits C99 polling functions and links the
shared C scheduler. The development driver uses its C interpreter and
live engine. The standalone package implements its own interpreter and
live sessions in [the C100 compiler](../compiler/seed.c100). Its Linux
adapter supplies file descriptors, process control and local sockets.

The [source bootstrap CI job](../.github/workflows/ci.yml) starts from a clean checkout. Its restricted PATH contains a shell, the C toolchain and basic filesystem utilities. It supplies Clang separately by absolute path. It exercises cold and warm incremental builds, a [sanitized driver](rebuild.md), offline scalar fuzzing, builds all stages, checks the coordinator and every C100 source in `tools/` with stage 3, builds a [scanline filter](../examples/seed_library.c100) against the installed library, compares the formatter's output on its own source, runs all 26 cases and the locked project example against all four stages and checks discovery, saves and replays a schedule, and runs interpreted and cached native programs before testing LSP and MCP and writing both plain and compressed archives and checking the compressed copy. The same job runs `dist` twice to compare clean builds and test the extracted toolchain. The Linux job runs `make ci-compiler`, including the independent Python suite, self-hosted build and distribution checks. The sanitizer job runs `make sanitize` and the instrumented LLVM tests on a separate checkout. This lets the two suites run concurrently. Locally `make ci` runs both Make targets in sequence. The optional LLVM tests require the library path supplied separately in CI.

## Isolated source build

Run `sh .github/source-only.sh` from a trusted Linux x86-64 checkout
with Bubblewrap and unprivileged user namespaces available. This
[CI check](../.github/source-only.sh) uses the current **commit**.
Local edits and previous build outputs are excluded. The host needs
Git, tar, ldd and basic shell utilities to prepare the temporary tree.
The layout assumes the Debian or Ubuntu multiarch directories for GCC,
Clang, Linux headers and the C library. Set `C100_CLANG` to select Clang.

The build runs in private mount, process and network namespaces.
It gets source, header and library directories, GCC support programs,
Clang, the assembler and linker, a shell and five filesystem utilities.
The host executable directories stay outside the namespace. Neither
Make nor the Python interpreter is installed in the build environment.
The test fails if either is on the isolated command path.

This path builds stage zero, tests incremental reuse, builds and runs
the instrumented driver, checks bootstrap reproducibility, executes the
four-stage corpus and published examples, fuzzes and replays a midpoint
proof, and verifies a clean distribution twice. The separate host-side
test oracles continue to use Make and Python. The check exercises a
trusted source build. It provides no guarantee for untrusted builds
or for a different host compiler and library layout.

The [isolated toolchain job](../.github/source-only.sh) extracts the committed
source tree into a separate filesystem with no network access. It mounts
the C compiler, Clang, headers, libraries, linker and the small set of shell
utilities needed by the bootstrap. It checks that Make and Python are
unavailable, builds regular and instrumented compilers, compares the
self-hosted stages, runs acceptance, examples, fuzzing and proof replay,
and compares two distribution builds. The outer CI harness uses Git, tar
and Docker to prepare the environment. It imports an empty local image
with filesystem symlinks. No registry download is needed.
