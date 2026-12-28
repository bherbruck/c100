# Validating and tokenizing JSON from borrowed bytes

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
