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

The installed C100 planner selects the service and its directory grants
before starting library discovery. Without a root, LSP checks open buffers
only. An explicit root enables project imports. Both the root and any
lock directory must be readable directories whose final component is
not a symlink, even with trailing slashes. Prefix a literal `-` or a
relative name beginning with `--` with `./`, for example `./--project`.

## Discover the installed library

All installed `bin/c100 lsp` modes advertise schema 1 under
`capabilities.experimental.c100` in the `initialize` response. Each
request returns the corresponding [CLI JSON object](direct-dist.md)
in `result`. Use an object for `params`.

| Method | Required parameter | Example |
| --- | --- | --- |
| `c100/search` | `query` | `{"query":"empty slice borrowed"}` |
| `c100/describe` | `id` | `{"id":"std.slice.is_empty"}` |
| `c100/examples` | `id` | `{"id":"std.math"}` |
| `c100/capabilities` | None | `{"target":"aarch64-linux-gnu"}` |

All four accept an optional `target` for the current request. The default
is `x86_64-pc-linux-gnu`. The freestanding `aarch64-linux-gnu` view has its
own filtered exports, examples and revision. Missing IDs and unsupported
targets return `ok:false` with an explanation. Empty search results are
successful. Each argument must be nonblank UTF-8 without NUL and fit in
4,096 decoded bytes. Invalid types, extra keys and duplicate arguments
return JSON-RPC error `-32602`.

The installed launcher checks its own library and examples once at
startup. The planner prepares both views from that scan, using the same
rows as MCP and the CLI. An incomplete scan or invalid startup frame
stops launch. The editor reads one private frame of at most 400,000
bytes on descriptor 9 and closes it before reading requests. Queries
use only that immutable snapshot. They do not open files, start workers,
execute examples or grant access to imports. Restart the server after
changing installed sources. Unsaved buffers and project lock refreshes
remain independent of discovery.

The low-level `c100-lsp --stdio` commands below skip the scan. They omit
the experimental capability and return `-32601` for discovery requests.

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

The checked C100 `entryGrant` policy selects the server mode after the
launcher pins the project and installation directories. An entry server
may add a lock directory. The editor can also select a graph without
an entry. That mode accepts no lock directory and is unavailable to MCP.

The checked C100 `entryOpen` policy records each attempted open for the
snapshot, including a missing file, then verifies that the descriptor
refers to a regular file. The Linux adapter enforces the directory and
symlink restrictions during the open. The `entryChild` policy publishes
the source and requested pin together. If either check fails, it closes
the descriptors acquired for that attempt before reporting failure.

The unsaved text replaces the root, including its import list. Each
accepted edit, diagnostic pull and navigation query checks the entry
signature, mandatory proofs and current on-disk dependencies. Locked
checks compare the complete entry lock against the selected graph.
A mismatch yields `E0304`. If the root has no `main`, the entry server
reports `E0301` with `Missing i32 main()` at byte zero. Syntax and
declaration errors take precedence. Initializer, contract and body
type errors are checked after entry selection. An imported function
named `main` cannot supply the root entry. A library opened with
`lsp ROOT` still needs no entry point.

The saved entry's device and inode remain its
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
Before and after each check, the server reopens the project and
installation directories and any lock directory. Each must still match
the pinned device and inode. The server closes the temporary descriptors
and keeps the original grants. Failure to inspect or close a temporary
descriptor invalidates that check. A detected concurrent change,
unavailable entry or lock, or a mismatched query version returns
`-32801`. Retry after the inputs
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

Use `bin/c100 lsp ROOT` to edit multiple independent buffers and follow
definitions into project imports and the standard library. This works on
modules without a `main` function. No saved entry is required. To start
the raw server with equivalent grants, use physical absolute paths for
the source directory and installation containing `std/`.

```sh
build/c100-lsp --stdio "$C100_IR" "$(pwd -P)" "$C100_HOME" --graph
```

A client-supplied URI, `rootUri` or workspace setting cannot grant a
directory. The compiler checks each document as an independent root.
All local import names resolve under the specified `ROOT`. By default
they come from disk even when another buffer has unsaved edits.
Save dependencies and request `textDocument/diagnostic` to refresh
their effects on an entry.

### Checking unsaved imports

For `bin/c100 lsp ROOT` and the raw `--graph` profile, clients can
select unsaved local imports for the lifetime of one server. Send
the following in the first `initialize` request's `params`.

```json
{"initializationOptions":{"c100":{"openImports":true}}}
```

Check for `capabilities.experimental.c100.openImports` set to `true`
before relying on the feature. This extension requires a matching
installed editor and compiler. The disk-free, legacy, `--project` and
`--locked` profiles reject the opt-in with `-32602`. An initialized
session cannot change its selection.

