# Proving slice equality through a comparison

[`std.mem.equal`](../std/mem.c100) returns true exactly when the two
slices have the same length and all corresponding elements agree. The
`slice-equal-v1` rule checks that claim, termination and the declared
postcondition. Its certificate includes the [comparison proof](compare-certificate.md)
for the function that the wrapper actually calls.

Run from a built checkout.

```sh
build/c100 prove std/mem.c100 --certify equal --strict -o build/equal.cert --json
build/c100 replay-proof std/mem.c100 equal build/equal.cert --json
build/c100 check std/mem.c100 --require-cert equal build/equal.cert --json
python3 tools/test_equal_certificate.py build/c100
```

## Why the dependency matters

The comparison declares that it returns an integer in the range −1 to 1
and that a zero result implies equal lengths. A function returning 1 for
every input satisfies both clauses. Testing that function's result against
zero would reject even two empty slices.

Instead, the [extractor](../bootstrap/certificate.c) follows the direct
call's checked binding to a local or imported declaration. The
[kernel](../tools/cert.c100) replays all 20 rows of that declaration's
`slice-compare-v1` proof before checking the wrapper. This gives the
stronger fact that the comparison terminates and returns zero exactly
when the slices agree in length and contents. No source annotation,
cached status or assertion by the [constructor](../tools/derive.c100)
can supply this fact.

## Accepted functions

Here is a separate wrapper that imports the standard comparison.

```c
module demo;
import std.mem;

#pure #terminates
bool same(slice<u8> a, slice<u8> b)
    #ensures(!result || a.len == b.len)
{
    if (a.len != b.len) { return false; }
    return mem.compare(a, b) == 0;
}
```

Both parameters have the same shared slice type. Elements are fixed-width
integers of 8, 16, 32 or 64 bits, signed or unsigned. JSON `width` and
`signed` describe this type. The wrapper must be synchronous, non-generic,
`#pure` and `#terminates`, with the single shown postcondition and no
preconditions. Its body consists of the length guard with a single literal
return and the final test of one direct comparison call.

Either operand order is permitted for the length test, argument pair
and final equality test. The header binds each choice. Other length
operators, Boolean returns, repeated arguments, inequality against
zero and tests against −1 or 1 can be represented but must fail replay.
Indirect calls, extra statements or clauses, casts, computed arguments
and comparisons outside the admitted loop rule are unsupported.

## Evidence and cases

The header records the wrapper's typed goal, call target and argument
bindings. One `C100-DEPENDENCY 1` section binds the exact comparison goal,
including its controls, loads, return values, contracts and signature.
The comparison's `lex` rows come first, followed by six `equ` rows.

The first `equ` row records the comparison rule number 11, the two
zero-based input positions in call order, and the element width. The
positions must be a permutation of 0 and 1. The kernel checks the row
against the source bindings and the previously replayed theorem. The
adapter also checks the signedness of the dependency and wrapper.

Each subsequent row gives the length order, comparison code, path and
Boolean answer. Order codes 0, 1 and 2 mean less, equal and greater.
Code 3 means the comparison was never called. Path 0 takes the early
return, and path 1 evaluates the final test. For `compare(a,b)` the
required cases are as follows.

| Inputs | Length order | Comparison code | Path | Answer |
| --- | --- | --- | --- | --- |
| First shorter | 0 | 3 | 0 | 0 |
| Second shorter | 2 | 3 | 0 | 0 |
| Equal lengths, first smaller at the first difference | 1 | 0 | 1 | 0 |
| Equal lengths and contents | 1 | 1 | 1 | 1 |
| Equal lengths, first larger at the first difference | 1 | 2 | 1 | 0 |

For reversed arguments, codes 0 and 2 exchange places in the last
three rows. Answers are unchanged. Replay evaluates the length guard
on representative ranks and requires both unequal-length paths to exit
immediately with false. At equal lengths the call must be reached. The
three comparison outcomes exhaust integer order, and the kernel checks
the actual final test against the required answer in each case. This
also proves that a true result implies equal lengths. Both paths return
normally under the comparison rule's assumptions.

## Reuse, publication and limits

A [cache](proof-cache.md) request counts two lemmas, one for the
comparison and one for the wrapper. The wrapper key includes the complete
comparison goal and bound declaration identity. Changing an operator,
stride or call target invalidates the old wrapper evidence. An equivalent
implementation under a new declaration may reuse the comparison lemma
after replay. A corrupt child row must be repaired and rechecked even
if the wrapper slot matches. Explicit replay reads neither cached lemmas
nor the constructor. [Live publication](live-certificates.md) requires
fresh evidence for the entire candidate including imported changes.

The [tests](../tools/test_equal_certificate.py) exercise 64 wrappers and
128 concrete pairs of views, including overlapping and empty views.
They edit both declarations, alter every evidence field, forge traces
matching incorrect bodies, replace the constructor, corrupt each cache
slot and check failed publication in interpreted and native live sessions.

The [shared trust boundary](certificates.md#artifact-and-trust-boundary)
and the comparison rule's assumptions apply. Both inputs must be valid,
initialized shared views whose lengths and contents remain stable. Replay
does not establish caller loan validity, resource availability, constant
time, machine-code correctness or the behavior of unrelated functions.
It retains runtime guards.
