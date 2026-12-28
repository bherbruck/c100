# Checked writes and typed offset errors

The `byte-write-v1` rule proves the four unsigned writers in
[`std.io`](../std/io.c100). Let L be the length of a valid, exclusively
borrowed byte slice, O the starting offset and V the input word. Write
N for the word size in bytes, either 2 or 4.

| Condition | Return | Writes to the destination |
| --- | --- | --- |
| O > L | `Err(ByteError.InvalidOffset)` | None |
| O ≤ L and L−O < N | `Err(ByteError.Truncated)` | None |
| O ≤ L and L−O ≥ N | `Ok(O+N)` | Exactly once to every index in [O, O+N), nowhere else |

On success, byte O+j equals ⌊V / 256ᵉ⌋ mod 256 for each j from 0 to
N−1. For little-endian order, e = j. For big-endian order, e = N−1−j.
A write still counts if the destination already contains that byte.
The frame condition specifies which bytes remain untouched. An empty
prefix or suffix is allowed and the returned offset may equal L.

## Run the four proofs

From the checkout root, after building the compiler, run

```sh
for name in write_u16_le write_u16_be write_u32_le write_u32_be; do
    build/c100 prove std/io.c100 --strict --certify "$name" \
        --proof-cache build/write-lemmas -o "build/$name.cert" --json
    build/c100 replay-proof std/io.c100 "$name" "build/$name.cert" --json
done
build/c100 check std/io.c100 \
    --require-cert write_u16_le build/write_u16_le.cert \
    --require-cert write_u16_be build/write_u16_be.cert \
    --require-cert write_u32_le build/write_u32_le.cert \
    --require-cert write_u32_be build/write_u32_be.cert --json
python3 tools/test_write_certificate.py build/c100
```

The JSON `width` counts input bits. A checked report identifies the
nominal `errorType` and the `byteOrder` proved from the stores. A writer
named `write_u16_le` with both digits reversed could earn a new
big-endian proof. The previous little-endian certificate would fail.
To preserve a particular order, [require the known certificate](build-certificates.md)
or check the reported order before accepting new evidence.

## Source binding

The [extractor](../bootstrap/certificate.c) accepts synchronous,
non-generic `#terminates` functions with inferred effect `external` and
three arguments in order, `slice_mut<u8>`, `usize` and `u16` or `u32`.
The result is `Result<usize,E>` where E declares exactly `InvalidOffset`
and `Truncated` in that order. For example, this writer uses reversed
guard operands and stores the most significant byte first.

```c
module encode;
enum Failure { InvalidOffset, Truncated };

#effects(external) #terminates
Result<usize,Failure> store(slice_mut<u8> buf, usize pos, u16 word) {
    if (buf.len < pos) { return Err(Failure.InvalidOffset); }
    if (2 > buf.len - pos) { return Err(Failure.Truncated); }
    buf[pos] = cast<u8>((word / 256) % 256);
    buf[pos + 1] = cast<u8>(word % 256);
    return Ok(pos + 2);
}
```

Both guards must have a single `Err` return and precede every store.
The N assignments must index the original slice at the original offset
and then at that offset plus a literal. Each right-hand side casts the
remainder of the original word or its quotient by a literal. An explicit
division by one has a different binding from omitting the division.
The final `Ok` must add a literal to the offset. The header binds those
operations, their literals, the nominal enum, both error members, flags
and declared and inferred effects. Literal fields must fit a nonnegative
signed 32-bit integer. Extra statements, calls, clauses, other error
layouts, stores before the second guard and different expression trees
are unsupported.

## Independent replay

The [constructor](../tools/derive.c100) proposes 21 `wrt` rows for a
16-bit writer or 29 for a 32-bit writer. The [kernel](../tools/cert.c100)
checks the following derivation against the extracted goal.

1. **Guards and positions.** The first 7+2N rows use the
   [reader's guard cases and linear forms](read-certificate.md#independent-replay).
   Replay checks all three order classes at each guard and the actual
   returned error. Only O ≤ L reaches subtraction. Both guards falling
   through give fact 4, L−O−N ≥ 0. For store j, the actual displacement
   must equal j, and facts 6+2j and 7+2j bound O+j strictly below L and
   the `usize` maximum, respectively.
2. **Return position.** With R the actual return displacement, the next
   two rows derive L−O−R ≥ 0 and U−O−R ≥ 0, where U is the `usize`
   maximum. The first uses fact 4 with zero slack. The second adds
   U−L ≥ 0. Replay also checks R = N. The endpoint may equal U without
   overflowing.
3. **Digit values.** The next N rows give store index, exponent, divisor
   and maximum remainder. Replay computes the exponent from the index
   and order and requires the actual divisor to be 256ᵉ and the modulus
   to be 256. Division is defined and the quotient fits the input type.
   The full input range has 256ᴺ values, an exact multiple of each
   divisor times 256. Each digit ranges from 0 through 255 and converts
   exactly to `u8`. Each exponent occurs once. These are precisely the
   base-256 digits of V.
4. **Frame.** The last N+4 rows describe half-open intervals. Endpoint
   ID 0 means zero, IDs 1 through N+1 mean O through O+N, and ID N+2
   means L. Each row specifies left and right endpoint IDs, a byte
   source and a supporting guard row or position fact. Source zero
   preserves the original bytes. Source j+1 selects digit j.

| Exit and interval | Source | Support |
| --- | --- | --- |
| InvalidOffset, [0,L) | Unchanged | Guard row 2 |
| Truncated, [0,L) | Unchanged | Guard row 3 |
| Success, [0,O) | Unchanged | Fact 2, O ≥ 0 |
| Success, [O+j,O+j+1) | Digit j | Fact 6+2j, strict index bound |
| Success, [O+N,L) | Unchanged | Fact 6+2N, return bound |

No offset endpoint is used for InvalidOffset. The successful intervals
are consecutive, disjoint and cover the destination. The checked body
has exactly one assignment per singleton and no other writes. No branch
can return an error after modifying a byte. All three paths terminate.

## Trust and testing

The [common trust boundary](certificates.md#artifact-and-trust-boundary)
applies. This rule assumes exclusive access to a valid byte slice of
stable length, ordinary indexed stores and unsigned quotient and
remainder semantics. It does not prove caller ownership, atomicity,
concurrency properties, backing allocation, general `Result` behavior,
machine code or the separate [readers](read-certificate.md). All
execution guards remain in place.

The [regression suite](../tools/test_write_certificate.py) checks the
whole backing array against Python's `int.to_bytes` in the interpreter
and native builds at both optimization levels. It covers both errors,
the maximum offset, exact fit, nonempty prefix and suffix, asymmetric
words and full-width values. It changes actual stores, return offsets
and error paths, forges matching goals, mutates every evidence field,
corrupts a cache entry and substitutes a faulty constructor. Both live
engines must retain the old code when an order edit has stale evidence.
