# Requiring a certificate for check, run or build

Use the stage-zero driver’s `--require-cert FUNCTION ARTIFACT` option to
require successful replay of one named root function before interpreting
a program or producing a native executable or C library. The
[standalone C library builder](direct-dist.md#require-certificates-for-a-c-library)
also accepts up to 16 distinct function names with optional
`@RULE` pins for its [supported rules](seed-certificates.md) and
[exact parameters](seed-certificates.md#pin-the-exact-checked-values).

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

## Requiring a particular rule

Use `FUNCTION@RULE` to require an exact version of the root proof rule.
For example, a [scan](scan-certificate.md) using v2 proves first match
or absence. A valid v1 file proves the older safety and termination claims.

```sh
build/c100 prove std/mem.c100 --strict --certify find_byte -o build/find.cert --json
build/c100 check std/mem.c100 --json --require-cert find_byte@slice-scan-v2 build/find.cert
```

A pinned check reports `requiredRule`. A different rule, even a newer
version, fails the check. Without a pin the artifact selects any
compatible rule. Unknown rule names and repeated functions, including
a mix of pinned and unpinned requests for one name, are usage errors.

A [byte predicate](predicate-certificate.md#requiring-an-expected-set) can
also require the exact accepted set with `FUNCTION@byte-predicate-v1=MASK`.
[Byte prefix scans](prefix-certificate.md#requiring-a-particular-scan) additionally bind the start policy with `FUNCTION@byte-prefix-v1=bounded:MASK` or `FUNCTION@byte-prefix-v1=clamped:MASK`.
[Byte conversions](map-certificate.md#reading-a-result-or-enforcing-a-policy) accept an exact table of all 256 outputs and, for tagged results, the qualified error enum and its ordered members.
[Byte folds](fold-certificate.md#reading-and-requiring-the-result) can pin a radix and permutation, as in `little@byte-fold-v1=256:3210`. A mapped fold also takes the full byte conversion table.
[Guarded windows](window-certificate.md#replay-and-exact-pins) take either an exact sequence with `FUNCTION@byte-literal-v1=HEX` or a permitted set with `FUNCTION@byte-range-v1=MASK`.
For other claims such as a particular divisor or byte order, inspect
the reconstructed claim and retain that artifact separately. A rule alone guarantees neither caller
safety nor the correctness of the executable.

## Requiring several functions together

Repeat `--require-cert` for up to 16 distinct root functions. Each file
binds one typed root and any [required callees](call-certificate.md). Each proof must replay independently
against the same checked program. One claim cannot supply an assumption
for another.

```sh
build/c100 prove std/math.c100 --certify midpoint -o build/math.cert
build/c100 prove std/math.c100 --certify clamp -o build/clamp.cert
build/c100 check std/math.c100 --json \
    --require-cert midpoint build/math.cert --require-cert clamp build/clamp.cert
```

With multiple requests, `certificate` reports the overall outcome.
A `certificates` array replaces the singular `function` field. Each entry
contains a `function` and its `status` in command-line order. The driver
stops at the first failure and reports later entries as `skipped`.
Duplicate names and more than 16 requests are usage errors. The limit
bounds the amount of synchronous replay per candidate. All the same
checks run before restoring a cached executable. The [set regression
tests](../tools/test_certificate_set.py) include replacement of every
artifact in turn, output and cache aliases, and live rollback.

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
