# Percent encoding and decoding

[std.url](../std/url.c100) converts individual URI components between raw
bytes and [RFC 3986 percent escapes](https://www.rfc-editor.org/rfc/rfc3986#section-2.1).
Both operations work on caller-owned buffers without allocation or I/O.

```c
module segment;
import std.url;

#terminates
i32 main() {
    // The percent escape in "a%2Fb" represents a slash inside one segment.
    u8[5] raw = [97, 37, 50, 70, 98];
    u8[3] out = [0, 0, 0];
    match (url.percent_decode(view(raw, 0, raw.len), view_mut(out, 0, out.len))) {
        Ok(n) => { if (n != 3 || out[1] != 47) { return 1; } }
        Err(code) => { return 2; }
    }
    return 0;
}
```

## Buffer contract

Both functions take `(slice<u8> input, slice_mut<u8> output)` and return
`Result<usize, url.UrlError>`. Use distinct backing buffers. A shared input
and an exclusive destination cannot borrow the same array. Pass a subview
to place the result at a particular byte offset.

`Ok(n)` reports the length of the written prefix. The remaining destination
bytes stay unchanged. No terminator is appended. Zero input bytes require
zero output bytes. Both functions check the input and capacity before
writing. Any error leaves the entire destination unchanged.

- `percent_encode` keeps ASCII letters, digits, hyphen, period, underscore
  and tilde. Every other byte becomes a percent sign and two uppercase
  hexadecimal digits. Output can grow to three times the input length.
  The implementation checks remaining capacity before each expansion.
- `percent_decode` replaces each percent escape with its byte value,
  accepting either case for hexadecimal letters. Every other byte passes
  through, including a literal plus sign. Output fits in a buffer as long
  as the input. Decoding happens once, so `%252F` gives `%2F`.

| Raw bytes | Encoded bytes |
| --- | --- |
| `a/b` | `a%2Fb` |
| `a+b c` | `a%2Bb%20c` |
| `?x=1&y=2` | `%3Fx%3D1%26y%3D2` |
| Bytes 0 and 255 | `%00%FF` |

## Errors

| `url.UrlError` | Cause |
| --- | --- |
| `OutputTooSmall` | The complete result would exceed the supplied output view. |
| `TruncatedEscape` | A percent sign has fewer than two following bytes. |
| `InvalidEscape` | Two following bytes exist and at least one is outside `0-9`, `A-F` or `a-f`. |

Decoding reports the first malformed escape before checking output capacity.
For example, `%G` is truncated and `%G0` is invalid. Encoding accepts all
byte sequences and can return only `OutputTooSmall`.

## HTTP and text handling

Split the raw request target into components **before decoding**. An
encoded slash or question mark may be data within a component. The
[HTTP example](../examples/url.c100) takes one segment from the target
span returned by [std.http](http.md), decodes it and encodes it again.
A literal `+` survives decoding and becomes `%2B` when encoded.

The functions operate on bytes. They do not parse whole URLs, normalize
paths, validate hostnames or implement HTML form encoding. Decoding may
produce NUL, arbitrary binary data or invalid UTF-8. Use
`std.utf8.validate` when text is required and apply any application-specific
path or resource policy before using the result.

## Verification

```sh
build/c100 prove std/url.c100 --strict
build/c100 prove examples/url.c100 --strict
build/c100 run examples/url.c100
python3 tools/test_url.py build/c100
```

Strict proofs cover arithmetic, indexing, loop invariants and termination.
The [differential tests](../tools/test_url.py) use Python's byte-oriented
`urllib.parse` functions and a separate strict escape check. They compare
written bytes and lengths and check that errors preserve the destination.
The interpreter and hosted binaries run fixed and randomized examples.
Freestanding tests additionally cover every byte and all 65,536 pairs
following a percent sign, at both optimization levels.
