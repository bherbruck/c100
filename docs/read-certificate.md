# Checked reads and typed offset errors

The `byte-read-v1` rule covers the four unsigned readers in
[`std.io`](../std/io.c100). Given a valid shared byte slice of length
L and an unsigned offset O, a reader of N bytes terminates with one
of these results.

| Condition | Result | Access |
| --- | --- | --- |
| O > L | `Err(ByteError.InvalidOffset)` | No subtraction or byte read |
| O ≤ L and L−O < N | `Err(ByteError.Truncated)` | No byte read |
| O ≤ L and L−O ≥ N | `Ok(value)` | Read the N bytes starting at O |

Offset equal to length is a valid position with zero remaining bytes,
even for an empty slice. It takes the truncated path. An offset above
length can be as large as 2⁶⁴−1. The first guard must handle that case
before any subtraction or addition.

For the successful path let B[j] be the unsigned byte at position O+j.
A little-endian reader returns the sum of B[j] × 256ʲ over j from 0
through N−1. A big-endian reader uses weight 256 to the power N−1−j.
All casts, multiplications and additions fit at the declared result
width. Every position fits in `usize` and lies inside the slice.

## Run the four proofs

From a built checkout, run

```sh
for name in read_u16_le read_u16_be read_u32_le read_u32_be; do
    build/c100 prove std/io.c100 --strict --certify "$name" \
        --proof-cache build/read-lemmas -o "build/$name.cert" --json
    build/c100 replay-proof std/io.c100 "$name" "build/$name.cert" --json
done
build/c100 check std/io.c100 \
    --require-cert read_u16_le build/read_u16_le.cert \
    --require-cert read_u16_be build/read_u16_be.cert \
    --require-cert read_u32_le build/read_u32_le.cert \
    --require-cert read_u32_be build/read_u32_be.cert --json
python3 tools/test_read_certificate.py build/c100
```

The JSON `width` is the number of bits in the successful payload.
On success `errorType` identifies the nominal enum, and `byteOrder`
reports `little` or `big`. The expression determines the byte order.
Renaming a function does not change what it computes. Reversing its
digits requires a new certificate with the opposite order. When an
application requires a particular order, retain its known certificate
for [required replay](build-certificates.md) or check the order before
adopting newly generated evidence.

## Accepted functions

The [extractor](../bootstrap/certificate.c) accepts a synchronous,
non-generic `#pure #terminates` function taking `slice<u8>` and
`usize` and returning `Result<u16,E>` or `Result<u32,E>`. The enum E
must declare exactly `InvalidOffset` then `Truncated`. The header
includes its defining module, name, flags, members and discriminants.
The error paths must return direct `Err` constructors bound to members
of that type. The last return must be a direct `Ok`.

```c
module decode;
enum Problem { InvalidOffset, Truncated };

#pure #terminates
Result<u16,Problem> read(slice<u8> bytes, usize offset) {
    if (bytes.len < offset) { return Err(Problem.InvalidOffset); }
    if (2 > bytes.len - offset) { return Err(Problem.Truncated); }
    u16 a = cast<u16>(bytes[offset]);
    u16 b = cast<u16>(bytes[offset + 1]);
    return Ok(b * 256 + a);
}
```

The two tests may reverse their operands with the corresponding
operator change. There must be exactly N successive loads in increasing
offset order, each explicitly converted to the payload type. The first
uses the offset directly. Subsequent indices add a literal to that
offset. The return expression starts with one loaded local and repeats
`previous * 256 + next` until all digits are used. The extractor records
the actual order, multipliers, displacements and guard literals. These
literals must be nonnegative and fit in signed 32 bits. Extra clauses,
statements, calls, mutation, different expression trees, alternate error
layouts or other result widths are unsupported.

## Independent replay

The [constructor](../tools/derive.c100) proposes 13 `byt` rows for a
16-bit reader or 19 for a 32-bit reader. The [kernel](../tools/cert.c100)
checks three groups against the typed goal.

### Guard cases

Six rows give the guard number, operand order class, whether it returns
and the error member. The class is 0, 1 or 2 for less, equal or greater
in the canonical comparisons O against L and L−O against K. K is the
second guard's literal and must equal N. Member 0 denotes InvalidOffset,
1 denotes Truncated and 2 marks fallthrough. The kernel applies each
actual operator, accounting for operand reversal. It checks both branch
behavior and the exact bound error payload. Only the non-error classes
of the first guard can reach the second guard. Only the non-error
classes of both guards can reach an indexed access.

### Position and subtraction bounds

Work with nonnegative linear forms in the symbolic basis (U, L, O, 1),
where U is the maximum `usize`. Facts 1, 2 and 3 are U−L, O and 1.
Fact 4 is L−O−K, available after both guards fall through. Each row
`byt a 1 b k` gives a proposed sum of fact a and k times fact b.
Replay checks permitted earlier references, nonnegative multipliers
and every coefficient.

| Fact | Derivation | Consequence |
| --- | --- | --- |
| 5 | Fact 1 plus fact 2 | U−L+O ≥ 0. With O ≤ L from the first guard, subtraction fits before testing the remaining length. |
| 6+2j | Fact 4 plus (N−j−1) times fact 3 | L−O−d−1 ≥ 0 for the actual displacement d at load j. |
| 7+2j | Fact 1 plus fact 6+2j | U−O−d−1 ≥ 0, so computing O+d fits. |

The kernel also requires d = j. Therefore all N successive bytes are
read exactly once, even when a repeated index would have been safe.

### Value and byte order

The last N rows record the bound load number, its weight in the final
value and the high and low 16-bit halves of the largest possible
partial value. A byte is in 0 through 255 and converts exactly to
either payload type. Replay starts with upper bound 255. Each successive
step checks the actual multiplier, bounds the product, adds 255 and
checks the resulting bound. The maxima for four bytes are 255, 65,535,
16,777,215 and 4,294,967,295. Split fields let replay check the full
unsigned maximum while keeping artifact fields nonnegative signed
32-bit integers.

The kernel computes the weight required by each bound load's position
and the claimed byte order. It requires each previous weight to equal
the next weight times the actual multiplier and the final weight to
equal one. This proves the exact digit sum, including the significance
of every byte. A duplicate digit or a reordered middle pair cannot pass
by preserving only the upper bound.

## Trust and testing

The [common trust boundary](certificates.md#artifact-and-trust-boundary)
applies. The rule assumes a valid, initialized, stable shared byte slice.
It does not validate caller loans, backing storage, machine code, other
functions, the corresponding [writers](write-certificate.md) or general typed error propagation.
It does not remove execution guards.

The [suite](../tools/test_read_certificate.py) checks the standard
functions, reversed guards, the maximum offset, exact-end and truncated
reads, full-width values and byte order against Python's `int.from_bytes`.
It mutates the typed goals and evidence, substitutes nominal enums,
corrupts a cache record and tests both live engines during an order change.
