# Reading CSV fields from borrowed bytes

`std.csv` reads one field at a time from a caller-owned buffer. A field
can contain commas, line breaks or escaped quotes. The parser allocates
nothing and works with arbitrary bytes. The caller chooses the encoding,
decides how to obtain more data and keeps the backing storage alive.

```c
module first_column;
import std.csv;

#pure #terminates
Result<bool, csv.CsvError> first_is_quoted(slice<u8> bytes, bool final) {
    csv.Field first = csv.read_field(bytes, 0, final)?;
    return Ok(first.quoted);
}
```

The [complete example](../examples/csv_fields.c100) parses two records
from a buffer that first ends halfway through a CRLF delimiter.

## Advancing through a stream

Call `csv.read_field(bytes, offset, final)` with the byte position of the
first character of the expected field. Initially this is zero. The caller
sets `final` when no more input can arrive. The result is
`Result<csv.Field, csv.CsvError>`.

On success, `view(bytes, field.start, field.end)` borrows the field's
half-open byte range. The range excludes the delimiter and any surrounding
quotes. If `field.quoted` is true, each pair of quotes inside the range
represents one literal quote. For example, the bytes `"a,""b"` have
`start = 1` and `end = 6` when read at offset zero. The view contains
`a,""b`, which decodes to `a,"b`.

| `field.separator` | What to do with `field.next` |
| --- | --- |
| `csv.Separator.Comma` | Read another field at this offset, even at the end of the buffer. |
| `csv.Separator.Record` | Finish the row. Start another row here if more bytes are available. Otherwise wait for input or stop at EOF. |
| `csv.Separator.End` | Finish the row and stop. The offset equals the buffer length. |

A comma commits the reader to another field. For example, `a,` at EOF
gives two fields. Reading an expected field exactly at EOF gives an
unquoted zero-length range and `End`. At that point `next` can equal
the supplied offset, so stop on `End`. At the start of a new record, wait
for its first byte before calling the parser. This avoids creating a row
for a zero-byte stream or an extra row after a final newline. Reading a
blank line gives one unquoted zero-length field.

If the parser returns `NeedMore`, preserve bytes starting at the field's
original offset. Append more input and retry there, or compact the retained
bytes to offset zero and retry at zero. A closing quote at the end of a
chunk might be the first half of a doubled quote. A CR might be followed
by LF. A complete delimiter lets the caller consume the field immediately.
Process or release views before reusing their storage.

Each call scans at most the bytes remaining in the supplied slice. Retrying
on every byte of a long field can take quadratic time. Use larger chunks
or grow the retained prefix geometrically. Applications with a fixed buffer
should set a maximum field size and handle exhaustion.

## Accepted bytes and errors

Only a quote at the beginning of a field opens a quoted field. Inside it,
commas, CR and LF are ordinary data. Outside quotes, comma separates
fields, and LF or CRLF terminates a record. Spaces are significant. The
parser neither trims whitespace nor validates the number of columns.

| `csv.CsvError` | Cause |
| --- | --- |
| `InvalidOffset` | The supplied offset exceeds the byte length. |
| `NeedMore` | The prefix could still be valid and `final` is false. |
| `Truncated` | The stream ended inside a quoted field or after a CR outside quotes. |
| `UnexpectedQuote` | A quote appeared within an unquoted field. |
| `TrailingData` | Another byte followed the closing quote where a delimiter or EOF was required. |
| `InvalidLineEnd` | A CR outside quotes was followed by a byte other than LF. |

## Verification

```sh
build/c100 prove std/csv.c100 --strict
build/c100 prove examples/csv_fields.c100 --strict
build/c100 run examples/csv_fields.c100
python3 tools/test_csv.py build/c100
```

Strict verification checks arithmetic, indexing, helper preconditions,
loop invariants and termination. The [differential tests](../tools/test_csv.py)
check field boundaries and delimiters against Python's CSV reader and
writer. They exercise the interpreter, hosted executables and freestanding
objects at both native optimization levels. Tests for malformed input
check the errors defined here explicitly, since CSV dialects differ.
