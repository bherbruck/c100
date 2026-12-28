# Unsigned division in the seed forward proof

Functions containing a loop variant or a `#prove` request use a bounded
forward proof. For `u8`, `u16`, `u32`, `u64` and `usize`, it can now use a
divisor whose value is known only at runtime. It checks both operands and
requires `0 < d` on the current path before applying any of these facts.

| Expression | Bounds on the computed value |
| --- | --- |
| `x / d` | `0 <= result <= x` |
| `x % d` | `0 <= result <= x` and `result < d` |

These follow from unsigned Euclidean division. The quotient may equal the
numerator when the divisor is one. The remainder may equal the numerator
when the divisor exceeds it. Both operators retain runtime guards.
Signed division and remainder have a separate overflow case and receive
none of these rules.

The bounds refer to operand values at evaluation time. For example, the
following loop proves termination by comparing the new divisor to its
value at the beginning of the iteration.

```c100
#pure #terminates u64 gcd(u64 a, u64 d) {
    while (d > 0) #decreases(d) {
        u64 r = a % d;
        a = d;
        d = r;
    }
    return a;
}
```

After `d = r`, a further `a / d` needs its own proof that `r` is positive.
The earlier guard alone is insufficient. Likewise, for `lo < hi`, the
midpoint `lo + (hi - lo) / d` may equal `hi` when `d == 1`. The seed's strict
midpoint bound requires a literal divisor of at least two.

In [std.proof.compare](../std/proof.c100), the guard and invariant prove
that both current divisors are positive. The first remainder establishes
strict progress. The early exit for a zero second remainder preserves the
invariant on every backedge. The seed verifies the arithmetic, termination
and declared result bounds. Its proof does not establish that each return
has the correct ordering sign. The [regression test](../tools/test_seed_remainders.py)
checks that separately on exact integer cross products, including near-limit
inputs and long reciprocal chains.

The same graph and proof budgets apply as for other forward proofs.
Unresolved bounds and exhausted budgets reject mandatory proofs. This
extension leaves the separate loop-free checker, certificate replay rules
and numerical profile unchanged.
