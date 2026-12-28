# Locking project imports

Pin the local and installed dependencies of a C100 entry module before a
build or a live session. No network access, Make, Python or Clang is needed
to write or check a lock. Native code generation still needs its backend.

```sh
build/c100 lock examples/project/main.c100 -o build/project.lock
build/c100 check examples/project/main.c100 --locked build/project.lock --json
build/c100 build examples/project/main.c100 --locked build/project.lock --cache build/cache -o build/project
build/project
build/c100 watch examples/project/main.c100 --locked build/project.lock --call main
```

Keep the lock with your reviewed source. **The lock contains the full
text of every imported module, including comments.** Apply the same
access controls as for the sources. Keep it out of text filters that
rewrite line endings. Each lock is limited to 64 MiB.

## What a lock covers

The [C100 writer](../tools/lock.c100) visits modules in first-discovery
order using the checked compiler's depth-first import traversal. It emits
the compiler version, target triple, runtime ABI and effect schema, then
the following information for each module.

* The entry module contributes its name and ordered direct imports.
  Editing its functions requires no lock update.
* Every other reachable module contributes its name, ordered direct imports,
  decimal source length in bytes and the exact bytes. A shared dependency
  appears once. Changes to comments and whitespace count. Installed
  `std.*` imports follow the same rules.

The header starts with `C100-lock 1`. Names and decimal lengths end with
LF. Each edge begins with a plus sign. Each record ends with an additional
LF. Absolute paths are omitted so a checkout can move. Use the same
`--root DIR` for writing and consuming a lock if imports live outside
the entry file's directory.

The [host adapter](../bootstrap/lock.c) compares the canonical stream to
a regular file while the compiler holds the parsed source buffers. It
never uses a field from the lock to open a file, allocate memory or run a
command. The same buffers go on to semantic analysis, verification and
lowering. Source syntax and import-resolution errors can therefore precede
a lock diagnostic. A missing or unreadable lock is a tool failure (status 2).
A byte mismatch, truncation or trailing data produces E0304 (status 1).
Neither case can hit the native build cache or publish a new program.

To accept reviewed changes, rerun `lock`. It checks the complete project,
writes a temporary file beside the output and renames it over the previous
lock only on success. It refuses symlinks, nonregular destinations and
existing aliases of the source files. Concurrent writers publish complete
snapshots, with the last rename winning. Keep writers and source trees
trusted. A lock cannot authenticate a replacement of both the code and lock.

## Commands and limits

Pass `--locked PATH` after the file for `check`, `prove`, `build`, `run`,
`doc`, `index`, `ir`, `llvm`, `live`, `watch` and `serve`. Put the option
before a watch action. For single-file `test` or `status`, place it
immediately after the file. For `eval`, `fuzz` and `replay`, put project
options immediately after the function or witness, before scalar arguments
or other flags. The schedule explorer also accepts the option.

```sh
build/c100 lock examples/midpoint.c100 -o build/math.lock
build/c100 eval examples/midpoint.c100 midpoint --locked build/math.lock 40 44
build/c100 fuzz examples/midpoint.c100 midpoint --locked build/math.lock --runs 50
```

Watch observes both the lock and the source files. Live and shared sessions
read the configured lock again on reload. A rejected candidate leaves the
previous generation active. The lock does not select a build profile,
fetch missing dependencies, pin host tools or replace the
[native artifact key](build-cache.md). Arbitrary `--host` builds are
excluded. Editor overlays do not enforce locks.

Run `python3 tools/test_lock.py build/c100` to exercise relocation,
conflicting and malformed inputs, concurrent refreshes, cached builds,
watch recovery and both interpreted and native live sessions.

## Self-hosted stages

After bootstrap, stages 1–3 can create and verify locks without the
stage-zero executable or its tool sources. For example, run these commands
from the installation directory.

```sh
build/stage1 lock examples/project/main.c100 -o build/project.lock
build/stage2 check examples/project/main.c100 --locked build/project.lock --json
build/stage3 build examples/project/main.c100 --locked build/project.lock -o build/project
```

For the [self-hosted profile](../compiler/README.md), use `lock FILE -o PATH`
or pass `--locked PATH` to `check`, `build` or `emit-c`. All accept `--root DIR`.
The seed supports only the host target. Neither `--host` nor `tokens`
accepts a lock. The [C100 compiler](../compiler/seed.c100) visits the
resolved module token ranges in discovery order. It emits names, edges
and byte counts to the [same bounded stream](../bootstrap/lock_stream.h)
as stage zero. A lock written by any stage works with every other stage
for programs in their common profile. The seed resolves imports before
comparing the stream and checks declarations and bodies afterward. A
stale lock can therefore precede a body syntax diagnostic. It publishes
new locks only after checking the whole program.

Run `python3 tools/test_seed_lock.py` after bootstrap to compare exact
bytes, diagnostics and native builds in a relocated installation with
no stage-zero driver.

## Freestanding target identity

Use `--freestanding --target aarch64-linux-gnu` on **all three** of
`lock`, `check` and `build` for an AArch64 object. The target is part of
the lock even when all source bytes match. On the host, the default
`x86_64-pc-linux-gnu` lock works for either hosted or freestanding
compilation. A freestanding check also validates the entry and rejects
allocations, arenas and asynchronous functions anywhere in the program.
See the [cross-compilation example](0.14.md).
