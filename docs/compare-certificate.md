# Lexicographic order on two shared slices

The `slice-compare-v1` rule proves that [`std.mem.compare`](../std/mem.c100)
terminates, reads both slices safely and returns the sign of their
lexicographic order. At the first differing index the smaller element
wins, regardless of either length. If all elements of the shorter
slice agree, a proper prefix sorts first. The result is zero exactly
when lengths and corresponding elements agree.

Run from a built checkout.

```sh
build/c100 prove std/mem.c100 --strict --certify compare -o build/compare.cert --json
build/c100 replay-proof std/mem.c100 compare build/compare.cert --json
build/c100 check std/mem.c100 --require-cert compare build/compare.cert --json
python3 tools/test_compare_certificate.py build/c100
```

## What the checker accepts

The [extractor](../bootstrap/certificate.c) reconstructs the entire typed
function, including its parameters, effects, two postconditions, loops,
operators, operand bindings, loads, updates and return literals.
Both parameters are shared `slice<T>` values of the same fixed-width
integer type. The element type may be signed or unsigned with 8, 16,
32 or 64 bits. JSON `width` and `signed` describe the elements. The
cursor and lengths have type `usize` with 64 bits. The result is `i32`.

The following variant reverses a comparison, uses the second length in
the variant and tests length equality before the proper-prefix case.

```c
#pure #terminates
i32 order(slice<i16> a, slice<i16> b)
    #ensures(-1 <= result && result <= 1)
    #ensures(result != 0 || a.len == b.len)
{
    usize i = 0;
    while (i < a.len && i < b.len)
        #invariant(i <= a.len && i <= b.len)
        #decreases(b.len - i)
    {
        i16 x = a[i];
        i16 y = b[i];
        if (y < x) { return 1; }
        if (x != y) { return -1; }
        i = 1 + i;
    }
    if (b.len == a.len) { return 0; }
    if (a.len > b.len) { return 1; }
    return -1;
}
```

The function must be synchronous, non-generic, `#pure` and `#terminates`.
It must declare the two shown postconditions in order. Each pair of
`if` statements may compare its two locals or its two lengths in either
operand order with any integer comparison. Each return must be a
literal −1, 0 or 1. The update permits either operand order. The
extractor sends even an inclusive guard or a wrong initial value or
stride to the kernel, subject to a nonnegative signed 32-bit limit
on the two literals. Replay must justify the actual program. Extra
statements, changed indices, casts, calls, alternate contracts or
different control flow are outside the rule.

## Two cursor proofs

The [constructor](../tools/derive.c100) offers 20 `lex` rows.
The [kernel](../tools/cert.c100) checks every field against the extracted
goal. The first seven rows concern the first length A, and the next
seven concern the second length B. Facts for B have an ID offset of 16.
A proof about A cannot stand in for a proof about B.

For either length L, use the [cursor identities](fill-certificate.md#arithmetic-and-termination)
in the symbolic basis (U, L, I, 1). U is the maximum `usize`, and I
denotes the cursor at a loop head. The two proofs establish

- I starts at zero and is at most each length at every loop head.
- Both differences L−I fit in `usize`. Either may be the declared variant.
- When both tests succeed, I is strictly below each length. Both reads
  are safe. Adding one fits, preserves both bounds and decreases each
  difference by one. Thus every backedge makes strict progress.
- **If the test for this length fails**, I equals this length. Facts
  14 and 30 are conditional on the failure of the respective test.

That last qualification matters. A false conjunction implies that at
least one test fails. Since I is at most both lengths, I must equal
their minimum. Strictly unequal lengths exhaust only the shorter slice.
Equal lengths exhaust both, even if short-circuit evaluation skipped
the second test. The skipped test is a pure integer comparison.

## First difference and exhaustion

The remaining six rows describe the two ordered branch pairs. Write
each row as `lex mask order arm outcome`. A zero mask denotes a guarded
element pair. At exhaustion, bit 0 means the first slice ended and
bit 1 means the second ended. Order codes 0, 1 and 2 encode less, equal
and greater. Arm codes 0 and 1 select the first or second return.
Arm 2 denotes fallthrough. Outcomes 0, 1 and 2 encode literal results
−1, 0 and 1. Outcome 3 continues the loop.

| Compared values | Ranks | Mask | Order | Required outcome |
| --- | --- | --- | --- | --- |
| Elements | (0, 0) | 0 | 1 | 3, continue |
| Elements | (0, 1) | 0 | 0 | 0, return −1 |
| Elements | (1, 0) | 0 | 2 | 2, return 1 |
| Lengths | (0, 0) | 3 | 1 | 1, return 0 |
| Lengths | (0, 1) | 1 | 0 | 0, return −1 |
| Lengths | (1, 0) | 2 | 2 | 2, return 1 |

The three rank pairs exhaust the integer total order and preserve
every admitted comparison. Replay evaluates the first comparison
using the actual operand bindings, then the second only if necessary.
It checks the arm, its actual outcome and the required outcome. An
accurate trace of an incorrectly ordered function fails this last test.

At entry the prefix before I is empty. On equal elements the sole
backedge extends that prefix by one. On unequal elements there is no
backedge, so the returned sign reflects the first difference. At
exhaustion the equal prefix covers the shorter slice. Thus the last
three rows determine the correct result from the lengths alone. Every
return is in range and only the both-exhausted case can return zero.
Both source postconditions follow. Lexicographic order is the stronger
claim supplied by the rule.

## Assumptions and limits

The proof assumes valid, initialized shared slices with stable lengths
and contents during the call. They may overlap, coincide or be empty.
Replay trusts the [common components](certificates.md#artifact-and-trust-boundary),
integer total order, nonnegative linear combinations and the two-slice
induction above. It does not validate caller loans, resource limits,
constant-time execution or generated machine code. The separate
[equality rule](equal-certificate.md) uses this comparison theorem to
check `std.mem.equal`.

The [suite](../tools/test_compare_certificate.py) checks 128 typed loops
and compares overlapping subviews with an independent list-order oracle
in the interpreter and both native optimization modes. It changes each
evidence field and tests cross-slice substitutions, wrong return paths,
incorrect exhaustion, forged goals, stale live evidence and corrupt
cached proofs.
