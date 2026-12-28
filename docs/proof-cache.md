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
premises, operations, branch or loop structure, conclusions, selected
safety goals and versioned proof rules. Locations and parameter spellings do
not participate. Rules that admit calls, including [ordered calls](call-certificate.md),
[byte predicates](predicate-certificate.md) and [slice equality](equal-certificate.md),
include each reachable helper's identity, signature, typed goal and
dependencies. Every such helper requires independent replay before its
consumer. [Numerical dependency replay](numerical-dependencies.md) uses
the same cache protocol with its own strict floating-point profile.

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

## Multiple requirements in a single candidate

A [required set](build-certificates.md#requiring-several-functions-together)
loads the installed replay kernel once. A fresh interpreter checks each
function with an independent fact buffer, source-derived goal and fuel
budget. Nothing from that loaded program survives into the next candidate.
A missing checker on a retry blocks the candidate. The previous generation
keeps serving requests. This reuse works without an on-disk lemma cache.

The [set benchmark](../bench/proof_sets.py) builds sixteen independent
quotient certificates for a shared input file. It times a fresh check
process for each selection size, alternating ascending and descending order.
Issuance is outside the timer. Both drivers used the same source file,
GCC `-O2` and logical CPU 3 on Linux x86-64. The table shows median /
nearest-rank p95 in milliseconds over 40 checks after two warm-ups.

| Required functions | Load per proof | Load per candidate |
| ---: | ---: | ---: |
| 1 | 3.477 / 3.821 | 3.589 / 4.376 |
| 2 | 4.193 / 5.058 | 3.583 / 4.260 |
| 8 | 8.477 / 11.253 | 3.590 / 4.753 |
| 16 | 14.215 / 17.070 | 3.781 / 5.355 |

Multiple requirements and multiple declarations in one artifact share the loaded checker.
The [earlier implementation](https://github.com/bherbruck/c100/commit/10dfbc3)
loads the tool on every proof. Build each driver beside its own tools and
pass its path to the current benchmark.

```sh
taskset -c 3 python3 bench/proof_sets.py --compiler build/c100 --samples 40 --json build/sets.json
```
