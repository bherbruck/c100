# C100

C100 is a small systems language with checked arithmetic, explicit ownership, function contracts and live code replacement. On Linux x86-64 the standalone compiler, written in C100, rebuilds itself and its tools using LLVM and GNU ld. The installed `bin/c100` uses this compiler. The source bootstrap retains its C99 reference driver during [parity testing](docs/production.md#cutover-checks).

```c
module demo;

#pure
u32 midpoint(u32 a, u32 b)
    #requires(a <= b)
    #ensures(a <= result && result <= b)
{
    return a + (b - a) / 2;
}

i32 main() {
    #check(midpoint(40, 44) == 42);
    return 0;
}
```

## Editing C100

Install [C100 for VS Code](https://github.com/bherbruck/c100/tree/main/editors/vscode)
for automatic `.c100` detection, syntax highlighting, comments and bracket
pairs. The [language server](docs/seed-editor.md) provides semantic queries
separately.

For a count of tracked `.c100` files and bytes by directory, open a
successful [editor workflow run](https://github.com/bherbruck/c100/actions/workflows/editor.yml)
and see **C100 source inventory** in its summary. This includes tests,
benchmarks and packed data in the [compiler](compiler/seed.c100).
The summary also counts files and bytes marked detectable by
[the repository rules](.gitattributes).

GitHub's language chart currently omits C100. The
[GitHub Linguist proposal](https://github.com/bherbruck/c100/tree/main/editors/linguist)
tracks recognition requirements. The chart excludes tests and benchmarks
across languages.

## Try it

### From the standalone installation

The [standalone Linux x86-64 package](docs/direct-dist.md) includes
a C100 command planner, editor and formatter. Run these commands from its
extracted directory with LLVM `llc`, matching `opt` and GNU ld. On
llc-only installations use `C100_OPT=off` for the
[code-generation-only path](docs/direct-dist.md#llvm-optimization).

```sh
bin/c100 eval examples/midpoint.c100 midpoint 40 44
bin/c100 self-rebuild --verify
bin/c100 dist -o ../c100-ir-linux-x86_64.tar.gz
bin/c100 toolchain
bin/c100 bench compiler/seed.c100 --replace '48 <= c' '49 <= c' --samples 3 --warmup 0 --call digit 48
bin/c100 check examples/modules.c100 --locked examples/modules.lock
bin/c100 build examples/midpoint.c100 --opt 2 -o answer
./answer
```

The first command prints `42`. The second checks that stages 2 and 3
produce identical compiler IR, objects and executables. These commands
need no C frontend, Make or Python. To build from a trusted checkout
with a previous standalone installation, see the
[upgrade procedure](docs/direct-dist.md#build-a-clean-source-checkout-with-an-installed-compiler).

### Install a trusted checkout using C100

With a standalone release that supports `self-rebuild --from`, run these
commands in the checkout. Choose a fresh directory for the installation.
The build uses LLVM and GNU ld. Its `bin/c100` uses the self-hosted compiler.

```sh
"$C100_HOME/bin/c100" self-rebuild --from . -o ../c100-next
../c100-next/bin/c100 test
```

For the [installed validation suite](docs/direct-dist.md#validate-the-installed-toolchain),
preview the jobs with `../c100-next/bin/c100 ci --plan` and run them with
`../c100-next/bin/c100 ci`. This path uses C100's own planner, tests,
proofs and compiler reproduction checks. Independent comparison and
sanitizer jobs are listed under [source checks](docs/ci.md).

To compare [serial and shared-memory maps](docs/direct-dist.md#run-a-scalar-map-on-shared-memory-threads)
from the checkout, run the same two examples under both policies.

```sh
../c100-next/bin/c100 test --serial --opt 2 examples/parallel/batch.c100 examples/parallel/try_map.c100
../c100-next/bin/c100 test --threads --opt 2 examples/parallel/batch.c100 examples/parallel/try_map.c100
```

### First installation from source

If you have no previous C100 installation, run the cold bootstrap once
from the root of a trusted Linux x86-64 checkout. It needs a C99 compiler,
Clang with opaque pointers, LLVM `llc`, matching `opt` and GNU ld.
Choose a fresh checkout with no existing `build/c100-ir-linux-x86_64`.

```sh
sh bootstrap/stage0.sh --install
export C100_HOME="$PWD/build/c100-ir-linux-x86_64"
export PATH="$C100_HOME/bin:$PATH"
c100 --version
c100 run examples/midpoint.c100
```

This checks the independent bootstrap stages and runs the installed
manifest before publishing the directory. Only the standalone tree
needs to travel to the next machine. Its launcher never falls back to
`build/c100`. Use the C100 upgrade command above for later checkouts.

### Working on the reference compiler and source distribution

Start on Linux x86-64 with a C99 compiler. The source bootstrap uses the system shell and builds offline. If you extracted the [0.189 distribution](docs/0.189.md), skip the first command.

```sh
sh bootstrap/stage0.sh
build/c100 check examples/midpoint.c100 --json
build/c100 eval examples/midpoint.c100 midpoint 40 44
build/c100 run examples/midpoint.c100
build/c100 fmt examples/midpoint.c100
build/c100 fmt --project examples/project --check
build/c100 doc --project examples/project
build/c100 prove --project examples/project --certificate-coverage --json
build/c100 prove std/io.c100 --certificate-coverage --json
build/c100 doc examples/midpoint.c100
build/c100 prove examples/midpoint.c100 --strict
build/c100 test --lint
```

The reference compiler and cold bootstrap commands below need Clang with opaque-pointer LLVM IR support. Set `C100_CLANG` to an executable path if `clang` is absent from PATH. From a trusted checkout, run the [acceptance tests](docs/acceptance.md) and compile the example with both the development compiler and the self-hosted compiler.

```sh
build/c100 test
build/c100 build examples/midpoint.c100 -o build/midpoint --opt 2
build/midpoint
build/c100 bootstrap
build/stage3 build examples/midpoint.c100 --opt 2 -o build/seed-midpoint
build/seed-midpoint
build/c100 test --stage all
build/c100 test --examples
build/c100 check --project examples/project
build/c100 check --project examples/project --entry --json
build/c100 run --project examples/project
build/c100 build --project examples/project --opt 2 -o build/project-main
build/c100 test --project examples/project
build/c100 test --project examples/project --stage all
build/c100 package
build/c100 package --gzip
build/c100 package --verify
```

After the cold bootstrap, stage 3 can also build a
[program directly with LLVM](docs/seed-native.md). The following
application build uses `llc` and GNU `ld` without a C compiler.

```sh
build/stage3 build examples/midpoint.c100 --native --opt 2 --print-result -o build/answer
build/answer
```

Use `build/c100 bootstrap --verify` to compare generated C and optimized LLVM IR before installing the stages. The [C100 build coordinator](compiler/build.c100) compiles three generations and compares the last two before publication. The formatter, documentation generator, library queries, schedule explorer, [MCP](docs/mcp.md) and [editor](docs/editor.md) handlers, packager, [gzip writer and decoder](docs/gzip.md) and acceptance runner also run in C100. These commands work without Make or Python. For incremental C builds run [`build/c100 rebuild`](docs/rebuild.md). Use [`--locked PATH`](docs/lock.md) to pin project imports and [`--cache DIR`](docs/build-cache.md) to reuse ordinary native executables across builds. GNU Make 4.2+ is also supported. The independent [validation suite](compiler/README.md) and additional benchmarks use Python 3.12 with its standard library.

The midpoint evaluation prints `42`. The interpreter and compiled program exit successfully without output. Try `eval examples/midpoint.c100 midpoint 44 40` to see the precondition trap. Checking, interpreting, proving and fuzzing work without Clang.

| Command | Result |
| --- | --- |
| `build/c100 dist` | [Build and test a clean release](docs/dist.md) using the C100 driver, C compiler and Clang |
| `build/c100 dist --check` | Rebuild the release and compare it with the archive in `build/` |
| `make test` | Conformance at both optimization levels, differential execution, ownership, live edits, proof, replay, ABI and protocol tests |
| `make sanitize` | Repeat the suite with a stage-zero compiler instrumented by AddressSanitizer and UndefinedBehaviorSanitizer |
| [`build/c100 ci`](docs/ci.md) | Run the offline C100 validation plan through a reproducible package. Use `--plan` to list jobs. |
| `make ci` | Run the normal, sanitized and distribution checks used by continuous integration |
| `make bootstrap` | Build stages 1–3, compare token boundaries, intermediate output and executable bytes, test stages 2 and 3 |
| `make dist` | Independently exercise bootstrap and package tests on the local development build. This writes the same archive path with local debug information |
| `build/c100 package --check-manifest` | [Check the package file list](docs/manifest.md) before building the self-hosted stages |
| `make bench` | Print measurements for 100, 1,000 and 10,000 functions |
| `make clean` | Remove the generated build directory |

The reference run used GCC 14.2, Clang 19.1.7 and Python 3.12.14 on Debian 13. Keep the extracted directory layout together. The compiler finds its runtime objects beside its own executable. Finished ordinary programs run independently.

## Edit the compiler

For changes under `bootstrap/` or `runtime/`, run `build/c100 rebuild` from the source root. Use `build/c100 rebuild --sanitize` for a separate instrumented driver. The first run fills the local object cache. Subsequent runs report the number of translation units compiled and reused, whether the driver was linked, and how many files were published.

For changes to the C100 compiler itself, run the following command and save an edit to the body of `digit` in a working copy of the compiler source. The watcher checks the edit and calls the function again. Stop with Ctrl-C.

```sh
build/c100 watch compiler/seed.c100 --call digit 48
```

The initial result is 1. For an in-memory benchmark without modifying the source, run [`build/c100 bench compiler/seed.c100 --replace '48 <= c' '49 <= c' --call digit 48`](docs/bench.md). Changing the lower bound from 48 to 49 makes it 0. This exercises the lexer directly. Add `--native` before `--call` to [time native updates](bench/compaction.md). See the [measured edit](bench/seed-results.md), [editor comparison](bench/editor-comparison.md) and [tooling migration](docs/tooling.md).

## What is implemented

The [production checklist](docs/production.md) tracks the remaining
language, self-hosting, interoperability, execution and release work.

| Area | Where to start |
| --- | --- |
| Tooling | [Addendum 002](spec/C100-Addendum-002.md) and [current status](docs/tooling.md) |
| Addendum | [Revision 2](spec/C100-Addendum-001.md), [implemented and deferred features](docs/addendum-001.md) |
| Proof certificates | [Addendum 003](spec/C100-Addendum-003.md), [implementation checklist](docs/certificates.md), [build requirements](docs/build-certificates.md), [live replay](docs/live-certificates.md), [proof cache](docs/proof-cache.md), [imported proofs](docs/call-certificate.md), [numerical reference evaluator](docs/ieee.md), [experimental rounding checks](docs/rounding.md) |
| Language | [Draft reference](spec/language.md), [grammar](spec/grammar.md) and [checker decisions](docs/semantics.md) |
| Execution | [Driver, IR, runtime and command reference](bootstrap/README.md), [trap codes](runtime/README.md) |
| Functions and storage | [Function values and closure layouts](examples/callables.c100), [callbacks](examples/callback.c100), [records and views](examples/ledger.c100), [loans and closures](examples/ownership.c100), [regions](examples/regions.c100) |
| Typed errors and generics | [Match and propagation](docs/semantics.md), [explicit specialization](docs/generics.md), [combined example](examples/generics.c100) |
| Async execution | [Tasks, cancellation, virtual I/O and replay](docs/tasks.md), [self-hosted tasks](docs/seed-async.md), [example](examples/async.c100), [latency with pending tasks](bench/async-patches.md), [editing task code](bench/task-replay.md) |
| Native performance | [Small copies and six kernels](bench/kernel-results.md), [combined and split loops](bench/combined-results.md), [guarded shifts](bench/shifts.md), [strided fills and the 2× target](bench/fills.md), [unused declarations](bench/combined.md#unused-declarations), [short calls and remaining overhead](bench/frame.md) |
| Embedding | [Freestanding objects](docs/freestanding.md), [byte parser](examples/packet.c100), [CSV fields](docs/csv.md), [JSON documents](docs/json.md), [borrowed callbacks](examples/borrowed.c100) |
| Protocols | [HTTP/1.1 lines, headers and chunked bodies](docs/http.md), [WebSocket frame headers](docs/ws.md), [async messages](docs/stream.md), [Base64](docs/base64.md), [URL components](docs/url.md) |
| Library | [Portable modules](std/README.md), [API discovery](docs/discovery.md), [module imports](examples/modules.c100) |
| Live development | [Interpreter and native reload, editor and MCP protocol](docs/live.md), [interpreter measurements](bench/results.md), [native patch measurements](bench/patch-results.md), [optional LLVM library](docs/llvm-live.md), [error recovery](bench/diagnostics-results.md) |
| Verification | [Counterexamples, replay, strict and exhaustive verification](docs/verification.md), [loop termination](examples/count.c100) |
| Self-hosting | [Frozen profile and reproducibility](compiler/README.md), [C100 compiler source](compiler/seed.c100), [host ABI](docs/ffi.md) |

The [original roadmap](docs/roadmap.md) and [compiler design](docs/compiler.md) describe a longer-term architecture. Stage zero supports the wider draft language. Stages 1–3 implement the seed with [project imports](examples/project/main.c100), [nominal enums](examples/seed_enums.c100), [nested structs](examples/seed_nested.c100), [fixed arrays](examples/seed_arrays.c100), [shared slices](examples/seed_slices.c100), [mutable reborrows](examples/seed_mutable.c100), [installed library imports](examples/seed_library.c100), checked effect lists, [tagged values](examples/seed_tags.c100), [bounded byte channels](docs/channels.md), [byte codecs](std/io.c100), [Base64](std/base64.c100), [gzip decoding](docs/seed-compress.md), [HTTP](std/http.c100), [JSON](docs/seed-json.md), [WebSocket headers](docs/seed-ws.md), [URL components](std/url.c100), [Unicode positions](std/position.c100), [explicit generic functions](examples/generics.c100), [unsigned loop proofs](std/search.c100), [local theorems](docs/seed-assert.md), [stored thin callbacks](examples/seed_dispatch.c100), [captureless lambdas](examples/seed_lambdas.c100), [explicit captures](docs/seed-lambdas.md#explicit-captures) and [borrowed callbacks](docs/seed-borrowed.md). Live updates reuse syntax, eligible function checks, IR, selected proofs, native functions and task constructors with their poll code. The [optional `--extend` mode](docs/live.md#adding-private-helpers-to-a-running-session) keeps saved function handles usable when adding private helpers. [Named sessions](docs/live.md#sharing-a-warm-compiler) keep these results available between clients for individual files and [project entries](docs/live.md#sharing-a-project-entry). See [measured language server edits](bench/tool-sessions.md#which-checks-remain-after-a-repair). Live state is one host-owned `i32`. Sessions can [replay required evidence in the background](docs/live-certificates.md#background-replay). Persistent semantic caches across restarts, broader proof reuse and hosted cross-target execution remain open. The checker and proof engines have conservative limits. They provide no proof of compiler or native machine-code correctness.

No project license has been selected.

[Hosted floating point](docs/0.45.md) includes directly rounded decimal literals, explicit fused operations and [bit-level differential tests](docs/float-testing.md). The [project proof command](docs/acceptance.md#proving-the-project-entry) checks the entry and its imports offline. Stage zero replays [imported product lemmas](docs/numerical-dependencies.md), checks the [exact product bound](docs/float-proofs.md) from Addendum 003 and distinguishes [one rounding from two](docs/multiply-add-proofs.md). The self-hosted stages check [product, fused and separate multiply-add contracts](docs/seed-float.md).

Stage zero 0.189 supports cooperative tasks with scripted input, [hosted standard input](docs/tasks.md#hosted-standard-input), [file input](docs/stream.md), [inherited TCP input](docs/tcp.md) and [virtual time](docs/tasks.md#observing-virtual-time). The [freestanding compiler](docs/freestanding.md) can cross-compile synchronous code for AArch64 Linux. Use [parallel_map or parallel_try_map](docs/parallel-map.md) for ordered scalar jobs with optional cooperative cancellation. Native executables can [import C functions](docs/c-imports.md) with generated declarations. All four stages can build [C libraries](docs/seed-exports.md) with [typed callback registrations](docs/c-api.md#typed-callbacks). Programs can [operate sockets through a trusted adapter](docs/network-programs.md). C hosts can [call checked functions with borrowed views and records](docs/c-api.md), [run independent freestanding jobs in parallel](docs/parallel.md) and [serve checked transforms over sockets](docs/network.md). General OS event handling, parallel task scopes and [typed macros](docs/macros.md) remain future work. See the [extension status](docs/addendum-001.md) for remaining gates and test commands.
