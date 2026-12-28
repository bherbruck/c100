"""Exact affine geometry on stored binary64 operands, plus strict IEEE results."""
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from test_numerical_profile import Binary

FP = Binary(64, 52)
ONE, SIGN, INF = FP.one, FP.sign, FP.inf
IDENTITY = [ONE, 0, 0, 0, 0, ONE, 0, 0, 0, 0, ONE, 0]


def packed(words):
    return struct.pack(f"<{len(words)}Q", *words)


def fixtures(points):
    def decimal(text):
        return list(map(FP.decimal, text.split()))

    affine = decimal("0.8 -0.6 0.03 1.4 0.6 0.8 -0.025 -0.7 0.01 -0.07 1.1 10")
    yield "singleton", IDENTITY + decimal("1 2 3")
    yield "coincident", affine + decimal("1.25 -2.75 3.1") * 3
    yield "collinear", affine + decimal("1 2 3 0 0 0 -1 -2 -3 2 4 6")
    yield "planar", affine + decimal("-2 2 0 2 2 0 -2 -2 0 2 -2 0")
    # x*x - (1+2u) rounds to zero separately, but not with contraction.
    almost = [ONE+1, ONE, 0, 0, ONE, ONE, ONE, 0, ONE, 0, 0, ONE]
    yield "cancellation", almost + [ONE+1, SIGN | (ONE+2), 0] + decimal("1e100 1 -1e100")
    yield "zero-ties", [ONE, ONE, ONE, SIGN] * 3 + [SIGN] * 3 + [0] * 3
    yield "subnormal-ties", decimal("0.5 0 0 0 0 0.5 0 0 0 0 1 0") + [
        1, 3, FP.unit-1, SIGN | 1, SIGN | 3, FP.unit]
    yield "overflow", decimal("2 0 0 0 0 1 0 0 0 0 1 0") + [
        INF-1, ONE, ONE, SIGN | (INF-1), ONE, ONE]
    yield "infinities", IDENTITY + [ONE, ONE, ONE, INF, ONE, ONE, SIGN | INF, ONE, ONE]
    yield "nan-payloads", affine + [0, 0, 0, INF+1, 0, 0, ONE, 0, ONE, 0, SIGN | (FP.nan+91), 0]
    # Reproducible mixed exponents and mantissas. No Python float conversion.
    state = 0x31415926
    cloud = []
    for i in range(3 * points):
        state = (1664525 * state + 1013904223) & 0xffffffff
        exponent = (0, -30, 0, 30, 0, -10, 0, 10)[(state >> 8) & 7]
        cloud.append(FP.rounded(Q(state - 2**31, 2**27) * Q(2)**exponent))
    yield "cloud", affine + cloud


def envelope(values):
    # Integer ordering avoids host FP comparisons. min/max preserve the
    # first occurrence when the keys tie, including opposite signed zeros.
    def key(v):
        return -FP.mag(v) if v & SIGN else v
    if any(FP.mag(v) > INF for v in values):
        return FP.nan, FP.nan
    return min(values, key=key), max(values, key=key)


def oracle(src):
    """Reference each operation, and also evaluate the unrounded real map."""
    xyz = src[12:]
    out = [0] * (len(xyz) + 6)
    worst_error = worst_fraction = Q(0)
    measured = 0
    for axis in range(3):
        a, b, c, d = src[4*axis:4*axis+4]
        raw = []
        real = []
        budgets = []
        for i in range(0, len(xyz), 3):
            x, y, z = xyz[i:i+3]
            p = FP.add(FP.mul(a, x), FP.mul(b, y))
            v = FP.add(FP.add(p, FP.mul(c, z)), d)
            raw.append(v)
            if all(FP.mag(t) < INF for t in (a, b, c, d, x, y, z, v)):
                terms = [FP.real(k)*FP.real(w) for k, w in ((a, x), (b, y), (c, z))]
                terms.append(FP.real(d))
                real.append(sum(terms))
                budgets.append(sum(map(abs, terms)) * Q(8, 2**53) + Q(6, 2**1074))
        out[axis:len(xyz):3] = raw
        lo, hi = envelope(raw)
        out[len(xyz)+axis], out[len(xyz)+axis+3] = lo, hi
        # Real extrema are comparable only for a completely finite axis.
        if len(real) == len(raw):
            real.extend((min(real), max(real)))
            budgets.extend([max(budgets)] * 2)
            raw.extend((lo, hi))
        else:
            raw = [v for v in raw if FP.mag(v) < INF]
        for v, target, budget in zip(raw, real, budgets, strict=True):
            error = abs(FP.real(v) - target)
            if error > budget:
                raise ValueError("exact real error exceeds the finite-operation budget")
            measured += 1
            worst_error = max(worst_error, error)
            worst_fraction = max(worst_fraction, error / budget)
    return out, dict(points=len(xyz)//3, words=len(out), real_comparisons=measured,
                     max_abs_error=float(worst_error), max_budget_fraction=float(worst_fraction),
                     input_sha256=sha256(packed(src)).hexdigest(),
                     output_sha256=sha256(packed(out)).hexdigest())


def cases(points):
    result = {}
    for name, src in fixtures(points):
        expected, report = oracle(src)
        result[name] = src, expected, report
    # Hand-derived checks on the independent oracle and tie conventions.
    assert result["singleton"][1] == [ONE, 2**62, 2**62 + 2**51] * 3
    assert result["zero-ties"][1] == [SIGN]*3 + [0]*3 + [SIGN]*6
    assert result["cancellation"][1][0] == 0
    assert result["subnormal-ties"][1][:3] == [0, 2, FP.unit-1]
    assert result["nan-payloads"][1][-6:] == [FP.nan] * 6
    return result
