"""Optional, host-independent regression oracle for Addendum 003, section 2.

Run with python3 tools/test_numerical_profile.py. Operands and results are
unsigned IEEE encodings. Finite arithmetic uses integers and exact fractions
until the specified rounding point. No host floating-point operations, C100
compiler, runtime, solver or certificate checker participate.

The vectors exercise the proposed profile. A passing run neither establishes
backend conformance nor certifies a universally quantified proposition.
"""
from fractions import Fraction as Q
from random import Random


def pow2(n):
    return Q(1 << n) if n >= 0 else Q(1, 1 << -n)


class Binary:
    """The proposed nearest-even profile, with gradual underflow."""

    def __init__(self, width, fraction_bits):
        self.width = width
        self.f = fraction_bits
        self.bias = (1 << (width - fraction_bits - 2)) - 1
        self.sign = 1 << (width - 1)
        self.unit = 1 << fraction_bits
        self.inf = self.sign - self.unit
        self.nan = self.inf + self.unit // 2
        self.one = self.bias << fraction_bits

    def mag(self, bits):
        return bits & (self.sign - 1)

    def real(self, bits):
        """Embed the stored finite value exactly. Both zeros map to zero."""
        if not 0 <= bits < self.sign * 2 or self.mag(bits) >= self.inf:
            raise ValueError("expected a finite encoding")
        exponent, fraction = divmod(self.mag(bits), self.unit)
        if exponent:
            fraction += self.unit
        value = fraction * pow2(max(1, exponent) - self.bias - self.f)
        return -value if bits & self.sign else value

    def rounded(self, value, zero_sign=0):
        """Pack the nearest encoding, carrying across binades on a tie."""
        if value == 0:
            return zero_sign
        sign = self.sign if value < 0 else 0
        magnitude = abs(value)
        e = magnitude.numerator.bit_length() - magnitude.denominator.bit_length()
        if magnitude < pow2(e):
            e -= 1
        e = max(e, 1 - self.bias)
        if e > self.bias:
            return sign | self.inf
        scaled = magnitude / pow2(e - self.f)
        q, r = divmod(scaled.numerator, scaled.denominator)
        if 2 * r > scaled.denominator or (2 * r == scaled.denominator and q % 2):
            q += 1
        # At the bottom binade, q below 2^f encodes a subnormal directly.
        # A carry into the all-ones exponent gives infinity.
        return sign | ((e + self.bias - 1) * self.unit + q)

    def decimal(self, text):
        return self.rounded(Q(text), self.sign if text.startswith("-") else 0)

    def equal(self, a, b):
        if max(self.mag(a), self.mag(b)) > self.inf:
            return False
        return a == b or (self.mag(a) == self.mag(b) == 0)

    def add(self, a, b):
        x, y = self.mag(a), self.mag(b)
        if max(x, y) > self.inf or (x == y == self.inf and a != b):
            return self.nan
        if x == self.inf or y == self.inf:
            return a if x == self.inf else b
        return self.rounded(self.real(a) + self.real(b), a & b & self.sign)

    def mul(self, a, b):
        x, y = self.mag(a), self.mag(b)
        sign = (a ^ b) & self.sign
        if max(x, y) > self.inf or (max(x, y) == self.inf and min(x, y) == 0):
            return self.nan
        if max(x, y) == self.inf:
            return sign | self.inf
        return self.rounded(self.real(a) * self.real(b), sign)

    def div(self, a, b):
        x, y = self.mag(a), self.mag(b)
        sign = (a ^ b) & self.sign
        if max(x, y) > self.inf or (x == y and x in (0, self.inf)):
            return self.nan
        if x == self.inf or y == 0:
            return sign | self.inf
        if y == self.inf:
            return sign
        return self.rounded(self.real(a) / self.real(b), sign)

    def fma(self, a, b, c):
        if max(self.mag(a), self.mag(b)) >= self.inf:
            return self.add(self.mul(a, b), c)
        if self.mag(c) >= self.inf:
            return c if self.mag(c) == self.inf else self.nan
        exact = self.real(a) * self.real(b) + self.real(c)
        return self.rounded(exact, (a ^ b) & c & self.sign)