Every buffer in this mode needs its canonical file URI beneath the
launcher root. Use one ASCII identifier per path component and the
`.c100` extension, for example `file:///src/app/pkg/lib.c100` for
`import pkg.lib;` under `/src/app`. The server percent-encodes the
physical root. It rejects escapes in the relative path, empty or dot
components and the reserved `std/` directory. An independent root can
be absent on disk until another module imports it. To read a dirty
import, the checker must first open an existing regular file through
its usual constrained directory lookup. The same shadow, alias and
stability checks apply whether its contents come from disk or from
an open document.

Each query uses the latest accepted versions of all matching buffers,
including transitive imports. An invalid open dependency can invalidate
its callers. A close restores disk lookup. Request diagnostics or
navigation again on callers after updating a dependency. The server
does not broadcast results to other documents. A failed edit batch
leaves the previous version and bytes available. No operation writes
the buffers to disk.

Project mode always checks opens, accepted edits and diagnostic pulls
against the current files. It skips the single-document undo cache
because dependencies can change without any change to the entry text.
Like the locked entry profile, `lsp ROOT` includes the affected dependency
URI and UTF-16 span in `relatedInformation`. It checks file metadata,
failed probes and directory identities again before returning a result.
A detected concurrent edit or directory replacement returns `-32801`
on queries. Retry when the inputs stabilize. There is no background
filesystem watcher or cross-document publication.

The raw server still accepts one or both directories without `--graph`.
In this profile navigation stays within each buffer, and imported errors
point at its direct import clause. With only the source directory, it
can resolve local imports. Omit both directories and `--graph` to keep
the disk-free document mode.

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
beyond the line or document clamp to its end. The server rejects
reversed ranges before clamping, including two positions past the end
of the same line. An empty insertion still counts toward the change
and work limits.

Document versions accept signed decimal integers from `-2147483648` to
`2147483647`. Each edit must advance the version, including when crossing
zero. Older and equal versions are ignored. A malformed or out-of-range
version rejects the update and leaves the previous document available.
Queries may omit the version. A malformed query version returns
`-32602`, while a valid but stale version in project mode returns
`-32801`. Line, character and range length values remain nonnegative.

In disk-free mode the server retains current diagnostics and one
previous clean text for exact undo or repair. The
`params.c100.diagnostic_reused` field reports whether the editor
answered without a new check. Repeated requests for current diagnostics
can reuse errors as well as successful results.

A changed buffer can also reuse its current **clean** diagnostic when
only whitespace or comments changed. The editor walks the two complete
UTF-8 snapshots, comparing code bytes exactly and skipping only spaces,
tabs, LF, CRLF, line comments and non-nesting block comments. It permits
inserting or deleting an entire gap at a file boundary or next to
`( ) [ ] { } , ;`. Elsewhere an existing gap must remain nonempty. This
keeps names, numeric literals and compound operators from joining or
splitting. An unterminated comment, NUL or lone CR forces a fresh check.
No hashes or client-supplied change summaries establish equivalence.

This path commits the new text and version together. It discards the
document's navigation table because byte positions can change. It never
reuses a diagnostic at shifted error locations. Project and import
modes still check the dependency graph. A changed token or uncertain
boundary runs a full check in a new child. It returns the first
error with its code and byte span. The server maps that span to UTF-16
and supplies a short message. A checker execution failure yields an
infrastructure diagnostic and cannot populate the success cache.

An unresolved identifier of at most 4,096 bytes appears in the
`E0301` message in both the editor and `check --json`. The complete
span must be one ASCII identifier. A longer name or an entire
`import` clause keeps its full range and a generic message. The
server uses the checked dependency snapshot for related locations,
even when the entry and dependency use different line endings.

The private single-buffer check uses the same input and language rules
as `--check`. It can add a bounded type detail or a rule number to
the first error. The editor accepts only known rules for that error code
and supplies a fixed message. For example, the same `E0500` code can
now distinguish a live owner at scope exit from an owner that has
already been consumed. Project root checks use the same protocol.
The public `--check` stream keeps its existing output format.

For syntax errors (`E0100`), the worker can identify a missing expression,
identifier, delimiter, arrow or array length. It also distinguishes an
unclosed block, a duplicate function flag and a malformed C import
prototype. The editor accepts 22 fixed syntax reasons, each tied to the
offending byte position. The last identifies the parser nesting limit.
It reads no punctuation from worker text.
A rejected body that ends mid-expression can report the missing token
at the original EOF position. Without a matching expectation the editor
keeps its generic syntax or depth error.

When a scalar destination receives a pointer or slice, the type note
can report `pointer` or `slice` as the actual type. The editor rejects
either label as a destination or alongside a non-scalar expectation.

