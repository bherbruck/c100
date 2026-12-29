# WebSocket frame headers with the self-hosted compiler

Stages 1–3 can check [std.ws](../std/ws.c100) and build the
[WebSocket example](../examples/ws.c100) directly. From the repository
root after building stage zero, run

```sh
build/c100 bootstrap
build/stage3 check std/ws.c100 --json
build/stage3 build examples/ws.c100 --opt 2 -o build/ws
build/ws
```

The example checks a truncated header, a masked text frame and an unmasked
binary frame with a 64-bit payload length. It exits with status zero on
success. See [the parser contract](ws.md) for frame and transport limits.

## Tagged fields

The field `Option<usize> mask_offset` distinguishes an absent mask from
an offset. A record field may hold an `Option<T>` or `Result<T,E>` with any
payload already supported by the seed. A copied record owns its copy of
the discriminant and payload. Reading a field evaluates its base first,
including any calls or index checks. Matching reads only the selected
alternative. Constructing, copying and changing a field need no allocation.

The record layout pass visits both alternatives before emitting the containing
type. A path through a record's fields may contain up to 32 records and tags
combined. Inline arrays contribute their element's depth. A stored record
must fit in 65,536 logical cells and 1,023 storage words. A tagged field
charges one word for the discriminant and the larger alternative's full
logical size for the payload. Larger declarations
can be checked without allocating a value. The checker verifies the depth
at each use even when the size is cached. Cycles through either alternative
are rejected. Named thin [callback fields](seed-callable-fields.md) also participate
in the dependency order. The seed excludes arrays of tags and borrowed fields.

## Endpoint proofs

After checking `i <= bytes.len`, a function can save `bytes.len - i` in an
unchanged local. If a guard establishes that at least a literal `n` bytes
remain, the loop-free verifier can establish `i + n <= bytes.len` at a
helper call. Reading at that offset needs a strict bound. The verifier checks
the arithmetic separately and tracks any writes to the cursor. Matching a
tagged field proves the base expression safe and checks each arm independently.

Run `python3 tools/test_seed_ws.py` after bootstrap to compare the interpreter
and both optimization levels of all four compiler stages against the Python
frame oracle, and to exercise recursive layouts, invalid fields, rejected
bounds and trap locations.
