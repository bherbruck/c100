# Discovering C100 functions

The stage-zero compiler resolves the installed standard library and its
examples locally. The CLI, language server and MCP server use the same
query implementation. Run these commands after `make` from the repository
root. Discovery needs Python 3 and the compiler. Clang is only needed to
build native examples.

```sh
build/c100 capabilities --json
build/c100 search "empty slice" --json
build/c100 describe std.slice.is_empty --json
build/c100 examples std.math --json
build/c100 index examples/modules.c100
build/c100 capabilities --target wasm32 --json
```

The last query intentionally exits 1. Its report says `unavailable` and
lists supported targets. The shipped profile is `x86_64-pc-linux-gnu`.
There is no implicit fallback, network lookup or hosted service. A search
with no matches succeeds with an empty array. An unknown qualified ID
produces an availability error. Omit `--json` for plain text.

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

## Where the information comes from

`c100 index FILE` returns the compiler's schema-1 JSON index. Its
`symbols` preserve byte spans for definitions and references. The
`api` array describes functions in the root module, including private
functions marked with `public: false`. Each stable function ID joins the
module and declaration names. The checked syntax supplies signature,
parameter and result spellings and ordered contract expressions.
Resolved types supply modes, representation, calling convention, layout
and effects. Parameter modes are `value`, `shared`, `exclusive` and
`own`. All currently supported functions are synchronous. Type argument
and typed error lists are empty in this profile.

A function's `effectSummary` separates the declared bound, inferred body
effects and published interface. The top value is `"unknown"`. An empty
array means the analysis found no effects in its supported vocabulary.
`calls` describes each user-function invocation in the enclosing named
function, including the source expression, dispatch kind and actual
summary consumed by analysis. Direct calls use inferred effects. Indirect
calls use the declared bound of the slot. `target` is null for an
anonymous closure or an indirect call. Layout offsets and sizes are in
bytes. The numeric effect mask in legacy symbol records remains available.

Public discovery takes only exported functions from compiler-checked
toolchain modules. Contiguous `//` comments immediately above a declaration
supply documentation. References resolved in executable examples determine
which example paths to attach. The integration suite compiles and runs
published examples. Queries themselves never execute an example.

A `verified` function has passed mandatory `#terminates` verification
for its stated contracts in the current compiler. Other functions report
`unknown`. This distinction is separate from target availability. See
[verification](verification.md) for the scope and limits of those claims.
Capability metadata for the portable library describes its requirements.
A project function whose external effects do not identify a capability
reports null. Metadata never grants access to resources.

Each function record carries its compiler source `revision`. A discovery
response also carries an `indexRevision` over the target, ABI, resolved
records, documentation and published examples. For queries spanning
multiple modules, `revision` is the index revision. The service rebuilds
the catalogue per request so a signature, ownership mode, effect, contract
or availability change cannot leave a stale registry. These fingerprints
are for comparison only.

Run `python3 tools/test_service.py build/c100` to compare all three
interfaces, test unavailable queries and compile the published examples.
