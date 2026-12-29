# Live development and tools

Require [certificate replay](live-certificates.md) for selected root functions by repeating `--require-cert FUNCTION ARTIFACT`. Every listed proof must pass on the same candidate.

## Automatic updates

```sh
build/c100 watch examples/midpoint.c100 --call midpoint 40 44
build/c100 watch compiler/seed.c100 --native --call digit 48
```

Each command stays in the foreground until interrupted. A Linux inotify queue tracks the entry file and its imports, including missing modules and editor replacements by rename. The subscription set follows the latest attempted compilation. Notifications may coalesce during a burst. There is no polling delay or persistent disk cache.

The first JSON line describes publication. Each successful publication optionally runs a live `--call` or `--step` and prints a second line for its result. Put `--root DIR` and `--native` before the action. Without an action, only publication is reported. A failed candidate emits diagnostics and keeps the previous revision and step state. Fix the file to retry. Restart after intentional interface changes. A successful watch invocation updates the running session only. Use `build` to write an executable.

The [optional LLVM library backend](llvm-live.md) works with `live`,
`watch` and `serve`. Set `--native --llvm-lib ABS_PATH` before a watch
action. A session keeps one backend and one library identity.

The [standalone file watcher](direct-dist.md#watch-a-file-in-the-interpreter)
accepts `bin/c100 watch FILE [--root DIR] [--locked PIN]` followed
by an optional `--call` or `--step`. PIN is a lock file for this source.
The watcher checks the graph after each detected change. It
polls metadata at 100 ms intervals while idle. The source and lock
parents and the import root must exist when the session starts.

## Watching a project entry

The [standalone package](direct-dist.md#watch-a-project-in-the-interpreter)
also supports `bin/c100 watch --project DIR [--locked LOCKDIR]` with
optional `--call` or `--step`. It polls metadata on the files attempted
by the latest check, including missing dependencies. It requires existing
project and lock directories. The installed interpreter accepts
`watch --project DIR --async NAME` to check a zero-argument task returning
`i32` or `u32` on each revision. It executes only a requested synchronous
action. For a synchronous file or project you can
[select native execution](direct-dist.md#native-foreground-watches)
with `--native LLC LD` and supply one `--require-cert NAME[@RULE] CERT`
before the action. The development driver uses the inotify and backend
options described below.

To compare both drivers on edits, lock renewal, traps and step rollback,
run `python3 tools/test_seed_project_watch.py --cli build/c100-ir-linux-x86_64/bin/c100 --zero build/c100 --trace`.

Use `build/c100 watch --project DIR` in the development tree to follow the [application entry](acceptance.md#checking-building-and-running-a-project-entry)
and its reachable imports. The development driver checks
`DIR/main.c100` again on each attempt. This driver requires a valid
synchronous `main`. The watcher executes only the requested action.
Without `--call` or `--step`, it reports publications without running
the application. It never searches for tests or project hooks.

```sh
PATH='' build/c100 lock --project examples/project --entry -o build/watch-pins
PATH='' build/c100 watch --project examples/project --locked build/watch-pins --call main
```

Stop the watcher before trying a separate native session. Use
`--native` to opt into partial native compilation. The
[shared LLVM backend](llvm-live.md) and `--extend` follow the same rules
as file watches. Put all options before the action. For example, using
the [midpoint fixture and artifact](acceptance.md#entry-certificate-requirements)
created in the project entry walkthrough, run

```sh
build/c100 watch --project build/quotient --native --locked build/quotient-pins \
    --require-cert midpoint@ordered-quotient-v1 build/quotient.cert --call midpoint 40 44
```

`--locked` names a directory containing `main.c100.lock`. Dependency
edits need a matching reviewed lock. Replace the lock atomically after
review to trigger another attempt. Repeat `--require-cert` to pin several
functions. An artifact-only change also triggers replay. The watcher
does not create evidence, update a lock or publish an executable.

A missing entry, unavailable lock, stale artifact, invalid edit or
incompatible interface leaves the previous revision and step state in
place. A failed attempt before the first success reports revision zero.
Repairing a missing directory or replacing an unsafe file can trigger
recovery. The watcher subscribes before reading project paths. It checks
entry and lock identities, reachable source bytes and required proof
inputs before activating a revision, including after preparing a private
native image. An observed change during preparation rejects that image
with `stale inputs`. Queued changes can then trigger another attempt.
As with other file watches, multiple events may coalesce. Keep the
toolchain and parent directories trusted. The final checks cannot exclude
a change between validation and activation.

## Explicit updates

Start the session from the repository root.

```sh
build/c100 live examples/midpoint.c100
```

The first line reports checked revision 1. Send one command per line. Each command except `quit` yields a single JSON response.

```text
handle midpoint
call @1 40 44
call midpoint 44 40
status
reload 1
quit
```

The handle names a stable slot. The first call returns 42. The second traps at the entry guard. Edit the file on disk before the reload to publish new code. A reload carries the last accepted revision. A stale base, source error, failed mandatory proof or failed native build leaves every slot at its prior revision. Incompatible signatures, published effects, contracts, module structure, constants, data layouts and closure environments require a restart. Interface comparison is conservative and includes declaration order and parameter spelling. The optional helper mode below permits a limited addition.

A session also owns one signed 32-bit state value, initially zero. For a function `i32 tick(i32 x) { return x + 1; }`, each `step tick` passes the current value and saves a successful result. A trapping call leaves this value unchanged. There is no migration, pointer retention, rollback of foreign effects or persistent heap. A normal `call` accepts up to 256 scalar arguments. Its result can be an integer, a boolean or a thin function.

## Sharing a warm compiler

The [direct package](direct-dist.md#share-a-running-session) also supports named single-module sessions and automatic reload on Linux x86-64.

Start a named session in one terminal from the repository root.

```sh
build/c100 serve compiler/seed.c100 --session lexer
```

The server stays in the foreground and reports its first publication. From another terminal or agent on the same Linux host, run the following commands. Edit the source before the reload.

```sh
build/c100 client lexer status
build/c100 client lexer call digit 48
build/c100 client lexer reload 1
build/c100 client lexer call digit 48
build/c100 client lexer stop
```

Each invocation connects to the same live compiler and returns one JSON line. Use the `revision` from `status` as the base for `reload`. Concurrent edits are serialized. If two clients request the same base, at most one can publish. The command exits 2 for a transport error. For a completed exchange, inspect `ok` and any `error`, diagnostics or trap in the response. A caller that loses its connection after dispatch should check status before retrying a mutation.

Sessions share the active code, handles, scalar state and pending task. Use distinct names for independent projects and tests. The startup file, import root and engine belong to the server. Clients cannot select another file or compile arbitrary command lines. This is a local, same-user trust boundary. Both ends verify the peer user ID on an abstract Unix socket. Anyone running as that user can call or stop the session. Stopping the process discards the in-memory cache and socket. There is no TCP port, background autostart or disk cache. By default, publication requires a client command.

### Sharing a project entry

Use `serve --project DIR --session NAME` to share the
[project entry](acceptance.md#checking-building-and-running-a-project-entry)
across clients. The planner selects `DIR/main.c100` and resolves imports
relative to `DIR` on every attempt. Start with a valid synchronous `main`.
The [installed interpreter](direct-dist.md#share-a-project-entry) also
accepts `--async NAME` after the session name to require a root task
on each revision. Clients explicitly select a task with `start`.
The server runs no project hooks, tests or implicit calls. The first
publication must succeed before it serves clients.

```sh
PATH='' build/c100 lock --project examples/project --entry -o build/session-pins
PATH='' build/c100 serve --project examples/project --session demo --locked build/session-pins
```

From a second terminal, inspect the shared state, explicitly call the
entry and request a checked update.

```sh
build/c100 client demo status
build/c100 client demo call main
build/c100 client demo reload 1
build/c100 client demo stop
```

The server fixes the project directory, optional lock directory, proof
requirements and backend at startup. The same local user may connect,
call functions, change shared state or stop the session. Clients cannot
supply a different entry, root, lock or policy in an update request.
Use a trusted project, toolchain and parent directories. The
[foreground watcher](#watching-a-project-entry) describes the path and
publication checks.

Each proof job owns the resolved entry and lock paths for its candidate.
A failed or discarded job leaves the server settings untouched. You can
combine supplied and derived [proof requirements](live-certificates.md)
and pin exact rule versions. A stale source, replaced lock, changed proof
input or failed native link leaves the active generation intact.
`--native`, `--llvm-lib` and `--extend` work as in file sessions. For
example, after creating the [midpoint fixture](acceptance.md#entry-certificate-requirements),
start a watched native session with a derived claim.

```sh
build/c100 serve --project build/quotient --session math --watch --native \
    --locked build/quotient-pins --derive-cert midpoint@ordered-quotient-v1
```

A client disconnect after dispatch does not cancel a job or release
a pending async root. Reconnect and inspect `status` before retrying.
Another client can poll or drain a pinned root. A manual commit that
returned `busy` can then be retried with its ticket. For automatic
publication, use `update` to follow a queued edit after the drain.

### Watch a shared session

Start with a valid file. Use this mode when multiple clients need the same
checked generation and the editor saves by writing or replacing files.

```sh
build/c100 serve compiler/seed.c100 --session lexer --watch
```

From another terminal, call `build/c100 client lexer update` to inspect
the latest attempt or `build/c100 client lexer status` to inspect the
active code. The server watches the source graph and lock, if supplied.
When [evidence is required](live-certificates.md#schedule-proof-work-on-save),
it also watches the evidence and installed proof tools. Unlike a plain
`watch` command, this server only prints its startup result. It never
invokes a program on save.

| `watch.state` | What a client can observe |
| --- | --- |
| `active` | The latest attempt published. Use its revision and the usual calls. |
| `queued` | An async root pins the active revision. Poll or drain it to release the pending save. |
| `checking` | A proof job is running or waiting for publication. Calls still use the prior revision. |
| `rejected` | `update` returns the last failure and any diagnostics. `status` reports the retained generation. Save a repair to retry. |

`watch.attempt` starts at 1. It counts attempted builds, including
rejections. A revision advances only on publication. A burst of saves
can coalesce. An `update` immediately after a save can still describe
the previous attempt. Wait for a later attempt and verify the result
before relying on it. Notifications are local Linux inotify events,
with the same file replacement limits as the foreground watcher.
The server owns publication in this mode and rejects client `reload`,
`prepare`, `commit` and `discard` commands. Use `stop` to close the session.

Run `python3 bench/auto_session.py` to time a save through an observed
diagnostic or a call on a previously saved handle. Each probe starts a
fresh CLI client. The timed interval includes the atomic save, server
work, command startup and any repeated queries. Each run alternates
two valid edits with rejected changes to the compiler and to the
midpoint example. It checks that the rollback preserves the old value
and that a repair rechecks one function. Add `--llvm-lib ABS_PATH` to
include native patching and verify one emitted function per repair.

### Shared session limits

The server tracks up to 32 accepted connections. Additional clients may wait in the kernel's listen queue. The server polls for ready commands and dispatches them one at a time, in accept order among those ready together. A client waiting to send its command or read its response leaves the compiler available to others. An expensive synchronous reload can delay every request. With required certificates, [background replay](live-certificates.md#background-replay) allows calls between `prepare REVISION` and `commit TICKET`. Source checks, native compilation and execution remain serialized.

Each connection carries one command packet of up to 16 KiB. Embedded line breaks, NUL bytes and oversized packets close the connection without dispatch. Extra arguments to a command such as `reload 1 junk` produce an error without changing the active revision. The server gives an accepted connection two seconds to supply its packet. After dispatch it allows a separate two seconds to send a complete reply, including all packets. These deadlines are checked between commands. Slow readers retain only their serialized replies, so a diagnostic from a rejected edit can arrive after another client has published a newer revision.

Replies are limited to 1 MiB each. The client waits up to two seconds for a full listen queue or blocked send and up to two minutes for a reply. An oversized or interrupted reply causes exit 2 without printing a partial line. A timeout or disconnect does not cancel a dispatched command. The `stop` command ends dispatch, closes idle connections and lets queued replies finish within their remaining send deadlines.

## Saving a function value

Try a session with the following module.

```c
module callbacks;
type Transform = fn(i32) -> i32;
Transform factory() {
    return fn(i32 n) -> i32 { return n + 1; };
}
```

Send `call factory` and save the `handle` from the response. In this module it is `@2`. Send `call @2 41` to get 42. Edit the body to return `n + 2`, then send `reload 1` followed by `call @2 41`. The same handle now yields 43. A named function returned through an alias works the same way.

Handles belong to one session. Each accepted generation owns the entry table, compiled bodies and any native image. Only root declarations and thin entries actually returned by C100 are available as host handles. Capturing closures remain local, and the host cannot retain a pointer to their environment.

## Polling an async root

Start `build/c100 live examples/async.c100`. Add `--native` to run the same commands against compiled code.
The [installed interpreter](direct-dist.md#poll-a-task-in-a-live-interpreter)
supports the sequence below through `bin/c100 live examples/async.c100`.
Its interactive sessions also accept a scripted `--input-hex` argument
on `start`. Installed native live sessions require synchronous code.

```text
start answer
poll
reload 1
drain
reload 1
quit
```

`start` accepts a name or saved handle for an async function taking no arguments and returning `i32` or `u32`. The session can run one such root at a time. `poll` takes one scheduler step. `drain` keeps stepping until the root returns, traps or exhausts its budget. Ordinary synchronous `call` and `step` remain available between polls. Neither can invoke an async function.

The first poll in this example starts two children and suspends the parent. The first reload returns `"error":"busy"` with the pinned `generation` and root `function_id`. The response also gives the last polled function `slot`, its `task` ID and the virtual `clock`. Task zero means no poll has run yet. While `pending` is true, all frames and their original code stay together. Reload attempts during that time do not read or queue the edited source.

Here `drain` returns 42 at virtual tick 3 with `pending` false. Retry the reload against revision 1 to check the current file and publish a compatible edit. A terminal trap also releases the run and its frames. Quitting with suspended tasks discards the session without resuming them.

## Compatible edits

Each reload compares the target, C100 runtime ABI, optimization level, execution mode and effect summary version before using the previous snapshot. The compiler compares parameter modes, result, sync or async call kind, callable representation, clauses and published effects. A declared effect bound remains stable if the implementation narrows its effects within the bound. With no declared bound, a change in inferred effects changes the published interface.

The checker specializes each generic declaration again for the current graph. Reload compares the template signature, parameter order and resolved concrete type arguments, including both payload types in a Result. Changing the active specialization set may require a restart. Neither generated instances nor thin-binding callback adapters are public live handles. A borrowed callback exists only for the duration of a synchronous call.

A lambda can retain its identity through a unique local initializer or direct return within the same enclosing function and slot. Multiple return lambdas, repeated binding names in sibling scopes and anonymous uses without such a binding can be ambiguous. Edits to the enclosing declaration then require a restart. A byte-identical enclosing declaration can be carried across edits elsewhere. Native and interpreter sessions check the same capture names, order, copy or reference modes, resolved types, byte offsets, field sizes, alignments and complete environment layout. Swapping equal-sized fields fails the check. A rejected update leaves the generation, existing handles and state unchanged.

### Adding private helpers to a running session

```sh
build/c100 live compiler/seed.c100 --extend --native
build/c100 serve compiler/seed.c100 --session lexer --extend
build/c100 watch compiler/seed.c100 --extend --call digit 48
```

With `--extend`, a program may insert private synchronous functions
anywhere among existing root declarations. A program that already uses
tasks can also add private async functions. It must drain its active
root before publication. The old declarations
must retain their order and compatible interfaces. Existing handles and
references to imports keep their numeric slots. The compiler assigns new
helpers fresh slots at the end. Changing an old
body to call a new helper can publish both changes together. The usual
proof, effect and native publication checks apply to the whole candidate.

This mode cannot add a new `main`, public entry, dependency, type, template
or global constant. Removing a function still requires a restart. An inserted
helper may call an existing generic specialization if the template
headers, concrete types and discovery order still match. New or reordered
specializations require a restart. Generated entries retain their slots
but stay private. Adding the first async function requires a restart to switch
runtimes. Omit the flag to keep the original fixed interface.

Existing lambdas can survive a helper insertion. The compiler rebuilds
the checked IR, proposes the previous sequence of lambda slots and
updates each function reference using its recorded instruction index.
An integer literal equal to a function slot stays unchanged. Publication
still requires the same enclosing function, expression identity and
capture layout at each slot. A nested lambda must pass the same checks.
The native backend can retain unchanged code even after fresh lowering.
Adding or removing a lambda, changing the order of lambda sites, or
growing a program with generated adapters for borrowed thin functions
requires a restart.

[Regression tests](../tools/test_extend.py) exercise retained callbacks,
suspended roots, generic calls across imports, rollback, certificate
failures and rebased traps. The [real compiler
benchmark](../bench/extensions.py) calls a saved lexer handle on each edit.

## Publication and reuse

The default engine uses checked IR. Both engines limit each live call to ten million instructions and serialize calls and publication. Handles resolve through the current generation's table every time.

For native sessions the first publication compiles all functions. On later edits the [native patch loader](../bootstrap/patch.c) compares lowered operations, operands and frame layouts per slot. An unchanged slot retains its machine code. Changed functions compile together in a new private image and all entries resolve before the active table switches. Transitive calls use the same table. Byte positions for traps come from the active IR, including after comment-only edits. Such an edit can bypass Clang entirely. The loader releases images that no longer own slots. If all 32 images still own code and the patch needs a new image, the loader selects the two with the fewest remaining IR instructions in total. It recompiles their surviving slots together with the changed functions. A successful update then holds 31 images. Until every replacement entry resolves, the old generation remains callable.

For an async function, the slot names a cold constructor. Its private poll
function lives in the same image. An edit to either part emits both. A
retained poll body can call a newly compiled synchronous function or
construct a task using a replaced slot. A suspended root pins its entire
generation, including the table and every poll function, until it drains
or traps. The next successful publication can then rebind the table.
If any stage of a patch fails, the previous table still works. Both direct
calls and polls recover a trap location from the current slot and
instruction, even when a comment moved the source without changing code.
The [suspended-task benchmark](../bench/async-patches.md) checks this update
path with two live children.

The lexer scans intervening trivia and reuses byte-identical declarations
in unchanged prefixes and suffixes only at neutral lexical boundaries.
It records one range per reused declaration, including the original
token count. If the token limit would fall inside a range, the lexer
scans it normally to identify the offending token.

Only the top-level declaration parser can consume a range. It copies
the syntax into the new arena and rebases its spans. If lookahead or
error recovery needs to inspect that range, the parser retries the
module with ordinary tokens. For example, inserting `pub ` just
before a function changes its interface even if all its previous bytes
are unchanged. [Boundary tests](../tools/test_live.py) compare diagnostics
with a fresh check and verify that the previous revision stays callable.
See the [compiler edit comparison](bench.md#declaration-ranges).

[Semantic reuse](../bootstrap/semantic_cache.c) requires matching module paths, imports, ordered type declarations and template headers.

The checker first compares declarations in source order, excluding
generated specializations. If names, kinds, headers and constant values
match throughout, it can walk both lists together. A difference selects
the full dependency comparison. Publication uses the interface comparison
from verification of this candidate against the same active snapshot.
It still checks slot pinning and captured environments separately.

The checker pairs ordinary functions and scalar constants by module and name. Inserting, removing or moving a helper can preserve the type checks of unrelated bodies. New global names can conflict with existing parameter or local names, so replay checks that each name is still free at its binding site. Removing or changing a function header invalidates its direct callers and users that pass it as a callback, including qualified references from another module. The checker reevaluates constants and rechecks consumers when a declaration or its value changes, including changes through another constant.

Editor snapshots can reuse IR when adding helpers and when undoing the
addition leaves a contiguous prefix of slots. A hole forces fresh lowering.
On a constant edit, only unchanged, semantically replayed bodies without
function clauses can reuse IR. This covers transitive constant dependencies
and ensures an affected precondition or postcondition is lowered again.
These structural changes run fresh proof checks. Live publication keeps
its separate compatibility requirements.

Eligible unchanged bodies reuse their type checks. Supported values include integers, booleans, enums and nested combinations of arrays, records, `Option` and `Result` over these leaves. A shared or mutable slice can have one of these element types. The eligibility check visits up to 128 nodes per type, counting repeated aliases each time but visiting an array element type just once. This bounds the work for shapes like `Result<T,T>` nested through a chain of aliases. Larger shapes and aggregates containing callable fields take the full path. See the [nested replay regression](../tools/test_nested_cache.py). Replay reconstructs each tagged payload, propagation result and match-arm scope. Introducing a visible `Some`, `None`, `Ok` or `Err` declaration invalidates uses of that constructor. A new name conflicting with a match binding still produces an error. A replayed slice body repeats the loan analysis and restores the external effect of indexing an exclusive slice. The reuse count refers to body type checks. It excludes the expense of repeated ownership analysis. Replay resolves nominal types and field names in the new snapshot. It accepts calls through a synchronous or async thin callback parameter with a supported signature. Thin callback locals can take a named function, a callback parameter or another simple slot. Replay rechecks each initialization, assignment and function-valued call argument to reconstruct conversions and effect bounds. An inferred slot retains the declaration’s bound across reassignment. It cannot assume the initializer’s narrower implementation effects. The checker rebinds names to the new snapshot, reconstructs direct and indirect call effects and recomputes the effect fixed point. Generic calls still resolve their type arguments and enqueue concrete instances in the new snapshot. Complex bodies and host builds use the full checker. Unchanged IR can be copied with rebased spans. Lambda-bearing generations conservatively rebuild IR. Unchanged functions can [reuse mandatory symbolic proofs](verification.md) through stable direct calls.

A generic call with primitive type arguments can reuse argument checks
under an unchanged template header. If all modules retain their ordered
headers, a concrete instance can also reuse an eligible body with the
same module, template name, argument identities and source bytes. The
checker compares actual types within a template bucket. It never treats
a generated number as a specialization identity. Discovery order still
determines lowered slots. Reordering the active set can require a restart.
Contracts, expansion depth, instance limits and effects are checked again.
See the [paired measurements](../bench/instance-replay.md).

An unchanged async body can reuse ordinary expression checks alongside
direct task calls and scoped joins. Replay reconstructs task and join
types in the new arena. It checks cold calls and consumption expressions
again to rebuild effects, then repeats the complete ownership and
suspension analysis. Adding a declaration named `yield_now`, `sleep_ticks`,
`read_byte`, `cancelled` or `request_cancel` invalidates prior uses of
the corresponding intrinsic. Replay also rechecks cancellation requests
against the new join handle. Lambda initializers, callable projections and other unsupported
nodes still require a full body check. The reuse counter counts bodies,
including those with some expressions checked again.

Publication and status replies describe the active generation, including after a rejected candidate.

| Counter | Meaning |
| --- | --- |
| `syntax_reused` | Reused parsed declarations |
| `semantic_reused`, `semantic_checked` | Replayed and fully checked named function bodies, including concrete specializations and excluding nested lambdas |
| `reused`, `proof_reused` | Copied IR bodies and reused proof results |
| `native_backend` | Native session backend, `clang` or `llvm` |
| `native_emitted`, `native_images` | Newly emitted native functions and retained shared objects |
| `native_compacted` | Number of unchanged functions included in `native_emitted` to consolidate images |
| `native_full` | True when all functions were emitted, including initial native publication |

See [interpreter latency](../bench/results.md), [generic edits](../bench/mixed-results.md), [native patch latency](../bench/patch-results.md) and [real compiler edits](../bench/seed-results.md).

## Editor and agent protocols

Run `build/c100 lsp` as a [stdio language server](editor.md). It accepts incremental edits and full replacements, reports UTF-16 positions, discards stale document versions and supports document symbols, hover, local definitions and references. Open documents are checked from their supplied text. Imported sources come from disk beside the opened file. Current-document features do not search other unsaved buffers. Invalid syntax can prevent the symbol index from being produced.

Run `build/c100 mcp DIRECTORY` for a newline-delimited JSON-RPC MCP server. The default directory is the working directory. Use a trusted project root. The tools `c100_check`, `c100_index` and `c100_prove` accept a single string argument named `file` pointing to a C100 source under that directory. They read source and return structured compiler results. The [library discovery tools](discovery.md) query installed public modules. No tool edits files, compiles native code or runs a program. Both servers run the installed C100 handlers with host adapters. They share the CLI discovery commands. The [MCP server](mcp.md) checks project sources in a child process.

Tests in [test_session.py](../tools/test_session.py), [test_live.py](../tools/test_live.py), [test_async.py](../tools/test_async.py), [test_service.py](../tools/test_service.py) and [test_proof.py](../tools/test_proof.py) exercise these boundaries.
