# Requiring a certificate for check, run or build

Use the stage-zero driver’s `--require-cert FUNCTION ARTIFACT` option to
require successful replay of one named root function before interpreting
a program or producing a native executable.

```sh
build/c100 prove examples/midpoint.c100 --certify midpoint -o build/midpoint.cert
build/c100 check examples/midpoint.c100 --json --require-cert midpoint build/midpoint.cert
build/c100 run examples/midpoint.c100 --require-cert midpoint build/midpoint.cert
build/c100 build examples/midpoint.c100 -o build/demo --cache build/local-cache --require-cert midpoint build/midpoint.cert
```

Only the first command writes evidence. Each subsequent invocation loads
the candidate source and its imports, checks any supplied dependency lock
and enforces the program’s normal mandatory proofs. It then reconstructs
the selected proposition and replays the supplied evidence. Replay must
succeed before lowering, execution or a native cache lookup. A stale claim,
invalid proof or missing artifact leaves any previous executable in place.
To recover, inspect the changes and issue appropriate evidence separately.

## Reading results

A successful `check --json` includes these fields with the usual revision
and diagnostics.

```json
{
  "ok": true,
  "certificate": "checked",
  "scope": "typed-ast",
  "function": "midpoint",
  "whole_program": false,
  "native_code": false
}
```

| Replay outcome | JSON `certificate` | Command behavior |
| --- | --- | --- |
| Evidence checked | `checked` | Continue normal checking, execution or build |
| Unsupported or absent function, stale or malformed evidence | `rejected` | E0700, exit 1 |
| Unreadable or missing artifact, checker failure | `tool failure` | E0700, exit 2 |

An earlier error such as a type error omits replay fields. Check the overall
`ok` as well. A later freestanding profile check can still fail. Successful
`run` retains the program’s exit status and ordinary trap behavior.

## Scope and constraints

- The [certificate](certificates.md) covers the selected typed function and
  its admitted obligations. Other functions, execution paths, scheduler
  behavior, external code, compiler correctness and executable integrity
  remain outside the claim. Runtime checks stay enabled.
- Use an unqualified root function name and a readable regular artifact.
  A final symlink in the artifact path is rejected. Keep evidence separate
  from build outputs and cache records. Output aliases, including hard links,
  and collisions with the selected native cache record are rejected.
- The profile targets `x86_64-pc-linux-gnu`. A different target or `--host`
  is a usage error. Shared libraries, x86 freestanding builds and async
  applications can require evidence for an eligible synchronous function.
- [Native executable caching](build-cache.md) keeps its existing profile
  restrictions and trust requirements. An executable built without this
  option can be reused after fresh successful replay against the current
  source. The cache supplies no evidence. The separate [proof cache](proof-cache.md)
  is available only during issuance.
- Use a trusted installation, toolchain and local files. Keep the inputs
  stable during a command. Replacing evidence after replay does not revoke a
  running program or an existing executable. For continuous updates see
  [live publication](live-certificates.md).

[Regression tests](../tools/test_build_certificate.py) exercise cold and
warm builds, rollback, alias protection, profile checks and recovery.
