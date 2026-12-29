# Standalone read-only MCP in C100

The [editor executable](../tools/editor.c100) has a separate MCP mode
for checking sources, indexing declarations and uses, reporting symbolic
obligations and certificate coverage, replaying a named proof and
discovering the installed library and the server's own tools. It shares the LSP JSON
parser. A pinned [direct compiler](direct-dist.md) handles each compiler
query. No stage-zero compiler, build tool or script interpreter is needed
to serve requests.

## Installed commands

Start `bin/c100 mcp ROOT` from an extracted direct package. Omitting
ROOT selects the current directory. For one checked function index
use `bin/c100 index examples/midpoint.c100`. Use
[`bin/c100 mcp --project DIR`](#checking-a-project-entry) to restrict
compiler queries to one project entry and optionally verify a lock.

The installed C100 planner selects the directory grants before library
discovery. Trailing slashes do not permit a final symlink on a root or
lock directory. Use `./-` for a literal `-` directory and prefix relative
names beginning with `--` with `./`, for example `./--locked`.

## Build and launch from source

Build the [standalone editor](seed-editor.md) with the matching
`bin/c100-ir`. Instead of starting LSP, pass `--mcp`, the trusted
checker executable and the trusted source root. For example, from the
checkout root with `C100_IR` set to the absolute path of the direct
compiler, try

```sh
build/c100-lsp --mcp "$C100_IR" "$PWD" <<'REQUESTS'
{"jsonrpc":"2.0","id":1,"method":"initialize"}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"c100_index","arguments":{"file":"examples/midpoint.c100"}}}
{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"c100_index","arguments":{"file":"examples/midpoint.c100","scope":"bindings"}}}
{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"c100_prove","arguments":{"file":"examples/midpoint.c100","function":"midpoint"}}}
{"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"c100_prove","arguments":{"file":"examples/midpoint.c100","strict":true}}}
REQUESTS
```

Use one UTF-8 JSON-RPC 2.0 object per line. The server advertises MCP
2025-06-18, supports `ping` and handles calls sequentially. The
`initialize` reply reports the compiler release in `serverInfo.version`.
The compiler embeds its release when it builds the editor executable.
Keep the editor and checker together when updating an installation.
The server preserves string and integer IDs and ignores notifications.
Each tool returns a JSON report in `structuredContent` and its equivalent
text in `content`.
A compiler rejection sets `isError`. JSON-RPC errors distinguish invalid
arguments, including inaccessible files, from checker failures.

## Checking a project entry

Generate the project's [entry lock](lock.md#locking-a-project-entry)
once before starting a locked server. For an unlocked session omit the
first command and the `--locked` option and its argument.

```sh
bin/c100 lock --project examples/project --entry -o reviewed-pins
bin/c100 mcp --project examples/project --locked reviewed-pins <<'REQUESTS'
{"jsonrpc":"2.0","id":1,"method":"initialize"}
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"c100_check","arguments":{"file":"main.c100"}}}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"c100_prove","arguments":{"file":"main.c100"}}}
{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"c100_certificate_coverage","arguments":{"file":"main.c100"}}}
{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"c100_prove","arguments":{"file":"main.c100","strict":true}}}
REQUESTS
```

The launcher chooses the project, installation and optional lock
directories. Every compiler query takes exactly `main.c100` as its file
argument. This restriction appears in the tool schemas. The
default `c100_capabilities` report includes `entry` and `locked`. The server
requires regular entry and optional lock files at startup. Each worker
reopens them, checks the entry signature, imports and mandatory proofs,
and compares `main.c100.lock` against the current graph when locked.
A changed dependency or lock can produce `E0304`. The lock binds the
import selection and dependencies, allowing edits to the entry body.

A worker rechecks file metadata and failed probes before publishing a
result. The server also checks its directory identities before and
after the worker. A detected concurrent edit, unavailable entry or
lock, or replacement directory returns a checker failure (`-32603`).
Retry once the inputs stabilize. These checks cannot exclude a change
after the last probe. A named proof request issues and replays in
separate workers. Replay reconstructs the goal from freshly read files.
The server never writes a lock, runs the entry or scans the test suite.

## Import resolution

Import names resolve relative to the directory chosen at startup,
independent of the entry file's subdirectory. For example, `import pkg.util;`
uses `pkg/util.c100`. The raw launcher also accepts a separate trusted
installation root for standard modules. Without that optional grant all
`std.*` imports fail, even if the project contains a matching file.

```sh
build/c100-lsp --mcp "$C100_IR" "$PWD" "$C100_HOME"
```

The checker reports entry-relative byte ranges for source errors. If a dependency fails to compile,
the diagnostic includes `"dependency":true` and points at the direct
entry import through which the compiler first reached the failing file.
The raw compiler's single-file `--symbols` option remains available for
a source without imports.

## Source diagnostics

A source rejection before check, index, proof or certificate coverage completes
sets `isError` and returns the first diagnostic in both `structuredContent`
and the JSON text result. Each diagnostic includes `code`, `severity`,
`file`, half-open byte offsets `start` and `end`, and a readable `message`.
The file is the validated request path relative to the root, including
`main.c100` in entry mode. For example, this is the result for a file
containing `module bad; i32 main(){return missing;}`.

```json
{"schema":1,"ok":false,"diagnostics":[{"code":"E0301","severity":"error","file":"bad.c100","start":30,"end":37,"message":"Unknown name 'missing'"}]}
```

The editor names an unresolved identifier only when the checked root
snapshot contains a single ASCII identifier of up to 4,096 bytes at
that span. Project-entry workers read their own snapshots. Entry and
dependency errors use a general message for unresolved identifiers.
A missing project entry function has a separate fixed `E0301` message,
`Missing i32 main()`, at byte zero. The server accepts this worker
reason only for an explicit entry request and an empty root span.
For `E0400` on a root scalar conversion, all seven analysis requests report
the expected and actual types, for example `Expected i32, got bool`.
The worker also distinguishes a void parameter (`E0400`) and names the
target integer type for an out-of-range literal (`E0401`). These notes
use a fixed grammar and scalar type list. The labels `function` and
`void` are also fixed. A missing return value, a loop control outside
a loop or an unreachable statement carries a closed rule number and
the complete statement range. Fixed rules also identify invalid
constructor alternatives, missing payloads, incorrect view argument
counts and operators with incompatible operands.
File requests for a single module can name
a locally declared enum through an alias. The worker gives the byte
offset of the declaration and the server validates the name in the
retained source. Project-entry and dependency workers without this
snapshot omit enum details. Neither client paths nor raw source text
can enter the note. Unclassified failures keep the general message
and original span.

A root syntax error (`E0100`) can name an expected token, incomplete
block or declaration problem. All seven analysis commands validate the
same closed set of syntax reasons as the language server. The public
`--check` stream keeps its one-line code and byte span.

Root type, ownership, effect and proof failures can also include a
compiler-selected reason. For instance, `E0701` can distinguish a
refuted decrease from a zero divisor. The server validates the worker's
rule number against the error code before selecting the message. Unknown
and duplicate effects include the identifier only when the checked bytes
are available in the server.

A root `E0200` with a compiler capacity note also includes `resource`,
`limit` and `requested`, matching `check --json`. A malformed note or
inconsistent worker response produces JSON-RPC error `-32603`.

## Direct profile

| Tool | Required strings | Result |
| --- | --- | --- |
| `c100_check` | `file` | Check the import graph and report the first [source diagnostic](#source-diagnostics) |
| `c100_index` | `file` | Checked root functions by default. Set `scope` to `bindings` for declarations and bound uses |
| `c100_prove` | `file` | Symbolic inventory including imported concrete functions. Set `strict` to block unresolved obligations or supply `function` to issue and replay one root certificate |
| `c100_certificate_coverage` | `file` | Root function coverage with checked, unsupported, rejected and failed counts |
| `c100_search` | `query` | Search server tools or installed library exports |
| `c100_describe` | `id` | Tool schema or checked library function description |
| `c100_examples` | `id` | Tool arguments or checked examples for a library function or module |
| `c100_capabilities` | none | Server target, limits and tools by default. Set `scope` to `library` for installed capabilities |

A file-only `c100_prove` returns the [symbolic inventory](proof-inventory.md)
in ordinary mode. Inspect each status and enforcement decision. Optional
unknown or refuted obligations can retain runtime guards even when the
compiler accepts the file. This analysis supplies no certificate. Coverage
counts unsupported cases separately from checked cases.

Set `"strict":true` in a file or project request to apply the same
inventory rules as `c100 prove FILE --strict --json` or
`c100 prove --project DIR --entry --strict --json`. A blocked inventory
sets `isError` and returns `"ok":false` with the obligations, counts and
up to 100 diagnostics. Unknown obligations use `E0700` and refutations
use `E0701`. The worker checks the same snapshot or pinned entry as
an ordinary request. The server reports filenames relative to their
directory grants, using the validated request spelling for the entry
and a path such as `std/math.c100` for an import. It orders diagnostics
by those paths, spans and codes. Earlier source and lock errors retain
the first-diagnostic behavior above.

Omit `strict` or set it to the JSON boolean `false` for ordinary mode.
Supplying both `function` and `strict`, even `false`, gives JSON-RPC
error `-32602`. Only `c100_prove` accepts `strict`.

Named proof requests require an ASCII identifier of at most 127
bytes. A successful replay covers one typed function, lists certificate
dependencies for supported call graphs and explicitly
excludes whole-program and native-code verification.

## Discover the installed library

The installed launcher supports the following queries in file and
project sessions, including locked projects.

```sh
bin/c100 mcp . <<'REQUESTS'
{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"c100_search","arguments":{"scope":"library","query":"midpoint overflow"}}}
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"c100_describe","arguments":{"id":"std.math.midpoint"}}}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"c100_examples","arguments":{"id":"std.math"}}}
{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"c100_search","arguments":{"scope":"server","query":"certificate"}}}
{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"c100_capabilities","arguments":{"scope":"library","target":"aarch64-linux-gnu"}}}
REQUESTS
```

For these four tools the optional `scope` selects `library` or
`server`. With no scope, `c100_capabilities` lists the server's tools
and limits. Search first uses ASCII case-insensitive substring matching
over tool names and descriptions.
If no tool matches, it searches the library. Describe and examples
route IDs beginning with `std.` to the library. Use `c100_prove` and
other `c100_` names to discover server tools. Raw `--mcp` launches
offer only server discovery and reject both `scope` and `target` on
these four tools.

With explicit `"scope":"library"`, all four tools accept an optional
`target` string. The default is `x86_64-pc-linux-gnu`. Use
`aarch64-linux-gnu` for freestanding discovery. Unknown targets
return an unavailable report with `isError` set. A target without
explicit library scope, an empty target or a NUL byte gives a JSON-RPC
argument error. Target selection applies to one request and never
changes how a project is checked.

Library reports match the corresponding [CLI JSON
queries](direct-dist.md#discover-the-installed-standard-library).
Every ASCII search word must occur in the
qualified ID, signature or documentation, ignoring ASCII case. Search
returns an empty array when nothing matches. Unknown library IDs set
`isError` and include the requested ID, target and available modules.
The server accepts no installation path or example filename.

At startup the installed launcher uses the CLI scanner to check its own
`std` modules and top-level examples. The C100 planner emits a compact
JSON snapshot covering both target profiles and their revisions.
The private `--mcp-library` mode reads that snapshot from descriptor 9
and closes it before pinning the worker and directories. The snapshot
must be below 400,000 bytes before the final LF. An incomplete scan,
invalid snapshot or oversized catalogue aborts startup. Keep the
installation trusted and stable during the scan.
Discovery uses this snapshot for the whole session, independently of
project files and locks. It never runs examples or starts subprocesses
for queries. Restart the server to pick up installed library changes.

## Indexing declarations and uses

Omitting `scope` or passing `"scope":"functions"` gives a compact index
of ordinary root function declarations. Use this form on large files,
such as the compiler itself. The CLI `index` command uses the same compact
format. Both index scopes publish a complete report only after checking
the graph, mandatory proofs and any entry lock. A rejected source has no
partial index.

Pass `"scope":"bindings"` to `c100_index` for the declarations and bound
name occurrences in the requested source file. For example, to follow
calls in a locked entry, send

```json
{"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"c100_index","arguments":{"file":"main.c100","scope":"bindings"}}}
```

A successful binding report includes `revision` for the checked import
graph, `target`, `runtimeABI`, `executor` and an empty `diagnostics` array.
The `templates` table lists the root module's generic declarations in
source order. Each row gives the qualified ID, visibility, original
signature, ordered type parameters, sync or async kind, byte range and
graph revision. Verification is `unknown` for the declaration even if
the compiler proved one of its concrete uses.

Each row of `symbols` has a `name`, `kind`, checked display `type` and
a boolean `declaration`. All spans are half-open UTF-8 byte offsets.
`start` and `end` select the declaration or use in the requested file.
`definition` and `definitionEnd` select its declaration in `file`. Use
these three definition fields together to distinguish names repeated
in different scopes. The root file uses the supplied relative path.
For an import, `file` is the module path relative to its directory
grant, such as `support/lib.c100` under the project or `std/math.c100`
under the installation. An imported function use spans the qualifier
and name. A field read spans its receiver and name. An initializer spans
the field name and value. Enum members include the qualifier. The index lists no unrelated
declarations from dependencies.

Functions, constants, aliases, structs and enums have module-qualified
IDs. Function rows include the original `signature`, ordered
`typeArguments` and inferred `effects` mask. A generic declaration
appears once with kind `template` and null effects. A concrete call
has kind `function` with the selected instance's types and effects.
`Task<T>` and `Join<T>` bindings have `linear:true`. The editor and MCP
share the checker's bindings and bounded type printer, including
qualified nominal names and callback signatures.

### Call sites and tasks

The `api` table lists named concrete root functions in source order,
then checked specializations of root templates in discovery order.
Rows include the signature, parameter and result modes, effect summary,
error types, contracts, verification state and target capabilities.
Imported functions appear at their uses. The bindings index and library
search use the same capability rules. An async function that checks
cancellation may also call a callback bounded by `#pure` or
`#effects(alloc)` and retain the async profile. If a callback can write
external state or has an unknown bound, observing cancellation does
not explain all possible effects. The capability list stays null.
A synchronous function that writes directly through a mutable slice
can qualify for core. The checker withholds that classification for
a write through a new subview or a call through an opaque callback.

A specialization retains the template's qualified `id`, declaration
span, visibility and source `signature`. Its ordered `typeArguments`,
parameter and result types, and effect summary describe that instance.
Repeated applications of the same instance share a row. Unused templates
appear only in `templates`. A specialization's `firstUse` records the
first application that caused the checker to instantiate it. The
half-open byte range may be shared by several instances when the
call occurs inside another template. The MCP server fills in the root
`file` from the checked request. The CLI reports `null` for that file,
as it does for root symbols.

The `calls` table records each checked invocation in root bodies,
including calls within specializations. Identify a site by `caller`,
`callerTypeArguments` and its byte range. The same range can occur
in multiple instances. The rows follow checker traversal order,
which can differ from source and execution order.

- `callee` gives the source spelling. `target` gives a qualified
  name only for direct calls of named functions. A closure can be
  direct with a null target.
- `dispatch` and `consumed` indicate which effects apply. Direct
  calls use inferred effects. Indirect calls rely on the declared
  bound. An unknown bound stays unknown through a mutable slot.
- `representation`, `size`, `alignment` and `captures` describe
  the checked callable. Capture offsets are in bytes. A shared
  capture uses a pointer slot.

Each row in `taskEvents` gives the operation and its own effects.
For example, `spawn` has a separate `pollEffects` field for the
task body. The `creation` range identifies the original constructor
through an intermediate local, spawn, cancellation and join. Joining
does not charge the task body's effects again.

Use `parallelMaps` to inspect a checked batch. For example,
`c100 index examples/parallel/batch.c100 --bindings` reports
`batch.add_five` as the worker and `slice<u32>` and `slice_mut<u32>`
as the input and output. Changing the call to
`parallel_map(input, output, add_five)` reports two `u32[5]` operands
and `defaultWorkers` equal to 1. In
`auto output = parallel_map(input, widen);` with `u8[5]` input and a
worker returning `u32`, both `output` and `result` report `u32[5]`.
The inferred destination uses the same effects and default worker count.

- `caller`, `callerTypeArguments`, `start` and `end` identify the
  instance and the half-open byte range of the operation. The range
  starts at the intrinsic name even for a parenthesized callee.
- `operation` is `parallel_map` or `parallel_try_map`. `operationEffects`
  describes the batch. `worker` gives the qualified function name
  and `workerTypeArguments` describes its specialization. For a
  `parallel { x = f(a); y = g(b); }` block, the first arm supplies these
  fields. A distinct second worker adds `secondWorker` and
  `secondWorkerTypeArguments` to this same record. The range covers
  the entire block, and `defaultWorkers` is 2.
- `input`, `output` and `result` are the checked types before any
  implicit array borrow. An explicit count sets `defaultWorkers` to
  null. The index never evaluates the count or predicts actual
  thread creation.

An ordinary user function with the same name appears in `calls`.
A failed ownership check rejects the entire report.

Each root specialization contributes a function declaration, parameter
and local declarations, and uses to `symbols`. Their byte ranges refer
to the template source. Multiple rows may share the same span. Check
`typeArguments` on functions and `type` on local and parameter rows.
Named callback declarations include `callable` metadata. Captures have
kind `capture`, and the declaration of a shared capture includes `&`.

The standalone index displays qualified names and resolved types
where the [hosted index](discovery.md#where-the-information-comes-from)
gives type categories. It also reports template names, local arenas
and parameters in real-valued accuracy clauses. Expanded reports
still have the compact JSON size limit. A report that exceeds it
produces `-32603` with no partial results.

## Authority and limits

Use a stable trusted project tree, a trusted checker and Linux x86-64
with `openat2`, `memfd_create`, `CLOSE_RANGE_CLOEXEC` and `execveat`.
Startup pins the executable and each directory by file descriptor.
The checker must be a regular file with an execute bit. If a later
directory or entry grant fails, startup releases the pinned directories
and checker in reverse order.
No final path component may be a symlink. No client message can
select or replace those descriptors. Requests accept relative regular
`.c100` paths up to 4,095 bytes. Absolute paths, empty components,
`.`, `..`, backslashes, symlinks and crossing mounts are refused.
The host uses `RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS | RESOLVE_NO_XDEV`
with no fallback. It reads an entry snapshot of at most 4 MiB.
For a file request the C100 policy requires a single read to return
exactly the size recorded by `fstat`. While holding the original file
open, it reopens the same name beneath the same directory and compares
the device, inode, mode, size and both modification and status-change
times through nanoseconds. Either open or stat failure, a short read,
growth, changed metadata or either close failure rejects the snapshot.
An identical replacement still changes the inode. In-place changes
that leave all observed fields unchanged can escape detection on coarse
clocks. This check covers the entry read, not edits after revalidation.
The direct compiler resolves imports under those same restrictions and
rejects cycles, mismatched module names, repeated dependency identities
and project shadows of separately installed standard modules. The graph
is limited to 1,024 files, import depth 128 and 4 MiB including a
separator byte for each dependency. Imported files must be regular.
A standard library module cannot be the entry snapshot because the
compiler requires the original installed file identity for such entries.
Descriptor pinning does not prevent in-place edits or protect against
malicious hard links. Isolate untrusted projects separately.

The child uses anonymous files, an empty environment, a 20-second alarm
and a fixed action selected from `--editor-check`, `--editor-symbols`,
`--editor-bindings`, `--editor-inventory`, `--editor-inventory-strict`,
`--editor-coverage`, `--editor-certify` and `--editor-replay`. Only the last two receive a validated function name.
The fixed `--mcp-file`, `--mcp-main` and `--mcp-locked` prefixes distinguish
the new file reports and project entry workers. Descriptor 3 supplies
the project directory, 4 the optional installation, 5 the optional
lock directory and 6 the replay certificate. In file mode issue and
replay read the same entry snapshot and independently check the current
dependencies. Keep the tree stable during a query. The server never runs
project programs or writes project files.

Each request is limited to 65,536 bytes before LF, 64 JSON nesting
levels and 4,096 decoded bytes per ID or tool argument. The final line
may omit LF. Checked index and proof reports must be compact JSON below
400,000 bytes. The replay certificate is limited to 8,192 bytes. Exceeding a child report or replay
budget returns an error without claiming success.

## Verification

```sh
python3 tools/test_seed_mcp.py --stream "$C100_IR" --zero build/c100 --trace
```

The suite builds the service at LLVM levels 0 and 2 and exercises all
eight tools, imported proofs, entry lock changes, stale inputs, malformed
and oversized lines, denied paths, root and checker replacement after
startup and indexing the actual compiler. It compares strict inventories
with installed CLI reports for successful and blocked proofs in file,
project and locked project modes. Binding tests cover escaped
file names, same-named locals, imported generics, lock rejection,
concurrent edits and report overflow. Interactive library tests compare
with the CLI, replace an example after startup, interleave project
requests and reject invalid arguments, symlinks and incomplete scans.
Optional `--zero` compares the shared subset with stage zero, including
all symbol rows for the midpoint and async examples after normalizing
paths, plus concrete generic calls. Optional
`--trace` checks the process and file syscall boundary with strace.

To check the protocol against either CLI, run these commands from the
checkout. They run the server with no programs on its search path
and compare its reported release with `c100 --version`. The installed test
checks the eighth tool, `c100_certificate_coverage`, and verifies that
absolute file names and targets without a library scope are refused.

```sh
python3 tools/test_mcp.py build/c100
python3 tools/test_mcp.py --standalone build/c100-ir-linux-x86_64/bin/c100
```

Run the shared CLI, LSP and MCP suite from the checkout with one
installed package. The standalone mode selects the library explicitly,
checks all published exports and builds and runs each published example.
Omit `--standalone` and supply `build/c100` to check the hosted compiler.

```sh
python3 tools/test_service.py --standalone build/c100-ir-linux-x86_64/bin/c100
```
