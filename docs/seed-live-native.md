# Standalone native live sessions

On Linux x86-64, start the direct compiler with a regular source file and
absolute paths to trusted LLVM llc and GNU ld executables. For example,
with the compiler installed in `bin`, run

```sh
cat > hot.c100 <<'C100'
module hot;
i32 tick(i32 n){return n+1;}
i32 read(){return tick(41);}
C100
bin/c100 live hot.c100 --native "$(realpath "$(command -v llc)")" "$(realpath "$(command -v ld)")"
```

The first JSON line includes `"native":true` and revision 1. Enter

```text
handle tick
step @1
call read
call tick 2147483647
```

The handle remains valid across compatible edits. These commands return
`@1`, 1, 42 and an overflow trap with its source byte range. In another
terminal change `n+1` to `n+2` and save the file. Then enter

```text
reload 1
step @1
status
quit
```

The reload publishes revision 2. The step returns 3 because its state
was still 1. A trapped step never advances the state. The
[interpreter session](direct-dist.md#keep-a-checked-program-running)
uses the same line protocol, revision check and interface rules.

## Scope and safety

This profile accepts one synchronous checked module with integer and
Boolean functions, void results, scalar constants, casts, loops, direct
calls, contracts and ordinary proof checks. Each function may have up to
64 arguments. No main function is required. Imports, arrays, pointers,
tasks, callbacks, generics, tagged values, aggregate types, floating
point, foreign code and external certificates are outside this profile.
There is no automatic interpreter fallback.

The compiler lowers checked scalar instructions into native LLVM blocks
with direct branches and calls. It preserves the interpreter's evaluation
order, short circuiting, checked widths, contract sites, 512-frame
call limit, 262,144-cell value stack and 10,000,000-instruction call
budget. Each invocation executes the published static image in its own
process. A fixed binary packet transports validated arguments and returns
a scalar or trap. No user command text becomes source, LLVM syntax or a
shell command.

An identical reload keeps the checked snapshot and executable. Compatible
edits can reuse checked scalar bodies. The reuse counters describe the
checker. For each changed revision the compiler builds one whole image
with llc at O0 and links it statically. This is synchronous and can cost
more than interpreted reloads, particularly for small functions.

The compiler opens the tools once at startup and uses the open files
for every generation, including after renames. Choose trusted executables,
symlinks and directories. Restart the session to use newly installed
tools. The process invokes them by descriptor with fixed arguments and an
empty environment. There is no PATH search, shell, C frontend, project
build script or temporary output pathname. Use ordinary executable
binaries for both grants. Interpreter scripts cannot run through the
close-on-exec descriptors.

A candidate child checks the source, checks interface compatibility,
emits IR, invokes the tools, seals an anonymous executable file against
writes and runs a startup probe. Only a successful wait and snapshot
mapping publish the candidate. Failure keeps the old image, checked
snapshot, revision, handles and step state. Initial publication failure
reports revision 0 and exits. Tool errors may also appear on standard
error.

The host must support the normal live session system calls as well as
`execveat`, `close_range` with `CLOSE_RANGE_CLOEXEC`, executable memfds
with seals and `/proc/self/fd` for linker input and output. Keep file
descriptors 0, 1 and 2 open. The process boundary provides rollback.
It is not a sandbox for untrusted tools.

## Verification

After a verified bootstrap, use a host with Python and strace to run

```sh
C100_LLC=/usr/bin/llc C100_LD=/usr/bin/ld python3 tools/test_seed_live_native.py
```

This tests both O0 and O2 builds of the compiler. It compares scalar
cases against stage zero and checks VM-specific resource limits against
the direct interpreter. It exercises rollback after failed calls,
failed publication, descriptor exhaustion and a successful linker exit
with no executable. A syscall trace confirms separate image probes and
native calls, plus reuse of the image on an identical reload.
