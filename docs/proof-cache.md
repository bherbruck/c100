# Reusing integer lemmas

A [certificate](certificates.md) identifies a module and function. Its
arithmetic proof can apply to another function with the same proposition.
The optional disk cache keeps the derivation and rechecks every hit.

```sh
build/c100 prove examples/midpoint.c100 --certify midpoint \
    --proof-cache build/lemmas -o build/demo.cert --json
build/c100 prove std/math.c100 --certify midpoint \
    --proof-cache build/lemmas -o build/math.cert --json
build/c100 replay-proof std/math.c100 midpoint build/math.cert --json
```

Starting with an empty directory, the first run invokes the [C100 candidate
constructor](../tools/derive.c100). The second can reuse the same unsigned
32-bit lemma. Each invokes the separate [C100 replay kernel](../tools/cert.c100).
The final command only needs the source, the named certificate and the installed
replay implementation. A lemma file never serves as a bound certificate.

## Matching and invalidation

The compiler reconstructs the selected function's typed goal on each request.
The canonical lemma identifies the target, integer profile, width,
entry premise, expression and divisor or branch conditions and selections,
conclusion, selected safety
goals and versioned arithmetic rules. Locations and parameter spellings do
not participate. The rule accepts no helper calls, imported facts or foreign
assumptions. It therefore cannot reuse a proof across arbitrary changes to
a called function. Code requiring such dependencies remains unsupported.

Use a dedicated private cache directory. The compiler creates it with mode
0700. It checks the directory owner and rejects group or public access.
The directory contains at most 64 distinct slot names for this cache.
Each slot holds one record of at most 8 KiB. A slot number narrows lookup
only. A hit requires exact comparison of the canonical header and a
successful check of every proof row. A different goal, stale rule version
or invalid derivation requires fresh evidence. An unrecognized file in a
slot, a symlink, an inaccessible directory or a failing checker can stop
the command with exit 2. Use a separate output path outside the cache.

Writes use temporary files and atomic replacement. Concurrent commands may
replace one another's slots. Each checks its own evidence before publishing.
A failed request leaves its previous public certificate untouched. Successful
replay never removes execution guards.

## Measuring costs

The JSON fields `cacheHit`, `derive_ns` and `replay_ns` are included when
`--proof-cache` is present. Times cover the corresponding installed C100
tool's loading and execution. A hit skips construction. A rejected candidate
followed by a successful retry counts both replays. See the
[paired measurements](../bench/certificate-results.md) for whole-command
timings including the compiler process and file operations.
