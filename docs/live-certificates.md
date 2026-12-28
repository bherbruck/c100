# Requiring proof replay during live publication

Use `--require-cert FUNCTION ARTIFACT` to require checked evidence for one named root function in a [live session](live.md). Issue the [certificate](certificates.md) separately.

```sh
build/c100 prove examples/midpoint.c100 --certify midpoint -o build/midpoint.cert
build/c100 live examples/midpoint.c100 --require-cert midpoint build/midpoint.cert
```

At the prompt, try `call midpoint 40 46`, `status`, `reload 1` and `quit`, one command per line. The first call returns 43. The first successful reload publishes revision 2. The same option works for automatic updates and shared sessions.

```sh
build/c100 watch examples/midpoint.c100 --require-cert midpoint build/midpoint.cert --call midpoint 40 46
build/c100 serve examples/midpoint.c100 --session arithmetic --require-cert midpoint build/midpoint.cert
```

Run each foreground command separately. Put the option before a watch action. The server selects the function and artifact at startup. Session clients cannot change either one. The option also works with `--native` and the optional LLVM backend.

## Requiring a particular rule

The [exact rule requirement](build-certificates.md#requiring-a-particular-rule)
also works for live publication. Run either command after issuing the
file in the linked example, or use the second command alone.

```sh
build/c100 live std/mem.c100 --require-cert find_byte@slice-scan-v2 build/find.cert
build/c100 live std/mem.c100 --derive-cert find_byte@slice-scan-v2
```

Active entries include `requiredRule` when pinned. The in-memory
constructor always issues the current rule. A pin to a legacy rule
therefore requires a file with that legacy proof. A mismatch rejects
the candidate, including when background work finishes after the file
has changed. Each job checks its frozen inputs. For a
[byte predicate](predicate-certificate.md#requiring-an-expected-set),
`FUNCTION@byte-predicate-v1=MASK` also checks the exact set of accepted
bytes before publishing a file-backed or derived candidate.

## Several required functions

Use the [same repeated options as a build](build-certificates.md#requiring-several-functions-together).
For example, after issuing the two math certificates, run

```sh
build/c100 live std/math.c100 --require-cert midpoint build/math.cert \
    --require-cert clamp build/clamp.cert
```

A candidate is published only after every requested proof replays.
For two or more functions, replies contain `activeCertificates` with
one checked entry per function at the same active revision. A rejected
replay identifies the candidate's `failedCertificate` by name. If the
second check fails, a successful first check cannot update any part of
the active generation. Watch monitors all requested files, including
ones after the first failure. A successful retry replays the full set.

## Synchronous publication order

1. A stale reload base or an active async task prevents a new attempt. The session keeps the running generation pinned.
2. The compiler checks the candidate and its normal mandatory obligations, prepares its checked IR and compares interfaces against the active generation.
3. For an eligible candidate with file requirements the compiler snapshots the checker and supplied evidence, reconstructs each selected claim from the candidate's typed syntax and replays the evidence synchronously. It checks each artifact even when every function body is reused. This operation never issues or replaces evidence.
4. Every [imported range proof](call-certificate.md) must replay against the candidate imports. Only successful replay allows native patch compilation and publication to proceed. The compiler compares the source, imports and proof inputs with the snapshot before publication and again after native linking. A change yields `stale inputs`. The compiler switches the active table only after all required work succeeds. A failure leaves the previous revision, callable handles, code and step state intact.

Ordinary `reload`, startup and foreground `c100 watch` updates remain synchronous.
File events during a watch attempt can schedule a later attempt.
Changing or removing the on-disk artifact does not revoke an already
active revision.

## In-memory construction

In `live` and `serve`, use `--derive-cert FUNCTION` to require freshly
constructed evidence for a supported [typed claim](certificate-coverage.md).
Use it for claims whose operands or constants you plan to edit. For example,
start a session with the following command.

```sh
build/c100 live examples/midpoint.c100 --derive-cert midpoint
```

Edit the divisor, then submit `prepare 1`. The proof worker runs the
installed [constructor](../tools/derive.c100) and the independent
[checker](../tools/cert.c100) while the previous revision stays available.
The worker checks every required row against the typed goal. A success
code or the right number of rows alone cannot authorize publication.
Wait for `status` to show a checked job and use `commit 1` for the first
ticket. Startup and an explicit `reload` do this work in the foreground.

Derived requirements appear with `"evidence":"derived"` in the active
certificate report. Each such proof uses the ordinary encoding size limit.
No file or cache entry is written. Use `prove --certify` separately to
export a replayable artifact. You can mix both options for up to 16
distinct functions. A missing or stale file selected by `--require-cert`
still fails even if the constructor could regenerate it.

A candidate owns the checker and constructor sources and all supplied
evidence. The driver compares those bytes and the program's inputs again
before publication, including after native compilation. Changing the
constructor during background work makes that ticket stale. Each tool
is compiled at most once per attempt. Interpreter state, evidence and
fuel are separate for each claim. The standalone `c100 watch` command takes supplied evidence only. Ordinary builds retain their existing policy.

Run `python3 bench/proof_jobs.py --derive` to compare synchronous reload,
calling the old handle during construction and the complete staged edit
under 16 simultaneous proof requirements. The [regression suite](../tools/test_derive_jobs.py)
checks false evidence, failed tools, mixed policies and stale completions.

## Schedule proof work on save

```sh
build/c100 serve examples/midpoint.c100 --session numbers --watch --derive-cert midpoint
```

From another terminal, inspect `build/c100 client numbers update`.
Change the divisor to 3 and save. The [shared session](live.md#watch-a-shared-session)
checks the candidate, then starts construction and replay in a child.
Completion wakes the server even with no clients connected. Publication
requires every claim to pass and every captured input to remain current.
Call `build/c100 client numbers call midpoint 40 46` after revision 2.
It returns 42. A body of `return a;` falls outside the rule. Saving it
retains revision 2 and reports the failed claim through `update`.

A newer observed save supersedes staged work. Replacing a required
artifact or an installed checker or constructor can also trigger a retry.
The server compares program, lock and proof inputs before and after a
native build. It serializes native work and the final switch with client
requests. Changes during native compilation can waste work. This mode
uses one pending job and keeps no persistent history or disk cache.
Stop the session and restore the example when done.

## Background replay

In `live` or `serve` with at least one required or derived certificate, use
`prepare REVISION` to keep calling the old code while the checker runs.
After the first example above, send these commands on separate lines.

```text
prepare 1
call midpoint 40 46
status
```

A successful prepare reply reports the still-active revision and a
`proofJob` object. The first job looks like this.

```json
{"ticket":1,"base":1,"state":"running"}
```

Use the actual ticket in the reply. A client that disconnects can
recover it through `status`. Check the state and choose an action.

| State | Meaning | Next command |
| --- | --- | --- |
| `running` | The worker has not reported a verdict. | `status` again later. An early `commit 1` returns `proof pending` if still running. |
| `checked` | All proofs matched the staged candidate. | `commit 1` attempts publication. The new revision is active only on success. |
| `rejected` or `failed` | A proof failed or the worker encountered a tool error. | `commit 1` consumes the job and reports the error. |

Use `discard 1` at any time to cancel that ticket. An earlier ticket
cannot commit or discard a newer job. There is room for one candidate.
A second prepare returns `proof job exists`. A successful ordinary
reload retires the job. A running async root keeps its current code
pinned. A `busy` commit may be retried after the task drains.

Preparation checks the program, mandatory proofs and interface on the
session thread. It captures the checked candidate, installed standalone
checker and all artifact bytes before starting one Linux worker process.
Replay runs there with a fresh interpreter and fuel budget for each
proof, a 30-second worker alarm and no publication access. The session
collects its exit status even when no requests are arriving. A signal,
an abnormal exit or a checker error cannot authorize publication.
Closing the session discards the staged code and stops any worker.
The background path requires Linux `close_range` support to release
inherited sockets. The synchronous replay path does not start a proof worker.

Commit compares the current revision, source and import bytes, module
locations, lock when supplied, checker and all artifacts. A change gives
`stale inputs` and consumes the ticket. These checks repeat after native
compilation, before any slot switch. As with a regular build, checks on
multiple files are sequential. They do not lock out external writers.
A commit always installs the exact checked snapshot. To apply later disk
edits, prepare a new candidate. Manual sessions require an explicit publication command. Native compilation and the final switch are
serialized. The [tests](../tools/test_proof_jobs.py) cover input
replacement during native compilation, malformed evidence, pinned tasks,
concurrent commit attempts, cancellation and stale tickets.

## Reading results and recovering

Publication and status replies include `activeCertificate` when the active revision passed required replay. For example, a rejected replacement at revision 1 can report these fields together.

```json
{
  "revision": 1,
  "ok": false,
  "error": "certificate rejected",
  "activeCertificate": {
    "function": "midpoint",
    "revision": 1,
    "scope": "typed-ast",
    "status": "checked"
  }
}
```

The error describes the attempted replacement. The evidence record describes the retained revision. Before any successful publication, revision 0 has no active evidence record. Ordinary sessions omit this field.

| Error | Meaning | Initial exit from live or serve |
| --- | --- | --- |
| `certificate rejected` | Unsupported claim, malformed evidence or mismatch with the candidate | 1 |
| `certificate tool failure` | Missing or unreadable artifact, or a checker failure | 2 |

For explicit sessions, repair the source or replace the evidence and retry with the current revision. Comment-only edits preserve the midpoint proposition. Changing its divisor changes the proposition, so issue evidence for the edited source before retrying.

Watch subscribes to the artifact as well as the source graph. A missing artifact can be created after startup. Atomic replacement by the issue command triggers a retry even when the source stays unchanged. Each successful publication runs the requested watch action once, including a successful artifact-only update. A failed attempt emits no action result.

The claim covers only the selected typed function and the goals admitted by the certificate profile. Calls still perform their runtime checks. Replay makes no claim about other functions, compiler correctness, machine code or foreign behavior. See [the regression tests](../tools/test_live_certificate.py) for examples of stale updates, native build ordering and recovery.
