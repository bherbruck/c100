# Exact bounds for fused and separate multiply-add

The [worked example](../examples/numerical/multiply_add.c100) computes
the same mathematical expression two ways. Under the strict IEEE profile
the explicit fused operation rounds once. Ordinary multiplication and
addition round twice. With binary64 inputs bounded by 1000 in magnitude,
the second operation can double the absolute error.

## Check the two functions

```sh
src=examples/numerical/multiply_add.c100
build/c100 prove "$src" --strict --json
build/c100 prove "$src" --certify fused -o build/fused.cert --json
build/c100 prove "$src" --certify separate -o build/separate.cert --json
build/c100 replay-proof "$src" fused build/fused.cert --json
build/c100 replay-proof "$src" separate build/separate.cert --json
build/c100 check "$src" \
  --require-cert fused@ieee-fma-v1=64:1000:1000:1000:1:17179869184 build/fused.cert \
  --require-cert separate@ieee-mul-add-v1=64:1000:1000:1000:1:8589934592 build/separate.cert
```

Each optional pin specifies the width, three input limits in parameter
order, numerator and denominator. All six are canonical unsigned decimal
integers. Equality is exact, including the unreduced denominator. Using
only the versioned rule name allows other verified domains and bounds
under that rule.

## Accepted claims

Use three parameters and one result of the same floating type, either
binary32 or binary64. Use these clauses in order.

```c
#requires(finite(x) && finite(y) && finite(z))
#requires(abs(x) <= 1000.0 && abs(y) <= 1000.0 && abs(z) <= 1000.0)
#ensures(finite(result))
#ensures(abs(real(result) - (real(x) * real(y) + real(z))) <= rational(1, 17179869184))
```

The input limits may differ. Each typed literal must equal an integer
from 1 through 1000 after conversion to the declared format. Denote the
limits by A, B and C. Both signs, signed zeros and subnormals are covered.
Zero inputs satisfy the entry requirements. The exact rational consists
of a nonnegative `u64` numerator and a positive `u64` denominator.
The final clause concerns the stored inputs. The proof excludes prior
measurement and decimal conversion error.

| Rule | Complete body | Error enclosure | Replay also checks |
| --- | --- | --- | --- |
| `ieee-fma-v1` | `return fma(x, y, z);` | One half-gap for the exact sum | The call resolves to the fused intrinsic |
| `ieee-mul-add-v1` | `return x * y + z;` | Product half-gap plus sum half-gap | The rounded product stays in the product interval |

The matcher uses checked bindings, permits parameter renaming and requires
a synchronous nongeneric definition. Changed operand order, reassociation,
extra statements, substituted calls, missing guards or a different real
formula fall outside these rules. The finite guards execute at runtime.
The exact clause is mandatory and has no runtime fallback.

## How the enclosure is checked

Write P = A × B and S = P + C. The exact product lies in [−P, P].
Every endpoint A, B, C, P and S is an integer no larger than 1,001,000.
Each fits exactly in both supported formats. The independent
[C100 checker](../tools/rounding.c100) encodes and decodes these endpoints
on the exact integer grid and checks multiplication, addition and fused
evaluation at the positive endpoints.

For the separate operation the addition receives an already rounded
product. Suppose an exact product in [−P, P] rounded above P. The
representable point P would be strictly closer than that rounded result.
This contradicts nearest rounding. The lower endpoint follows by symmetry.
Thus the interval [−P, P] also encloses the rounded intermediate. Both the
fused exact sum and the sum of the rounded product with z lie in [−S, S].
These intervals include cancellation and require no outward padding
because all endpoints are exactly representable.

For a positive integer radius R let k be the largest integer with
2^k < R. The half-gap h(R) on the closed interval is

```text
k = ceil(log2(R)) − 1
h(R) = 2^(k − precision)
precision = 24 for binary32, 53 for binary64
```

