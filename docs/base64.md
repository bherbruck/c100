# Base64 on borrowed bytes

[std.base64](../std/base64.c100) converts arbitrary bytes to and from the
standard alphabet in [RFC 4648 section 4](https://www.rfc-editor.org/rfc/rfc4648.html#section-4).
It accepts one complete input slice, requires canonical padding and writes
into a caller-owned mutable slice. The four functions allocate nothing and
perform no I/O.

| Call | Success value |
| --- | --- |
| `base64.encoded_length(length)` | Number of ASCII bytes needed for `length` input bytes, including padding |
| `base64.decoded_length(text)` | Number of original bytes after validating the complete Base64 spelling |
| `base64.encode(bytes, out)` | Number of Base64 bytes written |
| `base64.decode(text, out)` | Number of original bytes written |

Each function returns `Result<usize, base64.Base64Error>`. Pass a `usize`
to `encoded_length`, a `slice<u8>` for each input buffer and a disjoint
`slice_mut<u8>` for `out`. Empty input succeeds with length zero. The
converters leave the unused suffix alone and add no terminator. On error
the entire destination is unchanged. The [complete example](../examples/base64.c100)
checks both length calculations, a round trip and a rejected spelling.

```c
module example;
import std.base64;

#noalloc #noblock #terminates
i32 main() {
    // Zm8= decodes to the two bytes of fo.
    u8[4] text = [90, 109, 56, 61];
    u8[2] out = [0, 0];
    match (base64.decode(view(text, 0, 4), view_mut(out, 0, 2))) {
        Ok(n) => { if (n != 2 || out[0] != 102 || out[1] != 111) { return 1; } }
        Err(code) => { return 2; }
    }
    return 0;
}
```

## Canonical spelling

Three input bytes produce four symbols. The alphabet is `A–Z`, `a–z`,
`0–9`, `+` and `/`. A final one-byte group uses two symbols followed by
`==`. A final two-byte group uses three symbols followed by `=`. Unused
bits in the last symbol must be zero. For example, `Zg==` represents
the byte 102. The decoder rejects `Zh==` because its second symbol sets an
unused bit. The decoder also rejects embedded whitespace, line breaks,
URL-safe substitutions and omitted padding.

| `Base64Error` | Condition |
| --- | --- |
| `LengthOverflow` | The encoded size would exceed `usize`. The current target uses 64-bit sizes. |
| `InvalidLength` | The number of encoded bytes is not divisible by four. |
| `InvalidByte` | A nonalphabet byte appears where a Base64 symbol is required. |
| `InvalidPadding` | An equals sign appears in a forbidden position or before the final group. |
| `NonCanonical` | At least one unused bit is set in the final group. |
| `OutputTooSmall` | A valid conversion would exceed the destination slice. |

The decoder checks length first, validates each four-symbol group in
order and then checks capacity. This lets callers distinguish a malformed
suffix from a short output buffer. Validation and conversion take linear
time with constant working storage. Neither operation performs character-set
conversion on the original bytes.

## Verification

```sh
build/c100 prove std/base64.c100 --strict
build/c100 prove examples/base64.c100 --strict
build/c100 run examples/base64.c100
python3 tools/test_base64.py build/c100
```

The verifier checks arithmetic, casts, bounds, helper preconditions and
termination. The [differential suite](../tools/test_base64.py) compares
the output with Python's Base64 library and re-encodes decoded data to
check canonicality. Tests include RFC vectors, all one- and two-byte inputs,
every byte in each encoded position, invalid suffixes, guarded destinations
and sizes near the `usize` limit. They exercise the interpreter, hosted
executables and freestanding objects at both optimization levels.
