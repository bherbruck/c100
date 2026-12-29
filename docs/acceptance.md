# The C100 acceptance runner

The [runner](../tools/accept.c100) executes inside the stage-zero interpreter. It reads the installed [manifest](../tests/manifest.json), checks the compiler's JSON diagnostics and tests native programs at both optimization levels. It needs no Python or Make. Clang is required for native execution.

```sh
sh bootstrap/stage0.sh
build/c100 test --lint
build/c100 test
build/c100 bootstrap
build/c100 test --stage all
build/c100 test --stage 3
```

Use `test FILE` to run the entry function of one file directly in the interpreter. Its exit code is the program result. With no file, the development driver runs the installed corpus using stage zero, including when launched from another directory. The [standalone package](#run-the-corpus-with-the-standalone-installation) runs its own copy of the suite directly. `--stage N` chooses which binary checks and compiles each case. The runner itself stays on stage zero. `--lint` validates the corpus without launching a compiler. The [Python acceptance harness](../tools/test.py) remains an independent check in the full suite.

## Testing published library examples

```sh
PATH='' build/c100 test --examples
# From the standalone installation
PATH='' bin/c100 test --examples
```

The [standalone planner and VM](direct-dist.md#test-the-published-library-examples)
run the same installed examples without an external compiler.
The [differential suite](../tools/test_examples.py) also checks missing
coverage, traps, full-width results, stale dependencies and execution limits.

The [C100 discovery tool](../tools/discover.c100) checks the host
catalogue of the installed library. Every published function must have
at least one reference in a runnable [example](discovery.md#library-records).
It reports missing functions before starting any example. It runs each
selected source once in bytewise path order, even if multiple functions
refer to that example. It ignores local project files. Ordinary
discovery, editor and MCP queries never execute samples.

The [host adapter](../bootstrap/discovery.c) rechecks each selected
source and compares the source text and revision with its catalogue
record. Use a trusted installation and keep it stable throughout the
command. Each example gets a fresh interpreter. Synchronous examples
enter `i32 main()`. Async examples enter `async i32 example()` with
the FIFO scheduler, virtual time and an empty input script. Each run
has a ten-million-instruction budget and at most 10,000 async polls.

The full signed result must be zero. The command continues after a
nonzero return or program trap and exits 1 for any such failure or
missing coverage. Invalid installations, changes detected during the
run and exhausted budgets cause exit 2. A passing example demonstrates
execution of that source. A reference can be on an untaken branch.
The command does not establish path coverage or native-code equivalence.

## Checking, building and running a project entry

Use `check --project DIR --entry` to check `DIR/main.c100` without
executing it. Use `run --project DIR` to interpret the same entry or
`build --project DIR -o OUT` to publish a native executable. Stage zero
runs the installed [C100 planner](../tools/accept.c100) to select one
entry. It resolves local imports relative to `DIR` and `std.*` from the
installed library. Only the entry and its imports need to compile.
A project can have no tests, unrelated modules or a broken test suite.
No directory search for hooks, manifest, build script or fallback entry
takes place.

```sh
PATH='' build/c100 run --project examples/project --print-result
PATH='' build/c100 lock --project examples/project --entry -o build/demo-pins
PATH='' build/c100 lock --project examples/project --entry --verify build/demo-pins
PATH='' build/c100 check --project examples/project --entry --locked build/demo-pins --json
PATH='' build/c100 run --project examples/project --locked build/demo-pins
build/c100 build --project examples/project -o build/demo --opt 2 --locked build/demo-pins
build/demo
```

The first command prints `0`. The entry must be a regular file with a
synchronous executable `main` accepted by the ordinary driver. Project and
lock directories and the entry and lock files reject final symlinks.
All three commands accept an optional [entry lock directory](lock.md#locking-a-project-entry).
All mandatory frontend and proof checks apply before execution or lowering.
Use the single-file commands for named async entries or freestanding
targets. Without `--entry`, project checking still starts at `DIR/tests/`,
as do the test, format, documentation and coverage commands.

Successful `check --project DIR --entry` is silent by default. Add
`--json` for the ordinary per-file revision, diagnostics and any replay
results. The command needs neither Clang nor a test directory. It checks
the executable signature even if nothing calls `main`. See
[entry certificate requirements](#entry-certificate-requirements)
to require specific evidence before checking succeeds.

The interpreter needs no other program. Like `run FILE`, it exits with
the low byte of the program result. `--print-result` prints the full result
and returns zero on normal completion. A trap reports its code and byte
span and exits 101. Source errors and dependency mismatches exit 1.
Usage, unsafe paths, changed inputs and tool failures exit 2.

Native builds require Clang and the installed runtime. Use `--opt 0`
(the default) or `--opt 2`. The driver stages the executable in the
output parent, then rechecks the entry, reachable source bytes, optional
lock and destination before renaming. Choose an absent output or a
replaceable regular file outside the supplied lock directory. Symlinks,
aliases of source and lock inputs, and paths that would shadow an imported
standard module are rejected. Keep the toolchain and directories trusted
and stable. The final checks detect observed changes and cannot exclude a
write between the last check and the rename.

Use [project fuzz and replay](verification.md#fuzzing-a-project-entry)
to exercise a named pure function under the same entry checks, lock and
certificate requirements.

For repeated edits, [watch the project entry](live.md#watching-a-project-entry).
The watcher preserves the last successful revision when a replacement
fails checking, lock verification or certificate replay.

## Entry certificate requirements

Use the [same replay requirements](build-certificates.md) with project
entry checking, running and building. Repeat
`--require-cert FUNCTION[@RULE] ARTIFACT` for up to 16 distinct functions
in `main.c100`. Pinning `@RULE` requires an exact rule version. An unpinned
request accepts any compatible rule supported by the checker.

The following example creates an application from the shipped
[midpoint example](../examples/midpoint.c100) in a fresh directory.

```sh
mkdir build/quotient
cp examples/midpoint.c100 build/quotient/main.c100
app=build/quotient
pins=build/quotient-pins
proof=build/quotient.cert
claim=midpoint@ordered-quotient-v1
PATH='' build/c100 lock --project "$app" --entry -o "$pins"
PATH='' build/c100 prove "$app/main.c100" --root "$app" --certify midpoint -o "$proof"
PATH='' build/c100 check --project "$app" --entry --json --locked "$pins" --require-cert "$claim" "$proof"
PATH='' build/c100 run --project "$app" --locked "$pins" --require-cert "$claim" "$proof"
build/c100 build --project "$app" --locked "$pins" --require-cert "$claim" "$proof" -o build/demo
```

The lock pins imports. A change in an entry function can still invalidate
its certificate. After source, lock and mandatory proof checks, the driver
replays requests in command-line order before lowering. A rejected claim
reports E0700 and exits 1. An unavailable artifact or checker reports
E0700 and exits 2. A multi-request JSON report records earlier successes
and marks later unattempted requests as `skipped`. Each successful replay
covers only the specified typed function and the obligations of its rule.
The report makes no whole-program or native-code claim.

Keep artifacts separate from the executable. The driver checks for hard
link aliases as well as matching paths. It retains the artifact and checker
bytes used for successful replay and compares them again before execution
or returning a successful report and before publishing a native build.
An observed change blocks publication. The checks have the same trusted
filesystem and stable-directory assumptions as the source checks above.

## Checking a project without executing tests

Use `c100 check --project DIR` to check every direct `DIR/tests/*.c100`
root and its transitive imports. Stage zero runs the installed
[C100 coordinator](../tools/accept.c100) in process. It needs no child
compiler, Clang, Make or Python. It runs no project code or hooks and
writes no cache, lock or executable.

```sh
PATH='' build/c100 check --project examples/project
PATH='' build/c100 check --project examples/async_project
```

The first command prints

```text
OK tests/range.c100
Checked 1 project root, 0 failures
```

Each root gets a fresh compiler context with the same checks as
`c100 check FILE --root DIR`, including mandatory proof obligations.
The coordinator uses the [test inventory rules](#testing-a-local-project-offline)
and byte order below. A suite may mix ordinary programs, async roots
and modules without entry points. Unreachable files outside the test
inventory are skipped. Use `c100 test --project DIR` separately to select
an entry and evaluate its assertions.

Use `--locked LOCKDIR` to require a [lock](lock.md#a-lock-directory-for-project-tests)
for every root. The coordinator checks for regular files named
`LOCKDIR/NAME.c100.lock` before compiling the first root and verifies
their contents against each import graph as it proceeds. Other files
may share the directory. Use `lock --project DIR --verify LOCKDIR`
to require an exact set. Keep the checkout and lock directory stable
during a check. Each root reads its own dependencies independently.

```sh
build/c100 lock --project examples/project -o build/check-pins
PATH='' build/c100 check --project examples/project --locked build/check-pins
```

A completed check exits 0 on success or 1 if any root failed. A source
error or stale lock prints the original diagnostic and failing root on
stderr, then checking continues with the remaining roots. An invalid
inventory, missing lock or tool failure stops the check with status 2
and no completed summary. For a single root's JSON diagnostics use
`c100 check FILE --root DIR --json`.

Run `python3 tools/test_project_check.py build/c100` to exercise the
offline install, exact diagnostics, lock handling and discovery guards.

## Proving the project entry

```sh
PATH='' build/c100 prove --project examples/project --entry --json
PATH='' build/c100 prove --project examples/project --entry --locked build/demo-pins --json
```

Use the entry lock directory from the [project build](#checking-building-and-running-a-project-entry).
Place `--entry` immediately after the directory. The C100 planner selects
`main.c100` and resolves the same imports as `check --project DIR --entry`.
The root needs a valid executable entry. The verifier analyzes the reachable
modules without running the program, hooks or unrelated test files.

Use `--strict` to reject remaining unknown proof obligations and
`--timeout MS` to limit verifier time. A zero budget exercises the
timeout path. The text summary and JSON [inventory](proof-inventory.md)
use the same verifier as a single-file proof. The driver rechecks the
source snapshot and lock before publishing a successful report.
A stale snapshot fails with status 2. A mismatch against an existing lock
is a rejected input and returns status 1.

The [standalone compiler](direct-dist.md#prove-a-project-entry-or-scan-a-test-suite)
accepts the same JSON commands. It supports `--strict` and a zero
timeout, separately or together. It uses the [standalone verifier](proof-inventory.md#standalone-inventory)
and compares two passes in memory before publishing the report.

The default project entry report covers symbolic obligations. For a
[finite-domain proof](direct-dist.md#prove-one-finite-input-domain), the
standalone command `prove --project DIR --entry --exhaustive NAME` supports
`--strict`, `--json`, `--timeout MS`, `--async TASK` and `--locked PINS`.
Only the selected pure function runs. The command below scans the
project test roots for independent certificate support. Standalone
[certificate issuance](direct-dist.md#prove-a-project-entry-or-scan-a-test-suite)
uses `--entry --certify NAME -o FILE` in place of `--exhaustive`.

## Project certificate coverage

Use either driver to inventory replayable claims for all named
functions reachable through the project's test roots. The command works
with an empty PATH, runs no project code and writes no proof files or
cache entries.

```sh
PATH='' build/c100 prove --project examples/project --certificate-coverage --json
PATH='' build/c100 lock --project examples/project -o build/coverage-pins
PATH='' build/c100 prove --project examples/project --certificate-coverage --json --locked build/coverage-pins
```

The [standalone scan](seed-certificates.md#scanning-a-project) follows
the same source order and JSON layout using its own replay rules and
[capacity limits](direct-dist.md#prove-a-project-entry-or-scan-a-test-suite).
The rest of this section describes the stage-zero implementation.

The [C100 coordinator](../tools/accept.c100) applies the same
[root inventory and optional locks](#checking-a-project-without-executing-tests)
as project checks. Each root and its project-local imports contribute
one section per physical source, in byte-sorted test order and depth-first
import order. The first relative path identifies a file, even for two
roots with the same module name. Installed `std.*` imports participate
in type checking, locking and any required proof dependencies. They have
no separate inventory entries here.

Schema 1 uses scope `project-source-functions`. Each entry in `modules`
has a relative `path` and a `coverage` object in the existing
[module report format](certificate-coverage.md). The scanner visits the
actual checked declarations, including private functions. A generic
template contributes one unsupported row regardless of how many times
it is specialized. In the example, `support/range.c100` includes both
`distance` and `remaining`, while `support/limits.c100` has an empty
`functions` array.

The aggregate `summary` counts `modules` and sums the per-module
`total`, `checked`, `unsupported`, `rejected` and `failed` counters.
Read each function's `checked` array for its unconditional claims.
For [lower bound](bisect-certificate.md), the additional
`conditional.checked` array applies only to nondecreasing inputs. Only a
successful construction and replay contributes claims. A dependency
listed in a caller's evidence does not add another source row.

| Exit | Meaning for a complete JSON report |
| --- | --- |
| 0 | Every row was checked or unsupported. A module can have zero checked functions. |
| 1 | At least one derivation was rejected and no proof tool failed. |
| 2 | A proof tool failed. Affected rows have an empty `checked` array. |

Top-level `ok` reflects the scan status. Both `whole_program` and
`native_code` are false. Use the [publication gate](build-certificates.md)
to require particular proofs for a build.

A source error, failed mandatory obligation or stale lock exits 1
**without** a coverage report. Invalid arguments, missing locks,
incomplete inventories or observed concurrent changes exit 2 without
a report. Diagnostics go to stderr. The driver buffers up to 64 MiB
of JSON and verifies local source bytes, test entries and required lock
metadata before publication. Use a trusted, stable checkout. The same
[local source limits](#checking-project-formatting) apply. The command
has no cache, evidence output, timeout or strict-mode options.

Run `python3 tools/test_project_coverage.py build/c100` to compare the
nested reports against individual scans and exercise missing tools,
rejected evidence and concurrent input changes.

## Documenting a project offline

The [standalone package](direct-dist.md#generate-checked-markdown)
also supports both documentation commands with its own compiler,
planner and bounded private pipe. The following describes stage zero.

Use `c100 doc --project DIR` to write a single Markdown document for the
public functions reachable from the project's test roots. The installed
[C100 coordinator](../tools/accept.c100) and [Markdown generator](../tools/doc.c100)
run inside stage zero. They execute no project code or hooks and need no
external programs, network access or writable project directory.

```sh
PATH='' build/c100 doc --project examples/project
PATH='' build/c100 lock --project examples/project -o build/doc-pins
PATH='' build/c100 doc --project examples/project --locked build/doc-pins
```

The [project example](../examples/project/tests/range.c100) contributes
three modules. The document shows `tests.range_boundary`, then
`support.limits` and `support.range`. The public `remaining` function
includes its signature and inferred effects. The private `distance`
helper is omitted. Run `c100 doc FILE` to inspect both public and
private functions of an individual file.

The coordinator uses the same [checked inventory and lock rules](#checking-a-project-without-executing-tests)
as `check --project DIR`. It visits test roots in byte order and each
root's imports in depth-first order. Each physical project source appears
once under its first relative path. A module heading and path distinguish
independent roots even when their declared module names match. Installed
`std.*` imports participate in checking and locking and have no sections
in this document. Files outside the test graph are skipped.

The document starts with a **Project API** heading. Each module has a
second-level heading, an indented path and third-level headings for its
public functions in declaration order. The renderer preserves signatures
and adjacent line comments and includes checked effects, typed errors
and generic parameters. A generic declaration appears once across all
specializations. Modules without public functions have an explicit
`No public functions.` entry. Constants and types have no separate
sections. An empty test inventory is an error.

A successful command exits 0. A rejected root or stale lock exits 1.
An invalid inventory, missing lock, observed concurrent edit, rendering
failure or exceeded resource limit exits 2. Diagnostics go to stderr.
The adapter stages the entire document privately and rechecks local
source bytes, test entries and required lock metadata before writing
anything to stdout. As with other project tools, use a trusted, stable
checkout. The check cannot prevent an edit after the last read. The
document is limited to 64 MiB in total, with the same local source limits
as [project formatting](#checking-project-formatting).

Run `python3 tools/test_project_doc.py build/c100` to exercise a minimal
offline install, repeated module names, shared dependencies and concurrent
edits. `python3 tools/test_doc.py build/c100` compares single-file output
with the independent Python renderer. Run
`python3 tools/test_seed_doc.py --cli build/c100-ir-linux-x86_64/bin/c100 --zero build/c100`
to compare the standalone commands with stage zero.

## Checking project formatting

Both the stage-zero driver and the
[standalone toolchain](seed-format.md#check-a-project) support these
commands. The standalone planner and compiler check two complete graph
snapshots before releasing any diagnostics for formatting differences.
The coordinator sequence and capacities below describe stage zero.

Use `fmt --project DIR --check` to compare every reachable project source
with the [installed C100 formatter](../tools/format.c100). This command
reads the sources without modifying them, running project code, invoking
a backend or writing a cache. Stage zero and the installed tools work
with an empty PATH.

```sh
PATH='' build/c100 fmt --project examples/project --check
PATH='' build/c100 fmt --project examples/async_project --check
```

The first example checks three files, the test root and both modules
in `support/`. Its standalone `main.c100` lies outside the test graph.

```text
Checked 3 project files, 0 formatting failures
```

The [coordinator](../tools/accept.c100) first runs the same inventory,
import, semantic and optional lock checks as
[`check --project DIR`](#checking-a-project-without-executing-tests).
It requires every root to pass before formatting. It visits roots in byte
order and each root's imports in depth-first order. The first path to
each physical file determines its report, including when several roots
import a shared dependency or an imported file is itself a root. Installed
`std.*` dependencies participate in checking and locking. Their formatting
is outside the project check.

```sh
build/c100 lock --project examples/project -o build/format-pins
PATH='' build/c100 fmt --project examples/project --check --locked build/format-pins
```

The command exits 0 when all sources match. Each mismatch prints
`c100 fmt: would reformat PATH` on stderr. The summary on stdout counts
distinct project files. Formatting differences, rejected roots and stale
locks exit 1. Rejected roots and stale locks suppress the formatting
pass and its summary. Missing locks, unsafe entries, incomplete checks,
tool errors and changes detected during the final inventory check exit 2.
Keep the tree stable throughout the operation. The adapter retains up to
16,384 distinct files and 128 MiB of local source bytes. It rechecks
those bytes, root entries and required lock metadata before reporting
completion. There is no filesystem transaction across files.

For a single regular file, `fmt FILE --check` compares the same bytes as
`fmt FILE` and leaves stdout empty. This token-based check also works on
unfinished edits. It requires a regular file with a non-symlink final
component. Use ordinary `fmt FILE` to inspect the proposed output.
Refreshing a reviewed import lock can be necessary after whitespace
changes to a dependency because the lock includes exact source bytes.

Run `python3 tools/test_project_format.py build/c100` to check a minimal
offline install, graph traversal, stale locks, concurrent changes and
incomplete coordinator runs.

## Testing a local project offline

Use `c100 test --project DIR` to run the project's own tests. The installed
C100 coordinator needs only the stage-zero driver and its tools. You can
run the [example](../examples/project/tests/range.c100) without Clang,
Make, Python or any programs on PATH.

```sh
PATH='' build/c100 test --project examples/project
```

```text
PASS tests/range.c100
Ran 1 project test, 0 failures
```

Put standalone C100 programs in `DIR/tests/`. The coordinator selects
every direct entry with the exact suffix `.c100` and runs them in byte
order. Use a nonempty basename and printable ASCII. Each selected entry
must be a regular file. The project directory, test directory, selected
entries and optional lock directory must each have a non-symlink final
component. Nested directories and other extensions are ignored. Discovery
reads no project manifest and runs no hooks. The inventory is limited to
16,384 directory entries and 4,096 tests. Empty suites fail.

By default each file needs a synchronous `i32 main()`. Use `#check` for assertions
and return zero on success. The runner invokes the installed interpreter
in a fresh process per file with standard input set to `/dev/null`.
It supplies `DIR` as the module root so tests can import the project's
libraries and installed `std.*` modules. Different tests can declare
the same names. No test executable, cache or lock is written.

To pin dependencies, create a [project lock directory](lock.md#a-lock-directory-for-project-tests).
Choose a fresh output name. Relative directories resolve from the caller's
working directory. You can verify the entire set offline before running
the tests.

```sh
build/c100 lock --project examples/project -o build/test-pins
build/c100 lock --project examples/project --verify build/test-pins
build/c100 test --project examples/project --locked build/test-pins
```

Individual [locks](lock.md) also work. For `tests/NAME.c100` the runner
expects `LOCKDIR/NAME.c100.lock`. The test command can use a shared
directory with other files, while `lock --project DIR --verify LOCKDIR`
checks exact directory contents.

```sh
build/c100 lock examples/project/tests/range.c100 --root examples/project -o build/range.c100.lock
build/c100 test --project examples/project --locked build
```

The runner checks that each required lock exists as a regular file before
starting the suite. The compiler verifies its contents against the actual
imports in each child. Use a trusted, stable checkout during the run.
Separate processes isolate compiler and program state. They do not
snapshot the tree or sandbox changes to the filesystem.

A source rejection, stale lock, language trap or nonzero result fails that
test. The runner reports the file and cause on stderr and continues with
the remaining tests. A completed run exits 0 for all passing or 1 for any
failure. An invalid inventory, missing lock, deadline or tool failure
exits 2 without a completed summary.

To reproduce an individual result with the full signed value, run

```sh
build/c100 run examples/project/tests/range.c100 --root examples/project --print-result
```

For synchronous programs `--print-result` writes the decimal result to
stdout and exits 0 on normal return. Source errors, tool failures and
traps retain statuses 1, 2 and 101. The runner uses this option to catch
results such as 256 and distinguish a returned 101 from a trap. Plain
`run FILE` and `test FILE` keep the original process exit behavior.

## Scripted async project tests

Select the same zero-argument `async i32` or `async u32` function in each
test with `--async NAME`. Each file must define that entry in its root
module. The runner ignores a synchronous `main` in this mode. Missing
or mistyped entries fail their tests with E0400.

The [message test](../examples/async_project/tests/message.c100) reads
a two-byte payload through `std.stream`, checks the bytes and verifies
that the stream ends. Run it offline, then repeat it on all native stages
after bootstrap.

```sh
PATH='' build/c100 test --project examples/async_project --async verify --input-hex 0200ff
build/c100 lock examples/async_project/tests/message.c100 --root examples/async_project -o build/message.c100.lock
build/c100 test --project examples/async_project --async verify --input-hex 0200ff --locked build --stage all
```

Each interpreter process and native executable receives its own copy of
the script, starting at the first byte. Supply up to 32,768 bytes as pairs
of hexadecimal digits without separators or a prefix. Omitting
`--input-hex` or passing an empty string starts at EOF. The runner accepts
only scripted input. For hosted standard input, input files or schedule
tracing, run an [individual task](tasks.md) separately.

A zero result passes. The runner reports the selected function and its
full signed or unsigned nonzero return value. In particular, returning
256 fails even though the ordinary executable would exit with status 0.
To inspect one result directly, use

```sh
build/c100 run examples/async_project/tests/message.c100 --root examples/async_project --async verify --input-hex 0200ff --print-result
```

After bootstrap, run `python3 tools/test_async_project.py build/c100`
to check fresh input, concurrent runs, stale locks, malformed results,
traps and both integer ranges across all four stages.

## Testing a project across compiler stages

Add `--stage 0`, `--stage 1`, `--stage 2`, `--stage 3` or `--stage all`
to select native project tests. Each selected compiler builds and runs
each test at O0 and O2, in that order. Clang and the system linker are
required. Use a trusted checkout and installed compiler, including the
[seed compiler runtime header](../compiler/seed_rt.h) for stages 1–3.
The default without `--stage` remains the offline interpreter.

```sh
build/c100 bootstrap
build/c100 test --project examples/project --stage 0
build/c100 test --project examples/project --stage 3
build/c100 lock examples/project/tests/range.c100 --root examples/project -o build/range.c100.lock
build/c100 test --project examples/project --stage all --locked build
```

The last command prints one line for each stage and optimization, then
`Ran 1 project test on 4 stages (8 results), 0 failures`. Failed builds
and failed programs count separately for each attempted optimization. A
source rejection, trap or nonzero result still lets the other optimization
and later stages run. Unsupported language features in the
[seed profile](../compiler/README.md) can therefore fail only some stages.
A missing compiler, broken tool, absent executable, malformed result or
incomplete matrix stops the run with exit 2 and no completed summary.

Each invocation uses a private temporary directory. The runner removes
the previous executable before each build and checks the new file before
running it with no arguments. The opt-in `build --print-result` entry
point writes the decimal result of a synchronous `i32 main()` or the
selected scripted async entry and exits 0 after a normal return. The
test passes only for a printed zero. Traps retain exit 101 and their
diagnostic on stderr. Ordinary builds keep the usual eight-bit exit
status. The test entry point excludes host, cached, shared and
freestanding builds. Async programs also require the installed
[task runtime](seed-async.md#native-boundary).

Each selected stage checks the [lock](lock.md) against its own in-memory
source buffers before invoking Clang. Stages 1–3 perform this check
directly, without passing source bytes to the stage-zero driver. A mismatch
reports E0304 and prevents the build. Keep the checkout stable across the
matrix. Each build reads its own snapshot and the lock allows edits to
the test entry body. The test coordinator still runs in stage zero.

After bootstrap, run `python3 tools/test_accept.py build/c100 --stages`
to compare native results and diagnostics with the interpreter in a
relocated installation. Without `--stages`, the regression harness uses
stage-zero stand-ins so it can run before bootstrap.

## Checking every compiler generation

Use `build/c100 test --stage all` after bootstrap or from an extracted
distribution. The host checks that all four compilers are present and
executable before starting a child process. The C100 coordinator validates
the manifest once, then runs the same cases in order on the running
driver and its siblings `stage1`, `stage2` and `stage3`. Each stage must
produce a verdict for every fixture. Each verdict covers checking and,
when the preceding checks succeed, native builds at O0 and O2. Unexpected
check results stop that case.

A complete run against the frozen corpus prints

```text
Stage 0: 26 cases, 0 failures
Stage 1: 26 cases, 0 failures
Stage 2: 26 cases, 0 failures
Stage 3: 26 cases, 0 failures
Ran 26 cases on 4 stages (104 results), 0 failures
```

A mismatch such as accepting an invalid program identifies the stage and
fixture on stderr. The runner continues through the remaining cases and
stages, then exits 1. A missing compiler, failed tool or incomplete run
exits 2 without a completed summary. Numeric `--stage` selections and
`--lint` retain their single-line summaries.

For a local check with only the assembler and linker on PATH, use an
absolute Clang path and the installed toolchain on Linux x86-64.

```sh
mkdir -p build/accept-tools
ln -sf "$(command -v as)" build/accept-tools/as
ln -sf "$(command -v ld)" build/accept-tools/ld
C100_CLANG="$(command -v clang)" PATH="$PWD/build/accept-tools" build/c100 test --stage all
```

The [installed-runner regression test](../tools/test_accept.py) also
exercises concurrent runs, failure reporting and stage selection with
stand-in compilers in an isolated installation.

## Manifest and verdicts

The manifest is a nonempty JSON array. Each object has a `file` and an `expect` in either order. A file path has one plain filename under `cases/`, ending in `.c100`. Use ASCII letters, digits, spaces, underscores, hyphens and dots. Each fixture must be regular, nonblank UTF-8 and appear exactly once. The runner rejects unknown fields, duplicate keys, symlinked files and path traversal. It validates the entire manifest before launching the first command.

| Expectation | Required behavior |
| --- | --- |
| Integer 0–255 | Check and build successfully, then return the expected exit code with no trap |
| `"T0002"` or another four-digit trap | Check and build successfully, then exit 101 and print exactly one matching trap on stderr |
| `"E0400"` or another four-digit diagnostic | Reject during checking with that error and during both builds, leaving no executable |

The runner checks schema 1, revision, success flag, diagnostic messages, source filenames and byte ranges. A normal exit of 101 remains distinct from a trap. Suite status is 0 for success, 1 for conformance failures and 2 for invalid input or a failed tool. A failed case reports its path and the check that failed.

## Host boundary

The [host](../bootstrap/accept.c) provides fixed process actions, bounded byte streams and file metadata. No manifest entry supplies a shell command, compiler path or output destination. Each native suite uses a private temporary directory. The supported limits are 4,096 files, a 1 MiB manifest, 16 MiB per fixture, 1 MiB per child output stream and 15 seconds per subprocess. A timeout or output overflow terminates the subprocess group. The installed suite, compiler binaries and local project are trusted code. Process limits do not provide a sandbox.

## Run the corpus with the standalone installation

From an extracted standalone installation, run the following commands.

~~~sh
bin/c100 test
bin/c100 test --opt 0
bin/c100 test --opt 2
~~~

The package includes `tests/manifest.json` and all 26 source files.
The launcher finds them relative to its installation even from another
working directory. Supply `--manifest FILE` immediately after `test`
for an external suite, with its own adjacent `cases/` directory.
Packaging and self-rebuild run the installed interpreter suite before
publishing and require the full inventory.

The first command checks all 26 expectations in the interpreter. Each
native run also compares status, output, diagnostic code and byte span
against a fresh interpreter run on the same snapshot. A successful
101 result is distinct from a trap. Each case runs as an independent
source file without an import root. The runner prints every mismatch
and exits 1 if any case fails. Invalid inventories and tool failures
exit 2.

The direct planner accepts up to 4,096 entries and 1 MiB of JSON using
the plain ASCII names above without JSON escapes. Use nonblank UTF-8
files up to 4 MiB each. It checks coverage and snapshots the sources
in a private directory before the first compiler invocation. Provide
trusted local fixtures only. For manifests, project suites and explicit
file lists, the standalone Linux runner gives the VM and each native
test program a [15-second deadline and a 1 MiB
regular-file limit](direct-dist.md#acceptance-cases). The host runner
also watches the compiler process group and drains its pipes. These
additional protections and native program isolation remain outside
the direct runner's coverage.
