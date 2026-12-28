# Reading JSON and encoding UTF-8 strings

Import [std.json](../std/json.c100) to scan a UTF-8 byte slice without allocation or I/O. The [example](../examples/json_tokens.c100) counts tokens, checks the exact span of a decimal number and handles a truncated exponent.

```c
module example;
import std.json;

#pure #terminates
Result<bool, json.JsonError> starts_array(slice<u8> bytes) {
    json.Token first = json.next(bytes, 0)?;
    return Ok(first.kind == json.Kind.ArrayStart);
}
```

## Checking a whole document

`json.validate(bytes)` checks exactly one value with optional surrounding
JSON whitespace. Its result is `Result<json.Kind, json.JsonError>`. On
success the kind is the first token of the root value, such as
`Kind.ObjectStart` for an object or `Kind.Number` for a number. The
validator checks key and separator placement, matching delimiters and
complete values without building an object tree. Duplicate names are
allowed. Numbers retain their original spelling.

A fixed stack supports 64 nested arrays or objects. Another opening
delimiter returns `DepthLimit`. A misplaced token, trailing comma,
mismatched closing delimiter or extra root value gives `UnexpectedToken`.
An empty or unfinished document gives `UnexpectedEnd`. Lexical errors
propagate from the tokenizer. The [document tests](../tools/test_json_document.py)
exercise all sequences of up to four representative tokens, valid and
mutated documents, Unicode and nesting limits.

## Looking up a value with JSON Pointer

