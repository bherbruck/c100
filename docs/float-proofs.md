# Exact product bounds and floating-point counterexamples

The hosted compiler implements two narrow cases from
[Addendum 003 §2](../spec/C100-Addendum-003.md). A product can receive a
certificate for its finite result and absolute rounding error. The increment
example has a checked counterexample. Both use the stored IEEE inputs.

## Check the bound

Run these commands from a checkout with a built compiler.

```sh
src=examples/numerical/accuracy.c100
build/c100 prove "$src" --strict --json
build/c100 prove "$src" --certify product -o build/product.cert --json
build/c100 replay-proof "$src" product build/product.cert --json
build/c100 check "$src" \
  --require-cert product@ieee-product-v1=64:1:1000000000 build/product.cert
```

The [function](../examples/numerical/accuracy.c100) has two finite operands
of magnitude at most 1000. It returns their product rounded once to binary64
using nearest, ties to even. The last postcondition is proof-only.

```c
#ensures(abs(real(result) - real(x) * real(y)) <= rational(1, 1000000000))
```

Here `real` embeds a finite stored value exactly, mapping either zero to
mathematical zero. The bound is an exact fraction with two unsigned 64-bit
decimal integers and a positive denominator. The clause generates no runtime
instructions. The executable preconditions and finite-result postcondition
retain their runtime guards.

The compiler recognizes this entire formula in the final clause of a
synchronous, nongeneric function with one return statement. Parameters can
be renamed. Use the order of premises, operand references and body shown
in the example. Both parameters and result must all be f64 or all be f32.
The product rule checks at most 64 exact clauses in one loaded graph,
including imports. A malformed expression, a missing finiteness premise or
an unsupported body cannot discharge this mandatory goal. General real
expressions, relative error, prior decimal conversion error, measurement
error and proofs of arbitrary floating computations remain outside the rule.

The exact magnitude is at most 1,000,000, in the binade starting at 2^19.
The [integer checker](../tools/rounding.c100) validates the enclosure and
the spacing of each exponent field, including the subnormal region.
The driver cross-checks the exact fraction against the largest half-gap by
integer division with upward rounding.

| Format | Largest spacing | Maximum absolute error | Second evidence row |
| --- | --- | --- | --- |
| binary64 | 2^-33 | 1/17179869184 | 52 1023 33 34 |
| binary32 | 2^-4 | 1/32 | 23 127 4 5 |

The first evidence row is 1000 1000 1000000 19, recording the operand
limits, endpoint and highest binade. The second records fraction bits,
bias and the negated spacing and half-gap exponents. Replay checks both
rows against the reconstructed typed function and the strict-ieee-v1
profile. Changing the width, bound or operation requires new evidence.

The optional policy suffix `=width:numerator:denominator` pins the stated
integers exactly, including the unreduced denominator. A bare rule name
permits another proved bound. With `--proof-cache DIR`, the compiler
may reuse a matching candidate after a fresh replay. JSON reports
`derive_ns` and `replay_ns` for evidence processing. The mandatory
elaboration check precedes that work and runs even on a cache hit.

## Replay a failure

```sh
build/c100 prove examples/numerical/increment_delta.c100 \
  --certify increment_delta -o build/increment.cert --json

build/c100 eval tools/rounding.c100 replay_increment --root . 64 \
  4845873199050653696 4845873199050653696 0
```

The first command exits 1 with E0701 and leaves the requested output
untouched. At x = 2^53, the sum rounds back to x. Subtraction gives zero.
The second command checks these three words and prints 1. For binary32
the corresponding input is 2^24.

To refute the product claim, change the denominator in the binary64
example to 17179869185. The same certification command then returns
the arguments for this replay.

```sh
build/c100 eval tools/rounding.c100 replay_product --root . 64 1 17179869185 \
  4649966615260037120 4649966615260037122 4693313761673478146
```

The witness reaches the exact maximum absolute error. The checked C100
program verifies the domain, the rounded word and the strict violation
before the driver reports a refutation. JSON carries each argument as a
decimal string to preserve all 64 bits. Missing or inconsistent checker
inputs yield E0700 with unknown status and exit 2. An ordinary proof
timeout also leaves the claim unknown. Neither path issues evidence.

## Publication and trust

The installation supplies the trusted [checker](../tools/rounding.c100),
[integer IEEE evaluator](../tools/ieee.c100) and
[exact fraction comparison](../std/proof.c100). A candidate with an exact
product obligation retains one checked copy of this closed integer program.
Module coverage, replay workers and in-memory derivation borrow the same
snapshot. A new candidate reloads and checks the tools. Live commit compares
all three complete source files again, even if sizes and timestamps are
unchanged. Watch subscribes to edits and retries after repair. Delayed native
and C API publication recheck after linking. A stale candidate cannot replace
the active revision. Restoring identical bytes permits another attempt.

This is a consistency check under the existing trusted-installation and
private-cache assumptions. It does not authenticate the toolchain, sandbox
a malicious linker or lock the filesystem against concurrent writers.
Replay still trusts source elaboration, the typed rule matcher, the
integer interpreter and the [rounding model](rounding.md). Evidence covers
the named function under its premises. Native code, callers and other
program properties need separate checks.

```sh
python3 tools/test_float_proofs.py build/c100
python3 tools/test_float_snapshot.py build/c100
python3 tools/test_float_live.py build/c100
```

For a refutation request, use `--certify` without `--strict`. The
strict symbolic pass runs before certificate selection and may stop
with an unknown postcondition. The replay checker only reports a
counterexample after validating all operand and result words.
