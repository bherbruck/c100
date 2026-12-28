# Checking a mutable slice fill

The `slice-fill-v1` rule covers [`std.mem.fill`](../std/mem.c100). Given a
valid exclusive slice and a value, the function terminates and writes
that value exactly once to every index in the slice. Every write is in
bounds, including when the slice is a subview. An empty slice takes
the exit immediately and performs no writes. The claim counts assignments
in the typed C100 body. It makes no claim about machine instructions,
physical erasure, or volatile memory.

From a built checkout, run

```sh
build/c100 prove std/mem.c100 --strict --certify fill -o build/fill.cert --json
build/c100 replay-proof std/mem.c100 fill build/fill.cert --json
build/c100 check std/mem.c100 --require-cert fill build/fill.cert --json
python3 tools/test_fill_certificate.py build/c100
```

## Admitted function

```c
#terminates void paint(slice_mut<i16> data, i16 value) {
    usize i = 0;
    while (i < data.len)
        #invariant(i <= data.len)
        #decreases(data.len - i)
    {
        data[i] = value;
        i = i + 1;
    }
}
```

The [goal extractor](../bootstrap/certificate.c) checks the complete
synchronous, non-generic, `void` function and requires `#terminates`.
There are two parameters in either order. One is a mutable slice and
the other has the same fixed-width integer type as its elements. The
element type may be signed or unsigned with 8, 16, 32 or 64 bits.
The cursor is unsigned 64-bit `usize`. The JSON `width` and `signed`
fields describe the element type.

The branch may spell its test as `data.len > i`. The update may use
`1 + i`. An explicit bare `return;` may follow the loop. The extractor
records the actual guard orientation and strictness, cursor initial
value A, stride S, operand order, parameter order, return form, function
flags and effect masks. The kernel must establish safety even when the
supplied goal uses an inclusive comparison or a different literal.
A and S must be representable by nonnegative signed 32-bit integers.

The sole write must target the cursor index and use the original value
parameter directly. Another store, an alternate index, a computed value,
a call, a branch, extra clauses, an early return or a different invariant
falls outside the rule. The coverage postcondition is part of this proof
rule. The function need not declare it in source.

## Arithmetic and termination

The [constructor](../tools/derive.c100) proposes twelve `fil` rows. The
[replay kernel](../tools/cert.c100) checks the first seven as identities
of linear forms in the symbolic basis (U, L, I, 1). U is the maximum
`usize`, L the slice length and I an arbitrary cursor at a loop head.
This avoids evaluating a machine expression containing U. The first
six rows use the [scan calculus](scan-certificate.md#independent-replay).
Each row `fil a 1 b n` must derive its target as fact a plus n times
fact b, with the exact earlier references below and a nonnegative weight.

Facts 1, 2 and 3 are L, U−L and I from the types. Fact 4 is the
induction hypothesis L−I. Fact 5 is the true guard L−I−G, where G is
one for a strict guard and zero otherwise. Fact 6 is one. Fact 7 is
the false guard I−L+G−1. Each fact denotes a nonnegative integer.

| Fact | Target | Earlier facts a, b | Consequence |
| --- | --- | --- | --- |
| 8 | L−A | 1, 6 | The cursor starts at zero, even for an empty slice. |
| 9 | U−L+I | 2, 3 | With fact 4, the variant L−I fits. |
| 10 | L−I−1 | 5, 6 | The store has I < L. An inclusive guard cannot supply this row. |
| 11 | L−I−S | 10, 6 | The successor preserves the invariant. |
| 12 | U−I−S | 11, 2 | Adding S to I cannot overflow. |
| 13 | L−I−1 | 11, 6 | The successor variant is at most the old variant minus one. |
| 14 | 0 | 4, 7 | At exit L−I and I−L are both nonnegative, so I = L. |

Facts 11 and 13 require nonnegative weights 1−S and S−1 respectively,
forcing S = 1. Each backedge strictly decreases a natural number. There
are no other loops, calls or branches in the body.

## What was written

At each loop head the prefix `[0, I)` has been written once with the
parameter value V. The suffix `[I, L)` has not been written. The five
remaining rows describe half-open intervals with endpoint IDs 0 for
zero, 1 for I, 2 for I+S, and 3 for L. These IDs describe expressions.
Adjacent endpoint values may coincide when an interval is empty.

| Row phase | Endpoint IDs | Source | Supporting fact |
| --- | --- | --- | --- |
| Entry | 0, 3 | 0, original contents | 8 |
| Step before the cursor | 0, 1 | 1, previously filled | 4 |
| Step at the cursor | 1, 2 | 2 + the zero-based parameter number of V | 10 |
| Step after the cursor | 2, 3 | 0, original contents | 11 |
| Exit | 0, 3 | 1, previously filled | 14 |

Entry starts with an empty prefix. The checker requires the three step
intervals to join in order with no overlaps or gaps. Since S = 1, the
middle interval contains just I, which was in the untouched suffix.
The single checked assignment updates that element with V and preserves
all other elements. This extends the filled prefix by one. On exit
I = L, so the filled prefix covers the whole slice. No part of this
argument assumes that the original contents differ from V.

## Assumptions and limits

The `checked-slice-v1` profile uses `exclusive-slice-usize-v1` and
`prefix-induction-v1`. The caller supplies a valid, initialized, writable,
exclusive borrow of L distinct elements for the duration of the call.
Length is stable. An indexed assignment changes only its designated
element. The proof relies on these source semantics and the
[shared trust boundary](certificates.md#artifact-and-trust-boundary).
It does not establish the caller's loan, provenance, storage validity,
availability of resources, machine-code correctness or any other function.
It does not remove runtime checks.

The [tests](../tools/test_fill_certificate.py) cover 128 admitted variants,
execute empty, partial and full subviews at signed and unsigned extremes,
and alter every proof field. They rebind forged headers to unsafe loops,
substitute a faulty constructor, corrupt cached evidence and attempt a
live update with a stale certificate. The [cache](proof-cache.md) and
[live replay](live-certificates.md) policies also apply here.