def rounding_edges(fmt, rng):
    # Independent expected answers from adjacent bit patterns. Include
    # both sides of every normal power of two, where the spacing can change.
    pairs = {0, 1, 2, fmt.unit - 2, fmt.inf - 2}
    for boundary in range(fmt.unit, fmt.inf, fmt.unit):
        pairs.update((boundary - 1, boundary))
    pairs.update(rng.randrange(fmt.inf - 1) for _ in range(512))
    for lo in sorted(pairs):
        a, b = fmt.real(lo), fmt.real(lo + 1)
        assert a < b
        mid = (a + b) / 2
        for x, expected in [(a, lo), ((a + mid) / 2, lo), (mid, lo + lo % 2),
                            ((mid + b) / 2, lo + 1), (b, lo + 1)]:
            assert fmt.rounded(x) == expected, (fmt.width, hex(lo), x)
            if x:
                assert fmt.rounded(-x) == fmt.sign | expected
    largest = fmt.real(fmt.inf - 1)
    gap = largest - fmt.real(fmt.inf - 2)
    assert fmt.rounded(largest + gap / 4) == fmt.inf - 1
    assert fmt.rounded(largest + gap / 2) == fmt.inf
    assert fmt.rounded(-largest - gap / 2) == fmt.sign | fmt.inf
    assert fmt.rounded(largest * 2) == fmt.inf


def exceptional(fmt):
    sign, inf, one = fmt.sign, fmt.inf, fmt.one
    assert fmt.decimal("-0.0") == sign != 0
    assert fmt.equal(0, sign) and fmt.real(0) == fmt.real(sign) == 0
    assert fmt.add(sign, sign) == sign and fmt.add(0, sign) == 0
    assert fmt.add(one, sign | one) == 0
    assert fmt.mul(0, sign | one) == sign
    assert fmt.fma(sign, one, sign) == sign
    assert fmt.div(one, sign) == sign | inf
    assert fmt.div(sign | one, inf) == sign
    assert fmt.add(inf, inf) == inf
    assert fmt.add(inf, sign | inf) == fmt.nan
    assert fmt.div(inf, inf) == fmt.div(0, 0) == fmt.nan
    assert fmt.mul(inf, 0) == fmt.fma(inf, 0, one) == fmt.nan
    assert fmt.fma(inf, one, sign | inf) == fmt.nan
    for bits in (inf + 1, fmt.nan, sign | (fmt.nan + 123)):
        assert not fmt.equal(bits, bits) and not fmt.equal(bits, one)
        assert fmt.mul(bits, one) == fmt.add(one, bits) == fmt.nan
        assert fmt.div(one, bits) == fmt.fma(one, one, bits) == fmt.nan
    for bits in (inf, sign | inf, inf + 1, fmt.nan, sign | fmt.nan):
        try:
            fmt.real(bits)
        except ValueError:
            continue
        raise AssertionError("nonfinite real conversion succeeded")


def witnesses(fmt, exponent, fused_bits):
    one = fmt.one
    two = fmt.rounded(Q(2))
    half = fmt.rounded(Q(1, 2))
    tiny = 1
    assert fmt.mul(tiny, one) == tiny
    assert fmt.div(tiny, two) == 0 and fmt.div(fmt.sign | tiny, two) == fmt.sign
    assert fmt.mul(3, half) == 2
    assert fmt.div(one, tiny) == fmt.inf
    assert fmt.add(fmt.unit - 1, tiny) == fmt.unit
    assert fmt.add(fmt.unit, fmt.sign | tiny) == fmt.unit - 1

    def delta(x):
        return fmt.real(fmt.add(fmt.add(x, one), fmt.sign | x))

    x = fmt.rounded(pow2(fmt.f + 1))
    assert fmt.real(x + 1) - fmt.real(x) == 2
    assert (fmt.real(x) + 1) - fmt.real(x) == 1
    assert (delta(x - 1), delta(x), delta(x + 1)) == (1, 0, 2)
    assert fmt.add(fmt.add(x, fmt.sign | x), one) == one

    eps = pow2(-exponent)
    a, b = fmt.rounded(1 + eps), fmt.rounded(1 - eps)
    minus_one = fmt.sign | one
    assert fmt.real(a) * fmt.real(b) - 1 == -eps * eps
    assert fmt.add(fmt.mul(a, b), minus_one) == 0
    assert fmt.fma(a, b, minus_one) == fused_bits
    assert fmt.real(fused_bits) == -eps * eps
    # A fused operation also avoids intermediate overflow and underflow.
    largest = fmt.inf - 1
    assert fmt.add(fmt.mul(largest, two), fmt.sign | largest) == fmt.inf
    assert fmt.fma(largest, two, fmt.sign | largest) == largest
    assert fmt.add(fmt.mul(tiny, half), tiny) == tiny
    assert fmt.fma(tiny, half, tiny) == 2


