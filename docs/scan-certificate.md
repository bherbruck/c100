# Checked induction for a shared slice scan

The `slice-scan-v2` rule proves that a shared integer slice scan returns
the first matching index, or the slice length if no element matches.
For [`std.mem.find_byte`](../std/mem.c100) the predicate is equality.
Other scans can use any of the six integer comparisons. The checked
JSON field `predicate` identifies the actual test, such as `a[i]==v`
or `a[i]<v`. Width and signedness select the integer order.

For input length L and predicate P, let R be the return value.

- R ≤ L and every j in [0,R) fails P.
- If R < L then P(R) is true. Duplicate matches cannot cause the scan
  to skip the first one.
- R = L exactly when every j in [0,L) fails P. An empty view returns zero.

The rule also checks indexing, arithmetic, strict progress, termination
and the declared result bound. The extra conclusion follows from the
typed loop. The source contract itself states only the bound.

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

The [constructor](../tools/derive.c100) proposes fifteen `ind` rows.
The first eight retain the original bound proof. A ninth proves equality
at exhaustion. These nine rows give two earlier fact IDs and their
nonnegative weights in the order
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
and only the two exhaustion rows can use the false guard.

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
| 16 | 0 | 7, 4 | The false guard and invariant sum to zero. Both must be zero, giving I = L. |

Row 11 needs weight 1−S and row 13 needs S−1, so together they force
S = 1. Nonnegative cursor and stride ensure the updated cursor is
nonnegative. There is one backedge. Its strictly decreasing natural
variant gives termination, even when no element satisfies the comparison.

### Prefix induction

At each loop head, no element in [0,I) satisfies the typed predicate.
The remaining six rows prove this invariant and both conclusions.
Endpoint IDs 0, 1, 2 and 3 denote zero, I, I+S and L.

| Evidence | Meaning |
| --- | --- |
| `ind 0 width signed 8` | The initial cursor is zero, so the prefix is empty. Bind the element width and signedness (1 for signed) to this scan. |
| `ind 0 1 1 4` | Inherit the prefix [0,I) from the loop head. Fact 4 puts it inside the stable slice. |
| Three `ind rank op endpoint fact` rows | Check the comparison separately for less, equal and greater, in that order. |
| `ind 0 3 exit 16` | The prefix covers [0,L). The actual exit binder must be 1 for I or 3 for L. Fact 16 gives I = L for either return. |

The three rank rows use 0, 1 and 2 to compare the element against the
parameter at rank 1. The operation code must match the typed predicate,
with 0 through 5 denoting `<`, `<=`, `>`, `>=`, `==` and `!=` respectively.
The constructor proposes a truth table. The kernel evaluates each test
on ranks independently. Integer comparison depends only on their order,
including at the minimum and maximum signed and unsigned values.

On a hit the endpoint must be 1 and the support must be fact 14. Fact
10 makes the access valid. The early return picks I and every previous
position failed the test. On a miss the endpoint must be 2 with fact 11.
The stride of one means [I,I+S) is precisely the nonmatching singleton.
It extends the inherited prefix without skipping an index. The original
slice and parameter stay unchanged throughout. The only remaining exit
is exhaustion, with no matching position left in the slice.

### Existing artifacts

New issuance, coverage, cache lookup and in-memory derivation use
`slice-scan-v2`. A valid `slice-scan-v1` file remains usable in
`replay-proof` and as a required file during builds and live updates.
The compiler reconstructs the old header from the current typed function,
checks exactly eight rows with the original kernel tag and reports only
the nine original safety, bound and termination claims. V1 has no
`predicate` report and cannot prove first-match behavior. Mixed headers,
missing rows and extra rows fail replay. A v1 cache record cannot supply
a v2 hit.

For first-match guarantees, issue a fresh certificate, check the
`slice-scan-v2` rule and the desired `predicate` in the replay report,
then keep that file for [required replay](build-certificates.md).
The publication gate checks the supplied artifact's own claim. It does
not pin a minimum rule version if the artifact is replaced. A live
`--derive-cert` request always constructs the current rule.

## Scope and tests

The profile `checked-slice-v1` trusts the frontend, typed goal extraction,
artifact adapter, installed kernel and interpreter. The v2 dependencies
are `shared-slice-usize-v1` and `first-match-induction-v1`. The latter
relies on linear induction and integer total order. The caller must
supply a valid shared borrow backed by initialized, stable, readable
elements for its entire length and lifetime. An empty view witnesses a nonempty domain.
Replay does not prove the caller's loan, storage provenance, initialization,
machine-code correctness, resource availability or unrelated functions.

The [tests](../tools/test_scan_certificate.py) cover all 96 combinations
of element types, comparisons and final exits. They compare execution
with an independent first-match oracle over empty and nonempty subviews,
duplicates and integer extremes. They mix v1 and v2 evidence, forge
predicates, ranks and coefficients, replace the constructor, corrupt a
cached lemma and attempt stale live publication. The ordinary [cache](proof-cache.md) and
[live replay](live-certificates.md) policies apply. A changed comparison
needs new evidence even though the bound remains true. No replay removes
a runtime guard.
