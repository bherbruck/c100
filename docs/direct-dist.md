# Standalone C100 compiler for Linux x86-64

The direct package includes a statically linked C100 compiler, a C100
command planner, [language server](seed-editor.md), their sources, standard library sources, the C100
archive writer, shell adapters, and examples. Install LLVM llc and
GNU ld to build executables. The compiler and planner themselves do
not need dynamic libraries.

The C100 planner selects the project lock writer and assigns optional
inputs to their roles before listing executable actions. Each private
`role:slot` field refers to an original argument. Slot zero is reserved
for fixed profiles and modes that need no argument. For example, a
script for an async task goes to the compiler. The executable receives
a file supplied to `run --input-file` or an endpoint supplied to
`run --tcp-peer`, `run --udp-peer`, `run --tcp-listen`, `run --tcp-serve`
or `run --dns-query`. The launcher resolves the
positions without interpreting names as shell text. Appending C exports
cannot make another position valid. Filesystem checks, proof replay and
publication checks still apply to the selected inputs. Keep the installed
launcher and planner together when updating the package.

## Check a file or project entry as JSON

~~~sh
bin/c100 check examples/modules.c100 --json --locked examples/modules.lock
bin/c100 check --project demo --entry --json
~~~

Both commands write one schema 1 object to stdout. A successful check
exits 0 with an empty diagnostics list. An ordinary source rejection
exits 1 with the first error code, path and half-open byte range within
that file. Scalar conversion failures name both types and out-of-range
integer literals name the target type. A lexical error on an unexpected
UTF-8 character covers all its bytes. The [diagnostic tests](../tools/test_seed_diagnostics.py)
compare the full report with the bootstrap for every acceptance case,
including syntax errors and invalid operands in skipped branches.
Other failures can still differ in wording or secondary diagnostics.

For name and type errors in a generic specialization, `check --json`
includes up to eight `E0400` rows whose messages start with
`While specializing`. Each points to the first application that requested
that concrete instance. The checker walks from the failing instance
outward, skipping consecutive repeats, then sorts the report by file
and byte range. A caller can appear before the underlying error. A bad
argument to an ordinary caller's generic call does not add a frame for
the callee. Later loan conflicts also have no specialization frames.

For a valid `check --project DIR --entry --json` or
`prove --project DIR --entry --json` request, a missing or unsafe
project directory, entry, lock directory or lock file exits 2. The
launcher explains the failure on stderr and writes this object to stdout.

```json
{"schema":1,"revision":"r0000000000000000","ok":false,"diagnostics":[]}
```

The zero revision means the launcher rejected the inputs before loading
a graph. This includes a regular lock file the caller cannot read.
In that case the bootstrap may report an actual source revision because
it reads the entry first. The installed driver always requires the
requested lock. Invalid CLI options, unavailable inputs for other
commands and tool errors can still exit 2 without JSON.