The result after a callback arrow must be a base type. For example,
`fn(i32)->fn_ref(i32)->i32` parses `fn_ref` as a possible type name.
The unexpected token is the opening parenthesis. In a parameter list
the editor can report a missing identifier there. In a type alias
it reports a missing semicolon instead. The compiler checks the
enclosing declaration before attempting to resolve that name or visit
a missing import. A named alias for a returned thin callback is valid.

A declaration collision or missing public member can include a private
`N<offset> <length>` line. Both numbers are canonical decimal byte
counts relative to the primary diagnostic span. The editor accepts only
an in-range nonempty slice of at most 4,096 bytes and quotes it only
after checking identifier syntax in the retained document. No source
bytes travel in the note. A remapped import clause or a project entry
without the checked bytes keeps a generic message.

For `E0400`, push and pull diagnostics distinguish invalid calls, generic
applications, match subjects, C imports, callable signatures and borrow
arguments. Task diagnostics distinguish a missing async body, a spawn
outside a scope, invalid operand syntax, the wrong handle type, and an
attempt to spawn a join handle. A rejected prefix such as
`await work::<i32>(42)` spans the whole expression. A misplaced task
operation takes priority over an unknown generic callee in its operand.
When a question mark binds before suspension, the diagnostic highlights
`task()?` inside `await task()?` and suggests `(await task())?`.
Extra parentheses around the operand stay outside the highlighted
range. The checker recovers the original expression during the existing
bounded syntax retry on a failed check. A deeply nested failure can
retain the original diagnostic when this retry has no stack budget.

Generic discovery cannot see a function's locals or parameters. For
unresolved, unqualified targets, the body checker distinguishes a
non-template binding such as `f` in `await f::<i32>(5)` from an unknown
name. In a synchronous lambda, `await(missing::<i32>(5))` first resolves
the ordinary callee named `await`. If any unresolved target survives
body checking, the compiler rejects it before completing the program.

A task returned where a scalar, array, record, `Option` or `Result` is
required identifies the actual value as a cold task or a join handle.
In a direct numeric return such as `return work()+1+2;`, the checker
uses the result type and highlights `work()`. In `work()==1` and
`1==work()`, the task sets the expected type and the diagnostic
highlights `1`. Two calls to the same function produce distinct tasks.
Comparing a single handle with itself instead reports an incompatible
operator over the full comparison.

For an invalid arithmetic operation, the checker uses the numeric type
expected by a return, parameter, local declaration, assignment, record
field or explicitly typed array element. Parentheses preserve this
context. A nested call supplies its own parameter types. In
`take((work()+1)==2)` the comparison stops the argument type from
constraining the sum. In `take(work()+1)==2` the sum is the argument,
so the parameter type applies.

A constructor uses its expected payload type. In a function returning
`Result<i32,u64>`, `return Ok(Err(work()+1)?);` highlights the task and
reports `Expected u64, got cold task`. The propagated error type comes
from the function's result. These hints affect diagnostics only. They
do not change the type inferred by `auto`, provide an implicit conversion
or bypass a task ownership check. Programs with multiple independent
errors can still differ in diagnostic order, including
[unsupported freestanding operations](freestanding.md).

Explicit type arguments on `alloc`, `free`, `view` or `view_mut` bypass
the contextual builtin. In ordinary code, `alloc::<i32>(42)` reports an
unknown name. In a constant initializer or function contract the checker
instead reports the forbidden call, including the type and value arguments.
An outer index or propagation takes priority, as in an ordinary call.

In specifications and constants, the compiler also reports forbidden
calls, indexing, member access, propagation, unary operations and
invalid uses of `result`. The editor distinguishes a forbidden call
to a user function named `Some` from a misplaced `Some` constructor.
The constructor name comes from a fixed rule, never from worker text.
Missing return values and out-of-loop `break` and `continue` highlight
the entire statement. After a guaranteed exit the editor reports the
first unreachable statement, including its block if present. Syntax
errors in the body still take priority. A return with an unexpected
value highlights the operand. Returning a void call is an error even
when the containing function returns `void`.

A lambda body normally waits until generic instances have been checked.
When an enclosing operation has already failed, the checker can still
report an unknown name in a single return, including a parenthesized
name or one inside an unshadowed typed constructor. It checks parameters,
captures and the declaration scope without evaluating the lambda. For
more complex expressions or multiple statements the enclosing type
error can still come first.

For a direct return or local initializer the expected type distinguishes
a missing constructor context from the wrong alternative or a missing
payload. A binding named `Some`, `Ok` or `Err` keeps normal call
resolution. `view` and `view_mut` require a source and both bounds.
For a view, allocation, release or contextual constructor, the checker
counts outer arguments before resolving their names. It skips the
complete header of a cast, explicit type application or lambda so
commas in a type, capture list or parameter list do not add arguments.
For example, `view(id::<i32,u32>(x))` needs both bounds even if `id`
is unknown. Syntax errors still take priority.

