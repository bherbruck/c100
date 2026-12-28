# Standalone editor diagnostics and navigation in C100

[The editor](../tools/editor.c100) implements a stdio Language Server
Protocol subset for unsaved C100 entry buffers. It owns JSON-RPC
framing, request parsing, UTF-16 positions, incremental edits, versions,
diagnostic caching and response formatting. A pinned [direct compiler](direct-dist.md)
checks changed document text. The two static Linux x86-64 executables
need no stage-zero compiler, C runtime, script interpreter or build tools
while serving requests.

## Launch the installed server

In the extracted direct package, configure your editor to run
`bin/c100 lsp` over stdio. The launcher always supplies the
adjacent compiler as the checker. For imports use `bin/c100 lsp ROOT`
with one explicit project directory. It also grants access to the
installed standard library. To edit a project's `main.c100` with
entry checks and optional dependency locks, use
[`bin/c100 lsp --project DIR`](#editing-a-project-entry).

## Editing a project entry

For a locked session, generate an entry lock once and start the server
with the resulting directory. For an unlocked session, omit the first
command and the `--locked` option and its argument.

```sh
bin/c100 lock --project examples/project --entry -o editor-pins
bin/c100 lsp --project examples/project --locked editor-pins
```

The launcher pins the project, installation and optional lock directories.
Startup requires a regular `main.c100` within the document byte limit,
valid UTF-8 without a BOM, NUL or bare carriage return, and a regular
`main.c100.lock` when locked. Syntax errors can be repaired in the editor.
Open only the canonical absolute file URI for `DIR/main.c100`. Use the
physical directory path and uppercase percent escapes for UTF-8 bytes
outside letters, digits, slash and `-._~`.

The unsaved text replaces the root, including its import list. Each
accepted edit, diagnostic pull and navigation query checks the entry
signature, mandatory proofs and current on-disk dependencies. Locked
checks compare the complete entry lock against the selected graph.
A mismatch yields `E0304`. The saved entry's device and inode remain its
identity, so imports through a hard link to it fail with `E0303`.
The standalone reader rejects symlinks beneath the directory grants,
including aliases to the entry. The server never runs `main` or writes
sources or locks.

When the compiler points to a dependency, the main diagnostic uses an
empty range at the start of the entry. Its `relatedInformation` contains
the actual file URI, UTF-16 range and diagnostic message. An error on
the entry's own import clause keeps that clause's range. Save a changed
dependency and request `textDocument/diagnostic` to get a fresh report.
Navigation queries also pick up saved changes without reopening the entry.

The checker reopens the saved entry and optional lock relative to the
pinned directories. It records successful and failed file probes, then
rechecks their status and file metadata before returning a result.
The server also rechecks the directory identities before and after each
check. A detected concurrent change, unavailable entry or lock, or a
mismatched query version returns `-32801`. Retry after the inputs
stabilize. An accepted edit retains its text and version even on an
availability failure and publishes a diagnostic. Keep the project and
toolchain trusted. A change after the final probe can escape detection.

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

## Read-only project mode

For independent buffers, the raw server accepts a source directory and an
optional trusted installation directory containing `std/`. For example,
with the installation extracted in `$C100_HOME`, launch it using

```sh
build/c100-lsp --stdio "$C100_IR" "$PWD" "$C100_HOME"
```

Omitting both directories keeps the disk-free document mode. Supplying
only the source directory allows local imports. A client-supplied URI,
`rootUri` or workspace setting cannot grant a directory. Open documents
provide unsaved **entry** text. Each document gets checked as an
independent root. Its dependencies come from disk, even if another open
document has unsaved edits to that dependency. Save dependencies and
request `textDocument/diagnostic` to refresh their effects on an entry.

Project mode always checks opens, accepted edits and diagnostic pulls
against the current files. It skips the single-document undo cache
because dependencies can change without any change to the entry text.
In `lsp ROOT`, a diagnostic from an imported file points at the direct
import through which the compiler first reached the failing file.
Its message begins with `Imported module`. Use `lsp --project DIR` for
locations in imported files. Entry diagnostics retain their exact ranges.
There is no filesystem watcher or cross-document publication.

Project checks use the [same pinned roots and import limits](seed-mcp.md#authority-and-limits)
as MCP. The checker child receives a private entry snapshot on stdin,
project directory descriptor 3 and optional installation directory
descriptor 4, with a fixed checker operation and a 20-second alarm.
The entry profile adds a fixed `--entry` or `--locked` switch, with
descriptor 5 for the lock directory when locked. No client-selected
path becomes a command argument.

## Supported requests

Initialization advertises incremental synchronization, UTF-16 positions
and per-document pull diagnostics. The server handles `initialize`,
`initialized`, `shutdown`, `exit`, `textDocument/didOpen`,
`textDocument/didChange`, `textDocument/didClose` and
`textDocument/diagnostic`. Opening or changing a document publishes the
current diagnostics. Closing discards the document and clears them.
Each URI identifies an in-memory buffer. The server derives no file
paths from client URIs.

An edit batch applies its changes in order. Each range refers to the
result of the preceding change. A full replacement resets the text.
Invalid ranges, positions splitting a surrogate pair, mismatched
`rangeLength` and budget failures reject the whole batch. Positions
beyond the line or document clamp to its end. Stale versions are ignored.

In single-document mode the server retains current diagnostics and
one previous clean text for exact undo or repair. The
`params.c100.diagnostic_reused` field in a diagnostic notification
reports byte-identical reuse. Repeated requests for current diagnostics
do not recheck source. On any other edit the checker runs a full
`--check` in a new child. It returns the first error with its code and
byte span. The server maps that span to UTF-16 and supplies a short
message. A checker execution failure yields an infrastructure diagnostic
and cannot populate the success cache.

## Navigation in unsaved documents

Once the source checks successfully, the editor resolves names using
the compiler's bindings and original byte spans. Equal spellings in
different scopes keep their own declaration identities. Results use
UTF-16 coordinates relative to each file.

| Request | Result |
| --- | --- |
| `textDocument/documentSymbol` | Flat outline of root functions, constants, structs, enums and type aliases, with declaration and name ranges |
| `textDocument/definition` | Full declaration range of a bound name |
| `textDocument/references` | Bound uses in source order, with the full declaration when `context.includeDeclaration` is true |
| `textDocument/hover` | Plain-text declaration prefix through the selected name, with a range on the occurrence under the cursor |

Navigation also covers parameters, locals, fields and enum members.
Hover preserves the written type, including `auto`. It does not expand
inferred types or include documentation comments. If the document
fails checking or the position is unbound, hover returns `null` and
the other requests return empty lists. Synthetic declarations and
references in uninstantiated generic bodies may have no recorded binding.

With `lsp --project DIR`, select the member name in a qualified use such
as `lib.answer`. Definition opens the imported declaration, and hover
shows its prefix. References include bound uses in the entry followed
by uses in the checked dependencies, in first-visit order. The outline
still lists only entry declarations. Both local and installed `std.*`
modules use their physical directory paths. The editor only accepts
queries about the unsaved entry. The independent-buffer mode `lsp ROOT`
still returns locations within the queried buffer only.

The server keeps one checked navigation result for a single-document
version until another compiler request, close or version change. Project
queries always recheck dependencies. The compiler emits a private binary
table of declaration ranges and uses linked to declaring name offsets.
For entry queries the checker includes the original dependency bytes
and relative module paths from the same snapshot. Diagnostics include
only the affected dependency. The editor validates file boundaries,
identifier paths and record bounds before using them. It never opens a
path from this metadata. It indexes line and column positions every 256
source bytes, resetting the counts at each file boundary. This avoids rescanning the entire source for
each outline item. A checker failure or response budget failure returns
a JSON-RPC error without publishing a partial list.

The standalone service can return references across the checked graph.
It selects the member name in a qualified call, where the
[stage-zero server](editor.md) may highlight the whole qualified use.
Hover text and diagnostic wording may differ. There are no workspace
diagnostics or function-level incremental semantic checks.

## Limits and process boundary

The server accepts up to 64 documents, 16 MiB of open source in total,
2,000,000 bytes per frame or document, and 4,096 decoded bytes per URI
or request ID. JSON nesting is bounded at 64 and token count at 262,143.
A batch may contain up to 1,024 changes with at most 64 MiB of cumulative
pre-edit snapshots. A malformed JSON payload consumes one known-length
frame. Invalid framing stops the server with status 2. Navigation accepts
a compiler table up to 4 MiB and declaration names up to 4,096 bytes.
Entry responses including the dependency snapshot are capped at 8 MiB.
Outlines and reference lists stop with an error if another item is
needed after the response has passed 900,000 bytes.

In either mode the [compiler host](../compiler/seed.c100) binds the byte store,
stdio and fixed checker operations. It opens the checker before reading any
requests. Linux `memfd_create` supplies anonymous input and diagnostic
files. The child redirects standard streams, marks other descriptors
close-on-exec with `close_range` and executes the pinned file descriptor
with `execveat` and an empty environment. Single-document requests use
`--check` and `--navigation`. The project equivalents are `--editor-check`
and `--project-navigation`. No client text enters the argument vector.
The parent waits for that child and closes both temporary files.
Use a Linux kernel supporting `CLOSE_RANGE_CLOEXEC`. The checker is
trusted and synchronous. The single-document mode has no child timeout.
Neither mode provides a sandbox for an untrusted checker.

## Verification

```sh
python3 tools/test_seed_editor.py --stream "$C100_IR" --zero build/c100 --trace --large
```

The suite builds at LLC levels 0 and 2. The optional `--zero` compares
diagnostics and shared navigation cases with the stage-zero server.
Entry tests exercise relative launches, transitive diagnostics, local
and installed navigation, lock changes, concurrent edits using Linux
file leases and recovery from unavailable inputs.
The optional
`--trace` uses strace to verify the pinned executable, fixed arguments,
process count, project reads and reuse across an edit and repair.
The optional `--large` runs all four navigation requests on the compiler's
actual source, introduces an unresolved name and repairs it.
