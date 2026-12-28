# Standalone read-only MCP in C100

The [editor executable](../tools/editor.c100) has a separate MCP mode
for checking a source file, listing its functions, replaying a named
proof and discovering the server's own tools. It shares the LSP JSON
parser. A pinned [direct compiler](direct-dist.md) handles each compiler
query. No stage-zero compiler, build tool or script interpreter is needed
to serve requests.

## Installed commands

Start `bin/c100 mcp ROOT` from an extracted direct package. Omitting
ROOT selects the current directory. For one checked function index
use `bin/c100 index examples/midpoint.c100`.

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
{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"c100_prove","arguments":{"file":"examples/midpoint.c100","function":"midpoint"}}}
REQUESTS
```

Use one UTF-8 JSON-RPC 2.0 object per line. The server advertises MCP
2025-06-18, supports `ping` and handles calls sequentially. It preserves
string and integer IDs and ignores notifications. Each tool returns a
JSON report in `structuredContent` and its equivalent text in `content`.
A compiler rejection sets `isError`. JSON-RPC errors distinguish invalid
arguments, including inaccessible files, from checker failures.

## Direct profile

| Tool | Required strings | Result |
| --- | --- | --- |
| `c100_check` | `file` | Single-module `--check` and first diagnostic code with byte span |
| `c100_index` | `file` | Checked module name and ordinary function declarations, with half-open UTF-8 byte spans |
| `c100_prove` | `file`, `function` | Issue and replay an ordered-quotient-v1 certificate against the same snapshot |
| `c100_search` | `query` | ASCII case-insensitive substring search of server tool names and descriptions |
| `c100_describe` | `id` | Input schema and description of a tool such as `c100_prove` |
| `c100_examples` | `id` | Sample arguments for the named tool |
| `c100_capabilities` | none | This server's target, limits and tool list |

The raw `c100-ir --symbols < file.c100` command emits the same function
index after all checks succeed. It omits references, types, generic
templates and private specializations. A rejected source produces no
partial index. Proof requests require an ASCII identifier of at most 127
bytes. A successful report covers one typed function and explicitly
excludes whole-program and native-code verification.

The [stage-zero server](mcp.md) also supports project imports, a richer
symbol index, general proof queries and installed library discovery.
This profile accepts no target override. Discovery describes only this
server. All project queries use a single file, with no import resolution
or access to installed packages.

## Authority and limits

Use a stable trusted project tree, a trusted checker and Linux x86-64
with `openat2`, `memfd_create`, `CLOSE_RANGE_CLOEXEC` and `execveat`.
Startup pins the root directory and executable by file descriptor.
Neither final path component may be a symlink. No client message can
select or replace those descriptors. Requests accept relative regular
`.c100` paths up to 4,095 bytes. Absolute paths, empty components,
`.`, `..`, backslashes, symlinks and crossing mounts are refused.
The host uses `RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS | RESOLVE_NO_XDEV`
with no fallback. It reads a snapshot of at most 2,000,000 bytes.
Descriptor pinning does not prevent in-place edits or protect against
malicious hard links. Isolate untrusted projects separately.

The child uses anonymous files, an empty environment, a 20-second alarm
and a fixed action selected from `--check`, `--symbols`, `--certify` and
`--replay-proof`. Only the last two receive a validated function name.
The server never runs project programs or writes project files.

Each request is limited to 65,536 bytes before LF, 64 JSON nesting
levels and 4,096 decoded bytes per ID or tool argument. The final line
may omit LF. Checked index and proof reports must be compact JSON below
400,000 bytes. Replay input including separator and certificate must fit
the 2,000,000-byte source limit. Exceeding a child report or replay
budget returns an error without claiming success.

## Verification

```sh
python3 tools/test_seed_mcp.py --stream "$C100_IR" --zero build/c100 --trace
```

The suite builds the service at LLVM levels 0 and 2 and exercises all
seven tools, malformed and oversized lines, denied paths, root and
checker replacement after startup and indexing the actual compiler.
Optional `--zero` compares the shared subset with stage zero. Optional
`--trace` checks the process and file syscall boundary with strace.
