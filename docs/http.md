# Reading HTTP/1.1 lines from borrowed bytes

[std.http](../std/http.c100) checks request lines, status lines and header field syntax. The four readers are pure, terminating functions over a caller-owned byte slice. They allocate nothing, perform no I/O and keep no pointers into the input. The [example](../examples/http.c100) checks a request, retries a split header and reads a response.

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

Every reader takes `(slice<u8> bytes, usize offset, bool final)` and returns `Result<T, http.HttpError>`. Start at the first byte of a line. All positions are byte offsets relative to the slice supplied to that call. The ranges are half-open. For instance, `view(bytes, line.target_start, line.target_end)` borrows the original request target, including its query and any percent escapes.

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

**A successful parse establishes line syntax only.** The caller is responsible for required fields such as Host, duplicate-field rules and field-specific semantics. The module does not decide whether a body exists, where a message ends or whether a connection can be reused. In particular, it does not reconcile Content-Length and Transfer-Encoding, decode chunks, process trailers or implement a transport. Never use the returned header boundary alone to split a sequence of HTTP messages.

## Verification

```sh
build/c100 prove std/http.c100 --strict
build/c100 prove examples/http.c100 --strict
build/c100 run examples/http.c100
python3 tools/test_http.py build/c100
```

The strict checks cover arithmetic, indexing, loop invariants and termination. The [differential suite](../tools/test_http.py) tests syntax and returned spans against a separate Python byte-regex implementation. It exercises fixed and randomized inputs using the interpreter, linked native executables and freestanding objects at both optimization levels. Freestanding tests also cover all three-digit status codes, every possible byte in six grammar positions, and every chunk split of representative lines and a header section.
