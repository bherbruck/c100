# Reading a WebSocket frame header

[std.ws](../std/ws.c100) parses the header of a single
[RFC 6455 frame](https://www.rfc-editor.org/rfc/rfc6455#section-5.2)
without extensions. It borrows the input, allocates nothing and performs
no I/O. The caller supplies the frame's starting byte offset.

```c
module framing;
import std.ws;

// Ok(false) means the header is complete but some payload bytes are missing.
#pure #terminates
Result<bool, ws.FrameError> complete(slice<u8> bytes, usize offset) {
    ws.Header h = ws.parse_header(bytes, offset)?;
    usize payload = h.payload_offset;
    if (payload > bytes.len) { return Err(ws.FrameError.InvalidOffset); }
    return Ok(h.payload_length <= cast<u64>(bytes.len - payload));
}
```

Call `ws.parse_header(bytes, offset)` to obtain a
`Result<ws.Header, ws.FrameError>`. A successful parse requires only the
header, including all four masking bytes when present. The parser examines
at most 14 bytes. Extra bytes may belong to the payload or later frames.
The [example](../examples/ws.c100) retries after receiving the last byte of
a masking key.

## Reading the result

| Field | Type | Meaning |
| --- | --- | --- |
| `fin` | `bool` | The FIN bit, set on the last fragment of a message and all control frames. |
| `opcode` | `ws.Opcode` | `Continuation` (0), `Text` (1), `Binary` (2), `Close` (8), `Ping` (9) or `Pong` (10). |
| `payload_length` | `u64` | Advertised payload size in bytes, excluding the masking key. |
| `mask_offset` | `Option<usize>` | `None` for an unmasked frame. `Some(i)` locates the four-byte key at `[i, i + 4)`. |
| `payload_offset` | `usize` | Position just past the header. It may equal the input length. |

Both offsets are relative to the beginning of the supplied slice. For
example, the six header bytes `81 85 37 FA 21 3D` in hexadecimal describe a
final masked text frame carrying five payload bytes. With a starting offset
of zero, the mask starts at 2 and the payload at 6. With one prefix byte
and a starting offset of 1, those positions become 3 and 7.

Check the advertised length against an application limit before allocating
or buffering a payload. To check availability, compare the length with
the number of remaining bytes as in the example above. This avoids adding
a potentially large length to an offset before checking the range.

## Error handling

The two fixed bytes must be present first. Checks then proceed in wire
order through the flags and opcode, control-frame rules, extended length
and optional key. Extended lengths use network byte order.

| `ws.FrameError` | Cause |
| --- | --- |
| `InvalidOffset` | The offset exceeds the slice length. |
| `Truncated` | The fixed header, extended length or masking key is incomplete. An offset exactly at the end also returns this error. |
| `ReservedBits` | Any of RSV1, RSV2 or RSV3 is set. |
| `ReservedOpcode` | The low four bits select an undefined opcode. |
| `FragmentedControl` | A control frame has FIN clear. |
| `ControlTooLarge` | A control frame uses length tag 126 or 127. |
| `InvalidCloseLength` | A Close payload claims one byte. A status code requires two. |
| `NonCanonicalLength` | A 16-bit length is below 126 or a 64-bit length is below 65,536. |
| `LengthHighBit` | The 64-bit length has its highest bit set. The largest allowed length is 2⁶³ − 1. |

Retry `Truncated` at the same frame offset after receiving more bytes.
If the transport has ended, the frame header is incomplete.

## Scope and verification

The parser accepts both mask settings. A server receiving client frames
must require a mask, and a client receiving server frames must reject one.
The caller enforces these direction rules. The parser does not apply the
key, interpret payload bytes, validate text or close codes, negotiate
extensions, track continuation sequences or implement the opening handshake.

```sh
build/c100 prove std/ws.c100 --strict
build/c100 prove examples/ws.c100 --strict
build/c100 run examples/ws.c100
python3 tools/test_ws.py build/c100
```

Strict proofs check arithmetic, bounds, preconditions and termination.
The [differential tests](../tools/test_ws.py) compare field values and
errors against an independent Python decoder. They exercise the interpreter,
hosted binaries and freestanding objects. The freestanding checks include
all combinations of the first two bytes at both optimization levels.
