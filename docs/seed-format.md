# Standalone formatter

The installed `bin/c100 fmt FILE` command prints formatted C100 source.
Use `bin/c100 fmt FILE --check` to test whether the file already matches
the formatter. Neither command overwrites the input. A clean check
returns zero. A formatting difference, invalid source encoding, lexer
error or excessive indentation returns one. A failure to read the
input or a tool resource failure returns two.

All three formatting commands work with an empty PATH and no writable
temporary directory. For a single file, the launcher pipes the brace
map from the compiler to the formatter. It appends NUL and byte 2 on
success, NUL and byte 3 on a lexer rejection. A missing or malformed
terminator fails the command, even on an empty input. The formatter
validates the full frame before writing a result. In compatibility
mode, `fmt --json FILE` and `fmt FILE --json` also return plain source
as they do in the development compiler.

## Check a project

Run `bin/c100 fmt --project DIR --check` to check distinct project files
reachable from direct test entries. Add `--locked PINS` to require the
reviewed test locks. For example, from the extracted installation run

```sh
mkdir -p demo/tests
cp examples/midpoint.c100 demo/tests/average.c100
bin/c100 lock --project demo -o test-pins
PATH='' bin/c100 fmt --project demo --check --locked test-pins
```

The planner sorts the test entries by byte. The compiler checks every
root and walks its imports in depth-first order before formatting. A hard
link or shared dependency appears once, under its first path. Installed
`std.*` dependencies participate in checking and locking and are excluded
from formatting. No source gets overwritten and no project code runs.
A differing file produces one diagnostic on stderr. The summary goes to
stdout. Mismatches exit 1. An invalid source or stale lock also exits 1
and suppresses both mismatch diagnostics and the summary. Invalid
inventory, missing lock files, incomplete passes and tool failures exit 2.

The compiler preserves original lexer brace offsets before type checking.
Its [private project pipe](direct-dist.md#generate-checked-markdown)
compares two passes over file identities, paths and reversible brace maps.
The launcher adds one byte per expected root so the compiler can reject
an omitted report even when both passes skip the same root.
Each pass can contain 16,384 module visits and up to 4 MiB minus one byte
of framed data, including repeated imports. Each graph has the usual
4 MiB source and compiler token limits. The C100 planner checks the
formatter's exit status, distinct relative paths, counts and exact end
of the report before printing any mismatches. The paths are for display
only. The planner buffers up to 64 MiB of diagnostics including the
project root on each line. When files differ, the launcher repeats the two passes after
printing the paths. The planner requires the same report byte for byte
before printing the summary. A stale lock, changed inventory or changed
report suppresses the summary. Use a stable checkout because
an edit preserving the same report on an unlocked graph or a change
after the last read can escape detection. The standalone formatter receives the first
map for each physical project file and compares it in place.

## What changes

[The C100 formatter](../tools/format.c100) indents nonblank lines with
four spaces per open brace, normalizes CRLF line breaks to LF and removes
trailing spaces and tabs. It adds a final newline to a nonempty last line.
Blank lines keep their place. A line starting with a closing brace uses
the outer indentation level. A brace inside a comment never changes the
level. The single-file formatter supports unfinished but lexically valid edits.
It does not resolve imports or evaluate the source.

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

Single-file input is limited to 4 MiB, one million lexer tokens counting EOF and
512 nested braces. The direct compiler reuses one token slot since the
formatter needs no syntax tree. Each tool buffers its output privately
until successful completion. The rendered output limit is 64 MiB.
A depth or capacity failure publishes no partial text. Check mode
compares the complete rendering with the input and emits no text.

## Verification

```sh
python3 tools/test_seed_format.py --stream bin/c100-ir --zero build/c100 --cli bin/c100 --trace --large
```

Run this test from a checkout with the stream and stage-zero paths
set to the built executables. It exercises the compiler's own source,
the formatter, standard modules, examples, partial edits and rejected
input. The optional `--large` tests input, output and token limits.
The optional `--trace` checks file and process syscalls. Supply `--cli`
for project diagnostic, ordering, rejection and lock checks.
