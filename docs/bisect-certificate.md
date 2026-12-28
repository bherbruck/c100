# Bisection safety and the first qualifying position

For [`std.search.lower_bound`](../std/search.c100), `slice-bisect-v2`
proves two statements with different premises.

**For every valid input**, the midpoint fits `usize`, the read is in
bounds, both updates preserve the invariant and strictly decrease the
variant, the loop terminates and its result is at most the slice length.
These are the ten claims in the report's top-level `checked` array.

**If the input slice is nondecreasing**, the return value R is the
first index whose element is at least the key, or the slice length L
if there is no such index. Every element in [0,R) is strictly below the
key and every element in [R,L) is at least the key. This includes
duplicate keys, an empty slice and keys outside the stored range.

The second statement appears only in the successful v2 report's
`conditional` object.

```json
{
  "assumption": "nondecreasing(a)",
  "predicate": "a[i]>=v",
  "checked": ["prefix-less", "suffix-at-least", "first-position", "absence"]
}
```

Here a is the input view and v is the key. Nondecreasing means
a[j] ≤ a[k] for all 0 ≤ j ≤ k < L in the declared integer order.
The caller must establish this condition to use the position guarantee.
Neither replay nor execution checks that a particular input is sorted.
For example, searching `[9,1,2]` for 8 with the standard function returns
3, even though the first qualifying element is at 0. The safety proof
still applies. There is no complexity claim.

Run the following from a built checkout.

