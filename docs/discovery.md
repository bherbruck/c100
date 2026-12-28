# Discovering C100 functions

The stage-zero compiler resolves the installed standard library and its
examples locally. The CLI, language server and MCP server use the same
[C100 query implementation](../tools/discover.c100). Run these commands
after `sh bootstrap/stage0.sh` from the repository root. Command-line
discovery, [MCP](mcp.md) and [LSP](editor.md) run without Python or Clang.

```sh
build/c100 capabilities --json
build/c100 search "empty slice" --json
build/c100 describe std.slice.is_empty --json
build/c100 examples std.math --json
build/c100 describe std.text.parse_message --json
build/c100 index examples/generics.c100
build/c100 index examples/async.c100
build/c100 index examples/modules.c100
build/c100 capabilities --target aarch64-linux-gnu --json
build/c100 describe std.io.write_u32_be --target aarch64-linux-gnu --json
build/c100 examples std.text --target aarch64-linux-gnu --json
build/c100 capabilities --target wasm32 --json
```

The last query intentionally exits 1. Its report says `unavailable` and
lists both supported targets. Omitting `--target` selects the hosted
`x86_64-pc-linux-gnu` catalogue. There is no implicit fallback, network
lookup or hosted service. A search
with no matches succeeds with an empty array. An unknown qualified ID
produces an availability error. Omit `--json` for plain text.

Search uses ASCII letters and digits, ignoring case. All words must occur
in the function ID, signature or adjacent comments. Queries and target
names accept up to 4,096 UTF-8 bytes each. Use `--` before a positional
argument that starts with a hyphen. A malformed request exits 2.