For a bad subscript on a scalar, syntax errors in the index take
precedence. Otherwise the editor reports that the base requires an
array or slice before trying to resolve an index name.

An enum alias reports the canonical declaration name. For example,
an invalid member of `palette.Shade`, an alias of `palette.Color`, can
produce `Unknown member 'Blue' of Color`. The private `M@offset length`
and `Vlength` notes identify the final member or non-value identifier
within the diagnostic span. A `Texpected actual` note names a fixed
scalar, `void`, `function` or an enum by `@offset`. The actual label
can also be exactly `cold task` or `join handle`. Only with those two
actual labels can the expected label be `Option`, `Result` or `array`.
For a scalar returned to a tagged destination, a separate text note
can say `Expected Option, got i32` or `Expected Result, got bool`.
The editor accepts only those two fixed destination names with a
primitive scalar operand. It still rejects `TOption i32`.
An inferred task expectation in a binary expression uses the explicit
marker `!`, as in `T!cold task i32`. A record name is encoded as
`%offset` when paired with a task label or when a record value appears
in a `void` return or initializer (`Tvoid %offset`). Two `void` labels
cannot describe a conversion failure. Enum and record offsets point to the
`enum` and `struct` keywords in the checked snapshot. The editor
validates the keyword, scanner trivia, name and opening brace within one
file. It quotes only ASCII identifiers up to 4,096 bytes. Notes carry
no user identifier text. Older project modes without the necessary
snapshots retain generic diagnostics.

A missing type argument list names the generic function. The
editor validates the identifier in the checked document, skipping a module
qualifier and scanner trivia when present. Only an ASCII identifier of up
to 4096 bytes can be quoted. Malformed spans fall back to a general type
message and unknown rule numbers invalidate the worker response.

Graph and entry sessions preserve these details for errors in imported
modules, including transitive imports. A type mismatch, out-of-range
literal, ownership conflict, effect violation or proof failure gets the
same message in the main diagnostic and its related location. Names
come from the checked dependency bytes. The raw server without graph
snapshots still points at the import clause and omits dependency details.

