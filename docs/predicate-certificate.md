# Exact accepted sets for byte predicates

`byte-predicate-v1` checks every input to a function of type
`bool f(u8 x)`. For example, the decimal digit predicate in
[std.json](../std/json.c100) accepts exactly bytes 48 through 57.
Use an explicit expected set to keep this behavior fixed across changes.

```sh
build/c100 prove std/json.c100 --certify digit -o build/digit.cert --json
build/c100 replay-proof std/json.c100 digit build/digit.cert --json
digits=00000000000000000000000000000000000000000000000003ff000000000000
build/c100 check std/json.c100 --require-cert "digit@byte-predicate-v1=$digits" build/digit.cert --json
```

The report lists the accepted inputs in `acceptedBytes` in ascending
order. `acceptedMask` encodes the same set as exactly 64 lowercase hex
digits, most significant digit first. Bit `n`, counting from bit 0 at
the right, is set exactly when input `n` returns true. For digits, ten
bits starting at bit 48 are set. The mask encodes all 256 answers
directly. No hashing or external lookup is involved.

## Requiring an expected set

`FUNCTION@byte-predicate-v1` pins the rule. `FUNCTION@byte-predicate-v1=MASK`
additionally pins every answer. Build the mask from an independently
chosen policy. For example, Python can encode a set of allowed bytes.

```python
allowed = set(b"0123456789")
print(f"{sum(1 << value for value in allowed):064x}")
```

With this policy in place, a newly issued, valid artifact for a predicate
that accepts an extra byte fails the requirement. A source rewrite with
the same behavior can pass once evidence for the new body is supplied.
The old artifact remains bound to the old typed program. The same policy
works with [live derivation](live-certificates.md), where every new
candidate must preserve the expected set.

```sh
build/c100 live std/json.c100 --derive-cert "digit@byte-predicate-v1=$digits"
```

Malformed masks are usage errors. A valid mask that disagrees with
replayed evidence rejects the candidate. An unpinned report describes
what the predicate accepts. Deciding whether those bytes satisfy a
protocol requirement still needs an independent specification.

## What replay checks

The [goal extractor](../bootstrap/certificate.c) recognizes a single
return expression built from `x` compared with `u8` literals using `<`,
`<=`, `>`, `>=`, `==` or `!=`, Boolean `!`, `&&` and `||`, and direct
calls of other eligible predicates passing the original parameter.
All operations must be free of effects. Contracts, other arguments,
indirection, generics, arithmetic, locals, control-flow statements
and async execution fall outside the rule. Even a short-circuited
branch must use supported, total operations.

The canonical header records each function's identity, type, effects,
flags, comparison operands, operator order and resolved call targets.
The expression uses postfix order. Each call names a zero-based slot
that binds the actual module and declaration. Every reachable function
appears once in the proof graph. Dependencies replay before the caller.
A shared helper is checked once per graph. A cycle rejects the rule.

The [constructor](../tools/derive.c100) computes comparison masks for
blocks of 16 consecutive input bytes. It combines these sets by complement,
intersection and union. Calls substitute results from earlier checked
helpers. Each function contributes four `set` rows, each with four
unsigned decimal 16-bit limbs. The first limb covers inputs 0 through
15 with input 0 in its low bit. The final limb covers 240 through 255.
Evidence rows follow dependency order, with the requested root last.

The [replay checker](../tools/cert.c100) checks the expression's stack
discipline, every call slot and the limb bounds. It then evaluates the
expression point by point over all 256 inputs. A call reads the answer
for that very byte from the already replayed helper. Each answer must
match its bit in the artifact. Evaluating both Boolean operands is
valid because this restricted language excludes effects and partial
operations, and the call graph is acyclic.

The `checked` array contains `byte-coverage`, `exact-accepted-set` and
`termination`. Termination follows by induction on the finite graph
and each finite expression. The proof concerns the checked source,
assuming sufficient execution resources. It establishes no time bound,
native-code property or guarantee for an enclosing parser. Trust extends
to the installed frontend, typed goal extraction, C100 checker and
interpreter, unsigned byte domain and Boolean substitution rule.
Ordinary mandatory checks and runtime guards remain in force.

The limits are 31 postfix tokens and eight direct call sites per
function, 16 distinct functions per proof, and the usual 8 KiB artifact
and tool fuel limits. [Regression tests](../tools/test_predicate_certificate.py)
check the four JSON and four HTTP predicates, including every accepted
and rejected byte in the interpreter and native builds at both optimization
levels. They also cover nested calls through a shared import, invalid
rules and evidence, forged dependency tables, cache repair, pinned
publication and live rollback.
