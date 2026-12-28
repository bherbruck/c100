# Using a range proof across calls

[The quarter example](../examples/quarter.c100) computes
`midpoint(x, midpoint(x, y))` using the installed math library. With
`x <= y`, the inner result lies between the inputs. This establishes
the ordering required for the second call. Its result lies between
`x` and the inner result, and hence between `x` and `y`.

```sh
build/c100 prove std/math.c100 --certify midpoint --proof-cache build/lemmas -o build/mid.cert
build/c100 prove examples/quarter.c100 --certify lower_quarter --proof-cache build/lemmas -o build/quarter.cert --json
build/c100 replay-proof examples/quarter.c100 lower_quarter build/quarter.cert --json
build/c100 run examples/quarter.c100 --require-cert lower_quarter build/quarter.cert
```

The artifact includes one proof of the imported midpoint for both calls.
Independent replay requires the checked source graph, the artifact and the
installed checker. It never consults the candidate generator or lemma cache.
The selected claim covers the range and the call preconditions. The two
exact values in `main` remain runtime tests. The symbolic verifier can
report unknown on them under `--strict`.

## Rule and trust boundary

The frontend binds each callee. The [extractor](../bootstrap/certificate.c)
requires two parameters and a result of one common type, `u8`, `u16`
or `u32`, and precisely the ordered input and inclusive range contract
shown in the example. A leaf must satisfy the existing
[ordered quotient rule](certificates.md). Other bodies consist of a
single return expression made of direct calls and parameter references.
The graph must be acyclic. There is no assumed contract at a recursion
boundary and no support for arbitrary expressions, indirect calls,
generic instances, async functions or foreign premises.

The `ordered-calls-v1` header records the signature flags, effect masks,
ordered operations and fully qualified targets. Each reachable declaration
appears once in a versioned `C100-DEPENDENCY 1` section. The header binds
the profile, target, exact typed propositions and inference rules.
Proof rows follow in dependency order with the root last. For example,
after the five midpoint rows the quarter evidence ends with

```text
use 1 0 1 2
use 1 0 2 3
```

The four integers are the first call number for this callee (starting
at one), lower operand, upper operand and output. Operands 0 and 1
denote the parameters. Outputs start at 2. The [C100 kernel](../tools/cert.c100)
checks every operand against the typed call and requires a previously
replayed range proof of the same width for the bound declaration. Each
row can use only parameters or earlier outputs. To establish `a <= b`,
follow a prior upper bound on the left or a prior lower bound on the
right. Each step decreases an operand ID. Equality, the input lower
bound on the left and the input upper bound on the right close the
derivation. Every intermediate then lies in the original interval by
transitivity. Two arbitrary results in the same interval need not be
ordered. The kernel rejects an unproved substitution even if the supplied
rows agree with the new source.

One artifact supports at most eight calls per body, sixteen declarations
including the root and 8 KiB in total. A large graph can exhaust the byte
limit first. Oversize issuance fails without replacing an existing artifact.
[Mutation and publication tests](../tools/test_call_certificate.py) cover
these bounds, shared dependencies, cycles, stale and forged evidence,
and background replay in both engines.

## Changes and cost

Each [cache](proof-cache.md) slot stores the local proof rows and that
lemma's complete transitive goal. A dependency edit invalidates its consumers
even if their own text remains unchanged. Each consumer walks its own
dependencies in first-use postorder so a shared child reached from a sibling
does not reorder its key. Unrelated definitions, source positions and
parameter names do not affect this match. Direct mapping can evict a valid
entry. Cache writes for earlier successful lemmas may survive a later failure.
The named artifact publishes only after every check succeeds.

Run `python3 bench/proof_dependencies.py --cpu 2 --json build/imports.json`
with an available CPU number. This [benchmark](../bench/proof_dependencies.py)
uses four modules, two distinct quotient leaves, an intermediate helper
calling one leaf twice and a root consuming the other leaf and the helper.
Each cycle starts with an empty directory, repeats issuance, then changes
one leaf divisor from 2 to 3. It checks hit identities and independently
replays each output outside the timer. The following sample used Linux
x86-64 and GCC 14 at `-O2`, four warmups and 40 measured cycles. Each time
is median / nearest-rank p95 in milliseconds.

| Cache | Hits | Whole command | Construction | Replay |
| --- | ---: | ---: | ---: | ---: |
| Empty | 0/4 | 10.18 / 13.74 | 0.48 / 0.73 | 1.38 / 1.87 |
| Warm | 4/4 | 5.60 / 7.24 | 0 / 0 | 1.39 / 1.79 |
| One leaf changed | 1/4 | 8.72 / 11.34 | 0.46 / 0.68 | 1.53 / 1.96 |

Construction and replay include loading each installed tool once and
executing it with fresh facts per lemma. The whole command includes process
startup, source checking, cache I/O and publishing the file. A warm hit
still checks every premise. The JSON fields `lemmas` and `lemmaHits` count
the root as well as dependencies. `cacheHit` requires a successful all-hit
request. The `dependencies` list excludes the root.