`json.pointer(bytes, path)` resolves a plain [RFC 6901](https://www.rfc-editor.org/rfc/rfc6901)
pointer against one complete JSON document. Both inputs are `slice<u8>`.
The result is `Result<json.Token, json.JsonError>`. On success, `kind`
identifies the first token and `[start, end)` covers the **whole value**,
including any quotes or container delimiters. Leading and trailing
whitespace are excluded. Use `view(bytes, value.start, value.end)` for
the original spelling, or pass `value.start` to `decode_string`, `member`
or `element` on the original slice. A lookup of a member selects its value.
Use `member` when you also need the range of the key.

For the document `{"a/b":[{"m~n":"ok"}],"":"empty"}` the following
pointers select these values.

| Pointer | Selected JSON |
| --- | --- |
| Empty path | The entire object |
| `/` | `"empty"` |
| `/a~1b` | `[{"m~n":"ok"}]` |
| `/a~1b/0` | `{"m~n":"ok"}` |
| `/a~1b/0/m~0n` | `"ok"` |

Supply the pointer's actual UTF-8 bytes. If the pointer comes from a JSON
string, decode it first. URI fragments such as `#/foo` are outside this
API. A percent sign is literal. A slash begins each segment, including
an empty one. Within a segment, `~1` represents a slash and `~0` a tilde.
Decode once, so `~01` represents the two characters `~1`. Object names
are compared after decoding both the key's JSON escapes and the pointer
escapes. Comparison preserves case, embedded zero bytes and Unicode
normalization forms. For example, `"\u00e9"` matches `/é` and the
decomposed sequence `e` followed by U+0301 is distinct.

The entire document is validated first using the same rules and errors as
`validate`, including its 64-level depth limit. The entire pointer syntax
is then checked before resolving segments in order.

| `json.JsonError` | Condition |
| --- | --- |
| `InvalidPointer` | The pointer is invalid UTF-8, a nonempty path lacks a leading slash, or a tilde is followed by anything except `0` or `1`, including end of input |
| `InvalidArrayIndex` | An array segment is empty or has invalid index syntax. Indices use ASCII decimal digits with no leading zeros except for `0` itself |
| `PointerNotFound` | An object key is absent, an array index is out of range, or `-` refers to the nonexistent position past the end of an array |
| `AmbiguousMember` | Two or more keys in the selected object decode to the requested name. Duplicates of other names are allowed |
| `NotContainer` | A segment attempts to descend into a string, number, boolean or null |

A valid decimal index may exceed `usize`. Its lookup fails with
`PointerNotFound`. A later non-digit still gives `InvalidArrayIndex`.
Numeric spellings, empty names and `-` are ordinary keys in an object.

Lookup has no allocations or caller scratch buffers. It streams key
comparisons and uses the fixed validation stack. At each step it scans
the selected object for duplicate matches or advances through the array
to the requested index. A query can rescan nested content at each of the
64 levels. Use the iterators for many entries of the same container.

The [lookup example](../examples/json_pointer.c100) follows a pointer
through an array and decodes the selected string. Run
`python3 tools/test_json_pointer.py build/c100` for the RFC examples,
typed errors, Unicode names and exact byte ranges checked against Python.

## Iterating objects and arrays

A cursor is a byte offset into the original slice. To read an object, pass
the offset of its opening brace to `json.member(bytes, offset)`. For an
array, pass the opening bracket to `json.element(bytes, offset)`. Both skip
leading JSON whitespace. Use the previous result's `next` for each new
call. Stop when `done` is true.

| Returned field | Meaning |
| --- | --- |
| `kind` | The first token kind of the value, such as `Kind.ArrayStart` or `Kind.Number` |
| `start`, `end` | The complete value in `[start, end)`, including any nested contents and closing delimiter |
| `key_start`, `key_end` | The raw key in `[key_start, key_end)`, including its quotes and escapes, for `Member` only |
| `next` | The comma or closing delimiter after the current value |
| `done` | True only when the reader consumes the closing delimiter |

On the final call, `kind` is `Kind.End`, the ranges are empty at the closing
delimiter, and `next` is just past that delimiter. An empty container gives
this result on the first call. Pass `start` to a nested iterator to descend
into a value. Keep the parent's `next` to resume after it. Keys are returned
in source order, including duplicate keys.

Each call checks the current entry, including the syntax of its entire
value and the following separator. The comma stays at the cursor until the
next call so a trailing comma can be rejected. Earlier bytes and later
entries are outside that individual check. Use `validate` first to check
the whole document, including the root kind and global nesting limit.
An iterator reserves one of the 64 allowed container levels for the
object or array it is reading.

```c
module count;
import std.json;

#pure #terminates
Result<usize, json.JsonError> member_count(slice<u8> bytes) {
    json.Kind root = json.validate(bytes)?;
    if (root != json.Kind.ObjectStart) { return Err(json.JsonError.UnexpectedToken); }
    usize cursor = 0;
    usize count = 0;
    while (cursor < bytes.len)
        #invariant(count <= cursor && cursor <= bytes.len)
        #decreases(bytes.len - cursor)
    {
        json.Member entry = json.member(bytes, cursor)?;
        if (entry.done) { return Ok(count); }
        usize after = entry.next;
        if (after <= cursor || after > bytes.len) { return Err(json.JsonError.InvalidOffset); }
        cursor = after;
        count = count + 1;
    }
    return Err(json.JsonError.UnexpectedEnd);
}
```

## Encoding a UTF-8 string

`json.encoded_length(text)` accepts an unquoted `slice<u8>` and returns
the exact number of bytes needed for one JSON string, including both
quotes. `json.encode_string(text, out)` writes that string to a caller-owned
`slice_mut<u8>` and returns the same byte count. Both functions return
`Result<usize, json.JsonError>`. They use constant extra space and run in
linear time. The encoder performs its own preflight, so callers with a
sufficient buffer can skip the separate length call.

The encoder escapes the quote and backslash as `\"` and `\\`. It uses
`\b`, `\t`, `\n`, `\f` and `\r` for the five named control characters and
lowercase `\u00xx` escapes for every other byte below 32. It preserves
all other valid UTF-8 bytes, including `/` and non-ASCII characters.
For example, the three input bytes `61 00 62` produce `"a\u0000b"`,
ten bytes with the quotes. The output has no trailing terminator.
Embedding JSON in HTML requires separate handling for the HTML context.

Invalid UTF-8, including encoded surrogate code points, gives
`InvalidUtf8`. If the quoted size exceeds `usize`, the result is
`LengthOverflow`. Both checks precede the capacity check, which gives
`OutputTooSmall` if the string will not fit. Errors leave the destination
unchanged. Success preserves every byte past the written prefix.

The [round-trip example](../examples/json_encode.c100) sizes the buffer,
encodes a string with an embedded zero and an emoji, checks the resulting
document and decodes the written prefix. Run
`python3 tools/test_json_encode.py build/c100` to compare with Python's
`json.dumps` using `ensure_ascii=False`, check guard bytes and round-trip
the output through `decode_string`.

## Decoding a string into UTF-8

`json.decoded_length(bytes, offset)` returns the exact number of decoded
UTF-8 bytes. `json.decode_string(bytes, offset, out)` takes a caller-owned
`slice_mut<u8>` and returns the number of bytes written. Both return
`Result<usize, json.JsonError>` and consume one string at the requested
offset after optional whitespace. Pass `key_start` for an object name or
`start` for a string value.

The decoder copies valid raw UTF-8, interprets the short escapes and
combines each high-low surrogate pair into one scalar. For example,
`"\uD83D\uDE03"` requires four bytes, `F0 9F 98 83` in hexadecimal.
`"\u0000"` produces one zero byte. The decoder adds no terminator and
performs no normalization. The caller should use the returned length.

Malformed input gives the same lexical errors as `next`, including
`InvalidEscape`, `InvalidUtf8` and `InvalidSurrogate`. A non-string token
gives `UnexpectedToken` and missing input gives `UnexpectedEnd`. The full
token is checked before capacity, so a malformed escape takes priority
over `OutputTooSmall`. Errors leave the entire output unchanged. On success,
only the written prefix changes.

See the [nested member example](../examples/json_members.c100) for a key
spelled with a Unicode escape and a string inside its array value. Run
`python3 tools/test_json_members.py build/c100` to check spans, nesting,
Unicode decoding and guard bytes in the interpreter, hosted executables
and freestanding objects.

## Advancing the cursor

Call `json.next(bytes, offset)` with a byte offset into the supplied slice. It skips spaces, horizontal tabs, carriage returns and line feeds. It returns `Result<json.Token, json.JsonError>`. A successful token has a `kind` and two `usize` offsets. Its spelling occupies `[start, end)`, including both quotes for a string. The offsets are relative to this slice, even for a subview into another buffer.

Pass `token.end` to the next call. Each nonempty token advances the offset. Stop at `Kind.End`, whose offsets both equal `bytes.len`. This also handles an empty or whitespace-only input. To borrow the original spelling, use `view(bytes, token.start, token.end)` while the source remains live. The returned record stores offsets and does not retain a reference.

| `json.Kind` | Meaning |
| --- | --- |
| `ObjectStart`, `ObjectEnd`, `ArrayStart`, `ArrayEnd` | `{`, `}`, `[`, `]` |
| `Colon`, `Comma` | `:`, `,` |
| `True`, `False`, `Null` | Exactly `true`, `false`, `null` in lowercase |
| `Number` | Optional minus, integer, optional fraction and optional exponent |
| `String` | Quoted, checked UTF-8 with JSON escapes |
| `End` | No further bytes after whitespace |

An integer is zero or starts with a digit from 1 to 9. A decimal point requires at least one following digit. The exponent uses `e` or `E`, an optional sign and one or more digits. The tokenizer preserves the spelling, so a number can exceed the host integer or floating-point range. Numbers and literals must end at whitespace, punctuation or the end of the slice. For example, `01` and `truefalse` each produce an error.

Strings allow `\"`, `\\`, `\/`, `\b`, `\f`, `\n`, `\r`, `\t` and `\u` followed by four hexadecimal digits. The scanner accepts raw Unicode scalars via [std.utf8](../std/utf8.c100) and requires escaped UTF-16 surrogates to form a high-low pair. For example, `"\uD83D\uDE00"` is one valid string token. The original escapes remain in the span. The scanner performs no unescaping or normalization.

## Tokenizer errors

| `json.JsonError` | Condition |
| --- | --- |
| `InvalidOffset` | The supplied offset exceeds the slice length |
| `UnexpectedByte` | No token starts at this byte, including a leading BOM, a comment or a leading plus sign |
| `InvalidLiteral` | A malformed or incomplete lowercase literal, or a missing delimiter after one |
| `InvalidNumber` | A malformed number starting with minus or a digit, or a missing delimiter after it |
| `UnterminatedString` | The input ends between the quotes of a string |
| `UnescapedControl` | An unescaped byte below 32 occurs in a string |
| `InvalidEscape` | An escape is unknown, incomplete or contains an invalid hex digit |
| `InvalidSurrogate` | A high surrogate lacks its low partner or a low surrogate appears alone |
| `InvalidUtf8` | A raw non-ASCII sequence inside a string fails strict UTF-8 decoding |

## Scope and verification

`next` examines one token at the requested position. It does not inspect earlier bytes, enforce nesting, require exactly one value or check separator placement. For example, `[1,]` yields four tokens even though a trailing comma makes this an invalid JSON document. Use `validate` when a complete document is required.

Run `build/c100 prove std/json.c100 --strict --json` for checked arithmetic, access bounds and termination. These proofs do not establish conformance to the JSON grammar. `python3 tools/test_json.py` exercises lexical behavior through the interpreter, hosted native binaries and freestanding objects at both optimization levels. It checks subviews and offsets, exhausts all single UTF-16 code units, samples surrogate pairs and compares numeric spellings and UTF-8 strings with Python.