The checker walks every exponent field through k, including the
subnormal region and the join to the next field. When R is a power of
two, the last checked join is exactly R. The spacing doubles beyond
the join, where no legal exact value lies. The endpoint itself rounds
exactly. In particular k is −1 at R = 1. This argument applies also
to −R by symmetry. A radius just above a power of two requires the
larger spacing.

The [grid argument](rounding.md) bounds nearest rounding by h(R).
A fused computation has error at most h(S). The triangle inequality
gives h(P) + h(S) for two roundings. An absolute bound remains meaningful
even when the mathematical result is zero. See the
[counterexamples](#constructing-counterexamples-inside-the-input-box)
for the cases where both errors can attain their maxima together.

| Input limits | Width | Fused enclosure | Separate enclosure |
| --- | ---: | ---: | ---: |
| 1000, 1000, 1000 | 64 | 1/17179869184 | 2/17179869184 |
| 1000, 1000, 1000 | 32 | 1/32 | 2/32 |
| 8, 7, 8 | 64 | 1/281474976710656 | 2/281474976710656 |
| 1, 1, 1 | 32 | 1/16777216 | 3/33554432 |
| 1, 1, 1000 | 64 | 1/17592186044416 | 1025/18014398509481984 |

### Evidence

After the typed goal, the artifact carries three rows. For the separate
example they are

```text
mad 1000 1000 1000 2
mad 1000000 1001000 19 19
mad 34 34 2 34
```

1. The first row binds A, B, C and the number of roundings.
2. The second records P, S and the exponents of their endpoints,
   floor(log2(P)) and floor(log2(S)).
3. The last gives p and s for the chosen product and sum half-gaps
   2^−p and 2^−s, followed by the numerator and denominator exponent
   of the combined bound.
   For two roundings those integers are 1 + 2^(p−s) and p. For a single
   rounding they are 1 and s. The fused artifact uses the row tag `fma`.

Earlier v1 proofs cover the entire fields containing P and S. Issuers
preserve these rows whenever that enclosure meets the requested ratio.
Otherwise both issuers derive the closed-interval half-gaps above.
This keeps existing artifacts byte-compatible. When the smaller bound
is needed, replay checks the same endpoint exponents and the extra bit
of precision at each exact join. A stale row from a different box or
a smaller spacing at any other point is rejected.

The following command checks the refined two-round enclosure
in the final row of the table. With P = 1 and S = 1001, the two gaps
contribute 1 and 1024 units of 2^−54.

```sh
build/c100 eval tools/rounding.c100 multiply_add_bound --root . \
  64 2 1 1 1000 1025 18014398509481984 1 1001 0 9 54 44 1025 54
```

It prints 1. Changing the denominator to 18014398509481985 gives 0.
The tool checks a candidate enclosure. The certificate replay paths
additionally require the canonical rows for the exact source contract.

C100 checks the proposed field values, aligns the half-gaps and compares
the exact enclosure with the required fraction using wide integer digits
and [successive quotients](../std/proof.c100). The driver also checks the
threshold using unsigned division and remainders. Run the integer checker
directly for the separate example with

```sh
build/c100 eval tools/rounding.c100 multiply_add_bound --root . \
  64 2 1000 1000 1000 1 8589934592 1000000 1001000 19 19 34 34 2 34
```

The arguments are width, roundings, A, B, C, numerator, denominator, then
the eight fields from the final two rows. The checker prints 1 for a
sufficient bound and 0 for an insufficient enclosure. Negative values
identify invalid arguments, bad evidence or checker disagreement.

## Replay a tight failure

In the example, replace the separate operation’s denominator 8589934592
with 8589934593. Certification fails with E0701. The JSON witness gives
the inputs to this command.

```sh
build/c100 eval tools/rounding.c100 replay_multiply_add --root . \
  64 2 1000 1000 1000 1 8589934593 \
  4649966615260037120 4649966615260037122 13677432068324196352 \
  4693313761673478146 4693313761673478146
```

The last five unsigned words encode x, y, z, the rounded product and the
final result. A fused replay uses zero in the intermediate slot. Here x is
768 and y is the second representable number above 768. The product lands
on a tie and rounds upward. Adding a negative half-gap to that even
rounded product creates a second tie, which rounds back up to the same
even word. The two errors add exactly. For the fused witness z is zero
and the single tie attains the half-gap.

The witness checker verifies the entry domain and reproduces each rounded
word by exact arithmetic and the [integer IEEE evaluator](../tools/ieee.c100).
Its supported traces have nonnegative x, y and sums, with either sign of z.
The universal enclosure covers every sign combination.

### Constructing counterexamples inside the input box

For a fused operation the bound h(S) is attainable for every supported
box. For separate operations and [checked product helpers](numerical-dependencies.md)
the two half-gaps add in the same direction for every binary64 box and
for most binary32 boxes. The compiler keeps the 768 witness above
when both factors fit. Otherwise it builds the following positive
operands. Both engines check strict violation against the exact
proposed fraction before reporting E0701.

Let t be the precision and take p and s from the closed-interval
bounds h(P) = 2^−p and h(S) = 2^−s. Put F = 2^(t−s), the first
point in the last sum binade with interior points in the interval.
Since F < S and both are integers, S − F is at least one.

**Final tie.** For a fused operation choose x = A and y = B.
Their product M = P is an exactly representable integer. Set

```text
D = max(M,F)
z = D − M + h(S)
```

This addend is at most C since D ≤ S − 1. If D equals M it is a
single power of two. Otherwise z is a positive multiple of h(S)
smaller than F, so it has at most t significant bits. The exact sum
is halfway between D and D + 2h(S). The lower encoding D is even
and the rounded result differs by exactly h(S).

**Two ties.** For a separately rounded product try

```text
u = floor(t/2) − floor(log2(A))
v = p − u
x = A − 2^−u
y = B − 2^−v
M = P − B × 2^−u − A × 2^−v
```

Then the exact product is M + h(P). The checker requires M to be
in the last product binade and aligned to 4h(S). Because h(S) is
an integer multiple of h(P), this gives an even lower encoding
for the product. The checker also requires M + C > F. The grid
alignment ensures enough room for the final tie above. Applying
the same formula for D and z to this rounded M, the exact unrounded
expression is D + h(P) + h(S), and the stored result is D.

For binary64, both u and v are at least 17 and at most 28. Thus
P − M ≤ 2000/2^17 < 1. Both binade tests pass by the integer
margins, and the alignment follows from s ≥ 34. For binary32
a product close to a binade boundary or a tight addend limit may
prevent this construction. The compiler then tries the exact
endpoint product and the final tie alone. For instance the
binary32 box (3, 683, 1) gives an error of 1/8192 on that trace.
A proposed bound of exactly 1/8192 remains unknown (E0700).
A smaller bound is refuted. Failure to find a strict violation
cannot establish correctness.

Run the following optional inventory from the source checkout.

```sh
PYTHONPATH=tools python3 -c 'from test_float_madd import tie_domain; tie_domain()'
```

It groups the addend radii by last sum binade and counts eligible
two-tie constructions across all 1,000³ boxes per format. The
calculation finds 1,000,000,000 binary64 boxes and 998,889,037
binary32 boxes. This counts the arithmetic conditions on M.
It does not replay one billion proofs or characterize the optimal
error in the remaining boxes.

Replay checks the actual operands, intermediate, final result and
error of each reported trace. The standalone checker decodes the
dyadics, checks neighboring words and verifies both even endpoints.
The independent [rounding checker](../tools/rounding.c100) can
replay the emitted arguments with its wide-integer implementation.
A failed proof cannot publish a certificate.

Both rules use the [same publication and trust boundary](float-proofs.md)
as the product rule. Evidence concerns the named typed function under its
entry conditions. General interval propagation, arbitrary expressions,
relative error and native code verification remain outside this family.

Run `python3 tools/test_float_madd.py build/c100` for cross-format proofs,
adversarial evidence edits, exact ties, cancellation, counterexamples,
guard traps, stale jobs, cache repair and VM versus native checks at both
optimization levels.
