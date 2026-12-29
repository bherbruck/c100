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

## Standalone builds

The installed Linux x86-64 compiler accepts `--cache DIR` on synchronous
file and project executable builds. For example, after extracting it, run

```sh
bin/c100 build examples/modules.c100 --print-result --opt 2 --cache cache -o first
C100_REPORT_CACHE=1 bin/c100 build examples/modules.c100 --print-result --opt 2 --cache cache -o second
```

A hit still requires a fresh checked translation and validation of the
root snapshot and dependency lock. The optional report on stderr uses
`nativeCache` values `hit`, `miss` and `bypass`. A hit skips optimization,
object generation and linking. Level 2 still probes LLVM versions. Debug
builds use the code generator directly. Proof certificates remain subject
to their own checks. Foreign adapters, platform programs, async entries,
shared libraries, object-only builds and `run` reject the cache option.

The same cache can serve the default process pool, `--threads` and
`--serial`. A build still checks and translates the selected graph
under the requested policy. A map compiled for shared-memory threads
has a different runtime in its LLVM input from one compiled for process
workers or serial execution. Each must match its own translation to hit.
A file and a locked project that emit identical LLVM can reuse a record.
The [worker tests](../tools/test_direct_commands.py) run the cached
executables and check the process and thread creation calls at both
optimization levels. They also reject stale pins and late source changes.

Use a private, trusted directory owned by the current user with mode 0700.
Its parent must exist. Keep output files outside it. The file adapter
uses Linux directory descriptors, `flock`, `stat`, `id`, `chmod` and
bounded `dd` reads in addition to the regular build utilities. All writers
must respect the directory lock. A failed build leaves the old output
and cache record in place.

The C100 planner checks the requested directory against the held grant
and records the selected slot's original state. It requires an existing
slot to be a regular file with one link and the same owner as the cache.

Each observation uses one GNU `stat` call. The adapter passes the cache
name under its independently reopened parent, `/proc/self/fd/7/.` and
the slot path if occupied. The final dot makes the held descriptor an
intermediate directory component. This lets the other two names retain
no-follow checks, even if a symlink points back to the expected inode.
The planner compares each NUL-terminated path with its requested name
and checks every record before accepting the observation. Both directory
records must agree on owner, device, inode and mode 0700. Directory link
counts, sizes and timestamps can change during staging, so they are
validated but excluded from identity. The file stamp retains all fields.
The [proof cache](seed-certificates.md#reusing-checked-lemmas) uses the
same checks.

Before publishing a cache hit or miss, it checks those observations
again, recomputes the slot from the complete key, and compares both
copies of the executable in the record with the proposed output.
A changed directory, changed slot or inconsistent record at this point
cancels publication.

After reviewing the candidate and proof evidence, the driver checks
the private source and its dependency lock against the current imports
again. This applies to file and project builds, including hits, misses
and bypasses. The lock comes from the supplied pin or from the original
snapshot. The C100 planner requires one complete successful graph report
and a separate zero worker status alongside the final tool identities.
A changed transitive import can cancel publication even when its size
and modification time are unchanged. A file build also compares the
original source and any supplied pin against their private copies.

For project builds the planner then compares the entry and any
supplied lock with the file identities recorded before staging. It
checks device, inode, mode, link count, byte size, and modification
and change times at nanosecond resolution. A changed
input cancels both executable and cache publication. This also applies
when a replacement has the same contents. Keep the project and cache
stable through the rename. Each input is observed separately. A change
after its last check can still escape detection. The cache lock only
serializes cooperating cache users.

The output is committed first. On a miss, the planner checks the slot
and staged record again against the published output. A new slot uses a
no-clobber rename to preserve a competing record. If this final step
fails, the command warns and leaves the completed executable in place.
An existing slot uses an ordinary rename under the lock. A writer
ignoring the lock can still race that rename after the last check.

Batching the cache checks reduced successful `execve` calls on the
[locked two-module build](direct-dist.md#use-a-project-directory)
with an existing output. Compared with `70bb21ad`, a hit went from 46
to 42 calls and an empty-slot miss from 52 to 49.
In 12 alternating Linux x86-64 runs per version with LLVM 19 and
`--opt 0`, medians on a busy shared CPU were 540 and 424 ms for hits
and 815 and 805 ms for misses. Both versions produced identical bytes.
Treat the process counts as the more reliable comparison under load.

The [C100 planner](../tools/direct.c100) selects one of 65,521 slots.
For selection, lookup and staging, it reads the key from descriptor 3
and takes the candidate record or new executable separately on descriptor
4. The adapter passes only the operation and expected key size on stdin.
A short key cannot borrow bytes from the next file. The planner hashes
and stores the canonical decimal length, newline and raw key, preserving
the existing slot and record format.

The publication checks on either side of the output rename also use
descriptor 3 for the saved key. The bounded reads of the candidate and
executable remain on stdin, with a success marker after both reads.
The planner rejects a length mismatch, missing marker or changed key.

It checks the full key, two matching copies of the executable and the
static ELF header and load segments. A damaged copy, truncated record or
slot collision causes a miss. These checks cannot authenticate a writer
who controls the directory. Never share it with untrusted users.
Each record holds the complete LLVM, tool paths, local file identities
and build configuration. Keep credentials out of these inputs.
The planner reads the raw owner, permission and size reports from the
adapter. It requires a single link to each existing cache file before
the adapter reads it. A failed metadata request, missing output line
or embedded NUL stops the build before publication. The same permission
checks apply to the proof cache, where the planner also verifies that
the user owns each proof slot.

The installed planner uses Linux x86-64 `fstat` on the open files to
check the saved tool identity, LLVM module and new executable. It
requires nonempty regular files and checks both halves of the 64-bit
size. Keys or executables larger than 512,000 bytes bypass storage.
An oversized module never enters key staging. For an admitted key the
planner checks that the saved identity ends exactly at its file boundary
and that both files together match the expected length before emitting
the key.
An existing slot larger than 1,536,010 bytes counts as a miss without
copying it into the workspace. A successful rebuild can replace that
slot. Remove the directory while idle to reclaim space.

The key includes the actual LLVM translation with runtime code and trap
spans, compiler and planner identities, ABI, effects version, target,
pipeline, selected LLVM tools and linker, working directory, PATH,
LD_LIBRARY_PATH, SOURCE_DATE_EPOCH and C100_CACHE_TOOLCHAIN. The file
identities include device, inode, file mode, link count, size and
nanosecond modification and change timestamps.

The C100 planner constructs the `c100-direct-v2` key prefix. Earlier
records cause a miss and can be replaced by a successful build.
The planner requires complete records for the installed driver, compiler,
planner, code generator and linker. Each metadata record must identify
the selected tool path in order. A full level 2 build adds the
optimizer and requires its LLVM version to match the code generator.
An explicit tool path must match exactly. A name resolved on `PATH`
must match the selected basename. With the default optimizer, the
planner also checks the sibling path and suffix. The cached build
uses that resolved linker for the actual link.

Before publishing a hit, miss or bypass, the planner compares the first
snapshot on descriptor 3 against a fresh set of observations on stdin.
The two reports must match exactly. An incomplete or failed
probe stops publication, even if it produces the same partial output
twice. The file adapter still resolves paths, runs the tools and reads
file metadata. Use a trusted adapter and utilities.

Keep shared libraries, wrappers and implicit tool dependencies stable.
Change the toolchain label or use a fresh directory when replacing them.
A source edit can reuse code only if the checked backend input matches.
