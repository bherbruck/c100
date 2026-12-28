# UTF-8 byte offsets and LSP positions

[std.position](../std/position.c100) converts byte offsets in borrowed UTF-8
text to and from zero-based line and character positions. It follows the
[Language Server Protocol position convention](https://microsoft.github.io/language-server-protocol/specifications/lsp/3.17/specification/#position)
with UTF-16 selected. Each character coordinate counts UTF-16 code units
from the beginning of the line.

```c
module cursor;
import std.position;

#pure #terminates
Result<usize, position.PositionError> canonical(slice<u8> text, usize offset) {
    position.Position p = position.position_at(text, offset)?;
    return position.offset_at(text, p.line, p.character);
}
```

## Coordinates

| Call | Successful result |
| --- | --- |
| `position.position_at(text, offset)` | `Position` with `usize line` and `usize character` fields |
| `position.offset_at(text, line, character)` | A `usize` byte offset relative to the beginning of `text` |

Each function accepts `slice<u8>` and unsigned `usize` coordinates. A protocol
adapter should validate incoming JSON integers and the protocol's numeric
limits separately. The functions operate only on the supplied text and
do not maintain document versions.

- LF, CR and CRLF each end one line. A final line ending starts a new
  zero-length line. A zero-byte document has one line starting at byte 0.
- A byte position between CR and LF maps to the end of the preceding line.
  The reverse lookup returns the offset before CR. At other valid scalar
  boundaries a round trip preserves the original offset.
- A byte offset beyond the document and a line beyond the last line both
  clamp to the document end. A character past a line's content clamps to
  the line end, before its terminator. Clamping also applies to the largest
  `usize` value.
- Unicode scalars outside the basic multilingual plane count as two UTF-16
  code units. All others count as one, including combining marks, tabs, NUL,
  a leading U+FEFF and U+2028. Display widths and grapheme clusters do not
  affect coordinates. The module performs no Unicode normalization.

For example, in the [sample document](../examples/positions.c100) the first
line contains `A😀b` followed by CRLF. The emoji occupies four UTF-8 bytes
and two UTF-16 units.

| Byte offset | Line | Character | Meaning |
| ---: | ---: | ---: | --- |
| 0 | 0 | 0 | Before A |
| 1 | 0 | 1 | Before the emoji |
| 5 | 0 | 3 | Before b |
| 6 | 0 | 4 | Before CR |
| 7 | 0 | 4 | Inside CRLF |
| 8 | 1 | 0 | At the next line |

## Errors and cost

Both functions return `Result<T, position.PositionError>`. The module rejects
positions that would split a scalar to keep edit boundaries explicit.

| Error | Condition |
| --- | --- |
| `InvalidUtf8` | Any malformed or incomplete sequence in the document, including after the requested location. This takes precedence over all other outcomes. |
| `SplitScalar` | A requested byte offset falls inside a multibyte UTF-8 encoding, such as byte 2 in the example. |
| `SplitSurrogate` | A requested UTF-16 character falls between the units of a surrogate pair, such as line 0, character 2 above. |

Each lookup first validates the full document with `std.utf8`, then scans
from the start through the requested location. It takes linear time and
constant extra space with no heap or I/O. Repeated queries against a large
document may benefit from a separate line index. This module supplies
coordinate conversion only. The [LSP handler](editor.md) uses `offset_at`
for incoming queries. The adapter indexes output positions once per request.

## Verification

```sh
build/c100 prove std/position.c100 --strict
build/c100 prove examples/positions.c100 --strict
build/c100 run examples/positions.c100
python3 tools/test_position.py build/c100
```

Strict proofs establish safety, loop invariants and termination. The
[differential suite](../tools/test_position.py) uses Python's UTF-8 and
UTF-16LE encoders on prefixes of each line as a coordinate reference.
It checks the interpreter, hosted executables and freestanding objects.
The freestanding probes visit every byte offset and UTF-16 column in each
fixture, including invalid boundaries and positions beyond the document.
