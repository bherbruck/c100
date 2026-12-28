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

Use `test FILE` to run the entry function of one file directly in the interpreter. Its exit code is the program result. With no file, the command instead runs the installed corpus using stage zero, including when launched from another directory. `--stage N` chooses which binary checks and compiles each case. The runner itself stays on stage zero. `--lint` validates the corpus without launching a compiler. The [Python acceptance harness](../tools/test.py) remains an independent check in the full suite.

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

The [host](../bootstrap/accept.c) provides fixed process actions, bounded byte streams and file metadata. No manifest entry supplies a shell command, compiler path or output destination. Each invocation uses a private temporary directory. The supported limits are 4,096 files, a 1 MiB manifest, 16 MiB per fixture, 1 MiB per child output stream and 15 seconds per subprocess. A timeout or output overflow terminates the subprocess group. The installed suite and compiler binaries are trusted code. Process limits do not provide a sandbox.
