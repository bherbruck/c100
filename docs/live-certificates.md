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

## Publication order

1. A stale reload base or an active async task prevents a new attempt. The session keeps the running generation pinned.
2. The compiler checks the candidate and its normal mandatory obligations, prepares its checked IR and compares interfaces against the active generation.
3. For an eligible candidate the compiler reconstructs each selected claim from that candidate's typed syntax and replays the supplied evidence synchronously. It checks the artifact again even when every function body is reused. This operation never issues or replaces evidence.
4. Only successful replay allows native patch compilation and publication to proceed. The compiler switches the active table only after all required work succeeds. A failure leaves the previous revision, callable handles, code and step state intact.

There is no background proof queue. A replay result belongs to the checked candidate inside that one serialized publication attempt. File events during a watch attempt can schedule a later attempt. Changing or removing the on-disk artifact does not revoke an already active revision.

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
