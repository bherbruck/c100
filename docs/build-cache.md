# Caching native executables

For repeated local builds with the stage-zero driver, pass the same cache
directory to each invocation. The following commands build the example at
two optimization levels. The second command can reuse the first executable
even though its destination differs.

```sh
build/c100 build examples/midpoint.c100 -o build/debug --cache build/local-cache
build/c100 build examples/midpoint.c100 -o build/another --opt 0 --cache build/local-cache
build/c100 build examples/midpoint.c100 -o build/fast --opt 2 --cache build/local-cache
```

Each invocation still loads the source and its imports, checks the program,
discharges mandatory proofs and emits LLVM. A hit skips Clang and the
linker entirely. Errors in the current program remain errors. An edit that
leaves the LLVM identical, such as a comment appended after the last
declaration, can reuse an executable. Moving a runtime guard can change its
source span and therefore the LLVM.

Caching is optional and limited to ordinary synchronous hosted executables.
The driver rejects `--cache` with `--shared`, `--freestanding`, `--host`,
`--async`, programs requiring the task runtime, or Clang's argument override
`CCC_OVERRIDE_OPTIONS`. Omit `--cache` to use the regular build path.
For compiling the development compiler itself, see [rebuild](rebuild.md).

## Choosing a directory

Use a trusted local Linux filesystem with advisory locks, nanosecond file
timestamps and atomic rename. Create the parent directory first. The driver
creates the cache directory if missing. Existing directories must belong
to the current user and deny group and other writes. The reserved child
`c100-native-v1` must be private to the owner. Keep build outputs outside
that child. Symlinks in place of either directory or an entry are rejected.

Cache records contain generated code, paths and build configuration. Use
a separate cache for each trust domain. Anyone able to rewrite records
can supply executable code. Only use a trusted project, compiler and cache.
Remove `c100-native-v1` when no builds are active to reclaim space.
There is no automatic eviction.

## What counts as a match

A 64-bit hash selects a candidate. The driver then compares its entire
key byte for byte. A hash collision can cause an extra build. Key inputs
include the following.

- Complete LLVM and `runtime.o` contents, runtime path, runtime ABI,
  C100 version, target triple, optimization and output flags.
- Requested Clang command and local identities of the running compiler,
  selected Clang driver and `ld` when found on PATH. These include paths,
  device, inode, size, change time and modification time.
- Working directory, creation mask, `PATH`, `LD_LIBRARY_PATH`,
  `LIBRARY_PATH`, `COMPILER_PATH`, `GCC_EXEC_PREFIX`,
  `CLANG_CONFIG_FILE_SYSTEM_DIR`, `CLANG_CONFIG_FILE_USER_DIR`,
  `SOURCE_DATE_EPOCH` and `C100_CACHE_TOOLCHAIN`.

Keep the system toolchain, linked system libraries, startup files, Clang
configuration and any compiler wrapper dependencies stable. The driver
does not inventory these implicit dependencies or run toolchain probes.
When replacing them, change the non-secret `C100_CACHE_TOOLCHAIN` label
or use a fresh directory. For example, prefix the build command with
`C100_CACHE_TOOLCHAIN=sysroot-2`. Avoid caching builds that depend on
additional mutable inputs.

## Publication and recovery

A directory lock serializes lookups and backend work for this cache, so
concurrent identical misses need only one compilation. Each record stores
two copies of the executable and mode for exact comparison. The driver
checks the ELF layout and copies a hit into private staging at the destination.
Editing a published executable cannot change the cached copies.

A truncated record, mismatched key or damaged executable triggers a rebuild.
An unsafe entry, an unreadable input or a staging failure is a tool error.
The driver rechecks the build inputs before publishing. A failed compile
or destination rename preserves the previous output and cache entry.
After the output rename succeeds, the driver atomically installs a new
record. If this last rename fails, the executable is already available and
the driver warns that the cache update failed. A process killed before
cleanup can leave a private `.pending-*` file. Lookups ignore these files.

Run the [regression tests](../tools/test_build_cache.py) with
`python3 tools/test_build_cache.py build/c100`. The tests use an instrumented
Clang driver, independent processes, damaged records and concurrent writers.

See [measured cold, warm, edited and restored builds](../bench/cache-results.md) and the [benchmark harness](../bench/cache.py).
