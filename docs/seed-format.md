# Standalone formatter

The installed `bin/c100 fmt FILE` command prints formatted C100 source.
Use `bin/c100 fmt FILE --check` to test whether the file already matches
the formatter. Neither command overwrites the input. A clean check
returns zero. A formatting difference, invalid source encoding, lexer
error or excessive indentation returns one. A failure to read the
input or a tool resource failure returns two.

## What changes

[The C100 formatter](../tools/format.c100) indents nonblank lines with
four spaces per open brace, normalizes CRLF line breaks to LF and removes
trailing spaces and tabs. It adds a final newline to a nonempty last line.
Blank lines keep their place. A line starting with a closing brace uses
the outer indentation level. A brace inside a comment never changes the
level. The formatter uses tokens, so unfinished but lexically valid edits
are supported. It does not resolve imports or evaluate the source.

## Developer interface

The direct package builds `bin/c100-fmt` from the same C100 source
used by stage zero. The direct compiler supplies the source and brace
map in one private binary stream. The formatter needs no subprocesses,
C runtime, package resolver or network access. To inspect the two stages
in an extracted installation, use a private temporary directory and
check each exit status before consuming its output.

```sh
set -eu
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
bin/c100-ir --format-map < tools/format.c100 > "$work/map"
bin/c100-fmt < "$work/map" > "$work/rendered"
cmp tools/format.c100 "$work/rendered"
bin/c100-fmt --check < "$work/map"
```

Only feed `bin/c100-fmt` a successful `--format-map` result from the
matching trusted compiler. A failed lexer run can have empty stdout,
which alone is indistinguishable from a valid empty input. The private
stream is length-preserving. After validating the whole input as UTF-8,
the compiler replaces only real opening and closing brace tokens with
bytes `fe` and `ff` respectively. Neither byte is valid in UTF-8.
All other bytes keep their original offsets. Stage zero supplies
equivalent brace identities through its interpreter adapter.

Input is limited to 2 MiB, one million lexer tokens counting EOF and
512 nested braces. The direct compiler reuses one token slot since the
formatter needs no syntax tree. Each tool buffers its output privately
until successful completion. The rendered output limit is 64 MiB.
A depth or capacity failure publishes no partial text. Check mode
compares the complete rendering with the input and emits no text.

## Verification

```sh
python3 tools/test_seed_format.py --stream bin/c100-ir --zero build/c100 --trace --large
```

Run this test from a checkout with the stream and stage-zero paths
set to the built executables. It exercises the compiler's own source,
the formatter, standard modules, examples, partial edits and rejected
input. The optional `--large` tests input, output and token limits.
The optional `--trace` checks file and process syscalls.
