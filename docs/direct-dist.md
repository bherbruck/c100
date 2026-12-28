# Standalone C100 compiler for Linux x86-64

The direct package includes a statically linked C100 compiler, a C100
command planner, their sources, standard library sources, the C100
archive writer, shell adapters and two examples. Install LLVM llc and
GNU ld to build executables. The compiler and planner themselves do
not need dynamic libraries.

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

The C100 planner reads NUL-separated arguments. Its result contains
argument indices and a sequence of fixed operation numbers. The
installed shell adapter keeps paths in the original argument vector
and passes them directly to programs or file operations. It never
evaluates the plan as shell code. It uses `cat` to report nonzero test results. It runs `mktemp`, `rm` and GNU `mv`
for temporary storage and publication. `C100_LLC` and `C100_LD` each
select one executable. Invoke the adapter through its installed path
or add the extracted bin directory to PATH. Only the direct package
installs this command adapter. The full distribution retains its own
development driver.

## Optional LLVM optimization

By default `--opt 2` uses `llc -O=2` directly. To run LLVM's standard
O2 optimization passes on checked IR first, set `C100_OPT` to the
trusted `opt` executable matching your LLVM installation. For example,
with Debian LLVM 19 installed, use

```sh
C100_OPT=/usr/lib/llvm-19/bin/opt bin/c100 run examples/modules.c100 --opt 2 --print-result
```

This applies only to `bin/c100 build`, `run` and `test` with `--opt 2`.
The adapter invokes `opt '-passes=default<O2>' -S -o - -` on standard
input. Only a successful nonempty translation reaches llc. An optimizer
failure returns 2 and preserves any previous executable. Setting the
variable to an empty value or leaving it unset disables the extra
step even when `opt` is on PATH. The unoptimized path, raw IR emitter,
rebuild and packaging commands require no optimizer.

## Test selected programs

Supply one to 256 source files in the order to run them. For example,
from the extracted installation, run

```sh
bin/c100 test examples/midpoint.c100 examples/modules.c100
bin/c100 test --opt 2 --root examples -- examples/modules.c100 examples/midpoint.c100
```

Each program needs a synchronous `i32 main()`. Success requires a clean
build, normal execution and a result of exactly zero. The planner checks
the entire signed decimal result, including values like 256 that would
wrap to a successful process status. The runner prints each path and
verdict to standard error along with compiler diagnostics or trap codes
and byte intervals. A failure in one program leaves the others eligible
to run. Each program gets its own private temporary directory under
`TMPDIR` or the current directory. No executable is published.

The command prints the totals to standard output and exits with 0 when
all tests pass. A source rejection, nonzero result or trap gives exit 1.
A missing input, usage error or tool failure gives exit 2 and takes
precedence. Invalid options prevent the entire batch from starting.

Use `--opt 0` (default) or `--opt 2` for the entire batch. By default each
file gets its own parent as the import root. Use `--root DIR` to share
one project directory, and `--` before paths beginning with a dash.
The planner validates the full list, preserves repetitions and emits
the steps for each test. This command covers explicit native programs
only. It does not discover files, run the hosted acceptance harness,
select stages, compare engines, enforce a timeout or sandbox test code.
Use `run --locked PIN` for a single locked graph. Only execute trusted
tests and tools.

## Interpret a single module

The installed compiler can check and execute one module from standard
input. No linker, LLVM tools, C frontend or temporary files are needed.

```sh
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
up to 64 fields per record, 32 levels of nested records and 256 scalar
slots per record or fixed array. Fields occupy consecutive slots in
declaration order. Even an empty record occupies one slot. For example,
`struct Row { u8[2] bytes; bool valid; };` uses three slots, so an array
of 85 rows fits and an array of 86 exceeds the limit. Aliases retain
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
checked body, including calls through different aliases. The seed
requires a concrete use of each template. It limits each template to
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

Use a single synchronous module. Imports, pointers and tasks fall
outside this profile. Unsupported constructs are rejected even in
functions that would never run.

The C100 checker lowers expressions and control flow into a private
instruction buffer. The interpreter uses explicit frames and the same
checked integer arithmetic as constant evaluation. Calls beyond 512
active frames trap with `T0011`. Each run has a budget of 10,000,000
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
standard streams. Project modes accept explicit directory descriptors. The compiler accepts at most 2 MiB of input
and buffers up to 64 MiB of output. Use the trusted `--compiler` profile
only when compiling the included tool sources.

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
1,024 files and 2 MiB combined, counting one separator byte per import
loaded. The pin is compared incrementally outside that bound. Diagnostics
index the root followed by first visits in depth-first order with these
separators. A runtime trap indexes the module that contains the trap.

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
again. Both generations must match in IR, object and executable bytes.
The second compiler builds the command planner from
`tools/direct.c100` and tests its selection of a locked optimized run.
It checks every standard module against the staged
installation. An additional import of the complete catalog checks that
every module declares its expected name. Packaging requires the exact
list of standard sources in the adapter and rejects symlinked inputs.
The full distribution generates `examples/modules.lock`. A repack
requires the original pin to match. The compiler builds and runs both
examples, including the locked import graph, then compiles
`tools/package.c100` with its stream services. This C100 writer receives
an ordered list of names and length-prefixed bytes, validates the names,
and emits a deterministic ustar archive with zero timestamps. Its input
limit of 2 MiB includes the manifest, compiler, source files and framing.

The adapter requires a POSIX shell and Linux utilities `mkdir`, `mktemp`,
`cp`, `cmp`, `cat`, `wc`, `mv` with `-T`, and `rm`. Set `C100_LLC` and
`C100_LD` to executable paths to select the backend and linker. Keep
sources and tools stable throughout. No C frontend, stage zero, Make,
Python or external archiver runs during packaging. Extract the archive
with a separate tar reader. The full distribution remains unchanged.
