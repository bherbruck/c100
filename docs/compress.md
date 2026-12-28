# Bounded gzip decoding

[std.compress](../std/compress.c100) reads one complete gzip member from a
shared byte slice and expands it into a caller-owned mutable slice. It
supports the format produced by [the C100 gzip writer](gzip.md), including
overlapping matches and the full 32 KiB history window. The decoder also
accepts a single stored block.

```c
module reader;
import std.compress;

#noalloc #noblock #terminates
Result<usize, compress.GzipError> unpack(slice<u8> member, slice_mut<u8> buffer) {
    return compress.gunzip(member, buffer);
}
```

The [runnable example](../examples/compress.c100) checks a member containing
the digits `123456789` and verifies their CRC-32.

## Using the result

`gunzip(bytes, out)` returns `Ok(n)` only after checking both the decoded byte
count and the CRC against the eight-byte gzip trailer. Use the first `n`
bytes of `out`. There is no terminator. Empty output can succeed with a
zero-length destination. The decoder never writes past the supplied
slice, and success preserves the unused tail.

**Discard the output on every error.** The destination doubles as history
and may already contain a decoded prefix when a later error is detected.
For example, a checksum mismatch can occur after the entire body has been
written. A caller needing atomic publication can decode into a private
buffer and publish only on success.

Pass a destination sized by your own resource policy. In particular,
the trailer size is untrusted. A match that exceeds the remaining
destination space fails before copying that match. To retry with more
space, pass the entire member again.

`compress.crc32(bytes)` is also available independently. It returns the
`u32` reflected CRC-32 used in gzip, with polynomial `0xedb88320` and
initial and final XOR `0xffffffff`. The check value for the nine ASCII
digits above is `0xcbf43926`. CRC-32 detects accidental corruption and
provides no authentication.

## Accepted profile

The wire format follows [RFC 1952](https://www.rfc-editor.org/rfc/rfc1952)
and the fixed-code and stored block formats in
[RFC 1951](https://www.rfc-editor.org/rfc/rfc1951). This is a strict subset.

- One gzip member with magic bytes `1f 8b`, compression method 8 and flags
  0 or 1. FTEXT has no effect on output. MTIME, XFL and OS are opaque.
  Extra fields, file names, comments and header CRCs are unsupported.
- Exactly one final DEFLATE block. Stored blocks require a correct LEN/NLEN
  complement. Fixed Huffman blocks accept byte literals, an end marker,
  lengths 3 through 258 and distances 1 through 32,768. Length 258 must
  use symbol 285. A reference cannot reach before the first output byte.
  Overlap expands forward, including distance one.
- Alignment bits must be zero, both after a stored block header and after
  a fixed block's end marker. The trailer must immediately follow the
  aligned block. Concatenated members and trailing bytes are rejected.
- The decoder accepts at most 301,989,908 input bytes, enough for a 256 MiB
  input encoded by the C100 writer using nine bits per byte plus framing.
  The decoded size is capped at 268,435,456 bytes (256 MiB), or the
  destination length if smaller.

Dynamic Huffman tables, multiple blocks, arbitrary gzip files, raw
DEFLATE and zlib wrappers are outside the profile. The module provides
no streaming I/O or decompression service. All code runs synchronously
in the portable core profile, without a heap or foreign calls. A call
takes work linear in the compressed bytes inspected plus bytes produced.
The CRC uses two fixed 256-entry tables. No separate history allocation
is required. The caller still supplies ordinary runtime scratch space for
[freestanding execution](freestanding.md).

## Typed errors

| `compress.GzipError` | Condition |
| --- | --- |
| `Truncated` | A required header byte, bit window, stored payload or trailer is incomplete |
| `InvalidHeader` | Bad magic or reserved flag bits |
| `UnsupportedMethod` | Compression method other than DEFLATE |
| `UnsupportedFlags` | At least one optional header field is present |
| `UnsupportedBlock` | Non-final block or dynamic Huffman coding |
| `InvalidBlock` | Reserved block type |
| `InvalidPadding` | Nonzero alignment bits |
| `InvalidLength` | Bad stored length complement, reserved length code or noncanonical length 258 |
| `InvalidDistance` | Reserved distance code or reference outside available history |
| `InputLimit`, `OutputLimit` | Encoded or decoded size exceeds the corresponding fixed limit |
| `OutputTooSmall` | Caller-provided destination has insufficient space |
| `SizeMismatch` | Trailer ISIZE differs from the decoded size |
| `ChecksumMismatch` | Trailer CRC differs from the decoded CRC |
| `TrailingData` | Bytes remain after the first member |

The reader reports the first error encountered during decoding. An early
output limit may take precedence over a later malformed code. The trailer
is checked for exact extent, size and CRC in that order.

## Verification

```sh
build/c100 prove std/compress.c100 --strict
build/c100 run examples/compress.c100
python3 tools/test_compress.py build/c100
```

Strict proofs cover arithmetic, bounds and termination. The
[differential suite](../tools/test_compress.py) compares decoded bytes
and checksums against Python gzip and zlib, including members produced
by `tools/gzip.c100`. It checks guard bytes, error handling and truncation
in addition to successful round trips. The interpreter, linked native
executables and freestanding objects exercise the API. Both optimization
levels cover all match lengths. A separate freestanding O0 harness
exercises all 30 distance codes up to the 32 KiB boundary. Its large
output array uses an explicit initializer that is costly to optimize.