For capacity errors (`E0200`), push and pull diagnostics include the
compiler's resource name, limit and requested count when available.
The [MCP server](seed-mcp.md#source-diagnostics) exposes the same counts
as JSON fields for root errors.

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
| `textDocument/hover` | Plain-text function signature and documentation, checked scalar or inferred type and name, or written declaration prefix, with a range on the selected occurrence |
| `textDocument/completion` | UTF-16 replacement edits for checked names, public imported members and partially typed names in the open module |
| `textDocument/documentHighlight` | Identifier ranges for the selected binding in the open document, including its declaration if present |
| `textDocument/inlayHint` | Inferred types for local declarations in the requested range |
| `textDocument/prepareRename` | Selected identifier range for a local or parameter that can be renamed |
| `textDocument/rename` | Versioned edits for a checked local or parameter rename in the open document |

The standalone server advertises `completionProvider`. For example,
in a checked document containing functions `plus` and `plane`, put
the cursor after `pl` in a call to `plus(42)`. Request completion to
see both functions and their signatures. Selecting `plane` replaces
the whole name, including `us`, to produce `plane(42)`. The client
applies the edit and the next change notification checks it.

For a checked reference to a module declaration, suggestions use the
same binding and dependency snapshot as hover. They match the prefix
exactly and stay within the selected declaration kind. A function
match does not guarantee that its parameter types fit the call.
Matches follow source order. The server marks the result incomplete
when there are further matches after 128 items or after the response
has passed 900,000 bytes.

With a checked import graph, place the cursor after `pro` in
`prefix.provided()`. If `prefix` exports `provided` and `probe`,
completion offers both and replaces only `provided`. The module name,
dot and surrounding comments stay intact. A cursor at the start of
the member lists public declarations of the same kind in that module.
Private names, transitive imports and declarations from the caller
stay out of the result. The same rule applies to constants and types.
Opted-in [unsaved imports](#checking-unsaved-imports) supply the
current declarations until the corresponding document closes.

If typing `pl(42)` instead gives an unresolved name (`E0301`), request
completion immediately after `pl`. The server tries the first eight
distinct longer spellings with that prefix found in the open text.
It marks the result incomplete if more spellings remain. Each edit
must pass a full check. A visible declaration in the open file can
qualify, including a parameter or local with a compatible type.

The checker can also resolve a candidate to a map intrinsic. Starting
at `parallel_`, the server tries both built-in names before names in
the document, within the same eight trials. For example, completion
after `parallel_` in `parallel_(input, output, add_five);` can offer
`parallel_map` even on first use. Its detail shows the same signature
and default worker count as hover, including the two-argument
`auto output = parallel_map(input, worker)` form for named fixed arrays.
Overlapping input and output,
an invalid worker or a mismatched result prevents the suggestion.
If a user function shadows the intrinsic, the server shows that
function’s own signature when the replacement checks.

At an existing local or parameter reference, place the cursor after a
prefix to see other local bindings. The server tries up to eight
alternative spellings using the full checks above. It excludes module
declarations even when they could also fit. For example, completion
after `ca` in `cargo` can offer `camp` from the same function. Applying
the edit replaces all of `cargo`. Variable details include the written
type prefix or the inferred type for `auto`, up to 512 bytes.

Every trial in a project must agree on imported paths, directories
and source bytes, allowing only the dependency offset shift from
the replacement. The server probes the original graph again before
returning suggestions. The legacy project profile without graph
snapshots skips both types of speculative completion.

These trials leave the open version and diagnostics unchanged.
Suggestions never use the last successful document after a failed edit.
Other errors, unbound positions, declarations, fields and module
qualifiers return an empty list. Imported completion requires a bound
member in a checked graph. It cannot fill in a bare `prefix.` or
guess a misspelled imported name. Function details include
written signatures up to 512 source bytes. Longer signatures are
omitted. Stage zero has no completion method.

Selecting a name highlights only occurrences bound to that declaration.
For example, highlighting `x` in one function skips identically named
locals in other functions. Highlighting an imported name includes its
uses in the current document. To see locations in other modules, request
references. Highlights omit the optional read or write classification.

Type hints appear immediately after the name in `auto` and `const auto`
declarations. For `auto count=42;` the response includes a type hint
(`kind` 1) labeled `: i32` at the end of `count`. The required `range`
includes its start and excludes its end. Positions use UTF-16 units.
The server rejects reversed ranges and surrogate splits with `-32602`.
Both requests use the same validated bindings, document version and
dependency probes as hover. Failed checks return empty lists.

To enable renames, advertise `workspace.workspaceEdit.documentChanges`
at initialization. With `textDocument.rename.prepareSupport` the server
also advertises preparation. Both requests accept a position on the
declaration or a bound use. The server returns `null` for unchecked
source or unsupported selections, including exports, fields, imports
and synthetic bindings. Only disk-free and graph-aware sessions support
rename. A supplied `textDocument.version` must match the open revision.

The server builds a candidate in scratch space and checks it with the
same compiler, project grants and lock policy. It compares the complete
navigation table and dependency snapshot after translating byte offsets
for the proposed edits. A proposal that would redirect a use, change an
inferred type or alter an import cannot pass. The new name must have the
form `[A-Za-z_][A-Za-z_0-9]*` and fit in 4,096 bytes. Malformed names
return `-32602`. A rejected candidate, including a keyword or conflicting
binding, returns `-32803` without edits.

On success, `WorkspaceEdit.documentChanges` contains one document edit
with the open URI, the checked version and source-ordered edits in
original UTF-16 coordinates. Apply it only to that version. A client
sending the edits back as sequential `didChange` ranges can send them
last to first. The server neither writes files nor changes the open
revision until the client reports an edit. Rename enforces the same
1,024-change and 64 MiB work budgets as a change batch, using the larger
of the original and candidate document sizes for every edit.

Navigation also covers parameters, locals, fields and enum members.
Function hovers include the written signature, contracts and immediately
preceding `//` comment lines. A blank line separates unrelated comments.
The parser supplies the body delimiter so braces in comments and contract
expressions do not shorten the signature.

For an explicit scalar parameter or local, hover shows its resolved
type and name. For example, given `type Count=i32;`, hovering over
`n` in `const Count n=input;` or a bound use shows `i32 n`. This works
for Boolean, integer and floating-point aliases, including aliases from
a checked dependency.

The same display applies to scalar type aliases, constants and record
fields. For a library declaring `pub type Count=i32;` and
`pub const Count LIMIT=10;`, hover on `lib.LIMIT` shows `i32 LIMIT`.
Go to definition still opens the written declaration in the library.
A dependency edit can change the displayed type without a change to
the caller. These declarations keep their original symbol kinds and
remain ineligible for local rename. Only inferred locals produce inlay
hints. Function signatures and explicit non-scalar declarations retain
the written type names.

Hovering over an `auto` or `const auto` local shows its checked type
and name at the declaration and each bound use. For example, if
`number()` returns an alias of `i32`, hovering over `value` in
`const auto value = number();` shows `i32 value`. The range covers
only the selected name. Go to definition still opens the full
declaration. Arrays show their length, slices show their element type
and record and enum names include the defining module. Callback hovers
include the signature. A captured environment adds the `closure`
prefix. Async handles display `Task<T>` or `Join<T>`.

Editing a dependency can change a local's inferred type without a
change to the open caller. A project query rechecks that graph. If the
new initializer fails checking, the previous type is unavailable.

On an explicit generic call, hover over the function name to see the
checked type arguments between the signature and its comments. For
example, if module `app` defines `type Row=Item;`, hovering over `pick`
in `lib.pick::<Row,Option<u8>>(x)` shows
`Type arguments app.Item, Option<u8>`. The template declaration itself
has no concrete argument list. Aliases resolve in the caller's module,
and records and enums include their defining module. Callback arrays
show the checked signature and declared effects. Selecting different
specializations still leads to the same template definition and
reference list.

If the document fails checking or the position is unbound, hover returns `null` and
the other requests return empty lists. Synthetic declarations and
references in uninstantiated generic bodies may have no recorded binding.

With `lsp ROOT` or `lsp --project DIR`, select either `lib` or `answer`
in a qualified use such as `lib.answer`. Definition opens the imported
declaration. Hover shows its signature and documentation. Selecting
either identifier, the dot or intervening trivia yields the same
qualified range for hover, references and highlights in the open
document. The range includes intervening comments and ends immediately
after the member. In `lib.pick::<i32>(x)` the range is `lib.pick` and
the hover still shows the checked type argument `i32`.

A qualifier must match the final component of the target module's
checked path. The editor follows a bound member into the same
dependency snapshot, with comments skipped when locating the dot.
An import clause, a local record binding and its fields cannot
substitute for that link. Rename and completion still require their
own eligible identifier selections.

References include bound uses in the entry followed by uses in the
checked dependencies, in first-visit order. The outline still lists
only entry declarations.
Both local and installed `std.*` modules use their physical directory
paths. In `--project` mode only the unsaved entry accepts queries. In
`lsp ROOT`, each open buffer can be queried as its own root.

### Reusing checked navigation

The server retains one successful, validated navigation table. It
belongs to the open document and version that produced it. Closing
that document or running another full compiler request evicts the table.
A rejected edit batch leaves it intact. A higher version with exactly
the same source bytes can retain it. In disk-free mode, another lookup
then needs no checker process.

In `lsp ROOT` and `lsp --project DIR`, repeated navigation, diagnostic
pulls and identical edits can reuse that table's semantic result.
Each candidate still starts a fresh compiler child. It lexes the root,
resolves the full import graph, checks the lock when present and checks
for concurrent changes. It returns a binary snapshot of all dependencies
without checking declarations or bodies. The editor compares the entire
snapshot to the one accompanying the table, including order, directory
selectors, paths, byte offsets and every byte of source. Modification
times alone cannot qualify a result for reuse.

On equality, a query uses the retained bindings or returns a clean
diagnostic. An identical edit publishes `diagnostic_reused: true`.
Differences or source rejections discard the table and trigger a full
check. Unavailable or unstable inputs invalidate reuse and produce the
usual stale query or edit diagnostic. No failed result is reused this
way. The legacy project profile without graph snapshots always runs the
full check.

### Navigation data

The compiler emits a private binary table of declaration ranges and
uses linked to declaring name offsets.
For a generic application, the NAV3 format adds a table of checked type
argument lists. Calls with the same template and arguments share a row.
The editor validates row lengths, display characters and declaration
offsets before caching the table. NAV4 permits an empty argument table
and appends a NUL-terminated type to each inferred local declaration.
NAV5 adds a distinct declaration tag for an explicit scalar binding
whose written type prefix needs resolution. This tag accepts only a
NUL-terminated primitive scalar spelling. It never requests an inlay
hint. NAV6 also permits the scalar suffix on field, constant and alias
records. The high bit on those three declaration tags indicates the
suffix. Their lower seven bits still identify the original symbol kind.
A use selects its type via the existing declaration offset.

NAV7 adds name-only rows for checked calls to `parallel_map` and
`parallel_try_map` and the leading `parallel` token of a checked
[indexed loop](parallel-map.md#indexed-parallel-loops). The inferred
`usize` index has its own local row and resolves only within the assignment.
The intrinsic hovers describe the destination, worker
requirements, optional count and return type. The editor checks the
row bounds and spelling against the corresponding source snapshot.
The rows have no declaration, references or rename target. Ordinary
functions with those names keep their own signatures and locations.
An invalid document has no checked hover.

The checker emits the lowest version sufficient for the document.
The editor reads NAV2 through NAV7, using the written prefix for
explicit bindings from an older checker. The version travels in the
response. There is no separate negotiation request. Use the editor
and checker from one installation because older readers cannot decode
newer table versions. A missing terminator, invalid type, unsupported
tag flag or version, or oversized row invalidates the entire response
before caching. NAV5 requires at least one explicit scalar local or
parameter. NAV6 requires at least one marked field, constant or alias.
NAV7 requires at least one checked batch row (tag 30, 31 or 32).

For graph queries the checker includes the original dependency bytes
and relative module paths from the same snapshot. The private GRF1
format carries navigation snapshots or a dependency error without a
note. GRF2 carries exactly one dependency, the original error code and a
required, code-specific note. GRF3 carries a typed diagnostic requiring
an imported enum or record declaration. It includes the dependency containing the
error, if any, and the dependencies declaring the named types, at most
three distinct files in graph order. Unreferenced files and offsets
in the gaps between files invalidate the reply. A root error keeps
its original range even when the type was declared in a dependency.
The editor validates file boundaries, identifier paths, record
bounds and the complete note before using them. It never opens a
path from this metadata. It indexes line and column positions every 256
source bytes, resetting the counts at each file boundary. This avoids rescanning the entire source for
each outline item. A checker failure or response budget failure returns
a JSON-RPC error without publishing a partial list.

The standalone service can return references across the checked graph.
Uses in other files retain the indexed identifier range.
Local record field uses also retain the field identifier alone.
The [stage-zero server](editor.md) can include the receiver of a field
and can show an enclosing function at an otherwise unbound position.
Hover text and diagnostic wording may differ. There are no workspace
diagnostics or function-level incremental semantic checks.

## Limits and process boundary

The server normally accepts up to 64 documents, 16 MiB of open source in total,
4 MiB per decoded document and 4,096 decoded bytes per URI or request
ID. The document limit applies to initial text and every intermediate
edit. Each LSP message body may use up to 5 MiB, including JSON escapes
and other fields. JSON nesting is bounded at 64 and token count at 262,143.
A batch may contain up to 1,024 changes with at most 64 MiB of cumulative
pre-edit snapshots. A malformed JSON payload consumes one known-length
frame. Invalid framing stops the server with status 2. Navigation accepts
a compiler table up to 8 MiB and declaration names up to 4,096 bytes.
Function hovers accept up to 65,536 source bytes for the signature and
adjacent documentation. The compiler prints each concrete type using
a 4,096-node expansion budget, showing `...` for an omitted subtree.
Each argument list or inferred type must fit in 65,536 bytes and the whole table still
counts toward the 8 MiB limit. Excess returns a request error with no
partial hover. A checked source graph may use up to 4 MiB, including
one separator per imported file. Responses including the dependency
snapshot are capped at 12 MiB. The graph-only probe uses an 8 MiB
limit and separate scratch space in the existing editor byte store.
Outlines, reference lists, highlights, type hints and renames return an error
if another item is needed after the response has passed 900,000 bytes.
The server discards the partial response.

With `openImports` enabled, the complete set of open documents must
fit in one 4 MiB request. Count six bytes of framing, then the source
bytes plus five bytes and the length of the relative path without
`.c100` for each document. An oversized change is rejected before its
version advances. The separate checked graph limit still applies.

In either mode the [compiler host](../compiler/seed.c100) binds the byte store,
stdio and fixed checker operations. It opens the checker before reading any
requests. Linux `memfd_create` supplies anonymous input and diagnostic
files. The child redirects standard streams, marks other descriptors
close-on-exec with `close_range` and executes the pinned file descriptor
with `execveat` and an empty environment. Single-document requests use
`--editor-buffer` and `--navigation`. The project equivalents are `--editor-check`
and `--project-navigation`. The private `--editor-snapshot` operation
only resolves inputs. Its output carries no semantic verdict. These
operations use `--graph` for independent roots and `--entry` or `--locked`
for project entries. No client text enters the argument vector.
The parent waits for that child and closes both temporary files.
Use a Linux kernel supporting `CLOSE_RANGE_CLOEXEC`. The checker is
trusted and synchronous. The single-document mode has no child timeout.
Neither mode provides a sandbox for an untrusted checker.

The private graph request starts with a zero byte, `OVL1` and a
one-byte row count. Rows carry a little-endian 16-bit key length, the
relative module key, a little-endian 24-bit source length and the
source bytes. Exactly one row marks the root with `0xffffff` and no
inline text. Root source follows the rows. A zero-row frame escapes
ordinary source beginning with the reserved marker. The worker rejects
ambiguous keys, invalid lengths and missing roots before lexing.
It keeps the rows in disjoint source scratch and copies a selected
dependency only after the ordinary loader has checked its descriptor.
Checks, navigation, speculative edits and graph probes use the same
framing. Returned ranges address the selected sources without framing
bytes. A frame never selects a path for a filesystem operation.

## Verification

```sh
python3 tools/test_seed_editor.py --stream "$C100_IR" --zero build/c100 --trace --large
python3 tools/test_lsp.py "$C100_HOME/bin/c100" --standalone
python3 tools/test_project_lsp.py "$C100_HOME/bin/c100" --standalone
```

The two shared suites use an isolated installation with the catalogue
entries needed by their fixtures. The project suite creates its lock
before removing `PATH` for the server. It compares unsaved diagnostics
with a fresh entry check and uses Linux file leases to change captured
inputs during navigation and edits. Single-file compiler edits exercise
the exact undo cache. The standalone server reports `diagnostic_reused`.
Function-level semantic and IR reuse counters belong to the hosted server.
The standalone tests compare edits at every byte boundary of a small
program against freshly opened documents, including malformed comments
and ambiguous division signs. The trace checks that two successive
comment changes require no new checker process and that navigation
refreshes after a line shift. Hover, type hints and highlights share the
same navigation response in this trace.

The seed-specific suite builds at LLC levels 0 and 2. The optional `--zero` compares
diagnostics and shared navigation cases with the stage-zero server.
Graph and entry tests exercise relative launches, transitive diagnostics,
documented local and installed signatures, lock changes, concurrent edits
using Linux file leases and recovery from unavailable inputs.
The optional
`--trace` uses strace to verify the pinned executable, fixed arguments,
process count, project reads and reuse across an edit and repair.
The locked reuse test checks for one initial check, one navigation
pass and five snapshot probes, including a query after a rejected edit.
It verifies that each child still opens the entry, lock and transitive
dependency and repeats the file probes.
The optional `--large` runs all four navigation requests on the compiler's
actual source, introduces an unresolved name and repairs it.

## Editing comments in the compiler

We compared the disk-free editor at `84cd828` with the trivia reuse
change on the same 3,000,717-byte `compiler/seed.c100` from that revision.
Both editors used LLVM 19 `llc -O=2` and the same 0.136 direct checker.
The original executable was byte-identical to the packaged editor.

| Editor | Fresh checks per edit | Median ms | P95 ms |
| --- | ---: | ---: | ---: |
| Original | 1 | 3,378.7 | 7,456.1 |
| With trivia reuse | 0 | 757.6 | 2,106.1 |

The client kept one server per build open with `--stdio`, replacing
`48 <= c` in `digit` with `48 <= c /* v00 */`, then changing the
two digits in place through `22`. Each request replaced the whole
annotated expression by UTF-16 range. Every version was unique.
The client checked the absence of errors and the reuse flag on each
notification. Timing covered sending the change through receiving the
diagnostics. Two warmups preceded 21 measured edits. Server order was
shuffled for each pair with Python's `random.Random(43).sample`.
The table reports wall times and nearest-rank P95 from a shared
four-CPU Linux x86-64 host with concurrent builds and lowered scheduling
priority. The timings include buffer movement and scanning both
documents. Edits to code still need a fresh semantic check.

### Range edits with an unchanged suffix

Each applied range records the byte count from the replaced end to EOF.
Taking the minimum over the batch gives a suffix that came unchanged from
the initial snapshot. A whole-document replacement resets this count to
zero. Empty insertions still undergo range and work checks.

The editor can omit that suffix from exact equality checks. If the final
size is unchanged, it can also omit it when copying the staged text back.
A clean, disk-free trivia comparison stops only when both scans reach the
same offset from EOF within that suffix and both are outside comments.
An edit can turn a division into the start of a comment, or consume a
newline from the suffix, so reaching the edited range's end alone is
insufficient. Imported documents retain the full graph checks.

The [paired run](../bench/editor-ranges.json) used the 3,068,787-byte
compiler at `1ff897c` with LLVM 19.1.7 on a shared Linux x86-64 host.
It opened the file with an annotated `digit` comparison and changed the
two comment digits on each request. Each request replaced the complete
comparison and comment by UTF-16 range. Both servers had to return clean,
reused diagnostics for every version. After two warmups, 21 pairs ran
in shuffled order. P95 is the twentieth sorted sample. CPU time comes
from the editor process's Linux scheduling statistics.

| Measurement in ms | Previous median | New median | Previous P95 | New P95 |
| --- | ---: | ---: | ---: | ---: |
| Send through diagnostics | 752.88 | 283.80 | 1,002.05 | 385.03 |
| Editor CPU | 265.24 | 102.28 | 281.34 | 108.49 |

This measures a short edit near the beginning of a large buffer.
Changes near EOF have less text to skip. Staging still copies the file.

Use the same 0.141 installation for both editors and run from the checkout
containing the new `tools/editor.c100`. Set `prior` to the extracted
0.141 installation directory.

```sh
mkdir -p build
"$prior/bin/c100-ir" --compiler < tools/editor.c100 > build/editor.ll
llc -filetype=obj -O=2 -o build/editor.o - < build/editor.ll
ld -static -e _start --build-id=none --fatal-warnings -o build/editor build/editor.o
python3 bench/editor-ranges.py "$prior/bin/c100-lsp" build/editor \
    "$prior/bin/c100-ir" "$prior/compiler/seed.c100"
```
