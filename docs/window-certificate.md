# Exact recognition of a byte range

Two rules check Boolean recognizers over `slice<u8> a, usize s, usize e`.
A valid range has `s <= e <= a.len`. It includes the start and excludes
the end. Both rules prove safe arithmetic, safe reads, termination and
a false result for every invalid range, including one with `s > e`.

| Rule | True exactly when | Standard examples |
| --- | --- | --- |
| `byte-literal-v1` | The range is valid and contains the reported byte sequence, with exactly the reported length. | `options_method` and `connect_method` in [std.http](../std/http.c100) |
| `byte-range-v1` | The range is valid and every byte in it belongs to the reported set. A valid empty range always passes. | `text_bytes` in [std.http](../std/http.c100) |

The claims apply to these recognizers in isolation. They do not prove
conformance of the HTTP parser or any caller.

## Replay and exact pins

```sh
build/c100 prove std/http.c100 --certify options_method -o build/options.cert --json
build/c100 replay-proof std/http.c100 options_method build/options.cert --json
build/c100 check std/http.c100 --require-cert options_method@byte-literal-v1=4f5054494f4e53 build/options.cert --json
```

A literal report gives `literalHex` in input order and `windowLength` in
bytes. For example, `4f5054494f4e53` means `OPTIONS`. The sequence is
binary and can include zero bytes. Each byte requires two lowercase
hex digits, including any leading zero.

```sh
build/c100 prove std/http.c100 --certify text_bytes -o build/text.cert --json
text=ffffffffffffffffffffffffffffffff7fffffffffffffffffffffff00000200
build/c100 check std/http.c100 --require-cert "text_bytes@byte-range-v1=$text" build/text.cert --json
```

The range report gives `acceptedBytes` and `acceptedMask` using the
[byte predicate convention](predicate-certificate.md). Bit `x` counts
from the least significant bit at the right of the 64-digit mask and
indicates whether byte `x` can occur in a successful range. The
`text_bytes` test accepts tab and bytes 32 through 255 except 127.
The mask describes permitted bytes, even when the loop is written
using a rejection condition.

`FUNCTION@RULE` alone permits any literal or set checked under that rule.
The `=` suffix also fixes the exact sequence or set. Both forms work
with [supplied proofs](build-certificates.md) and
[live-derived proofs](live-certificates.md). If an edit changes a
required set, even a new certificate for the changed set fails the
original pin.

## Scope and replay

The [extractor](../bootstrap/certificate.c) checks the entire synchronous,
nongeneric, effect-free Boolean function. It requires a shared byte
slice, two 64-bit `usize` positions, no other parameters and no
contract clauses. Both rules rely on the language guarantee that a
shared slice is stable. They leave runtime guards in place.

### Literal matching

```c
bool pair(slice<u8> a, usize s, usize e) {
    if (e > a.len || s > e || e - s != 2) { return false; }
    return a[s] == 0 && a[s + 1] == 255;
}
```

The rule covers sequences of 1 to 16 bytes. It requires the ordered
guard above and a left-associated conjunction testing each byte in
ascending position order. The first index is `s`. Every subsequent
index adds its literal displacement. The extractor records the actual
comparisons, length, displacements and bytes. The
[constructor](../tools/derive.c100) proposes `13+n` rows labeled `lit`
for `n` byte tests. The [kernel](../tools/cert.c100) checks each row.

- Rows 0–8 cover less than, equal and greater than at each guard. A
  comparison with `e-s` is reachable only after `s <= e <= a.len`.
  Reaching the byte tests requires `e-s == n`.
- Row 9 supplies the witness `a.len=n`, `s=0`, `e=n`. Filling this slice
  with the literal establishes a true case.
- Rows 10–12 check every element comparison against the three order
  classes. Equality advances to the next test, or returns true on the
  final byte. The first mismatch returns false.
- The final `n` rows bind position `j` to displacement `d=j` and the
  expected byte. The slack `n-d-1` is nonnegative. Since
  `a.len-(s+d)-1 = (a.len-e)+(n-d-1)`, the sum fits `usize` and the
  read is in bounds. This argument applies even to positions skipped
  by short-circuit evaluation.

### Universal membership

```c
bool digits_only(slice<u8> a, usize s, usize e) {
    if (e > a.len || s > e) { return false; }
    usize i = s;
    while (i < e)
        #invariant(i <= e && e <= a.len)
        #decreases(e - i) {
        u8 x = a[i];
        if (x < 48 || x > 57) { return false; }
        i = i + 1;
    }
    return true;
}
```

Only the shown loop and guard structure are admitted. The condition
that rejects `x` may be any supported
[byte predicate](predicate-certificate.md) over that local, including
direct calls that pass the same byte. Each distinct helper has its
own evidence and is replayed before the caller. A changed helper
invalidates every dependent lemma.

The `24` rows labeled `rng` provide the following evidence.

- Rows 9–14 check the two entry guards by order classes.
- Rows 0–8 use the [cursor induction](prefix-certificate.md) with `e`
  as the upper bound. Row 15 combines `i < e` with `e <= a.len` before
  the load. The variant fits `usize` and strictly decreases.
- Rows 20–23 encode the exact allowed set. The constructor complements
  the rejection set. Replay independently evaluates the typed condition
  on all 256 inputs, using only checked helper tables.
- Rows 16–19 establish that all bytes in `[s,i)` are permitted. This
  starts with the empty range. A passing byte extends the interval by
  exactly one, and a rejected byte witnesses a false result. Exhaustion
  proves `i=e`, so the entire requested range passes.

The existing graph, fuel and artifact limits apply. Arbitrary loops,
mutable slices and general predicates over indices remain unsupported.
The [regressions](../tools/test_window_certificate.py) exercise all three
standard declarations with every possible byte in each test position,
including subviews, invalid bounds and empty ranges. They also check
forged rows, wrong operands, altered dependencies, cache repair,
publication policies and rollback.