```sh
build/c100 prove std/search.c100 --strict --certify lower_bound -o build/search.cert --json
build/c100 replay-proof std/search.c100 lower_bound build/search.cert --json
build/c100 check std/search.c100 --require-cert lower_bound@slice-bisect-v2 build/search.cert --json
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
must be `a[mid] < v` for v2. Other integer comparisons receive the
safety-only `slice-bisect-v1` rule. The final return can select either
bound. Changing these choices requires matching evidence. The function
name does not select a rule.

The extractor passes the actual initial lower bound I, divisor D, increment
S and loop guard to the [C100 kernel](../tools/cert.c100). The literals
must fit 0 through 2³¹−1. Successful replay requires I = 0, D ≥ 2, S = 1
and the strict guard. The header binds these choices as well as the
profile, target, module, function, control flow and claimed result.
The [constructor](../tools/derive.c100) only proposes rows. Replay checks
the rows against a freshly reconstructed goal, independently of the
constructor and the ordinary symbolic solver.

## Unconditional integer induction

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

The first thirteen `bis a p b n` rows have fixed references and nonnegative
integer weights. Except for fact 15 each target must equal fact a plus n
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

Fact 15 uses the identity **fact 14 = 2 × fact 15 + 1**. A negative
integer fact 15 would make fact 14 negative. Thus M < B and the high
update shortens the interval by at least one. Since Q ≥ 0, it also
preserves A ≤ M. On the low update, facts 18 and 20 together force S = 1.
Each successor has a nonnegative, strictly smaller T, so the loop
terminates. The empty slice witnesses a nonempty domain.

## Conditional partition proof

The kernel checks all thirteen safety rows first, allowing either
comparison outcome at every iteration. V2 adds sixteen rows for an
independent induction over regions of the stable input. The hypothesis
at a loop head is that all elements of [0,A) are below v and all
elements of [B,L) are at least v. The interval [A,B) remains unclassified.

Evidence rows are numbered from zero, separately from fact IDs.
Endpoint IDs 0 through 5 denote the positions 0, A, M, M+1, B and L.
The midpoint satisfies A ≤ M < B by
facts 8 and 15. Fact 18 and strict progress give the exact new lower
endpoint M+1 on the low update.

| Row | Evidence fields after `bis` | Purpose |
| --- | --- | --- |
| 13 | `1 width signed 0` | Bind premise 1, nondecreasing input, to the actual order and operator 0, `<`. Signedness is 1 for signed types. |
| 14 | `23 1 4 1` | Fact 23 is the false guard A−B+G−1. With G = 1, its sum with fact 4 equals zero. This proves fact 24, equality A = B on exit. |
| 15 | `0 0 5 5` | Both regions are empty at entry, with A = 0 and B = L. |
| 16 | `0 1 1 4` | Inherit [0,A) unchanged on either branch, using fact 4. |
| 17 | `4 5 1 5` | Inherit [B,L) unchanged on either branch, using fact 5. |
| 18–26 | `pivot element left right` | Check all nine rank pairs and the newly classified region. |
| 27 | `0 1 4 5` | The prefix and suffix now meet and cover [0,L). |
| 28 | `exit 24 3 5` | Select A (ID 1) or B (ID 4) according to the actual return. Apply fact 24, predicate `>=` (code 3) and sentinel L (ID 5). |

Fact 23 is available only after the loop. The equality proof uses no
ordering premise about the elements. At entry and after each update,
the typed body leaves the elements and key unchanged.

### The nine rank pairs

For any index j in the newly classified region, compare a[M] and a[j]
separately with v. Rank 0 means less, 1 equal and 2 greater. The
constructor proposes the interval endpoints for each pair. The kernel
recomputes the branch from the typed predicate and checks each case.

- **Low update.** When a[M] < v, the prefix gains [A,M+1), endpoint
  IDs 1 and 3. Since j ≤ M, nondecreasing order gives a[j] ≤ a[M].
  Every compatible element rank must be strictly below the key.
- **High update.** When a[M] ≥ v, the suffix gains [M,B), endpoint
  IDs 2 and 4. Since j ≥ M, nondecreasing order gives a[j] ≥ a[M].
  Every compatible element rank must be at least the key.

The pair `0 0` in the last two columns marks a case excluded by the
specified ordering implication. The kernel rejects this marker on any
compatible rank pair. In particular the equal pivot and equal element
case must extend the suffix. This ensures that a duplicate at M cannot
discard an earlier qualifying index.

At exhaustion, A = B = R, so the two regions partition the slice.
If R < L the element at R qualifies and no earlier element does. If
R = L the whole slice lies in the prefix and no element qualifies.

## Existing artifacts and publication

The artifact header binds the exact v2 assumption and its conclusions
separately from the unconditional goals. New issuance, coverage,
in-memory derivation and cache lookup select v2 for the strict
less-than predicate. A valid v1 file remains usable for standalone
replay and required builds and live sessions. It checks exactly the
original thirteen rows and carries no `conditional` field. A v1 cache
record cannot supply a v2 hit. Replacing only a version, assumption or
row count cannot turn a v1 proof into a v2 proof.

For a first-position requirement, [pin the rule](build-certificates.md#requiring-a-particular-rule)
as in the example above. Verify the reported condition and establish
that the input is nondecreasing separately. A successful safety-only
replay does not establish this result. Evidence for `a[mid] <= v`, for
example, cannot establish the same position on duplicates.

## Trust and regression coverage

The `checked-slice-v1` profile assumes a valid shared borrow with initialized
readable elements for its length and lifetime. Replay trusts the frontend,
typed extraction and artifact adapter, installed checker and interpreter,
stable shared-slice semantics, natural division, nonnegative linear
combinations and the integer cut above. The conditional argument also
uses integer total order and sorted interval induction.
Caller-side loan validity, storage provenance,
resource availability, other functions and native code remain outside
the theorem. All runtime guards remain in force.

The [regression suite](../tools/test_bisect_certificate.py) exercises 96
type, comparison and exit combinations. It compares 132 sorted subview
searches with Python's `bisect_left` and checks the unsorted counterexample
in the interpreter and both native optimization levels. It mutates each
evidence field, forges the premise and rank cases, rebinds headers to
unsafe loops, mixes rule versions, corrupts cached rows, substitutes an
invalid constructor and checks live rollback in both execution engines.
The [cache](proof-cache.md) and
[live publication](live-certificates.md) use the existing replay gates.
