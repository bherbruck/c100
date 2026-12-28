# Checked positional arithmetic over bytes

`byte-fold-v1` proves the exact `u32` value formed by a sequence of
multiply-add operations on two to four bytes. `mapped-byte-fold-v1`
proves the composition of a [byte conversion](map-certificate.md) and
a fold over a window of a shared slice. Both rules check every
intermediate arithmetic operation, termination and tight result bounds.

| Standard helper | Radix | Most significant input first | Result range |
| --- | ---: | --- | ---: |
| [std.compress.little](../std/compress.c100) | 256 | 3, 2, 1, 0 | 0 to 4,294,967,295 |
| [std.utf8.assemble](../std/utf8.c100) | 64 | 0, 1, 2, 3 | 0 to 67,907,775 |
| [std.json.combine_hex](../std/json.c100) | 16 | 0, 1, 2, 3 | 0 to 1,114,095 |
| [std.json.unit_value](../std/json.c100) | 16 | 0, 1, 2, 3 after `nibble` | 0 to 733,992 |

These bounds cover **all** byte values. For example, `unit_value`
requires four readable bytes but does not require hexadecimal text.
Its helper `nibble` returns 168 on input 255. The proof assumes no
digit-validation step. The rule makes no claim about the validity of a
JSON escape, Unicode scalar or compressed file.

## Reading and requiring the result

```sh
build/c100 prove std/compress.c100 --certify little -o build/little.cert --json
build/c100 replay-proof std/compress.c100 little build/little.cert --json
build/c100 check std/compress.c100 --require-cert little@byte-fold-v1=256:3210 build/little.cert --json
```

A successful JSON report gives `radix`, `parameterOrder`, `weights`,
`minimumValue` and `maximumValue`. For each position `j` in
`parameterOrder`, multiply the corresponding input byte by `weights[j]`
and add all products. Positions are zero-based. In `little` the first
weight 16,777,216 belongs to input 3 and the final weight 1 to input 0.
A bare rule pin allows any checked radix and permutation. An exact pin
uses canonical decimal radix and a permutation of the input indices.

For a mapped fold, `windowLength` is the number of bytes starting at
the supplied offset. The `byteMap` string gives one two-digit lowercase
hex value per possible byte, starting with input 0. Apply that table
to each byte before using the weights. `parameterOrder` now indexes
offsets relative to the start of the window. An exact pin also binds
the entire table. For example, to require the current conversion policy
for all bytes, including those outside the hexadecimal alphabet, use

```sh
build/c100 prove std/json.c100 --certify unit_value -o build/unit.cert --json
table=$(python3 -c 'print("".join(f"{x-87 if x>=97 else x-55 if x>=65 else x-48 if x>=48 else 0:02x}" for x in range(256)))')
pin="unit_value@mapped-byte-fold-v1=16:0123:$table"
build/c100 check std/json.c100 --require-cert "$pin" build/unit.cert --json
```

These pins work with [supplied](build-certificates.md) and
[live-derived evidence](live-certificates.md). They can accept an
equivalent implementation after fresh replay. Changed byte weights
or conversions fail the exact policy even when the new implementation
has a valid proof of its own.

## Typed scope and independent replay

The [extractor](../bootstrap/certificate.c) uses the checked AST and
resolved binders. Both rules require an effect-free, nongeneric,
synchronous function returning `u32`. The
[constructor](../tools/derive.c100) proposes evidence. The
[kernel](../tools/cert.c100) rechecks it independently.

### Direct fold

For `n` separate `u8` inputs, initialize the accumulator with an explicit
`cast<u32>` of one parameter. Each following step is
`acc * B + cast<u32>(next)` with the same literal radix `2 <= B <= 256`.
There must be exactly two to four parameters, each used once. Nested
expressions may split at one fresh `u32` local for a proper prefix.
No additional statements or contract clauses are admitted.

The first `n` of the `2n` evidence rows named `fld` bind each position,
argument, multiplier and weight. The initial cast uses a zero multiplier
marker. Replay verifies the permutation, a final weight of 1 and the
identity `weight[j] = B * weight[j+1]` at every earlier position.
Thus the result is exactly the positional sum even when an input is
larger than a digit in that radix.

The last `n` rows give the largest product and largest sum for each
step. Each `u32` uses two decimal 16-bit limbs, low limb first. The
constructor uses the geometric series for an all-255 prefix. Replay
starts from zero and checks both `upper * B` and `upper * B + 255` in
`i64` against their limbs and the `u32` bounds. The actual extrema are
attained by all-zero and all-255 inputs. The rule does not assert a
unique decoding of arbitrary byte arguments in a radix below 256.

### Mapped fold

The source takes `slice<u8> a, usize i` and the sole contract
`#requires(i <= a.len && a.len - i >= n)`. It returns the direct fold
of calls to the same plain byte conversion on `a[i]`, `a[i+1]`, up to
`a[i+n-1]` in that order. The first converted byte may be stored in one
local. The conversion and fold must each qualify for their own rule.

The bound bundle replays the map and fold before the caller's `n+18`
rows named `win`. Only verified child tables, bindings and coefficients
can serve as premises. The first row witnesses a legal entry at length
`n`, offset 0. The next `n` rows tie each displacement `j` to its
weight and the nonnegative slack `n-j-1`. Short-circuit order protects
the subtraction. For every admitted length `L` and offset `I`,

```text
L - (I+j) - 1 = (L-I-n) + (n-j-1) >= 0
```

so the sum fits `usize` and each read is within the slice.

Sixteen rows give the first inputs attaining the minimum and maximum
in consecutive groups of 16 mapped bytes. Replay checks all 256
values against the independently replayed map. The last row states both
result bounds. The constructor scales the mapped extrema by the sum of
the weights. Replay checks the endpoints using the multiply-add steps.
All weights are positive, and a window repeating an extremal input
attains each endpoint.

The 8 KiB artifact limit applies to the complete bundle. A cache hit
still requires replay. Editing either definition invalidates dependent
evidence and allows the other unchanged lemma to be reused. The
[regression suite](../tools/test_fold_certificate.py) checks all 32
permutations across the supported arities, the four standard helpers
in the interpreter and both native optimization levels, forged bounds,
stale imports, exact pins and failed live publication.
