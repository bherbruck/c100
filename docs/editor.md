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
* Send full replacements in `textDocument/didChange`. An update with an
  older or equal version is ignored. Every change in a batch must contain
  complete text. A ranged update is rejected and leaves the previous
  text and version available. Use `textDocument/didClose` to forget the
  buffer and clear published diagnostics.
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

## Implementation and limits

The [C100 handler](../tools/lsp.c100) reads the JSON request, recognizes
methods, validates change sets, converts query positions and selects
declarations and references. The [host adapter](../bootstrap/lsp.c)
handles framing, buffers and versions, calls the compiler with an in-memory
root, builds an output position table and serializes replies. The editor
uses the [same index traversal](../bootstrap/index.c) as the CLI. It never
runs the project. Use trusted trees and clients, as they control local
file paths and imports.

Each document request builds a fresh checked snapshot. The service
keeps at most 64 documents and 16 MiB of decoded source text. A frame
may contain at most 2,000,000 bytes including JSON escapes, with up to
31 header lines of at most 4,095 bytes each. Paths and query strings
use at most 4,096 decoded bytes. The index accepts 200,000 occurrences
before deduplication. Request parsing and symbol filtering have budgets
of four billion and three billion interpreter instructions respectively.
Malformed JSON returns a protocol error without losing the next frame.
An invalid length, truncated body or oversized frame ends the connection
with status 2. An exit notification before shutdown returns status 1.

Run `python3 tools/test_lsp.py build/c100` to check interactive framing,
malformed messages, Unicode coordinates, stale versions, unsaved files,
references and navigation with an empty server PATH.