Use UTF-8 paths. File checks also accept `--root DIR`, and project
entries can use `--locked PINS`. Both accept
[`--require-cert NAME[@RULE] CERT`](#require-evidence-before-using-a-program)
with `--json`.

A named local declaration requires a complete prefix such as `Count x =`,
`Count* p =` or `Count[2] a =`. In `Count x;` the syntax error is at
`x`. The parser reads `Count * p;` as multiplication, which cannot stand
alone as a statement. The same rule applies inside a concrete generic
function or a lambda. Syntax errors have no specialization frames.

The standalone checker queues lambda bodies for later checking. When
the enclosing expression fails first, an earlier error in the literal's
first `return` can take precedence. For example, in
`Option<i32> f(){return Some(fn()->i32{return absent+1;});}` the primary
diagnostic is `E0301` at `absent`. The recovery walk recognizes missing
leading names, misplaced `result`, constructor alternatives and incorrect
payload counts. It checks a lone boolean literal, primitive parameter or
scalar capture against a scalar or tagged destination. Type headers with
embedded commas require the full parser, so recovery skips those calls.
It uses the lambda's parameters, captures and module bindings. For a
capturing lambda in an allocation or array, the initializer's error also
precedes the storage restriction.
A valid body still produces an ownership error at the stored literal.
The walk does not execute the body or mutate the caller's loans.
Other forms, including an error after a prior local statement, can still
report the enclosing conversion first.

After rejecting a plain JSON check during declaration processing,
the checker can also report syntax failures in other declarations
of the same file. It reads the original tokens, synchronizes at a
top-level semicolon or closing brace and emits up to 100 errors in
source order. This walk never resolves names, generates code or
publishes a partial result. Deep failures (more than eight active
parser levels), early import failures and guarded checks can still
return just the first error.

The parser bounds nesting at 128 levels. The standalone tagged value
layout has a separate 32-level capacity. A well-formed type beyond
that capacity reports `E0200`. A nested argument that already exceeds
the parser limit reports `E0100`.

~~~sh
bin/c100 prove examples/midpoint.c100 --certify midpoint -o build/mid.cert
bin/c100 check examples/midpoint.c100 --json \
    --require-cert midpoint@ordered-quotient-v1 build/mid.cert
~~~

Pass a path after every `--require-cert FUNCTION[@RULE]`. The planner
rejects a missing path or one starting with `--` before opening the
graph. Use `./--locked` to name a file literally called `--locked`.

A guarded check validates the source and any lock before replaying
proofs. An ordinary source error carries no certificate fields.
Otherwise the report gives `certificate`, `scope: "typed-ast"`,
`whole_program: false` and `native_code: false`. One requirement adds
`function` and, for a pin, `requiredRule` including any exact values.
For multiple requirements, look under `certificates` for those fields
and a `status` per row, in request order. Use up to 32 distinct root
names. A failed requirement stops replay. All remaining rows say
`skipped`.

The compiler verifies each proof. The C100 command planner then matches
each replay report to the ordered selectors, including the exact pinned
values, and constructs the JSON summary. It requires a complete typed-AST
report with nonempty checked facts and trust assumptions. For a failed
requirement it checks the E0700 diagnostic against the original revision,
function and failure status. Truncated, extra or mismatched reports exit
2 without a summary. Before replay the planner returns the validated
revision to the launcher. The final check compares that revision with
the source report, even after successful replay. The planner reads
the source report, replay output, replay diagnostics and rejection
report from separate regular files on fixed descriptors. The launcher
supplies selectors, the number of successful replays and the terminal
status separately. Extra stdout from a failed replay or unexpected
diagnostics invalidate the attempt. Together the request, reports and
framing must fit in 4 MiB.

The overall certificate status is `checked` on success. A rejected proof,
wrong pin or unsupported goal reports `rejected` and exits 1. Missing or
unreadable evidence for a supported goal reports `tool failure` and
exits 2. Both failures give E0700 at the root declaration, or byte zero
when no such function exists. The private rejection lookup fits the
source path, import root, installation root and failed function name
in the same 32,768-byte argument buffer, including a two-byte mode and
each terminating NUL. Keep all inputs stable. Snapshot or revalidation
errors can stop the command without a report.

The revision tracks the exact file bytes visited in import order, with
a separator after each file. For a syntax error (`E0100`), the display
revision ends at the file that failed to parse, even when the compiler
read ahead. Successful checks include the complete graph.
Treat the ID as a display aid. The lock and certificate paths still
compare their full inputs independently.

For `prove FILE --json`, a source failure before inventory generation
also returns a schema 1 diagnostic. To recover a file-relative location,
the adapter repeats the failed check against the private root copy and
any pinned imports. It requires the same error code and graph span.
If an unlocked import changes while diagnostics are being produced,
a matching failure can describe the later revision. A divergent failure
cannot publish a successful inventory.

For an installed library such as `bin/c100 prove std/text.c100 --strict --json`,
a private copy would lose the source identity checked by the module
loader. The driver uses the two-pass [entry proof](#prove-a-project-entry-or-scan-a-test-suite)
protocol instead. Each pass checks the installed file identity, all
imports and any supplied `--locked PIN`. Publication requires identical
graph bytes and reports within the same 8 MiB input budget as project
proofs. These reports use project diagnostic framing. A copy that
declares the same `std.*` module fails with `E0302`.

A failed `#terminates` check can have both a function-level `E0700`
and a concrete `E0701` in `check --json`. The standalone checker
recognizes literal zero divisors and `None?` reaching a false
postcondition in an unconditional first return or local initializer of
a zero-argument function. It may report only the primary failure when
the witness depends on a branch, a parameter or a previous statement.
The plain diagnostic continues to print the primary code and span.

Run the shared language acceptance cases from a checkout, pointing at
the installed CLI. The generics suite exercises rollback in both live
backends. The flow suite checks guard traps in the VM and native code
at both optimization levels.

```sh
python3 tools/test_generics.py --standalone "$C100_HOME/bin/c100"
python3 tools/test_extension_flow.py --standalone "$C100_HOME/bin/c100"
```

### Identify an exhausted compiler resource

The standalone checker reports `E0200` when a function needs more than
1,024 temporary slots. A synchronous `#check` opens a temporary scope.
After the condition has run and the guard has consumed its Boolean,
the next statement can reuse the expression slots. Locals and other
previously reserved storage stay charged. Async bodies keep the existing
accounting because a suspension can extend the lifetime of a temporary.

The [issue 4 tests](../tools/test_seed_transform_native.py) pad the
combined byte-sum workload up to 2,400 logical frame slots. The
standalone checker can compile all these shapes while retaining the
entire ABI scratch charge. One cell too few still traps before the
first write. A late failed assertion discards staged output.

A direct call to a synchronous named function can reuse argument
slots after the call. This applies when the parameters and result are
integers or booleans and all arguments are plain nonnegative integer
literals, boolean literals or scalar names. Each copy and the result
still count together at the call. Only the result stays reserved after
it returns. This rule also applies inside an async body. It leaves
suspension storage, stack depth and runtime scratch checks unchanged.

A plain diagnostic retains the original half-open byte span and adds a
second line. For example,

~~~text
E0200 at [6461,6462)
Exceeded temporary slots per function (limit 1024, requested 1025)
~~~

In `check --json`, the diagnostic also contains
`"resource":"temporary-slots-per-function"`, `"limit":1024` and
`"requested":1025`. The requested amount includes the first charge
that exceeded the limit. It can jump by multiple slots. Other measured
limits include cells per array, distinct row types,
fields per record, function parameters,
lambda captures, tagged type depth, async frame words, VM instructions
and proof inventory counts. Array charges count cells across all
elements, including their fields. A construct rejected without a
measured limit can still report `E0200` without these optional fields.

A failed compile still exits 1 and discards partial code. A rejected
live edit reports the capacity in its diagnostic and keeps the previous
revision active. The single-file language server displays the same
message on both live and cached diagnostics.

## Check unsaved changes

Configure an LSP client to launch `bin/c100 lsp` from the extracted
package. The server tracks UTF-16 edits and reports the first diagnostic
for each standalone module. Enable
[type hints and symbol highlighting](seed-editor.md#navigation-in-unsaved-documents)
in your editor to see inferred local types and the uses of a selected
binding. Invoke completion inside an existing module reference to
replace it with a matching function, type or constant. Identical text
and exact repairs can reuse cached results.
For imports, start `bin/c100 lsp ROOT`. To check the
unsaved project entry with optional locks, start
[`bin/c100 lsp --project DIR [--locked PINS]`](seed-editor.md#editing-a-project-entry).
The launcher grants the specified project and installed standard
library directories. Both modes with explicit roots resolve definitions,
references, function signatures and adjacent documentation across the
checked imports. Open buffers stay independent, so save a dependency
before querying its importers. Changed functions still need a full
document check.

## Query checked declarations

Run `bin/c100 index examples/midpoint.c100` for a JSON function index
with half-open byte spans. For a persistent read-only client connection,
use `bin/c100 mcp ROOT`. The [MCP guide](seed-mcp.md) lists supported
queries and how the server confines file reads to its root. This
profile resolves project imports and discovers installed library exports
and the server's own tools.

## Identify the installation

Run `bin/c100 --version` to read the compiler version and target from
the installed binary. The version uses the same release number as the
lock writer. `bin/c100 --help` lists the commands for this package.
Neither command needs LLVM, source files or a standard input stream.
Use `bin/c100 toolchain` to inspect the selected LLVM pipeline.

## Discover the installed standard library

```sh
PATH='' bin/c100 search "empty slice" --json
bin/c100 describe std.math.midpoint
bin/c100 examples std.text --target aarch64-linux-gnu --json
bin/c100 capabilities --json
bin/c100 status
```

These CLI queries run offline through the installed C100 compiler
and command planner. Each request checks the standard modules and
top-level examples from the trusted installation, including their
imports. It neither executes those examples nor reads a caller project.
The compiler reports resolved references, signatures, checked bounds,
effects and source spans. The planner joins examples by referenced
function, sorts rows and renders plain text or schema 1 JSON.

In JSON, `modes` and `resultMode` describe checked ownership. Shared
borrows and `fn_ref` slots use `shared`, mutable borrows use `exclusive`
and owning pointers use `own`. A callback parameter's `callable` record
includes its representation, layout, declared effects, parameter modes,
result spelling, typed errors and contracts. An inline callback's
clauses belong to that record. The callback's body is unknown, so
the effect summary keeps `inferred` at `"unknown"`.

A hosted async export can require `async` without checking cancellation.
Input also requires `io`. A call that may perform an external write
prevents classifying cancellation as the only external effect. When
no export has known requirements, `capabilities` lists the installed
modules without naming any capabilities and its JSON list is empty.

`status` and `status --json` show the installed launcher path, query
names and the host capabilities report, including the checked catalogue
revision. This revision is independent of the installation directory.
For another target use `capabilities --target TRIPLE --json`.
`status FILE` is an alias for the standalone `index FILE` and returns
the compact root-function list.

### Inspect declarations and references

```sh
bin/c100 index examples/midpoint.c100 --bindings
bin/c100 status examples/modules.c100 --locked examples/modules.lock
bin/c100 index --project examples/project
bin/c100 lock --project examples/project --entry -o project-pins
bin/c100 status --project examples/project --locked project-pins
```

Adding `--bindings`, `--root DIR` or `--locked PIN` to either file
command selects the [bindings report](seed-mcp.md). The compiler
checks imports and all bodies before publishing the report. A stale
lock or failed check leaves standard output empty. The root file comes
from the command line and has a null `file` in this stream. Imported
definitions use paths relative to the local or standard library root.
The report includes the checked graph revision, target, runtime ABI,
executor settings, generic declarations and a table of concrete root
functions. Use `calls` to inspect dispatch, effects and capture layout.
Use `taskEvents` to trace a join or cancellation to the original task.
Use `parallelMaps` to inspect the resolved worker, operand types and
default worker count for each batch.
The [MCP binding reference](seed-mcp.md#call-sites-and-tasks) describes
the fields and the treatment of generic instances.

Both `index --project DIR` and `status --project DIR` select this report
directly. They accept `--bindings`, `--async NAME` and `--locked PINS` in
any order after the directory. The default entry is `i32 main()` in
`DIR/main.c100`. Use `--async NAME` to select a zero-argument async
function returning `i32` or `u32` in that file. The query checks the
selected entry and reports all bindings without executing any tasks.
An absent or incompatible task produces `E0400` even if `main` exists.

`PINS` names the directory containing `main.c100.lock`. For example,
create a lock with `c100 lock --project DIR --entry --async fetch -o PINS`
and query it with `c100 index --project DIR --async fetch --locked PINS`.
Locks cover the source graph. The compiler checks the task selection on
each request. The editor worker reads the entry and lock relative to
directory descriptors and checks the graph again for edits before
publishing. Use a stable, trusted project tree.

The launcher keeps the binding report on stdout and pipes the worker's
raw diagnostic bytes and exit status to the C100 planner. A source
rejection exits 1 with the error code and span on stderr. The planner
checks private detail lines, including the editor's syntax rules, before
reporting the error. A malformed or incomplete diagnostic, or any
diagnostic on a successful exit, gives a tool error (exit 2).
Only consume a binding report after the command exits successfully.

Use `symbols[].start` and `end` to select a reference in `main.c100`.
For its definition, read bytes `[definition, definitionEnd)` from
`main.c100` for a null `file`, the installed tree for `std/...` or the
project directory for any other path. A diagnostic marked
`(imported module)` points to the direct import in `main.c100`.
For the failing dependency's own file and span, run
`c100 check --project DIR --entry --json` on the same sources.

Search words are ASCII letters and digits. Every word must occur in the
qualified name, signature or adjacent comments, ignoring ASCII case.
Use `--` before a positional argument starting with a hyphen. Queries
and explicit targets must contain nonblank UTF-8 text up to 4,096 bytes.
An empty search result succeeds. An unavailable ID or target exits 1.
Invalid arguments or an incomplete scan exit 2 without publishing rows.

The default target is `x86_64-pc-linux-gnu`. Select
`--target=aarch64-linux-gnu` for the freestanding catalogue. It omits
graphs with async functions, floating-point types or operations,
allocation, free or arenas. It publishes only exports with a known core
capability. Samples need one compatible
entry named `main`, `bytes_main` or `transform_main`. Discovery reports
source availability. A native build still checks the selected backend's
type and instruction limits.

This catalogue covers the shipped library signatures and sample set.
The [installed MCP server](seed-mcp.md#discover-the-installed-library)
and [installed language server](seed-editor.md#discover-the-installed-library)
each scan once at startup for both targets and serve all four discovery
methods from memory. Set `"scope":"library"` to select a target or
query library capabilities through MCP. A scan is bounded to 4 MiB of
framed input and 16,383 fields.

On the same checked sources and target the standalone and bootstrap
catalogues share `indexRevision`. The planner hashes the host, requested
target, executor or freestanding profile and ABI, then the public API
fields and documentation in file and declaration order. It finishes
with each published example's path, graph revision, source and sorted
referenced IDs. API fields include the checked source graph revision.
The presentation order of search results stays alphabetical. Unsupported
targets include the requested target spelling in their revision.

The top-level `revision` for a successful description identifies its
source graph. For catalogue-wide responses and unavailable results it
equals `indexRevision`. The index fingerprint is for comparisons only.
A dependency lock or proof still requires independent validation.

## Generate checked Markdown

Run `bin/c100 doc FILE` to print all functions in one module. Use
`--root DIR` for its import root and `--locked PIN` for an optional
dependency lock. Run `bin/c100 doc --project DIR` to document only
public functions reachable from the project's test files. Add
`--locked DIR` to check each test's lock. Neither command executes
project code, writes temporary files or needs a backend.

```sh
PATH='' bin/c100 doc examples/midpoint.c100
mkdir -p api-demo/tests
cp examples/midpoint.c100 api-demo/tests/midpoint.c100
PATH='' bin/c100 doc --project api-demo
```

The compiler checks every root and its imports before emitting Markdown.
It prints original signatures, adjacent line comments, generic parameters,
error alternatives and inferred effects. Async functions list creation
and poll effects separately. Generic declarations appear once even with
several specializations. Unused templates receive syntax
checks. The compiler checks each concrete use when it instantiates
the template.

The planner orders the direct `tests/*.c100` entries by byte, including
hidden entries, under the same filename rules as `check --project`.
Each root contributes its modules in depth-first order. The first path
to a physical file wins, even for hard links. Installed `std.*` modules
participate in checks without a section of their own. Only relative
project paths appear in module headings and their indented path blocks.

A private pipe carries two complete passes of file identities, source
bytes and rendered sections. The launcher marks every expected root.
The compiler checks the number of modules in each graph and the number
of public function sections in each module before deduplicating output.
It checks both passes for equality and requires a final success marker
before writing to stdout.

Each pass allows up to 16,384 module visits and 4 MiB minus one byte
of framed data, including repeated imports. The completeness checks use
five bytes per root, one byte per installed module, four bytes per
project module and one byte per public function section. Each checked
graph keeps the ordinary 4 MiB source limit. A source or lock rejection
in the first pass exits 1. Invalid inventory, changes detected during
the second pass, incomplete reports and capacity failures exit 2.
Keep inputs stable during generation. A change after the final read
can escape detection.

## Format a file

Use [`bin/c100 fmt FILE`](seed-format.md) to print the formatted source.
Add `--check` for a read-only formatting check with no source output.
Both commands run the installed lexer and C100 formatter.

Use [`bin/c100 fmt --project DIR --check`](seed-format.md#check-a-project)
to check formatting across the test roots and reachable project modules.
Add `--locked DIR` for a reviewed test lock set. The command can run
with an empty PATH. Check the summary on stdout and the list of files
that need formatting on stderr.

## Edit LLVM templates

The compiler keeps handwritten LLVM lines in comments beginning with
four spaces and `//|`. Everything after the marker, including the newline,
is literal printable ASCII. To edit a run, change those lines, then
regenerate the adjacent calls with the C100 tool. From the package root
with a private build directory, run

```sh
set -eu
mkdir -p build
bin/c100-ir --compiler < tools/pack-ir.c100 > build/pack.ll
llc -filetype=obj -O=2 -o build/pack.o - < build/pack.ll
ld -static -e _start --build-id=none -o build/pack build/pack.o
build/pack < compiler/seed.c100 > build/refreshed.c100
build/pack --check < build/refreshed.c100
```

The packer stores a compressed copy of each generated policy's LLVM
in a block comment. To review the full text with its original line
breaks, run the following command. The result is for inspection and
may exceed the compiler's 4 MiB source limit.

```sh
build/pack --tokens < compiler/seed.c100 > build/expanded.c100
```

A compressed block opens with four spaces and `/*~`. The closing line
is four spaces and `|*/`. Both lines end with LF. Inside the block,
`~~` represents a tilde. A tilde followed by three digits from ASCII
58 through 121 copies earlier bytes. Subtract 58 from each digit to
obtain `a`, `b`, and `c`. Copy `5+c` bytes from `1+64*a+b` bytes back,
in forward order, allowing overlap. A copy cannot include a newline,
leave the current block or expand the block past 262,144 bytes. The
packer rejects embedded comment delimiters, empty blocks, nonprinting
characters other than LF and missing terminators.

The single-input check decodes each block, repeats the compression
and rebuilds every adjacent call. The two-input check regenerates
both the comments and the calls from the compiled C100 definitions.
It accepts the earlier `/*|` and line formats during regeneration.
Use the packer built from the same checkout as the compiler.

Review the refreshed file before replacing the source. Each run supports
at most 262,144 bytes. Remove the generated calls along with a deleted
run. The packer rejects orphan calls and malformed blocks. Repackaging
checks for stale encodings and never rewrites sources. For changes to
the checked runtime functions, follow the [two-input regeneration
procedure](seed-parallel-map.md#regenerate-the-checked-functions).

The packer first replaces an `x` or `b` followed by three to five
decimal digits without a leading zero. A longer number keeps its
remaining digits as ordinary text. Each replacement starts with byte
127, which cannot occur in an ASCII template or dictionary pair.
The previous number starts at zero in each block. For a change of
−55 through 54, the next byte is 87 plus the change for `x`, or
197 plus the change for `b`. Otherwise the next byte is 252 for
`x` or 254 for `b`, plus the high digit of a three-digit number
in base 224. The middle and low digits follow, each biased by 32.
For example, `x100b154` becomes `127 252 32 132 127 251`.

The next pass maps common pairs to codes 128 through 255. It leaves
the numbered operands intact. The final pass copies repeated sequences
within a single run. Control
byte 1 starts a fresh history. Bytes 11 through 31 copy 4 through
24 pair codes from an earlier position. The next two bytes encode
the distance as `255 * (high - 1) + low`, with both bytes in 1..255.
Bytes 2 through 9 copy 4 through 11 pair codes. For those lengths
the packer omits the high digit when it is one. The single remaining
byte gives the distance directly in the range 1 through 255.
A copy may overlap its source. The decoder copies forward and never
reads before the start of the run. The largest distance is 65,025.
Line feed and codes 32 through 255 are literal symbols for this pass.
After restoring copies, decode the numbered operands in sequence.
A repeated change can produce a different number at each use.

The C100 packer keeps a chain of earlier positions for each four-symbol
bucket. It visits at most 32 candidates per position in the current
block, from nearest to farthest. A match requires equal symbols.
Overlapping copies are valid. A collision cannot authorize a copy.
For every position it chooses the cheapest suffix among a literal and
all available copy lengths, including the cheaper nearby form. Ties
favor longer copies and then shorter distances. This minimizes encoded
bytes for the bounded set of candidates. Bank 3 holds the heads,
block tags and links. Banks 4 and 5 hold suffix costs and choices.
A block of 262,144 symbols fits including the final zero cost.

On the compiler source from `b80b78d0`, the previous one-candidate
encoder generated 3,086 calls. The bounded search produced 2,862 calls.
Only generated lines changed. Here are the corresponding sizes for
the two versions of the same source on Linux x86-64 with LLVM 19.

| Measurement | Previous | Bounded search |
| --- | ---: | ---: |
| Source bytes | 3,570,459 | 3,513,331 |
| Tokens | 499,850 | 493,802 |
| Compiler LLVM bytes | 16,083,345 | 15,928,329 |
| Object text bytes | 2,004,849 | 1,965,953 |
| Median packing CPU seconds | 0.369 | 0.524 |

The packer runs only when regenerating or checking templates. The
runtime decoder is unchanged. For each revision compile
`tools/pack-ir.c100` with the same 0.195 stream compiler and
`llc -filetype=obj -O=2`, then link with GNU ld. For each packer,
redirect the original compiler source to stdin with no arguments.
Use the resulting source as stdin to `c100-ir --tokens` and count
lines, then to `c100-ir --compiler` and count bytes. Pass the latter
output on stdin to the same llc command and use GNU `size` on its
object. The CPU measurement sums user and system time for each of
six runs per packer in three rounds of old, new, new, old on a shared
host. Every run reproduced its respective source byte for byte.

The packer now runs the 13 ordered dictionary passes in seven scans.
It holds the first pass's unfinished symbol, then feeds each final
symbol to the second pass in order. That pass can replace only the most
recent output or append a new one. The result of a rule is ineligible
for any other rule in the same pass. A 512-column lookup keeps tagged
operands separate from ordinary bytes, even when a tag would collide
with a dictionary byte after truncation. The extra cells fit the
existing bank. The decoder and packed format are unchanged.

The following medians use the same 0.197 archive input for both
encoders on a shared Xeon Platinum 8573C running Linux x86-64.
CPU is user plus system time in the packer process. Wall time
includes subprocess launch and pipe transfers.

| Operation | Previous CPU ms | Paired CPU ms | Previous wall ms | Paired wall ms |
| --- | ---: | ---: | ---: | ---: |
| Verify, llc O2 | 507 | 420 | 540 | 433 |
| Regenerate, llc O2 | 468 | 396 | 489 | 408 |
| Verify, llc O0 | 1,105 | 988 | 1,144 | 1,063 |

To repeat, use the installed 0.197 stream compiler to translate
`tools/pack-ir.c100` at `f11c4f6c` and at the revision introducing
the paired passes. Compile both with LLVM 19 llc at the indicated
level and link statically with GNU ld. Use the original 0.197 seed
and original packer LLVM bytes for both framed inputs described
above. Pipe each input to `--archive` on the same CPU, alternating
order over ten pairs. Time successful runs only and require silent
PKC1 verification and exact PKE1 reproduction on every run.
The optimized packer object text grew from 255,316 to 255,860 bytes.
These measurements cover the packer alone.

The source packer now rounds each encoded block up to the next
32-byte boundary. It writes groups of 36 little-endian 64-bit words
with `irWide`, then groups of twelve with `irBlob` and groups of four
with `irTail`. Only the last call can contain zero padding. The wrappers
feed the same twelve-word decoder in order, so commands can cross
record boundaries. The packer recognizes each generated prefix at
four spaces of indentation immediately followed by the name and
opening parenthesis. Ordinary calls in the wrappers separate the
name from the parenthesis with a space.

On the 0.198 source at `96ed79a9`, changing the packer and adding
the wrappers reduced the number of generated calls from 2,981 to
1,690. The seed shrank from 3,608,734 to 3,588,484 bytes. The installed
0.198 stream compiler's `--tokens` output dropped from 501,116 to
493,409 lines. The x86-64 object text grew from 1,999,473 to
2,011,681 bytes. To repeat, compare the seed at that revision with
the first revision using these wrappers. Feed each to the same
0.198 `c100-ir --compiler`, compile each output with LLVM 19
`llc -O=2 -filetype=obj` and use GNU `size` on both objects.

During LLVM emission the decoder uses a 65,536-cell ring and four
state cells after the root lookup table in compiler scratch storage.
The C backend uses this region for its file-wide array wrappers in a
separate mode. The decoder reproduces the exact LLVM template text.
The [packer tests](../tools/test_seed_parallel_native.py) independently
expand every generated call and compare the bytes with the comments.

## Use a project directory

Choose an application root explicitly. The C100 planner selects
`main.c100` and its reachable imports for an entry command. For example,
start in an extracted package with a writable current directory.

```sh
mkdir demo demo/tests
cp examples/midpoint.c100 demo/main.c100
cp examples/midpoint.c100 demo/tests/average.c100
bin/c100 lock --project demo --entry -o app-pins
bin/c100 lock --project demo --entry --verify app-pins
bin/c100 check --project demo --entry --locked app-pins
bin/c100 interpret --project demo --locked app-pins
bin/c100 run --project demo --print-result
bin/c100 build --project demo --locked app-pins -o application
bin/c100 lock --project demo -o test-pins
bin/c100 lock --project demo --verify test-pins
bin/c100 check --project demo --locked test-pins
bin/c100 test --project demo --locked test-pins
bin/c100 test --project demo --opt 2
```

Both interpreter calls and project verification work with an empty PATH.
As with file commands, `run` builds a temporary executable. Use
`interpret` for a printed result with no LLVM tools. Check, run and
build accept the same entry certificate requirements as the file
commands. For both synchronous and async entries, project builds and
runs compile a private entry snapshot with a private dependency lock.
The driver generates a temporary lock when you omit `--locked`. It
checks the original entry, any supplied lock and the imported modules
again after linking, before launching or replacing the executable.
Keep inputs stable through this check and launch. Before publishing
an executable or entry certificate, the C100 planner also compares
the original `main.c100` and any supplied `main.c100.lock` with their
initial file metadata. An in-place edit or a replacement with identical
bytes can invalidate a build, including a native cache hit. Cached
file and project builds recheck the imports against the private lock
after reviewing the candidate executable. Publication requires a fresh
successful compiler report and zero exit status. Keep inputs stable
through the final rename.

For a [freestanding project](freestanding.md#direct-stream-transforms),
add `--freestanding` to entry checks, lock creation or verification,
and object builds. The default target is `x86_64-pc-linux-gnu`. Use
`--target aarch64-linux-gnu` at every step for AArch64.

A standalone project can use an async task instead of `i32 main()`.
Keep the root in `main.c100` and select a zero-argument `async i32`
or `async u32` function declared there. For example, save this file
as `app/main.c100`.

```c100
module app;
async i32 read_one() {
    match (await read_byte()) {
        Some(n) => { return cast<i32>(n); }
        None => { return -1; }
    }
}
```

```sh
bin/c100 lock --project app --entry --async read_one -o pins
bin/c100 lock --project app --entry --async read_one --verify pins
bin/c100 check --project app --entry --async read_one --locked pins --json
bin/c100 interpret --project app --async read_one --locked pins --input-hex 2a
bin/c100 run --project app --async read_one --locked pins --input-hex 2a --print-result
bin/c100 build --project app --async read_one --locked pins --input-hex 2a --print-result -o reader
./reader
```

The last three executions each print `42`. The interpreter and
[scripted traces](#trace-one-schedule) run without LLVM or a linker.
The lock pins dependencies. Selection of a
task is checked anew on every command and does not change the graph
revision. A missing or incompatible entry gives `E0400`. Stale imports
give `E0304` before launch or publication. The optional input is an
even number of hexadecimal digits encoding at most 32,768 bytes.
An omitted or empty script means immediate EOF.

Project `run` and `build` also support the [live byte providers](#build-or-run-an-async-entry).
For example, build a reader that takes the number of an inherited,
already connected TCP descriptor at launch.

```sh
bin/c100 build --project app --async read_one --locked pins --input-tcp -o tcp-reader
```

With an open connected stream on descriptor 5, either `./tcp-reader 5`
or `bin/c100 run --project app --async read_one --locked pins --input-tcp 5`
returns the first byte as an exit status. The compiler opens no connection.
The lock covers the source graph. The caller supplies the descriptor
separately at execution. Only scripts allow `--print-result`. Async project
builds reject `--cache` and `--c-api`. Project interpretation, tests and
LLVM inspection remain script-only.

For project executables, freestanding objects and entry certificates,
choose an output outside the selected lock directory. Its parent can
contain that directory. An existing output must be a regular file with
one link, so another name for an imported source is never a valid
destination. The Linux launcher holds the output directory open for
staging, publication and cleanup through `/proc/self/fd`. A custom
backend wrapper that forwards paths under `/proc/self/fd/5/` to another
process must preserve file descriptor 5 for that process.

The C100 planner checks two batches of raw GNU `stat` records before
work starts and repeats both before publication. The first follows the
requested and opened parent and the three installed tools. The second
checks the project root, optional lock directory, original entry and pin,
and any existing output without following symlinks. Each record must
repeat the requested path in order, byte for byte. NUL delimiters keep
newlines in paths unambiguous.

The planner compares device, inode and mode for directories. It validates
their remaining fields but leaves them out of the comparison because
staging can change them. For files it also compares link count, size and
nanosecond modification and change times. Missing, reordered, malformed
or changed records and failed probes stop publication. For a
new output the planner requires a no-clobber move, so a competing
creator keeps its file. Keep these directories stable and trusted
throughout. An existing file can still change after the last comparison.

At `70bb21ad`, before [batching cache checks](build-cache.md#standalone-builds),
a locked two-module project with an existing output needed eight fewer
process launches than at `f0ad4677`. The publication checks ran `stat`
four times instead of twelve. In a Linux x86-64 trace with LLVM 19 and
`build --project "$PWD" --locked pins --opt 0 -o app`, successful `execve`
calls fell from 27 to 19. Adding `--cache cache` and repeating for a hit
reduced the count from 54 to 46. Across 20 alternating runs per version
on a busy shared CPU, the median fell from 698 to 495 ms uncached and
from 795 to 674 ms on hits. These timings include launching the CLI and
depend on host load. Both versions produced byte-identical executables.

Run the shared entry checks from a checkout with the installed CLI.

```sh
python3 tools/test_project_entry.py --standalone "$C100_HOME/bin/c100"
```

Without `--entry`, check, lock and test use only direct children of
`tests/` with a printable ASCII name and the exact suffix `.c100`.
The shell enumerates names, including hidden ones. The planner validates
the list and sorts by byte value. No project scripts run. All selected
files must be regular, with nonempty stems. The planner accepts up to
16,384 directory entries and 4,096 selected files within a 4 MiB raw
listing, including its terminator. Empty suites fail. The planner also
sorts each refreshed listing and compares it directly with the original
names during lock checks, formatting, documentation and proof scans.
Suite checks compare the listing with the names bound to the checked
snapshots. The 8 MiB internal channel carries both sets together and
retains the 4 MiB limit for each directory.

Tests use fresh interpreters by default or
one native optimization level with `--opt 0` or `--opt 2`. By default
each test needs a synchronous `i32 main()` returning exactly zero. The
suite continues after a rejected source, trap or nonzero result.
Checking and creating suite locks need no such entry.

The C100 planner validates each interpreter result as one complete
decimal line. Missing results, embedded NULs and extra newlines count
as errors. For both file lists and project suites it classifies each
test status, checks the number of statuses against the planned count
and prints totals. A rejected source, trap or nonzero program result
makes the suite exit 1. An input or tool error takes priority and exits
2. The shell launches the children and forwards output and statuses.

A suite check with no `--entry` reports `OK tests/NAME` for each successful
root and a final count on stdout. The compiler sends the first failure per
rejected root to stderr, including the failing file, file-relative byte
range, code and diagnostic. It escapes control characters in paths using
JSON conventions. The launcher continues checking the remaining files.
The C100 planner checks that each worker returns the selected root
name and lock mode, the expected exit status and either a complete
successful check report or a source diagnostic. An empty successful
exit cannot mark a file as checked. Before printing any successes it
compares the ordered results with a fresh listing of the test roots.
The driver also checks the original project, test and lock directory
identities, and that every selected source and pin remains a readable
regular file. Unrelated files in the lock directory remain permitted.

Each root gets one semantic check. After the last check, a second
pass resolves the imports and verifies the dependency locks again.
It stops before binding and semantic analysis. A probe can never
supply a successful check report. The planner compares each graph
revision, including the loaded bytes of transitive imports. For
rejected roots it also requires the same failure code if resolution
or lock verification failed. This detects a dependency edit even
when the first diagnostic would be unchanged.

For suite checks and single-backend tests, the final probes stream
straight to the C100 planner that checks the refreshed directory listing.
It binds each reply to the expected ordered name, lock mode, graph
verdict, snapshot and worker exit status. The adapter prefixes each
observed exit status with a slash. The planner rejects a slash anywhere
in a directory entry, including ignored entries, so an injected end of
probes cannot make a worker exit look like a filename. Each first-pass
test probe still has to pass validation before any test starts.

At `83879c50`, a locked Linux x86-64 suite of eight roots calling the same
imported function that returns zero used 28 successful `execve` calls for
`check --project app --locked pins` and 52 for
`test --project app --locked pins` with empty `PATH`. At `a49ede0b` the
same commands used 36 and 60. Both versions ran `c100-ir --check-json`
16 times per command and produced identical output. Over ten alternating
runs per version on one busy CPU, median wall times fell from 435 to
233 ms for checks and from 620 to 543 ms for tests. Host load varied
considerably. Batching the final probes saved one planner launch per root.

Single-backend tests now also use one C100 planner for the first pass
across the suite. It validates the count, order, names, lock mode,
snapshot fields and observed exit codes before forwarding any snapshots
to the final scanner. The launcher requires an explicit grant after the
last successful write. An incomplete batch, malformed worker reply or
failed write prevents the first test from starting. A well-formed stale
lock report still lets other tests run and records the rejection.

With this second change the eight-root test used 45 launches instead
of 52. It still ran all 16 probes and eight tests. A separate set of ten
alternating runs against `83879c50` produced identical output and median
times of 230 ms after the change and 381 ms before. The launch count
falls by the number of test roots minus one, so single-root suites
keep the same process count.

The Linux x86-64 adapter exposes the first 30 words of the existing
`fstat` buffer to the checker. C100 selects device, inode, size,
modification time and change time for the source (fd 0) and any
lock (fd 5). It compares the fields before and after checking each
loaded root and again across passes. Reading an input can update its
access time, so that field is excluded. Metadata comparisons use the
existing file grants and add no new syscall types. The suite can run
with empty `PATH` and no writable temporary directory.

A source rejection returns 1. An unreadable or oversized input, an
interrupted compiler, an incomplete response, a changed root list or
a snapshot mismatch returns 2 without a summary. Diagnostics already
written to stderr can still refer to the first pass. Keep inputs
stable until the check returns. The probes run in sequence, so they
cannot exclude edits after each file's last probe. The 64-bit graph
revision is a change detector and provides no authentication. A check
never executes tests, even if they have a valid entry point.

Use `test --project DIR --async NAME` to select a zero-argument async
`i32` or `u32` function in each test root. For the checkout fixture,
set `cli` to the absolute path of the installed `bin/c100` and run

```sh
"$cli" lock --project examples/async_project -o test-pins
PATH='' "$cli" test --project examples/async_project --locked test-pins --async verify --input-hex 0200ff
"$cli" test --project examples/async_project --locked test-pins --async verify --input-hex 0200ff --opt 2
```

Each test gets the same fresh script of up to 32,768 bytes. An omitted
or empty script gives immediate EOF. Invalid hex rejects the request
before any tests run. Each selected function must return exactly zero.
The runner reports full nonzero signed and unsigned results. It ignores
`main` here and reports E0400 for missing or incompatible async entries.
Use individual file commands for live input descriptors.

A successful suite lock operation prints the number of locks and
their directory after publication or verification. The installed
launcher returns 1 for a stale lock in the ordinary dependency check.
A change detected during the final recheck, an incomplete report or a
competing destination returns 2. These failures leave the destination
untouched.

From a checkout, run the shared project suite against the installed CLI.

```sh
python3 tools/test_async_project.py --standalone "$cli"
```

The suite exercises the interpreter with an empty `PATH`, both native
levels separately and the combined run below. The suite checks
that a missing lock prevents any test from starting. In single-backend
mode a stale import rejects just the affected test. A returned 101 is a nonzero
result, distinct from a runtime trap. Missing tools or malformed native
result lines count as errors and make the command exit 2.

For a single backend the driver probes every selected root before
running the first test and probes them again after the last test.
The C100 planner checks the same file identities and graph revisions
used by `check --project`, the final sorted test inventory and exactly
one outcome per root. The interpreter can do this with empty `PATH`
and no writable scratch directory. Extra files in the lock directory
do not affect these probes.

A changed input or incomplete probe exits 2 without printing totals.
Stderr may already contain progress lines from the individual tests.
The probes detect changes to the suite across execution. They do not
prevent a test from running before a change is detected, exclude edits
after the last probe, or make the graph revision an authentication
mechanism. Keep inputs stable through the end of the command.

### Run the project suite on all installed backends

From a checkout with a standalone installation under `build/`, run
these examples with LLVM and the linker on `PATH`. Start with a fresh
lock directory for the async fixture.

```sh
cli="$PWD/build/c100-ir-linux-x86_64/bin/c100"
"$cli" test --project examples/project --all-backends
"$cli" lock --project examples/async_project -o build/async-test-pins
"$cli" test --project examples/async_project --locked build/async-test-pins --all-backends --async verify --input-hex 0200ff
```

Each command that runs tests prints `3 passed, 0 failed, 0 errors`.
The three passes are the installed interpreter (`VM`), native `--opt 0`
(`O0`) and native `--opt 2` (`O2`). Each test gets a fresh process and
the same input script in each pass. Stderr identifies the backend for
each result. Totals count executions, so two tests give six results.
The C100 planner checks the complete sequence before the first test.
Each pass records its backend label and the actions sent to its children.
The planner checks both fields and the number of statuses in each pass
before reporting totals. A missing, repeated or reordered pass fails
with exit 2 and no summary. These checks cover the launcher protocol.
They assume trusted tools and do not attest the generated machine code.
This option excludes a separate `--opt`. The hosted `--stage all`
command requires the source-bootstrap installation and exercises four
compiler generations.

Before any execution, the adapter snapshots every test root and copies
the supplied lock set or generates private pins. It checks all locked
graphs and requires an exact test and lock inventory. A stale pin or
rejected source at this point exits 1 without starting a test. Missing
or unsafe inputs exit 2. Once testing starts, individual failures and
tool errors do not skip later passes. Tool errors take priority in the
exit status. The planner requires exactly three outcomes per test.

The C100 planner checks the installed driver, compiler and planner
alongside the schedule and each inventory. It requires three named
GNU `stat` records in order, all nonempty regular files under the same
installation prefix. It compares device, inode, mode, link count, size
and nanosecond modification and change times. Missing, partial or
failed observations cannot authorize execution. Tool names may include
newlines because the adapter passes NUL-terminated paths directly to
the planner.

Before reporting totals, the adapter rechecks directory identities,
input bytes and complete locked graphs. The planner checks the tools
once more after the final source and lock comparisons. A detected change
exits 2 without a summary. The checks cannot freeze the filesystem.
Keep the project and toolchain stable through completion.

The [offline matrix test](../.github/installed-matrix.sh) locks two
roots with one shared import. It checks the order of all six outcomes
and matches each native object to a distinct static link and execution
by path. Five tool observations cover admission, the three passes and
the final summary. Appending a newline to the import must then produce
E0304 before any interpreter or native test starts.

### Verify a project lock set

Use a new directory for each lock set. Each file is an ordinary direct
package lock named after the source with `.lock` appended. The planner
orders separate write, verification and final recheck passes. The launcher
copies each root into private storage, writes its lock and verifies every
graph against the completed set. Before and after the final graph check,
the launcher compares the source bytes. The C100 planner matches the
refreshed suite and the entire lock directory against the original sorted
root names, including hidden entries. It requires one complete successful
check per root before preparing the suite summary. The launcher prints
that summary only after successful verification or publication. Use a destination
parent without symlinks. The launcher holds the parent and staging
directory open and checks their identities before a no-replace rename.
Only one competing writer can publish the new set.

With `--verify`, the planner compares the complete sequence of checked
revisions before and after the ordinary locked pass. A missing, reordered
or changed revision invalidates the result. Every pass checks the
canonical lock bytes. A root edit between commands remains
valid if its import graph still matches. Keep the directories trusted and
stable throughout a command. A write after the last check of an individual
file can escape detection. The source-bootstrap package uses its own locks.

## Build or run an application

From the extracted directory, run

```sh
set -eu
mkdir -p build
bin/c100 check examples/modules.c100 --locked examples/modules.lock
bin/c100 build examples/modules.c100 --opt 2 --print-result -o build/modules
build/modules
bin/c100 run examples/modules.c100 --locked examples/modules.lock --print-result
bin/c100 lock examples/modules.c100 -o build/modules.lock
cmp build/modules.lock examples/modules.lock
```

Both programs print `0`. Use `--opt 0` (the default) for unoptimized
code or `--opt 2` for optimized code. Both retain the runtime checks.
Without `--print-result`, the program returns its result as a process
status. `run` forwards that status. Source errors return 1, usage or
backend failures return 2 and a trap returns 101. The usual process
status range can overlap these values. Use decimal output to separate
program results from failures.

These four commands take the root source file first. The project directory
defaults to its parent. Use `--root DIR` to select a different local
import root. Standard imports always use the installation beside
`bin/c100`. Supply a regular pin with `--locked PIN` to check, build or
run. `lock` and `build` require `-o PATH` with an existing parent.
Neither overwrites a source ending in `.c100`, a symlink, an input
alias or an installed executable. Publication renames a complete file
from a private sibling directory. Keep source and output directories
stable during the operation. `run` uses a private temporary directory
under `TMPDIR` or the current directory. Choose a writable filesystem
that permits execution.

For ordinary executable builds and runs with `--locked PIN`, the file
driver takes private copies of the source and lock with `cp -P`. After
linking, it checks the import graph against the private lock and uses
`cmp` to check both originals against their copies. The C100 planner
requires a complete successful compiler report and a zero exit status.
A late mismatch stops the command with status 2 before the program can
run or replace an existing output. An unguarded, unlocked file command
does not make these checks.

For `lock FILE [--root DIR] -o PIN`, the command holds the output
directory open. Before publication, the compiler checks the staged pin
against the source and its current imports. The C100 planner validates
that check and compares file metadata across the two passes. A change
to the selected source, import root, tools or destination, or a change
to the pin during validation, stops publication. An existing destination
must have a single link. A new pin uses a no-replace rename, so another
writer that creates the destination first keeps it. Hold inputs stable
through the final rename. These checks cannot detect edits after the
last read, and a dependency pin still excludes the entry source bytes.
The check also applies to the default x86-64 `--freestanding` file lock.
Other target and provider lock modes use their own writers.

The C100 planner reads NUL-separated arguments. Its result contains
argument indices and a sequence of fixed operation numbers. Before
any proof replay or translation, the planner selects which commands
need a private entry and lock, which need a final launch check and
which must track a saved case or witness. A schedule trial without
`--save` or `--replay` can run without filesystem utilities. The
installed shell adapter keeps paths in the original argument vector
and passes them directly to programs or file operations. It never
evaluates the plan as shell code. It runs `mktemp`, `rm` and GNU `mv`
for temporary storage and publication, and GNU `stat` for file lock
snapshots. `C100_LLC` and `C100_LD` each
select one executable. Invoke the adapter through its installed path
or add the extracted bin directory to PATH. Only the direct package
installs this command adapter. The full distribution retains its own
development driver.

### Run a scalar map on shared-memory threads

Use `--threads` on a synchronous Linux x86-64 file or project `run` or
`build` to select [joined workers](seed-parallel-map.md#joined-shared-memory-threads)
for `parallel_map` and `parallel_try_map`. From a source checkout with
the installed `c100` on PATH, use a fresh project and pin directory.

```sh
mkdir -p build/map-demo
cp examples/parallel/try_map.c100 build/map-demo/main.c100
c100 run build/map-demo/main.c100 --threads --print-result
c100 lock --project build/map-demo --entry -o build/map-pins
c100 build --project build/map-demo --locked build/map-pins --threads --opt 2 \
  --print-result -o build/map-demo-app
build/map-demo-app
```

Both executions print `0`. They check that cancellation leaves the previous
destination intact. A file may use `--root DIR` and `--locked PIN`.
The project and file commands use the same graph, lock, certificate and
publication checks as their ordinary counterparts. A lock identifies
source bytes independently of worker placement. A map of width one runs
inline. Larger maps grow a bounded team on demand. All jobs join on each
call and idle threads can serve subsequent calls. Workers exit and release
their stacks at program shutdown. A fatal signal
can end the entire program. Leave both worker selectors off for process isolation.

Synchronous builds support [`--cache DIR`](build-cache.md#standalone-builds)
with either selector. For example, add `--cache build/map-cache` to
the build above and set `C100_REPORT_CACHE=1` to see whether the compiler
reused the executable. Switching to `--serial` changes the generated
map runtime. The same cache can hold both builds.

Network and C adapter profiles and freestanding targets reject worker
selection before translation. For synchronous builds the raw directory
forms are `--threads-project` and
`--threads-project-locked`, with an optional `-result` suffix. They
use the same descriptors as `--project` and `--project-locked`.

### Run a suspending CPU pair

On Linux x86-64 use `--threads --async NAME` on a file or project
`run` or `build`. The [two-job statement](seed-async.md#shared-memory-pair-continuations)
`await parallel { ... }` lets the task dispatcher make progress during
startup and completion. Ordinary parallel blocks still join synchronously.
The example cancels one pair from a timer, verifies that both outputs
survived, then reuses the pool. Both runs should exit with status 42.

```sh
mkdir -p build/pair
cp tests/parallel/cpu_await.c100 build/pair/main.c100
c100 run build/pair/main.c100 --threads --async run
echo $?
c100 lock --project build/pair --entry --threads --async run -o build/pair-pins
c100 lock --project build/pair --entry --threads --async run --verify build/pair-pins
c100 build --project build/pair --locked build/pair-pins --threads --async run --opt 2 -o build/pair-app
build/pair-app
echo $?
```

A file can also use `--root DIR` and `--locked PIN`. Create its pin with
`c100 lock FILE --root DIR --threads --async NAME -o PIN`. The task
selector applies to the entry. Imported async bodies may contain their
own checked pairs. A lock records the same graph bytes across task
selections. Even without a caller lock, this mode takes a private
snapshot and checks the graph again before publishing or launching.

The launcher uses `--threads-lock-project --async NAME` to create a graph
lock with static suspension checks. It lowers the pinned task with
`--threads-project-locked --async NAME`, retaining the import root on
descriptor 3, installed library root on 4 and lock on 5. The final
`--check-json y` receipt rechecks that named task under the same pin
without running jobs. An ordinary checker or backend without the
threaded task profile continues to reject `await parallel` with E0600.

For `run` and `build`, select either the empty input or `--stdin`. The
result is the process exit status. Other input grants, `--print-result`,
`--serial`, `--trace`, test modes, proof gates and `--cache` are excluded.
No synchronous cache entry can satisfy a threaded task request.

For [offline replay](seed-async.md#replay-a-suspended-pair-offline),
replace `--threads` with `--threads-record` or `--threads-replay` on
`build FILE --async NAME`. Record to stdout and replay from stdin by
running the binaries. These profiles take no application input. They
exclude `--project`, `run` and the other combinations above. The launcher
uses `--threads-project-locked-record` or `--threads-project-locked-replay`
with the same three descriptors and the same final task check.

The file trace builds also hold the destination directory open and
compare input, tool and destination metadata before rename. An existing
destination must have a single link. A new destination uses a no-replace
move. Keep files stable through publication. A replacement after the
final check can race the rename of an existing output.

### Reproduce a native map on one worker

Select `--serial` instead of `--threads` on a synchronous `run`, `build` or
native `test`. For the locked project above, run

```sh
c100 run --project build/map-demo --locked build/map-pins --opt 2 --serial --print-result
```

This uses the same source and pin as the threaded build. Every map runs
in input order on the caller, with no worker creation. The compiler
still checks the worker's effects and loans. The program evaluates the
requested width exactly once. The original bounds of 1 through 16 apply
even to empty input. The first failed job determines the trap or
cancellation index, and the destination changes only after every job
succeeds. A successful serial run cannot establish that a parallel team
has enough system resources to start.

The worker selectors are mutually exclusive. Both have the same limits on
supported commands, profiles and caching. In the stream interface use
`--serial`, `--serial-project` or `--serial-project-locked`, with an optional
`-result` suffix. The directory forms preserve the existing descriptor and
pin checks.

## Build or run an async entry

Select an `async i32` or `async u32` function with no arguments in the
root module. The following example uses an installed standard module,
a locked graph and a public input script. It prints `42`.

```sh
set -eu
mkdir -p build
cat > build/reader.c100 <<'C100'
module reader;
import std.math;
async i32 read() {
    match (await read_byte()) {
        Some(byte) => { return math.clamp(cast<i32>(byte), 0, 99); }
        None => { return -1; }
    }
}
C100
bin/c100 lock build/reader.c100 -o build/reader.lock
bin/c100 run build/reader.c100 --locked build/reader.lock --async read --input-hex 2a --print-result
bin/c100 build build/reader.c100 --async read --stdin -o build/reader
```

Both `run` and `build` accept `--async NAME`, `--locked` and `--opt`.
File commands also accept `--root`. With `--project DIR`, the project
supplies the import root and `--locked` takes the directory containing
`main.c100.lock`. Choose at most one byte source.

| Input | `run` | `build` | Launching a built program |
| --- | --- | --- | --- |
| Embedded script | `--input-hex HEX` | `--input-hex HEX` | No arguments |
| Standard input | `--stdin` | `--stdin` | Read standard input |
| Regular file | `--input-file PATH` | `--input-file` | Supply the path as the only argument |
| Connected TCP stream | `--input-tcp FD` | `--input-tcp` | Inherit the descriptor and pass its number followed by an optional peer pin |

The default script is empty. Each byte needs two hexadecimal digits,
up to 32,768 bytes. Script data appears in process arguments and in
the executable. Use `--print-result` only with scripted input. Without
it, the program exits with the low byte of its result. For example,
`printf '\052' | build/reader` returns status 42.

A file must be regular with no final symlink. A TCP descriptor must
be at least 3 in decimal without leading zeroes. The executable checks
a private duplicate for a connected IPv4 or IPv6 TCP stream with receive
low-water mark 1. It preserves descriptor flags. The launcher and tools
are trusted processes and may inherit the caller's open descriptors.
File paths, descriptor numbers and pins are supplied at launch and
never embedded in the executable.

When launching a built TCP reader, the caller can also pin the peer
address and port. For example, `build/reader 3 4:7f000001:443` checks
descriptor 3 against `127.0.0.1` port 443 before reading. Use
`4:ADDRESS:PORT` or `6:ADDRESS:PORT` with exactly 8 or 32 lowercase hex
digits in network byte order. Write the port as decimal 1 through 65535
without leading zeros. The family must match and IPv6 scope must be zero.
An invalid pin or mismatch exits 2 before any task starts. The trusted
launcher still chooses and authenticates the peer. Omit the pin to accept
any valid connected stream. The `run` command takes only the descriptor.

The single-threaded executor uses a FIFO ready queue, virtual timers
and cooperative cancellation. Each live task reserves an 8 MiB stack
with a guard page, plus 33 pages for metadata and value storage.
[Project tests](#use-a-project-directory) and [explicit file lists](#test-selected-programs)
support scripted async entries. To select a task when checking or
generating locks, use `--project DIR --entry --async NAME`. The
`--c-api` profile excludes async entries.

For raw IR, put `--async NAME` first for a single module or immediately
after `--modules`, `--locked`, `--project` or `--project-locked`. Follow
the entry name with any input option in the `build` column. Put
`--print-result` last when needed.

```sh
bin/c100-ir --project-locked --async read --input-hex 2a --print-result \
    < build/reader.c100 3< build 4< . 5< build/reader.lock > build/reader.ll
```

## Build a C library

From a writable directory in the extracted installation, run

```sh
set -eu
mkdir -p build
printf '%s\n' 'module mathlib; pub i32 add(i32 x,i32 y){return x+y;}' > build/mathlib.c100
bin/c100 build build/mathlib.c100 --c-api --opt 2 -o build/mathlib
```

This creates a **new directory** containing `c100.h` and `libc100.so`
together. The library producer uses LLVM and GNU ld. Compiling a C
caller is a separate task. For example, with a valid `int32_t answer`
the inline call `c100_mathlib_add(40, 2, &answer)` returns status 0 and
stores 42. A checked failure returns its trap status and preserves the
previous output value.

By default the standalone command exports all public functions of the
**entry module** on Linux x86-64. Public functions in imported modules
can be called by C100 code but remain private to the library. Scalar
signatures use ABI 1 for the integer types, `bool`, `f32` and `f64`. ABI 2
adds [by-value records](seed-exports.md#direct-llvm-exports) declared
publicly in the entry module with up to 64 scalar fields. It also accepts
`slice<T>` and `slice_mut<T>` parameters over these records or scalars.
A `void` result omits the output pointer.

For example, build a library that takes and returns a record.

```sh
printf '%s\n' 'module ranges; pub struct Pair { i32 lo; i32 hi; }; pub Pair shift(Pair p,i32 n){p.lo=p.lo+n;p.hi=p.hi+n;return p;}' > build/ranges.c100
bin/c100 build build/ranges.c100 --c-api --opt 2 -o build/ranges
```

Include the generated `c100.h` in a C11 caller. The header checks record
layout and field types at compile time. The following call stores 3 and
5 in `p.field_lo` and `p.field_hi` on success. If either addition
overflows, the caller retains the original pair.

```c
c100_record_Pair p = {1, 3};
int status = c100_ranges_shift(p, 2, &p);
```

Pass a borrowed view as a pointer and a `size_t` element count. Only
shared views may overlap. The wrapper checks all ranges before reading
any input and publishes mutable views and results only on success.
View calls require Linux `mmap` and `munmap` for up to 8 MiB of private
staging space per invocation. See the [view limits and status codes](seed-exports.md#direct-llvm-exports).

Provide valid C objects and at least 8 MiB of available thread stack.
Depth and execution fuel limits still apply. The full graph must fit
the export profile. C100 allocation, arenas, parallel maps, async tasks,
C imports, returned views and unsupported aggregate signatures are
excluded. The command rejects `--print-result`. Optional
callback support still needs the separate callback headers and runtime.

Repeat `--export NAME` to select up to 64 distinct, public, non-generic
entry functions. For example, the following library exports `add` while
keeping the checked `first` helper private to the implementation.

```sh
printf '%s\n' 'module mixed; pub i32 add(i32 x,i32 y){return x+y;} pub i32 first(slice<i32> xs){return xs[0];}' > build/mixed.c100
bin/c100 build build/mixed.c100 --c-api --export add -o build/mixed
```

Unused generic functions are parsed without generating code. If a
public root function is generic, select only concrete exports. A public
wrapper can call a specialization such as `identity::<i32>(n)`. Each
concrete use is checked, including calls from private helpers.

The order of declarations in the header follows the source. Names match
exactly, including case. A missing, private, imported, qualified or
unsupported selection fails the entire build. Omitting a function from
the interface permits it to use supported internal types, including
tagged values. It cannot bypass type checking, mandatory proofs, graph locks
or backend restrictions. The same selectors are available to
`emit-llvm --c-api` on files and projects and to the commands below. A dependency pin identifies imports, so it can be reused for
different export lists. Supply the desired names on each invocation.

For file builds use `--root DIR` to select a local import directory
other than the entry file's parent. Create a dependency pin with
`bin/c100 lock FILE [--root DIR] -o PIN` and supply `--locked PIN`
to the build. Directory builds select `main.c100` as the library entry.
They do not require a `main` function. Use a lock directory as follows.

```sh
mkdir -p build/exports
printf '%s\n' 'module helper; import std.math; pub i32 value(i32 n){return math.clamp(n,0,42);}' > build/exports/helper.c100
printf '%s\n' 'module demo; import helper; pub i32 answer(i32 n){return helper.value(n);}' > build/exports/main.c100
bin/c100 lock --project build/exports --entry --c-api -o build/api-pins
bin/c100 lock --project build/exports --entry --c-api --verify build/api-pins
bin/c100 c-header --project build/exports --c-api --locked build/api-pins > build/proposed.h
bin/c100 build --project build/exports --c-api --locked build/api-pins -o build/demo
```

Inspect the export declarations before building a library with
`c-header --project DIR --c-api` or `c-header FILE --c-api [--root DIR]`.
Use the same `--locked`, `--export` and `--require-cert` arguments as the
build. The command checks the graph and replays required certificates
before printing the header. It does not invoke LLVM or the linker.
After review, use `build --c-api --c-declarations build/proposed.h` with
the same inputs to reject any change to the approved declarations.

Both forms use the normal project resolver and installed standard library.
The adapter snapshots the entry and supplied pin, generating a private
lock if none was supplied. It holds the import directory open and checks
the same pin during header and IR generation. Before publication it checks
the entry and supplied pin against the snapshots and validates the graph
again. When a certificate or reviewed header is required, the adapter
compares that evidence first and repeats the input checks after the
comparison. A change to the entry, pin or an import during this step
blocks the library, header, LLVM output or successful check. Keep the
input tree stable throughout the build. These checks cannot prevent a
write after the last read.

Raw `bin/c100-ir --c-api-header-project-locked` and
`bin/c100-ir --c-api-project-locked` take a regular entry file on standard
input, import and installation directories on descriptors 3 and 4 and
the lock **file** on descriptor 5. Existing raw `--c-api-header` and
`--c-api` remain single-module operations. In all four raw modes, pass
the selected names as separate trailing words **without** `--export`.
Use identical names, sources and dependency pins for the header and IR.

The adapter rejects LLVM code generation warnings and links one
position-independent object with a restricted export list. The C100
planner checks the ELF dynamic function symbols against the header
without loading the library.
The object, header, and combined header plus separator plus library
must each fit the 4 MiB stream limit. Inputs and the output parent must
use paths free of symbolic links. Use a trusted, stable directory tree
and tools. Linux procfs and openat2, GNU `cp`, `cmp`, `mkdir` and
`mv -nT` with Linux no-replace rename support are required. A failed
build leaves no partial directory. An existing destination, including a
concurrent creator, wins. This provides atomic visibility without crash
durability.

### Require certificates for a C library

Both `build FILE --c-api` and `build --project DIR --c-api` accept up to
16 `--require-cert NAME[@RULE] CERT` pairs with distinct unqualified function
names from the entry module. These names are independent of `--export`.
For example, require a proof of a private helper while exposing its
checked caller.

```sh
mkdir -p build
cat >build/interval.c100 <<'C100'
module interval;
#pure u32 middle(u32 a,u32 b)
    #requires(a <= b)
    #ensures(a <= result && result <= b)
{
    return a + (b - a) / 2;
}
pub u32 center(u32 lo,u32 hi) { return middle(lo,hi); }
C100
bin/c100 prove build/interval.c100 --certify middle -o build/middle.cert
bin/c100 build build/interval.c100 --c-api --export center \
    --require-cert middle@ordered-quotient-v1 build/middle.cert -o build/interval
```

The adapter uses GNU `dd` to take a bounded copy of each regular
certificate file. It replays each proof against the same private entry
and dependency pin used for the header and LLVM module. A missing,
malformed, oversized or stale proof stops the build before lowering.
The adapter compares the evidence again before publishing the directory.
As with sources and pins, keep the files stable through publication.

The standalone [proof checker](seed-certificates.md) accepts artifacts
up to 8 KiB for supported rules. An optional
[rule pin](#require-evidence-before-using-a-program) selects the exact
version of the root proof. The example checks a range claim for
`middle`. It leaves every runtime check in place, so passing reversed
bounds to `c100_interval_center` returns status 4 and preserves the
caller's previous result.

## LLVM optimization

The normal release setting `--opt 2` runs LLVM's `default<O2>` passes
on checked IR, then `llc -O=2`. It applies to standalone build, run and
native test commands, including projects, freestanding objects and C ABI
builds. To inspect the release pipeline or shorten the edit loop, use

```sh
bin/c100 toolchain
C100_OPT=off bin/c100 toolchain
C100_OPT=off bin/c100 run examples/modules.c100 --opt 2 --print-result
C100_REPORT_PIPELINE=1 bin/c100 run examples/modules.c100 --opt 2 --print-result
```

`C100_OPT=off` selects code generation alone, including on llc-only
installations. An unset or empty value selects the full pipeline.
Use `C100_LLC` to select a trusted executable. Otherwise the adapter
looks up `llc` on PATH. The C100 planner chooses code generation alone,
an explicit optimizer or the sibling of the resolved `llc`. For the
sibling lookup the executable must be named `llc` or have a suffix
starting with a hyphen and a digit. The adapter preserves that suffix,
so `llc-19` selects `opt-19` from the same directory. It never searches
the rest of PATH for a substitute. For a wrapper or a different layout,
set `C100_OPT` to the matching executable. Use absolute paths for both
tools to avoid any PATH lookup.

The adapter pipes each raw `--version` banner and a completion marker
to the planner. A failed command, an embedded NUL or a missing marker
invalidates the query. The planner reads the LLVM version from the
first line. Full mode requires identical version words, including
package suffixes. The planner emits a single JSON profile for both
reporting and the native cache key only after the selected tools pass
these checks. Use trusted installation directories and keep them stable.
Versions identify releases, and cannot authenticate executables.
An unavailable, mismatched or failing tool returns 2 without replacing
a previous output. The optimizer must successfully produce nonempty IR
before lowering. The driver requests no fast math or reassociation.

`toolchain` returns the selected level-2 pipeline as JSON. Set
`C100_REPORT_PIPELINE=1` for the same JSON on stderr after optimization
selection and any required passes, before each level-2 lowering. The
schema, level, pipeline, llc version and opt version distinguish the two
profiles. Preserve these fields with the target and exact tool identities
in external artifact cache keys. Synchronous application builds can use
[`--cache DIR`](build-cache.md#standalone-builds) to reuse a checked
artifact. Cached builds report the selected pipeline before lookup.
The live compiler manages its own objects independently.
The proof cache stores source evidence independently of optimization.
The default debug path, raw IR emission, live sessions and reproducible
compiler and tool rebuilds keep their previous policies. They need no
optimizer.

## Test the published library examples

From a trusted, stable installation, run `PATH='' bin/c100 test --examples`.
The C100 planner requires a checked reference to every public function
before starting any example. It checks each catalogue path against the
same filename rules as the installation scan. Only direct, visible
`.c100` children of `examples` with ASCII letters, digits, dots, underscores
or hyphens qualify. The planner chooses the entry and graph revision
for each file. The interpreter runs each selected installed file once,
in path order. The synchronous entry is `i32 main()`. Async
examples use `async i32 example()` with an empty input script and virtual
time. No application receives network or filesystem privileges.

The VM checks the graph revision again before entry. After the last
example, the planner compares a fresh discovery scan with the initial
catalog revision, ordered paths, entry names and graph revisions.
An edit detected during this final check suppresses the totals and
exits 2. Individual results already printed can refer to an earlier
snapshot. Keep the trusted installation stable for the whole run.
Sequential reads can miss transient edits and changes after the final
read. Revision hashes cannot authenticate untrusted sources.

The VM limits a run to ten million instructions and
ten thousand task dispatches. Each example also runs under the
[test process limits](#acceptance-cases). The planner checks the full
signed integer or trap report and the child status before counting
each result. A malformed response stops the run with exit 2.
A nonzero signed return or a trap fails
the example and testing continues. Missing coverage or a failed example
causes exit 1. Invalid or changed inputs and exhausted budgets cause
exit 2. Ordinary discovery never executes code.

## Test selected programs

Supply one to 256 source files in the order to run them. For example,
from the extracted installation, run

```sh
bin/c100 test examples/midpoint.c100 examples/modules.c100
bin/c100 test --async example examples/channels.c100 examples/clock.c100
bin/c100 test --opt 2 --root examples -- examples/modules.c100 examples/midpoint.c100
```

The default entry is a synchronous `i32 main()`. Use `--async NAME` for
a zero-argument task returning `i32` or `u32` in every selected file.
Each test starts with its own scheduler and a fresh copy of the same
`--input-hex HEX` script, empty by default. A batch accepts no stdin,
file or TCP input flags. The installed manifest requires a separate
invocation without these task options.

For one file, pass `--locked PIN` to check the exact import graph
before testing. Like the source bootstrap, this command uses the
interpreter by default. Supply `--opt 0` or `--opt 2` for native
execution. For example, run these commands from the installation root.

```sh
PATH='' bin/c100 test examples/modules.c100 --locked examples/modules.lock
bin/c100 test examples/modules.c100 --locked examples/modules.lock --opt 2
```

The pin covers one file even if several files import the same modules.
Use `test --project DIR --locked LOCKDIR` for a pinned suite. The planner
checks the file and pin identities and graph revision before and after
the test, with the same limits as [project tests](#use-a-project-directory).
A stale import fails the test with `E0304` before lowering. A changed
snapshot suppresses totals and exits 2. The installed test runner uses
the full result even for one file, so 256 fails the test.

To test [shared-memory workers](#run-a-scalar-map-on-shared-memory-threads)
on explicit files or a project suite, combine `--threads` with `--opt 0` or
`--opt 2`. For example, from a source checkout with the installed compiler
on PATH, run

```sh
c100 test --opt 0 --threads examples/parallel/batch.c100 examples/parallel/try_map.c100
mkdir -p build/thread-suite/tests
cp examples/parallel/try_map.c100 build/thread-suite/tests/cancel.c100
c100 lock --project build/thread-suite -o build/thread-suite-pins
c100 test --project build/thread-suite --locked build/thread-suite-pins --threads --opt 2
```

The first command checks two files. The locked suite checks cancellation
and recovery in one file. Each test has its own bounded process, even
when its maps use threads. Substitute `--serial` to repeat the same tests
on one worker. Omitting both flags preserves the process worker policy.
Do not combine a worker selector with `--async`, a manifest or
`--all-backends`. Without an explicit optimization level the planner rejects
the request before launching a test.

Success requires a clean translation, normal execution and a result of exactly
zero. The launcher pipes the complete result and process status to the
same C100 validator used by interpreted project tests. The selected
task mode comes from the launcher before any program output. The
validator checks the full decimal line, including 256 which would wrap
to a successful process status. It reports a nonzero value directly
from the checked bytes. Extra output, a missing value on success or
a value alongside a trap is a tool error. Only the interpreter can
report a source rejection during execution. The runner prints each path and
verdict to standard error along with compiler diagnostics or trap codes
and byte intervals. A failure in one program leaves the others eligible
to run. Each native program gets its own private temporary directory under
`TMPDIR` or the current directory. No executable is published.

The command prints the totals to standard output and exits with 0 when
all tests pass. A source rejection, nonzero result or trap gives exit 1.
A missing input, usage error or tool failure gives exit 2 and takes
precedence. Invalid options prevent the entire batch from starting.

For an unpinned list, the planner compares ordered source identities
and graph revisions before the first test and after the last. A file
missing at preflight cannot run. It contributes an input error if it
stays unavailable. A changed snapshot or an incomplete probe suppresses
totals and exits 2. Individual verdicts already printed on standard
error can refer to an earlier snapshot. Keep inputs stable throughout.
As with project checks, these sequential reads cannot detect every
transient edit or prevent changes after the final read.

Unpinned batches use native `--opt 0` by default. Pass `--opt 2` to
optimize the entire batch. By default each
file gets its own parent as the import root. Use `--root DIR` to share
one project directory, and `--` before paths beginning with a dash.
The planner validates the full list, preserves repetitions and emits
the steps for each test. This command does not discover files, run the
hosted acceptance harness, select stages, compare engines, enforce a
timeout or sandbox test code. Only execute trusted tests and tools.

## Inspect source and emit LLVM

The installed CLI accepts both `llvm` and `emit-llvm` for LLVM output.
The bootstrap spelling `c100 llvm FILE` selects the same standalone backend
and options as `c100 emit-llvm FILE`. The two compilers can produce
different LLVM modules for the same program.

Plain LLVM inspection accepts libraries without `main`, including imported
modules. Graph inspection checks any supplied lock before emitting output.
The raw stream modes are `--emit-llvm`, `--project-emit-llvm` and
`--project-locked-emit-llvm`.
The compiler checks the module and omits the process entry for a library.
Use `--c-api` for exported C symbols. The default raw stream, executable
builds, runs and `--print-result` still require an entry.

To inspect an async executable, select a zero-argument task with
`--async NAME`. It accepts the same scripted input as a build, including
an empty `--input-hex`. The task replaces the synchronous entry. Input
from a live file, socket or standard input is unavailable in this mode.
File locks and project locks apply before lowering. For the `read_one`
project above, select the same entry for LLVM inspection.

```sh
bin/c100 llvm examples/packets.c100 --async example --input-hex 2A --print-result
bin/c100 emit-llvm --project app --locked pins --async read_one
```

The single-input commands write their products to standard output.
They run only the installed planner and compiler. The command adapter
does not start a C compiler, optimizer, linker or application.

    bin/c100 tokens examples/midpoint.c100
    bin/c100 emit-llvm examples/midpoint.c100 --print-result

The `tokens` command accepts `--root DIR` so callers can share arguments
with the checker. It reports spans in the given file only. It does not open
the root, resolve imports or accept a lock.

For an application with imports, supply its root or a lock. With
`--project` the entry is `main.c100` and the lock argument is a directory.

```sh
bin/c100 emit-llvm examples/modules.c100 --root examples --print-result > modules.ll
bin/c100 emit-llvm --project demo --locked app-pins > main.ll
```

These modes emit the same application module that `build` passes to LLVM.
A stale pin fails before any IR reaches stdout. To inspect a
[freestanding project](freestanding.md#direct-stream-transforms), use
`--freestanding` and the same `--target` as the build. For example,
inspect the AArch64 packet parser from the freestanding walkthrough.

```sh
PATH='' bin/c100 emit-llvm --project build/parser --locked build/parser-pins --freestanding --target aarch64-linux-gnu > parser.ll
```

For a file, `--freestanding` resolves imports relative to its parent or
`--root DIR`. With a project, root or pin, `--transform` selects x86-64
and `--transform-aarch64` selects AArch64. These two flags select the
target themselves and exclude `--target` and `--freestanding`. Without
graph options they retain the raw single-input behavior.

For C interoperability, choose `--c-api` for exported symbols or
`--c-imports` for a hosted entry with foreign calls. No adapter source
or object is needed to inspect the module. For example, reuse the
[export project](#build-a-c-library) above.

```sh
bin/c100 emit-llvm --project build/exports --locked build/api-pins --c-api --export answer > api.ll
bin/c100 llvm build/exports/main.c100 --root build/exports --c-api --export answer > file.ll
cmp api.ll file.ll
```

With `--project`, `--root` or `--locked`, these commands snapshot the
entry and lock, then recheck the graph before printing the unoptimized
module. They use the same filesystem utilities as `c-header --c-api`.
Exports also accept `--require-cert` and recheck the supplied evidence.
A certificate request always selects graph inspection. Without a graph
option or certificate, the file forms retain raw stream behavior.
Use `c-header` with the same paths and export options for declarations.

## Own a loopback connection

Use `--linux-loopback` to build or run a file or project application with
the narrow Linux socket and file interface. The
[loopback walkthrough](seed-platform.md#use-a-project-entry) shows how
to lock the application, verify its dependencies and grant a read-only
file. Programs that import `linux_peer` can also request one
[outbound TCP connection](seed-platform.md#one-outbound-tcp-peer) to a
numeric endpoint. Use `run FILE --linux-loopback --tcp-peer PIN` or
`run --project DIR --linux-loopback --tcp-peer PIN`. A lock alone grants
no peer. Programs that import `linux_incoming` can use `--tcp-listen PIN`
instead to [accept one inbound TCP connection](seed-platform.md#one-inbound-tcp-connection).
For a [bounded sequence of accepts](seed-platform.md#bounded-plaintext-tcp-listener),
import `linux_next` and `linux_stop` and use `--tcp-serve PIN COUNT` with
a decimal limit of 1 through 64. Both listener grants permit connections
from any client that can reach that local endpoint.
Programs that import `linux_query` can use `--dns-query PIN HOST A` or
`--dns-query PIN HOST AAAA` for [one DNS question](seed-platform.md#one-explicit-dns-query).
Programs importing `linux_udp_peer` can use `--udp-peer PIN` for
[one connected UDP socket](seed-platform.md#one-connected-udp-peer).
These grants exclude each other, file input, tasks, caches and TLS.
No foreign adapter or C compiler is needed. For TLS, use the separate
[OpenSSL 3 profile](seed-tls.md#use-a-project-entry) and explicit certificate grants.
For an [outbound TLS client](seed-tls.md#outbound-tls-client), use
`--linux-loopback-tls --tls-peer CA HOST PIN` on a file or project
`run`. This grants one numeric destination under the specified trust
file and DNS identity. For [offline revocation checks](seed-tls.md#offline-revocation-checks),
import `linux_dial_crl` and use `--linux-loopback-tls --tls-peer-crl BUNDLE HOST PIN`.
Supply trusted CA certificates and current signed CRLs for the whole
chain in one local PEM file. For an [outbound mutual TLS client](seed-tls.md#mutual-tls-client),
import `linux_mtls_dial` and run with
`--linux-loopback-tls --mtls-peer CA HOST PIN CHAIN KEY`. The additional
paths grant a client identity for that peer only. The provider must
report a client signature before application I/O.
For [one inbound TLS connection](seed-tls.md#inbound-tls-listener),
use `--linux-loopback-tls --tls-listen CHAIN KEY PIN` with a matching
server certificate chain and private key. For [mutual TLS](seed-tls.md#mutual-tls-listener),
import `linux_mtls` and use
`--linux-loopback-tls --mtls-listen CHAIN KEY CA PIN` with a dedicated
file of trusted client issuers. This grants one connection to a client
whose certificate verifies against those roots. For
[one named client](seed-tls.md#named-client-authorization), import
`linux_mtls_name` and use
`--linux-loopback-tls --mtls-name CHAIN KEY CA NAME PIN` to require an
exact DNS SAN on the verified client certificate. For [up to 64 sequential
sessions](seed-tls.md#bounded-tls-listener), use
`--linux-loopback-tls --tls-serve CHAIN KEY PIN COUNT` and import
`linux_tls_next` and `linux_tls_stop`. For [repeated client authentication](seed-tls.md#bounded-mutual-tls-listener),
use `--linux-loopback-tls --mtls-serve CHAIN KEY CA NAME PIN COUNT` with
`linux_mtls_next` and `linux_mtls_stop`. Each admission requires the same
verified client DNS SAN. The client must verify the
server identity. Only the mutual TLS grants authenticate clients. These
grants work after `build` when launching the matching program directly.

## Replay a numerical counterexample

The standalone installation includes two experimental C100 source
modules for evaluating binary32 and binary64 operations on unsigned
IEEE words. Run them from the extracted package root.

```sh
bin/c100 eval tools/ieee.c100 add32 1065353216 1065353216
bin/c100 eval tools/rounding.c100 --root . replay_product 64 1 17179869185 \
    4649966615260037120 4649966615260037122 4693313761673478146
```

The first command adds two binary32 ones and prints the word
`1073741824` for two. The second recomputes a rounded binary64 product
and prints `1` because its exact error exceeds 1/17179869185. Changing
the last word by one produces `-2` for invalid evidence. Packaging
requires both replay results. These are integer reference calculations.
They do not certify a compiled application or change the numerical profile.

## Check a certificate

    mkdir -p build
    bin/c100 prove examples/midpoint.c100 --certify midpoint -o build/mid.cert --json
    bin/c100 replay-proof examples/midpoint.c100 midpoint build/mid.cert --json

Issuance snapshots the input, produces a candidate and checks it
independently before publishing it. The C100 planner requires a complete
replay report for the requested function, including on a
[proof cache hit](seed-certificates.md#reusing-checked-lemmas).
Failed checks preserve an existing file. Both commands accept
`--root DIR` and `--locked PIN` for projects.
The selected function belongs to the entry module. The checked graph
may include local and installed imports. Both commands can report the
checked obligations and the trust boundary in JSON. The [proof guide](seed-certificates.md)
describes the exact proposition and the raw stream format.

For `replay-proof FILE`, the planner checks the requested function,
the proof rule and its profile, any exact rule pin, and the scope and
trust fields. The checker reconstructs the proof from source and the
evidence file. Before printing a success, the command reopens the evidence
and requires an identical second replay report and matching graph
revisions before and after both replays. This works with an empty
`PATH` and no temporary files. A rejected proof returns status 1.
Both replay passes require empty stderr for success. A malformed or
inconsistent response returns status 2 without a report.
Use stable inputs. Matching reports do not guarantee byte-identical
evidence, or detect reverted edits or edits after the last read.

For the application entry, use
`prove --project DIR --entry --certify FUNCTION -o CERT` and
`replay-proof --project DIR --entry FUNCTION[@RULE] CERT`. Both
accept `--async NAME` and `--locked PINS`. These commands check the
entry and its dependency graph before accepting evidence for the
specified function. Issuance accepts `--strict`, `--proof-cache DIR`
and `--json`. See the [async entry example](seed-certificates.md#certificates-for-a-project-entry)
for the distinction between the entry and the proof target.

To audit a complete module, run
`bin/c100 prove examples/midpoint.c100 --certificate-coverage --json`.
The [inventory](seed-certificates.md#scanning-a-module) lists declarations
that have no supported proof as well as the claims that passed replay.
It accepts `--root DIR` and `--locked PIN` and needs no external tools.

### Prove a project entry or scan a test suite

From a checkout containing `examples/project`, use the standalone compiler
to analyze the application without running it. The first command below
checks `main.c100` and its imports. The second inventories replayable
claims in the test suite and its project-local dependencies.

```sh
PATH='' bin/c100 prove --project examples/project --entry --json
PATH='' bin/c100 prove --project examples/project --certificate-coverage --json
```

Place `--entry` immediately after the directory. The default entry is
a synchronous `i32 main()`. For an async application, add `--async NAME`
to select a zero-argument async function returning `i32` or `u32` in
`main.c100`. For example, from the extracted installation run

```sh
mkdir task-proof
cp examples/async.c100 task-proof/main.c100
bin/c100 lock --project task-proof --entry --async answer -o proof-pins
PATH='' bin/c100 prove --project task-proof --entry --async answer --locked proof-pins --timeout 5000 --json
```

The compiler checks the selected declaration on each pass and inventories
the entire graph without running any task. A missing or incompatible
task fails with `E0400` even when the entry also declares `main`.
Suite coverage accepts no task selector.

Add `--strict` to block every undecided or refuted obligation. Add
`--timeout 0` to exercise an exhausted analysis budget. These options
can be combined in either order for a file or a project entry.
For example, `bin/c100 prove examples/midpoint.c100 --strict --timeout 0 --json`
reports the blocked obligations and exits 1. File proofs use the same
two-pass check for this combination, including files without a `main`
and installed standard modules. The ordinary inventory keeps runtime
guards on optional unknowns. It does not issue a certificate.

For a file inventory, `bin/c100 prove examples/midpoint.c100 --strict --timeout 5000 --json`
allows five seconds of process CPU time for symbolic analysis. Use a
canonical decimal number of milliseconds from 0 through 9223372036854775807.
Parsing, mandatory checks, numerical verification, rendering and graph
revalidation fall outside this budget. It does not bound wall time.
Project entry inventories accept the same budgets with or without
`--async NAME`. A single budget covers the complete entry graph, including
imports and uncalled functions. Both passes validate the entry selector
and any supplied `main.c100.lock`. If a dependency or pin changes and
the replay no longer matches, the command suppresses the entire report
and exits 2. An initially stale pin still returns `E0304` and exits 1.
Certificate issuance, certificate replay and coverage reject time budgets.

The first traversal samples Linux `CLOCK_PROCESS_CPUTIME_ID` before
symbolic analysis and at decision points, including after checking
supported predicates. An expired, unreadable or decreasing sample or
elapsed time beyond the clock adapter's 2147483646 ms range latches a
timeout at the affected decision. Earlier verdicts stand. The second
traversal uses the first timed-out poll number (or zero for no expiry),
so independent timing jitter cannot change the cutoff. Publication
requires byte-identical reports and complete source graphs from both
passes. The poll number is private and cannot be supplied as a CLI
budget. Proof strength and the analysis cost per decision can differ
between compilers, so a given positive budget need not expire at the
same obligation as in stage zero.

A zero budget sets the JSON `timeout` flag and adds `(timeout)` to the
text summary only when the verifier consults the exhausted budget.
For example, `module simple; i32 zero(){return 0;}` reports zero
obligations and `"timeout":false`. A branch or a precondition can
require a decision even when no obligation is emitted. Unsupported
predicates also consult the budget and retain their own classification.
The flag describes the analysis of the entire graph, including imports.

Omit `--json` on an entry or file proof for a line per obligation, with
its source location, verdict and enforcement, followed by totals. A
completed strict report with blocked obligations goes to standard output
and exits 1. An earlier source failure goes to standard error without a
summary. Both forms of text proof use the two-pass input check described
below and can run with an empty `PATH`. Certificate coverage requires JSON.

JSON entry proofs include the graph revision, source filenames and file-relative
byte spans, including failures inside imported modules. A strict report
lists up to 100 blocked diagnostics and specialization notes. This limit
does not cap the obligation count. If source checking or a mandatory
proof fails before inventory generation, the JSON contains diagnostics
without an inventory. If the local theorem checker refutes a `#prove`
statement, `"partial":true,"refuted":1` counts that one decision. The
checker stops there. An unresolved assertion does not count as a
refutation. A lock authenticates dependencies only. Both entry
proofs and coverage scans reject C imports with `E0600`, even with a
valid lock.

For a locked entry use `--locked PINS` with the directory from
`lock --project DIR --entry [--async NAME] -o PINS`. The coverage command instead
uses the suite pins from `lock --project DIR -o PINS`. Every test root
needs its own lock, even if it shares a file with another root.
See [project coverage](seed-certificates.md#scanning-a-project) for
row selection and exit statuses.

Both commands verify the graph twice and compare the exact source
bytes and reports before publication. This includes installed imports.
The coverage command also checks the root list and physical source
identities. Both passes must fit together in the 8 MiB private pipe
input, including repeated dependencies, framing and reports. Coverage
allows up to 16,384 module occurrences per pass. Each pass uses five
bytes per root to check completeness, plus one byte per installed module
and one per function row. Keep the source and pins stable throughout. A difference between passes or a capacity
failure discards the report and exits 2. No compiler, solver, cache
or temporary directory outside the installation is required.

### Prove one finite input domain

```sh
printf '%s\n' 'module demo; #pure u8 next(u8 x) #requires(x<255){return x+1;}' > build/next.c100
bin/c100 prove build/next.c100 --exhaustive next --strict --timeout 5000 --json
```

This checks all 256 bit patterns. The entry requirement excludes 255,
leaving 255 admitted inputs. The command takes a synchronous `#pure`
function defined in the root module with integer or Boolean arguments
totaling at most 16 bits, and a void, integer or Boolean result. A
function with no arguments has one input. The entire graph must pass
mandatory checking and fit the direct VM profile. File commands accept
`--root` and `--locked`. File JSON mode uses the proof snapshot utilities
and scratch space. File text mode works with an empty `PATH`.

To verify the same function in a project, put it in `main.c100` alongside
the application entry. For example, continue with the file above.

```sh
mkdir build/finite
cp build/next.c100 build/finite/main.c100
printf '%s\n' 'i32 main(){return 0;}' >> build/finite/main.c100
bin/c100 lock --project build/finite --entry -o build/finite-pins
bin/c100 prove --project build/finite --entry --exhaustive next --strict \
    --locked build/finite-pins --timeout 5000 --json
```

The project command checks `main` or the entry selected by `--async NAME`.
It executes only the pure function named by `--exhaustive`.
The project supplies the import root. Both text and JSON modes use a
private copy of the entry and `PINS/main.c100.lock`, generating a private
lock if `--locked PINS` is omitted. They need scratch space, the proof
snapshot utilities and GNU `stat`. A stale supplied lock fails before
enumeration with E0304. The command rechecks the entry and imports after
enumeration and compares the original source, pin and tool identities
before returning a verdict, including a strict counterexample.

The VM performs the enumeration once. Before printing either format, the
C100 planner checks the complete worker report against the requested
target and strictness, worker exit status and a fresh check of the graph
revision. It checks domain size and trial counts for consistency with the
verdict. A witness must match the graph, target, fuel and final trial's
bit pattern. A strict refutation must also match the diagnostic's trap
and span. The VM remains responsible for the signature and execution of
each input. Project commands and file JSON mode also compare the source
and any supplied lock with their snapshots. Keep inputs stable through
the command. A malformed report or a detected change discards the
result and exits 2.

The first argument occupies the low bits. Only a failure of the target's
own requirement at the outermost call filters a bit pattern. A failing
nested requirement is a counterexample. Each call has 100,000 direct VM
instructions and the usual VM storage and frame limits. The worker checks
its process CPU time before each input. The default is 5,000 ms. Supply
canonical nonnegative decimal milliseconds up to 9223372036854775807.
Zero permits no inputs. A clock error or an elapsed time beyond the
timer's 2,147,483,646 ms range also stops the enumeration as timed out.

| Status | Meaning | Strict exit |
| --- | --- | --- |
| `proved` | Every admitted input completed and at least one was admitted | 0 |
| `refuted` | A program trap occurred on an admitted input | 1, E0701 |
| `infeasible` | Every input failed the target's entry requirements | 1, E0700 |
| `unknown` | A deadline, resource limit or incomplete search prevented a decision | 1, E0700 |

Without `--strict`, a successful report exits 0 for all four outcomes.
Read `status` to decide whether the function was proved. Invalid targets
and invocation errors exit 2. A witness uses `direct-vm-1` with the
graph revision, function, fuel, arguments, trap and file-relative span.
A resource witness can point to a different instruction than in stage
zero. The direct VM does not report stage-zero path hashes or memory
accounting. Reproduction uses `eval` on the same graph. No native
execution or certificate issuance occurs. The separate `exhaustive`
campaign command keeps its coverage, fuel and exit conventions.

### Require evidence before using a program

    bin/c100 check examples/midpoint.c100 --require-cert midpoint build/mid.cert
    bin/c100 build examples/midpoint.c100 --require-cert midpoint@ordered-quotient-v1 build/mid.cert -o build/app
    bin/c100 run examples/midpoint.c100 --require-cert midpoint build/mid.cert
    bin/c100 live examples/midpoint.c100 --require-cert midpoint build/mid.cert

Use `NAME@RULE` with `--require-cert` or `replay-proof` to require an exact
[rule version](seed-certificates.md#supported-rules) on the root function.
The checker reconstructs the rule and verifies the whole proof. A matching
dependency alone cannot satisfy the request. Successful pinned replay
reports `requiredRule` alongside `rule`. Unknown names for rules and duplicate
requests for a pinned function are usage errors, even if one request has
no pin. Issuance takes a plain function name.

The installed driver also requires a complete matching replay report
before continuing an ordinary guarded check, build, run, test campaign
or C API export. This catches a missing or mismatched report from a
worker, including a successful exit with output for a different function.
The checker remains trusted to reconstruct the goal and verify the proof.
Live sessions perform their own replay inside the worker.

To [pin the exact checked values](seed-certificates.md#pin-the-exact-checked-values),
append `=PARAMETERS` to a supported rule. For example,
`digit@byte-predicate-v1=00000000000000000000000000000000000000000000000003ff000000000000`
requires exactly the ten ASCII digits. A valid new certificate accepting
an additional byte still fails that policy.

Ordinary check, build, run, fuzz and exhaustive commands accept up to
32 requirements. [C library builds](#require-certificates-for-a-c-library)
accept up to 16 distinct names. For issuance and guarded commands the adapter uses
`cp -P` to snapshot the entry and any supplied lock in private storage.
Without `--locked`, it generates a temporary project lock. Every replay
and the consuming check, translation or VM campaign must match that
same import graph byte for byte. A proof covers only the named
proposition. Runtime checks stay enabled.

Guarded JSON checks, native builds and runs use GNU `dd` to snapshot
bounded regular certificate files. A guarded JSON check compares the
root, lock, imports and proofs again before reporting success. For native
commands the driver replays proofs before a cache lookup and compares
the inputs again before publication or execution. Reusing machine code
never skips proof replay. For ordinary executable builds and runs, the
final graph check follows the certificate comparisons for both file and
project entries. Keep inputs stable throughout. This sequence cannot
detect changes to an input after its last read.

A `live` session accepts one requirement, including for a
[project entry](#require-a-certificate-on-each-project-reload). It opens both paths
at startup and on each accepted reload request. It checks the candidate with fresh
evidence even when the program bytes have not changed. Missing, stale,
redirected or malformed evidence prevents publication. The previous
revision and handles stay available. Changes to files between reloads
do not revoke an already published revision.

For [native live execution](seed-live-native.md), launch
`bin/c100 live FILE --native /absolute/llc /absolute/ld` with regular
executables. Calls from the command line accept scalars. Internal calls
can also pass and return records and nested `Option` and `Result` values.
Both live engines support [thin callbacks](seed-live-native.md#thin-functions)
with named or inline signatures inside tagged values, including tagged
fields in records.
Add `--require-cert NAME CERT` to replay evidence at startup
and on each reload before invoking the backend or linker. This also
checks changes to the certificate alone. A compatible body edit compiles changed functions, reuses
unchanged machine code and links a new static image. Edits outside all
declarations can avoid both compilation and linking. A failed tool or
rejected edit preserves the running image.

## Time edits to the compiler

From the root of a standalone installation, run

```sh
bin/c100 bench compiler/seed.c100 --replace '48 <= c' '49 <= c' \
    --samples 21 --warmup 2 --call digit 48
```

This changes the first decimal digit recognized by the lexer. The
original returns 1 and the edited version returns 0. No edit is written
to the input file. The installed C100 planner copies the unchanged
prefix and suffix around exactly one occurrence of the requested bytes.
It counts overlapping matches. Both strings must be nonempty, distinct
and at most 65,536 bytes. The source, both strings and three framing
bytes must fit in 4 MiB. A source containing NUL is rejected.

Select a synchronous function returning an integer or Boolean in
the entry module. Pass up to 64 integer or Boolean arguments.
The planner checks their syntax. The interpreter checks types and ranges.
Choose 1 to 256 samples and 0 to 64 warmups. The defaults are 30 and 3
respectively.

The C100 planner selects a file, rooted file or project benchmark and
its interpreted or native engine. Either `--root` or `--locked` selects
the rooted mode for a file. The planner emits the sample and warmup
counts together with a lock indicator for rooted files and projects.
The indicator is one when the caller supplied the lock. It stays zero
when the adapter creates a private lock from the original graph.
The adapter forwards these decimal fields and takes paths, the function
name and argument values from the original argument vector.

For an interpreted benchmark, you can also select a zero-argument
async function returning `i32` or `u32`. For example, from the source
checkout with the installed compiler on PATH, run

```sh
c100 bench examples/async.c100 --replace 'identity(22)' 'identity(23)' \
    --samples 10 --warmup 1 --call answer
```

The results must be 42 and 43. Each call runs in a fresh worker with
an empty input script and virtual time starting at zero. The execution
interval includes scheduling the root, draining its children and
collecting the result. A trap in any awaited task aborts the run.

Interpreted file and project benchmarks can use [async callbacks](seed-async.md#named-async-callbacks)
inside the program, including imported aliases and inline signatures.
For the `pipeline` example in that section, replacing `op(20)` with
`op(21)` changes the result of `answer` from 42 to 44. The pending task
keeps its original target when the callback is reassigned. Select a
root function by name. The benchmark interface does not pass or return
function handles or expose task commands. Native benchmarks still
require synchronous programs.

The compiler first checks and calls the edited and original modules
independently with reuse disabled. For native runs it also checks both
cold values against the interpreter outside the timed interval.
Then it alternates reloads, starting
with the edit. Warmups also alternate. Every call must agree with the
clean return type and all scalar result bits for that revision. Failed
checks, incompatible declarations, traps and inconsistent results
abort the benchmark with exit 2 and no partial timing report.

The JSON fields `results` and `cold_us` list the original then the edit.
`times_us` runs from immediately before reloading the private file
through the first completed call. `ready_us` stops at checked publication
in the same sample. This includes file reads and child process startup.
Initial CLI startup, snapshot preparation, comparison and report writing
are outside the timer. `p50_us` and `p95_us` use nearest ranks over the
measured `times_us` values. `reused` reports skipped bodies per edit and
`totals` sums only measured iterations. `peak_rss_kib` is the larger of
the compiler's own and its largest waited child's high-water marks.
Concurrent memory use can be higher.

`phase_totals_us` partitions the sum of all measured `times_us` entries.
These are elapsed microseconds including scheduling delays. Cold runs
and warmups contribute nothing to the totals.

| Field | Work measured |
| --- | --- |
| `snapshot` | Launch checking worker, load source, compare with previous bytes |
| `lex` | Validate bytes and scan tokens |
| `declarations` | Select the profile, check declarations, signatures and constants |
| `plan` | Match reusable functions to the prior image |
| `bodies` | Resolve calls and check or relocate function bodies |
| `finish` | Finish specialized and lifted bodies, effects and proof checks |
| `publish` | Check compatibility, reap worker and publish checked snapshot |
| `execute` | Look up the target, run the first call and collect its result |

The `body_totals_us` breakdown sums to the `bodies` phase above.
`resolve` includes deferred signatures, call resolution and instantiation.
`relocate` measures successful reuse from the first copying step through
instruction and source span relocation. `check` covers the rest of the
body pass, including fresh checks, setup and reuse eligibility checks.
The benchmark reads the clock twice per relocated function. Clock
overhead and any descheduling are included. Microsecond resolution
can round short intervals to zero. Interactive sessions skip this timing.

For native runs, `native_totals_us` sums to the `native` phase.
`prepare` covers patch planning, emission and the IR write. `llc`
covers object generation. `merge` measures the relocatable link with
the previous generation. `link` includes sealing the object, linking
the executable and sealing that image. `probe` verifies the revision
before publication. These durations include process startup and wait
time. A generation that reuses every definition reports zero for all
four tool and probe intervals. An exact hit can skip preparation too.

The [compiler edit comparison](../bench/live-words.md) measures exact
source comparisons and lists the remaining costs of unchanged bodies.

The raw two-file protocol may receive identical sources. In that case
an exact hit skips compilation and charges the full reload to `publish`.
The public command requires a distinct edit.

Before publishing any file report, the CLI compares the entry against
the original bytes. A save during the last native link can therefore
invalidate the entire run. The shell adapter uses `cp`, `cmp`, `cat`,
`mktemp` and `rm`. The compiler uses Linux CLOCK_MONOTONIC and
getrusage. No external timer, language runtime
or code generation tool is required for the interpreter. Certificate guards
are available for [files](#guard-a-file-benchmark) and
[projects](#require-a-certificate-during-project-benchmarks).

### Time edits to a file with imports

Without `--root` or `--locked`, the file command reads a single module.
Use `--root DIR` to grant access to local imports. The file can be
outside that directory and does not need a `main` function. A file lock
is one regular file, named by `--locked PIN`. With just a lock, local
imports resolve under the entry's parent. Standard modules come from
the installation. For example, in a standalone installation run

```sh
bin/c100 bench examples/modules.c100 --root examples --locked examples/modules.lock \
    --replace 'return 0;' 'return 1;' --samples 2 --warmup 0 --call main
```

The original returns 0 and the edit returns 1. The file report omits
the `project` object. Add `--native LLC LD` with absolute tool paths
before the sample and warmup options to measure native reloads.

The file worker opens the actual entry beneath its parent and resolves
imports independently beneath the granted root. It uses the same
private graph lock for both cold revisions, warmups and measured edits.
Without an explicit lock, the CLI first captures one from the original
graph. Changing import edges, replacing a transitive dependency or
presenting a stale lock invalidates the run. File trials share the
[project revalidation checks](#time-edits-to-a-project-entry) below.
Only functions declared in the entry can be called directly.

### Time edits to a project entry

Run these commands from a checkout containing `examples/project`.
Set `C100_HOME` to the extracted standalone installation. Choose a new
directory for `reviewed-pins`.

```sh
"$C100_HOME/bin/c100" bench --project examples/project --replace '== 42' '>= 42' \
    --samples 5 --warmup 1 --call main
"$C100_HOME/bin/c100" lock --project examples/project --entry -o reviewed-pins
"$C100_HOME/bin/c100" bench --project examples/project --replace '== 42' '>= 42' \
    --locked reviewed-pins \
    --native "$(realpath "$(command -v llc)")" "$(realpath "$(command -v ld)")" \
    --samples 5 --warmup 1 --call main
```

The edit applies only to `DIR/main.c100`. Select a scalar or interpreted
async function declared in that entry, which must also have a synchronous
`main`. Imported helpers can be called by the project. They cannot be
selected directly with `--call`. The project's build scripts and test
files are never run.

Every run takes a private copy of `PINS/main.c100.lock` or generates a
private lock from the original graph. The original and edited entry
bytes remain in private files. Each reload opens the actual entry for
identity checks, reads the selected overlay, resolves imports under the
granted project and installation roots and compares the graph to the
same lock. A change to the import list or a dependency invalidates the
run. Before publishing timings, the launcher checks the graph again and
uses `cmp` to compare the entry and any supplied lock with their initial
bytes. Keep the project and installation stable during measurement.
These checks do not provide filesystem isolation or detect a transient
change restored between checks.

The JSON `project` object includes `entry`, `locked` (whether the caller
supplied the pin directory), a `requirements` list (empty by default) and
`result_bits` for the original and edited calls. Each hexadecimal value
uses the declared result width, zero extended to 64 bits. For example,
`i32` −1 is `00000000ffffffff`. Both cold native results must also
match a fresh execution in the checked interpreter outside the timed
interval. All warmups and samples compare the type and complete return
value with their own cold result.

Project `snapshot` time includes opening the physical entry and the
private entry overlay. Dependency reads, lexing of imports and lock
verification are included in `declarations`. Both unguarded engines can reuse
[unchanged scalar bodies](#reuse-scalar-bodies-across-imports).
Native code has a separate reuse check. Lock preparation, final
validation and report publication are outside the timed intervals.

### Guard a file benchmark

Pass one `--derive-cert NAME[@RULE]` or `--require-cert NAME[@RULE] CERT`
before `--call`. For example, from a standalone installation, run

~~~sh
bin/c100 bench examples/midpoint.c100 --derive-cert midpoint@ordered-quotient-v1 \
    --replace ' / 2;' ' / 4;' --samples 5 --warmup 1 --call midpoint 40 48
~~~

The call returns 44 on the original and 42 on the edit. This checks a
new proof for each version. To require an existing claim, use
`--require-cert` with a certificate that is valid for both versions.
Neither option rewrites the source, pin or certificate.

A guard selects a private locked graph even without `--root` or
`--locked`. The import root defaults to the source directory. The entry
keeps its actual file name and can be outside an explicit root. Both
execution engines apply the same [proof checks as projects](#require-a-certificate-during-project-benchmarks).
A failed proof suppresses the report. After timing, the launcher
rechecks the graph, entry, any supplied lock and the supplied certificate.
If the contents changed, it discards the measurements.

Guarded file reports add a `file` object with `locked`, `requirements`
and `result_bits`. The lock flag describes a caller-supplied pin.
The report omits local paths and proof bytes. Unguarded file reports
keep their original fields.

### Require a certificate during project benchmarks

Use one `--require-cert NAME[@RULE] CERT` before or after the replacement
pair and before `--call`. This example uses a fresh directory and the
[shipped midpoint](../examples/midpoint.c100). Both caller revisions
satisfy the same claim.

```sh
mkdir quotient
cp examples/midpoint.c100 quotient/main.c100
"$C100_HOME/bin/c100" prove quotient/main.c100 --certify midpoint -o midpoint.cert
"$C100_HOME/bin/c100" bench --project quotient \
    --require-cert midpoint@ordered-quotient-v1 midpoint.cert \
    --replace '40, 44) == 42' '42, 44) == 43' --samples 5 --warmup 1 --call main
```

The selector identifies a function declared in the entry. The called
function can be different. Both VM and native benchmarks replay the
same supplied bytes against the current graph on each cold check, warmup
and timed reload. The VM also supports an asynchronous call. The guarded
function is always checked afresh. Unaffected scalar bodies can be
[reused around a closed quotient](../bench/guarded-reuse.md). Native
code can be reused after successful replay. Changing the divisor with
`--replace ' / 2;' ' / 4;'` invalidates this certificate and aborts the
run with exit 2 and no timing report.

The launcher uses `dd` to take a bounded private copy and compares a
second read with the copy before printing results. Evidence must be a
regular file of at most 8192 bytes. Missing, oversized, symlinked, stale or
incompatible evidence aborts the run. As with lock checks, a transient
external change restored between reads is outside this guarantee.

To measure a change in the claim itself, use `--derive-cert NAME[@RULE]`
without a proof file. Each cold call, warmup and measured edit constructs
evidence from its own checked graph, serializes at most 8192 bytes in the
worker and replays those bytes before publication. This example uses
the same directory and calls the changed function directly.

```sh
"$C100_HOME/bin/c100" bench --project quotient \
    --derive-cert midpoint@ordered-quotient-v1 \
    --replace ' / 2;' ' / 4;' --samples 5 --warmup 1 --call midpoint 40 48
```

The original returns 44 and the edit returns 42. The guard applies to the
selected function. The command does not execute the example's `main`
or establish its assertion for the edited divisor. A parameter pin,
such as an exact byte predicate, must hold on both versions. A missing
or stale supplied file never triggers derivation. A benchmark accepts
one requirement. Project options can precede or follow the replacement
pair and must appear before `--call`.

The project report includes one `requirements` object with `function`,
`evidence` set to `supplied` or `derived` and, when specified, `requiredRule`
including any policy parameters. It omits the artifact path and proof
contents. `totals.certificate_replays` counts measured samples only.
The `snapshot` phase includes loading any private proof file. The
`finish` phase includes construction when requested and always includes
replay for guarded trials.

### Measure native patches

Supply absolute paths to LLVM llc and a trusted GNU ld or [ELF LLD](seed-live-native.md#select-elf-lld-for-a-session)
immediately after the replacement pair. For example, use this from a standalone installation.

```sh
bin/c100 bench compiler/seed.c100 --replace '48 <= c' '49 <= c' \
    --native "$(realpath "$(command -v llc)")" "$(realpath "$(command -v ld)")" \
    --samples 5 --warmup 1 --call digit 48
```

This uses the [native live profile](seed-live-native.md). Tools are
pinned for the session. Both reference calls compile independent
complete images. The measured iterations alternate the two inputs,
patch the previous successful object and run the resulting executable.
The driver checks the type and result bits on every call. A trap,
failed edit, rejected tool or bad result stops the run without a report.
The original file stays untouched.

The engine name is `standalone-native`. The totals add
`native_emitted` and `native_reused` for ordinary definitions and
concrete instances in the measured patches. These counts are independent of checker reuse.
The additional `native` phase covers the native profile and dependency
checks, emission, machine code generation, linking and startup probe.
The remaining compatibility and publication work stays in `publish`.
Startup of the first user call is in `execute`. Peak RSS now includes
waited backend and linker descendants. See the [full compiler
measurements](../bench/native-compiler.md).

## Keep a checked program running

```sh
bin/c100 live examples/midpoint.c100
```

After the first JSON line, send one command per line on standard input.
For example, try these commands in order.

```text
handle midpoint
definition @1 1
callers @1 1
call @1 40 44
call midpoint 44 40
status
reload 1
quit
```

The handle selects the same declaration across compatible edits. The
first call returns 42 and the second reports T0004. Edit the file before
`reload 1` to try a new body. Reloads require the last published revision.
A successful reload increments it. The session keeps the previous code
and revision on a stale request, missing file, checking error, failed
proof or incompatible interface. A second command, `step NAME`, calls
an i32-to-i32 function with a signed state initially zero. Only a
successful step replaces the state. Use the integer and boolean argument
syntax of `eval`. A line is limited to 32,767 non-redundant bytes.

In an interactive [native live session](seed-live-native.md#ordered-map-calls),
use `call NAME --pool [ARG ...]` or `step NAME --pool` to allow a private
process pool for that invocation's parallel maps. Use `--threads` in
the same position for fresh Linux threads per batch. Put the selected
flag before `--bits` for floating-point values. Omit both for serial replay.

Use `definition NAME [REVISION]` or `definition @HANDLE [REVISION]` to
locate a function in the published file or project entry. The response
includes the handle, parameter count (`arity`), `async` flag and two
zero-based, half-open byte ranges. `start` and `end` span the declaration
as in `index`. `nameStart` and `nameEnd` span its identifier. A supplied
revision must match the published one or the request returns
`stale revision` without ranges. Apply these offsets only to source
from that revision. An unpublished edit may already be on disk.

Use `callers NAME [REVISION [CURSOR]]` or substitute a handle for the name
to find direct callers. For example, `callers @1 1` finds the call to
`midpoint` from `main`. The `callers` array lists up to 16 declarations
in source order. Each row includes the caller's handle, the same four byte
offsets as `definition` and a `calls` count of direct call instructions in
the checked body. A loop contributes one per static site, regardless of
its trip count. Function values and indirect invocations do not count.

If `next` is a number, repeat the query with the same target, the response
revision and that number as the cursor. A final page has `"next":null`.
A successful reload expires older cursors. A rejected edit leaves the
published revision and its pages available.

Both queries read the checked image without reopening files, running
the function or advancing a suspended task. They work in interactive
and named sessions with either backend. Only named root declarations
with live handles are eligible as targets or callers. Imported functions,
generated instances and handles to anonymous functions return
`unknown function` when queried directly.

For a synchronous function with an `f32` or `f64` parameter or result,
use `call NAME --bits ARG ...` in an interactive or named session.
Place the flag immediately after the name or handle, even when the
only floating-point value is the result. Pass eight hexadecimal digits
for each binary32 and sixteen for each binary64, most significant
digit first. Both cases work. Omit any sign or prefix. Integer and
Boolean arguments keep their usual syntax. A floating-point response
contains `"type":"f32"` or `"type":"f64"` and a fixed-width lowercase
`result_bits` string in place of `value`. This preserves signed zeros
and NaN payloads across the protocol. See the
[worked example](seed-live-native.md#floating-point-calls).
The flag requires a floating-point signature and is unavailable to
automatic calls, benchmarks and `step`.

In interactive VM and native sessions, `call` can return a handle to
a named function in the root module. For example, save this program
and open it with `c100 live`.

```c100
module factory;
type Op=fn(i32)->i32;
i32 inc(i32 n){return n+1;}
Op choose(){return inc;}
i32 main(){return choose()(41);}
```

Both `call choose` and `handle inc` yield `"handle":"@1"`. Use
`call @1 41` to get 42. The handle stays bound to `inc` even when
a later edit makes `choose` return another function.

A root factory may also return one captureless literal directly.
For example, change the body of `choose` to
`{return fn(i32 n)->i32{return n+1;};}` before starting the session.
Save the handle from `call choose` and use it with `call` in either engine.
It becomes visible only after a successful interactive result. Edits
may change its body or insert a helper before the factory. Removing
the exposed literal, adding a second direct literal return, or changing
its header or published effects rejects the edit and preserves the old
handle. A literal needs scalar parameters and a scalar or void result.
Local initializers, imported targets and borrowed environments stay
inside the program.
The [async handle rules](#resume-a-task-from-another-client) apply
to interpreted tasks.

Without `--root` or `--locked`, the file command checks a single
module without imports or foreign code. For imports, use
[a file session with directory grants](#reload-a-file-with-imports).
Both engines support
[stack loans and scoped arenas](seed-live-native.md#stack-loans-and-scoped-arenas),
[heap ownership](#heap-ownership-in-live-calls) and synchronous
[generic functions](#live-generic-functions).
The compiler compares all declaration tokens outside function bodies
and the published effects. An explicit promise such as `#noalloc` sets
the public bound. A body can change its inferred effects within that
bound if the new graph still satisfies all callers and conversions.
Without an explicit bound, the inferred effects must match exactly.
A byte-identical reload without a proof requirement keeps the complete checked snapshot. Compatible scalar edits
can reuse unchanged bodies when all signatures match. In a mixed module
the file engines can reuse byte-identical bodies over scalar integers,
Booleans, `f32` and `f64`, and flat records of these types.
Eligible bodies have no contracts. Records must be nonempty and use one cell per declared
field. Whole-value copies, direct calls, constructors and field reads
are eligible. A field write, nested record or array requires a fresh
check. Command arguments and results remain
scalar even for a one-cell record.

The tokens between bodies must retain their order and spelling.
In an unguarded single file, comments or whitespace may move them.
Changing a body can also shift the token indices of later declarations.
The compiler maps constants, record names and fields independently
of each caller and checks the new field types and offsets. It rebuilds
direct call edges and checks inferred effects before publication. Proof requirements,
termination dependencies, generic and async declarations, explicit lambda
captures, address expressions, heap operations, scoped arenas and project imports
disable this optimization.
See the [compiler edit measurements](../bench/live-mixed.md) in the
source checkout. Diagnostics report a code and byte range.
For automatic updates,
see [file watch](#watch-a-file-in-the-interpreter) and
[project watch](#watch-a-project-in-the-interpreter).

### Reading compiler snapshots

The compiler embeds `readSnapshot` from [the C100 runtime source](../tools/pack-ir.c100).
The Linux x86-64 adapter supplies the open descriptor, private storage,
capacity and three operations for file type, read and close. Project
files and live sources allow up to 4 MiB. Explicit proof artifacts
allow up to 8 KiB. These inputs require regular files. Only the editor
catalogue on descriptor 9 uses the stream form, with a 400,000-byte
limit and a separate requirement that the catalogue be nonempty.

Each buffer reserves one extra byte. Reaching that byte rejects the
entire input. A short read advances the cursor by exactly the number
of bytes returned. An interrupted read retries at the same offset.
A zero read indicates EOF. Other errors invalidate the snapshot.
The policy closes an acquired descriptor once on success or failure.
A failed close invalidates even a complete read. Linux can already
have released the descriptor number, so the policy never retries a close.
A failed live read cannot replace a published generation.

The C100 `liveFetch` policy selects the inputs for each reload. For a
project it retains the real entry on descriptor zero so identity and
alias checks still refer to the original file. A benchmark can
substitute private entry bytes after that step. A pinned project
probes its lock even if reading the opened entry failed. If the lock
is also missing, the reload reports E0304. Restoring the lock exposes
any remaining source error. A supplied proof gets a separate bounded
read. A derived proof skips that file read.

The [adapter tests](../tools/test_seed_stream.py) inject an interruption
after three bytes, force short reads and close failures, and distinguish
pipes from regular files at both code generation levels.

### Reusing tokens after an edit

On Linux x86-64 the live compiler caches the token kinds, starts and
exclusive ends of unguarded single files of at least 16 KiB. The checker
can rewrite all three during lowering, so only the copy made before
parsing is eligible. Each candidate has its own storage. Only a successful
publication can replace the previous image.

Every byte, including comments, must pass input validation before
scanning. The compiler compares the prefix in 256-byte blocks, then
in eight-byte words within the first differing block. Older adapters
can decline block reads. Both file lengths and both offsets are checked
before any comparison. Short tails use individual reads.
Only exact byte matches with the last accepted file can retain their
previous validation. The new scan revalidates the character immediately
before the uncertain region, including any CR that requires a following
LF. At the far edge it checks any trailing UTF-8 continuation bytes
before trusting the matched suffix. If the suffix differs, validation
continues to EOF.

The copied tokens must end at least two bytes before
the first uncertain byte, preserving the scanner's lookahead for a
decimal point followed by a digit. Scanning resumes from that token's
end, including any comment or space before the next token.

The compiler compares every suffix byte starting 128 bytes past the
first uncertain word in the shorter file, adjusting for the difference
in file lengths. To reuse tokens, both scans must finish a real token
at the same point in that matching suffix. The old token number can
differ. The compiler restores token columns at their new indices and
adjusts byte offsets through EOF. It resumes scanning if the boundaries
differ, the token limit would be exceeded or a right shift exceeds
128 tokens. Projects and guarded inputs still use the full scanner.
For unguarded single files in the scalar or mixed reuse profiles, the
declaration pass can skip a balanced function block if both braces and
every token between them came from one restored interval. An unchanged
suffix moves by the difference in EOF token numbers. Matching braces
alone never justify a skip. A block crossing the edit is scanned again.
Only the closing position is cached this way.

The reuse planner can also consume the lexer's exact byte comparisons.
Both ranges must have valid source endpoints and equal lengths. A range
inside the prefix must have the same start offset in both files. A range
inside the suffix must move by exactly the file length difference. A
range crossing the uncertain region requires a new comparison. These
facts apply only to one candidate. Projects and proof-guarded reloads
do not supply comparison ranges. See the
[compiler edit measurements](../bench/compiler-runs.md).

Within one unguarded single-file candidate the first type pass marks
runs of ordinary headers and balanced bodies between top-level type
declarations. Layout and alias passes can jump to the first token of
the next `struct`, `type` or `enum`, or to EOF. These markers occupy
non-brace instruction-site cells with values strictly below the negative
token capacity. Balanced blocks keep their separate markers on the
opening braces. Instruction emission overwrites scratch entries. The
next reload constructs a fresh index. No layout, type resolution or
declaration result is imported from the previous revision.

The Linux x86-64 range adapter can restore three columns directly from
the immutable previous image into the candidate. Operations 44 (raw
tokens) and 46 (checked body tokens) encode the first source row in the
low 19 bits of the first index and a signed row displacement in the
upper 13 bits. The last source row is inclusive. The checked C100
`columnTarget` policy validates the operation and both complete ranges
against rows 1 through 524,287 before any write. Save and extent
operations accept only zero displacement. The Linux adapter also
checks the saved extent for raw tokens and rejects a missing table,
the initial table and the active image as destinations.

Operation 47 uses the same encoding to restore opcodes, arguments
and source sites. Its source and destination must both fit in rows
1 through 262,143. Row zero stores the instruction count and the upper
half of each column belongs to the runtime. Instruction displacement
is independent of token displacement. The C100 compiler adjusts
branch targets and token operands separately, resolves call targets
again and updates the instruction count after processing the copy.
The normal checked emitter handles large shifts and older adapters.

Single files and projects, including locked graphs, can use these
checked copies. Both workers copy into a private candidate and rebuild
reverse call edges. A failed edit leaves the published image intact.
The complex import cache selects its page snapshot before checking
bodies, only when neither scalar nor mixed reuse is available. In
that mode there is no checked body copy. Raw lexical copies still
register touched pages before the cache decision.

C100 chooses the ranges, adjusts byte offsets and rebuilds bindings.
For shifts beyond 4,095 rows in either direction or an older adapter
that rejects the packed index, it retains the original overlap-safe
move and checked per-cell fallback. No extra columns become reusable.

On a single-file edit the VM can also reuse its previous token
validation outside the rescanned range. Both versions must qualify
for the same scalar or mixed reuse rules. Both rules exclude explicit
captures, the only construct this validation reads as a group. The
range includes neighboring tokens so a new capture list still forces
full validation. The VM always checks new directives and reports
unsupported syntax before name lookup.

### Running the raw file session

The raw command is `bin/c100-ir --live FILE`. It needs Linux x86-64 with
fork, wait4, memfd_create, ftruncate and mmap. The caller supplies a regular
file. The compiler reopens it without following a final symlink. It checks
a candidate in a child process with a fresh anonymous file mapping.

The C100 `liveSpawn` policy closes the child's file descriptor after
the shared mapping attempt. The parent retries an interrupted wait.
Only a successful exit from the expected child allows the parent to
map the candidate privately. A rejected edit, failed fork or failed
mapping leaves the previous program callable. The parent retires the
old mapping after selecting the replacement and closes its candidate
descriptor on every path.

A call runs in a forked copy of the checked program without creating
a new candidate mapping. One shared page carries results and
diagnostics. A second page keeps buffered command bytes and the input
cursor in sync when a worker takes over the session. The child executes
no new program. The process boundary
provides rollback for compiler and VM data. It is unsuitable for running
untrusted native code. The static compiler starts no LLVM tool or C frontend.

For a plain file, manual `live` and `serve` sample source metadata before
the candidate opens the file. A supplied certificate is sampled separately,
including for manual graph sessions. Before publishing, the worker checks
device, inode, size, timestamps and other file metadata again, excluding
access time. This check also runs on identical file reloads and after any
native link. A detected change reports `stale inputs` and preserves the
previous revision and step state. Retry against the same revision. The
metadata checks detect ordinary saves during compilation. They cannot
prevent a subsequent write after the final sample.

### Insert helpers in a running program

Use `extend REV` for a single manual reload that can add private root
functions. For example, with revision 1 of the file below, `handle read`
returns `@1` and `call @1` returns 41.

```c100
module demo;
i32 read(){return 41;}
```

Insert `i32 add(i32 x){return x+1;}` before `read` and change its
caller to `i32 read(){return add(41);}`. Send `extend 1`. After
publication `call @1` returns 42 and `handle add` returns `@2`.
Further insertions get fresh handles. Ordinary `reload` retains its
fixed interface and preserves handles assigned by earlier extensions.

Old declarations keep their order, signatures, contracts and published
effects. Inserting a type, template, constant, public function, new
`main` or imported declaration fails. A project may grow only in its
entry module. All proof requirements and locks still apply. The
interpreter permits new private async functions only in a program
already using tasks. Drain pending work first. Native sessions remain
synchronous. A growth edit rebuilds all bodies and, in native mode,
the whole image. A failed edit preserves the previous image, revision,
step state and handle assignments.

To allow growth on every reload, start the session with `--extend`.
Place it immediately after a file for `live`, or after the session name
for `serve`. For a foreground watch, put it before the
action. Watches apply the same checks on automatic saves.

```sh
bin/c100 live hot.c100 --extend
bin/c100 watch hot.c100 --extend --call main
bin/c100 live --project project --extend --native /usr/bin/llc /usr/bin/ld
bin/c100 serve hot.c100 --session edit --extend --watch
bin/c100 serve --project project --session example --extend --watch
```

The raw compiler takes `--extend` immediately before a live, watch or server
mode, for example `bin/c100-ir --extend --live hot.c100`. A client cannot
enable growth for subsequent saves. Use the single `extend REV`
command to request one insertion in a fixed session.

### Live generic functions

Use a concrete root function to call a synchronous template. For example,
save this file and enter `call tick 41` in either live engine.

```c100
module demo;
T add<T>(T x){return x+1;}
i32 tick(i32 n){return add::<i32>(n);}
```

The call returns 42. Change `x+1` to `x+2` and enter `reload 1`, then
`call @1 41` to get 43. Only `tick` has a handle. Neither a template nor
a generated instance is available by name or numeric slot. The same
rule applies to imported templates in projects.

An interpreted single-file session without required evidence can keep
the whole checked template graph across whitespace and comment edits.
The compiler validates and lexes the candidate, then compares every
token boundary and spelling against the original source, including
unused templates. A match skips parsing, specialization and checking.
`syntax_reused` counts ordinary functions and source templates once each.
`semantic_reused` counts ordinary bodies and concrete instances. A
template called at two types can contribute two instances. Unused
templates contribute no checked bodies.

Runtime trap positions refer to the newly accepted bytes. The session
tracks up to 128 changes in byte displacement between corresponding
tokens. It always measures against the last fully checked image, so
repeated shifts and rejected edits cannot accumulate position errors.
Larger maps fall back to a fresh check. Native and project sessions
still check changed template sources. A proof requirement always
forces verification, even on a byte-identical reload.

Every token edit to a graph containing a template gets a full check.
Each distinct concrete instance counts once in `semantic_checked` alongside
ordinary functions. Unused templates receive a syntax check. Compatible
edits can add or remove specializations through calls in function bodies.
The session compares template signatures, all other declaration tokens
and published effects of ordinary functions before publication. Calls
retain the last checked code and handles if any check fails. Project
locks, required proofs and the rule against reloading during a pending
task still apply. [Native patches](seed-live-native.md#function-level-publication)
replace the private instances and their direct callers together.

Interpreted sessions also support async templates. Try this file with
`start answer`, `poll` and `drain` to get 42.

~~~c100
module jobs;
async T pause<T>(T x){await yield_now();return x;}
async i32 answer(){return await pause::<i32>(42);}
~~~

The trace keeps `function_id` at the selected root. A private task's
`slot` follows all ordinary declarations in specialization discovery
order. It identifies a body within this generation only. For example,
`pause::<i32>` runs in slot 2 here, but `start @2` fails. Watched named
sessions queue edits while a task is pending. On drain, the old code
finishes before checking the latest save. The VM benchmark accepts the
same concrete roots. Native live and native edit benchmarks can
load an unused async template alongside synchronous functions. The
template has no handle and emits no native body. A concrete task or
an attempt to specialize the async template still fails with `E0700`.
An invalid edit leaves the previous native revision callable.

Run the shared syntax and live rollback tests against an installed
compiler from a checkout. The live test compares the rejection code
and byte span with a fresh check and calls the previous generation
after the rejected edit.

~~~sh
python3 tools/test_syntax.py build/c100-ir-linux-x86_64/bin/c100
python3 tools/test_extension_syntax.py --standalone build/c100-ir-linux-x86_64/bin/c100
~~~

### Heap ownership in live calls

Both engines check [owners and loans](seed-ownership.md) before
publishing an edit. Functions can transfer an owner to another function
or return it to the caller. The command interface still accepts only
scalars. For this module, `call tick 41` returns 42 and `call take 1`
fails argument validation.

```c100
module owned;
type Pair=i32[2];
i32 take(own Pair* p){
    auto data=*p;
    free(p);
    return data[0]+data[1];
}
i32 tick(i32 n){
    auto item=alloc([n,1]);
    return take(move item);
}
```

Each `call` and `step` runs with a fresh 32,768-cell heap. A trap
discards that call's heap and leaves the previous step value intact.
In the interpreter, an async run shares one heap among its jobs, saved
frames, results and guest allocations. A synchronous call while the run is suspended has
its own full budget. Exhaustion traps with `T0007`. The operand stack
and synchronous call-depth limits still apply independently.

The VM stores each heap in the unused upper half of an instruction
column, separate from the reload tables. The opcode column serves
synchronous calls. The argument column serves the suspended worker
and its jobs. The instruction limit remains 262,143. The interpreter
uses the same checked heap addresses and buddy allocator as `eval`.
The [native live allocator](seed-live-native.md#heap-ownership) enforces
the same limit in a private static image for each synchronous call.

### Poll a task in a live interpreter

Save the following as `jobs.c100` in a writable directory. It is the
source checkout's `examples/async.c100`.

```c100
module async;

async u32 identity(u32 x) {
    await yield_now();
    await sleep_ticks(x - 19);
    return x;
}

async u32 answer() {
    scope {
        auto left = spawn identity(20);
        auto right = spawn identity(22);
        u32 a = await left;
        u32 b = await right;
        return a + b;
    }
}
```

Open `bin/c100 live jobs.c100` and send these lines.

```text
handle answer
start @2
poll
status
reload 1
drain
reload 1
quit
```

`start NAME` or `start @SLOT` selects one zero-argument async function
returning `i32` or `u32`. It pins the checked generation and waits for
a command. Each `poll` dispatches one FIFO task. Status includes the root
`function_id`, the most recently dispatched function `slot`, its `task`
serial and the virtual `clock`. Task zero means no dispatch yet. Here
the first poll spawns two children. While `pending` is true a second
start or a reload returns `busy` without reading or queuing edits.
`drain` finishes the run, returning 42 at tick 3. Retry the reload to
check and publish the edit, including any required certificate or lock.

For scripted input try `bin/c100 live examples/cancel.c100`, then
`start race --input-hex 41` and `drain`. The cancelled reader leaves the
byte for its parent, which returns 65. Omit the option for immediate
EOF. The worker checks every hex pair and saves the bytes before
acknowledging the request. Guest reads never consume protocol input.

One forked worker holds the scheduler, task frames, script, clock and
remaining instruction budget across polls. It never repeats the prefix.
A synchronous `call` or `step` between polls gets its own isolated copy.
A successful step survives even if the task later traps. A terminal
result or trap releases the worker and leaves the generation available.
Quit or end of input drops any pending run. In a project only root
functions can start a run, but imported tasks can participate.

The installed task commands work in interpreted file and project
sessions, including [manual](#resume-a-task-from-another-client) and
[watched](#save-an-edit-while-a-task-runs) named servers.
Interpreted file and project sessions accept [named async callbacks](seed-async.md#named-async-callbacks),
including inline signatures in locals and parameters. For example, append these
declarations to `jobs.c100` before starting the session.

```c100
type Root = async fn()->u32;
Root factory(){return answer;}
```

`call factory` returns the same `"handle":"@2"` as `handle answer`.
Use `start @2` to run the task. A synchronous factory can return an async
function handle only when its target already has a root command slot.
Imported targets can be invoked inside the program but cannot be returned
through this interface. The result grants no additional call forms.
The `--bits` option applies only to synchronous calls. The `start` command
requires a zero-argument async root returning `i32` or `u32`. Reloads
preserve handles even when `extend` inserts a helper before the factory.
Edits to async bodies receive a full check. Native live sessions,
native edit benchmarks and foreground watches still reject async
callback signatures.

Run the shared async suites from the checkout against an installed CLI.

```sh
python3 tools/test_async.py --standalone "$C100_HOME/bin/c100"
python3 tools/test_async_helpers.py --standalone "$C100_HOME/bin/c100"
```

These compare interpreted execution and native builds at both optimization
levels. The installed path checks the FIFO trace and generation pinning in
the live VM and verifies that native live refuses tasks. It uses
`eval FILE example --trace` for cancellation and timing and proves the
installed `std.async` as a dependency. The same 200 retry checks run
first in one async body and then in four helpers. Each inline comparison
keeps three slots for the call result, the expected value and the
comparison result. The three arguments to `math.backoff` only need slots
during their call. The single body peaks at 601 slots and the suite
replays its execution trace. A separate test fills all 1,024 slots and
checks that a call requiring a 1,025th slot still fails with `E0200`.

### Capture values in a live session

A [synchronous lambda](seed-lambdas.md) in an interpreted live session
can copy local values or borrow them with `&name` in its capture list.
The standalone limit is 64 captures totaling at most 256 value cells
per literal. A capturing lambda and its environment stay private to
the checked generation. Only root functions and their directly returned
captureless literals can have public handles. An edit to a module
with captures rechecks all bodies and rebuilds their frame layouts.
A failed check leaves the previous code and handles available.

If an ordinary function retains capturing literals assigned directly
to `auto` locals, their order, local names, headers, capture lists,
field types and published effects must match. Duplicate local names in
sibling scopes make matching ambiguous. In that case, or beyond 16 such
initializers in a function, the enclosing declaration must remain
byte-identical. The installed engines can rebuild or remove a whole
private set of environments, including nested and immediately invoked
literals. The hosted engine applies stricter checks to those changes.
The [shared live test](../tools/test_live.py) exercises compatible body
edits and ten rejected interface changes, then calls the old handles
after each rejection.

Save this module as `rows.c100`, start `bin/c100 live rows.c100` and
send `start answer`, `poll`, then `drain`. The result is 42 because
`f` took a copy of the array before the assignment.

```c100
module rows;
async i32 answer(){
    auto a=[[1,2,3],[4,5,42]];
    auto f=fn[a]()->i32{return a[1][2];};
    a[1][2]=9;
    await yield_now();
    return f();
}
```

Changing the capture to `fn[&a]` conflicts with the assignment.
Even if you remove the assignment, the shared loan would survive
the suspension. Both edits fail with E0500. The usual
[task frame and loan checks](seed-async.md) apply. The lambda itself
cannot suspend. Each live owner must be consumed before suspension,
and no active loan or scoped arena may cross the suspension.
[Native live](seed-live-native.md#local-captures)
also accepts local closures, [thin function values](seed-live-native.md#thin-functions)
and [borrowed callbacks](seed-live-native.md#borrowed-callbacks)
inside synchronous programs. Tasks and async callbacks remain outside
the native live profile.

## Reload a file with imports

```sh
mkdir -p build
bin/c100 lock examples/modules.c100 --root examples -o build/module.pin
bin/c100 live examples/modules.c100 --root examples --locked build/module.pin
```

Enter `call main`, `reload 1` and `quit` on separate lines. The file
may have any allowed basename and can omit the `main` function.
Specify `--root DIR` for local imports, `--locked PIN` for a file
lock, or both. With only a lock, local imports resolve relative to
the source directory. The installed library has its own root.
Add `--extend` immediately after the filename to allow new private
helpers. To guard a function, supply one `--require-cert NAME[@RULE] CERT`
or `--derive-cert NAME[@RULE]`. The two absolute `--native LLC LD`
tool paths are optional. The
[project rules](#reload-a-project-in-the-interpreter) apply to
both execution modes.

The raw forms are `--live-file ENTRY` and
`--live-file-locked ENTRY PIN`. Supply basenames only, then the
optional native triple, then the optional proof arguments.
Descriptor 3 grants the import root, 4 the installation root,
5 the lock's parent when locked, and 6 the entry's parent.
The compiler opens the entry and lock beneath these directories
without following symlinks on each reload. Standard input remains
the command stream. A rejected candidate preserves the running image.

## Reload a project in the interpreter

```sh
mkdir live-demo
cp examples/modules.c100 live-demo/main.c100
bin/c100 lock --project live-demo --entry -o live-pins
bin/c100 live --project live-demo --locked live-pins
```

Use `call main`, `status`, `reload 1` and `quit` on separate lines. The
same handle, call, step, task and revision rules apply as in the file session.
Only `main.c100` can publish handles. A module can omit
the `main` function. Imported functions remain callable through checked
C100 code. A project trap includes the
defining module in `origin` and a byte range local to that module. Source
diagnostics use the graph offsets described under [project input](#project-input).

Omit `--locked live-pins` when editing the imported modules. A locked
session rereads `main.c100.lock` from that directory for every reload.
Entry body edits can keep their pin. A changed dependency requires an
updated pin. Each candidate reopens the entry and reachable imports
and checks the current lock. Imported scalar graphs can reuse bodies
in both engines. Single-module interpreter sessions also support
[mixed-module reuse](#watch-a-file-in-the-interpreter).
The compiler compares declarations
outside every function body, import order and published effects. Failed
loads, stale pins, invalid code and interface changes keep the previous
snapshot, revision, handles and step state. Calls use that snapshot
without reopening sources.

For manual `live` and `serve` requests, the checking child records
the entry, dependencies and lock in a temporary table. This also
applies to files selected by `--root` or `--locked`. After checking
and any native link, it reopens those paths beneath the same directory
grants. Changes in identity, size, modification time or other
tracked metadata reject publication with `stale inputs`. The worker
closes the probe descriptors and releases the table on exit. The
session retains only its original grants and published image. This
check covers observed changes through the final probe. Keep using a
lock to pin expected dependency content.

Raw clients can use `bin/c100-ir --live-project 3< live-demo 4< .`.
The locked form uses `--live-project-locked` and additionally takes a
**directory** on descriptor 5, for example `5< live-pins`. Keep all
granted directories stable. The grants remain open for the session.
Publish edits by replacing individual files inside those directories.
Reload reads the files in turn, so finish related edits before sending
the command. These modes require Linux openat2 and the same
interpreter profile as a file session, extended to project imports.
For a supported graph, add `--native /absolute/llc /absolute/ld` after the
directory to use [native project sessions](seed-live-native.md#reload-a-project).
The lock check still runs on every reload. Native sessions can reuse
unchanged machine code.

### Reuse scalar bodies across imports

Live project sessions and project benchmarks resolve the complete graph
before matching any previous body. An unguarded graph of integer,
Boolean and IEEE scalar functions, constants and direct calls can
reuse unchanged bodies. Both live engines restore exact binary32 and
binary64 literal payloads, including signed zero. They resolve qualified
constants against the new declaration map even if the use and definition
move by different amounts. The checker compares non-body tokens in source order across all
files, including import lists, module boundaries and declarations after
the final function. It matches body bytes exactly, including whitespace
inside each body. [Block comparisons](../bench/live-blocks.md#imported-bodies)
fall back to logical reads at module boundaries. A changed body receives
a fresh check. Declarations,
constants, effects and the final interface check still run on each edit.

For imports of at least 16 KiB, [both live engines](../bench/live-blocks.md#reusing-an-imported-token-stream)
can reuse the original token kinds and spans. Each file is opened
again. The byte and token origins, entire file contents and EOF must
match the previous module before raw tokens may replace validation and
scanning. Changes in comments count. Resolution, locks, profile checks,
proof replay and the decision to reuse a body remain separate.

Raw columns and the complex import cache below share a 6 MiB area.
A negative second header word identifies the raw format. Switching to
pages clears both counts before any copy, including when the page budget
runs out. Bulk token restores register every written page for this
transition. A rejected candidate cannot update the prior snapshot.

For unguarded scalar projects with imports, modules of at least 1,024
tokens use a temporary name index while collecting declarations and
checking bodies. During declarations only the current module's top-level
prefix is visible through the index. When at least two modules meet
the threshold, they share the bounded table during body checking.
The shared lookup checks the target module's token interval and exact
spelling. A single large module keeps its local index. Small modules
and local scopes retain their original links, and qualified calls still
require public visibility. The checker clears the table after the pass.

For each match the checker relocates instruction addresses and source
spans, remaps calls and constant references to their current declarations
and restores reverse call edges. Callers can therefore retain checked
instructions when an imported implementation changes but its interface
stays the same. Only the entry module can publish handles.
A failed edit leaves the last published graph available for reuse.

Complex unguarded graphs without templates have a separate
[import cache](../bench/project-reuse.md#what-qualifies-for-reuse).
Both VM and native project sessions can restore the state after checking
the imports when only decimal digits in simple entry return statements
change. Width, the rest of the source and every input bank must match.
All entry bodies and the final proof and effect passes still run.

Static proofs, termination claims, templates, records, borrowing and
tasks exclude the per-function scalar path. An inferred callback
can also exclude a snapshot from future reuse. Contracts require full
checking with one exception. A single guarded ordered quotient over
its two parameters and a positive literal can retain other scalar
bodies, including IEEE literals and imported floating constants, if
its interface and source from name through closing brace
match the previously verified function. Even a whitespace edit there
forces full checking. The worker checks the quotient and replays its
certificate before publication on every edit. The quotient itself remains
integer-only. Reusing floating-point code creates no new proof claim.
Tests corrupt the evidence between edits, change the divisor, compare
exact bits and trap ranges with a cold session and call the previous
handle after rejection. See the measurements
[with](../bench/guarded-reuse.md) and [without](../bench/project-reuse.md)
a required certificate.

### Require a certificate on each project reload

Use one `--require-cert NAME[@RULE] CERT` on `live --project` to protect a
function in `main.c100`. For example, in a writable package use a project
that calls the standard library's midpoint helper.

```sh
mkdir guarded-demo
cat > guarded-demo/main.c100 <<'EOF'
module demo;
import std.math;
#pure u32 center(u32 a,u32 b) #requires(a<=b) #ensures(a<=result && result<=b){
    return math.midpoint(a,b);
}
i32 main(){return cast<i32>(center(40,44));}
EOF
bin/c100 lock --project guarded-demo --entry -o guarded-pins
bin/c100 prove guarded-demo/main.c100 --certify center -o center.cert
bin/c100 live --project guarded-demo --locked guarded-pins \
    --require-cert center@ordered-calls-v1 center.cert
```

Try `call main` and `reload 1`. The worker rereads the certificate and
checks the selected function and its proof dependencies against the
candidate graph, even on an unchanged reload. A dependency lock is
optional. If present, the worker verifies it before replay. A fresh lock
cannot authorize a stale proof. A failed check leaves the previous
revision, handles and state in place. The certificate covers the selected
claim only. Ordinary checks and runtime traps still apply.

Raw clients append the same three arguments to `--live-project` or
`--live-project-locked`. The same requirement works on
[foreground file watches](#watch-a-file-in-the-interpreter),
[project watches](#watch-a-project-in-the-interpreter) and
[shared project servers](#share-a-project-entry).

### Derive evidence during interactive edits

For either backend, `live FILE` (with or without `--root`) and
`live --project DIR` also accept `--derive-cert NAME[@RULE]`. Choose one
proof option. A failed supplied certificate never triggers derivation.
The worker validates the graph and lock, derives fresh evidence from
the candidate and independently replays it before native emission or
publication. The installed [foreground watcher](#watch-a-file-in-the-interpreter)
also accepts this option.

```sh
mkdir -p build/guarded
cp examples/midpoint.c100 build/guarded/main.c100
bin/c100 lock --project build/guarded --entry -o build/guarded.lock
bin/c100 live --project build/guarded --locked build/guarded.lock \
    --derive-cert midpoint@ordered-quotient-v1
```

Try `call midpoint 40 48`. It returns 44. Change the function's return
statement to `return a;` and send `reload 1`. The proof fails and
`failedCertificate` names the function. The response's
`activeCertificate` still describes revision 1. Use
`return a + (b - a) / 4;` and send `reload 1` again. Revision 2
returns 42 for the same call. Use `status` to inspect the active
certificate and `quit` to stop. The proof covers only the selected
claim. The example's separate assertion in `main` is still checked
when invoked.

## Evaluate a function

```sh
bin/c100 eval examples/midpoint.c100 midpoint 40 44
bin/c100-ir --eval midpoint 40 44 <examples/midpoint.c100
```

Both commands print `42`. Reverse the arguments to see the precondition
trap at the original source range. The interpreter checks the whole
module before selecting a function by name. No main function is required.
Use decimal integer arguments in range for the parameter type, or
`true` and `false` for booleans. Results print as decimal, booleans
or `void`. A bad invocation returns status 2. At most 64 arguments
are accepted. The function name and arguments together may occupy
32,768 bytes including a NUL terminator for each word. Arguments are
data and cannot introduce source code. An evaluated function can use
owners and loans internally. Pointer parameters and pointer results
are rejected at the command boundary.

To limit a synchronous call or allow a longer calculation, append
`--fuel N` after all arguments, for example
`bin/c100 eval examples/midpoint.c100 midpoint 40 44 --fuel 1000`.
Supply a decimal integer from 1 to 100,000,000 without leading zeros.
The two option words count toward the byte limit. This setting changes
only the instruction budget for that call. Depth, storage, contracts
and arithmetic checks still apply. An exhausted budget traps with
`T0010`. Async evaluation, ordinary interpretation, live calls and
schedule replay retain their existing budgets.

### Run a cooperative task

Select a zero-argument async function returning `i32` or `u32` in the
entry module. For example, both commands below print `42`.

```sh
bin/c100-ir --eval answer <jobs.c100
bin/c100-ir --eval race --input-hex 2a <examples/cancel.c100
```

The VM checks constructor arguments and preconditions immediately.
The body starts only after `spawn` inside a `scope`, or on the first
`await`. Each task and join handle must be consumed once. Independent
jobs share a single FIFO queue and run cooperatively. Virtual time
advances only when the queue empties. Equal deadlines wake in
registration order. A completed join returns without yielding.
Cancellation wakes a sleeping job and leaves it responsible for
finishing and returning its result.

Replay public input with two hex digits per byte after `--input-hex`.
The flag, script and terminating NUL bytes must fit the same 32,768-byte
argument buffer as the entry name. The default script is empty.
A read yields before consuming input. If cancelled before dispatch,
it returns `None` and leaves the next byte untouched. The same checked
program and input repeat the FIFO schedule. The VM does not read
files, terminals or sockets for task input.

### Trace one schedule

```sh
bin/c100 eval examples/packets.c100 example --trace --seed 1 --steps 250 --input-hex 036162630100
bin/c100 run examples/cancel.c100 --async race --trace --seed 3 --steps 250 --input-hex ff
```

Both `run FILE --async NAME --trace` and `run --project DIR --async NAME --trace`
use the same offline interpreter as `eval`. A file accepts `--root DIR` and
`--locked PIN`. A project uses `DIR/main.c100` and optionally checks
`PINS/main.c100.lock` with `--locked PINS`. For the project reader above, run

```sh
bin/c100 run --project app --async read_one --trace --locked pins --input-hex 2a
```

Select a parameterless async i32 or u32 task. The planner checks the
selected graph revision, function, seed, budget and input bytes against
the trace before writing stdout. An edit between entry checking and
execution that changes the revision suppresses the trace. The source
files remain editable throughout the command. No native toolchain or temporary
files are needed. Omit `--opt`, `--print-result` and live input options.

For `eval`, after the entry name, pass `--trace` followed by optional `--seed N`,
`--steps N` and `--input-hex HEX` in any order. Seed zero
(the default) keeps FIFO. A nonzero unsigned 64-bit seed selects among
ready tasks. The dispatch limit defaults to 10,000 and accepts 1 through
10,000. Use unsigned decimal numbers without redundant leading zeroes.
The same options work with the raw `--eval` streams.

A trace writes one [JSON schedule](tasks.md#exploration-and-replay)
and exits 0 even for a reported failure. Inspect `status` for the outcome.
The record contains the whole input script, including unused bytes.
Use public test data. The hosted `schedule --replay` command can
independently check the witness. A replay mismatch is possible when
a run reaches VM-specific instruction or storage limits. The two
interpreters count distinct instructions.

### Explore, shrink and replay schedules

Run from the standalone installation root.

```sh
bin/c100 schedule examples/packets.c100 example --runs 16 --seed 1 --input-hex 036162630100 --save packets.json
bin/c100 schedule examples/packets.c100 example --replay packets.json
```

For a file, put `--root DIR` and `--locked PIN` before the function
name when needed. For a directory, use `--project DIR` with the optional
entry lock directory `--locked PINS`. For example, reuse the
[async project](#use-a-project-directory) above.

```sh
PATH='' bin/c100 schedule --project app --locked pins read_one --runs 3
bin/c100 schedule --project app --locked pins read_one --input-hex 2a --save read.json
bin/c100 schedule --project app --locked pins read_one --replay read.json
```

A plain trial works with an empty PATH. The planner checks diagnostics
on a separate pipe, including the final newline and worker status, before
releasing a trace. For file and project save and replay the planner
requires a snapshot of the entry and either the supplied lock or a
private lock generated before execution. The launcher compares the
entry and any supplied lock again and asks the compiler to recheck
the locked graph before publishing a witness or printing a replay
verdict. It checks the original witness bytes on replay. GNU `stat`
also detects replacement of a tool, entry, supplied lock or witness
by a file with identical bytes. Imported modules are checked by content.
Save to a new file outside
the supplied lock directory. Keep inputs stable until the command exits.

Use `--save FILE` last. An explicit empty script (`--input-hex ''`)
behaves like an omitted script. Replay takes no other trial options.
The planner accepts 1 to 1,000 trials, with a default of one. Each
trial starts from one checked graph in a fresh fork of the compiler.
The VM has no application file or socket input. Seed increments wrap
at 64 bits. The first property failure, trap or limit ends the series.
The report includes the final trial and actual run count.

For traps and failed checks, `--shrink` tries shorter input prefixes
and simpler seeds. A candidate must preserve the trap code and byte
range. Seed changes must also preserve or lower the dispatch count.
Before reporting, the parent executes the selected trial again and
checks the outcome and dispatch count. For plain and saved trials the
C100 planner selects the VM options by argument position and validates
the complete producer report against the selected function, current
executor and exit status. It checks dispatch counts against
the trace and budget. A malformed, incomplete or extra report exits 2
without printing a trial result or publishing a witness. The launcher
uses GNU `ln` for exclusive publication in the destination directory.
A failed trial or limit still produces a witness and exits 1. A rejected
source exits 1 with a diagnostic and no witness. For both saved
trials and replay, the planner accepts this outcome only with an empty
report and a complete diagnostic with an ordered byte span. Other
diagnostics indicate tool failure (exit 2). The launcher displays only
the planner's checked copy of up to 4,096 printable ASCII bytes and line
feeds. Binary and oversized diagnostic streams are discarded.

Replay uses GNU `dd` to snapshot at most 2,000,001 bytes. The planner
rejects files larger than 2,000,000 bytes, duplicate or unknown fields
and incomplete records. It normalizes JSON whitespace and object field
order while extracting the validated seed, step budget and hexadecimal
input. The launcher reads these options from the first line of a private
record. The planner checks that line against the canonical witness again
before returning the verdict. The interpreter regenerates the trace
from the requested entry. The C100 planner checks that this trace
belongs to the selected function and current executor, verifies the
dispatch count and budget, then compares every byte of both compact
records. A witness with a different revision, target or ABI can still
be compared. A match exits 0 and a mismatch exits 1. Both include the
regenerated trace. A source rejection exits 1 with a diagnostic.
Invalid requests, malformed witnesses and incomplete or invalid
producer output exit 2 without a replay report.
The interpreter's 32,768-byte argument limit also applies to replay.

The same task entry syntax works with `--eval-project` and
`--eval-project-locked`. The VM admits up to 4,096 outstanding tasks
including the root, cold constructors and unjoined results.
Suspended frames and pending results share the value heap described
below. Exhausting either the task table or heap traps with `T0007`.
A full table reports the complete async declaration span. This
table is specific to the interpreter. A chain of 4,097 simultaneous
tasks can finish under the bootstrap's managed storage budget even
when the interpreter rejects its final constructor. Native allocation
depends on the available [mapping space](seed-async.md#execution-and-limits).
The [checker limits](seed-async.md) on live owners, loans, captured
arguments and suspension state also apply. Each dispatched job starts
with zero synchronous calls active and shares the run's instruction
budget. The same bounds apply to [live tasks](#poll-a-task-in-a-live-interpreter).

## Interpret a project

```sh
bin/c100 interpret examples/modules.c100 --locked examples/modules.lock
bin/c100 eval examples/modules.c100 --root examples --locked examples/modules.lock main
bin/c100 eval examples/modules.c100 main --root examples --locked examples/modules.lock
```

All three commands print `0`. Use the same project root, standard library
and optional lock as for a build. For `eval`, group `--root DIR` and
`--locked PIN` together immediately before or immediately after the
function name. The second form also works with the C99 driver. Pass
scalar arguments or task options after the group. Only functions declared
in the entry module can be selected. The whole graph is checked
before the first instruction. A stale lock fails with E0304 and
produces no result. Traps use offsets in the defining source file.

For a directory, `eval --project DIR` selects `DIR/main.c100` and
resolves imports under `DIR`. Use the entry lock directory, with
`--locked PINS` immediately before or after the function name. For
example, use the [async project](#use-a-project-directory) above.
An explicitly empty input script supplies no bytes.

```sh
PATH='' bin/c100 eval --project app --locked pins read_one --input-hex 2a
PATH='' bin/c100 eval --project app read_one --locked pins --input-hex ''
```

These calls print `42` and `-1`. The same syntax works for a synchronous
function with scalar arguments and an optional trailing `--fuel N`. No
`main` function is required. As with a file, the selected function and
its arguments share the 32,768-byte limit. Paths do not count toward it.

Direct clients can use `--interpret-project`, `--eval-project`
or their `-locked` variants with the descriptors described under
[project input](#project-input). The eval modes take a function
name and arguments after the flag.

## Inspect checked instructions

```sh
bin/c100 ir examples/midpoint.c100
bin/c100 ir examples/modules.c100 --root examples --locked examples/modules.lock
bin/c100 ir --project demo --locked pins
```

This command checks the source, imports, any supplied lock and mandatory
proofs before printing the standalone interpreter's instruction stream.
It does not run the entry, load foreign code or start LLVM. A library
can be inspected without a main function. The interpreter's feature and
capacity limits apply.

The midpoint example begins with the following instructions.

```text
fn 6 demo.midpoint slots=5 input=2 result=1
  1 load 0 [61,62)
  2 load 1 [66,67)
  3 binary <= u32 [61,67)
  4 guard 4 [51,68)
```

Function IDs identify declarations in this compilation. The header
counts frame slots, input cells and reserved result cells. Instruction
numbers start at one across the entire graph. Each half-open byte
interval belongs to the module in the current header. Here the
precondition guard can raise `T0004` at bytes 51 through 67.

- Constants show the value and type. Floating constants show their
  exact IEEE bit pattern as an unsigned decimal integer.
- Binary operations show the operator and operand type. A cast
  shows the destination type.
- Branches, jumps and transfers to postconditions use instruction
  numbers. A direct call names a function ID. Loads and stores use
  frame offsets. Other instructions show the VM's integer operand.

The cold bootstrap's `ir` command prints its own register instructions.
The standalone listing describes the checked stack VM. Numbers and
operands are implementation details and can change between revisions.
Use `emit-llvm` to inspect the native backend.

## Interpret a single module

The installed compiler can check and execute one module from standard
input. No linker, LLVM tools, C frontend or temporary files are needed.

```sh
bin/c100 interpret examples/midpoint.c100
# Equivalent raw stream command
bin/c100-ir --interpret < examples/midpoint.c100
```

The example prints `0`. Success prints the signed decimal return value
of `i32 main()` and exits with status 0. A rejected source exits with 1.
A trap exits with 101. Both failures leave standard output empty and
report the code and half-open source byte interval on standard error.

The interpreter supports `bool`, all ten integer types, constants,
initialized locals, assignment, casts, direct calls, recursion, void
functions, short-circuit operators, branches and loops including
`break` and `continue`. It checks the whole module before starting
`main`, including mandatory proofs and effect checks. Contracts use
parameter entry values in postconditions. Loop invariants run before
every condition test. Proof-only expressions never run.

Enums, records and fixed arrays have value semantics. Arguments,
assignments and returns copy the whole value. The interpreter accepts
up to 64 fields per record, 32 levels of nested records and 65,536
logical slots per stored record or fixed array. Each stored record
must also fit in 1,023 storage words. [Unused record
declarations](../compiler/README.md) can describe larger layouts within
the target address range. Fields occupy consecutive
slots in declaration order. Even an empty record occupies one slot.
A record containing a `u8[256]` and a flag occupies 257 slots, so one
such record fits in an array. Changing the buffer to `u8[512]` produces
a 513-slot record. 127 such records fit in an array. 128 require
65,664 slots, so the standalone compiler reports `E0200` for
`cells-per-array`. Each array inside a record must also fit independently.
A `u16[65536]` parameter fits, but a temporary copy would exceed
the separate 1,024-slot limit. Both synchronous and async `u8[2048]` copies cost
256 temporary slots plus one identifier each. Copies of
records and nested arrays round up each byte row to whole words before
multiplying by the outer lengths. The interpreter reserves the full
logical width for each copy on its value stack. A task separately
charges each value retained across a suspension against its 8,192-word
frame. A 1,024-byte record copy needs 129 temporary slots and still
costs 1,024 words if spilled.
For a nested array the limit covers the entire value, including all
rows. With `type Row=i32[3]; type Table=Row[2];`, a table uses six slots.
Each index has its own bounds check. Assigning `auto row=a[1];` copies
three cells. A slice such as `view_mut(a[1],0,3)` borrows those cells.
Stored values follow the 256-edge resolved type limit. Nested array and slice
element types share the 8,192-entry row table with the element types of
arrays longer than 256 elements, keyed by element and upper length bits.
Unused array aliases can describe up to `2^60 - 1` cells. A scalar
array alias allows 256 dimensions. Each callback, record field, tag,
pointer or slice along the same path also counts toward the 256-edge
type limit. For example, an array of `fn(i32)->i32` can have 255
dimensions in an alias or local slot, and 254 when passed by value.
Split long initializers and index expressions into intermediate rows
to stay within the independent 128-level expression and postfix limits.
The compiler checks layout arithmetic even if no value is ever stored.
For example,
`struct Row { u8[2] bytes; bool valid; };` uses three slots, so an array
of 682 rows fits and an array of 683 exceeds the limit. Aliases retain
the same layout and enum identity.

Pass
`view(a, lo, hi)` or `view_mut(a, lo, hi)` to a helper to borrow the
half-open range instead. The interpreter supports aliases of these
types, `.len`, indexing and reborrowing. The checker rejects conflicting
loans and escaping slices before execution. Invalid ranges and indices
trap with `T0006`. An indexed assignment checks its destination before
evaluating its right-hand side.

```sh
bin/c100-ir --interpret <<'EOF'
module demo;
void bump(slice_mut<i32> tail) { tail[0] = tail[0] + 1; }
i32 main() {
    auto a = [7, 41];
    bump(view_mut(a, 1, a.len));
    return a[1];
}
EOF
```

This prints `42`. A view of an array field borrows the enclosing
record. A mutable view prevents even a sibling field from being
modified until the last use of the view. A view of records indexes
whole records and can be reborrowed with another checked range.

Use `Option<T>` and `Result<T, E>` with the supported value types.
The interpreter reserves space for the larger payload and one tag
slot. A two-arm `match` evaluates its subject once and copies the
selected payload into its local binding. A failed `?` skips pending
operands and stores, then checks the enclosing function's postconditions
before returning `None` or the original error.

Call generic functions with explicit type arguments such as
`id::<u8>(42)`. Calls sharing a resolved type tuple use the same
checked body, including calls through different aliases. Unused templates
are parsed without generating code. The seed limits each template to
32 parameters, expansion chains to 48 levels and the module to 1,024
instances. The separate 512-frame limit applies at execution time.

The interpreter evaluates `f32` and `f64` operations using exact
integer intermediates. Arithmetic rounds to the selected width with
ties to even. `fma(x,y,z)` rounds once after the sum, while `x*y+z`
rounds twice. Copies preserve signed zeros and NaN payloads. Arithmetic
NaNs have the canonical quiet encoding. Converting a float to an integer
truncates toward zero. NaN, infinity and out-of-range results trap with
`T0009`. The same target floating-point control checks apply to
interpreted and native operations. An incompatible environment traps
with `T0014` at the operation's source span.

Thin functions and noncapturing lambdas can be passed, returned and
stored in records or dispatch tables. The interpreter evaluates a
computed callee once before its arguments. A closure such as
`fn[x,&y](i32 z)->i32{return x+y+z;}` copies `x` when created and
borrows `y` until the last use. A local copy of the closure shares
its immutable environment. Pass `borrow_fn(local)` to a `fn_ref`
parameter for a synchronous call. The checker rejects escapes,
conflicting loans and incompatible signatures, effects and contracts.
A borrowed thin function uses one extra adapter frame. A borrowed
closure enters its lifted body directly. The [seed limits on
captures](seed-lambdas.md#boundaries) apply, including 64 captures
and 256 value cells per literal.

The interpreter supports [owners and loans](seed-ownership.md),
including `move`, `alloc`, `free`, scoped arenas, shared borrows
and exclusive reborrows. A projected loan can refer to an array
element or record field. Dereferencing a record, array or tagged
value copies its contents. The checker rejects use after move,
double release, unconsumed owners and conflicting or escaping loans
before execution.

```sh
bin/c100-ir --interpret <<'EOF'
module owned;
void increment(mut i32* n) { *n = *n + 1; }
i32 main() {
    auto pair = alloc([10, 41]);
    increment(&mut (*pair)[1]);
    auto saved = *pair;
    free(pair);
    return saved[1];
}
EOF
```

This prints `42`. A pointer occupies one slot and contains a private
VM address. Each run has a separate heap of 32,768 value slots.
Allocation rounds up to the next power of two. A 255-element array
of integers occupies 256 heap slots. The interpreter merges adjacent
free buddy blocks on release. If no block fits, execution traps with
`T0007` at the allocation expression. An arena allocation instead
reserves its payload in the current frame. Each site reuses those
slots across loop iterations, and the loan ends at scope exit.

The interpreter evaluates [`parallel_map` and
`parallel_try_map`](seed-parallel-map.md) serially in input order.
The views and worker count are evaluated once. The width must be
1 through 16 even for an empty batch. Mismatched lengths and invalid
widths trap with `T0006`. No destination element changes until every
job succeeds. The first failing input determines the trap or cancellation
index. A map inside an async task completes before that task can yield.
This also applies to interpreted live calls. Reloads cannot replace a
worker while an async task using its generation remains pending.

Each interpreted worker shares the caller's instruction and depth
budgets. A caller at depth 511 can enter the worker. At depth 512
the worker call traps with `T0011` at the worker declaration.

The raw `--interpret` and `--eval` streams accept a single module
without imports. The default `--interpret` entry remains synchronous
`i32 main()`. Unsupported constructs are rejected even in functions
that would never run.

The C100 checker lowers expressions and control flow into a private
instruction buffer. The interpreter uses explicit frames and the same
checked integer arithmetic as constant evaluation. Calls beyond 512
active frames trap with `T0011`. By default each run has a budget of 10,000,000
interpreter instructions and 262,144 value slots shared by arguments,
entry copies, results, locals, capture environments and temporary
operands. Each scalar, slice or function descriptor uses one slot.
Each closure site reserves space in the defining frame for the copied
values and one slot per shared capture. At invocation the callee
receives read-only copies of the captured values. Exhausting either
budget traps with `T0010`. Instruction counts are specific to this
interpreter. The compiler rejects expression nesting beyond 128 levels
or more than 262,143 instructions during lowering.

## Compile a program with the stream interface

Use a new writable directory for generated artifacts. With LLVM 19 and
GNU binutils 2.44 on Linux x86-64, the following prints `0`.

```sh
set -eu
mkdir -p build
bin/c100-ir --print-result < examples/midpoint.c100 > build/main.ll
llc -filetype=obj -O=2 -o build/main.o - < build/main.ll
ld -static -e _start --build-id=none --fatal-warnings -o build/main build/main.o
build/main
```

Omit `--print-result` to return the program result as an exit status.
Source rejections exit with status 1 and an error code and byte interval
on standard error. A program trap exits with 101. Check each command's
status before using its file. A failed command can leave an empty file.

The direct backend supports checked scalar programs, integer and floating-point
arithmetic, views and records containing arrays. Some language features still require the full
toolchain. Checking a standard module does not guarantee native lowering
of all its features. There is no C fallback, installed runtime object
or editor service. Single-source and bundled modes use only
standard streams. Project modes accept explicit directory descriptors. The compiler accepts at most 4 MiB of input
and buffers up to 64 MiB of output. Use the trusted `--compiler` profile
only when compiling the included tool sources.

Use `bin/c100 build FILE --freestanding -o FILE.o` to build a scalar
program, byte reader or ABI 2 transform from a file and its imports. Use `lock FILE --freestanding
-o PIN` and pass `--locked PIN` to check or build for the same target. Add `--target aarch64-linux-gnu` for cross-compilation.
Use `bin/c100 check FILE --freestanding --json` for a structured
diagnostic on either target. The check accepts `--root`, `--target`
and `--locked` in any order. It runs the same entry, layout and scratch
checks as plain freestanding checking and emits only the JSON report.
Choose one root entry. The object exports `c100_run` for `i32 main()`
or `bytes_main` and `c100_transform` for `transform_main`.
For LLVM IR use
`bin/c100-ir --transform` for x86-64 or `bin/c100-ir --transform-aarch64`
for AArch64 Linux. See [direct stream transforms](freestanding.md#direct-stream-transforms)
for the supported profile, caller scratch requirements and object commands.

## Project input

Use Linux x86-64 with openat2 support (Linux 5.6 or later). Supply the
regular entry file on standard input, its project directory on descriptor
3 and the trusted installation root containing std/ on descriptor 4.
Use the extracted directory itself as that root. For a local-only project
an empty directory also works. These descriptors are
explicit inputs only in project modes. The linker remains a separate step.

From the extracted installation, check the shipped lock and compile the
example using `std.core`, `std.math`, `std.search` and `std.slice`. The
program exercises midpoint, clamp and binary search and prints `0`.

```sh
set -eu
mkdir -p build
bin/c100-ir --check-project-locked < examples/modules.c100 \
    3< examples 4< . 5< examples/modules.lock
bin/c100-ir --project-locked-print-result < examples/modules.c100 \
    3< examples 4< . 5< examples/modules.lock > build/modules.ll
llc -filetype=obj -O=2 -o build/modules.o - < build/modules.ll
ld -static -e _start --build-id=none --fatal-warnings -o build/modules build/modules.o
build/modules
```

To reproduce the lock without overwriting the shipped copy, run

```sh
bin/c100-ir --lock-project < examples/modules.c100 3< examples 4< . > build/modules.lock
cmp examples/modules.lock build/modules.lock
```

Use `--project` for an unlocked translation or `--project-print-result`
to request decimal output. The corresponding locked modes are
`--project-locked` and `--project-locked-print-result`. Use
`--check-project-locked` to verify the graph without emitting IR.
All three take a regular pin file positioned at its beginning on
descriptor 5. A mismatch gives E0304. The root body remains editable.
Create and store the pin separately from untrusted source. Keep the
source tree stable during the build.

The compiler derives relative filenames from module identifiers.
It refuses symlinks, project shadows of standard imports and repeated
file identities under different names. The directory roots may coincide
when working in the trusted installation itself. A standard module used
as the entry file must match its installed file identity. The limit is
1,024 files and 4 MiB combined, counting one separator byte per import
loaded. The pin is compared incrementally outside that bound. Diagnostics
index the root followed by first visits in depth-first order with these
separators. A runtime trap indexes the module that contains the trap.

## Rebuild an installed compiler and tools

From a trusted extracted package, use a writable directory on a
filesystem that allows execution. The commands can also run from
another working directory using the path to the installed `bin/c100`.

```sh
bin/c100 self-rebuild --verify
bin/c100 self-rebuild -o ../c100-next
../c100-next/bin/c100 self-rebuild --verify
```

The C100 command planner requests three compiler generations. The
first two use the shipped `compiler/seed.c100`. Stage 1 may differ
after an emitter change. This temporary compiler uses `llc -O=0`,
translates the staged seed once and is discarded. Both fixed-point
generations use `llc -O=2` independently. Stage 2 compiles
`tools/pack-ir.c100` and uses the resulting program and LLVM module to
[regenerate the checked runtime functions](seed-parallel-map.md#regenerate-the-checked-functions)
inside a private copy of the compiler. The entire regenerated file
must match the original before it becomes the input to stage 3.
Stage 3 builds its own generator, repeats the regeneration and verifies
the original templates. A mismatch or unexpected diagnostic blocks
publication. The compiler includes platform-specific LLVM templates
alongside the generated C100 functions. Both remain trusted inputs.

The LLVM IR, object files and static executables from stages 2 and 3
must match. Each stage scans every packaged C100 source, including the
compiler itself. The offline audit expects 99 scans per stage. Before
the first scan, the newly rebuilt C100 planner validates the private
manifest and ordered package inventory. It selects the operation and
expected exit status for each stage, including the lock and lowering
profiles for examples. The adapter takes paths only from its fixed
source list. Both stages check, dump the checked instruction listing with
`--eval --ir`, interpret and translate the same 26 acceptance cases.
A lexical error must match the checker diagnostic. The listing, interpreter and LLVM translation must reproduce each rejection. A runtime trap requires an
accepted check. The adapter compares standard output and standard
error byte for byte, including VM instructions, LLVM text, diagnostics and
trap locations. A separate invocation of the rebuilt planner checks
both stages' actual exit codes and output presence directly against
the private manifest and inventory, independently of the schedule. It
matches the source paths to the ordered package inventory and requires
each installed case exactly once. Even two identical stages
fail if a trap returns normally, a rejected program produces LLVM,
or a successful listing or translation emits nothing.

For each compared interpreter result the C100 planner reads the private
manifest, source, stdout and stderr on separate descriptors. It checks
the expected value or diagnostic code and requires ordered span endpoints
within the source length. It rejects trailing bytes, including embedded
NULs. The transcript requires a successful result check for each named
case. This catches a common wrong result even when both stages agree.
The manifest specifies codes and values. Exact span equality is checked
between the stages, so independent tests still need to detect common
errors in span selection.

Both stages generate locks for all 41 packaged examples. Each stage
uses its own lock to generate LLVM, including for libraries without an
entry point. The adapter compares the complete locks and the emitted
modules before either stage can publish. The planner requires both
outputs in the right order under the same profile. The 36 ordinary
examples include the shared frames library. Four examples use the
Linux plaintext profile and one uses loopback TLS. This step opens no
sockets and loads no TLS provider.

For each stage the offline audit expects 61 standard module reads and
three local frames imports during locking. Lowering must repeat those
reads under the same profiles. The separate library compilation must
read all 26 standard modules in one process. The audit rejects extra
imports, duplicate reads, writes and unsafe path resolution.

On the 97-source package, the original replay phase used 899 successful
process launches. A single C100 verdict replaces 175 status comparisons.
The adapter skips `cmp` for pairs of empty, readable regular files.
Every nonempty pair still goes through `cmp`. This reduced the same
work to 532 launches. Lock comparisons brought the total to 643.
Adding the locked LLVM comparisons brings it to 754, including the
shell, 498 compiler runs and 74 comparisons for the examples.
The schedule preflight replaced one redundant copy of a lexical
diagnostic. A trace of the same inputs before and after the change
recorded 754 launches each time, with two planner calls, 246 comparisons
and seven diagnostic copies in the current version.
To check the count, trace
`execve` with `strace -f` for the `compare_cases` block and its verdict
in [package-ir.sh](../tools/package-ir.sh). Count successful launches,
including the shell, and exclude later packaging and linking.

Both compilers independently build every packaged
C100 tool, including the archive writer. The adapter compares those
artifacts byte for byte, runs both writers on the same manifest, checks
the command planner and standard library, and runs the examples with
the same lock checks used for packaging.

The first checkout with the 4 MiB source limit keeps `compiler/seed.c100`
within 2 MiB so the installed 0.100 compiler can build it. The first
generation inherits the older stream adapter. The second and third
generations use the new limit. When upgrading from 0.100 to a later
checkout with a seed larger than 2 MiB, first build this intermediate
checkout with `sh tools/package-ir.sh --from-installed "$old"`.
Use the resulting installation for the next upgrade. Both starting
directories must be trusted. A cold bootstrap remains available.

`--verify` also compares the rebuilt executables against the installed
ones. It stages work under `TMPDIR` or the current directory and leaves
the installation untouched. Use the same LLVM and linker versions for
this check. To try a compiler or tool source change, use `-o NEW_DIR`
instead. It publishes a fresh, user-private installation only after
all the build checks pass. Its parent must already exist. Symlinked
destination components and existing outputs are rejected. Both modes
return status 2 on failure and discard private intermediate files.

The build uses the package utilities listed below, Linux `/proc`,
`llc` and `ld`. Set `C100_LLC` and `C100_LD` to absolute tool paths
or names on a trusted PATH. By default no `opt` pass runs. The adapter copies
the installed shell scripts as source. Keep inputs stable throughout
the build. Rebuilding assumes a trusted starting compiler, planner,
adapters and backend. It cannot establish source or binary provenance.

### Optimize the compiler for repeated edits

```sh
bin/c100 self-rebuild --opt 2 -o ../c100-fast
../c100-fast/bin/c100 self-rebuild --opt 2 --verify
```

This mode runs LLVM `default<O2>` before code generation for the
compiler in stages 2 and 3. It compares the optimized IR as well as
the original IR, objects and executables. Stage 1 and the tools use the
same settings as an ordinary rebuild. This option only affects the
compiler executable. Application optimization settings and the standard
`dist` recipe stay unchanged.

Use absolute paths to matching `C100_LLC` and `C100_OPT` or put
`llc` and its sibling `opt` on an absolute PATH. Missing, disabled or
version-mismatched optimizers fail before publication. Repeat the
same option for verification since the two recipes produce different
compiler bytes.

## Publish a compressed standalone release

With a standalone installation from 0.97 onward, run

```sh
bin/c100 dist -o ../c100-ir-linux-x86_64.tar.gz
bin/c100 dist --check ../c100-ir-linux-x86_64.tar.gz
```

Both commands rebuild three compiler generations and all the tools from
the **installed sources**. To upgrade from a trusted source checkout,
give its root explicitly. This executes its package adapter and the
programs built from that checkout. Keep the tree and tools stable.

```sh
bin/c100 dist --from ../c100 -o ../next.tar.gz
bin/c100 dist --from ../c100 --check ../next.tar.gz
```

The C100 planner selects the source, publication or comparison, and
the same three-stage plan as `self-rebuild`. The shell adapter performs
the file and process operations and enforces the package inventory.
Both rebuilt tar writers must agree. Both rebuilt gzip writers must
produce identical bytes. The staged C100 decoder then checks the fixed
block, CRC-32 and length and the adapter compares every decoded byte
with the tar. The tar and compressed member must each fit in 12 MiB
minus one byte. Only the installed distribution is included. The
separate C99 bootstrap and its development tools stay outside this tar.

Use an existing writable, executable directory with hard link support.
The command stages work there for both modes. `-o` publishes a **new**
file with GNU `ln -T` and cannot overwrite another writer. `--check`
rebuilds and compares the entire compressed file without replacing it.
Symlinked destination components, a failed rebuild or a mismatch exit
2. Neither the compiler nor the package needs a system gzip executable.
Use a trusted tar reader to extract the resulting file.

## Build a clean source checkout with an installed compiler

To install directly from a trusted checkout, run the following commands
from its root. Use a release with the `self-rebuild --from` option and
set `C100_HOME` to its absolute installation directory. The output parent
must exist. Choose a new destination on a filesystem that allows execution.

```sh
"$C100_HOME/bin/c100" self-rebuild --from . -o ../c100-next
../c100-next/bin/c100 --version
../c100-next/bin/c100 test
```

The C100 planner also accepts `self-rebuild --opt 2 --from . -o NEW_DIR`
with matching LLVM tools. The input checkout supplies the package script
and launcher, so it must be trusted. Keep it and the tools stable. The
launcher opens the source directory and stages its work under the output
parent. It uses the installed compiler and planner to start the build.
It never executes the checkout's `build/c100`, `build/stage3` or a
local C frontend. A successful build publishes only the standalone files.
The launcher copy becomes executable with private permissions even when
`tools/direct.sh` is a non-executable source file. Publication uses
GNU `mv -nT` and refuses an existing destination. A failing command exits
2 without replacing an installation. `--verify` always uses the installed
sources and rejects `--from`.

### Build an archive from an earlier installation

Run this command in the trusted checkout you want to build. Set
`C100_HOME` to the absolute path of the earlier standalone installation.
Use a private build directory and keep the checkout and tools stable.

```sh
sh tools/package-ir.sh --from-installed "$C100_HOME"
```

Only the installed `bin/c100-plan` and `bin/c100-ir` bootstrap this
operation. The planner supplies its three-stage rebuild sequence.
The new checkout supplies the adapter, compiler, library and tool
sources and tests. The new compiler generates the dependency lock.
Stages 2 and 3 must produce identical compiler IR, objects and binaries.
They independently build the tools and both writers must agree on
archive bytes. The rebuilt planner must agree on the requested steps.
Only then does the command replace `build/c100-ir-linux-x86_64.tar`.
An incompatible starting compiler or plan fails the build. There is
no retry with a C compiler. The previous installation stays untouched.

Use a trusted checkout because this command executes its scripts and
freshly built binaries. For an installed source snapshot use
`bin/c100 self-rebuild` instead. Its adapter runs from the installation,
independently of the current project.

## Build or reproduce this distribution

From a trusted full installation containing `build/stage3`, or from this
extracted directory containing `bin/c100-ir`, run

```sh
sh tools/package-ir.sh
sh tools/package-ir.sh --check
```

The first command atomically publishes `build/c100-ir-linux-x86_64.tar`.
The second rebuilds everything in a private directory and compares with
that archive. To check a downloaded, trusted archive, copy the original
into `build/` with this name and run only the second command. A difference
returns status 1. Neither a comparison nor a failed rebuild overwrites
the archive. Reproducing bytes requires the same compiler sources, LLVM,
linker and target. Comparison does not authenticate a download.

The shell selects the local direct compiler if present. Otherwise it
starts with the full installation's self-hosted stage 3. The compiler
translates `compiler/seed.c100`, then its output translates that source
again. This two-generation recipe uses `llc -O=2` for both compilers.
Both generations must match in IR, object and executable bytes.
The second compiler builds the command planner from
`tools/direct.c100` and tests its selection of a locked optimized run.
Before publication, the staged command runs all 26 installed acceptance
cases in the interpreter. Both packaging and self-rebuild require the
complete fixture inventory and matching expectations.
The compiler checks every standard module against the staged
installation. The rebuilt C100 planner checks the staged filenames
against its own ordered list of 26 modules, then emits a module that
imports them all. A second pass checks every byte before compilation.
This uses the new planner even during an upgrade from a release that
cannot generate the module. The [offline test](../.github/installed-package-ir.sh)
compares the program with an independent copy derived from the source
distribution manifest.

Checking all imports together verifies that every module declares
its expected name. The rebuilt compiler locks
that graph and runs a strict proof inventory over it. Any unknown or
refuted obligation blocks publication, including a failure in an unused
private function. The inventory covers symbolic safety, separately
from certificate replay and numerical accuracy. The offline audit
checks that the verifier read each staged standard module.

The rebuilt planner compares this report with a compact strict summary
and a fresh check of the same locked graph. All three revisions must
agree. It checks the catalog dependency set and consecutive IDs,
counts the proved static obligations by function and site, and checks
the per-row and aggregate totals. An omitted row, a guarded outcome or
an incomplete response stops publication. The combined input to this
check must fit the planner's 4 MiB frame. The compiler still evaluates
the formulas. The planner checks consistency and cannot detect a
semantic error shared by all compiler passes.

During self-rebuild, stages 2 and 3 independently replay strict proof
checking and emit LLVM IR over the same locked catalog. Each must read
every staged module exactly once per operation. Both reports must match
the candidate compiler’s report. The adapter compares the complete IR,
then runs llc on each copy and compares object bytes before publication.
These are temporary library objects. Neither is linked into a program.
Packaging and self-rebuild require the exact top-level list of
`std/*.c100` sources in the adapter. Hidden names including `.c100`
itself and symlinked inputs are rejected. The adapter checks the standard library and test case inventories
after copying and again after building the archive. It compares every
copied input with the selected tree at both points, including the
compiler, tools, examples, tests and documentation. Before publication
it also compares the launcher and, for installed repacks, the module
lock. A source upgrade regenerates that lock. A changed input stops
publication. Replacement with identical bytes passes this check. Keep the
source tree stable through publication. The checks cannot prevent a
later write.
The full distribution generates `examples/modules.lock`. A repack
requires the original pin to match. The compiler builds and runs both
examples, including the locked import graph, then compiles
`tools/package.c100` with its stream services.

The newly compiled C100 planner checks the observed programs in the
staged `bin/` and the adapter's list of data files. It requires five
programs and 113 data files in byte order, including all standard
modules and acceptance cases. Private object files and LLVM IR stay
outside the package. The planner emits the manifest with executable
modes for the programs, then verifies every byte against a second
inventory before the adapter supplies member contents. The same
approved paths govern directory publication. During an upgrade, the
previous planner only needs to understand the original rebuild request.
Its compiler must still accept the stage 1 sources.

For each staged file the newly built C100 archive writer reads one
bounded binary snapshot on standard input. Its private `--check` mode
emits a decimal size, a newline and the bytes it just counted. This
keeps the length and contents together across renames. The writer
receives the ordered manifest and all length-prefixed members in
`--bundle` mode, validates the names and emits a deterministic ustar
archive with zero timestamps. The complete input, including the
manifest and framing, must fit in 12 MiB. Each member is limited to
4 MiB. Compiler source and project inputs keep their separate 4 MiB
limit.

The adapter requires a POSIX shell and Linux utilities `mkdir`, `mktemp`,
`cp`, `cmp`, `cat`, `mv` with `-T`, and `rm`. Set `C100_LLC` and
`C100_LD` to executable paths to select the backend and linker. Keep
sources and tools stable throughout. No C frontend, stage zero, Make,
Python or external archiver runs during packaging. Extract the archive
with a separate tar reader. The full distribution remains unchanged.

## Foreign application objects

### Pin a reviewed C header

On Linux x86-64, pass `--c-declarations HEADER` once with an installed
`build` or `run` that imports a C adapter. For an export library, use the
same option with `build --c-api` on a file or a project. Keep the header
under version control once reviewed. For imports use the exact output
of `c-header`. For exports use `c-header --c-api` or the built `c100.h`
for the same selection of `--export` names.

For an independent interface check, select `--c-imports` or `--c-api`
with `check`. For a project also pass `--entry`. For example, reuse the
[export project](#build-a-c-library) and its reviewed header.

```sh
bin/c100 check --project build/exports --entry --locked build/api-pins --c-api --c-declarations build/proposed.h
```

The command generates declarations and the LLVM module from the same
locked graph, then rechecks the inputs. It uses filesystem utilities
for private snapshots. It invokes no native tools and prints nothing
on success. Omit `--c-declarations` to check that the interface can be
generated without comparing it to a reviewed file. For an export check,
use the same `--export` and `--require-cert` options as for the build.
An import check requires a valid application entry. It takes no adapter
source or object. Both interface checks use text diagnostics and reject
`--json`. A source or lock rejection exits 1.

The planner rejects `--c-declarations` outside the C profiles.
Before copying, it reads each input as raw bytes and returns a receipt
specific to its role. The C100 source limit is 4 MiB. A reviewed header
or adapter object must be nonempty and at most 8 MiB. Embedded zero
bytes count toward these limits. These size checks precede the
independent header comparison and object validation.

The driver requires a regular header file, rejects symlinks and output
aliases, and snapshots the header privately. It compares all bytes
with the generated header from the locked translation before
lowering and checks the reviewed file again after interface validation
or linking. A mismatch
returns status 2 before execution or publication. Even a whitespace
change requires a new review. The reviewed header never becomes a
compiler or linker input.

This checks a declaration contract. It cannot tell whether a prebuilt
object implemented that contract. Keep source adapters and object
providers trusted. The driver does not parse arbitrary C headers.

### Installed builds with imports

With the standalone installation on Linux x86-64, provide a trusted
adapter as an ELF object or explicitly request compilation of its C
source. The compiler emits LLVM for the C100 program in both cases.

~~~sh
app=examples/c-imports/samples.c100
bin/c100 lock "$app" --c-imports -o build/app.pin
bin/c100 c-header "$app" --locked build/app.pin > build/imports.h
bin/c100 check "$app" --locked build/app.pin --c-imports --c-declarations build/imports.h
cc -std=c11 -include build/imports.h -c examples/c-imports/adapter.c -o build/adapter.o
bin/c100 run "$app" --c-object build/adapter.o --locked build/app.pin --c-declarations build/imports.h
bin/c100 build "$app" --c-imports examples/c-imports/adapter.c --opt 2 -o build/samples
build/samples
~~~

Use `--root DIR` for local modules. A lock pins C100 dependencies.
The root, foreign input and its dependencies are trusted, editable inputs
outside the lock. With `--c-imports ADAPTER.c`, the driver snapshots the
root, binds the two translations to the same lock and force-includes
the generated header while compiling that file. Only this explicit
option launches a C frontend (`C100_CC`, default `cc`). Use `--c-object`
alongside it to supply one extra object. With `--c-object` alone the
driver runs no C frontend. The caller must have built the adapter
against the exact declarations.

File builds and runs with `--locked`, `--c-imports ADAPTER.c` or
`--c-declarations` compare the original C100 entry and any supplied
pin to their private copies after linking. The C100 entry and lock
are staged before copying or inspecting the adapter object. The planner
also checks a fresh compiler report for that locked dependency graph. A mismatch
stops publication and execution. This check excludes foreign inputs
and an unpinned object-only request without a reviewed header. Keep
all inputs stable through the last read and publication.

For a project, put the synchronous application entry in `app/main.c100`.
Use the directory itself as the import root and pass the lock directory
containing `main.c100.lock` to each command. For example, with an
adapter that implements the declarations in that entry, run

~~~sh
bin/c100 lock --project app --entry --c-imports -o pins
bin/c100 lock --project app --entry --c-imports --verify pins
bin/c100 c-header --project app --locked pins > imports.h
bin/c100 emit-llvm --project app --locked pins --c-imports > imports.ll
cc -std=c11 -include imports.h -c adapter.c -o adapter.o
bin/c100 run --project app --locked pins --c-object adapter.o --c-declarations imports.h
bin/c100 build --project app --locked pins --c-imports adapter.c --opt 2 -o program
~~~

Project header generation checks for a runnable entry before returning
the declarations. Build, run and header requests snapshot the entry and
lock, creating a private lock if none was supplied. Each checks the entry,
supplied lock and dependency bytes again before it publishes the product,
executes it or prints the header. Keep the tree and the trusted adapter
inputs stable throughout the operation. These commands reject a separate
`--root`, async entry selection, loopback profiles, C exports, proof
guards, native caching and `--print-result`.

Before linking, the C100 planner checks each foreign object independently.
Use ordinary ELF section indices and one static symbol table with its
string table. The prefix `c100_import_` is reserved. Each nonlocal
definition with this prefix must be a global or weak `STT_FUNC` with
nonzero size. Its entire range must lie in an allocated, executable,
file-backed `SHT_PROGBITS` section. A data alias or an invalid range stops
the command with exit status 2 before execution or publication. The
linker resolves undefined references and additional provider symbols.
Providers may define unrelated data and functions.

ELF symbol metadata cannot attest the C signature, calling convention,
machine code or lifetime of borrowed storage. Use trusted adapters and
providers even when these checks pass.

Both forms use one link step with GNU ld to produce a dynamically
linked executable. The link includes crt1.o, crti.o and crtn.o from
/usr/lib/x86_64-linux-gnu, the generated application object, the
requested foreign objects and libc. The interpreter is
/lib64/ld-linux-x86-64.so.2. The CLI emitter defines the executable's
null DSO handle for exit handlers. This profile requires the glibc
development files. Use little-endian x86-64 ELF relocatables up to
8 MiB each. Shared libraries, compiler-specific support libraries,
async entries and additional link flags are outside this command.
Source aliases, missing symbols, type conflicts against the header,
and stale dependency pins prevent publication.

### Raw compiler modes

Use `bin/c100-ir --c-header` and `bin/c100-ir --c-imports` on identical
input containing private `#extern_c` declarations. The first mode writes
the C11 prototypes. The second writes LLVM IR with a hosted `main`.
Each accepts a single module or a NUL-separated local module stream.
There is no implicit search for an adapter. Lower the IR with llc and
link the object with the trusted adapter and platform CRT. Async
declarations and pins are unsupported in these two modes. Generating
an object alone cannot verify the actual foreign implementation.

## Fuzz and enumerate checked functions

    bin/c100 fuzz examples/midpoint.c100 midpoint --seed 84 --runs 1000
    bin/c100 fuzz examples/midpoint.c100 midpoint --require-cert midpoint build/mid.cert

For a project use the same function name and a directory of reviewed
entry pins, for example

    bin/c100 fuzz --project demo midpoint --locked demo-pins --seed 84

The standalone driver checks a synchronous `i32 main()` in `main.c100`
but executes only the selected pure function. It ignores test files
and project hooks. It snapshots the entry, pins and any required proofs,
then checks those files and the imports again before publishing a result.
Project trials and file trials with a saved case, prior case or required
certificate use GNU `stat`. The C100 planner verifies each expected name
and checks the device, inode, mode, link count, size and nanosecond times
of the launcher, planner, compiler, entry, lock, proofs and any prior
case. A replacement with identical bytes still changes the identity.
These checks run again after reading a case
and before publishing the result. A stale dependency lock at startup
exits 1. A detected input change during the campaign suppresses the report
and exits 2. Use stable trusted directories throughout. Changes after the
last comparison can escape detection.

As with guarded file commands, project mode also needs scratch space
and the shell utilities for temporary directories, copying, comparing,
printing and cleanup. File mode accepts `--root`. In project mode the
project itself supplies the root. Prefix relative paths starting with
`--` with `./` so they are unambiguous option values.

For a small domain, create a source file and check every input pair.

    printf '%s\n' 'module demo; #pure bool lt(u8 a,u8 b){return a<b;}' > build/compare.c100
    bin/c100 exhaustive build/compare.c100 lt

For an application, put the pure function and a synchronous entry in
`main.c100`. The entry is checked but never executed. The project
and file forms produce identical reports for the same inputs.

    mkdir build/ordering
    cp build/compare.c100 build/ordering/main.c100
    printf '%s\n' 'i32 main(){return 0;}' >> build/ordering/main.c100
    bin/c100 lock --project build/ordering --entry -o build/order-pins
    bin/c100 exhaustive --project build/ordering lt --locked build/order-pins

Fuzzing and enumeration take a root function marked `#pure` with up to 32
integer or Boolean parameters and an integer, Boolean or void result.
Both accept `--locked`, `--require-cert`, `--json` and `--fuel N`.
File commands also accept `--root`. Only fuzzing accepts run counts,
seeds and the `--save` and `--from` witness options.
Default fuel is 100,000 direct VM instructions per input, with a maximum
of 100,000,000. Runs default to 1,000 and top out at 1,000,000. Seeds
are unsigned 64-bit integers, defaulting to 1. Supply canonical decimal
values. JSON is always enabled.

The compiler checks the module graph before running trials. A private
worker runs the same checked VM instructions as `eval`. An anonymous
shared page carries the last input, counters and trap across a fork.
Shrink probes use fresh workers and preserve the trap code and exact
graph location.
The reported span is local to the named origin. Use the witness
arguments with `eval` on the same sources to reproduce a failure.
To save the first failure and reproduce it in a fresh process, try

    printf '%s\n' 'module demo; #pure i32 ratio(i32 n){return 42/n;}' > build/div.c100
    bin/c100 fuzz build/div.c100 ratio --save build/case.json
    bin/c100 replay build/div.c100 build/case.json
    bin/c100 fuzz build/div.c100 ratio --from build/case.json --runs 1

The failing fuzz commands exit 1. Replay runs the exact reduced arguments
once with the recorded fuel and exits 0 only on a matching trap and
graph span. A different outcome returns 1 with `reproduced` set to false.
A malformed file or stale revision exits 2. Use `--from` for the first
trial of a new campaign with its own fuel. It can be combined with
`--save` at a different path. A prior case replaces the first boundary
sample. Exhaustive mode takes neither option.

For file commands, place the function or case immediately after the
source. Both `fuzz FILE NAME --root DIR --locked PIN --from CASE` and
`replay FILE CASE --locked PIN --root DIR` accept the graph options in
either order. The planner rejects invalid counts or options first.
A file command checks the dependency lock before reading its case. A
stale lock exits 1 with E0304 even when the case is missing or malformed.
After restoring the locked graph, a missing or malformed case exits 2.

For a project, use `replay --project DIR CASE`. Apply `--locked` and
`--require-cert` again as needed. Replay checks the requested policy
independently of the case. File commands support `--root`. As with
project fuzzing, the driver revalidates input snapshots, including a
prior case, before publishing a result. Keep the directories stable.
Only failures create a case. Choose a new name outside the lock directory,
without a `.c100` suffix. The adapter uses temporary files and GNU
`ln -T` to publish by hard link without replacing an existing file. These
operations also use `cat`, `cp`, `cmp`, `mktemp` and `rm`. Replay and
`--from` read a case twice using GNU `dd` with no symlink following,
nonblocking reads and a 64 KiB bound. The second copy must match the
first before publication.

For `replay`, the C100 planner selects exactly one trial with the
recorded function and fuel. For `--from`, it matches the function and
keeps the new run count and fuel. In both modes it checks the case
revision against a fresh check of the locked graph. The replay result
must be a single complete VM report with a Boolean `reproduced` value
matching the exit status.

The C100 planner reads both VM output lines for every fuzz command,
including runs without `--save`. It checks the requested target, seed,
fuel, trial counts, exit status and complete report shape. A failure case
must match the checked revision and agree with the reported trap, span
length and arguments. The planner allows the graph span to include a
module offset and signed values to use any supported integer width.

Project fuzz runs and file fuzz runs with `--save`, `--from` or
`--require-cert` use private snapshots. Plain file fuzzing and all
`exhaustive` commands check graph revisions before and after the trial
sequence, even for a pass with no witness. These checks add two graph
passes without repeating any trial. Enumeration also checks the reported
domain, verdict, resource trap classification and witness arguments
against the last attempted bit pattern. The VM owns signature checks,
execution and trap comparison.

For a private fuzz run or saved-case replay the launcher gives
the planner two open regular files, one for diagnostics and one for
the report. A source rejection requires exit 1, an empty report and
one complete diagnostic of at most 4,096 bytes with an ordered span.
The planner checks the full diagnostic before releasing any of it.
A nonempty report requires an empty diagnostic stream and still goes
through graph and witness validation. A mixed, truncated or missing
response exits 2 without publishing a case.

Plain file fuzzing, exhaustive checks, plain schedule trials and file
proof replay send stdout and stderr to separate planner processes.
The diagnostic reader accepts at most 4,096 bytes of printable ASCII
and line feeds per worker. A valid witness or report requires empty
stderr. A source rejection requires an empty report and a complete
diagnostic with an ordered byte span. A malformed report or a detected
graph change exits 2 without printing a result or publishing a case.
Plain file commands still work with an empty `PATH` and no temporary
files. Keep inputs stable throughout. A change reverted between checks can escape
detection.

A standalone case is a canonical single-line JSON array ending in LF
and smaller than 64 KiB. It contains the engine string `direct-vm-1`,
function name, fuel, unsigned 64-bit graph revision, positive trap
number, graph byte range and one unsigned bit pattern per argument.
Use a lossless integer reader. The revision is the same fingerprint
used by `check --json` in decimal form. It detects ordinary edits and
does not authenticate the source. Retain the exact sources, toolchain
and policies for reproduction. The hosted VM uses a different case
format and instruction budget.

The first 49 trials cover adjacent pairs of boundary slots. Subsequent
trials mix SplitMix64 samples with single-bit mutations of inputs that
reached new conditional edges. A 64-bit coverage map can collide.
Coverage indices and fuel reflect the direct VM. A passing campaign
does not prove the absence of bugs. A failed precondition filters a
trial only at the target's own entry. A callee failure is a trap.

Exhaustive mode visits every bit pattern for up to 16 total input bits.
A proof requires a complete traversal and at least one accepted input.
It covers the checked VM under these limits. There is no wall clock
deadline. Resource limits yield `unknown`, never a proof. The command
exits 0 for a nonvacuous pass or proof, 1 for a failed check, trap,
limit or empty feasible domain and 2 for invalid arguments or tool errors.

## Watch a file in the interpreter

Start a foreground session with `bin/c100 watch FILE [--root DIR] [--locked PIN]`.
A library without `main` works too. For example, try either command
from an extracted installation, edit the named source and stop with Ctrl+C.

```sh
PATH='' bin/c100 watch examples/midpoint.c100 --call midpoint 40 44
PATH='' bin/c100 watch compiler/seed.c100 --call digit 48
```

Use `--root DIR` to resolve local imports under a different directory.
The default is the parent of FILE. Use `--locked PIN` to require the
specified lock **file** on every publication. The source, the import
root and the lock can reside in separate directories. The directories
must exist at startup. Missing files can appear later. The watcher
keeps the original directory handles even if a directory is renamed.
It rejects symlinks and nonregular files at the watched names.

The installed C100 planner orders worker arguments for `watch`, `live`
and `serve`. It keeps the original argument positions of names, tool
paths, evidence and scalar values, even when options appear in another
order. The launcher checks the plan terminator and position bounds,
opens the selected directories and forwards each word separately. A
truncated plan stops before launch. Workers still check the selected
entry, dependency locks and evidence on each proposed revision.

The checked C100 `watchLeaf` policy validates each file and lock basename
before using its directory handle. It accepts 1 through 255 bytes,
excluding slashes and the special components `.` and `..`. The same
check applies to a rooted benchmark entry. The `watchArgs` policy keeps
these names, tools and proof arguments separate from the action so the
full 64 scalar arguments remain available. It also handles manual file
sessions, which stage no action and retain no watch table between reloads.

Add one `--require-cert NAME[@RULE] CERT` to check a function in the
watched file against the current graph. For example, from a writable
installation run

```sh
bin/c100 prove examples/midpoint.c100 --certify midpoint -o midpoint.cert
bin/c100 watch examples/midpoint.c100 --require-cert midpoint midpoint.cert \
    --call midpoint 40 44
```

Try replacing the certificate with a truncated copy. The watcher reports
`E0700` and skips the action. Restoring the original proof triggers another
attempt without a source edit. The evidence path is separate from the
source and import grants. A stale dependency lock must also be renewed
before an updated certificate can authorize an edit.

The installed compiler extends foreground `watch` with
`--derive-cert NAME[@RULE]` for files and projects. Stage zero accepts
this option on `live` and `serve` only among these session commands.
For example, watch a copy of the midpoint program.

```sh
mkdir -p build
cp examples/midpoint.c100 build/subject.c100
bin/c100 watch build/subject.c100 --derive-cert midpoint@ordered-quotient-v1 \
    --call midpoint 40 48
```

Change the divisor to 4. Each accepted save derives and replays a fresh
certificate from that candidate before native compilation or execution.
The call returns 44 initially and 42 after this edit. Replacing the
return statement with `return a;` fails the selected proof. The watcher
reports `failedCertificate`, retains the previous `activeCertificate`
and skips the action. A later valid edit resumes the original action
and any accumulated step state. The watcher tracks the graph and
optional lock. Derivation adds no proof path. Select at most one guard.
A missing or invalid supplied proof never triggers derivation.

Place all options before an optional `--call NAME [ARG ...]` or
`--step NAME`. Without an action the watcher only publishes the revision.
The default interpreter checks async declarations. The `--call` and `--step`
actions require synchronous functions. To poll tasks across edits, use
a [watched named server](#save-an-edit-while-a-task-runs).
File and project watches share the action, rollback and polling rules
[below](#watch-a-project-in-the-interpreter). Each detected edit resolves
the graph again and verifies the current lock. For a single module the
checker indexes top-level names while reading declarations. It walks
local bindings first and compares exact names on hash collisions.

An interpreted watch of a single module can reuse unchanged scalar
bodies from the last successful revision, including
[checked floating-point literals](seed-live-native.md). In mixed modules,
the compiler compares the tokens of each declaration prefix in order.
If whitespace or comments change, the single-file path compares fresh
lexical boundaries and spelling in both images. A cached body still
requires identical bytes between its braces. If another body grows or
shrinks, scalar entries can move. The compiler maps each function and
constant separately, since their positions can change by different
amounts. It rechecks record operations after any token displacement
and rebuilds the native callback dispatcher group.
The live checker rechecks changed and complex bodies, reconstructs call
edges and validates effects before committing. Termination and proof
dependencies disable this optimization. Imported graphs use the
[project rules](#reuse-scalar-bodies-across-imports). A failed edit keeps
the last accepted snapshot. The response reports semantic_checked and
semantic_reused counts for the published revision.
Add [`--native LLC LD`](#native-foreground-watches) for synchronous native
execution. Use [`--extend`](#insert-helpers-in-a-running-program) to allow new private helpers.

## Watch a project in the interpreter

Run a foreground watch to recheck the application entry and its imports
automatically. The project directory and any lock directory must exist
at startup. The entry, dependencies and lock file can be created later.
For example, from an extracted installation run

```sh
mkdir watch-demo
cp examples/modules.c100 watch-demo/main.c100
bin/c100 lock --project watch-demo --entry -o watch-pins
PATH='' bin/c100 watch --project watch-demo --locked watch-pins --call main
```

Stop the process with Ctrl+C. Omit `--call main` to check each revision
without running application code. The default entry is a synchronous
`i32 main()`. The watcher never searches for tests or invokes project
hooks. Before the action, you can also
[require a certificate](#require-a-certificate-on-each-project-reload)
for an entry function. The lock and requirement can appear in either order.

For an interpreted project watch, use `--async NAME` to select a
zero-argument async function returning `i32` or `u32` in `main.c100`.
For example, to check edits to a task without starting it, run

```sh
mkdir task-demo
cp examples/async.c100 task-demo/main.c100
PATH='' bin/c100 watch --project task-demo --async answer
```

The watcher validates the selected task on each revision. A missing
or incompatible task rejects the edit with `E0400` even if the new
source has a synchronous `main`. To pin the graph, generate locks with
`lock --project DIR --entry --async NAME -o PINS` and pass
`--locked PINS` to the watcher. Actions can probe synchronous root
functions in that same revision. The watch never starts the task and
accepts no task input. Native live sessions require synchronous code.

```sh
bin/c100 watch --project guarded-demo --locked guarded-pins \
    --require-cert center@ordered-calls-v1 center.cert --call center 40 44
```

Choose at most one action.

* `--call NAME [ARG ...]` accepts up to 64 scalar arguments expressed as
  decimal integers or `true` and `false`. Their types and ranges must
  match the checked function.
* `--step NAME` calls an `i32(i32)` function with an accumulator initially
  set to zero. A successful call replaces the accumulator with the result.
  A trap leaves the previous value intact.

Each attempt writes one JSON publication to stdout using the
[project session](#reload-a-project-in-the-interpreter) schema. Every
successful publication with an action produces a second JSON line for
the call or trap. A failed candidate keeps the last revision and step
state. Correct the source or replace the reviewed `main.c100.lock` to
retry. The watcher never updates that lock. Restart to accept intentional
interface changes or switch to another directory.

The watcher holds the directory grants for the entire session. Each
worker records the file names it attempts through Linux openat2, including
missing imports and local probes for standard library shadows. Every
100 ms while idle, the parent checks their device, inode, size and
metadata including change and modification times. Reading a file does
not trigger another update. Changes during a short burst can coalesce.
Use a stable tree and publish individual files by atomic replacement.

Before publishing a checked candidate, the worker compares its watched
files again, including the lock and any required certificate. This check
runs after native linking. A detected change returns `stale inputs` and
keeps the previous revision, executable and step state. The normal poll
still sees the change and retries. This also applies to watched servers.
The comparison uses metadata and leaves a short interval between the
last probe and publication. It cannot provide an atomic snapshot of
several files.

The process reserves a 9 MiB shared mapping for up to 2,052 probes.
The checked C100 `watchRecord` policy stages the directory, open or
stat result and exact path attempted. It publishes each row only after
copying a terminating zero within 4,096 bytes. This preserves nested
imports and the original paths of proofs, even when opening fails.
The `watchControl` policy bounds row and metadata queries.
An interrupted wait starts the next probe immediately. Other wait
errors stop the foreground watch. Each successful open is closed even
if reading the file metadata fails. A changed open or stat status is
itself a reason to recheck the graph.
Each attempt resolves the graph and checks the current pin. The watcher
also probes the supplied certificate path, even if it was missing during
the last attempt. Replacing only that file triggers another check. A
rejected proof prevents the action from running. Guarded sessions
always recheck the selected function and replay its proof. Unchanged
scalar bodies around a guarded quotient follow the
[project rules](#reuse-scalar-bodies-across-imports). An unguarded
single module can reuse the same [scalar bodies](#watch-a-file-in-the-interpreter)
as a file watch.
To share the session across clients, use
[serve with --watch](#share-a-project-entry).

### Native foreground watches

For a synchronous file or project, pass `--native LLC LD` with absolute
paths to both executables. For example, using the guarded project above,
run

```sh
bin/c100 watch --project guarded-demo --native /usr/bin/llc /usr/bin/ld \
    --locked guarded-pins --require-cert center center.cert --call main
```

The watcher opens the tools at startup. Every edit goes through the
[native live checks](seed-live-native.md#scope-and-safety), including any
requested lock and proof replay before compilation or reuse. Unchanged
definitions can be reused. A rejected edit or failed build keeps the
last accepted image and step state. The watcher runs no action until
publication succeeds. Native images stay private to the session.

Raw clients use `--watch-project` or `--watch-project-locked` with the same
directory grants as `--live-project`. For a file, use `--watch-file LEAF`
or `--watch-file-locked LEAF PIN`. Supply the import root on descriptor 3,
the installation on 4, the lock directory when needed on 5 and the source
directory on 6. LEAF and PIN are basenames. For either form, append
`[--native LLC LD] [--require-cert NAME[@RULE] CERT | --derive-cert NAME[@RULE]]`
in this order, then
`status`, `call NAME [ARG ...]` or `step NAME`. For a raw interpreted
project watch, `--async NAME` occupies the optional backend position
before any certificate requirement. The installed CLI accepts options
in any order before the action.

## Share a running session

Start one server in the foreground. It prints the initial publication
and stays alive until a client stops it or the process exits.

    bin/c100 serve examples/midpoint.c100 --session math --watch

In another terminal, use the same installation.

    bin/c100 client math status
    bin/c100 client math definition midpoint 1
    bin/c100 client math callers midpoint 1
    bin/c100 client math call midpoint 40 44
    bin/c100 client math update
    bin/c100 client math stop

Omit `--watch` to publish only on `client math reload REVISION`.
Use the current revision from `status`. Exactly one of two competing
reloads with the same base can succeed. Clients can use the live
`call`, `step`, `handle`, `definition` and `callers` commands. State and
handles belong to the server. The source path and any `--require-cert FUNCTION CERT` pair
are fixed at launch. For synchronous native execution, start the
server with the absolute paths to trusted LLVM and linker executables.

```sh
bin/c100 serve examples/midpoint.c100 --session math --watch \
    --native /usr/bin/llc /usr/bin/ld --require-cert midpoint build/mid.cert
```

The server pins both tools before publishing its first revision. A missing
tool, failed build or rejected proof cannot start an interpreted session.
Subsequent failed edits keep the old native image. Use `--extend` to
allow private additions. The file server accepts its options in any
order after the session name. The raw forms are `--serve NAME FILE`
and `--serve-watch NAME FILE`, optionally followed by the two absolute
tool paths, then the optional proof arguments.

**Parallel native calls**

Grant `--allow-pool` when starting a native file or project server to
permit its clients to request a process pool. The opening reply then
includes `"pool_allowed":true`. For example, start this server in one
terminal and send the client commands from another.

```sh
bin/c100 serve examples/parallel/batch.c100 --session maps \
    --native /usr/bin/llc /usr/bin/ld --allow-pool
bin/c100 client maps call main --pool
bin/c100 client maps call main
bin/c100 client maps stop
```

Only the first call can start workers. Use `call NAME --pool [ARG ...]`
or `step NAME --pool` for each invocation. The server rejects client
pool requests by default. The grant also works with `--watch` and
`--extend`. To grant [fresh shared-memory threads](seed-live-native.md#fresh-live-threads),
start the server with `--allow-threads` in place of `--allow-pool`.
Its opening reply includes `"threads_allowed":true`. Clients can then
request `call NAME --threads [ARG ...]` or `step NAME --threads`.
Selecting both grants or both call options is an error. In raw commands
place the grant before any `--extend` and the server mode. Workers share one
[sealed generation](seed-live-native.md#pool-lifetime-and-replay) for
all maps in that call and join before a queued reload can start.

**Fresh evidence in a named session**

Use `--derive-cert FUNCTION[@RULE]` on a file or project server to
derive and replay a certificate from each candidate's own checked
source. For example, use a scratch copy of the midpoint program.

```sh
mkdir -p build
cp examples/midpoint.c100 build/guarded.c100
bin/c100 serve build/guarded.c100 --session math --derive-cert midpoint@ordered-quotient-v1
```

In another terminal, `bin/c100 client math call midpoint 40 48` returns
44. Replace the function's return statement with `return a;` and run
`bin/c100 client math reload 1`. The implementation no longer matches
the selected rule. The rejection leaves revision 1 active. Replace
the statement with `return a + (b - a) / 4;` and repeat the reload.
The new revision returns 42. Use `bin/c100 client math stop` to finish.
This requirement covers the selected function. Calling it directly
does not check the example's separate assertion in `main`.

Each candidate serializes at most 8192 bytes in private memory and
replays the result before any native emission or publication. No task
can run in the candidate until replay succeeds. A pending task keeps
its original script and generation. With `--watch` only supplied
evidence adds a path to the watch set. A missing or invalid supplied
proof never triggers derivation. Each server accepts at most one
requirement, either `--derive-cert FUNCTION[@RULE]` or
`--require-cert FUNCTION[@RULE] CERT`. These same two forms go last
in the raw server argv, after any tools or project task selection.

A successful startup, `status` or reload reports `activeCertificate`
with the guarded function, optional `requiredRule`, active revision,
scope `typed-ast` and status `checked`. A derived proof also reports
`"evidence":"derived"`. A rejected replay names `failedCertificate`.
If a previous generation is active, the same response retains its
`activeCertificate`. The server never returns the artifact path or
certificate bytes. It omits these fields for selectors longer than
14,336 bytes to leave room for two copies of the name, diagnostics
and task progress within a single 32,768-byte response.

The checked C100 `startServer` policy validates the raw argument count
before reading any optional slots. It checks a trailing proof request
before opening either tool. Only a project server can use `--async NAME`
in place of those tools. The policy stages the session name and
initializes a project watch table when needed before publishing the
server role and task name. The Linux adapter reads the argument stack,
pins the requested executables and allocates the watch table.

Without directory or pin options the live single-module restrictions
apply. Async tasks can run with
[manual reload](#resume-a-task-from-another-client) or with
[automatic updates](#save-an-edit-while-a-task-runs).

To share a library with imports, supply an explicit import root or
file lock. This example uses separate directories for source, imports
and the pin. Run the server in one terminal.

```sh
mkdir -p demo/src demo/lib demo/locks
printf '%s\n' 'module app; import delta; i32 tick(i32 n){return delta.add(n);}' > demo/src/clock.c100
printf '%s\n' 'module delta; pub i32 add(i32 n){return n+1;}' > demo/lib/delta.c100
bin/c100 lock demo/src/clock.c100 --root demo/lib -o demo/locks/clock.pin
bin/c100 serve demo/src/clock.c100 --session ticks --root demo/lib --locked demo/locks/clock.pin --watch
```

Use `bin/c100 client ticks step tick` and `bin/c100 client ticks stop`
in another terminal. A file session accepts libraries without a
`main` function. Only root functions have handles. With just `--locked`,
imports resolve from the source directory. With just `--root`, dependency
edits need no pin refresh. Both modes can use a certificate, an explicit
native backend or `--extend`. The server keeps the directory grants
for its lifetime. A rejected edit leaves the active image, handles and
step state intact. When a dependency changes under a lock, refresh the
pin to publish the replacement.

Raw `--serve-file LEAF NAME` and `--serve-file-watch LEAF NAME` accept
the same optional tools and proof arguments as `--serve NAME FILE`.
Supply the import root on descriptor 3, the installation on 4 and
the source directory on 6. For locked runs append `-locked` to the
option, insert the pin basename between LEAF and NAME, and supply its
parent directory on descriptor 5. The compiler validates both basenames
with the foreground file-watch policy.

With automatic reload, `update` returns the last attempted publication,
including errors. `status` reports the active revision. The server
checks source and evidence metadata before servicing another client
and roughly every 100 ms while idle. It observes writes, deletion and
atomic replacement using device, inode, size and change and modification
times. Access time is ignored. Very short-lived changes can coalesce.
Use explicit reload if metadata does not reflect a change. A failed
check preserves code and state. Saving a file never invokes application
functions. The server serializes checks and calls, so a large edit can
delay requests.

Session names accept 1 to 64 ASCII letters, digits, underscores, dots
or hyphens. Linux abstract Unix sockets disappear on exit. The address
contains a protocol prefix, the effective user ID and the name. All
processes with that user ID in the same network namespace are trusted
to call, edit or stop sessions. There is no filesystem socket or network
listener. Use trusted paths.

The C100 `sessionOpen` policy publishes a listener only after both
bind and listen succeed. A client must connect and verify the server
before sending a command. The server applies the same `sessionPeer`
check to each accepted connection. The kernel must return the full
12-byte `SO_PEERCRED` record with a matching unsigned user ID.
Missing, incomplete or mismatched credentials close the connection.
A failed setup closes the new descriptor without publishing it.

One client sends one NUL-delimited argument vector in a sequenced packet.
The name and request together fit 32,768 bytes. The C100 `sessionAccept`
policy checks the peer before waiting up to one second for a command.
While watching files or supervising a worker, the server checks for
work every 100 milliseconds even when no clients arrive. The C100
`sessionClient` policy waits up to 30 seconds for one reply. A reply
can contain up to 32,768 bytes. Both policies reject empty and oversized
packets without publishing a prefix.

Exit 2 means transport or invocation failure. Inspect the JSON `ok`
field for the command result. A lost reply does not roll back an
executed command. Check status before retrying.

### Resume a task from another client

Use [the same jobs.c100](#poll-a-task-in-a-live-interpreter) in a manual interpreted session.

```sh
bin/c100 serve jobs.c100 --session jobs
```

In another terminal run each command separately, or share the name
with another client running under the same user ID.

```sh
bin/c100 client jobs start answer
bin/c100 client jobs poll
bin/c100 client jobs status
bin/c100 client jobs reload 1
bin/c100 client jobs drain
bin/c100 client jobs reload 1
bin/c100 client jobs stop
```

The first poll runs the parent until it waits for its children. Status
shows the pinned generation, function ID, last polled slot, task and
virtual clock. The first reload returns `busy` and leaves the edit
unqueued. Drain returns 42 at tick 3. The second reload checks the
current files and any required lock or certificate. A stale revision
or a rejected candidate leaves the previous image callable.

The [live task rules](#poll-a-task-in-a-live-interpreter) apply, including
`start @SLOT` and optional `--input-hex HEX`. One task tree belongs to
the session. A client can disconnect after sending `start` and another
client can poll or drain the same tree. Check `status` before retrying a
lost reply. Calls and steps run independently while the root is pending.
A competing start returns `busy`. A terminal result, trap or worker
failure releases the pin. `stop` discards a pending tree and exits.

The server alone accepts client connections. A private Linux socket
pair lets the server suspend and resume the scheduler worker. The C100
`sessionLaunch` policy checks both endpoints before forking and closes
them on launch failure. The child arms `PR_SET_PDEATHSIG` and then
checks that its parent is still the original server. If either check
fails it exits immediately. Otherwise it closes its copies of the public
sockets and the server end of the pair. The server checks for unexpected
worker exit even when no clients are connected. No task survives a
server restart.

The C100 `sessionTask` policy coordinates that private exchange. The
owner starts a worker only on an idle channel. Each suspension sends
a four-byte acknowledgement. A command can resume one turn or request
a drain. An interrupted receive retries without resending the command.
A short or oversized packet, a failed send or any other receive error
ends the exchange. A suspended worker that loses its owner exits without
publishing a result.

The C100 `sessionCollect` policy clears the registration, closes the
owner endpoint once and waits for the registered child. Only an
interrupted wait is retried. A successful exit or a reported trap
permits the server to read the shared result. A signal, unknown status
or failed wait cannot publish a stale result.

### Save an edit while a task runs

Start a watched interpreter with [jobs.c100](#poll-a-task-in-a-live-interpreter).

```sh
bin/c100 serve jobs.c100 --session jobs --watch
```

In another terminal, start the task and suspend it after one poll.

```sh
bin/c100 client jobs start answer
bin/c100 client jobs poll
bin/c100 client jobs status
```

Save a change to the body of `answer`. Query `bin/c100 client jobs update`
until it reports `"state":"queued"`. Then run `bin/c100 client jobs drain`.
The old task still returns 42 at tick 3. A subsequent `update` reports
the new attempt. Finish with `bin/c100 client jobs stop`.

When the checked graph contains async declarations, `status` and `update`
include a `watch` object. Its `attempt` starts at 1, counts checks including
failures and saturates at 2,147,483,647. A revision advances only on
publication. The state has three possible values.

| State | Meaning |
| --- | --- |
| `active` | The latest attempt published. |
| `queued` | A task pins the active generation. A detected edit awaits its release. |
| `rejected` | `update` reports the failed attempt. `status` describes the retained image. |

While a task is pending, the server records a change without compiling
or publishing it. Further saves coalesce. A successful completion,
trap or loss of the worker releases the pin. Before the next publication
the server reads the latest files and checks any required certificate
or project lock. A rejection preserves the prior revision, handles and
step state. Fix the input to trigger a retry. Stopping the server drops
the pending task and queued save. The installed server also accepts an
explicit `reload REVISION` while idle. A matching reload request while
pinned returns `busy`.

### Share a project entry

Start a foreground server for a directory containing `main.c100` and
its imports. The default entry is a synchronous `i32 main()`. Startup
and automatic reloads never invoke application functions.

```sh
mkdir shared-demo
printf '%s\n' 'module demo; import math; i32 main(){return math.inc(41);}' > shared-demo/main.c100
printf '%s\n' 'module math; pub i32 inc(i32 n){return n+1;}' > shared-demo/math.c100
bin/c100 lock --project shared-demo --entry -o project-pins
bin/c100 serve --project shared-demo --session demo --locked project-pins --watch
```

From a second terminal, inspect the last attempted update and call the
entry in the active revision.

```sh
bin/c100 client demo update
bin/c100 client demo status
bin/c100 client demo call main
bin/c100 client demo stop
```

Omit `--watch` to publish only on an explicit `client demo reload REVISION`.
Omit `--locked project-pins` for unpinned development. Add
`--native /absolute/llc /absolute/ld` to use the
[native project profile](seed-live-native.md#reload-a-project).
Specify `--session NAME` immediately after the project directory.
The watch, lock, entry, backend and certificate options may then appear
in any order. The native backend requires a synchronous entry.
For example, using the [guarded entry](#require-a-certificate-on-each-project-reload)
above, run

```sh
bin/c100 serve --project guarded-demo --session center --watch \
    --require-cert center@ordered-calls-v1 center.cert --locked guarded-pins
```

The server fixes the selector and evidence path at startup. Each manual
or automatic publication rechecks the current file against the candidate.
With `--watch`, replacing evidence alone triggers a retry. A pending task
keeps its current generation until it finishes or is dropped. The server
then checks any queued edits before publishing.

The server holds the project, installation and optional lock directory
grants for its lifetime. Native mode also pins both tools. Clients cannot
change these settings. The [project reload rules](#reload-a-project-in-the-interpreter)
apply to each candidate. Only the root module can publish handles. A failed
check, changed interface, stale lock or failed native build leaves the
revision, code and step state intact. A watched server monitors the
[paths probed by the last attempt](#watch-a-project-in-the-interpreter),
including missing imports and the lock. For a dependency edit in a
locked project, review the new entry lock and replace `main.c100.lock`
inside the original lock directory. The watcher retries automatically.
Project servers exclude background proof jobs.

For an interpreted project without `main`, select a zero-argument async
function returning `i32` or `u32` in `main.c100`. For example, run

```sh
mkdir shared-task
cp examples/async.c100 shared-task/main.c100
bin/c100 lock --project shared-task --entry --async answer -o shared-pins
PATH='' bin/c100 serve --project shared-task --session jobs --async answer --locked shared-pins --watch
```

From another terminal, [start a task](#resume-a-task-from-another-client)
and collect its result.

```sh
bin/c100 client jobs start answer
bin/c100 client jobs drain
bin/c100 client jobs stop
```

The server checks the selected task before every publication. A missing or
incompatible task produces `E0400` even if an edit adds a synchronous
`main`. The selector stays fixed until the server stops. Each `start`
still names the root task or handle to run and can supply its own
`--input-hex HEX` script. Pending work completes against the generation
that started it. An explicit reload while busy fails, and a watched
edit waits for the task to finish before the server checks the update.

Raw clients use `bin/c100-ir --serve-project NAME 3< ROOT 4< INSTALL`.
Use `--serve-project-watch` for automatic reloads. Append `-locked` to
either flag and pass the pin directory on descriptor 5 for a locked
session. After the name, supply either `--async NAME` to select an
interpreted task entry or the two absolute tool paths to run native code.
Append `--require-cert NAME[@RULE] CERT` or `--derive-cert NAME[@RULE]`
last to guard publication. The ordinary
`client` command works with all four variants.

## Validate the installed toolchain

From any writable directory, select a trusted installation. To see
the jobs without running applications or looking up tools, use

```sh
PATH='' /opt/c100/bin/c100 ci --plan
```

Use `c100 ci` to execute the jobs in that order. The C100 planner
uses the same job names for preview and execution. The launcher checks
the entire schedule before displaying a name or starting the first job.

1. Check the packaged modules example against its import lock.
2. Resolve and run all published standard library examples.
3. Run 1,000 deterministic midpoint trials with seed 84.
4. Issue a midpoint certificate with `--strict` in private temporary
   storage. An unproved obligation anywhere in the example, including an
   unused function outside the midpoint proof, stops CI before replay.
   The launcher sends the failure report to standard error.
5. Replay it, compare the reports and require the ordered quotient rule.
6. Check the installed acceptance manifest with native application
   optimization levels 0 and 2. Each run also uses the interpreter.
7. Run the channels and virtual clock tasks at O2. They exercise
   ordered joins, suspension, queue closure and 64-bit tick arithmetic.
8. Check both installed parallel map examples in the interpreter. Then
   run them at O2 under serial execution, process workers and shared
   threads. The first example checks every mapped element. The second
   checks cancellation at the lowest failing index, an unchanged
   destination and successful reuse of the destination. Each job must
   pass before the next one starts. The host must permit the worker
   creation and synchronization described in [parallel maps](seed-parallel-map.md).
9. Lock and check the packet reader and gzip transform separately for
   x86-64 and AArch64. Build both x86-64 objects at O2. The AArch64
   checks lower the same programs without requiring a cross backend.
   The release suite separately executes both targets against ABI
   consumers, including QEMU for AArch64.
10. Run `self-rebuild --verify` and compare the compiler and rebuilt tools
   with the installed bytes.

For an installation built by `self-rebuild --opt 2`, use `ci --opt 2`.
This selects full optimization for compiler reproduction. Both application
levels always run. See [LLVM optimization](#llvm-optimization) for tools and
version requirements. Validation needs the same file utilities as the
individual commands, including GNU dd for evidence. Use a writable private
`TMPDIR` for a read-only working directory. The first failed job stops the
run. The installation stays unchanged.

This command validates a trusted Linux x86-64 installation without stage
zero, a C frontend, Make or Python. The [source checks](ci.md), independent
oracles, sanitizer and cross-target jobs remain separate release checks.

### Acceptance cases

Run `bin/c100 test` to check the installed `tests/manifest.json` and
all 26 fixtures under `tests/cases/` in the interpreter. No source
checkout is needed. Use `bin/c100 test --opt 0` or `bin/c100 test --opt 2`
to also compare native results, traps and diagnostic spans at the
selected optimization level. The interpreter needs the shell and file
utilities. Native builds also require llc and ld. Provide a writable
current directory or set `TMPDIR` to a private work directory.

Use `--all-backends` to run the interpreter and both native levels
from one snapshot. From the installation directory, either of these
commands should print `26 cases, 0 failures` for an intact release.

```sh
bin/c100 test --all-backends
bin/c100 test --manifest tests/manifest.json --all-backends
```

Each fixture is interpreted and translated once. For a clean translation
of an executable case the driver builds and runs two Linux x86-64
executables from the same IR, first at O0 and then at O2. Both must
match the interpreter. A rejection is checked at translation and never
runs as an executable. Each case counts once, even if both runs fail.
This compares backends of the installed compiler. Bootstrapping stages,
cross-target execution and the independent CI jobs remain separate.

Use `bin/c100 test --lint` or `bin/c100 test --manifest FILE --lint`
to validate the manifest, inventory and source bytes without invoking
the interpreter, LLVM or the linker. The planner requires a matching
receipt for every source, in manifest order. Blank files and invalid
UTF-8 fail. A fixture can contain a deliberate syntax error. Linting
does not establish that a program has the expected outcome.
A valid suite prints `Linted N cases, 0 failures`. Invalid inputs exit 2.
Select at most one of `--lint`, `--opt` and `--all-backends`.

On Linux x86-64, manifest, file-list and project tests arm a 15-second
wall clock alarm in the interpreter or native program. This includes
tests with asynchronous entries and scripted input. Each child
can write up to 1 MiB per regular output file. A lower inherited limit
still applies. A signal termination or setup failure exits the suite
with status 2. The compiler's private `--test-interpret` and
`--test-print-result` modes select this behavior. The latter puts
the guard in the test executable. `--test-case` selects the guard on
the project compiler paths used by the other suites. Ordinary builds
stay unchanged.

The checked C100 `startProcess` policy consumes an approved
`--test-case` prefix once. It arms the interpreter fixture or selects
native test emission before dispatching the remaining arguments. For
explicit worker selectors, the prefix accepts only the corresponding
result-printing directory forms. It preserves both the worker selection
and the fixture guard.
The [shared fixture policy](seed-parallel-map.md) uses the Linux
adapter to restore the default alarm and file-size signal handlers,
unblock both signals and set the file limit in the child.
The limit applies to the regular output files used for
manifest results. It does not bound pipes, compiler IR, LLVM or
linker processes. Use only trusted local inputs.

The C100 planner checks the installed names against its own list.
Renaming both a case and its manifest entry cannot replace an installed
test. The manifest controls order and expectations. Use
`bin/c100 test --manifest FILE` for a separate trusted suite. It reads
`cases/` beside the manifest and checks that every direct `.c100` entry,
including hidden files, occurs exactly once.

The C100 planner selects lint, interpretation or the requested native
runs. It ends the case list with the selected action, execution mode
and row count. Before copying, the planner measures the original raw
inputs, with a 1 MiB limit for the manifest and 4 MiB per fixture.
The manifest parser and UTF-8 fixture checks must confirm those lengths
on the private copies. The launcher saves each confirmed length with
its case and uses it for all selected runs. A missing or mismatched
receipt stops the suite before lint can succeed or the interpreter
can run. Neither interpreted nor native acceptance tests require `wc`.

The installed planner reads each pair of private files on descriptors 3
and 4. These pairs are the manifest and directory listing, a worker's
stdout and stderr, or an interpreter receipt and the original manifest.
During native authorization replay it reads the original dispatch on
descriptor 5. The final pass uses descriptor 5 for the ordered results.
The launcher supplies a short header on stdin. Each planner invocation
requires regular files within the shared 4 MiB input budget. A missing
descriptor, a partial receipt or an extra byte invalidates that result.
Embedded NULs cannot move a diagnostic from one stream to another.

Both commands compare the manifest, directory inventory and source
bytes before reporting. The planner requires a complete ordered set of
interpreter results and every selected native result. Missing, duplicate
or reordered optimization levels invalidate the run. Successful comparisons
include both ends of trap and diagnostic spans.

Before invoking LLVM, the C100 planner checks the interpreter record
against the fixture name, byte count and expectation. It also reparses
the selected JSON object at its original byte offset in the private
manifest. The planner repeats these checks and requires the original
dispatch to match the derived action byte for byte, including one final
newline. A changed expectation or a substituted launch instruction
cannot turn a required rejection into a native run. The launcher checks
that both output files remain regular and their empty or nonempty
states agree across authorization. Only a successful translation with
nonempty IR and no diagnostics can proceed to the
selected native optimization level. Fixtures expecting rejection never
reach LLVM, even if the compiler accepts them. Unexpected acceptance
or mixed IR and diagnostics count as a failed test. Missing translation
output and incomplete interpreter records stop the suite with status 2.

Missing, extra or symlinked sources, invalid manifests, edits detected
during a run and incomplete results exit 2 without a summary. Keep the
inputs stable through the final reads. A completed run with a failed
expectation exits 1. The manifest limit is 1 MiB and 4,096 cases. The
combined manifest, directory listing and checked results must fit in
the planner's 4 MiB input. Project and explicit file tests continue to
use the sources selected on the command line.
