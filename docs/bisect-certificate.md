# Checked bounds for slice bisection

The `slice-bisect-v1` rule verifies the safety and termination of
[`std.search.lower_bound`](../std/search.c100). It proves the midpoint
fits `usize`, the read is in bounds, both updates preserve the invariant
and strictly decrease the variant, and the result is at most the slice
length. **It makes no sortedness or first-position claim.** The proof
allows either comparison outcome at every iteration, even on unsorted
input. There is no complexity bound.

Run the following from a built checkout.

```sh
build/c100 prove std/search.c100 --strict --certify lower_bound -o build/search.cert --json
build/c100 replay-proof std/search.c100 lower_bound build/search.cert --json
build/c100 check std/search.c100 --require-cert lower_bound build/search.cert --json
python3 tools/test_bisect_certificate.py build/c100
```

## Typed goal

The [extractor](../bootstrap/certificate.c) checks every statement and
binder of a synchronous, non-generic `#pure #terminates` function. It
requires the following control flow and specifications.

```c
#pure #terminates usize seek(slice<i32> a, i32 v)
    #ensures(result <= a.len)
{
    usize lo = 0;
    usize hi = a.len;
    while (lo < hi)
        #invariant(lo <= hi && hi <= a.len)
        #decreases(hi - lo)
    {
        usize mid = lo + (hi - lo) / 2;
        if (a[mid] < v) {
            lo = mid + 1;
            continue;
        }
        hi = mid;
    }
    return lo;
}
```

The shared slice and key may use the same signed or unsigned fixed-width
integer type of 8, 16, 32 or 64 bits. The report's `width` and `signed`
describe that element. The index type is 64-bit `usize`. The element test
can use any integer comparison, and the final return can select either
bound. Changing these choices requires matching evidence.

The extractor passes the actual initial lower bound I, divisor D, increment
S and loop guard to the [C100 kernel](../tools/cert.c100). The literals
must fit 0 through 2³¹−1. Successful replay requires I = 0, D ≥ 2, S = 1
and the strict guard. The header binds these choices as well as the
profile, target, module, function, control flow and claimed result.
The [constructor](../tools/derive.c100) only proposes rows. Replay checks
the rows against a freshly reconstructed goal, independently of the
constructor and the ordinary symbolic solver.

## Integer induction

Each fact denotes a nonnegative integer. The kernel checks coefficient
identities over the symbolic basis (U, L, A, B, Q, 1). U is the maximum
`usize`, L the unchanged shared slice length, A and B the lower and upper
bounds at an arbitrary loop head. Write T = B−A. After establishing
0 ≤ T ≤ U and D > 0, the kernel may use natural division with
Q = floor(T/D). The mathematical midpoint is M = A+Q.

Facts 1 through 3 are L, U−L and A from the types. Facts 4 and 5 are T
and L−B from the induction hypothesis. Fact 6 is the true guard T−G,
where G is 1 for `<` and 0 for `<=`. Fact 7 is the constant 1. The two
division facts 8 and 9 are Q and T−DQ. In particular 0 ≤ Q ≤ T.

The thirteen `bis a p b n` rows have fixed references and nonnegative
integer weights. Except for row 15 each target must equal fact a plus n
times fact b, with p = 1. The allowed references prevent using a loop
hypothesis at entry, a division fact before its premises, or a true guard
on exit. All identities compare signed 64-bit coefficients. The kernel
never stores U in a signed integer.

| ID | Target | a | b | Required n | Reason |
| --- | --- | ---: | ---: | ---: | --- |
| 10 | L−I | 1 | 7 | 0 | Entry with B = L |
| 11 | U−B | 2 | 5 | 1 | Upper bound fits |
| 12 | U−T | 11 | 3 | 1 | Variant and subtraction fit |
| 13 | T−2Q | 9 | 8 | D−2 | D must be at least two |
| 14 | 2(T−Q)−1 | 13 | 6 | 1 | The guard must exclude an empty interval |
| 15 | T−Q−1 | 14 | 7 | 1 | Integer cut with p = 2 |
| 16 | L−M−1 | 15 | 5 | 1 | Strict index bound |
| 17 | U−M−1 | 15 | 11 | 1 | Midpoint addition fits |
| 18 | B−M−S | 15 | 7 | 1−S | Low update preserves order |
| 19 | U−M−S | 18 | 11 | 1 | Increment fits |
| 20 | Q+S−1 | 8 | 7 | S−1 | Strict progress on the low update |
| 21 | L−M | 16 | 7 | 1 | High update preserves the upper bound |
| 22 | L−A or L−B | 5 | 4 | 1 or 0 | Result bound on exit |

Row 15 checks the identity **fact 14 = 2 × fact 15 + 1**. A negative
integer fact 15 would make fact 14 negative. Thus M < B and the high
update shortens the interval by at least one. Since Q ≥ 0, it also
preserves A ≤ M. On the low update, rows 18 and 20 together force S = 1.
Each successor has a nonnegative, strictly smaller T, so the loop
terminates. The empty slice witnesses a nonempty domain.

## Trust and regression coverage

The `checked-slice-v1` profile assumes a valid shared borrow with initialized
readable elements for its length and lifetime. Replay trusts the frontend,
typed extraction and artifact adapter, installed checker and interpreter,
shared-slice semantics, natural division, nonnegative linear combinations
and the integer cut above. Caller-side loan validity, storage provenance,
resource availability, other functions and native code remain outside
the theorem. All runtime guards remain in force.

The [regression suite](../tools/test_bisect_certificate.py) exercises 96
type, comparison and exit combinations. It mutates each evidence field,
rebinds headers to unsafe loops, corrupts cached rows, substitutes an
invalid constructor and checks rollback with retained handles in both
execution engines. The [cache](proof-cache.md) and
[live publication](live-certificates.md) use the existing replay gates.
