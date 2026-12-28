# C100 language server

Configure the editor command with the absolute path to `build/c100` and
one argument, `lsp`. The compiler locates the installed tools and library
relative to itself. Keep that layout together. The server reads JSON-RPC
messages on stdin and writes Content-Length framed replies to stdout.
It runs without Python, Make or Clang.

## Documents and queries

* Send `initialize`, then `textDocument/didOpen` with a local
  `file:///` URI, a signed 32-bit version and the full source. An
  unsaved file need not exist on disk.
* The server advertises incremental sync (`textDocumentSync` value 2).
  Send a nonempty `contentChanges` array in `textDocument/didChange`
  with a newer version. Older and equal versions are ignored. Use
  `textDocument/didClose` to forget the buffer and clear diagnostics.
* Diagnostics use the same codes and messages as the compiler. Source
  errors replace the open text and publish diagnostics. A failing check
  can leave the symbol index empty. Locations use zero-based lines and
  [UTF-16 code units](position.md). Columns beyond the end of the line
  clamp to that line's end. Splitting a surrogate pair is an error.
* `documentSymbol`, `hover`, `definition` and `references` operate on
  checked source. Definitions can lead to an imported module. References
  are limited to the open document and honor `includeDeclaration`.
  Imports come from disk relative to that document and from the installed
  standard library. Other unsaved buffers are independent.
* [Discovery](discovery.md) exposes the same four read-only queries as
  the CLI. Finish with `shutdown` and the `exit` notification.

## Applying a batch

The server applies changes in array order. Each `range` starts at the
inclusive `start` and ends immediately before `end` in the text produced
by the **preceding** change. An empty range inserts text. Empty `text`
deletes a range. Omitting `range` replaces the entire document. Either
form can appear anywhere in the same array.

For example, if the second line reads `i32 f(){return 1;}`, this update
renames the function and then changes its return value. The second range
accounts for the longer name.

```json
{
  "textDocument": {"uri": "file:///project/demo.c100", "version": 2},
  "contentChanges": [
    {"range": {"start": {"line": 1, "character": 4}, "end": {"line": 1, "character": 5}}, "text": "answer"},
    {"range": {"start": {"line": 1, "character": 20}, "end": {"line": 1, "character": 21}}, "text": "42"}
  ]
}
```

Both endpoints require integer `line` and `character` values from 0
through 2,147,483,647. The start must precede or equal the end before
clamping. A line beyond the document clamps to EOF. Columns count
UTF-16 units and clamp before the line terminator. CRLF forms one line
break. The optional deprecated `rangeLength` requires a range and must
equal the number of UTF-16 units removed, counting both units in CRLF.

The server checks the final source once and publishes one diagnostic
list for the new version. If any change is malformed, splits a surrogate
pair or exceeds a staging limit, the entire batch is discarded and the
server sends `window/logMessage`. The previous text and version remain
available. A client can retry that version with a full replacement.
Ordinary source diagnostics are part of a successful update.

## Implementation and limits

The [C100 handler](../tools/lsp.c100) reads the JSON request, recognizes
methods, validates and sequences change sets, converts query positions
and selects declarations and references. The [host adapter](../bootstrap/lsp.c)
handles framing, buffers and versions, calls the compiler with an in-memory
root and serializes replies. Its UTF-16 scanner handles both edit boundaries
and output position tables. The editor uses the
[same index traversal](../bootstrap/index.c) as the CLI. It never
runs the project. Use trusted trees and clients, as they control local
file paths and imports.

Between requests the server retains one successful document snapshot and
a pool of cleared compiler allocation blocks. Together they use at most
64 MiB of arena storage. The pool holds at most 24 MiB, accepts only
standard blocks, and is emptied on document close and server exit. One
server owns the pool. Recycled blocks contain no saved syntax or bindings.
Subsequent edits and symbol queries for the retained URI
use the [live compiler](live.md) to validate cached syntax, semantic results,
proofs and IR. The server rereads imports from disk on every request.
A source error preserves the last successful baseline for the repair,
while diagnostics and queries refer to the current buffer. Closing the
document discards its baseline. Successfully checked updates include
`params.c100` in the diagnostic notification with `syntax_reused`,
`semantic_reused`, `semantic_checked`, `proof_reused` and `reused` (IR bodies).
See the [compiler edit timings](../bench/editor-results.md).

For frames of at least 4,096 bytes, the C100 handler looks in the first
2,048 bytes for a literal `"text"` key and an opening quote. It can decode
one large value in advance. The adapter copies ASCII runs and the handler
validates UTF-8 scalars and simple escapes. Unicode escapes, malformed
strings and other layouts use the ordinary decoder. After a successful
decode, the parser checks the complete envelope with an empty string at
the original position. Only a text field at that byte offset can take
the saved value. Each frame has its own buffer and prefetch instruction
budget of four billion. See the [paired measurements](../bench/editor-comparison.md).

The service keeps at most 64 documents and 16 MiB of decoded source text, with
2,000,000 bytes per document including intermediate edits. A batch
allows up to 1,024 changes and a total of 64 MiB of input snapshots,
counting the document size in UTF-8 bytes before each change. A frame
may contain at most 2,000,000 bytes including JSON escapes, with up to
31 header lines of at most 4,095 bytes each. Paths and query strings
use at most 4,096 decoded bytes. The index accepts 200,000 occurrences
before deduplication. Request parsing and symbol filtering have budgets
of four billion and three billion interpreter instructions respectively.
Malformed JSON returns a protocol error without losing the next frame.
An invalid length, truncated body or oversized frame ends the connection
with status 2. An exit notification before shutdown returns status 1.

Run `python3 tools/test_lsp.py build/c100` to check interactive framing,
malformed messages, Unicode edit batches, rollback, stale versions, unsaved files,
references and navigation with an empty server PATH.