def product_error(fmt, a, b):
    x, y = fmt.real(a), fmt.real(b)
    if max(abs(x), abs(y)) > 1000:
        raise ValueError("product witness outside the stated domain")
    return abs(fmt.real(fmt.mul(a, b)) - x * y)


def products(fmt, rng):
    # Compute half the largest spacing in the stated magnitude range.
    # Use exact stored inputs, including the rounded decimal test cases.
    top = fmt.decimal("1000")
    ceiling = fmt.decimal("1000000")
    assert 2**19 <= fmt.real(top) ** 2 == fmt.real(ceiling) < 2**20
    bound = (fmt.real(ceiling + 1) - fmt.real(ceiling)) / 2
    assert bound == pow2(19 - fmt.f - 1)
    proposed = Q(1, 10**9)
    if fmt.width == 64:
        assert bound == pow2(-34) < proposed
    else:
        assert bound == pow2(-5) > proposed

    # This exact halfway product attains the bound. It refutes a tighter
    # bound in binary64 and the original 10^-9 bound in binary32.
    a = fmt.decimal("768")
    b = a + 2
    center = fmt.decimal("589824")
    exact = fmt.real(a) * fmt.real(b)
    assert 2 * exact == fmt.real(center + 1) + fmt.real(center + 2)
    assert fmt.mul(a, b) == center + 2
    assert product_error(fmt, a, b) == product_error(fmt, fmt.sign | a, b) == bound
    assert product_error(fmt, a, b) > bound / 2
    if fmt.width == 32:
        assert product_error(fmt, a, b) > proposed
    try:
        product_error(fmt, top + 1, 0)
    except ValueError:
        pass
    else:
        raise AssertionError("out-of-domain witness accepted")

    edges = [0, 1, 2, fmt.unit - 1, fmt.unit, fmt.unit + 1, fmt.one - 1,
             fmt.one, fmt.one + 1, top - 1, top, a, b]
    edges += [fmt.decimal(x) for x in ("0.1", "0.2", "0.5", "999.9")]
    for x in edges:
        for y in edges:
            assert product_error(fmt, x, y) <= bound
            assert product_error(fmt, x | fmt.sign, y) <= bound
    for _ in range(1024):
        assert product_error(fmt, rng.randrange(top + 1), rng.randrange(top + 1)) <= bound
        assert product_error(fmt, top - rng.randrange(4096), top - rng.randrange(4096)) <= bound


def main():
    if not __debug__:
        raise SystemExit("Run the numerical oracle without Python optimization")
    single, double = Binary(32, 23), Binary(64, 52)
    assert single.nan == 0x7FC00000 and double.nan == 0x7FF8000000000000
    assert single.real(1) == pow2(-149) and double.real(1) == pow2(-1074)
    assert single.div(single.one, single.decimal("3")) == 0x3EAAAAAB
    assert double.div(double.one, double.decimal("3")) == 0x3FD5555555555555
    assert single.decimal("0.1") == 0x3DCCCCCD
    assert double.decimal("0.1") == 0x3FB999999999999A
    assert double.real(double.decimal("0.1")) != Q(1, 10)
    midpoint = "1.00000000000000011102230246251565404236316680908203125"
    assert double.decimal(midpoint) == double.one
    assert double.decimal(midpoint + "1") == double.one + 1
    # A binary64 intermediate would double-round this binary32 literal.
    text = "1.0000000596046448"
    assert single.decimal(text) == single.one + 1
    assert single.rounded(double.real(double.decimal(text))) == single.one

    rng = Random(0xC100003)
    for fmt, exponent, bits in [(single, 13, 0xB2800000), (double, 27, 0xBC90000000000000)]:
        rounding_edges(fmt, rng)
        exceptional(fmt)
        witnesses(fmt, exponent, bits)
        products(fmt, rng)
    print("Addendum 003 binary32 and binary64 oracle passed. No compiler or certificate was checked.")


if __name__ == "__main__":
    main()
