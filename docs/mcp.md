# Read-only MCP server

The [standalone MCP server](seed-mcp.md) also supports project entry
locks, named proof replay and certificate coverage.

Run `build/c100 mcp [ROOT]` over stdio. ROOT defaults to the working
directory. Use a trusted, stable project tree. The service exposes seven
queries and does not run project programs, invoke a shell or write files.

```sh
build/c100 mcp . <<'REQUESTS'
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"demo","version":"1"}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"c100_check","arguments":{"file":"examples/midpoint.c100"}}}
REQUESTS
```

The server advertises protocol version 2025-06-18. Send one UTF-8
JSON-RPC 2.0 object per line. It accepts string and integer request IDs,
echoes their original spelling and skips notifications. It handles
`initialize`, `ping`, `tools/list` and `tools/call` sequentially.
Successful calls include the compiler report in `structuredContent` and
its JSON text in `content`. A compiler rejection sets `isError`. Invalid
requests receive JSON-RPC errors and the stream remains usable.

| Tool | Required string | Optional string |
| --- | --- | --- |
| `c100_check`, `c100_prove`, `c100_index` | `file` | |
| `c100_search` | `query` | `target` |
| `c100_describe`, `c100_examples` | `id` | `target` |
| `c100_capabilities` | | `target` |

The [C100 handler](../tools/mcp.c100) checks [JSON](json.md), resolves
methods and validates arguments. The [adapter](../bootstrap/mcp.c)
loads that handler once per connection, reads lines, supplies the fixed
method and field names and serializes replies. It resolves project file
paths to regular `.c100` files inside ROOT. Each query starts the same
compiler in a child process with fixed command choices. Project queries
pass ROOT to the resolver. [Discovery](discovery.md) uses installed
modules and examples. Use separate OS isolation for untrusted projects.

Input lines are limited to 65,536 bytes. Decoded names and tool arguments
use a 4,096-byte scratch buffer. Request handling has a budget of 200
million interpreter instructions. Each child gets a 20-second alarm and
a 16 MiB compiler report limit. The reply contains both text and
structured representations and can be larger than that report.
