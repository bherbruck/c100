# Experimental binary arithmetic reference

The [Addendum 003](../spec/C100-Addendum-003.md) numerical profile was
[accepted](https://github.com/bherbruck/c100/issues/5#issuecomment-8148362300). [The reference evaluator](../tools/ieee.c100) takes IEEE bit
patterns as unsigned C100 integers. It does not add floating types to the
language, certify numerical results or enable native floating-point code
generation.

## Reproduce the cancellation witness

Here 4845873199050653696 encodes 2⁵³ in binary64 and 4607182418800017408
encodes 1. The first operation rounds back to the original input. Subtracting
that input then produces positive zero.

```sh
sum=$(build/c100 eval tools/ieee.c100 add64 4845873199050653696 4607182418800017408)
build/c100 eval tools/ieee.c100 sub64 "$sum" 4845873199050653696
```

For the contraction witness, the exact product of 1+2⁻²⁷ and 1−2⁻²⁷ is
1−2⁻⁵⁴. A separate binary64 multiplication rounds that product to 1.
Adding −1 then produces zero. The single-rounding fused operation returns
−2⁻⁵⁴, with unsigned encoding 13587360075776786432.

```sh
a=4607182418833571840
b=4607182418732908544
minus_one=13830554455654793216
product=$(build/c100 eval tools/ieee.c100 mul64 "$a" "$b")
build/c100 eval tools/ieee.c100 add64 "$product" "$minus_one"
build/c100 eval tools/ieee.c100 fma64 "$a" "$b" "$minus_one"
```

## Operations and limits

Use `add`, `sub`, `mul`, `div`, `fma`, `equal` and `less` with a `32` or
`64` suffix. The operands are `u32` or `u64` respectively. Arithmetic
returns an encoding of the same width. Comparisons return a boolean.
The tool models nearest rounding with ties to even, subnormal results,
signed zeros, infinities and canonical arithmetic NaNs. It excludes
alternate rounding modes and observable exception flags.

## Decimal input

The separate [decimal module](../tools/decimal.c100) converts a complete
ASCII byte slice with `parse32` or `parse64`. The result is a tagged
`Result` with either a bit pattern or a `DecimalError`. It accepts a sign,
digits with an optional decimal point (including `.5` and `1.`) and an
optional signed `e` or `E` exponent. At least one significand digit is
required. Whitespace, suffixes, infinities and NaNs are invalid.

The checks run in order. Inputs above 1,200 bytes fail with `TooLong`,
malformed inputs with `InvalidSyntax`, and explicit exponent magnitudes
above 4,096 with `ExponentRange`. The converter uses integer division
and its remainder to round once, ties to even, preserving signed zero.
Valid numbers can overflow to signed infinity. The [tests](../tools/test_decimal.py)
compare both widths with exact fractions, including halfway values near
subnormal and overflow boundaries. This experiment does not change the
source grammar.

```sh
python3 tools/test_numerical_profile.py
python3 tools/test_ieee.py build/c100
python3 tools/test_decimal.py build/c100
```

The [independent oracle](../tools/test_numerical_profile.py) uses integer
encodings and rational arithmetic. The [comparison](../tools/test_ieee.py)
runs selected examples in the VM and hosted native builds, plus a larger
corpus through the freestanding ABI at both optimization levels. This
checks C100 integer implementations against the accepted semantics.
The [typed floating-point suite](float-testing.md) checks these cases against the interpreter and native LLVM backend.
See [the experimental rounding checks](rounding.md) for a product enclosure and exact replay of two counterexamples.