The [standalone distribution](direct-dist.md#discover-the-installed-standard-library)
also supports these four CLI commands. Its installed compiler gathers
checked metadata for the C100 command planner. The standalone editor
and MCP servers have separate command sets.

## Shared queries

| CLI | LSP extension | Read-only MCP tool | Arguments |
| --- | --- | --- | --- |
| `search TEXT` | `c100/search` | `c100_search` | `query` |
| `describe ID` | `c100/describe` | `c100_describe` | `id` of a function |
| `examples ID` | `c100/examples` | `c100_examples` | `id` of a module or function |
| `capabilities` | `c100/capabilities` | `c100_capabilities` | None required |

All four accept the optional string `target`. LSP requests use a params
object, for example `{"id":"std.math.midpoint"}`. Discover the supported
requests through `initialize` under `capabilities.experimental.c100`. MCP
uses the same fields in `tools/call` arguments and returns the same record
in `structuredContent`. Public discovery reads the installed library on
disk. Standard LSP hover and go-to-definition also resolve imported library
functions and their documentation. The existing project `check`, `prove` and `index` MCP tools remain
restricted to files under the selected project root.

Search compares case-insensitive alphanumeric terms against qualified
IDs, signatures and adjacent documentation comments. Every term must
match. Results are sorted by qualified ID. Examples include source,
target, revision and the IDs of referenced public functions.

## Freestanding AArch64

Pass the exact triple `aarch64-linux-gnu` to any of the four queries.
For instance, use `{"target":"aarch64-linux-gnu","id":"std.text"}` as
the arguments to `c100_examples` or the parameters to `c100/examples`.
The response identifies the selected target, reports
`"profile":"freestanding"` and has a null `executor`. The only library
capability is `core`. The `runtimeABI` number identifies the toolchain's
ABI revision. To embed an object, use the
[freestanding interface](freestanding.md).

Discovery checks the whole lowered module and its imports with the
freestanding build rules. An async function, floating-point type or
operation, allocation, free or arena rules out the entire unit, even
when unused. Within a compatible module, only exports with a known
`core` capability appear.
This includes mutable byte-slice writers. A search for functions from
the hosted `std.stream` or `std.real` module returns an empty list.
A direct description or example query for those functions reports
`unavailable`.

Each published AArch64 example passes the same entry and instruction
checks as a freestanding build. Its `entry` identifies one of
`i32 main()`, `i32 bytes_main(slice<u8>)` or
`i32 transform_main(slice<u8>, slice_mut<u8>)`. The server skips examples
referencing any unavailable standard library export. Build the returned
source as a relocatable object, for example with

```sh
build/c100 build examples/packet.c100 --target aarch64-linux-gnu --freestanding -o build/packet-arm.o
```

Discovery does not invoke the cross compiler, run target code or probe
the local installation for external build tools. The `index` command
still describes the default host profile.

## Where the information comes from

`c100 index FILE` returns the compiler's schema-1 JSON index. Its
`symbols` preserve byte spans for definitions and references. The
`api` array describes functions in the root module, including private
functions marked with `public: false`. Each stable function ID joins the
module and declaration names. The checked syntax supplies signature,
parameter and result spellings and ordered contract expressions.
Resolved types supply modes, representation, calling convention, layout
and effects. Parameter modes are `value`, `shared`, `exclusive` and
`own`. Callable `kind` is `sync` or `async`. Borrowed
callbacks have mode `shared`, representation `fn_ref` and a 16-byte
layout on x86-64. Calling a borrowed callback consumes its slot's bound.

The `templates` array includes each generic declaration, even when
unused. It lists type parameter names and leaves verification unknown.
The `api` array includes the checked instances. They retain the source
ID and signature. Each instance supplies `typeArguments`, resolved
parameter and result spellings, and the `firstUse` file and byte span.
Call records include both `callerTypeArguments` and `typeArguments`.
Resolved types qualify nominal names and expand aliases, with a limit of
4096 type nodes per display string. Use the checked type system for type
equality. Display strings may omit nested function contracts or abbreviate
large expansions with `...`. The language server shows each declaration
once and includes concrete type arguments on call-site hover.

A tagged result records its `family` and `successType`. For `Option`,
`errors` contains `None`. For `Result`, `errorType` describes the failure
payload and `errors` lists its qualified enum alternatives, or the payload
type itself for other types. For example, the message parser exposes
`std.text.MessageError.Truncated` and `std.text.MessageError.Oversize`.
These entries describe possible normal returns. Runtime traps are separate.

A function's version-2 `effectSummary` separates the declared bound,
inferred body effects and published interface. The atom names are
`alloc`, `external`, `block`, `suspend`, `spawn`, `io`, `clock`, `random`
and `foreign`. The top value is `"unknown"`. An empty
array means the analysis found no effects in its supported vocabulary.
`calls` describes each user-function invocation in the enclosing named
function, including the source expression, dispatch kind and actual
summary consumed by analysis. Direct calls use inferred effects. Indirect
calls use the declared bound of the slot. `target` is null for an
anonymous closure or an indirect call. Layout offsets and sizes are in
bytes. The numeric effect mask in legacy symbol records remains available.

## Async calls and the executor

For async functions, `effectSummary`, `effects` and `pollEffects` describe
execution of the body. Each cold call has a separate `creationEffects`
list for frame storage. Argument expressions incur their own costs.
The current executor allocates a frame dynamically, so `allocation` is
`required` even when `pollAllocation` is `none`. The entry remains a thin
function reference. Its `result` is the value delivered on completion.
Preconditions apply at creation and postconditions at normal completion.

In the root module, `taskEvents` lists suspension, spawning, cancellation
and input operations with source byte spans. Each event carries its
`operationEffects`. An await on a cold task or a spawn also carries
`pollEffects`. The `creation` span points back to the cold call. A later
join waits for the spawned task without charging its body a second time.
Symbols carrying task or join handles have `linear: true`.

The separate `executor` field on the index and discovery responses
describes the hosted cooperative FIFO scheduler, virtual clock, scripted
byte input, optional standard input or file input and cooperative cancellation. An unsupported target has no
executor. The `capabilities` list on the discovery command continues to
describe the installed public library. Running an async program requires
the hosted executor even when all its imports are portable core modules.

## Library records

Public discovery takes only exported functions from compiler-checked
toolchain modules. Contiguous `//` comments immediately above a declaration
supply documentation. References resolved in executable examples determine
which example paths to attach. The integration suite compiles and runs
published examples. Use [`c100 test --examples`](acceptance.md#testing-published-library-examples)
to check the installed host examples with the interpreter. Queries
themselves never execute an example.
A hosted example has a synchronous `i32 main()` or, when there is no
main, an `async i32 example()` entry. In the latter case `examples` adds
`"asyncEntry":"example"` to the sample. Pass `--async example` to run
or build that sample. The default script is empty.

A `verified` function has passed mandatory `#terminates` verification
for its stated contracts in the current compiler. Other functions report
`unknown`. This distinction is separate from target availability. See
[verification](verification.md) for the scope and limits of those claims.
Capability metadata for the portable library describes its requirements.
An operation on a mutable slice can report `core` while retaining
its `external` effect. This rule requires an inferred and published
external effect alone and excludes pointers, closures and arenas.
Calls must resolve directly to synchronous functions with no inferred
effects. This allows the JSON decoder to use pure helpers.
A project function whose external effects do not identify a capability
reports null. The compiler can also recognize cancellation as the only
source of an external effect in an async body. This requires matching
published and inferred effects and excludes pointer operations, mutable
slices, external calls, task edges and closures. The effect stays visible.
Metadata never grants access to resources.

Each function record carries its compiler source `revision`. A discovery
response also carries an `indexRevision` over the target, ABI, resolved
records, documentation and published examples. For queries spanning
multiple modules, `revision` is the index revision. The bootstrap service
rebuilds the catalogue per request. The standalone LSP and MCP servers
keep a startup snapshot. Restart them after changing installed sources.
Identical catalogues for a given target produce the same revision in
[standalone discovery](direct-dist.md#discover-the-installed-standard-library)
and the bootstrap. Use these fingerprints only for comparison.
The installed catalogue accepts up to 1,024 files per directory, 4,096
functions and 64 MiB of combined source and serialized metadata. Each unit
is checked in its own temporary compiler context. An invalid unit fails
the request before a partial list can reach the caller.

Run `python3 tools/test_discovery.py build/c100` for a differential check
against the previous Python host queries, installation tests and
AArch64 CLI, LSP and MCP comparisons.

Run `python3 tools/test_service.py build/c100` to compare all three
interfaces, test unavailable queries and compile the published examples.

## Capability errors in imports

[Portable transport callbacks](../examples/partial.c100) in `std.net`
and [DNS wire operations](../examples/wire.c100) in `std.dns` work
without a socket capability. The hosted async profile accepts
[one connected TCP input](tcp.md) through `--input-tcp`.
The standalone compiler also supports an explicit [loopback grant](seed-platform.md).
An unavailable standard module reports E0200 at the import, with
the requested triple and hosted or freestanding profile. The
diagnostic distinguishes host facilities from portable alternatives.
`std.http` and `std.ws` can parse buffers provided by the embedder.
Neither opens sockets. Only a hosted async run can use `--input-file`.

An installed module requiring the task runtime, such as `std.stream`,
reports E0600 on freestanding targets. A synchronous `bytes_main` can
instead call `std.text.parse_message` on bytes supplied by the host.
The [target regression](../tools/test_target.py) compares check, lock and
build diagnostics on indirect imports to both supported targets.
