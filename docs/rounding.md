# Experimental rounding bounds and counterexample replay

[Addendum 003](../spec/C100-Addendum-003.md) proposes a numerical proof
profile. This [C100 exercise](../tools/rounding.c100) checks three fixed
mathematical questions about binary32 and binary64 using unsigned integer
encodings. It runs independently of the proof artifact checker. It adds no
floating types, syntax, certificates or publication requirements.

## Run the checks

From the checkout root, use `--root .` to locate the
[integer arithmetic evaluator](../tools/ieee.c100).

```sh
# The proposed binary64 product bound passes.
build/c100 eval tools/rounding.c100 product_bound --root . 64 1 1000000000 19 -33

# A bound just below the half gap does not pass.
build/c100 eval tools/rounding.c100 product_bound --root . 64 1 17179869185 19 -33

# Check a concrete counterexample to that tighter bound.
build/c100 eval tools/rounding.c100 replay_product --root . 64 1 17179869185 \
  4649966615260037120 4649966615260037122 4693313761673478146

# Replay the failed increment claim at 2^53.
build/c100 eval tools/rounding.c100 replay_increment --root . 64 \
  4845873199050653696 4845873199050653696 0
```

The four outputs are `1`, `0`, `1` and `1`. Read the integer printed by
`eval` separately from its process exit status.

| Function | Positional arguments | Meaning of `1` | Meaning of `0` |
| --- | --- | --- | --- |
| `product_bound` | `width n d top spacing` | The enclosure implies error at most `n/d` | This enclosure is insufficient |
| `replay_product` | `width n d x y rounded` | The trace shows error strictly greater than `n/d` | The trace meets the bound |
| `replay_increment` | `width x sum delta` | The trace refutes a result of one | This trace produces one |

A zero never supplies the opposite universal claim. The other return
values identify rejected attempts.

| Result | Meaning |
| --- | --- |
| `-1` | Invalid width, zero denominator, nonfinite or over-width encoding, or input outside the product domain |
| `-2` | Incorrect proposed binade, spacing, sign, intermediate or result |
| `-3` | The evaluator, wide integers or rational comparison disagree |

Width is a `u32` equal to 32 or 64. The binade and spacing exponents are
`i32`. All other arguments are `u64`. An encoding for binary32 must fit in
32 bits even when its low bits describe a valid value. The rational has
a nonnegative numerator and a positive denominator. Malformed command-line
scalars can fail in `eval` before the function is called.

## Product enclosure

The fixed domain consists of finite stored operands with `|x|, |y| <= 1000`.
Their exact product has magnitude at most 1,000,000. The operation rounds
that product once, to nearest with ties to even. Any prior error in the
input measurements or decimal conversion is outside the claim.

Let `f` be the number of fraction bits and `S = bias + f - 1`. In units
of the minimum subnormal, `2^-S`, a positive magnitude with exponent field
`e` and fraction `m` has the following integer value.

| Field | Value in these units |
| --- | --- |
| `e = 0` | `m` |
| Normal `e` | `(2^f + m) * 2^(e-1)` |

The checker recomputes the highest binade containing the endpoint by
integer doubling. It verifies `2^19 <= 1000000 < 2^20` and walks every
exponent field from zero through the field for binade 19. Within a field
the formula is affine in `m`, so every adjacent pair has the same gap.
The checker verifies the coefficient range, the join from the last
coefficient to the next field, and the maximum spacing exponent. The
covered upper edge must equal the finite value `2^20`. The same spacing
applies to negative products by symmetry.

Every point in a gap lies at most half its width from the nearer endpoint.
Ties attain that distance. This includes the gap from zero to the minimum
subnormal. All possible rounded endpoints in this domain are finite.

| Width | `f` | `S` | `top` | `spacing` | Maximum gap | Half gap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 32 | 23 | 149 | 19 | −4 | `2^-4` | `1/32` |
| 64 | 52 | 1074 | 19 | −33 | `2^-33` | `1/17179869184` |

After validating the supplied exponents, `product_bound` compares
`n * 2^(1-spacing)` with `d` in wide integers. The [rational comparison](../std/proof.c100)
also compares `n/d` directly with the fixed half gap from the table
using successive quotients and remainders. A disagreement about the
ordering, including equality, returns −3. The evaluator separately
runs the exact endpoint product `1000 * 1000` as a consistency check.
The enclosure follows from the grid argument, independently of sampling.

## Replay an actual failure

For either width, choose 768 and the second representable number above
768. Their exact product is 589824 plus one and a half gaps at 589824.
The upper neighbor has an even low bit and wins the tie. Its absolute
error equals the half gap in the table. The binary32 case refutes even the
`1/1000000000` bound.

```sh
build/c100 eval tools/rounding.c100 replay_product --root . 32 1 1000000000 \
  1145044992 1145044994 1225785346
```

`replay_product` multiplies decoded coefficients in units of `2^(-2*S)`.
It places the candidate rounded magnitude on the same grid. It checks
the sign, including the sign of zero. For a nonzero difference it finds the
neighbor toward the exact value. Twice the integer distance must be smaller
than the gap, or equal with an even candidate. It also requires a bitwise
match with the corresponding `tools.ieee` multiplication. Finally it checks
`d * integer_distance > n * 2^(2*S)`. This detects even a product of two
minimum subnormals that rounds to zero when the proposed error bound is zero.

`replay_increment` uses the full finite input domain. It checks the first
sum against exact `x + 1`, then the difference against exact `sum - x`,
both on the `2^-S` grid. It checks both operations independently against
`tools.ieee`. At `2^53` in binary64 and `2^24` in binary32 the gap to
the next larger value is two. Adding one selects the lower, even value.
Subtracting the original input produces positive zero.

```sh
build/c100 eval tools/rounding.c100 replay_increment --root . 32 1266679808 1266679808 0
```

## Limits and trust boundary

The workspace has 72 little-endian 32-bit digits, or 2,304 bits.
Even two maximal binary64 magnitudes added in minimum-subnormal units
fit below `2^2099`. In the product domain both the exact magnitude and
the candidate magnitude are at most `10^6`. Scaling their distance by
`2^2148` and multiplying by a `u64` denominator stays below `2^2232`.
The input guards run before these shifts and products. Each multiply-add
digit step fits in `u64`. Checked operations and carry checks guard the
implementation. A trap or incomplete run supplies no result.

The argument trusts the selected IEEE encoding, signed-zero rules,
nearest-even semantics, the elementary integer and interval arguments
above, the implementation of this checker and the C100 toolchain that
executes it. The independent replay compares with `tools.ieee` only on
the supplied traces and the endpoint. These checks cannot establish
correctness of the evaluator on all inputs, a source program, obligation
generation, a floating-point backend or physical hardware.

```sh
python3 tools/test_rounding.py build/c100
```

The [tests](../tools/test_rounding.py) use exact Python fractions, the
[reference oracle](../tools/test_numerical_profile.py), the VM, hosted
native programs and the freestanding ABI at both optimization levels.
They cover malformed evidence, adjacent rational bounds, nonfinite
values, underflow and sign changes. A test changes a private copy of
the evaluator to check that a forged result agreeing with a broken
evaluator still fails integer replay.
