# Checked induction for a shared slice scan

The `slice-scan-v1` certificate covers the loop in
[`std.mem.find_byte`](../std/mem.c100). It proves index safety, the
arithmetic bounds of the loop, strict progress, termination and the
declared upper bound on the result. It makes **no first-match claim**.
The checker reasons about both outcomes of the comparison independently
of element values.

From a built checkout, run

```sh
build/c100 prove std/mem.c100 --strict --certify find_byte -o build/find.cert --json
build/c100 replay-proof std/mem.c100 find_byte build/find.cert --json
build/c100 check std/mem.c100 --require-cert find_byte build/find.cert --json
python3 tools/test_scan_certificate.py build/c100
```

## Typed goals

The [extractor](../bootstrap/certificate.c) binds the entire synchronous,
non-generic `#pure #terminates` function. It requires a shared `slice<T>`,
a value of type `T`, a `usize` result and the single postcondition below.
The element type is one signed or unsigned integer of 8, 16, 32 or 64
bits. The JSON fields `width` and `signed` describe the element. The
cursor and length are 64-bit unsigned `usize` values, distinct from `u64`.

```c
#pure #terminates usize seek(slice<u8> a, u8 v) #ensures(result <= a.len) {
    usize i = 0;
    while (i < a.len) #invariant(i <= a.len) #decreases(a.len - i) {
        if (a[i] == v) { return i; }
        i = i + 1;
    }
    return a.len;
}
```

The final return may select `i` or `a.len`. The element comparison may use
any of the six integer comparisons. The extractor passes the actual
initial cursor A, comparison operator, stride S, exit selection and
guard strictness to the kernel. Both A and S must be literals from 0
through 2³¹−1. The kernel requires evidence for the resulting proposition.
In particular, the boundary case `i <= a.len` fails the index proof.
Extra statements, alternate invariants, calls and mutable slices are
outside the rule.

## Independent replay

The [constructor](../tools/derive.c100) proposes eight `ind` rows. Each
row gives two earlier fact IDs and their nonnegative weights in the order
`ind a p b r`. The [kernel](../tools/cert.c100) requires the exact scoped
references in the table, unit first weight and equality of all four
coefficients in the identity `target = p × a + r × b`. All forms mean
nonnegative mathematical integers. Coefficients represent the symbolic
basis (U, L, I, 1), where U is the maximum `usize`, L the unchanged slice
length and I the arbitrary cursor at a loop head. The checker never needs
to represent U in a signed coefficient.

Facts 1–3 are L, U−L and I from the input and cursor types. Fact 4 is
the induction hypothesis L−I. Fact 5 is the true guard L−I−G, with G
equal to 1 for `<` and 0 for `<=`. Fact 6 is the constant 1. Fact 7 is
the false guard I−L+G−1. The entry row cannot assume the invariant,
and only the final row can use the false guard.

| ID | Target | Earlier IDs a, b | What the identity establishes |
| --- | --- | --- | --- |
| 8 | L−A | 1, 6 | The invariant holds initially, including for L = 0. |
| 9 | U−L+I | 2, 3 | With fact 4 the variant L−I fits `usize`. |
| 10 | L−I−1 | 5, 6 | The read has I < L. |
| 11 | L−I−S | 10, 6 | The invariant holds after the update. |
| 12 | U−I−S | 11, 2 | The update fits `usize`. |
| 13 | L−I−1 | 11, 6 | The old variant minus one dominates the new variant. |
| 14 | L−I | 10, 6 | The early return is bounded. |
| 15 | L−I or 0 | 4, 7 | The final cursor or length return is bounded. |

Row 11 needs weight 1−S and row 13 needs S−1, so together they force
S = 1. Nonnegative cursor and stride ensure the updated cursor is
nonnegative. There is one backedge. Its strictly decreasing natural
variant gives termination, even when no element satisfies the comparison.

## Scope and tests

The profile `checked-slice-v1` trusts the frontend, typed goal extraction,
artifact adapter, installed kernel and interpreter. Its two rules are
`shared-slice-usize-v1` and `linear-induction-v1`. The caller must supply
a valid shared borrow backed by initialized readable elements for its
entire length and lifetime. An empty view witnesses a nonempty domain.
Replay does not prove the caller's loan, storage provenance, initialization,
machine-code correctness, resource availability or unrelated functions.

The [tests](../tools/test_scan_certificate.py) cover all 96 combinations
of element types, comparisons and final exits. They forge typed goals
and coefficients, replace the constructor, corrupt a cached lemma and
attempt stale live publication. The ordinary [cache](proof-cache.md) and
[live replay](live-certificates.md) policies apply. A changed comparison
needs new evidence even though the bound remains true. No replay removes
a runtime guard.
