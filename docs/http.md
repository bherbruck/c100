# Reading HTTP/1.1 lines and chunked bodies

[std.http](../std/http.c100) checks request lines, status lines, header fields and
[chunked bodies](#chunked-transfer-coding). The readers are pure, terminating
functions over a caller-owned byte slice. The optional decoder writes into a
caller-supplied destination. All functions work without allocation, I/O or
retained references. The [line example](../examples/http.c100) checks a
request, retries a split header and reads a response.

```c
module head;
import std.http;

// Return the first offset past the empty line that ends the header section.
#pure #terminates
Result<usize, http.HttpError> request_head_end(slice<u8> bytes, bool final) {
    http.RequestLine line = http.read_request(bytes, 0, final)?;
    http.HeaderBlock block = http.read_headers(bytes, line.next, final)?;
    return Ok(block.next);
}
```

## Cursor and input contract

Each line reader takes `(slice<u8> bytes, usize offset, bool final)` and returns `Result<T, http.HttpError>`. Start at the first byte of a line. All positions are byte offsets relative to the slice supplied to that call. The ranges are half-open. For instance, `view(bytes, line.target_start, line.target_end)` borrows the original request target, including its query and any percent escapes.

| Reader | Success type | Returned data |
| --- | --- | --- |
| `read_request` | `RequestLine` | `method_start`, `method_end`, `target_start`, `target_end`, `next` |
| `read_status` | `StatusLine` | `code` as `u16`, `reason_start`, `reason_end`, `next` |
| `read_header` | `Header` | `name_start`, `name_end`, `value_start`, `value_end`, `next`, `done` |
| `read_headers` | `HeaderBlock` | `count` and `next` |

Each successful call advances `next` past the terminating CRLF. For the start line, this is where the first header begins. Call `read_header` repeatedly with the last `next` to iterate. An empty line returns `done = true` with both ranges empty at the supplied offset. Stop there. An ordinary field with an empty value still has `done = false`. Alternatively, `read_headers` checks the entire section, counts each field separately and consumes the empty line. Later bytes are untouched.

A complete CRLF commits a line even when `final` is false. The reader finds the line boundary before it checks content. A missing boundary, including a trailing CR, gives `NeedMore` if more input can arrive and `Truncated` if `final` is true. A bare LF or CR followed by a non-LF byte is always invalid. For `read_headers`, a final field line alone is insufficient. The terminating empty line is required.

On `NeedMore`, retain bytes from the original offset, append input and retry. If compacting the buffer, adjust the offset and discard old views first. Each operation scans at most a constant number of passes over the supplied lines. Repeatedly retrying the same long prefix one byte at a time can take quadratic time. Set application-specific limits on retained bytes, line lengths and field counts.

## Accepted syntax

The profile follows the HTTP/1.1 line grammar of [RFC 9112](https://www.rfc-editor.org/rfc/rfc9112.html) and the token, field and status rules of [RFC 9110](https://www.rfc-editor.org/rfc/rfc9110.html).

- A request line contains a nonempty ASCII token method, one space, a request target, one space and exactly `HTTP/1.1`. There is no leading or trailing whitespace. Extension methods are allowed. Method spelling is case-sensitive.
- The supported target is origin-form, beginning with `/`. Path segments contain URI `pchar` bytes. A literal `?` begins the optional query, which can also contain slashes and additional question marks. Each `%` requires two hexadecimal digits. Raw fragments, spaces, controls and non-ASCII target bytes are rejected. `OPTIONS *` is the only supported asterisk form. Absolute-form, authority-form and `CONNECT` are unsupported. The parser neither decodes escapes nor normalizes paths.
- A status line begins with exactly `HTTP/1.1`, one space, a three-digit code in 100–599, and one more space. This space is mandatory even for an empty reason phrase. The phrase range preserves all bytes after it.
- A field has a nonempty ASCII token name immediately followed by a colon. The value range excludes leading and trailing spaces and horizontal tabs. Internal whitespace and any additional colons are preserved. All-whitespace values give an empty range at the line's CR. Field names retain their original case. HTTP name comparisons are case-insensitive.
- Field values and reason phrases permit horizontal tab, space, visible ASCII and opaque bytes 128–255. No UTF-8 interpretation is applied. Other controls and DEL are rejected. A header line beginning with a space or tab is rejected as obsolete folding.

## Errors and limits

| `http.HttpError` | Meaning |
| --- | --- |
| `InvalidOffset` | The initial offset exceeds the slice length. |
| `NeedMore`, `Truncated` | The required CRLF or terminating empty line has not arrived. |
| `InvalidLineEnd` | A bare LF or a CR followed by a byte other than LF. |
| `InvalidMethod` | A missing, empty or invalid method token or missing first space. |
| `InvalidTarget` | A missing, empty or malformed supported request target. |
| `UnsupportedTarget` | A `CONNECT` request or target beginning with neither `/` nor `*`. |
| `InvalidVersion`, `UnsupportedVersion` | A malformed HTTP version or a recognized version other than 1.1. |
| `InvalidStatus`, `InvalidReason` | Invalid status digits or spacing, or an invalid phrase byte. |
| `InvalidHeaderName`, `InvalidHeaderValue` | A missing colon, invalid name or invalid field value byte. |
| `ObsoleteFold` | A field line begins with horizontal whitespace. |

**The four line readers establish line syntax only.** The caller handles
required fields such as Host, field-specific semantics and the rules for
whether a message has a body. Never use the returned header boundary alone
to split a sequence of HTTP messages.

## Chunked transfer coding

Use the [chunked example](../examples/chunked.c100) for a two-chunk body
that decodes to `Wikipedia`. This bounded profile implements the chunked
coding of [RFC 9112 §7.1](https://www.rfc-editor.org/rfc/rfc9112.html#section-7.1)
with an empty trailer section.

### Establish framing first

1. Determine whether the method, status and connection context permit a
   chunked body. Responses to HEAD and responses with a 1xx, 204 or 304
   status have no message body. A successful CONNECT establishes a tunnel.
2. Call `http.read_chunked_headers(bytes, offset, final)` at the **first**
   field of a message expected to use this coding. It checks the entire
   field section through the empty line and returns `HeaderBlock` with
   `count` and `next`. Its 16,384-byte limit includes every CRLF, including
   the final empty line. It requires exactly one `Transfer-Encoding` field
   whose trimmed value is exactly `chunked`. Name and coding comparisons
   ignore ASCII case. Any `Content-Length`, duplicate transfer encoding,
   coding list, parameter or other transfer coding causes rejection.
3. Pass `block.next` as the body offset. The body functions only inspect
   bytes from that offset forward. They cannot check preceding headers.
   Reject a framing error without trying another interpretation or
   scanning for a later apparent message boundary. Discard the affected
   connection if its framing is uncertain.

This API does not implement the full message-length decision procedure,
proxy forwarding, connection management, content decompression or transport.
Use the header check only when this strict coding is expected. In
particular, an error never gives permission to fall back to Content-Length.

### Validate, walk or copy

Construct `http.ChunkLimits{max_bytes: 8192, max_chunks: 64}` with appropriate
limits for your application. `max_bytes` counts decoded payload bytes and
`max_chunks` counts nonempty chunks. Both can be zero for an empty body.
Every call returns `Result<T, http.HttpError>` with offsets into `bytes`.

| Function | Success result |
| --- | --- |
| `read_chunked(bytes, offset, final, limits)` | `ChunkBody` with total decoded `size`, nonempty chunk `count` and `next` just past the final blank line |
| `read_chunk(bytes, offset, final, limits)` | `Chunk` with payload range `[start, end)`, next cursor `next` and terminal flag `done` |
| `decode_chunked(bytes, offset, final, limits, out)` | The same `ChunkBody` as `read_chunked`, after copying the payloads into a `slice_mut<u8>` |

To walk a body without copying it, begin with the full budgets. After each
nonterminal `read_chunk`, borrow `view(bytes, part.start, part.end)`,
subtract its length from the remaining byte budget, subtract one from
the chunk budget and continue at `part.next`. Pass those **remaining**
limits each time. The terminal chunk has an empty range at the start of
the blank line and uses neither budget. Stop at `done`. Bytes after the
body are left untouched. A successful single chunk says nothing about
later chunks. Use `read_chunked` before acting on any part of a body that
must be valid as a whole.

Each size line permits up to 1,024 bytes before its CRLF. It begins with
one or more hexadecimal digits, with either case and optional leading
zeroes. No sign, `0x` prefix or leading whitespace is allowed. Optional
semicolon-separated extensions must have token names. Values after `=`
must be tokens or HTTP quoted strings, including valid quoted-pairs.
Spaces and tabs may surround the semicolon and equals sign. Dangling
whitespace is invalid. The reader checks and discards extensions. Exactly
the declared number of arbitrary payload octets precede the next CRLF.
A zero size ends the data, including when the size is spelled `000` or
has extensions. An empty CRLF line must immediately follow that size line.
The reader rejects all nonempty trailers, even ordinary metadata fields.

The whole-body readers check cumulative limits as soon as each size line
is complete. They do not wait for an over-budget payload. Decoding first
validates the full body and then checks destination capacity. An error
leaves every destination byte unchanged. Success changes only the first
`size` bytes, adding no terminator. A second pass copies the bytes. Work
is linear in the input inspected and decoded output, with constant extra
storage.

### Partial input and errors

For an incomplete size line, payload, CRLF or final empty line,
`final = false` gives `NeedMore` and `final = true` gives `Truncated`. A complete
body succeeds with either flag. Bare LF and CR followed by a non-LF byte
are invalid at framing boundaries. CR and LF inside the payload remain
ordinary data.

To retry, keep the unconsumed prefix, append bytes and repeat the same
call with the same budgets. To cancel while awaiting more bytes, discard
the partial input and cursor. No hidden state needs resetting and the
destination can be reused immediately for an independent message. Already
consumed wire bytes cannot be restored. These calls are synchronous and
do not poll a task cancellation flag. Use bounded single-chunk calls to
check for cancellation between chunks.

The header and body functions use the applicable line errors above and
the following additional `http.HttpError` values. Callers matching the
enum exhaustively must account for these additions.

| Error | Meaning |
| --- | --- |
| `HeaderLimit` | No complete field section fits in the 16,384-byte budget. |
| `InvalidTransferEncoding` | Missing, repeated or unsupported transfer coding. |
| `ConflictingLength` | A Content-Length field was encountered in the chunked header check. |
| `ChunkLineTooLong` | More than 1,024 content bytes in a size line. |
| `InvalidChunkSize` | Missing hexadecimal digits or an invalid character after the digits. |
| `InvalidChunkExtension` | Bad extension syntax, including trailing whitespace or an unterminated quoted value. |
| `BodyTooLarge` | Size or boundary overflows `usize`, or the declared payload exceeds the remaining byte budget. |
| `TooManyChunks` | A nonempty chunk would exceed the remaining count. |
| `UnsupportedTrailer` | A nonempty trailer section follows the zero-size line. |
| `OutputTooSmall` | The validated body exceeds destination capacity. |

## Verification

```sh
build/c100 prove std/http.c100 --strict
build/c100 prove examples/http.c100 --strict
build/c100 run examples/http.c100
python3 tools/test_http.py build/c100
build/c100 prove examples/chunked.c100 --strict
build/c100 run examples/chunked.c100
python3 tools/test_chunked.py build/c100
```

The strict checks cover arithmetic, indexing, loop invariants and termination. The [differential suite](../tools/test_http.py) tests syntax and returned spans against a separate Python byte-regex implementation. It exercises fixed and randomized inputs using the interpreter, linked native executables and freestanding objects at both optimization levels. Freestanding tests also cover all three-digit status codes, every possible byte in six grammar positions, and every chunk split of representative lines and a header section.

The [chunked suite](../tools/test_chunked.py) compares framing and decoded
bytes with a separate Python implementation using byte regexes and
arbitrary-precision sizes. It covers ambiguous headers, binary payloads,
split boundaries, abandoned reads, limits, extension syntax and unchanged
output on failure. The strict proofs cover program safety and termination.
Protocol behavior is checked by tests.
