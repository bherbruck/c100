# First rejected byte in a shared slice

`byte-prefix-v1` proves where a scan stops when a helper function
classifies each byte. In [std.json](../std/json.c100), `digits` consumes
decimal digits from a valid starting position. In
[std.http](../std/http.c100), `skip_space` consumes spaces and tabs and
returns the length for an out-of-range start.

Let `L` be the slice length, `S` the supplied start, `A = min(S,L)` and
`R` the returned index. On every admitted input, the rule establishes
all of the following.

- The scan terminates and `A <= R <= L`. Every index and checked
  arithmetic operation is safe.
- Every byte at an index in `[A,R)` belongs to the reported accepted set.
- If `R < L`, the byte at `R` is outside that set. The result is `L`
  exactly when the entire suffix is accepted, including an empty suffix.

The proof assumes the language's stable shared slice semantics. It does
not establish the validity of a JSON number or an HTTP message.

## Requiring a particular scan

```sh
build/c100 prove std/json.c100 --certify digits -o build/digits.cert --json
build/c100 replay-proof std/json.c100 digits build/digits.cert --json
digits=00000000000000000000000000000000000000000000000003ff000000000000
build/c100 check std/json.c100 --require-cert "digits@byte-prefix-v1=bounded:$digits" build/digits.cert --json

build/c100 prove std/http.c100 --certify skip_space -o build/space.cert --json
ows=0000000000000000000000000000000000000000000000000000000100000200
build/c100 check std/http.c100 --require-cert "skip_space@byte-prefix-v1=clamped:$ows" build/space.cert --json
```

`FUNCTION@byte-prefix-v1` requires only the rule. An exact pin also
requires the start policy and all 256 membership bits. The JSON field
`startPolicy` determines the input domain.

| Policy | Admitted starts | Entry behavior |
| --- | --- | --- |
| `bounded` | `S <= L` | The caller must satisfy the precondition. The loop begins at `S`. |
| `clamped` | Every `usize` | Starts above `L` return `L` immediately. A start equal to `L` may also take that exit. |

`predicate` names the direct callee. `predicateNegated` records whether
the loop uses its negation. `acceptedBytes` and `acceptedMask` describe
the resulting test **after** any negation, using the
[byte-predicate mask format](predicate-certificate.md). Bit `x` of the
64-digit lowercase hex mask is set if input byte `x` lets the loop
advance. The least significant bit is on the right.

[Live derivation](live-certificates.md) accepts the same exact pin.
Replacing a predicate with another definition that accepts a different
set fails the requirement, even with fresh valid evidence. An equivalent
rewrite can pass with newly bound evidence. Existing guards and interface
compatibility checks still apply.

## Accepted programs

The [typed extractor](../bootstrap/certificate.c) checks the complete
synchronous, nongeneric function. It requires one shared `slice<u8>`,
one `usize` start and a `usize` result. The function and its predicate
must have no inferred effects. The bounded form has this shape.

```c
usize skip(slice<u8> a, usize s)
    #requires(s <= a.len)
    #ensures(s <= result && result <= a.len) {
    usize i = s;
    while (i < a.len && accept(a[i]))
        #invariant(s <= i && i <= a.len)
        #decreases(a.len - i) {
        i = i + 1;
    }
    return i;
}
```

The clamped form uses its parameter `i` as the cursor. An initial
`if (i > a.len) { return a.len; }` or the `>=` version replaces the
contracts and initialization. Its invariant is `i <= a.len`. Both
forms admit a single `!` immediately before the predicate call.
Arbitrary entry contracts, mutable slices, indirect calls, extra
statements and alternate indexing expressions are unsupported.
The stride must be an integer literal representable in a signed
32-bit field. Replay requires a strict length guard and unit stride.

## Independent replay and reuse

The host reconstructs each reachable
[byte predicate](predicate-certificate.md) from its typed definition.
The bound artifact includes the resolved call graph, exact body and
signature of each predicate, and its four proof rows. Each shared
definition occurs once. The [kernel](../tools/cert.c100) checks these
dependencies in postorder before the caller can read the direct
predicate's membership bits.

The [constructor](../tools/derive.c100) proposes 20 `pfx` rows for the
scan. Replay checks the following groups, numbered from zero.

| Rows | Evidence |
| --- | --- |
| 9–11 | Partition starts into `S<L`, `S=L`, `S>L`. Check the actual precondition or branch in each class. Entering the loop establishes `I=S<=L`. Returning early requires `S>=L`. |
| 0–8 | Reuse the [linear scan equations](scan-certificate.md#independent-replay) with entry premise `L-S >= 0`. Bound the variant, prove `I<L` before the read, check the increment and strict decrease, bound both loop exits and prove equality `I=L` when the length test fails. |
| 16–19 | Check each of the 256 acceptance bits against the independently replayed predicate, complementing it if required by the typed call. |
| 12–15 | Begin with the empty accepted prefix `[S,S)`. Acceptance extends `[S,I)` by exactly the singleton at `I`. Rejection returns `I` with that prefix unchanged. Failed length comparison finishes at `L` without a read. |

The ordinary 16-function and 8 KiB artifact limits apply to the whole
bundle. A cache hit requires a full header match and fresh replay.
Changing a transitive predicate invalidates each dependent lemma.
Changing only the loop can reuse its predicates. The
[regression suite](../tools/test_prefix_certificate.py) checks both
standard helpers across all byte values in the interpreter and at both
native optimization levels. It also tests wrong starts, forged rows,
stale imported predicates, cache repair and live rollback.
