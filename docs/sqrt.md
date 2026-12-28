# Binary64 square root

Import `std.real` and call `real.sqrt(x)`. The implementation is a
[pure C100 function](../std/real.c100) with no foreign provider or
target-specific instruction requirement. For example, the
[installed example](../examples/radical.c100) checks the exact rounded
bits of the square root of two. This interface takes and returns an
`f64`. It does not implicitly convert a binary32 input.

| Input | Output |
| --- | --- |
| Positive finite | Nearest binary64 square root, ties to even |
| Either zero | Same signed zero |
| Positive infinity | Positive infinity |
| Negative nonzero or any NaN | Quiet NaN with bits `0x7ff8000000000000` |

## Why the last bit is correct

Write a positive finite input as `m * 2^(k - 1074 - 52)`, normalizing
even the least subnormal until `2^52 <= m < 2^53`. The normalization
loop shifts at most 52 times. If `k` is odd, double `m` and use the
even exponent immediately below `k`. The required significand before
rounding is now the square root of the integer `m * 2^52`, which has
at most 106 bits. The result exponent before biasing is
`floor(k / 2) - 537`. Even the smallest positive input has a normal
square root.

Consume pairs of bits from the high end. Maintain the integer prefix
`P = r² + d` with `0 <= d < 2r + 1`. Initially all three values are
zero. A new digit `a` in 0 through 3 gives `4P + a`. Relative to
`(2r)²` its remainder is `4d + a`. The next square costs `4r + 1`.
If that fits, subtract it and use `2r + 1`. Otherwise use `2r`. The
following square cannot fit since `4P + a < 4(r + 1)²`. This proves
the invariant by induction. Before the final iteration the root fits
in 52 bits and the remainder in 53. The digit register has fewer than
55 bits. The power-of-two remainders in the arithmetic make the ranges
explicit to the overflow checker.

After 53 steps compare with `(r + 1/2)²`. Rounding upward requires
`d > r + 1/4`, equivalent to `d > r` for integers. Equality at the
halfway point is impossible. Adding the rounded significand to the
exponent field biased one unit low absorbs the leading bit and any carry.

## Evidence and limits

The release verifier checks integer safety, including division and
overflow. The invariant and rounding argument above are mathematical
reasoning. C100 does not yet emit a replayable square-root certificate.
The normal and subnormal loops have explicit finite counters in the code.
The function carries no machine-verified termination annotation.

From a checkout with the source bootstrap and extracted standalone
package, run the independent integer comparison.

```sh
build/c100 prove std/real.c100 --strict
python3 tools/test_real_sqrt.py --random 100000 build/c100 build/stage1 build/stage2 build/stage3 build/c100-ir-linux-x86_64/bin/c100
```

The test invokes the published unsigned integer ABI at O0 and O2. It
uses exact ratios and integer comparisons against squared rounding
midpoints. Vectors cover every exponent field, the significand edges,
subnormal powers and adjacent inputs, infinities, signed zeroes, NaNs
and a deterministic random sample. The 100,000-random run compares
114,493 distinct encodings per driver and level. It samples binary64
and does not exhaust the format.
