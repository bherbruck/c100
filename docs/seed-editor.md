# Standalone editor diagnostics in C100

[The editor](../tools/editor.c100) implements a stdio Language Server
Protocol subset for unsaved, single-module C100 source. It owns JSON-RPC
framing, request parsing, UTF-16 positions, incremental edits, versions,
diagnostic caching and response formatting. A pinned [direct compiler](direct-dist.md)
checks changed document text. The two static Linux x86-64 executables
need no stage-zero compiler, C runtime, script interpreter or build tools
while serving requests.

## Launch the installed server

In the extracted direct package, configure your editor to run
`bin/c100 lsp` over stdio. The launcher always supplies the
adjacent compiler as the checker. Extra arguments are rejected.

## Build and launch from source

From the checkout root, set `C100_IR` to the absolute path of a trusted
`bin/c100-ir` with the editor host bindings. Build the standalone editor
once with

```sh
mkdir -p build
"$C100_IR" --compiler < tools/editor.c100 > build/editor.ll
llc -O=2 -filetype=obj -o build/editor.o build/editor.ll
ld -static -e _start --build-id=none --fatal-warnings -o build/c100-lsp build/editor.o
build/c100-lsp --stdio "$C100_IR"
```

The final line waits for framed messages on stdin. Configure an editor
to launch the absolute path of `build/c100-lsp` with the two arguments
`--stdio` and the absolute path of the trusted checker. The executable
path is a host grant. Never derive it from a document, repository setting
or client request. Use a trusted regular executable and stable directories.
The final component cannot be a symlink. Restart the server to select a
new checker after replacing the executable.

## Supported requests

Initialization advertises incremental synchronization, UTF-16 positions
and per-document pull diagnostics. The server handles `initialize`,
`initialized`, `shutdown`, `exit`, `textDocument/didOpen`,
`textDocument/didChange`, `textDocument/didClose` and
`textDocument/diagnostic`. Opening or changing a document publishes the
current diagnostics. Closing discards the document and clears them.
Each URI identifies an in-memory buffer. The server never opens the file
named by the URI.

An edit batch applies its changes in order. Each range refers to the
result of the preceding change. A full replacement resets the text.
Invalid ranges, positions splitting a surrogate pair, mismatched
`rangeLength` and budget failures reject the whole batch. Positions
beyond the line or document clamp to its end. Stale versions are ignored.

The server retains the current diagnostics of every open document and
one previous clean text for exact undo or repair. The
`params.c100.diagnostic_reused` field in a diagnostic notification
reports byte-identical reuse. Repeated requests for current diagnostics
do not recheck source. On any other edit the checker runs a full
`--check` in a new child. It returns the first error with its code and
byte span. The server maps that span to UTF-16 and supplies a short
message. A checker execution failure yields an infrastructure diagnostic
and cannot populate the success cache.

This profile has no project imports, symbol index, hover, definitions,
references, workspace diagnostics or function-level incremental semantic
checking. The [stage-zero server](editor.md) supports richer queries and
project overlays. Do not rely on identical diagnostic wording or all
diagnostics when a file contains multiple errors.

## Limits and process boundary

The server accepts up to 64 documents, 16 MiB of open source in total,
2,000,000 bytes per frame or document, and 4,096 decoded bytes per URI
or request ID. JSON nesting is bounded at 64 and token count at 262,143.
A batch may contain up to 1,024 changes with at most 64 MiB of cumulative
pre-edit snapshots. A malformed JSON payload consumes one known-length
frame. Invalid framing stops the server with status 2.

The [compiler host](../compiler/seed.c100) binds the editor's byte store,
stdio and fixed checker action. It opens the checker before reading any
requests. Linux `memfd_create` supplies anonymous input and diagnostic
files. The child redirects standard streams, marks other descriptors
close-on-exec with `close_range` and executes the pinned file descriptor
with `execveat`, an empty environment and the single option `--check`.
The parent waits for that child and closes both temporary files.
Use a Linux kernel supporting `CLOSE_RANGE_CLOEXEC`. The checker is
trusted and synchronous. These process boundaries provide no timeout or
sandbox for an untrusted checker.

## Verification

```sh
python3 tools/test_seed_editor.py --stream "$C100_IR" --zero build/c100 --trace --large
```

The suite builds at LLC levels 0 and 2. The optional `--zero` compares
diagnostic codes and ranges with the stage-zero server. The optional
`--trace` uses strace to verify the pinned executable, fixed arguments,
process count and reuse across an edit and repair. The optional `--large`
opens the actual compiler, introduces an unresolved name and repairs it.
